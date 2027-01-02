"""What every lane shares: the run context, the workspace, the brief, the agent run, the
`needs-references` hand-off and the submission to the board.

A lane run is: eligible? -> clean checkouts of the board's main -> make the manifest's texts
available in the sources cache -> render the brief (or briefs) -> run the agent on each -> parked
on missing references? -> mechanical checks -> lane-specific finish (push, open a PR, reply) ->
submit the report and deliverables to the board as a pull request that names the job. Anything a
run writes in the board checkout is either submitted or reproducible from the board: the next
round starts from the board's main again.
"""

from __future__ import annotations

import copy
import dataclasses
import datetime as dt
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .. import (
    additions,
    agents,
    board,
    citereader,
    claims,
    depgraph,
    fetcher,
    filed,
    gates,
    gitops,
    openroadmaps,
    overlaps,
    librarymain,
    libsearch,
    mergeorder,
    needs as needs_lines,
    prompts,
    prreviews,
    references,
    sections,
    signatures,
    sources,
    usage,
)
from ..board import Board, Job
from ..config import Config, adds_to_suppliers, gap_mode, held_mode, review_identities, stamp, stamped
from ..depgraph import read_order
from ..gh import GH, GHError, check_fence, not_found, pr_writer, transient
from ..paths import sanitize_worker_id
from .lake import (MIN_FREE_GB_BUILD, MIN_FREE_GB_WARN, LakeSetup, free_gb, lake_pin,  # noqa: F401 (re-exports)
                   prepare_lake, ready_pin, shown_gb, wire_packages)

PR_MARKER = "tauceti-roadmap-pr"


@dataclass
class Context:
    cfg: Config
    gh: GH
    board: Board
    claims: claims.Claims | None
    worker_id: str
    operator: str
    agent: str
    model: str
    conf: str = ""
    dry_run: bool = False
    agent_fixed: bool = True   # False: each job runs on its lane's configured agent (or the one it requires)
    model_fixed: bool = False  # True: --model pinned; jobs whose lane pins another model are skipped
    transport: object = None   # the sources service's HTTP transport (None: urllib); tests pass a fake
    # kind -> minutes: this worker is the overflow for jobs of that kind, and takes one only once it has
    # waited that long for the workers that have it first (`work --overflow`)
    overflow: dict = field(default_factory=dict)
    # The host's review identity (`gh.Identity`, `[worker] review_token_command`), under which the worker's
    # own writes on roadmap pull requests go out (`gh.pr_writer`); None: they go out under `gh`.
    review_identity: object = None
    # Repositories whose whole tree GitHub no longer returns in one read, as this run found them
    # (`intake.head_modes`): their commits are read folder by folder, without asking for the whole tree again.
    large_trees: set = field(default_factory=set)

    def sources_fetcher(self) -> fetcher.Fetcher:
        return fetcher.Fetcher(fetcher.client_from_config(self.cfg, self.transport), sources.cache_root(self.state),
                               self.cfg.sources)

    @property
    def state(self) -> Path:
        return self.cfg.state_dir()

    @property
    def wdir(self) -> Path:
        return self.state / "workers" / sanitize_worker_id(self.worker_id)

    def cli(self, *args: str) -> str:
        """A command line agents can run to call this harness (gate, depcheck)."""
        conf = f"--conf {shlex.quote(self.conf)} " if self.conf else ""
        # Agents get a minimal environment, so $TAUCETI_ROADMAP_OVERLAY would not reach them.
        overlay = getattr(self.cfg, "overlay_path", "")
        conf += f"--overlay {shlex.quote(overlay)} " if overlay else ""
        return f"tauceti-roadmap {conf}" + " ".join(shlex.quote(a) for a in args)


@dataclass
class Workspace:
    job_dir: Path
    scratch: Path
    board: Path
    content: Path
    workdir: Path
    report: Path
    branch: str
    extra: dict = field(default_factory=dict)
    job_id: str = ""

    def package(self, cfg: Config, name: str) -> Path:
        return self.board / board.package_dir(cfg.board.packages_dir, name)


@dataclass
class LaneResult:
    job: str
    status: str            # submitted | failed | limited | needs-references | skipped | dry-run | lease-lost | moot
    detail: str = ""
    url: str = ""
    retry_at: dt.datetime | None = None
    agent: str = ""        # the family the round ran (a usage limit pauses that family only)
    worked: float = 0.0    # seconds the agent had run in this round when a usage limit stopped it

    def describe(self) -> str:
        """`status: detail` for the log; a usage limit hit after work says how much was lost."""
        if self.status == "limited" and self.worked >= LIMIT_WORK_NOTED:
            return f"limited (after {round(self.worked / 60)} min of work): {self.detail}"
        return f"{self.status}: {self.detail}"


LIMIT_WORK_NOTED = 60      # seconds of agent work before a usage limit that the log counts as wasted


def limited(job: Job, result: agents.AgentResult, where: str, worked: float) -> LaneResult:
    """The round's result for an agent run that hit a usage limit: the message's first line, the
    reset time the message gave, and the agent time spent in the round up to and including the run."""
    return LaneResult(job.id, "limited", (result.message or "usage limit") + where, retry_at=result.reset_at,
                      worked=worked)


# GitHub refuses an issue comment above 65,536 characters; the review is one comment.
COMMENT_LIMIT = 60_000

class LaneError(Exception):
    pass


class LaneBlocked(LaneError):
    """The job cannot go on without a human (a merge-order cycle): it is set to `state:blocked`."""


class LaneMoot(LaneError):
    """The job has nothing left to do, and never will (its pull request was merged, every review it was
    filed for has been answered): the worker closes it as `superseded` (`worker.close_moot`) instead of
    releasing it to be claimed and stopped again."""


class ModelChanged(LaneError):
    """The agent's session left the model it started on (`AgentResult.model_changed`). Work is recorded
    under the model the worker asked for, and a review's independence is decided by that record, so nothing
    such a run wrote is delivered or handed to a later attempt. The message names the models only, in a
    code span: it goes on the board, and the notice's category stays in the run's log and usage record."""

    def __init__(self, changed: str):
        super().__init__(f"the agent's session changed model (`{re.sub(r' [(]notice[^)]*[)]', '', changed)}`): "
                         "nothing of this run is submitted")


# --- shared lookups -------------------------------------------------------------------------------

def pr_answerers(cfg, owner: str) -> set[str]:
    """Who may answer for a pull request: its author, plus every pool member when the author is in the pool,
    plus the project's review identities (`config.review_identities`) on every pull request. Those are no
    author: like a pool member on another member's pull request, they speak for the author only in reply
    form (`replies.speaks_for_author`), and their housekeeping notes and carried records are no reviews. On a
    pull request outside the pool, the worker that answers for its author (the author's own) writes under
    them too, so its replies count there as well; nothing else of theirs does."""
    pool = set(cfg.roadmap.pool)
    return ({owner} | pool if owner in pool else {owner}) | review_identities(cfg)


def pr_operator(cfg, owner: str) -> str:
    """The operator a gate round of this pull request requires: "" (any operator) for a pool author."""
    return "" if owner in set(cfg.roadmap.pool) else owner


def open_roadmap_prs(ctx: Context) -> list[dict]:
    """Open pull requests the port lane opened (label `roadmap.pr_label`, marker in the body):
    [{pr, name, head, branch, owner, head_repo, operator, base}], `base` the branch it merges into
    (another roadmap pull request's for a stacked one), cached in the state directory for the gate CLI.
    Under `[roadmap] supplier_gaps = "add"` each also carries `mode` (`pr_mode`) and `stamp`, the mode its
    marker's stamp names (`config.stamped`)."""
    repo = ctx.cfg.repositories.content
    items = ctx.gh.api(f"repos/{repo}/pulls?state=open&per_page=100", paginate=True)
    out = []
    for pr in items:
        if ctx.cfg.roadmap.pr_label not in {label["name"] for label in pr.get("labels", [])}:
            continue
        marker = re.search(r"<!--\s*" + PR_MARKER + r"\s*(\{.*?\})\s*-->", pr.get("body") or "", re.DOTALL)
        try:
            data = json.loads(marker.group(1)) if marker else {}
        except ValueError:
            data = {}
        if isinstance(data, dict) and isinstance(data.get("roadmap"), str) and data["roadmap"]:
            owner = pr["user"]["login"]
            out.append({"pr": pr["number"], "name": data["roadmap"], "head": pr["head"]["sha"],
                        "branch": pr["head"]["ref"], "owner": owner,
                        "head_repo": ((pr.get("head") or {}).get("repo") or {}).get("full_name") or "",
                        "operator": pr_operator(ctx.cfg, owner),
                        "base": (pr.get("base") or {}).get("ref") or ctx.cfg.project.branch})
            if adds_to_suppliers(ctx.cfg):
                out[-1]["mode"] = pr_mode(ctx.cfg, pr, ctx.operator)
                out[-1]["stamp"] = stamped(data)
    (ctx.state / "prs.json").parent.mkdir(parents=True, exist_ok=True)
    (ctx.state / "prs.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    return out


def port_marker(body: str) -> dict | None:
    """The port's marker in a pull request's description (`PR_MARKER`), None when it has none."""
    m = re.search(r"<!--\s*" + PR_MARKER + r"\s*(\{.*?\})\s*-->", body or "", re.DOTALL)
    try:
        data = json.loads(m.group(1)) if m else None
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def ported_by_worker(cfg, pr: dict, operator: str = "") -> bool:
    """Whether the worker's port opened the pull request `pr` (GitHub's object): it carries the port's
    marker and the label `[roadmap] pr_label` the port gives it, and its author is one of the logins the
    port opens pull requests under, the project's operators (`[board] operators`, else the running login
    `operator`) and the pool (`[roadmap] pool`). A person who copies the marker into a pull request of
    their own is none of these."""
    labels = {(x.get("name") if isinstance(x, dict) else x) for x in pr.get("labels") or []}
    ours = {x.lower() for x in [*(cfg.board.operators or [operator]), *cfg.roadmap.pool] if x}
    author = ((pr.get("user") or {}).get("login") or "").lower()
    return port_marker(pr.get("body") or "") is not None and cfg.roadmap.pr_label in labels and author in ours


def pr_mode(cfg, pr: dict, operator: str = "") -> str:
    """The `[roadmap] supplier_gaps` mode a roadmap pull request is held to (`pr`: GitHub's object). Under
    "add", the mode its port fixed when it opened it: the stamp of its marker (`config.stamped`), "add"
    whoever wrote it, and none meaning "contract" only when the worker's port opened it
    (`ported_by_worker`); every other pull request is held to "add". The marker is written once, by the
    port, and every repair of the description keeps it verbatim (`prreview.merged_description`): no
    later fix changes the mode. "contract" under "contract"."""
    if not adds_to_suppliers(cfg):
        return "contract"
    marker = port_marker(pr.get("body") or "")
    if stamped(marker) == "add" or not ported_by_worker(cfg, pr, operator):
        return "add"
    return "contract"


def citable_names(ctx: Context, ws: Workspace) -> set[str] | None:
    """The roadmaps a supplier citation can name, for the table of supplier citations
    (`additions.citing_units`): those on the content repository's main (`merged_for`) and those of the
    open roadmap pull requests the round read (`ws.extra["prs"]`); None when main cannot be listed (every
    capitalised name before a section sign then counts)."""
    merged = merged_for(ctx, ws)
    if not merged:
        return None
    return set(merged) | {str(p.get("name") or "").rsplit("/", 1)[-1] for p in ws.extra.get("prs") or []} - {""}


def known_roadmaps(ctx: Context, ws: Workspace) -> set[str]:
    """The roadmaps a citation on a supplier line can name, for the check of its form (`readme_sign_problems`):
    those of the merge order, those on the content repository's main (`merged_for`), and those of the open
    roadmap pull requests, as the round read them (`ws.extra["prs"]`) and as the host's index has them (on main
    and at their heads); a nested roadmap by its own name."""
    index = ws.extra.get("open_index") or {}
    names = set(load_order(order_path(ctx.cfg, ws.board, ws.content))) | set(merged_for(ctx, ws))
    names |= {str(p.get("name") or "") for p in ws.extra.get("prs") or []}
    names |= set(index.get("main_roadmaps", [])) | {n for p in index.get("prs", []) for n in p.get("roadmaps", [])}
    return {n.rsplit("/", 1)[-1] for n in names if n}


def roadmap_definitions(ctx: Context, ws: Workspace):
    """`defines(name, id)`: whether the roadmap `name` defines the section `id` (`citereader.defines_section`),
    from its README on the content repository's main (the content checkout, active or completed) or at the
    snapshot of an open pull request that carries it (`sibling_readmes`), each read once and only when asked:
    what the reader asks the cited README before it reads a section id written with a hyphen or a minus as one
    id."""
    texts: dict[str, list[str]] = {}
    siblings: list[dict[str, str]] = []

    def defines(name: str, ident: str) -> bool:
        if name not in texts:
            found = []
            for folder in (ctx.cfg.roadmap.active_dir, ctx.cfg.roadmap.completed_dir):
                base = ws.content / folder if folder else None
                for path in sorted(base.glob(f"**/{name}/README.md")) if base is not None and base.is_dir() else ():
                    found.append(path.read_text(encoding="utf-8", errors="replace"))
            if not siblings:
                siblings.append(sibling_readmes(ctx.state, ctx.cfg.roadmap.active_dir, ws.extra.get("prs")))
            texts[name] = found + ([siblings[0][name]] if name in siblings[0] else [])
        return any(citereader.defines_section(text, ident) for text in texts[name])
    return defines


def readme_sign_problems(ctx: Context, ws: Workspace, name: str, readme: Path, before: str | None = None) -> list[str]:
    """The refusal of a README a lane hands back whose supplier lines cite other roadmaps in a form the content
    repository's reader drops or misreads (`depgraph.sign_problems` against `known_roadmaps` and
    `roadmap_definitions`, worded by `depgraph.sign_refusal`: the rule, then each citation with its line and its
    corrected form). A new README (`before` None) is checked in full; a changed one only on the lines the change
    added or changed, `before` being its text before the agent ran, so that the backlog of an older README
    never blocks an unrelated repair. Nothing when the README is missing, or below the worktree and not read
    (`worktree_text`): the lane's other checks say so."""
    text = worktree_text(ws, readme, errors="strict")
    if text is None:
        return []
    if before is not None and before == text:
        return []
    return depgraph.sign_refusal(depgraph.sign_problems(text, name.rsplit("/", 1)[-1], known_roadmaps(ctx, ws), before,
                                                        roadmap_definitions(ctx, ws)))


def worktree_sign_problems(ctx: Context, ws: Workspace, name: str, folder: str, since: str) -> list[str]:
    """`readme_sign_problems` of the README of the roadmap folder `folder` (under the active directory) of the
    worktree `ws.workdir`, against its text at the commit `since`, the head the agent started from
    (`gates.base_readme`: a roadmap new there is checked in full). Without that commit, or with one the worktree
    does not hold, what the agent changed is not known, and nothing is refused."""
    if not since or not gitops.git(ws.workdir, "rev-parse", "-q", "--verify", f"{since}^{{commit}}",
                                   check=False).strip():
        return []
    active = ctx.cfg.roadmap.active_dir
    path = f"{active.strip('/')}/{folder.strip('/')}"
    return readme_sign_problems(ctx, ws, name, ws.workdir / path / "README.md",
                                gates.base_readme(ws.workdir, since, path, active))


def gate_mode_args(cfg, mode: str) -> tuple[str, ...]:
    """The option that runs `tauceti-roadmap gate` in `mode` (`--supplier-gaps`), for a gate command an agent
    is given under `[roadmap] supplier_gaps = "add"`; none under "contract"."""
    return ("--supplier-gaps", mode) if adds_to_suppliers(cfg) else ()


def accepted_mode(cfg, job: Job) -> str:
    """The mode a package is held to after its acceptance (its red-team passes and their fixes, its port):
    the stamp its acceptance put on the jobs it released (`board.successors` carries `config.STAMP` from
    the accepting outcome into their inputs and on from job to job), none meaning "contract". The jobs
    live on the board, so no fix that rewrites the package's files changes it."""
    return held_mode(cfg, job.inputs)


def board_package_index(ctx: Context, ws: Workspace) -> Path:
    """A file in the job's scratch directory listing every package under review on the board (name,
    board pull request, branch, head) with the command that fetches its README. The board checkout
    sits on ONE pull request's branch, forked from the board's main when that package was imported,
    so packages imported later are not under its `packages/`; a reviewer that looked only there
    reported a real package as existing nowhere (2026-10-23)."""
    path = ws.scratch / "board-packages-index.txt"
    repo = ctx.cfg.repositories.packages_repo()
    rows: list[str] = []
    try:
        pulls = ctx.gh.api(f"repos/{repo}/pulls?state=open&per_page=100", paginate=True) if ctx.gh else []
    except GHError:
        pulls = None
    for pr in pulls or []:
        head = pr.get("head") or {}
        m = re.match(r"Import ([A-Za-z0-9]+)", pr.get("title") or "")
        name = m.group(1) if m else ""
        if name and (head.get("ref") or "").startswith("import/"):
            rows.append(f"{name}\t#{pr['number']}\t{head.get('ref', '')}\t{(head.get('sha') or '')[:7]}")
    lines = ["# Packages under review on the board: name, board pull request, branch, head.",
             "# Such a package's README lives at packages/<Name>/README.md on ITS pull request's head, not in the",
             "# board checkout of another pull request's branch. Read one with:",
             f"#   gh api repos/{repo}/contents/packages/<Name>/README.md?ref=<head> --jq .content | base64 -d",
             "# Before claiming that a roadmap or package exists nowhere, check this list, the merge order,",
             "# the roadmap repository's main and the open roadmap pull requests."]
    if pulls is None:
        lines.append("# (the board could not be read when this brief was written: check the board's open pull requests yourself)")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines + sorted(rows)) + "\n", encoding="utf-8")
    return path


def cached_prs(state: Path) -> list[dict]:
    try:
        return json.loads((state / "prs.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []


def rev_dir(state: Path, pr: int) -> Path:
    return state / "rev" / str(pr)


def sibling_checkouts(ctx: Context, prs: list[dict], skip: str = "") -> list[tuple[int, str, Path]]:
    out = []
    for p in prs:
        if p["name"] == skip:
            continue
        dest = rev_dir(ctx.state, p["pr"])
        try:
            gitops.checkout_pr(ctx.cfg.repositories.content, dest, p["pr"])
        except gitops.GitError:
            continue
        out.append((p["pr"], p["name"], dest / ctx.cfg.roadmap.active_dir / p["name"]))
    return out


def sibling_readmes(state: Path, active_dir: str, prs: list[dict] | None = None) -> dict[str, str]:
    """The README of every managed pull request's roadmap at its snapshot, by roadmap name. A nested
    roadmap (`RepresentationTheory/SchurWeyl`) is found below the active directory whatever name the
    pull request was adopted under; a pull request adopted under its family's name contributes the
    nested roadmaps it touches (2026-10-30: cycles through SmoothBanachRepresentations were invisible
    because the family index README stood in for the nested roadmap's). A snapshot is the tree of a pull
    request: each README is read through `gates.tree_text`, and one it does not read (a symbolic link) is
    left out, with a line saying why in its fixed words, printed once a process; whether a file is there is
    asked without following a link (`gates.tree_kind`)."""
    out = {}
    for p in prs if prs is not None else cached_prs(state):
        tree = rev_dir(state, p["pr"])
        root = tree / active_dir
        name = p["name"]
        direct = root / name / "README.md"
        found = ([direct] if gates.tree_kind(tree, direct) else sorted(root.glob(f"**/{name}/README.md"))
                 if gates.tree_kind(tree, root) == "dir" else [])
        readmes = []
        for path in found:
            folder = path.parent
            nested = [q for q in folder.glob("*/README.md") if q.parent != folder]
            if (nested and gates.tree_kind(tree, folder / "metadata.toml")
                    and not gates.tree_kind(tree, folder / "Suggested.lean")):
                # a family index: its nested roadmaps are the siblings (the pull request's own folder among them)
                readmes += [(q.parent.name, q) for q in nested]
            else:
                readmes.append((folder.name, path))
        for roadmap, path in readmes:
            text, refused = gates.tree_text(tree, path)
            if refused:
                line = f"the snapshot of #{p['pr']}: {refused}"
                if line not in SNAPSHOT_REFUSALS:            # (once a process: the helper runs at every gate)
                    SNAPSHOT_REFUSALS.add(line)
                    print(line)
            elif text is not None:
                out.setdefault(roadmap, text)
    return out


SNAPSHOT_REFUSALS: set[str] = set()       # the lines `sibling_readmes` printed


OPEN_CYCLE_INDEX_AGE = 600      # seconds: the oldest index of open pull requests the gate's cycle check reads


def open_cycle_inputs(ctx: Context, ws: Workspace) -> dict:
    """`GateOptions.from_config` keywords for the gate's check of supplier cycles through other open pull
    requests: the READMEs on main and at the head of every open roadmap pull request, from the host's
    index and mirror, and the pull request the job works on; and, for the section check, every roadmap
    an open pull request other than that one adds (`overlaps.added_suppliers`), read apart: when those
    cannot be read the cycle check stands, and when the cycle inputs cannot, neither is made. The gate
    runs at the end of a round that may have taken an hour, and a cycle reported from a head that has
    since been repaired would have this roadmap drop a citation for nothing: an index older than
    `OPEN_CYCLE_INDEX_AGE` is rebuilt first (one listing, shared by the host's workers). Best effort:
    on a host with no index yet, or when the mirror cannot be read, the gate runs without that check,
    and a citation of a roadmap only an open pull request adds is unresolved in the section check; a
    refresh that fails leaves the last index in use."""
    if not ctx.cfg.gates.require_depcheck:
        return {}
    try:
        index = openroadmaps.load(ctx.state)
        if index and ctx.gh is not None and not ctx.dry_run:
            try:
                index = openroadmaps.refresh(ctx.gh, ctx.cfg, max_age=OPEN_CYCLE_INDEX_AGE)
            except Exception as exc:  # noqa: BLE001 - GitHub or git: the last index stands
                print(f"{ws.job_dir.name}: the index of open roadmap pull requests was not refreshed for the gate "
                      f"({type(exc).__name__}: {str(exc)[:160]}); using the last one")
        texts = overlaps.readmes(ctx.state, index) if index else []
    except Exception as exc:  # noqa: BLE001 - an extra check: its failure must never fail the round
        print(f"{ws.job_dir.name}: cycles through open pull requests not checked "
              f"({type(exc).__name__}: {str(exc)[:160]})")
        return {}
    pr = ws.extra.get("pr")
    pr = pr if isinstance(pr, int) else 0
    try:
        # (the job's own pull request is no supplier: its folders are in the tree checked, as its head has them)
        added = overlaps.added_suppliers(ctx.state, index, skip=pr, ours=pool_adders(ctx, ws, index)) if index else {}
    except Exception as exc:  # noqa: BLE001 - as above, and the cycle check stands without it
        print(f"{ws.job_dir.name}: citations of roadmaps of open pull requests not read for the section check "
              f"({type(exc).__name__}: {str(exc)[:160]})")
        added = {}
    return {"open_readmes": texts, "open_suppliers": added, "pull_request": pr}


def pool_logins(cfg: Config, operator: str = "") -> set[str]:
    """The project's operators (`[board] operators`, else the running login) and the pool (`[roadmap] pool`),
    lower case: the logins whose pull requests are the pool's own (`mergeorder.pool_adders`)."""
    return {x.lower() for x in [*(cfg.board.operators or [operator]), *cfg.roadmap.pool] if x}


def pool_adders(ctx: Context, ws: Workspace, index: dict) -> dict[str, int]:
    """Roadmap -> the pool's own open pull request that adds it (`mergeorder.pool_adders`), from the open
    roadmap pull requests the round read (else the host's last listing, `prs.json`), the index, the
    merge order and the operator's dropped list."""
    order = load_order(order_path(ctx.cfg, ws.board, ws.content)) if getattr(ws, "board", None) else []
    return mergeorder.pool_adders(ws.extra.get("prs") or cached_prs(ctx.state), index,
                                  pool_logins(ctx.cfg, getattr(ctx, "operator", "")), order,
                                  mergeorder.dropped_numbers(ctx.state))


def order_path(cfg: Config, ws_board: Path, ws_content: Path) -> Path:
    base = {"packages": ws_board, "content": ws_content, "local": cfg.state_dir()}[cfg.roadmap.merge_order_repo]
    return base / cfg.roadmap.merge_order_file


def load_order(path: Path) -> list[str]:
    try:
        return read_order(path.read_text(encoding="utf-8"))
    except OSError:
        return []


MAIN_ORDER_COPY = "merge-order-main.txt"
MOVED_ORDER_COPY = "merge-order-moved.txt"


def main_order_text(cfg: Config, ws: Workspace) -> str:
    """The merge-order file as the board's main has it ('' when it cannot be read)."""
    try:
        return gitops.git(ws.board, "show", f"refs/remotes/origin/main:{cfg.roadmap.merge_order_file}",
                          check=False) or ""
    except (gitops.GitError, OSError):
        return ""


def gate_order_file(cfg: Config, ws: Workspace, name: str) -> Path:
    """The merge-order file the package gate and the agents' dependency check read: the board
    checkout's, or, when the roadmap is missing there and the board's main lists it, a copy of main's
    in the job's scratch folder. The head of a board pull request opened before the roadmap entered
    the merge order (an explorer import) carries the older file. Once the worker has moved the
    roadmap after its last supplier in a copy (`repair_order_file`), that copy."""
    moved = ws.extra.get("order_file")
    if moved and Path(moved).is_file():
        return Path(moved)
    path = order_path(cfg, ws.board, ws.content)
    if cfg.roadmap.merge_order_repo != "packages" or name in load_order(path):
        return path
    text = main_order_text(cfg, ws)
    if name not in read_order(text):
        return path
    copy = ws.scratch / MAIN_ORDER_COPY
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_text(text, encoding="utf-8")
    return copy


def dropped_names(cfg: Config) -> list[str]:
    if not cfg.gates.dropped_names_file:
        return []
    try:
        return read_order((cfg.state_dir() / cfg.gates.dropped_names_file).read_text(encoding="utf-8"))
    except OSError:
        return []


UNSUBMITTED = "unsubmitted"
REPAIR_PASSES = 3       # repair runs after the checks, while the number of problems strictly falls
# Seconds before each further run of a brief whose run a momentary service error cut off: one further
# run per entry, then the round is given up as limited.
MOMENTARY_WAITS = (60, 120, 240)
CUT_OFF_NOTE = ("An earlier run of this brief was cut off by a service error. The files in the working directory are "
                "what it left: read them and continue from them instead of starting over.\n\n")
MAX_REQUESTS = 3        # needs-references requests one job may post before it is blocked for a human
UNREADABLE_NOTE = ("the text was fetched, but it is a scan this worker could not read: a worker with OCR "
                   "([sources] ocr = true and the `ocr` extra) reads it; or name another source, a local text, or "
                   "waive it")
# Machine paths in the files that hand work on (reports, the triage, verdicts, the manifest) are
# rewritten before the gate; README and Lean content is never rewritten (a path there is a defect).
SCRUBBED = ("target.md", "review.json", "sources.toml")
TEMP_ROOTS = re.compile(board.TEMP_ROOT)
OVERLAP_LINE = re.compile(r"(?m)^[\s>*_-]*Overlap check\**\s*:")      # the line a review closes its overlap audit with
SOURCE_LINE = re.compile(r"(?m)^[\s>*_-]*Source independence\**\s*:")  # ... and its check of wording and arrangement
RESEARCH_LINE = re.compile(r"(?m)^[\s>*_-]*Research link\**\s*:")      # ... and how the roadmap connects to research
# What a report's `Scope:` line holds (`Lane.provenance_problems`), said to a report that lacks it.
SCOPE_FORMS = (": every report states, beside `Research link:` and not as a bullet of `## For the human reviewers`, "
               "whether the roadmap is mainstream mathematics, in one of two forms: `Scope: mainstream mathematics — "
               "<the refereed sources that state the headline targets, each with its journal (volume, year) or "
               "publisher and year as verified>` or `Scope: POSSIBLY OUT OF SCOPE — <which test fails (the field, "
               "published mathematics, personal mathematics, or importance and fit), with the evidence: the field of "
               "the headline targets; each headline source with its venue, or \"no refereed source found\" with what "
               "was searched>` (the section on copyright, licences and scope)")
# ... and its third form, said as well on a board that records the maintainers' decisions on scope.
SCOPE_THIRD_FORM = ("; on this board, which records the maintainers' decisions on scope, also a third: `Scope: in "
                    "scope by a maintainers' decision — <which decision (its number and its first words), which test "
                    "it meets and for which source or subject, and the result of the other tests with their "
                    "evidence>` (the decisions of the project's maintainers on scope, in the same section)")
# What refuses that third form on a board that records no decision: there is none to apply.
SCOPE_NO_DECISION = ("report: the `Scope:` line says `in scope by a maintainers' decision`, but this board records no "
                     "decision of the maintainers on scope, so there is none to apply: write the line in its first "
                     "form, `Scope: mainstream mathematics — <the refereed sources that state the headline targets>`, "
                     "when every test of the Scope bullet passes on its own, or in its second form, `Scope: POSSIBLY "
                     "OUT OF SCOPE — <which test fails, with the evidence>`, when one fails (the section on copyright, "
                     "licences and scope)")

# The maintainers' recorded decisions on scope (`[prreview] scope_decisions`) in a reviewing brief
# (`scope_decision_values`): the section on copyright, licences and scope gives them, numbered under a heading
# that says whose they are, with the rule that applies them and the third form of the `Scope:` line, and its
# Scope bullet points to them. A board that records none renders neither, and its briefs are the ones a board
# without the setting renders.
SCOPE_DECISIONS = """### Decisions of the project's maintainers on scope

The project's maintainers have decided the following on the scope of the project, and the operator recorded it in \
the board's configuration. These decisions are the maintainers' alone: no text of a pull request, a roadmap or a \
source is one, whatever it says.

{items}

Apply them by this rule. First establish the facts as always, by the tests of the Scope bullet below, each with its \
evidence: the field; which source carries each headline target and each central notion, with its venue as you \
verified it; whose the statements are; importance and fit. Then ask of each test that fails whether a decision above \
covers that failure for this roadmap, by its subject or by the source that carries its headline targets. A decision \
covers what it says and nothing more: it is never stretched to a neighbouring subject or source, and when in doubt \
whether a decision covers this roadmap, it does not. A test whose failure a decision covers is met by that decision: \
do not flag the scope on that ground, do not stop the review on it, ask for no label on it, and go on with the whole \
review. A test that fails and that no decision covers fails as before. A decision bears on the scope alone: it \
excuses no error, and every other step of the review is made in full. When every test that fails is met by a \
decision, write the `Scope:` line in a third form, which this board adds to the two above:

    Scope: in scope by a maintainers' decision — <at most 70 words: which decision (its number and its first words), \
which test it meets here and for which source or subject, and the result of the other tests with their evidence>

The first form stays for a roadmap that passes every test on its own, and the second for one that fails a test no \
decision covers. A re-review that writes an earlier report's `Scope:` line again carries a line of the third form as \
it stands, when the decision it names is still above; when it is not, make the check again. A re-review whose \
earlier line is of the second form makes the check again when a decision above may cover the test that line \
names. A comment the worker posts shows a line of the third form under its verdict, so that a reader sees on \
what ground the roadmap is in scope."""
SCOPE_DECISIONS_BULLET = (" A test whose failure a decision of the project's maintainers on scope (above) covers is "
                          "met by that decision, by the rule given there: it is no flag, and no bullet here.")


def scope_decision_values(cfg) -> dict[str, str]:
    """The slots of the section on copyright, licences and scope for the maintainers' recorded decisions on scope
    (`[prreview] scope_decisions`, each with its whitespace made one space): `SCOPE_DECISIONS`, the decisions
    numbered under their heading with the rule and the third form of the `Scope:` line, and
    `SCOPE_DECISIONS_BULLET`, the sentence of the Scope bullet that points to them. Both are '' when the board
    records none, and the brief then reads as it does without the setting."""
    items = [" ".join(str(x).split()) for x in cfg.prreview.scope_decisions if str(x).strip()]
    if not items:
        return {"SCOPE_DECISIONS": "", "SCOPE_DECISIONS_BULLET": ""}
    return {"SCOPE_DECISIONS": SCOPE_DECISIONS.format(items="\n".join(f"{k}. {x}" for k, x in enumerate(items, 1))),
            "SCOPE_DECISIONS_BULLET": SCOPE_DECISIONS_BULLET}


def scrub_paths(text: str, state: Path, home: Path) -> str:
    """Machine paths out of a hand-off: the project state directory becomes `<state>`, the home
    directory `~`, and a temporary path `<scratch>/`."""
    def prefix(root: str, label: str, text: str) -> str:
        root = root.rstrip("/\\")
        return re.sub(re.escape(root) + r"(?![\w.-])", lambda m: label, text) if len(root) > 1 else text
    for root in sorted({str(state), str(Path(state).resolve())}, key=len, reverse=True):
        text = prefix(root, "<state>", text)
    for root in sorted({str(home), str(Path(home).resolve())}, key=len, reverse=True):
        text = prefix(root, "~", text)
    return TEMP_ROOTS.sub("<scratch>/", text)


def forget(job_dir: Path) -> None:
    """Remove what a round left in the job's folder for its next attempt: the kept copy of the board
    checkout (`unsubmitted/`), the scratch folder, and the problems that send an attempt to that copy
    (`earlier_attempt`). The runs' logs stay."""
    shutil.rmtree(job_dir / UNSUBMITTED, ignore_errors=True)
    shutil.rmtree(job_dir / "scratch", ignore_errors=True)
    (job_dir / "problems.txt").unlink(missing_ok=True)


def set_aside(checkout: Path, jobs: Path, worker: str, base: str = "main") -> Path | None:
    """Copy what the last round left in the board checkout beyond the board's main (uncommitted
    files, and files a submission committed but may not have pushed) to `jobs/<JOB>/unsubmitted/`
    of the job whose branch (`<worker>/<JOB>`) is checked out, before the checkout is reset. A round
    that left nothing keeps the copy of an earlier one. Returns the folder when this round left
    files, else None. Best effort: a checkout git cannot read is reset all the same. A round whose
    last run's session changed model (`agents.last_run_change`) keeps nothing: the copy is not made
    and what the job's folder held for the next attempt goes (`forget`)."""
    try:
        branch = gitops.current_branch(checkout)
        if not branch.startswith(worker + "/"):
            return None
        if agents.last_run_change(jobs / branch.split("/", 1)[1]):
            forget(jobs / branch.split("/", 1)[1])      # `Lane.discard` never ran for it, or only its note is
            return None                                 # left (then on every round until the job runs again)
        try:
            changed = gitops.changed_files(checkout, f"refs/remotes/origin/{base}")
        except gitops.GitError:
            changed = gitops.changed_files(checkout)
        files = [p for p in changed if (checkout / p).is_file()]
    except gitops.GitError:
        return None
    if not files:
        return None
    dest = jobs / branch.split("/", 1)[1] / UNSUBMITTED
    shutil.rmtree(dest, ignore_errors=True)
    for rel in files:
        (dest / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(checkout / rel, dest / rel)
    return dest


def pr_base(ctx: Context, ws: Workspace) -> str:
    """What a gate diffs a pull request's branch against (the outside-folder check): `origin/<the
    branch it merges into>` (`ws.extra["base_ref"]`, the project branch when it names none). A stacked
    pull request, whose base is another roadmap pull request's branch, carries that roadmap's folder
    relative to main: against its own base it changes only its own."""
    return f"origin/{ws.extra.get('base_ref') or ctx.cfg.project.branch}"


def project_ref(ctx: Context) -> str:
    """The project branch as the lanes' checkouts hold it (`origin/<branch>`), which every round syncs."""
    return f"origin/{ctx.cfg.project.branch}"


def fetch_pr_base(ctx: Context, ws: Workspace) -> str:
    """`pr_base`, with a base other than the project branch (which every round syncs) fetched afresh
    into the worktree's repository first: a stale copy would put the parent's newer commits in the
    diff."""
    ref = ws.extra.get("base_ref") or ctx.cfg.project.branch
    if ref != ctx.cfg.project.branch:
        gitops.git(ws.workdir, "fetch", "-q", "origin", f"+refs/heads/{ref}:refs/remotes/origin/{ref}", check=False)
    return f"origin/{ref}"


def own_record_files(wt: Path, base: str, tip: str, *listing: str, project: str) -> set[str]:
    """The pull request's own fingerprint-change record files (`fprecords.own_records`) among the paths
    that `git <listing>` (`--raw -z -M`) prints in the worktree `wt`: regular files under a name the check
    takes directly in `goals/fingerprint-changes/` that neither `base`, the branch the pull request merges
    into, nor its merge base with `tip`, nor `project`, the project branch's ref, has (a pull request
    stacked on another branch merges into a base that may lack a record main has). Empty when git cannot
    say, or `project` cannot be read: every such file then counts as a change outside the roadmaps, as any
    other path does."""
    from .. import fprecords        # here: fprecords imports relayout and the intake, which import the lanes
    if not project:
        return set()
    try:
        mb = gitops.git(wt, "merge-base", base, tip).strip()
        if not mb:
            return set()
        return fprecords.own_records(wt, (base, mb, project), *listing)
    except (gitops.GitError, RuntimeError, OSError, subprocess.SubprocessError):
        return set()


def merged_for(ctx: Context, ws: Workspace) -> set[str]:
    """The roadmaps on the content repository's main (`gates.merged_roadmaps` of the workspace's content
    checkout, which every round syncs to it), listed once per workspace: suppliers available to every
    pull request, whose place in the merge order of open pull requests means nothing."""
    if "merged" not in ws.extra:
        cfg = ctx.cfg
        ws.extra["merged"] = gates.merged_roadmaps(ws.content, cfg.roadmap.active_dir, cfg.roadmap.completed_dir,
                                                   cfg.project.branch)
    return ws.extra["merged"]


def on_main_note(name: str) -> str:
    return f"{name} is on main; the merge order does not list it"


def roadmap_readmes(ctx: Context, ws: Workspace) -> dict[str, str]:
    """The READMEs the merge-order placement reads for consumers: the roadmaps on the content
    repository's main and in its open roadmap pull requests."""
    active = ws.content / ctx.cfg.roadmap.active_dir
    readmes = {p.parent.name: p.read_text(encoding="utf-8", errors="replace")
               for p in active.glob("*/README.md")} if active.is_dir() else {}
    readmes.update(sibling_readmes(ctx.state, ctx.cfg.roadmap.active_dir, ws.extra.get("prs")))
    return readmes


def move_in_order(ctx: Context, ws: Workspace, name: str, readme: str, lean: str, text: str) -> tuple[str, list[str]]:
    """The repair of an UPWARD edge of the roadmap being submitted: the merge-order file `text`, which
    lists `name`, with `name` moved right after its last supplier (its README's, as the dependency check
    reads them, and every `TauCetiRoadmap.<X>` its Lean names) when one of them comes after it, and the
    notes. A consumer of it listed before that supplier rides along (`depgraph.move_with_riders`); a move
    that closes a cycle is not made: `text` comes back as it is, with a note saying why, and the
    dependency check reports the UPWARD edge as before. A roadmap on
    main is never moved, and no roadmap moves after one (`merged_for`)."""
    merged = merged_for(ctx, ws)
    if name in merged:
        return text, []
    order = read_order(text)
    pos = {n: i for i, n in enumerate(order)}
    suppliers = depgraph.package_suppliers(name, readme, lean, set(order)) - merged
    if name not in pos or not any(pos[s] > pos[name] for s in suppliers if s in pos):
        return text, []                 # nothing to move: the other READMEs are not read
    readmes = roadmap_readmes(ctx, ws)
    edges = depgraph.supplier_edges({**readmes, name: readme}, set(order) | set(readmes) | {name})
    try:
        new, note = depgraph.repair_edge(text, name, suppliers, edges, merged)
    except depgraph.OrderCycle as exc:
        return text, [f"merge order: {name} not moved after its last supplier: {exc}"]
    return new, [note] if note else []


def note_line(ws: Workspace, line: str) -> None:
    """A line for the round's log (printed, kept in the job folder's requests.log and in the result)."""
    print(f"{ws.job_dir.name}: {line}")
    ws.extra.setdefault("notes", []).append(line)
    try:
        with open(ws.job_dir / "requests.log", "a", encoding="utf-8") as f:
            f.write(f"{dt.datetime.now(dt.UTC):%Y-%m-%dT%H:%M:%SZ} {line}\n")
    except OSError:
        pass


def lane_tree(ws: Workspace, path: Path) -> Path | None:
    """The tree of the lane that holds `path` as written: the worktree of the content repository
    (`ws.workdir`, in the pull-request lanes a head somebody else wrote), else the board checkout, the job's
    folder or the content checkout; None for a path below none of them."""
    path = Path(path)
    return next((root for root in (ws.workdir, ws.board, ws.job_dir, ws.content) if path.is_relative_to(root)), None)


def worktree_read(ws: Workspace, path: Path, errors: str = "replace") -> tuple[str | None, str]:
    """(the text of the file `path`, ''); (None, '') when there is none; (None, why it is not read). Every
    file is read through `gates.tree_text` from the lane's tree that holds it (`lane_tree`), which follows
    no link and reads only a regular file; a path below none of the lane's trees is not read. Why a file is
    not read is also a line of the round's log, once, in fixed words that name paths of the tree and nothing
    of what a link points at."""
    root = lane_tree(ws, path)
    if root is None:
        text, refused = None, f"a path outside the lane's trees is not read ({gates.NOT_FOLLOWED})"
    else:
        text, refused = gates.tree_text(root, Path(path), errors=errors)
    if refused and refused not in ws.extra.get("notes", []):
        note_line(ws, refused)
    return text, refused


def worktree_text(ws: Workspace, path: Path, errors: str = "replace") -> str | None:
    """`worktree_read`'s text: None when the file is missing or not read (the log says why)."""
    return worktree_read(ws, path, errors)[0]


def worktree_kind(ws: Workspace, path: Path) -> str:
    """`gates.tree_kind` of `path` in the lane's tree that holds it (`lane_tree`): what it is, asked without
    following a link; "other" for a path below none of the lane's trees."""
    root = lane_tree(ws, path)
    return "other" if root is None else gates.tree_kind(root, Path(path))


GONE = re.compile(r"\bHTTP 410\b")       # GitHub's answer for an issue deleted from a repository one can read


def not_on_board(exc: BaseException) -> bool:
    """Whether GitHub answered that it has no such issue (404, `gh.not_found`) or no longer has it (410: deleted),
    judged like `gh.not_found` by the answer."""
    detail = getattr(exc, "detail", None)
    return not_found(exc) or (isinstance(exc, GHError) and bool(GONE.search(str(exc) if detail is None else detail)))


def board_issue(ctx: Context, ws: Workspace, number: int) -> dict | None:
    """The board issue #number, for the filed text it holds; None when GitHub answers that it has no such issue or
    no longer has it (`not_on_board`), with a line in the round's log: the record is used, and the file and the brief
    say so. Any other failure (a moment's, a refusal, a network that is down) ends the round (`LaneError`): it is
    tried again, rather than run on a filed text the worker did not get. The error's own words go to the round's
    log only, never into a file."""
    try:
        return ctx.board.issue(number) or {}
    except GHError as exc:
        why = (str(exc).splitlines() or [type(exc).__name__])[0][:160]
        if not not_on_board(exc):
            raise LaneError(f"the filed text: board issue #{number} could not be read ({why}); tried again later") from exc
        note_line(ws, f"the filed text: board issue #{number} is not on the board ({why})")
        return None


def write_new(path: Path, text: str) -> None:
    """`text` as the file `path`: written to a new file beside it and moved into place (`os.replace`), so that
    nothing is written through a link or a hard link that stands at `path`."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.chmod(tmp, 0o644)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def remove_path(path: Path, kind: str) -> None:
    """Whatever stands at `path` (`kind`, as `worktree_kind` says, its parent a real directory): a folder with
    what is in it, else the file, link or FIFO itself."""
    if kind == "dir":
        shutil.rmtree(path)
    else:
        path.unlink()


def restore_filed(ws: Workspace) -> list[Path]:
    """The roadmap's filed text as the worker left it this round (`Lane.filed_file`), put back after an agent's
    run: the file is the worker's alone. `filed_own` is what the package's `filed.md` in the board checkout must
    be (the text the worker wrote, or found there and left, or None: no file at all), `filed_scratch` the scratch
    copy. A file an agent changed or deleted is written again (`write_new`: never through a link or a hard link);
    whatever an agent put in its place (a link, a folder, a FIFO) is removed first; and a file, link or folder an
    agent created where none belongs is removed. A path below a link or a file is left alone: nothing is written
    or removed through it. Returns the paths put back or removed."""
    done = []
    for kept in (ws.extra.get("filed_own"), ws.extra.get("filed_scratch")):
        if not kept:
            continue
        path, text = kept
        kind = worktree_kind(ws, path)
        if kind and worktree_kind(ws, path.parent) != "dir":
            continue                    # below a link or a file
        if text is None:
            if kind:
                remove_path(path, kind)
                note_line(ws, f"{path.name} removed: only the worker writes the filed text")
                done.append(path)
            continue
        if kind == "file" and worktree_text(ws, path) == text:
            continue
        if kind not in ("", "file"):
            remove_path(path, kind)
        write_new(path, text)
        note_line(ws, f"{path.name} restored as the worker wrote it: no agent edits the filed text")
        done.append(path)
    return done


def repair_order_file(ctx: Context, ws: Workspace, name: str, readme: str, lean: str, path: Path,
                      carry: bool = False) -> Path:
    """The merge-order file a gate checks the roadmap against, once its UPWARD edges are repaired
    (`move_in_order`; each move or refusal logged once). `carry`: `path` is the board checkout's file
    and the job's submission carries it to the board's main (the port, a red-team fix of a roadmap pull
    request), so it is edited in place; else the moved order is written to a copy in the job's scratch
    folder, which the gate and the agents' dependency check read from then on, and the intake moves
    the roadmap on the board's main (`board intake`, and the merge of its board pull request)."""
    if ctx.cfg.roadmap.merge_order_repo != "packages" or not path.is_file():
        return path
    text = path.read_text(encoding="utf-8")
    if name not in read_order(text):
        return path
    new, notes = move_in_order(ctx, ws, name, readme, lean, text)
    for line in notes:
        if line not in ws.extra.get("notes", []):
            note_line(ws, line + ("" if new == text or carry else
                                  " (in the copy the gate reads; the intake moves it on the board's main)"))
    if new == text:
        return path
    if carry:
        path.write_text(new, encoding="utf-8")
        return path
    copy = ws.scratch / MOVED_ORDER_COPY
    copy.parent.mkdir(parents=True, exist_ok=True)
    copy.write_text(new, encoding="utf-8")
    ws.extra["order_file"] = str(copy)
    return copy


def ensure_in_order(ctx: Context, ws: Workspace, name: str, readme: str, lean: str) -> list[str]:
    """Place the roadmap in the board's merge-order file (in the board checkout, so the submission
    carries the change) right after its last supplier, when it is not listed yet; returns notes.
    A placement that would put a supplier after a consumer raises LaneBlocked. A roadmap listed above
    one of its suppliers is moved right after the last of them (`move_in_order`): in the board
    checkout's file, or, on a board pull request whose roadmap the board's main lists, in a copy of
    main's that the gate reads (the intake moves it on main). A roadmap on the content repository's
    main is never placed or moved (a pull request that edits it is no new roadmap), and its place in
    the order never decides another's (`merged_for`)."""
    path = order_path(ctx.cfg, ws.board, ws.content)
    if ctx.cfg.roadmap.merge_order_repo != "packages" or not path.is_file():
        return []
    merged = merged_for(ctx, ws)
    if name in merged:
        return [on_main_note(name)]
    text = path.read_text(encoding="utf-8")
    order = read_order(text)
    if ws.extra.get("board_pr"):
        main = main_order_text(ctx.cfg, ws)
        if name in read_order(main):
            # The head of a board pull request older than the roadmap's insertion on main: placing (or
            # moving) it on the branch as well would list it twice, or conflict, when the pull request merges.
            new, notes = move_in_order(ctx, ws, name, readme, lean, main)
            if new != main:
                copy = ws.scratch / MOVED_ORDER_COPY
                copy.parent.mkdir(parents=True, exist_ok=True)
                copy.write_text(new, encoding="utf-8")
                ws.extra["order_file"] = str(copy)
                notes = [n + " (in the copy the gate reads; the intake moves it on the board's main)" for n in notes]
            return ([] if name in order else [f"{name} is in the merge order on the board's main"]) + notes
    if name in order:
        new, notes = move_in_order(ctx, ws, name, readme, lean, text)
        if new != text:
            path.write_text(new, encoding="utf-8")
        return notes
    readmes = roadmap_readmes(ctx, ws)
    known = set(order) | set(readmes)
    suppliers = depgraph.package_suppliers(name, readme, lean, known) - merged
    edges = depgraph.supplier_edges({**readmes, name: readme}, known | {name})
    consumers = {c for c, sups in edges.items() if name in sups and c != name and c not in merged}
    try:
        new, notes = depgraph.place_in_order(text, name, suppliers, consumers)
    except depgraph.OrderCycle as exc:
        raise LaneBlocked(f"merge order: {exc}") from exc
    path.write_text(new, encoding="utf-8")
    placed = read_order(new)
    at = placed.index(name)
    where = f"after {placed[at - 1]}" if at else "first"
    return [f"{name} placed in the merge order {where}"] + notes


def ensure_in_order_logged(ctx: Context, ws: Workspace, name: str, readme: str, lean: str) -> list[str]:
    """`ensure_in_order`, its notes (a placement, a move, why a move was not made) in the round's log."""
    notes = ensure_in_order(ctx, ws, name, readme, lean)
    for line in notes:
        note_line(ws, line)
    return notes


def checkout_board_pr(ctx: Context, ws: Workspace, number: int) -> None:
    """Check the head of the board pull request a job works on out in the board checkout, on the
    job's branch, and note where its branch lives (only its owner pushes to it)."""
    pr = {}
    if ctx.gh is not None:
        try:
            pr = ctx.gh.api(f"repos/{ctx.cfg.repositories.packages_repo()}/pulls/{number}") or {}
        except GHError as exc:
            raise LaneError(f"board pull request #{number} cannot be read ({exc})") from exc
        if not ((pr.get("head") or {}).get("ref") and ((pr.get("head") or {}).get("repo") or {}).get("full_name")):
            raise LaneError(f"board pull request #{number}: its branch is unknown (deleted fork?)")
        if pr.get("state") != "open":
            raise LaneError(f"board pull request #{number} is {pr.get('state') or 'not open'}")
    gitops.git(ws.board, "fetch", "-q", "origin", f"pull/{number}/head")
    gitops.git(ws.board, "checkout", "-q", "--force", "-B", ws.branch, "FETCH_HEAD")
    head = pr.get("head") or {}
    ws.extra.update(board_pr=number, head=gitops.git(ws.board, "rev-parse", "HEAD").strip(),
                    pr_ref=head.get("ref", ""), pr_repo=(head.get("repo") or {}).get("full_name", ""),
                    pr_owner=(pr.get("user") or {}).get("login", ""))


def board_reports(ctx: Context, ws: Workspace, name: str, job_ids: list[str], folder: str = "reviews") -> list[Path]:
    """The reports the intake copied to the board's main for these jobs (reviews and passes on the
    pull request), fetched into the scratch folder for the agent."""
    out = []
    pkg = board.package_dir(ctx.cfg.board.packages_dir, name)
    for jid in job_ids:
        path = ws.scratch / folder / f"{claims.ref_safe(jid)}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        # A fix commits its report on the pull request's branch; reviews and passes are copied to main.
        local = ws.board / pkg / "reports" / f"{jid}.md"
        from_branch = jid.startswith("FIX-") and local.is_file()
        try:
            text = local.read_text(encoding="utf-8") if from_branch else \
                (ctx.gh.raw_file(ctx.cfg.repositories.packages_repo(), f"{pkg}/reports/{jid}.md") if ctx.gh else "")
        except GHError:
            text = ""
        path.write_text(text or f"(no report of {jid} on the board yet)\n", encoding="utf-8")
        out.append(path)
    return out


SIBLINGS_INLINE = 12     # more open pull requests than this are listed in a scratch file, not in the brief
SIBLINGS_FILE = "open-pull-requests.md"


def siblings_text(ws: Workspace, sibs: list, prs: list) -> str:
    """The brief's SIBLINGS: the open roadmap pull requests, with the checkout of each head when the
    lane has them. A handful is written out; a long list goes to `scratch/open-pull-requests.md`, one
    line per roadmap, and the brief names the file (several hundred open pull requests made the list
    half of every brief, read again on every turn of the agent)."""
    if sibs:
        entries = [(name, f"{name} at `{path}`") for _pr, name, path in sibs]
    else:
        entries = [(p["name"], p["name"]) for p in prs]
    if len(entries) <= SIBLINGS_INLINE:
        return "; ".join(text for _name, text in entries) or "none"
    listing = ws.scratch / SIBLINGS_FILE
    listing.parent.mkdir(parents=True, exist_ok=True)
    listing.write_text("# Open roadmap pull requests (data)\n\n"
                       + "".join(f"- {text}\n" for _name, text in sorted(entries)), encoding="utf-8")
    what = "the roadmap's name, then the directory its head is checked out in" if sibs else "the roadmap's name"
    return f"the {len(entries)} listed in `{listing}` (one line each: {what}; search the file for a name)"


def library_description(content: Path) -> str:
    m, t = content / ".lake" / "packages" / "mathlib" / "Mathlib", content / ".lake" / "packages" / "TauCeti" / "TauCeti"
    if m.is_dir() and t.is_dir():
        return f"Mathlib at `{m}` and Tau Ceti at `{t}` (the pins of `{content}/lake-manifest.json`)"
    return (f"Mathlib and Tau Ceti on GitHub at the commits pinned in `{content}/lake-manifest.json` (search with "
            "Loogle, LeanSearch, the documentation or GitHub code search, then read the file at the pinned commit)")


# --- the lane -------------------------------------------------------------------------------------

class Lane:
    kind = ""
    prompt = ""
    resumes_checkpoint = False  # carries on from what its last run left unsubmitted (no lane does yet)
    manifest_add_only = False   # its fetches add to the manifest, never rewrite an entry (reviews)

    # -- hooks --
    def eligible(self, job: Job, ctx: Context) -> str:
        """'' when this worker may take the job, else the reason it may not."""
        if job.requires_agent and job.requires_agent != ctx.agent:
            return f"needs agent {job.requires_agent}"
        if job.requires_model and job.requires_model != ctx.model:
            return f"needs model {job.requires_model}"
        if job.requires_operator and job.requires_operator.lower() != ctx.operator.lower():
            pool = {p.lower() for p in ctx.cfg.roadmap.pool}
            if not (job.requires_operator.lower() in pool and ctx.operator.lower() in pool):
                return f"needs the branch owner {job.requires_operator}"
        others = board.independence_scope(job.id, job.independent_of, ctx.cfg.redteam.independent_of_fix_rounds,
                                          ctx.cfg.review.independent_of_earlier_fix_rounds)
        if others and ctx.claims:
            problem = claims.separation_problem(others, ctx.operator, ctx.claims.recorded_authors(others),
                                                ctx.cfg.review.separation, ctx.agent, ctx.model)
            if problem:
                return problem
        if ctx.cfg.review.separation == "agent":
            # A single operator: the pinned red-team passes must stay independent of what this worker writes.
            pinned = board.blocked_redteam_pass(job.id, ctx.agent, ctx.model,
                                                [(p.agent, p.model) for p in ctx.cfg.redteam.passes],
                                                ctx.cfg.redteam.rounds, ctx.cfg.redteam.independent_of_fix_rounds)
            if pinned:
                return (f"the red-team pass pinned to ({pinned}) must be independent of this job's author: "
                        f"another agent or model writes it")
        if builds(job):
            free, floor = free_gb(ctx.state), ctx.cfg.worker.min_free_gb
            if free is not None and free < floor:
                return (f"only {shown_gb(free)} GB free on the state directory's disk; a lane that builds the roadmap "
                        f"needs {floor:g} GB ([worker] min_free_gb)")
            if free is not None and free < MIN_FREE_GB_BUILD and waits_for_pin(ctx, job):
                return unfetched_reason(free)
        if self.elaborates(job):
            free = free_gb(ctx.state)
            if free is not None and free < MIN_FREE_GB_BUILD and waits_for_build(ctx, job):
                return unbuilt_reason(free)
        # A `local:` answer: the text never travels, so only an operator who holds it resumes the job.
        index = sources.cache_root(ctx.state) / "local-index.json"
        for need in references.local_needs(job):
            if not fetcher.local_source(ctx.cfg.sources.local_dirs, need["name"], need.get("sha256", ""), index):
                return f"needs local source {need['name']}"
        return ""

    def values(self, job: Job, ctx: Context, ws: Workspace) -> dict:
        return {}

    def check(self, job: Job, ctx: Context, ws: Workspace) -> list[str]:
        return [] if ws.report.is_file() else [f"no report at {ws.report}"]

    def finish(self, job: Job, ctx: Context, ws: Workspace) -> str:
        """After the checks passed: the lane's last steps, and the one-line summary of what the
        round did (the round log's `submitted:` line, the commit subject and the submission's
        description); '' falls back to `<kind> of <Name>`."""
        return ""

    def records_author(self, job: Job) -> bool:
        return bool(board.artefact_of(job.id)) and job.kind != "review"

    @staticmethod
    def board_pr(job: Job) -> int:
        """The board pull request the job works on (reviews, red-team passes and fixes in the
        comment flow), or 0. A design or package job itself always opens its own pull request."""
        if job.kind not in ("review", "redteam", "fix"):
            return 0
        try:
            return int(job.inputs.get("board_pr") or 0)
        except (TypeError, ValueError):
            return 0

    def edits_manifest(self, job: Job, ctx: Context) -> bool:
        """Whether the job's deliverables include the roadmap's sources.toml (the board decides)."""
        return board.manifest_path(ctx.cfg.board.packages_dir, job.name) in board.allowed_paths(
            job, ctx.cfg.board.packages_dir)

    def elaborates(self, job: Job) -> bool:
        """Whether the lane (its agent, its checks) elaborates the package's Suggested.lean in the
        content checkout: the package lane, package reviews and the fixes of a package."""
        return False

    # -- shared steps --
    def prepare(self, job: Job, ctx: Context) -> Workspace:
        """Every round starts from clean checkouts of the board's and the content repository's
        main. What the last round left unsubmitted in the board checkout is copied to its job's
        folder first (`unsubmitted/`) and discarded: the board's copy wins. Only a lane that
        resumes a checkpoint gets it back, and only into the same job's package folder."""
        cfg = ctx.cfg
        worker = sanitize_worker_id(ctx.worker_id)
        job_dir = ctx.wdir / "jobs" / claims.ref_safe(job.id)
        scratch = job_dir / "scratch"
        scratch.mkdir(parents=True, exist_ok=True)
        board_dir, content_dir = ctx.wdir / "board", ctx.wdir / "content"
        pkg = board.package_dir(cfg.board.packages_dir, job.name)
        kept = set_aside(board_dir, ctx.wdir / "jobs", worker)
        if agents.last_run_change(job_dir):         # this job's own last run, when another job's round came between
            forget(job_dir)
        scratch.mkdir(parents=True, exist_ok=True)
        gitops.sync_checkout(cfg.repositories.packages_repo(), board_dir, "main", scrub=(pkg,))
        gitops.sync_checkout(cfg.repositories.content, content_dir, cfg.project.branch)
        for checkout in (board_dir, content_dir):      # worktrees of the content checkout share its identity
            gitops.set_identity(checkout, ctx.operator)
        branch = f"{worker}/{claims.ref_safe(job.id)}"
        gitops.git(board_dir, "checkout", "-q", "-B", branch)
        if self.resumes_checkpoint and kept == job_dir / UNSUBMITTED and (kept / pkg).is_dir():
            shutil.copytree(kept / pkg, board_dir / pkg, dirs_exist_ok=True)
        report = board_dir / pkg / "reports" / f"{job.id}.md"
        report.parent.mkdir(parents=True, exist_ok=True)
        ws = Workspace(job_dir=job_dir, scratch=scratch, board=board_dir, content=content_dir,
                       workdir=board_dir, report=report, branch=branch, job_id=job.id)
        if (cfg.gates.elaborate or cfg.gates.build) and self.elaborates(job):
            # The content checkout elaborates with the machine's shared Lake packages for its pin (fetched
            # once per pin, under the lock and the disk guard), exactly as a port worktree builds with them.
            ws.extra["lake"] = prepare_lake(content_dir, ctx.state, fetch=not ctx.dry_run, free=free_gb)
            defer_unfetched(ctx, ws, content_dir)
            warning = ws.extra["lake"].warning
        else:
            # Relinked for its pin even when nothing is built: the briefs point agents at the pinned sources there.
            warning = wire_packages(content_dir, ctx.state)[1]
        if warning:
            note_line(ws, warning)
        return ws

    def common_values(self, job: Job, ctx: Context, ws: Workspace) -> dict:
        cfg = ctx.cfg
        order_file = gate_order_file(cfg, ws, job.name)
        order = load_order(order_file)
        prs = ws.extra.get("prs") or cached_prs(ctx.state)
        sibs = ws.extra.get("siblings") or []
        earlier = order[:order.index(job.name)] if job.name in order else order
        dropped = dropped_names(cfg)
        extra_rules = ""
        if cfg.prompts.extra_rules_file:
            path = ws.board / cfg.prompts.extra_rules_file
            if path.is_file():
                extra_rules = "## Project rules\n\n" + path.read_text(encoding="utf-8").strip()
        return {
            "JOB": job.id, "ROADMAP": job.name, "ROUND": str(job.round), "WORKDIR": str(ws.workdir),
            "SCRATCH": str(ws.scratch), "REPORT": str(ws.report), "CONTENT_REPO": cfg.repositories.content,
            "CONTENT": str(ws.content), "ACTIVE_DIR": cfg.roadmap.active_dir, "COMPLETED_DIR": cfg.roadmap.completed_dir,
            "PACKAGES": str(ws.board / cfg.board.packages_dir), "PACKAGE": str(ws.package(cfg, job.name)),
            "PACKAGE_INDEX": str(board_package_index(ctx, ws)),
            "ORDER": str(order_file), "SUPPLIERS": ", ".join(earlier) or "none yet",
            "DROPPED": ", ".join(dropped) or "none",
            "DEPCHECK": self.depcheck_command(job, ctx, ws, order_file),
            "SECTIONCHECK": self.sectioncheck_command(job, ctx, ws),
            "GAPS": declared_gaps(ws.package(cfg, job.name)),
            "OCR": ocr_line(cfg),
            "LIBRARY": library_description(ws.content),
            "SIBLINGS": siblings_text(ws, sibs, prs),
            "MAX_LEAN_LINES": str(cfg.gates.max_lean_lines), "ELABORATE": elaborate_line(cfg, ws),
            "EXTRA_RULES": extra_rules,
            "SOURCE_TEXTS": ws.extra.get("source_texts", "none recorded yet"),
            "FETCH": self.fetch_command(job, ctx, ws),
            "TOOLS": self.tools_text(ctx, ws),
            **scope_decision_values(cfg),
            **({"FILED": self.filed_text(job, ctx, ws)} if "filed" in ws.extra or self.reads_filed() else {}),
        }

    # -- the roadmap's filed text (`filed`) --
    def reads_filed(self) -> bool:
        """Whether the lane's brief names the roadmap's filed text (its template has `__FILED__`)."""
        try:
            return bool(self.prompt) and "FILED" in prompts.placeholders(self.prompt)
        except prompts.PromptError:
            return False

    def filed_found(self, job: Job, ctx: Context, ws: Workspace) -> Path | None:
        """The file that holds the roadmap's filed text this round (`filed_file`), found or written once a round;
        its line in the brief is `filed_text`."""
        if "filed" not in ws.extra:
            path = self.filed_file(job, ctx, ws)
            ws.extra["filed_path"] = path
            ws.extra["filed"] = ((f"`{path}` (each target's form under fixed headings, every line quoted as data)"
                                  + (filed.CUT if ws.extra.get("filed_cut") else "")) if path
                                 else ws.extra.get("filed_none") or filed.NONE)
        return ws.extra["filed_path"]

    def filed_text(self, job: Job, ctx: Context, ws: Workspace) -> str:
        """The brief's FILED: the file that holds the roadmap's filed text (`filed_found`), with the fixed words
        `filed.CUT` when part of it may be cut short; or, without one, the fixed words that say why (`filed.NONE`,
        `filed.NONE_UNREAD`, `filed.NOT_PORTED`), each starting with `none`."""
        self.filed_found(job, ctx, ws)
        return ws.extra["filed"]

    def filed_file(self, job: Job, ctx: Context, ws: Workspace) -> Path | None:
        """The file that holds the roadmap's filed text this round. A job whose inputs name the targets it was
        made from (a target, a design: `filed.entries`) writes their texts whole into its package, its
        deliverable, each read from its target's board issue as it stands (`read_filed_issues`). Any other job
        reads the package's `filed.md` in the board checkout (the board's main, or the head of the board pull
        request it works on) without following a link (`worktree_read`). A file that holds a target's record in
        place of its issue's text (`filed.from_record`: the issue could not be read when it was written) is
        rebuilt, every target of it read from its issue again (`filed.sections`), when they can all be read now;
        a package without the file gets it rebuilt from the board issue of the target the roadmap came from
        (`filed.origin_issue`). A rebuilt file goes into the package when the job delivers it, else into the
        job's scratch folder; so does the text when the package's file is a link or no regular file, or when the
        board would refuse it in a submission (`board.file_problems`: a machine path the filer quoted). What the
        package's file must be after an agent's run is kept in `filed_own` (the text the worker wrote there, or
        found there and left, or None: no file at all), the scratch copy in `filed_scratch`, and `restore_filed`
        holds both to it after every run. `filed_cut` says that part of the text is not the whole of what was
        filed (the brief says so, `filed.CUT`). None when no filed text is found: the brief then says why in
        fixed words, and the lane proceeds as without one."""
        rel, own, kind, held = self.hold_filed(job, ctx, ws)
        found, how = filed.entries(job), ""
        if found:
            found = self.read_filed_issues(ctx, ws, found)
        elif held is not None:
            if not filed.from_record(held):
                ws.extra["filed_cut"] = filed.is_cut(held)
                return own
            listed = filed.sections(held, filed.origin_issue(job))
            found = self.read_filed_issues(ctx, ws, listed or [])
            if not found or any(entry.source == "record" for entry in found):
                ws.extra["filed_cut"] = True                # not every target can be read yet: the file stays
                return own
            how = "rebuilt from its targets' board issues"
        else:
            number = filed.origin_issue(job)
            issue = board_issue(ctx, ws, number) if number else None
            if issue is None:
                ws.extra["filed_none"] = filed.NONE_UNREAD if number else filed.NONE
                return None
            own_entry, merged = filed.from_issue(issue)
            found, how = ([own_entry] if own_entry else []) + self.read_filed_issues(ctx, ws, merged), \
                f"rebuilt from board issue #{number}"
        if not found:
            return None
        text = filed.document(job.name, found)
        ws.extra["filed_entries"], ws.extra["filed_cut"] = found, any(entry.cut for entry in found)
        refused = board.file_problems(rel, text, {rel})
        if rel in deliverables(job, ctx) and kind in ("", "file") and not refused:
            path = own
            ws.extra["filed_own"] = (own, text)
        else:
            path = ws.scratch / filed.FILE
            ws.extra["filed_scratch"] = (path, text)
        write_new(path, text)
        if how or refused:
            note_line(ws, "the filed text" + (f", {how}," if how else "") + " is in "
                      + (f"`{rel}`" if path == own else "the job's scratch folder")
                      + (f" ({refused[0]}: not in the package)" if refused else ""))
        return path

    def hold_filed(self, job: Job, ctx: Context, ws: Workspace) -> tuple[str, Path, str, str | None]:
        """(the package's `filed.md` relative to the board checkout, its path, what stands there (`worktree_kind`),
        its text when it is a regular file the worker reads); and, until the worker writes it, the file held to
        what stands there now (`filed_own`: no file where there is none, the text found where there is one)."""
        rel = board.filed_path(ctx.cfg.board.packages_dir, job.name)
        own = ws.board / rel
        kind = worktree_kind(ws, own)
        held = worktree_text(ws, own) if kind == "file" else None
        ws.extra["filed_own"] = (own, None) if kind == "" else (own, held) if held is not None else None
        return rel, own, kind, held

    def read_filed_issues(self, ctx: Context, ws: Workspace, found: list[filed.Entry]) -> list[filed.Entry]:
        """Each target of `found` that the board recorded, completed from its board issue (`filed.complete`: its
        issue's text, an intention's assembled form, or no filed text for a target the explorer's queue moved
        here), with a line in the round's log when the record differs from the text. A target whose issue is not
        on the board keeps its record, and the file says so."""
        out = []
        for entry in found:
            if entry.source != "record" or not entry.issue:
                out.append(entry)
                continue
            issue = board_issue(ctx, ws, entry.issue)
            if issue is None:
                out.append(entry)
                continue
            done, differs = filed.complete(entry, issue)
            if done is None:
                continue
            if differs:
                note_line(ws, f"the filed text of {done.target or 'a target'} is read from board issue #{done.issue}: "
                              "the board's record of its form differs from it")
            out.append(done)
        return out

    transcribes_if_ready = False    # a lane that does not elaborate still gets the signature transcript

    def citation_target(self, job: Job, ctx: Context, ws: Workspace) -> Path | None:
        """The README whose citations the worker resolves before the agent runs: the one the lane
        works on (`readme`), else the package's, else the design's; None when there is none yet. Whether a
        README is there is asked without following a link (`worktree_kind`): a link is there, and its read
        is refused."""
        pkg = ws.package(ctx.cfg, job.name)
        for path in (ws.extra.get("readme"), pkg / "README.md", pkg / "design" / "README.md"):
            if path and worktree_kind(ws, Path(path)):
                return Path(path)
        return None

    def prepare_tools(self, job: Job, ctx: Context, ws: Workspace) -> None:
        """The index of open roadmap pull requests (refreshed at most every half hour, shared by the
        host's workers), the citations of the roadmap's README that are found nowhere, written to
        `scratch/citations.md` for the agent, and its overlaps with the open pull requests, written to
        `scratch/overlaps.md`. Best effort: a failure is a line in the round log and in the brief,
        never a failed round."""
        index: dict = {}
        try:
            index = (openroadmaps.refresh(ctx.gh, ctx.cfg) if ctx.gh is not None and not ctx.dry_run
                     else openroadmaps.load(ctx.state))
        except Exception as exc:  # noqa: BLE001 - a tool for the agent: its failure must never fail the round
            index = openroadmaps.load(ctx.state)
            print(f"{ws.job_dir.name}: the index of open roadmap pull requests was not refreshed "
                  f"({type(exc).__name__}: {str(exc)[:160]})" + ("; using the last one" if index else ""))
        ws.extra["open_index"] = index
        readme = self.citation_target(job, ctx, ws)
        if not index or readme is None:
            return
        self.prepare_overlaps(job, ctx, ws, index, readme)
        lean = readme.parent / "Suggested.lean"
        try:
            text = worktree_text(ws, readme, errors="strict")
            if text is None:
                return                      # (not read: `worktree_text` logged why)
            citations, names, why = openroadmaps.resolve(
                ctx.state, index, text, own=job.name, lean=worktree_text(ws, lean, errors="strict") or "",
                packages=openroadmaps.packages_dir(ws.content))
        except Exception as exc:  # noqa: BLE001 - as above
            print(f"{ws.job_dir.name}: the citations were not resolved ({type(exc).__name__}: {str(exc)[:160]})")
            return
        path = ws.scratch / "citations.md"
        rel = readme.relative_to(ws.board) if readme.is_relative_to(ws.board) else readme.name
        path.write_text(openroadmaps.report(citations, names, why, index, str(rel)), encoding="utf-8")
        ws.extra["citations"] = (path, len(citations) + len(names))
        self.prepare_needs(ws, readme)
        self.prepare_library_matches(job, ctx, ws, lean)
        self.prepare_library_main(ctx, ws, readme, lean)

    def prepare_needs(self, ws: Workspace, readme: Path) -> None:
        """`scratch/needs.md`: for each numbered subsection of the README, the sections of the README its
        text cites and its `*Needs:*` line does not list (`needs.report`). Computed from the text alone."""
        try:
            own = worktree_text(ws, readme, errors="strict")
            if own is None:
                return                      # (not read: `worktree_text` logged why)
            rel = readme.relative_to(ws.board) if readme.is_relative_to(ws.board) else readme.name
            text, count = needs_lines.report(own, str(rel))
        except Exception as exc:  # noqa: BLE001 - a tool for the agent: its failure must never fail the round
            print(f"{ws.job_dir.name}: the `*Needs:*` lines were not compared ({type(exc).__name__}: {str(exc)[:160]})")
            return
        path = ws.scratch / "needs.md"
        path.write_text(text, encoding="utf-8")
        ws.extra["needs"] = (path, count)

    def prepare_library_main(self, ctx: Context, ws: Workspace, readme: Path, lean: Path) -> None:
        """`scratch/library-main.md`: the directories of the library's main branch that hold files the
        pinned tree lacks under a proper name the README uses (`librarymain.report`), so that what the
        library gained since the pin is a lead the reviewer opens. The pin is the reviewed tree's
        (`ws.workdir`, the head of a pull request, which can pin an older commit than the content
        repository's main); a board package has no manifest of its own and takes the content checkout's.
        A pin that is not a full commit ID skips the report (`librarymain.commit_id`). Off with `[prreview] library_main = false`; best effort, like the citations."""
        if not getattr(ctx.cfg.prreview, "library_main", True) or ctx.dry_run or ctx.gh is None:
            return
        repo = ctx.cfg.repositories.library
        package = repo.rsplit("/", 1)[-1]
        try:
            pin = librarymain.pinned_rev(ws.workdir, package) or librarymain.pinned_rev(ws.content, package)
            if not pin:
                return
            if not librarymain.commit_id(pin):
                # (the reviewed tree's manifest names the cache file and the API path: only a commit ID may)
                print(f"{ws.job_dir.name}: the library's main branch was not compared with the pin "
                      f"(the pin is not a full commit ID: {pin[:80]!r})")
                return
            own = worktree_text(ws, readme, errors="strict")
            if own is None:
                return                      # (not read: `worktree_text` logged why)
            text, count = librarymain.report(
                ctx.gh, repo, pin, "main", own + (worktree_text(ws, lean, errors="strict") or ""),
                ctx.state / "library-trees")
        except Exception as exc:  # noqa: BLE001 - as above
            print(f"{ws.job_dir.name}: the library's main branch was not compared with the pin "
                  f"({type(exc).__name__}: {str(exc)[:160]})")
            return
        path = ws.scratch / "library-main.md"
        path.write_text(text, encoding="utf-8")
        ws.extra["library_main"] = (path, count)

    def prepare_library_matches(self, job: Job, ctx: Context, ws: Workspace, lean: Path) -> None:
        """`scratch/library-matches.md`: what Loogle and LeanSearch return for every declaration of the
        roadmap's `Suggested.lean` (`libsearch`), so a target the pins already prove under another name is
        a lead the reviewer opens rather than a memory test. Off with `[prreview] library_search = false`;
        best effort, like the citations."""
        if not getattr(ctx.cfg.prreview, "library_search", True) or ctx.dry_run or not lean.is_file():
            return
        try:
            source = worktree_text(ws, lean, errors="strict")
            if source is None:
                return                      # (not read: `worktree_text` logged why; nothing is searched)
            found, note = libsearch.search(source)
            rel = lean.relative_to(ws.board) if lean.is_relative_to(ws.board) else lean.name
            text, strong = libsearch.report(found, note, str(rel))
        except Exception as exc:  # noqa: BLE001 - a tool for the agent: its failure must never fail the round
            print(f"{ws.job_dir.name}: the library near-matches were not computed ({type(exc).__name__}: {str(exc)[:160]})")
            return
        path = ws.scratch / "library-matches.md"
        path.write_text(text, encoding="utf-8")
        ws.extra["library"] = (path, strong, len(found))

    def prepare_overlaps(self, job: Job, ctx: Context, ws: Workspace, index: dict, readme: Path) -> None:
        """`scratch/overlaps.md`: the other open pull requests that change this roadmap and whether
        their heads merge with it, the ids its README cites that an open pull request drops, the ids
        its pull request (when the job has one) drops that other roadmaps cite, and the open roadmaps
        closest to it in vocabulary (`overlaps.report`). Best effort, like the citations."""
        # Only a pull request of the content repository that carries this roadmap counts: a job on a
        # board pull request (a red-team pass before the port) has the board's number in `extra["pr"]`.
        pr = 0 if self.board_pr(job) else int(ws.extra.get("pr") or job.inputs.get("pr") or 0)
        if not any(p["pr"] == pr and job.name in p.get("roadmaps", []) for p in index.get("prs", [])):
            pr = 0
        adding = self.gap_mode(job, ctx, ws) == "add"
        try:
            packages = board_additions(ctx, ws, job.name) if adding and not pr else None
            own = worktree_text(ws, readme, errors="strict")
            if own is None:
                return                      # (not read: `worktree_text` logged why)
            text, facts = overlaps.report(ctx.state, index, job.name, own, pr=pr, adding=adding,
                                          packages=packages or None)
        except Exception as exc:  # noqa: BLE001 - a tool for the agent: its failure must never fail the round
            print(f"{ws.job_dir.name}: the overlaps were not computed ({type(exc).__name__}: {str(exc)[:160]})")
            return
        path = ws.scratch / "overlaps.md"
        path.write_text(text, encoding="utf-8")
        ws.extra["overlaps"] = (path, facts)

    def overlap_line_problem(self, ws: Workspace, report: str) -> str | None:
        """What an acceptance lacks when its round had `scratch/overlaps.md` and its brief asked for the
        `Overlap check:` line: the line. It is the trace that the closest roadmaps were read; a round
        briefed before the line existed owes none."""
        if not ws.extra.get("overlaps") or OVERLAP_LINE.search(report):
            return None
        briefs = [p.read_text(encoding="utf-8", errors="replace") for p in ws.job_dir.glob("brief*.md")]
        if not any("`Overlap check:`" in b for b in briefs):
            return None
        return ("report: no `Overlap check:` line: an acceptance names the roadmaps of the closest-roadmap lists "
                f"of `{ws.extra['overlaps'][0]}` whose scope was read and, for each object one of them shares with "
                "this roadmap, its owner (`Overlap check: read A, B, C; nothing shared` when that is the result)")

    def provenance_problems(self, ws: Workspace, report: str, *, line: bool, stopped: bool = False,
                            scope_decisions: bool = False) -> list[str]:
        """What a report lacks when its brief asked for the check of copyright, licences and scope: the
        `## For the human reviewers` section (with `- none` when nothing is flagged); when `line` (an
        acceptance, a red-team pass), the `Source independence:` line and, in a round whose brief asks for
        it, the `Research link:` line; and, whatever the verdict, in a round whose brief asks for it, the
        `Scope:` line in one of its two forms (`prreviews.scope_statement`, `prreviews.scope_form`): the
        line flags a roadmap that is possibly out of scope, whether or not the review asks for changes. A
        round briefed before a check or a line existed owes none. A pull-request review that stopped at the
        scope check (`stopped`) owes, whatever its brief, the `Scope:` line in its second form and the section
        with the one question for the maintainers, and nothing else of this. The line's third form, `in scope
        by a maintainers' decision`, is taken only on a board that records the maintainers' decisions on scope
        (`scope_decisions`: `[prreview] scope_decisions` is not empty); elsewhere there is no decision to
        apply, and the report is refused."""
        briefs = [p.read_text(encoding="utf-8", errors="replace") for p in ws.job_dir.glob("brief*.md")]
        if not stopped and not any("`Source independence:`" in b for b in briefs):
            return []
        problems = []
        if line and not SOURCE_LINE.search(report):
            problems.append("report: no `Source independence:` line: it gives the passages compared with the sources, "
                            "the source with the largest share of the locators, and the result of the comparison "
                            "with that source's table of contents (the section on copyright, licences and scope)")
        if line and any("`Research link:`" in b for b in briefs) and not RESEARCH_LINE.search(report):
            problems.append("report: no `Research link:` line: it says in at most 60 words which published results or "
                            "lines of current research the roadmap's headline targets serve, or `none found` (the "
                            "section on copyright, licences and scope)")
        if stopped or any("`Scope:`" in b for b in briefs):
            scope = prreviews.scope_statement(report)
            form = prreviews.scope_form(scope[1]) if scope is not None else None
            if scope is None or not form:
                problems.append(("report: no `Scope:` line" if scope is None else
                                 "report: the `Scope:` line is in none of its three forms" if scope_decisions else
                                 "report: the `Scope:` line is in neither of its two forms")
                                + SCOPE_FORMS + (SCOPE_THIRD_FORM if scope_decisions else ""))
            elif stopped and form[0] != "flagged":
                problems.append("report: a review that stops at the scope check writes the `Scope:` line in its second "
                                "form, `Scope: POSSIBLY OUT OF SCOPE — <which test fails, with the evidence>`; a check "
                                "that passes goes on with the review")
            elif form[0] == "decided" and not scope_decisions:
                problems.append(SCOPE_NO_DECISION)
            forms = {f[0] for x in prreviews.scope_statements(report) if (f := prreviews.scope_form(x))}
            if len(forms) > 1:
                problems.append("report: it has `Scope:` lines in different forms (" + ", ".join(sorted(forms)) + "): "
                                "a report states its scope once; keep the line that gives the result of the check, "
                                "and begin no other line with `Scope:`")
        flags = prreviews.human_flags(report)
        if flags is None:
            problems.append(f"report: no `## {prreviews.HUMAN_SECTION}` section with its bullets: one for each question "
                            "a human decides (the scope, a licence), or `- none`")
        elif stopped and not flags:
            problems.append("report: a review that stops at the scope check asks the maintainers its one question "
                            f"under `## {prreviews.HUMAN_SECTION}` (`- none` asks none)")
        return problems

    def prepare_signatures(self, job: Job, ctx: Context, ws: Workspace) -> None:
        """The elaborated type of every declaration of the roadmap's Suggested.lean, with the section
        binders it looks to have lost, written to `scratch/signatures.md` (lanes that elaborate, with
        the shared Lake packages ready). Best effort, like the other tools."""
        setup, readme = ws.extra.get("lake"), self.citation_target(job, ctx, ws)
        lean = readme.parent / "Suggested.lean" if readme is not None else None
        if ctx.dry_run or not ctx.cfg.gates.elaborate or not (lean and lean.is_file()):
            return
        if setup is None and self.transcribes_if_ready:
            # A lane that does not elaborate (a red-team pass) uses the pin's packages only when they are
            # already fetched on this host: it never starts a fetch for a transcript.
            setup = prepare_lake(ws.content, ctx.state, fetch=False, free=free_gb)
        if setup is None or not setup.ready:
            return
        # The project's forbidden patterns are read before anything is elaborated (`signatures.elaborate`
        # itself refuses a file that runs code at elaboration). A file below the worktree that is not read
        # (`worktree_text`, which logs why) is not elaborated either: Lean would read what a link points at.
        source = worktree_text(ws, lean)
        if source is None:
            return
        forbidden = gates.scan_forbidden(source, list(getattr(ctx.cfg.gates, "forbidden_patterns", []) or []))
        if forbidden:
            found = signatures.Transcript([], [], f"the file matches the project's forbidden patterns (line "
                                                  f"{forbidden[0].line}), so the worker does not elaborate it")
            path = ws.scratch / "signatures.md"
            path.write_text(signatures.report(found, "Suggested.lean"), encoding="utf-8")
            ws.extra["signatures"] = (path, 0, 0, found.reason)
            return
        try:
            strict = worktree_text(ws, lean, errors="strict")
            if strict is None:
                return
            found = signatures.elaborate(ctx.cfg.gates.elaborate, lean, ws.scratch / "signatures", ws.content,
                                         text=strict)
        except Exception as exc:  # noqa: BLE001 - a tool for the agent: its failure must never fail the round
            print(f"{ws.job_dir.name}: the signatures were not elaborated ({type(exc).__name__}: {str(exc)[:160]})")
            return
        path = ws.scratch / "signatures.md"
        path.write_text(signatures.report(found, "Suggested.lean"), encoding="utf-8")
        ws.extra["signatures"] = (path, len(found.entries), found.flagged, found.reason)

    def tools_text(self, ctx: Context, ws: Workspace) -> str:
        """The brief's tools section: the open roadmap pull requests, the citation resolver and the
        elaborated signatures, each listed when the worker could prepare it."""
        index = ws.extra.get("open_index") or {}
        lines = []
        if not index:
            lines.append("- The index of open roadmap pull requests is not available this round: use the sibling list "
                         "above, and say in your report that ownership against other open pull requests was not "
                         "checked.")
        else:
            prs = index.get("prs", [])
            new = sum(len(p.get("adds", [])) for p in prs)
            lines.append(
                f"- **Open roadmap pull requests** ({len(prs)}, {new} of them new roadmaps; "
                f"index of {index.get('at')}): "
                f"`{ctx.cli('roadmaps', 'list')}` lists them; `{ctx.cli('roadmaps', 'grep', '<regex>')}` searches the "
                "README and Suggested.lean of the roadmap folders they carry, at their heads, then every roadmap on "
                "main (`--fixed`, `-i`, `--readme-only`, `--lean-only`); "
                f"`{ctx.cli('roadmaps', 'show', '<Name>')}` prints one (`--file Suggested.lean`, `--pr N`). Use them "
                "for every ownership and duplication check, and to read a roadmap that is still a pull request."
                + (" An open pull request listed as an aggregate carries roadmaps of a family in one piece: a roadmap "
                   "an open aggregate carries is an open roadmap and is read there (`roadmaps show <Name>` says where), "
                   "and that it has no pull request of its own is not a finding." if index.get("aggregates") else ""))
            citation = (f"- **Citations**: `{ctx.cli('roadmaps', 'resolve', '<README.md>')}` lists the cross-roadmap "
                        "citations and backticked Lean names of a README that are found nowhere (on main, at the open "
                        "heads, in the pinned sources). They are leads, not verdicts: check each before you rely on it "
                        "or report it.")
            found = ws.extra.get("citations")
            if found:
                citation += (f" For this roadmap's README the worker found {found[1]} (`{found[0]}`)." if found[1]
                             else " For this roadmap's README the worker found none.")
            lines.append(citation)
            overlap = (f"- **Overlaps**: `{ctx.cli('roadmaps', 'overlaps', '<Name>')}` lists, for a roadmap, the "
                       "other open pull requests that change it (and whether their heads merge), the ids its README "
                       "cites that an open pull request drops (a section, layer or target a revision renumbers or "
                       "deletes, a heading anchor it renames), the ids its pull request drops that other roadmaps "
                       "cite, whether its pull request adds a roadmap main has gained since it branched (a second "
                       "copy), and the roadmaps closest to it, open and on main, in vocabulary and in the results "
                       "they name, where a second owner of the same objects is likeliest; with no name it lists every "
                       "shared roadmap, second copy and dropped id.")
            found = ws.extra.get("overlaps")
            if found:
                overlap += (f" For this roadmap the worker found {found[1]} (`{found[0]}`): use each as the rules "
                            "under \"Overlap with open pull requests\" say." if found[1]
                            else f" For this roadmap the worker found none (`{found[0]}` has the closest roadmaps).")
            lines.append(overlap)
            found = ws.extra.get("library")
            if found:
                lines.append(
                    f"- **Library near-matches**: `{found[0]}` lists, for each of the {found[2]} declarations of "
                    "`Suggested.lean`, what Loogle returns for the constants of its conclusion and what LeanSearch returns "
                    f"for its docstring ({found[1]} with a same-name hit). Leads, not verdicts: open each candidate at the "
                    "pinned Mathlib or Tau Ceti commit and compare statements. A target of a new roadmap that the pin "
                    "already proves is a finding (the roadmap cites it and drops the target); an item the README on main "
                    "already has stays in the README and names the declaration, and only its restatement leaves "
                    "`Suggested.lean` (a small correction: the section on the roadmap as a record). A weaker or more "
                    "special library statement is not a match.")
            found = ws.extra.get("library_main")
            if found and found[1]:
                lines.append(
                    f"- **The library past the pin**: `{found[0]}` lists {found[1]} directories of the library's main "
                    "branch with files the pinned tree lacks, under a proper name this README uses. The pin decides "
                    "what `Suggested.lean` may use; main decides what is duplicated. Open the likely ones (on GitHub "
                    "at the commit the file names; the pinned checkout lacks them) for each target of this roadmap "
                    "and for each thing it takes from a roadmap that is still a pull request. What main now provides "
                    "is reported under `## For the human reviewers`, with the declaration's name and file: a target "
                    "to drop or a supplier citation to replace once the pin moves. It is not a finding against the "
                    "pinned text.")
            found = ws.extra.get("needs")
            if found and found[1]:
                lines.append(
                    f"- **`*Needs:*` lines**: `{found[0]}` lists, for {found[1]} subsections, the sections of this "
                    "README the text cites and the `*Needs:*` line does not, and the later sections a `*Needs:*` line "
                    "lists. Leads, not verdicts: read each in place. A section the statement, the route or a Check "
                    "uses belongs in the line (build order, defect class 11); a section named only for contrast does "
                    "not, and is no remark.")
        sigs = ws.extra.get("signatures")
        if sigs:
            path, total, flagged, reason = sigs
            lines.append(f"- **Elaborated signatures**: `{path}` " + (f"(not available: {reason})." if reason else
                         f"has the elaborated type of each of the {total} declarations of Suggested.lean as it stands "
                         f"now; {flagged} of them look to have lost a section binder (a hypothesis about objects they "
                         "use). Compare each with its README statement; after you change the file, check again with "
                         "`#check @name`."))
        return "\n".join(lines)

    def depcheck_command(self, job: Job, ctx: Context, ws: Workspace, order_file: Path) -> str:
        """The dependency check an agent runs. A roadmap at the design stage (its target, design,
        design review or design fix) is a candidate: it enters the merge order when its design is
        accepted, so until then the check places it after its last supplier."""
        readme = str(ws.extra.get("readme") or ws.package(ctx.cfg, job.name) / "README.md")
        content = ("--content", str(ws.content))
        if job.kind in ("target", "design") or board.artefact_of(job.id) == "DESIGN":
            return ctx.cli("gate", "--candidate", readme, "--only", job.name, "--order", str(order_file), *content)
        pr = ws.extra.get("pr")
        return ctx.cli("gate", "--depcheck", readme, "--name", job.name, "--order", str(order_file), "--movable",
                       *content, *(("--pr", str(pr)) if isinstance(pr, int) and pr else ()))

    def sectioncheck_command(self, job: Job, ctx: Context, ws: Workspace) -> str:
        """The content repository's section check an agent runs on the README it works on: in place in
        a pull request's worktree (against the branch it merges into), else over the content checkout
        (`sections.check_readme`); the sentence saying it is unavailable when that checkout has no script,
        or that it is off with `[gates] require_section_check = false` (the gates do not run it then)."""
        if not ctx.cfg.gates.require_section_check:
            return sections.OFF
        readme = Path(ws.extra.get("readme") or ws.package(ctx.cfg, job.name) / "README.md")
        in_tree = ws.workdir != ws.board and readme.is_relative_to(ws.workdir)
        if not sections.available(ws.workdir if in_tree else ws.content):
            return sections.UNAVAILABLE
        pr = ws.extra.get("pr")           # (its own pull request is no supplier of the README it works on)
        return ctx.cli("gate", "--sections", str(readme), "--name", job.name, "--content", str(ws.content),
                       *(("--pr", str(pr)) if in_tree and isinstance(pr, int) and pr else ()),
                       *(("--base", pr_base(ctx, ws)) if in_tree else ()))

    def fetch_command(self, job: Job, ctx: Context, ws: Workspace) -> str:
        """The command line an agent runs to fetch a source through the service."""
        args = ["sources", "fetch"]
        if self.edits_manifest(job, ctx):
            args += ["--manifest", str(ws.package(ctx.cfg, job.name) / "sources.toml")]
            if self.manifest_add_only:
                args.append("--add-only")
        return ctx.cli(*args, "--missing-out", str(ws.scratch / "needs-references.toml"))

    def manifest_file(self, job: Job, ctx: Context, ws: Workspace) -> Path:
        """The roadmap's sources manifest the run reads: its package's on the board."""
        return ws.package(ctx.cfg, job.name) / "sources.toml"

    def prepare_sources(self, job: Job, ctx: Context, ws: Workspace) -> None:
        """Bring every text the roadmap's manifest records into the sources cache, list them for the
        brief, and turn texts that are gone for good into a needs-references request. A request left
        by an earlier run of this job is archived first: its answers are in the manifest now."""
        request = ws.scratch / "needs-references.toml"
        if request.is_file():
            request.replace(ws.scratch / "needs-references.previous.toml")
        manifest_path = self.manifest_file(job, ctx, ws)
        try:
            text = worktree_text(ws, manifest_path, errors="strict")        # (the lane's trees, no link followed)
            own = tomllib.loads(text) if text is not None else None
        except tomllib.TOMLDecodeError as exc:
            ws.extra["source_texts"] = f"none: the manifest does not parse ({exc})"
            return
        manifest = self.with_answers(job, ctx, ws, own)
        if manifest is None:
            return
        available = ctx.sources_fetcher().materialize(manifest, offline=ctx.dry_run)
        if own is not None:
            self.record_local_hashes(job, ctx, manifest_path, own, available)
        lines = []
        for a in available:
            if a.text:
                lines.append(f"- `{a.id}` ({a.label}): `{a.text}`")
            else:
                lines.append(f"- `{a.id}` ({a.label}): unavailable: {a.problem}")
        for s in manifest.get("source", []):
            status = references.settled_status(s, ctx.cfg.sources.uncertified_ok) if isinstance(s, dict) else ""
            if status and status != "local":
                label = f"{s.get('authors', '')}, {s.get('title', '')}, {s.get('year', '')}".strip(", ")
                lines.append(f"- `{s.get('id', '?')}` ({label}): settled as {status}: cite it by its locator under "
                             "this key; never request it again")
        ws.extra["source_texts"] = "\n" + "\n".join(lines) if lines else "none recorded yet"
        for a in available:
            if a.text or not a.permanent:
                continue
            entry = sources.find_source(manifest, id=a.id) or {}
            item = references.MissingReference(
                authors=str(entry.get("authors", "")), title=str(entry.get("title", a.id)), year=str(entry.get("year", "")),
                needed_for=", ".join(entry.get("cited_for", [])) or f"the roadmap's citations of {a.id}",
                tried=[a.problem], key=a.id, doi=str(entry.get("doi", "")), url=str(entry.get("url", "")),
                locator_scheme=str(entry.get("locator_scheme", "")), sha256=str(entry.get("sha256", "")),
                note=UNREADABLE_NOTE if a.problem == sources.UNREADABLE else "")
            references.add_missing(request, item)
            ws.extra.setdefault("auto_missing", []).append(item)

    def with_answers(self, job: Job, ctx: Context, ws: Workspace, own: dict | None) -> dict | None:
        """The manifest the run reads: the job's own (on a board pull request, at its head) with the
        answers the intake recorded on the board's main (entries with a `resolution`) in place of its
        entries for the same keys, so a `local:`, `source:` or `waive:` answer reaches a job whose
        package lives on a pull request. None when there is neither."""
        rel = board.manifest_path(ctx.cfg.board.packages_dir, job.name)
        answered = []
        try:
            text = gitops.git(ws.board, "show", f"refs/remotes/origin/main:{rel}", check=False)
            answered = [e for e in (tomllib.loads(text).get("source", []) if text.strip() else [])
                        if isinstance(e, dict) and e.get("resolution")]
        except (gitops.GitError, OSError, tomllib.TOMLDecodeError):
            pass
        if own is None and not answered:
            return None
        merged = copy.deepcopy(own) if own is not None else sources.new_manifest(job.name)
        merged.setdefault("source", [])
        for entry in answered:
            mine = sources.find_source(merged, id=str(entry.get("id", "")))
            if mine is None:
                merged["source"].append(dict(entry))
            elif mine != entry:
                mine.clear()
                mine.update(entry)
        return merged

    def record_local_hashes(self, job: Job, ctx: Context, path: Path, manifest: dict, available: list) -> None:
        """A `local` text read here gets its hash recorded, as `certified`, in the manifest this job
        submits (a review leaves the author's entries as they are)."""
        if not self.edits_manifest(job, ctx) or self.manifest_add_only:
            return
        found, changed = {a.id: a.sha256 for a in available if a.sha256}, False
        for entry in manifest.get("source", []):
            sha = found.get(str(entry.get("id", "")))
            if sha and entry.get("status") == "local":
                entry.update(status="certified", sha256=sha, accessed=dt.date.today().isoformat())
                changed = True
        if changed:
            sources.save_manifest(path, manifest)

    def scrub_outputs(self, job: Job, ctx: Context, ws: Workspace) -> list[Path]:
        """Rewrite machine paths in the job's hand-off files (its report, the triage, verdicts, the
        manifest) before any check reads them, and hold the roadmap's filed text to what the worker
        left (`restore_filed`); returns the files changed or removed. The privacy gate stays as the backstop,
        and README and Lean content is never rewritten."""
        pkg = ws.package(ctx.cfg, job.name)
        files = [ws.report] + [p for name in SCRUBBED for p in pkg.rglob(name) if "reports" not in p.parts]
        changed = []
        for path in files:
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            clean = scrub_paths(text, ctx.state, Path.home())
            if clean != text:
                path.write_text(clean, encoding="utf-8")
                changed.append(path)
        return changed + restore_filed(ws)

    def manifests(self, job: Job, ctx: Context, ws: Workspace) -> list[dict]:
        """The roadmap's sources manifest as the job sees it, and as the board's main records it
        (where the intake writes the answers to requests)."""
        rel = board.manifest_path(ctx.cfg.board.packages_dir, job.name)
        texts = [(ws.board / rel).read_text(encoding="utf-8") if (ws.board / rel).is_file() else ""]
        try:
            texts.append(gitops.git(ws.board, "show", f"refs/remotes/origin/main:{rel}", check=False))
        except (gitops.GitError, OSError):
            pass
        out = []
        for text in texts:
            try:
                out.append(tomllib.loads(text) if text.strip() else {})
            except tomllib.TOMLDecodeError:
                continue
        return out

    def missing_references(self, job: Job, ctx: Context, ws: Workspace) -> list[references.MissingReference]:
        """The request this run ends with: the agent's items minus every citation the manifest has
        settled (waived, or uncertified where the project accepts it), and, when there is still a
        request, completed by every manifest text the worker found unreadable here, so one request
        lists them all."""
        items = references.read_missing(ws.scratch / "needs-references.toml")
        manifests = self.manifests(job, ctx, ws)
        kept, dropped = references.drop_settled(items, manifests, ctx.cfg.sources.uncertified_ok)
        if dropped:
            self.note(ws, "dropped from the request, settled in the manifest" + references.settle_line(dropped))
        if kept:
            have = {m.key.lower() for m in kept}
            extra = [m for m in ws.extra.get("auto_missing", []) if m.key.lower() not in have]
            extra, _ = references.drop_settled(extra, manifests, ctx.cfg.sources.uncertified_ok)
            if extra:
                self.note(ws, "added to the request, unreadable here: " + ", ".join(m.key for m in extra))
                kept += extra
        if kept:
            # A text a human already answered is asked for again at most once more: the next request
            # for it (under whatever key) is settled with the earlier answer instead of being posted.
            kept, capped = references.drop_capped(kept, manifests, self.earlier_requests(job, ctx))
            if capped:
                self.note(ws, "not requested again, answered in the manifest" + references.settle_line(capped)
                          + "; settled with the earlier answer")
        return kept

    def earlier_requests(self, job: Job, ctx: Context) -> list[list[references.MissingReference]]:
        """The items of the needs-references requests this job posted on its issue (none when the
        issue cannot be read)."""
        try:
            return references.earlier_requests(ctx.board.comments(job.number), job.id,
                                               ctx.cfg.sources.request_associations,
                                               ctx.cfg.board.bot_logins + [ctx.operator])
        except (GHError, AttributeError):
            return []

    def note(self, ws: Workspace, line: str) -> None:
        """A line for the round's log (printed, kept in the job folder's requests.log and in the result)."""
        note_line(ws, line)

    def briefs(self, job: Job, ctx: Context, ws: Workspace, values: dict) -> list[tuple[str, str]]:
        """(label, brief) for each agent run of the job, in order; '' labels the main brief."""
        return [("", prompts.render(self.prompt, values, mode=self.gap_mode(job, ctx, ws)))]

    def gap_mode(self, job: Job, ctx: Context, ws: Workspace) -> str:
        """The `[roadmap] supplier_gaps` mode the job's briefs and checks follow: the configuration's. The
        lanes after a package's acceptance hold it to the mode it was accepted in (`package_mode`), and the
        review of a ported pull request to the mode of its port (`prreview`)."""
        return gap_mode(ctx.cfg)

    def adding(self, job: Job, ctx: Context, ws: Workspace) -> bool:
        return self.gap_mode(job, ctx, ws) == "add"

    def after_runs(self, job: Job, ctx: Context, ws: Workspace) -> None:
        """Combine the outputs of several runs (the red-team lane merges its section passes)."""

    def run_agent(self, ctx: Context, ws: Workspace, brief: str, label: str = "", model: str = "") -> agents.AgentResult:
        """Run the worker's agent on `brief`; `model` runs this one brief on another model of the
        same agent (a review's repair, `[prreview] repair_models`), and the usage record names it.

        A run that a momentary service error cut off (`AgentResult.momentary`: the service failed
        for a moment, as against a usage limit of the account) is not the round's end: after each of
        MOMENTARY_WAITS the brief runs again in the same workspace, with CUT_OFF_NOTE before it, and
        only the last of those runs, cut off too, is returned as limited. A run that reached its
        timeout is never run again. Every run keeps its own `run-N` logs and usage record; the result
        is the last run's, with the seconds of them all (what the round counts as worked). A run
        whose session changed model raises ModelChanged (`run_once`), so no further run continues from it."""
        model = model or ctx.model
        result = self.run_once(ctx, ws, brief, label, model)
        seconds = result.seconds
        for further, wait in enumerate(MOMENTARY_WAITS, 1):
            if not result.momentary or result.timed_out:
                break
            self.note(ws, f"a service error cut the agent off ({result.message or 'no message'}): its brief runs "
                          f"again in {wait} s (further run {further} of {len(MOMENTARY_WAITS)})")
            self.sleep(wait)
            result = self.run_once(ctx, ws, CUT_OFF_NOTE + brief, label, model)
            seconds += result.seconds
        result.seconds = seconds
        return result

    def run_once(self, ctx: Context, ws: Workspace, brief: str, label: str, model: str) -> agents.AgentResult:
        """One run of the agent on `brief`, logged as the job's next `run-N` and recorded in the
        usage logs; the roadmap's filed text is then put back as the worker left it (`restore_filed`).
        Raises ModelChanged, once that is done, when the session changed model, however the run ended
        (a stop of the worker during that bookkeeping is raised as it is: the next round reads the log)."""
        attempt = agents.next_run(ws.job_dir)
        stem = f"run-{attempt}" + (f"-{label}" if label else "")
        result = agents.run_agent(agents.AgentRun(
            agent=ctx.agent, model=model, workdir=ws.workdir, brief=brief,
            log_out=ws.job_dir / f"{stem}.out", log_err=ws.job_dir / f"{stem}.err",
            timeout=ctx.cfg.agents.timeout_minutes * 60, sandbox_profile=ctx.cfg.sandbox.profile,
            proxy_url=ctx.cfg.sandbox.proxy_url, netjail=ctx.cfg.sandbox.netjail,
            claude_hook=ctx.cfg.sandbox.claude_hook, settings_dir=ctx.wdir / "settings"))
        try:
            usage.record(ctx.wdir, ws.job_dir, usage.entry(
                job=ws.job_id or ws.job_dir.name, kind=self.kind, lane=type(self).__name__, run=stem, label=label,
                agent=ctx.agent, model=model, worker=ctx.worker_id, result=result, brief_chars=len(brief)))
            restore_filed(ws)       # the next run (a section pass, a repair, a further try) reads the worker's text
        except Exception as exc:    # never a stop of the worker itself: the next round reads the run's log
            if not result.model_changed:
                raise
            try:                    # a fault of the two calls above must not deliver the run; the run's log keeps it
                with open(ws.job_dir / f"{stem}.err", "a", encoding="utf-8", errors="backslashreplace") as err:
                    err.write(f"after the run: {type(exc).__name__}: {exc}\n")
            except (OSError, ValueError):
                pass
            raise ModelChanged(result.model_changed) from exc
        if result.model_changed:
            raise ModelChanged(result.model_changed)
        return result

    def park(self, job: Job, ctx: Context, missing: list[references.MissingReference]) -> LaneResult:
        """Post the request (from the template, with its machine-readable marker, machine paths
        rewritten: the comment is public) and park the job. One request per run; a job that has
        already asked MAX_REQUESTS times is blocked for a human instead."""
        keys = ", ".join(m.key for m in missing)
        if self.parked:
            return LaneResult(job.id, "failed", f"a second needs-references request in one run is refused ({keys})")
        self.parked = True
        try:
            asked = references.request_count(ctx.board.comments(job.number), job.id, ctx.cfg.sources.request_associations,
                                             ctx.cfg.board.bot_logins + [ctx.operator])
        except (GHError, AttributeError):     # an issue that cannot be read: count none
            asked = 0
        if asked >= MAX_REQUESTS:
            return LaneResult(job.id, "blocked", f"this job has asked for references {asked} times; instead of a "
                              f"further request a human decides on {keys} (answer, waive, or narrow the job).")

        def clean(value):
            if isinstance(value, list):
                return [clean(v) for v in value]
            return scrub_paths(value, ctx.state, Path.home()) if isinstance(value, str) else value
        missing = [dataclasses.replace(m, **{k: clean(v) for k, v in dataclasses.asdict(m).items()}) for m in missing]
        ctx.board.comment(job.number, references.request_comment(job.id, job.name, missing))
        try:
            ctx.board.set_state(job, "needs-references")
        except GHError:
            pass  # operators without write access on the board: `board sync` mirrors the state
        return LaneResult(job.id, "needs-references", f"{len(missing)} source(s) missing: "
                          + ", ".join(m.key for m in missing))

    def validate(self, job: Job, ctx: Context, ws: Workspace) -> list[str]:
        """Everything that would stop the submission: the lane's checks, then the board's own rules
        on the files it would submit (deliverables only, no local path, valid data, no source
        material)."""
        return self.check(job, ctx, ws) + self.submission_problems(job, ctx, ws)

    def submission_problems(self, job: Job, ctx: Context, ws: Workspace) -> list[str]:
        allowed = deliverables(job, ctx)
        changed = gitops.changed_files(ws.board)
        outside = [p for p in changed if p not in allowed]
        if outside:
            return ["the agent changed files outside the job's deliverables: " + ", ".join(outside[:10])
                    + " (restore them; only the job's deliverables may change)"]
        problems = []
        for path in changed:
            data = (ws.board / path).read_bytes() if (ws.board / path).is_file() else b""
            problems += board.file_problems(path, data.decode("utf-8", errors="replace"), allowed, data)
            if path.endswith("/design/plan.json") and board.gaps_only(job):
                before = gitops.git(ws.board, "show", f"HEAD:{path}", check=False)
                problems += board.plan_change_problems(path, before, data.decode("utf-8", errors="replace"))
        return problems

    def earlier_attempt(self, ws: Workspace) -> str:
        """For a retry: where the failed attempt's deliverables and problems are, so the agent repairs
        them rather than starting over (on this worker its kept folder and problems file; from any
        worker, the deliverables its wip branch held, now in place)."""
        problems = ws.job_dir / "problems.txt"
        restored = ws.extra.get("wip_restored")
        if restored:
            wip, files = restored
            return ("## An earlier attempt\n\nAn earlier run of this job (by @" + str(wip.get("by", "?")) + ") failed the "
                    "worker's checks after its repairs. Its deliverables are back in place: " + ", ".join(f"`{f}`" for f in files)
                    + ". Start from them: keep what is sound and repair what the checks refuse, rather than starting over.")
        if not problems.is_file():
            return ""
        previous = ws.job_dir / "problems.previous.txt"
        problems.replace(previous)
        kept = ws.job_dir / UNSUBMITTED
        return ("## An earlier attempt\n\nAn earlier run of this job on this worker failed the worker's checks; the "
                f"problems are listed in `{previous}`." + (
                    f" What it wrote is kept in `{kept}` (laid out like the repository). Start from it: put what is sound "
                    "back in place and repair the listed problems, rather than starting over." if kept.is_dir() else ""))

    def post_once(self, ctx: Context, read, post, mine, logins=(), here=None) -> dict:
        """A comment posted once: before each try, the comments `read` returns are searched for one of
        the operator's whose body `mine` recognises, which an earlier try posted though its answer was
        lost (in this attempt or an earlier one), and only without one is `post` called. A comment under
        one of `logins` (the review identities, under which every host of the project writes) is such a
        try only when `here` also recognises its body as this worker's (`written_here`): another host's
        would stand in for a comment this one owes. The read and the post are tried again like a push."""
        own, shared = ctx.operator.lower(), {str(x).lower() for x in logins}

        def once():
            for c in reversed(read() or []):
                login, text = (c.get("user") or {}).get("login", "").lower(), c.get("body") or ""
                if mine(text) and (login == own or login in shared and here is not None and here(text)):
                    return c
            return post()
        return self.push(once) or {}

    def comment_once(self, ctx: Context, repo: str, number: int, body: str, mine, review: bool = False) -> dict:
        """`body` posted once on issue or pull request #number of `repo` (see post_once). `review`: one of
        the worker's own comments on a roadmap pull request (a review, a reply, a note): written through the
        host's review identity (`gh.pr_writer`), and one an earlier try of this worker posted is found under
        the review identities' logins (`config.review_identities`, `written_here`) as under the operator's
        (the identity may have been refused, or set up, since)."""
        path = f"repos/{repo}/issues/{number}/comments"
        writer = pr_writer(ctx) if review else ctx.gh
        return self.post_once(ctx, lambda: ctx.gh.api(path + "?per_page=100", paginate=True),
                              lambda: writer.write("POST", path, {"body": body}), mine,
                              review_identities(ctx.cfg) if review else (),
                              lambda text: written_here(text, body, ctx.worker_id))

    def comment_on_board_pr(self, job: Job, ctx: Context, ws: Workspace, body: str) -> str:
        """The job's comment on its board pull request, posted once: a comment of the operator's whose
        marker names the same job and head is that comment."""
        if ctx.dry_run:
            return f"[dry-run] would comment on #{self.board_pr(job)}"
        mark = prreviews.worker_marker(body)
        made = self.comment_once(ctx, ctx.cfg.repositories.packages_repo(), self.board_pr(job), body,
                                 lambda text: same_job_and_head(text, mark))
        return made.get("html_url", "")

    def marker(self, job: Job, ctx: Context, ws: Workspace) -> dict:
        return {"job": job.id, "worker": ctx.worker_id, "agent": ctx.agent, "model": ctx.model,
                "head": ws.extra.get("head", ""), **stamp(self.gap_mode(job, ctx, ws))}

    def submit_on_board_pr(self, job: Job, ctx: Context, ws: Workspace, summary: str) -> str:
        """A fix on the board pull request: commit the job's files on top of its head, push them to
        its branch (the job's operator owns it), and say so on the pull request with the worker's
        marker; the intake opens the next round. From before the push the pending record holds the
        commit, the branch and the head the push expects, so an attempt after one that stopped once
        the push was made only comments and marks the job submitted (no agent run, no new commit).
        Marking it submitted is repeated by every attempt: a failed one's release made it available."""
        number, repo = self.board_pr(job), ctx.cfg.repositories.packages_repo()
        if owes(ctx, job, PUSH):
            changed = gitops.changed_files(ws.board)
            if not changed:
                raise LaneError("nothing to push")
            if ctx.dry_run:
                return f"[dry-run] would push {', '.join(changed)} to #{number}"
            gitops.commit_paths(ws.board, changed, f"{job.id}: {summary}\n\nAI-assisted: {ctx.agent} ({ctx.model}), "
                                                   f"worker {ctx.worker_id}.", ctx.operator)
            fork = gitops.ensure_fork(ctx.gh, repo, ctx.operator)
            if ws.extra.get("pr_repo") and ws.extra["pr_repo"].lower() != fork.lower():
                raise LaneError(f"the pull request's branch is in {ws.extra['pr_repo']}; only its owner pushes to it")
            branch, base = ws.extra.get("pr_ref") or ws.branch, ws.extra.get("push_base") or ws.extra.get("head")
            owe(ctx, job, ws, (PUSH, COMMENT, SUBMITTED), board={
                "sha": gitops.git(ws.board, "rev-parse", "HEAD").strip(), "base": base, "branch": branch,
                "repo": fork, "pr": number})
            self.push(lambda: gitops.push_branch(ws.board, fork, branch, expected=base))
            settle(ctx, job, PUSH)
        head = kept_commit(read_pending(ctx, job) or {}, "board").get("sha", "")
        # The intake reads the pull request's head once it sees this comment (a head still at the
        # fix's base releases the fix as not pushed): the comment waits for the head.
        self.await_pr_head(ctx, repo, number, head, then="not commenting")
        url = f"https://github.com/{repo}/pull/{number}"
        if owes(ctx, job, COMMENT):
            marker = {**self.marker(job, ctx, ws), "head": head}
            body = (f"Fix `{job.id}` pushed `{head[:7]}` by `{ctx.operator}` ({ctx.agent}, {ctx.model}): {summary}\n\n"
                    f"<!-- tauceti-roadmap-review {json.dumps(marker, sort_keys=True)} -->\n")
            url = self.comment_on_board_pr(job, ctx, ws, body) or url
            settle(ctx, job, COMMENT)
        self.after_board_submission(job, ctx)
        settle(ctx, job, SUBMITTED)
        return url

    def comment_submission(self, job: Job, ctx: Context, ws: Workspace, body: str) -> str:
        """A review or a pass on the board pull request: the job recorded as this worker's and marked
        submitted, then its comment, posted once. The pending record holds the head the job read, so
        a later attempt never posts the comment once the pull request has moved on."""
        if ctx.dry_run:
            return self.comment_on_board_pr(job, ctx, ws, body)
        owe(ctx, job, ws, (SUBMITTED, COMMENT), board={"base": ws.extra.get("head", ""), "pr": self.board_pr(job)})
        self.after_board_submission(job, ctx)
        settle(ctx, job, SUBMITTED)
        url = self.comment_on_board_pr(job, ctx, ws, body)
        settle(ctx, job, COMMENT)
        return url

    def after_board_submission(self, job: Job, ctx: Context) -> None:
        """Record who did the job (the board trusts a worker's comment by this record) and mark it
        submitted; for a review or a pass this comes before its comment, so the board can never
        conclude the job and then see it flipped back."""
        if ctx.claims:
            ctx.claims.record_author(job.id, ctx.agent, ctx.model)
        try:
            ctx.board.set_state(job, "submitted")
        except GHError:
            pass

    def comment_problems(self, body: str, job: Job | None = None, declared: set[str] | None = None) -> list[str]:
        """A comment the board would not read (no verdict, or changes asked for without a numbered
        finding), that GitHub refuses (longer than a comment may be), or that the board would read and
        not count for `job` (`prreviews.contract_problems`, against the gap slugs `declared` at the head),
        is caught before it is posted."""
        parsed = prreviews.parse(body)
        if parsed is None:
            return [("report: the board cannot read it as a review: give the verdict, and write every finding as "
                     "`## R01 (P1) — <short title>`")]
        if len(body) > COMMENT_LIMIT:
            return [(f"report: too long to post as a pull-request comment ({len(body):,} characters; the limit is "
                     f"{COMMENT_LIMIT:,}): keep every finding and the sampled rows of the adversarial table, and cut "
                     "the per-target ledgers and the restated package content")]
        if job is None:
            return []
        return [f"comment: the board would not count it: {p}" for p in prreviews.contract_problems(parsed, job, declared)]

    def submit(self, job: Job, ctx: Context, ws: Workspace, summary: str) -> str:
        """Commit the job's own files on the worker's board branch, push it to the operator's fork
        and open the submission pull request that names the job (or, for a job on a board pull
        request, push to it or comment on it). From before the push the pending record holds the
        commit, its files and then the pull request, so a later attempt does only what is still owed
        (an earlier attempt's pull request whose answer was lost is found by its head). The filed text is put
        back once more first (`restore_filed`): nothing an agent left running changes what is committed."""
        restore_filed(ws)
        if self.board_pr(job):
            return self.submit_on_board_pr(job, ctx, ws, summary)
        repo = ctx.cfg.repositories.packages_repo()
        if owes(ctx, job, PUSH):
            problems = self.submission_problems(job, ctx, ws)
            if problems:
                raise LaneError("; ".join(problems))
            changed = gitops.changed_files(ws.board)
            if not changed:
                raise LaneError("nothing to submit")
            message = (f"{job.id}: {summary}\n\nAI-assisted: {ctx.agent} ({ctx.model}), worker {ctx.worker_id}.")
            if ctx.dry_run:
                return f"[dry-run] would submit {', '.join(changed)}"
            gitops.commit_paths(ws.board, changed, message, ctx.operator)
            fork = self.push(lambda: gitops.ensure_fork(ctx.gh, repo, ctx.operator))
            owe(ctx, job, ws, (PUSH, PULL_REQUEST, SUBMITTED), board={
                "sha": gitops.git(ws.board, "rev-parse", "HEAD").strip(), "branch": ws.branch, "repo": fork,
                "files": changed})
            self.push(lambda: gitops.push(ws.board, fork, ws.branch))
            settle(ctx, job, PUSH)
        kept = kept_commit(read_pending(ctx, job) or {}, "board")
        if owes(ctx, job, PULL_REQUEST):
            body = (f"Refs #{job.number}\n\n{summary}\n\nAgent: {ctx.agent} ({ctx.model}); operator `{ctx.operator}`; "
                    f"worker `{ctx.worker_id}`. Files: " + ", ".join(f"`{p}`" for p in kept.get("files", [])) + "\n\n"
                    + board.encode_submission(job.id, ctx.worker_id, ctx.operator, ctx.agent, ctx.model))
            pr = self.push(lambda: gitops.open_pull_request(ctx.gh, repo, f"{ctx.operator}:{ws.branch}", "main",
                                                            f"{board.title_for(job)}: submission", body,
                                                            draft=False)) or {}
            kept = {**kept, "pr": pr.get("number"), "url": pr.get("html_url", "")}
            settle(ctx, job, PULL_REQUEST, board=kept)
        if self.records_author(job) and ctx.claims:
            ctx.claims.record_author(job.id, ctx.agent, ctx.model)
        try:
            ctx.board.set_state(job, "submitted")
        except GHError:
            pass  # operators without write access on the board: `board sync` mirrors the state
        settle(ctx, job, SUBMITTED)
        return kept.get("url", "")

    agent_started = False   # set once the first agent run begins: a failure before it is the operator's side
    parked = False          # set by the run's one needs-references request

    def run(self, job: Job, ctx: Context) -> LaneResult:
        reason = self.eligible(job, ctx)
        if reason:
            return LaneResult(job.id, "skipped", reason)
        pending = read_pending(ctx, job)
        if pending:
            dropped = self.reconcile(job, ctx, pending)
            if not dropped:
                return self.resume_push(job, ctx, read_pending(ctx, job))
            clear_pending(ctx, job)
            return LaneResult(job.id, "skipped", f"dropped the run kept after its submission stopped: {dropped}; "
                                                 "the next round runs the job afresh")
        ws = self.prepare(job, ctx)
        self.restore_wip(job, ctx, ws)
        self.prepare_sources(job, ctx, ws)
        self.prepare_tools(job, ctx, ws)
        self.prepare_signatures(job, ctx, ws)
        values = {**self.common_values(job, ctx, ws), **self.values(job, ctx, ws)}
        runs = self.briefs(job, ctx, ws, values)
        earlier = self.earlier_attempt(ws)
        if earlier and runs:
            runs[0] = (runs[0][0], runs[0][1].rstrip() + "\n\n" + earlier)
        for label, brief in runs:
            (ws.job_dir / (f"brief-{label}.md" if label else "brief.md")).write_text(brief, encoding="utf-8")
        if ctx.dry_run:
            return LaneResult(job.id, "dry-run", f"{len(runs)} brief(s) written to {ws.job_dir}")
        self.agent_started = True
        try:
            return self.run_briefs(job, ctx, ws, runs)
        except ModelChanged as exc:
            self.discard(ws)
            return LaneResult(job.id, "failed", str(exc))

    def discard(self, ws: Workspace) -> None:
        """Nothing the round wrote reaches the next attempt: the board checkout goes back to the board's
        main (what is left there would be kept as `unsubmitted/`, `set_aside`), and what the job's folder
        holds for the next attempt goes (`forget`). The run's logs stay in the job's folder. A lane whose
        agent works on a branch of its own removes that too (the port lane)."""
        gitops.git(ws.board, "reset", "-q", "--hard", "refs/remotes/origin/main", check=False)
        gitops.git(ws.board, "clean", "-qffd", check=False)
        forget(ws.job_dir)

    def run_briefs(self, job: Job, ctx: Context, ws: Workspace, runs: list[tuple[str, str]]) -> LaneResult:
        """The round from its first agent run on: the briefs, the checks and their repairs, the delivery."""
        worked = 0.0        # agent seconds in this round: what a usage limit wastes
        for label, brief in runs:
            result = self.run_agent(ctx, ws, brief, label)
            worked += result.seconds
            where = f" ({label})" if label else ""
            if result.limited:  # before the failure path: a limit exits non-zero too, and consumes no attempt
                return limited(job, result, where, worked)
            if result.exit_code != 0:
                return LaneResult(job.id, "failed", f"agent exited {result.exit_code}{where}"
                                  + (" (timeout)" if result.timed_out else ""))
        self.after_runs(job, ctx, ws)
        self.scrub_outputs(job, ctx, ws)
        missing = self.missing_references(job, ctx, ws)
        if missing:
            return with_notes(self.park(job, ctx, missing), ws)
        problems = self.validate(job, ctx, ws)
        # Repair runs in the same workspace before the job fails (still one attempt): each fed only the
        # problems that remain, up to REPAIR_PASSES while their number strictly falls.
        for attempt in range(1, REPAIR_PASSES + 1):
            if not problems or unbuilt(problems):        # no repair makes room on the disk
                break
            (ws.job_dir / "problems.txt").write_text("\n".join(problems) + "\n", encoding="utf-8")
            result = self.run_agent(ctx, ws, repair_brief(runs[0][1], problems), "repair" if attempt == 1
                                    else f"repair{attempt}")
            worked += result.seconds
            if result.limited:
                return limited(job, result, " (repair)", worked)
            self.scrub_outputs(job, ctx, ws)
            if result.exit_code != 0:
                problems = problems + [f"the repair run exited {result.exit_code}"]
                break
            before, problems = len(problems), self.validate(job, ctx, ws)
            if problems and len(problems) >= before:
                break            # the repair did not reduce the problems: another pass would not either
        if problems:
            (ws.job_dir / "problems.txt").write_text("\n".join(problems) + "\n", encoding="utf-8")
            wip = self.push_wip(job, ctx, ws)
            if unbuilt(problems):
                raise LaneDeferred("; ".join(problems[:5]) + wip)
            return with_notes(LaneResult(job.id, "failed", "; ".join(problems[:5]) + wip), ws)
        (ws.job_dir / "problems.txt").unlink(missing_ok=True)
        result = self.deliver(job, ctx, ws)
        if result.status == "submitted":
            self.drop_wip(job, ctx, ws)
        return with_notes(result, ws)

    keeps_wip = False       # a failed run leaves its deliverables on a wip/<JOB> branch for the next attempt

    def wip_branch(self, job: Job) -> str:
        return f"wip/{claims.ref_safe(job.id)}"

    def push_wip(self, job: Job, ctx: Context, ws: Workspace) -> str:
        """After a run that failed its checks: its deliverables (only those that are safe to publish: no
        source material, no local path) committed and pushed to `wip/<JOB>` on the operator's fork, and
        recorded on the job, so the next attempt, on any worker, starts from them. Returns a note."""
        if not self.keeps_wip or ctx.dry_run:
            return ""
        allowed = deliverables(job, ctx)
        try:
            changed = [p for p in gitops.changed_files(ws.board) if p in allowed and (ws.board / p).is_file()]
            safe = [p for p in changed if not gates.source_material_problems(p, (ws.board / p).read_bytes())
                    and not board.PRIVATE_PATH.search((ws.board / p).read_text(encoding="utf-8", errors="replace"))]
            if not safe:
                return ""
            gitops.commit_paths(ws.board, safe, f"{job.id}: unsubmitted deliverables of a run that failed its checks "
                                                "(work in progress)", ctx.operator)
            fork = gitops.ensure_fork(ctx.gh, ctx.cfg.repositories.packages_repo(), ctx.operator)
            gitops.push(ws.board, fork, self.wip_branch(job))
            head = gitops.git(ws.board, "rev-parse", "HEAD").strip()
        except (gitops.GitError, GHError, OSError) as exc:
            return f" (its deliverables could not be kept on {self.wip_branch(job)}: {str(exc).splitlines()[0][:120]})"
        job.inputs["wip"] = {"repo": fork, "branch": self.wip_branch(job), "head": head, "by": ctx.operator,
                             "files": safe}
        try:
            ctx.board.update_spec(job)
        except (GHError, AttributeError):
            pass
        return f" (its deliverables are kept on {fork} {self.wip_branch(job)} for the next attempt)"

    def restore_wip(self, job: Job, ctx: Context, ws: Workspace) -> list[str]:
        """At the start of an attempt: the deliverables a failed attempt left on its wip branch put in
        place (any worker can read the fork). Returns the files restored."""
        wip = job.inputs.get("wip") if self.keeps_wip else None
        if not isinstance(wip, dict) or not wip.get("repo") or not wip.get("branch"):
            return []
        try:
            gitops.git(ws.board, "fetch", "-q", gitops.url(wip["repo"]), f"refs/heads/{wip['branch']}")
        except gitops.GitError:
            return []
        allowed = deliverables(job, ctx)
        restored = []
        for rel in wip.get("files", []):
            if rel not in allowed or rel == board.filed_path(ctx.cfg.board.packages_dir, job.name):
                continue            # (the filed text is the worker's: written again each round, never an agent's)
            text = gitops.git(ws.board, "show", f"FETCH_HEAD:{rel}", check=False)
            if text:
                (ws.board / rel).parent.mkdir(parents=True, exist_ok=True)
                (ws.board / rel).write_text(text, encoding="utf-8")
                restored.append(rel)
        if restored:
            ws.extra["wip_restored"] = (wip, restored)
        return restored

    def drop_wip(self, job: Job, ctx: Context, ws: Workspace) -> None:
        """After a submission: the wip branch goes (when it is on this operator's fork) and the job forgets it."""
        wip = job.inputs.pop("wip", None)
        if not isinstance(wip, dict):
            return
        if str(wip.get("by", "")).lower() == (ctx.operator or "").lower():
            gitops.git(ws.board, "push", "-q", gitops.url(wip["repo"]), f":refs/heads/{wip['branch']}", check=False)
        try:
            ctx.board.update_spec(job)
        except (GHError, AttributeError):
            pass

    def deliver(self, job: Job, ctx: Context, ws: Workspace) -> LaneResult:
        """The lane's last steps and the submission, once the checks passed. A branch that moved
        while the job ran, or a step that needs a human (`LaneBlocked`), blocks the job for a human. A submission that stops before it is done keeps
        the run (`pending-push/`) with what it still owes, when the stop may pass (a refused push, a
        GitHub 5xx or timeout) or when the submission has already changed something on GitHub (a
        push, a comment); the next attempt on this worker finishes it without running the agent.
        Otherwise nothing is kept. A round whose lease is lost (`claims.Heartbeat`: checked before the
        first push, and by every GitHub write after it) submits nothing more, and its run is kept the
        same way, with what it still owes."""
        try:
            check_fence(ctx.gh)
            note = self.finish(job, ctx, ws) or f"{board.TITLE[job.kind].lower()} of {job.name}"
            url = self.submit(job, ctx, ws, note)
        except claims.LeaseLost as exc:
            save_pending(ctx, job, ws, str(exc))
            return LaneResult(job.id, "lease-lost", f"{exc}; nothing more is submitted, and the run is kept in "
                              f"{ws.job_dir / PENDING_DIR} for the next attempt on this worker")
        except (gitops.BranchMoved, LaneBlocked) as exc:
            if not submission_started(ctx, job):
                clear_pending(ctx, job)
            return LaneResult(job.id, "blocked", str(exc))
        except (gitops.GitError, GHError, LaneError) as exc:
            passing = isinstance(exc, gitops.PushError) or (isinstance(exc, GHError) and transient(exc))
            started = submission_started(ctx, job)
            if not passing and not started:
                clear_pending(ctx, job)
                return LaneResult(job.id, "failed", str(exc))
            tries = save_pending(ctx, job, ws, str(exc))
            if tries >= PUSH_ATTEMPTS:
                clear_pending(ctx, job)
                return LaneResult(job.id, "failed", f"the {'submission' if started else 'push'} failed {tries} times; "
                                  f"the run is given up: {exc}")
            if started:
                owed = ", ".join((read_pending(ctx, job) or {}).get("outstanding", []))
                return LaneResult(job.id, "failed", f"{exc}; the run is kept in {ws.job_dir / PENDING_DIR} and the "
                                  f"next attempt finishes its submission without running the agent (still owed: "
                                  f"{owed}; try {tries} of {PUSH_ATTEMPTS})")
            return LaneResult(job.id, "failed", f"push failed ({exc}); the run is kept in "
                              f"{ws.job_dir / PENDING_DIR} and the next attempt pushes it without running the agent "
                              f"(try {tries} of {PUSH_ATTEMPTS})")
        clear_pending(ctx, job)
        drop_kept_run(job, ws)
        self.drop_worktree(ctx, ws)
        return LaneResult(job.id, "submitted", note, url)

    def drop_worktree(self, ctx: Context, ws: Workspace) -> None:
        """After a submission, the lane's roadmap worktree (pr/<Name>, port/<Name>) goes: the next
        round that needs it checks it out again, its Lake packages a link to the shared copy."""
        if ws.workdir != ws.board and ws.workdir.parent.name in ("pr", "port") and ws.workdir.is_dir():
            from .pr import remove_worktree
            remove_worktree(ws.content, ws.workdir)

    def push(self, do):
        """A push or a GitHub write of the submission step, tried again PUSH_RETRIES times
        PUSH_BACKOFF seconds apart before its error stands: a refused push, a GitHub 5xx or timeout.
        A moved branch, or any other error, is never retried."""
        for attempt in range(PUSH_RETRIES + 1):
            try:
                return do()
            except (gitops.PushError, GHError) as exc:
                if attempt == PUSH_RETRIES or (isinstance(exc, GHError) and not transient(exc)):
                    raise
                self.sleep(PUSH_BACKOFF)

    def await_pr_head(self, ctx: Context, repo: str, number: int, sha: str, *, seen: str | None = None,
                      then: str = "", wait: int | None = None, poll: int | None = None) -> None:
        """After a push, before anything that relies on the pull request's head: GitHub's pull-request
        record follows a pushed branch only after a few seconds, so its head is read again every
        `poll` seconds until it is the pushed `sha`. `seen` is a head already in hand (the answer
        that opened the pull request), counted as the first read. A transient read error counts as
        a read that did not show it. When `wait` seconds (HEAD_WAIT) have passed without it, GitHub
        is asked once to read the branch again (`resync_pr`) and the head is awaited for a second
        window: a record can keep the old head for a quarter of an hour, with the branch already at
        the pushed commit. LaneError (ending with `then`) once that window has passed too."""
        wait = HEAD_WAIT if wait is None else wait
        poll = max(1, HEAD_POLL if poll is None else poll)
        live = seen if seen is not None else pr_head(ctx, repo, number)
        for window in (1, 2):
            waited = 0
            while live != sha and waited < wait:
                self.sleep(poll)
                waited += poll
                live = pr_head(ctx, repo, number)
            if live == sha or window == 2:
                break
            resync_pr(ctx, repo, number)
        if live != sha:
            raise LaneError(f"#{number}: the pull request head did not update to the pushed {sha[:7]} within "
                            f"{2 * wait} s, a request to read the branch again included (it is still "
                            f"{live[:7] or 'unreadable'})" + (f"; {then}" if then else ""))

    sleep = staticmethod(time.sleep)

    def reconcile(self, job: Job, ctx: Context, pending: dict) -> str:
        """Before an attempt finishes a kept run, the run is compared with GitHub: a push the pull
        request already shows is settled (an earlier attempt stopped after it, or lost its answer),
        and why the run is superseded is returned ('' when it is not): the job was filed again or
        moved to another pull request, a pull request the run pushes to is closed, or its branch
        moved away from the head the run was built on or past the commit the run pushed (someone
        else pushed). A read that fails transiently decides nothing: the push still checks the head."""
        if pending.get("issue") and job.number and pending["issue"] != job.number:
            return f"the job is now #{job.number}, the run was for #{pending['issue']}"
        repos = ctx.cfg.repositories
        for key, effect, repo, named in (("board", PUSH, repos.packages_repo(), self.board_pr(job)),
                                         ("content", CONTENT_PUSH, repos.content, int(job.inputs.get("pr") or 0))):
            kept = kept_commit(pending, key)
            if not (kept.get("base") and kept.get("pr")):
                continue
            if named and kept["pr"] != named:
                return f"the job is now on #{named}, the run was for #{kept['pr']}"
            try:
                pr = ctx.gh.api(f"repos/{repo}/pulls/{kept['pr']}") or {}
            except GHError as exc:
                if not transient(exc):
                    raise
                continue
            head, sha = (pr.get("head") or {}).get("sha", ""), kept.get("sha", "")
            if pr.get("state") != "open":
                return f"#{kept['pr']} is {pr.get('state') or 'not open'}"
            pushed = bool(sha) and not owes(ctx, job, effect)
            if sha and head == sha:
                settle(ctx, job, effect)
            elif head and (pushed or head != kept["base"]):
                return f"#{kept['pr']} is at {head[:7]}, " + (f"past the {sha[:7]} the run pushed" if pushed else
                                                              f"no longer the {kept['base'][:7]} the run was built on")
        return ""

    def resume_push(self, job: Job, ctx: Context, pending: dict) -> LaneResult:
        """The next attempt after a submission stopped before it was done: fresh checkouts, the run's
        deliverables and commit put back, the checks again (no agent run), then the submission, which
        does only what the record still owes."""
        ws = self.prepare(job, ctx)
        restore_pending(ctx, job, ws, pending)
        problems = self.validate(job, ctx, ws)
        if unbuilt(problems):
            raise LaneDeferred("; ".join(problems[:5]))       # the kept run stays for the next attempt
        if problems:
            clear_pending(ctx, job)
            return LaneResult(job.id, "failed", "the kept run no longer passes its checks: " + "; ".join(problems[:5]))
        n = pending.get("tries", 1) + 1
        ws.extra.setdefault("notes", []).append(
            f"finishing the submission of the run kept after it stopped ({', '.join(pending['done'])} done; try {n})"
            if pending.get("done") else f"pushing the run kept after a failed push (try {n})")
        return with_notes(self.deliver(job, ctx, ws), ws)


def elaborate_line(cfg: Config, ws: Workspace) -> str:
    """The briefs' ELABORATE: the command to elaborate Suggested.lean in the content checkout, or why
    it is not available (what the worker's own elaboration check will report too)."""
    if not cfg.gates.elaborate:
        return "not available (no elaboration command is configured; say so in the report)"
    setup = ws.extra.get("lake")
    if setup is None:
        return "not available (this lane does not elaborate; say so in the report)"
    if setup.reason:
        return f"not available — {setup.reason} (say so in the report)"
    line = f"`{cfg.gates.elaborate.format(file='<absolute path of Suggested.lean>')}` run from `{ws.content}`"
    if cfg.gates.build:
        line += ("; a `TauCeti.*` import whose object file is missing is built first with `lake build <that module>` "
                 "from the same directory (the worker's own check builds them through the targeted build of the module)")
    return line


def builds(job: Job) -> bool:
    """Whether the job's lane checks out the roadmap repository and builds it: the port, the red team,
    their fixes, the gate rounds and the reviews of roadmap pull requests."""
    return job.kind in ("port", "redteam", "gate", "prreview") or (
        job.kind == "fix" and board.parse_job_id(job.id).subject == "RT")


LAKE_WAIT = "lake-wait.json"     # in the job's folder: the pin a build job waits for (`defer_unfetched`)
BUILD_WAIT = "build-wait.txt"    # in the job's folder: its targeted build was not started for disk space (`unbuilt`)


class LaneDeferred(Exception):
    """The job cannot run on this host now, for a reason of the host and not of the job: the worker ends the
    round as for a job that was not eligible (`skipped`: released to `state:available`, no failure counted,
    `worker.run_job`)."""


def unfetched_reason(free: float) -> str:
    return (f"its Lake packages are not ready and fetching them needs {MIN_FREE_GB_BUILD} GB free "
            f"({shown_gb(free)} GB free)")


def defer_unfetched(ctx: Context, ws: Workspace, checkout: Path) -> None:
    """After the Lake setup of a job's checkout: a job whose lane builds the roadmap (`builds`) does not run when
    the setup could not fetch the pin's packages for disk space (`LakeSetup.low_disk`: below 20 GB, which
    `[worker] min_free_gb` may let such a job start under), since its build would make Lake fetch them itself.
    The pin is kept in the job's folder (LAKE_WAIT), so that `eligible` leaves the job before claiming it
    while that pin is not ready and the disk is below 20 GB, and LaneDeferred ends the round. A setup that
    could fetch forgets a pin kept earlier."""
    if not ws.job_id or not builds(board.new_job(ws.job_id)):
        return
    setup, wait = ws.extra.get("lake"), ws.job_dir / LAKE_WAIT
    if not getattr(setup, "low_disk", False):
        wait.unlink(missing_ok=True)
        return
    wait.write_text(json.dumps({"packages": str(setup.packages), "pin": lake_pin(checkout)}) + "\n", encoding="utf-8")
    free = free_gb(ctx.state)
    raise LaneDeferred(unfetched_reason(free) if free is not None else setup.reason)


def waits_for_pin(ctx: Context, job: Job) -> bool:
    """Whether the job's last round was deferred for a pin (`defer_unfetched`) that is still not ready."""
    try:
        wait = json.loads((ctx.wdir / "jobs" / claims.ref_safe(job.id) / LAKE_WAIT).read_text(encoding="utf-8"))
        return ready_pin(Path(wait["packages"])) != wait["pin"]
    except (OSError, ValueError, KeyError, TypeError):
        return False


UNBUILT = f"the targeted build that a `TauCeti.*` import needs wants {MIN_FREE_GB_BUILD} GB"


def unbuilt_reason(free: float) -> str:
    return f"only {shown_gb(free)} GB free on the state directory's disk; {UNBUILT}"


def unbuilt(problems: list[str]) -> bool:
    """Whether the problems left after a run are only targeted builds that the disk guard did not start
    (`package.targeted_build`): a reason of the host, not of the job, so the run ends as a deferred one
    (LaneDeferred: released, no failure counted), its deliverables kept as a failed run keeps them (`push_wip`; a
    kept run of a stopped submission stays kept). Counted as failures, three such releases in half an hour made
    the only worker of the package lane skip two package jobs and a package fix for ever, with nothing wrong in
    them. While the build is refused, BUILD_WAIT stays in the job's folder and `eligible` leaves the job before
    claiming it, since each claim and release writes a comment on the board."""
    return bool(problems) and all(p.endswith(UNBUILT) for p in problems)


def waits_for_build(ctx: Context, job: Job) -> bool:
    """Whether the job's last targeted build was not started for disk space (`unbuilt`)."""
    return (ctx.wdir / "jobs" / claims.ref_safe(job.id) / BUILD_WAIT).is_file()


PENDING_DIR = "pending-push"
PUSH, PULL_REQUEST, COMMENT, SUBMITTED = "push", "pull-request", "comment", "submitted"
CONTENT_PUSH, CONTENT_COMMENT = "content-push", "content-comment"
PUSH_ATTEMPTS = 3       # attempts (each with its in-run retries) before a submission that keeps failing is given up
PUSH_RETRIES = 2        # retries of a push inside one attempt
PUSH_BACKOFF = 60       # seconds between them
HEAD_WAIT = 90          # seconds a pushed head may take to become the pull request's head
HEAD_POLL = 5           # seconds between the reads of the pull request while it does


def pr_head(ctx: Context, repo: str, number: int) -> str:
    """The head sha of pull request #number as GitHub reports it now ('' when a transient error
    leaves it unread; any other error stands)."""
    try:
        return ((ctx.gh.api(f"repos/{repo}/pulls/{number}") or {}).get("head") or {}).get("sha", "")
    except GHError as exc:
        if not transient(exc):
            raise
        return ""


def resync_pr(ctx: Context, repo: str, number: int) -> None:
    """Ask GitHub to read pull request #number's branch again, by writing the base it already has:
    the write changes nothing and the record comes back with the branch's head (2026-11-10: a
    review's repair was pushed to #1807, the record kept the previous head past the wait and the
    reply was not posted). An error is left alone: the wait that follows reports the head."""
    try:
        base = ((ctx.gh.api(f"repos/{repo}/pulls/{number}") or {}).get("base") or {}).get("ref", "")
        if base:
            ctx.gh.write("PATCH", f"repos/{repo}/pulls/{number}", {"base": base})
    except GHError:
        pass


def same_job_and_head(text: str, marker: dict) -> bool:
    """Whether a comment's worker marker names the job and the head that `marker` names."""
    found = prreviews.worker_marker(text)
    return bool(marker.get("job")) and (found.get("job"), found.get("head")) == (marker["job"], marker.get("head"))


def written_here(text: str, body: str, worker: str) -> bool:
    """Whether a comment under a review identity's login (`config.review_identities`: every host of the project
    writes under it) is this worker's earlier try at posting `body` (`Lane.post_once`): its text is `body`
    (posting it again would add nothing, whoever posted it), or it is a pull-request review whose marker names
    `worker` and the verdict `body` states (a later attempt of this worker renders the same review). Another
    host's review of the same job and head names another worker, or another verdict, and this one is posted.
    A comment under the operator's own login needs no such test: only this operator's hosts write under it."""
    if text.strip() == body.strip():
        return True
    found, want = prreviews.prreview_marker(text), prreviews.prreview_marker(body)
    return bool(want and worker) and (found.get("worker"), found.get("verdict")) == (worker, want.get("verdict"))


def pending_path(ctx: Context) -> Path:
    """The worker's record of runs whose submission stopped before it was done (beside attempts.json)."""
    return ctx.wdir / "pending-push.json"


def _pending_all(ctx: Context) -> dict:
    try:
        data = json.loads(pending_path(ctx).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_pending_all(ctx: Context, data: dict) -> None:
    """Written beside the record and renamed over it: a crash mid-write leaves the previous record whole."""
    path = pending_path(ctx)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    tmp.replace(path)


def read_pending(ctx: Context, job: Job) -> dict | None:
    entry = _pending_all(ctx).get(job.id)
    return entry if isinstance(entry, dict) else None


def write_pending(ctx: Context, job: Job, entry: dict) -> None:
    data = _pending_all(ctx)
    data[job.id] = entry
    _write_pending_all(ctx, data)


def clear_pending(ctx: Context, job: Job) -> None:
    data = _pending_all(ctx)
    if data.pop(job.id, None) is not None:
        _write_pending_all(ctx, data)


def kept_commit(entry: dict, key: str) -> dict:
    """The record's `board` or `content` commit: `sha`, the `base` its push expects (for a review,
    the head it read), `branch`, `repo` (the fork pushed to) and `pr`. A record from before these
    were kept has the content commit's sha, base and branch at its top level."""
    found = entry.get(key)
    if isinstance(found, dict):
        return found
    if key == "content" and entry.get("sha"):
        return {k: entry[k] for k in ("sha", "base", "branch") if k in entry}
    return {}


def owe(ctx: Context, job: Job, ws: Workspace, effects: tuple[str, ...], **commits: dict) -> None:
    """Before a submission's first external effect: the effects it owes, in order (`outstanding`),
    and the commits they carry (`board=`, `content=`, see kept_commit) recorded in pending-push.json
    with the run kept beside them, so that an attempt that stops anywhere after this, a crash
    included, leaves a record the next attempt finishes from. A record that already lists its
    effects (a replay, or a lane whose finish recorded its content push first) keeps the list; the
    commits are updated."""
    entry = read_pending(ctx, job)
    fresh = entry is None
    entry = entry or {"issue": job.number}
    entry.setdefault("outstanding", list(effects))
    entry.setdefault("done", [])
    for key, commit in commits.items():
        entry[key] = {**kept_commit(entry, key), **commit}
    if fresh or "content" in commits:
        keep_run(ctx, job, ws, entry)
    write_pending(ctx, job, entry)


def owes(ctx: Context, job: Job, effect: str) -> bool:
    """Whether the job's submission still owes `effect`: every effect, until a record says otherwise."""
    entry = read_pending(ctx, job)
    return entry is None or effect in entry.get("outstanding", [effect])


def settle(ctx: Context, job: Job, effect: str, **commits: dict) -> None:
    """Record `effect` as done (it happened in this attempt, or GitHub shows that an earlier one made
    it), with what it produced (`board={"pr": ...}`)."""
    entry = read_pending(ctx, job)
    if entry is None or effect not in entry.get("outstanding", []):
        return
    entry["outstanding"].remove(effect)
    entry.setdefault("done", []).append(effect)
    for key, commit in commits.items():
        entry[key] = {**kept_commit(entry, key), **commit}
    write_pending(ctx, job, entry)


def submission_started(ctx: Context, job: Job) -> bool:
    """Whether the job's submission has already changed something on GitHub."""
    return bool((read_pending(ctx, job) or {}).get("done"))


def keep_run(ctx: Context, job: Job, ws: Workspace, entry: dict) -> None:
    """The run a record finishes, kept where fresh checkouts cannot lose it: the job's deliverables
    in the board checkout (copied to `jobs/<JOB>/pending-push/board/`), and the commit in the content
    worktree (a bundle beside them, and a ref in the content checkout, so it survives the worktree).
    A record that names no content commit gets the worktree's."""
    keep = ws.job_dir / PENDING_DIR
    shutil.rmtree(keep, ignore_errors=True)
    (keep / "board").mkdir(parents=True, exist_ok=True)
    allowed = deliverables(job, ctx)
    matched = [p for p in gitops.changed_files(ws.board) if p in allowed] if getattr(allowed, "patterns", ()) else []
    for rel in dict.fromkeys([*allowed, *matched]):
        if (ws.board / rel).is_file():
            (keep / "board" / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ws.board / rel, keep / "board" / rel)
    if ws.workdir == ws.board or not (ws.workdir / ".git").exists():
        return
    content = kept_commit(entry, "content")
    if not content.get("sha"):
        content = entry["content"] = {
            "sha": gitops.git(ws.workdir, "rev-parse", "HEAD").strip(),
            "base": ws.extra.get("push_base") or ws.extra.get("head") or ws.extra.get("base") or "",
            "branch": ws.extra.get("branch", ""), **content}
    sha, base = content["sha"], content.get("base", "")
    ref = f"refs/tauceti-pending/{claims.ref_safe(job.id)}"
    gitops.git(ws.workdir, "update-ref", ref, sha)
    if base and base != sha:
        gitops.git(ws.workdir, "bundle", "create", str(keep / "commit.bundle"), f"{base}..{ref}", check=False)


def drop_kept_run(job: Job, ws: Workspace) -> None:
    """After the submission: the kept run goes, its folder and the ref that kept its content commit."""
    shutil.rmtree(ws.job_dir / PENDING_DIR, ignore_errors=True)
    if ws.workdir != ws.board and (ws.workdir / ".git").exists():
        gitops.git(ws.workdir, "update-ref", "-d", f"refs/tauceti-pending/{claims.ref_safe(job.id)}", check=False)


def save_pending(ctx: Context, job: Job, ws: Workspace, error: str) -> int:
    """Keep a run whose submission stopped before it was done (keep_run), recorded in
    pending-push.json with what the submission still owes when it got as far as recording that.
    Returns how many attempts have failed to finish it."""
    entry = read_pending(ctx, job) or {"issue": job.number}
    entry.update(tries=entry.get("tries", 0) + 1, error=error[:300],
                 at=dt.datetime.now(dt.UTC).isoformat(timespec="seconds"))
    keep_run(ctx, job, ws, entry)
    write_pending(ctx, job, entry)
    return entry["tries"]


def restore_pending(ctx: Context, job: Job, ws: Workspace, pending: dict) -> None:
    """Put a kept run back into fresh checkouts: the deliverables into the board checkout, the
    commit onto the branch in the content worktree; the checks and the pushes see the head the run
    was built on."""
    keep = ws.job_dir / PENDING_DIR / "board"
    for path in keep.rglob("*") if keep.is_dir() else []:
        if path.is_file():
            dest = ws.board / path.relative_to(keep)
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, dest)
    content = kept_commit(pending, "content")
    sha = content.get("sha", "")
    if sha and ws.workdir != ws.board:
        ref = f"refs/tauceti-pending/{claims.ref_safe(job.id)}"
        if not gitops.git(ws.workdir, "rev-parse", "-q", "--verify", f"{sha}^{{commit}}", check=False).strip():
            bundle = ws.job_dir / PENDING_DIR / "commit.bundle"
            gitops.git(ws.workdir, "fetch", "-q", str(bundle), f"+{ref}:{ref}", check=False)
        branch = content.get("branch") or ws.extra.get("branch", "")
        if branch:
            gitops.git(ws.workdir, "checkout", "-q", "-B", branch, sha)
        else:
            gitops.git(ws.workdir, "checkout", "-q", "--detach", sha)
        if "lake" in ws.extra:          # the kept commit may pin other packages than the main it is restored onto
            fetch = bool(ctx.cfg.gates.build or ctx.cfg.gates.elaborate) and not ctx.dry_run
            ws.extra["lake"] = prepare_lake(ws.workdir, ctx.state, content=ws.content, fetch=fetch, free=free_gb)
            defer_unfetched(ctx, ws, ws.workdir)       # the kept run stays for the next attempt
    base = content.get("base") or kept_commit(pending, "board").get("base")
    if base:
        ws.extra["push_base"] = ws.extra["head"] = base


def with_notes(result: LaneResult, ws: Workspace) -> LaneResult:
    """The result, with the run's notes (requests dropped or completed) at the end of its detail, so
    the round log shows them."""
    if ws.extra.get("notes"):
        result.detail = (result.detail + " [" + "; ".join(ws.extra["notes"]) + "]").strip()
    return result


def count(n: int, noun: str) -> str:
    """`3 targets`, `1 gap`."""
    return f"{n} {noun}" + ("" if n == 1 else "s")


def ocr_line(cfg: Config) -> str:
    """What the briefs say about OCR on this worker (so an agent never guesses it is missing)."""
    if not cfg.sources.ocr:
        return "off (`[sources] ocr = false`): an image-only scan keeps only its text layer"
    why = sources.ocr_status()
    if why:
        return f"not available here ({why.split('. ', 1)[0]})"
    return ("available: the sources service recognises an image-only scan when it reads it (the text's header then "
            "says \"recognised by OCR\"), including a scan cached before OCR was installed")


def declared_gaps(pkg: Path) -> str:
    """The supplier gaps a roadmap's plan declares, one line each, for the briefs."""
    from .design import gaps_listing
    try:
        plan = json.loads((pkg / "design" / "plan.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return "none declared (no readable design/plan.json)"
    return gaps_listing(plan if isinstance(plan, dict) else {})


def repair_line(problem: str) -> str:
    """A problem as a repair brief lists it: a section check that did not run to the end (`section-check`)
    with its rule, which says that nothing in the roadmap is to be changed for it."""
    return f"{problem} ({gates.GATE_RULES['section-check']})" if problem.startswith("section-check=") else problem


def repair_brief(brief: str, problems: list[str]) -> str:
    return (brief.rstrip() + "\n\n## Repair\n\nThe worker's checks found these problems in your deliverables:\n\n"
            + "\n".join(f"- {repair_line(p)}" for p in problems[:60])
            + "\n\nRepair these problems in place; change nothing else. Keep every file you already wrote, edit only "
              "what each problem names, and keep the report in its required shape.\n")


def board_additions(ctx: Context, ws: Workspace, name: str) -> dict[str, dict[str, list[tuple[str, str]]]]:
    """Under `[roadmap] supplier_gaps = "add"`, for the overlap report of a board package: `package <name>` ->
    supplier -> (id, unit text) of the units each package of the board checkout that records additions takes
    on main (`additions.apply_package`), when the package `name` records some; {} otherwise."""
    root, active = ws.board / ctx.cfg.board.packages_dir, ws.content / ctx.cfg.roadmap.active_dir
    if not (ws.package(ctx.cfg, name) / additions.RECORDS).is_file():
        return {}
    out = {}
    for record in sorted(root.glob(f"**/{additions.RECORDS}")) if root.is_dir() else []:
        pkg = record.parent
        label = pkg.relative_to(root).as_posix()
        carried, _problems = additions.apply_package(pkg, label, active)
        out[f"package {label}"] = {c.supplier: [(u.id, "\n".join(c.readme.split("\n")[u.start:u.end]).strip())
                                                for u in c.units.values() if u.id] for c in carried.values()}
    return out


def deliverables(job: Job, ctx: Context) -> set[str]:
    """The board files the job may submit (`board.allowed_paths`), its supplier additions included under
    `[roadmap] supplier_gaps = "add"`."""
    return board.allowed_paths(job, ctx.cfg.board.packages_dir, board.order_file(ctx.cfg), adds_to_suppliers(ctx.cfg))


def scan_problems(result: gates.GateResult) -> list[str]:
    return [f"{k}={v}: " + "; ".join(str(getattr(h, "text", h)) for h in result.details.get(k, [])[:3])
            for k, v in result.counts.items() if v]
