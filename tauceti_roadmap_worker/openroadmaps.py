"""Every open roadmap pull request, searchable, and a resolver for the citations a roadmap makes.

Neither the ownership of an object by another open pull request nor a citation of a section that a
sibling has since renumbered can be seen from main or from the merge order. This module gives
authors and reviewers the open work itself:

* `refresh` lists the content repository's open pull requests that add or change a roadmap folder
  (one GraphQL listing) and fetches their heads into a full bare mirror of the repository shared by
  every worker of the host (`<state>/open-roadmaps/mirror.git`, a few seconds and tens of MB), under a
  lock, at most once per `MAX_AGE`. The index is `<state>/open-roadmaps/index.json`.
* `grep` searches the README and Suggested.lean of every roadmap on main and of the roadmap folders
  each open pull request carries, at its head; `show` prints one of those files.
* An aggregate pull request (`[prreview] aggregate_prs`) is no roadmap pull request: it is not in the
  index's `prs`, which everything done roadmap by roadmap reads. Its head is in the mirror all the same
  and its entry under `aggregates`, so that a roadmap only it carries (its member closed in its favour)
  is listed, searched, shown and resolved like any open roadmap, labelled `#<pr> (aggregate)`.
* `resolve` checks a README's cross-roadmap citations (`Name §1.2`, `Name Layer 3`, `Name A1.2`)
  against the cited roadmap on main and at the heads of the open pull requests that carry it, and its
  backticked Lean names against the pinned libraries' sources (and `TauCetiRoadmap.<Name>.x` against
  that roadmap's Suggested.lean). It reports only what is found nowhere: a citation whose id the cited
  roadmap does not contain at all, a cited roadmap that exists neither on main nor in an open pull
  request, a Lean name whose last component occurs nowhere in the sources. These are hints for the
  agent, never gates: generated Lean names (`to_additive`, `simps`, structure projections) can be
  missing literally.

Everything works from the local mirror: an agent runs `grep`, `show` and `resolve` with no GitHub
token, and only `refresh` reads GitHub.
"""

from __future__ import annotations

import datetime as dt
import fcntl
import hashlib
import json
import os
import re
import subprocess
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

from . import gitops, sectiontags
from .gh import GHError


def git(cwd, *args: str, check: bool = True) -> str:
    return gitops.git(cwd, *args, check=check)

MAX_AGE = 1800                 # seconds an index is used before it is rebuilt
FETCH_BATCH = 100              # pull-request refspecs per `git fetch`
TEXT_WIDTH = 240               # characters of a matching line shown
FILES = ("README.md", "Suggested.lean")
# git's message when the remote has no head ref for an open pull request. GitHub lists such a pull
# request as open (its head repository was deleted, or the ref was never written), and one of them
# must not stop every fetch.
MISSING_HEAD = re.compile(r"couldn't find remote ref refs/pull/(\d+)/head")

NODE = """number title isDraft headRefOid reviewDecision author { login }
              labels(first: 50) { pageInfo { hasNextPage } nodes { name } }
              commits(last: 1) { nodes { commit { oid committedDate } } }
              files(first: 100) { totalCount nodes { path changeType } }"""
QUERY = """query($owner: String!, $name: String!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequests(states: OPEN, first: 50, after: $after, orderBy: {field: CREATED_AT, direction: ASC}) {
      pageInfo { hasNextPage endCursor }
      nodes { """ + NODE + """ }
    }
  }
}"""


def by_number(numbers) -> str:
    """One GraphQL query for the pull requests `numbers`, each with the fields of the listing (`QUERY`)
    and its state (`inventory`'s `numbers`)."""
    fields = " ".join(f"p{int(n)}: pullRequest(number: {int(n)}) {{ state {NODE} }}" for n in numbers)
    return f"query($owner: String!, $name: String!) {{ repository(owner: $owner, name: $name) {{ {fields} }} }}"


def home(state: Path) -> Path:
    return Path(state) / "open-roadmaps"


def mirror(state: Path) -> Path:
    return home(state) / "mirror.git"


def index_path(state: Path) -> Path:
    return home(state) / "index.json"


def pr_ref(number: int) -> str:
    return f"refs/open/{number}"


@contextmanager
def _lock(state: Path):
    home(state).mkdir(parents=True, exist_ok=True)
    with open(home(state) / ".lock", "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


ROADMAP_FILES = ("README.md", "Suggested.lean", "metadata.toml")


def touched_folders(paths: list[str], dirs: tuple[str, ...]) -> list[str]:
    """Every roadmap folder a pull request's changed paths touch, by its full path: the folder of each
    changed README.md, Suggested.lean or metadata.toml under a roadmap directory, at any depth. Two
    folders of the same name (`Completed/Twin`, `TauCetiRoadmap/Twin`) are both there."""
    out: list[str] = []
    for path in paths:
        parts = path.split("/")
        folder = "/".join(parts[:-1])
        if len(parts) >= 3 and parts[0] in dirs and parts[-1] in ROADMAP_FILES and folder not in out:
            out.append(folder)
    return out


def roadmap_folders(paths: list[str], dirs: tuple[str, ...]) -> dict[str, str]:
    """Roadmap name -> folder for the roadmaps a pull request's changed paths touch (`touched_folders`;
    `TauCetiRoadmap/RepresentationTheory/CharacterTheory/README.md` is CharacterTheory). Keyed by name,
    so of two folders of the same name only the first is here: `touched_folders` has both."""
    out: dict[str, str] = {}
    for folder in touched_folders(paths, dirs):
        out.setdefault(folder.rsplit("/", 1)[-1], folder)
    return out


# How a pull request changes a file, in the words of the REST listing (`pulls/N/files`): GraphQL's
# `PatchStatus`, lower-cased, with DELETED read as `removed`.
CHANGES = {"ADDED": "added", "DELETED": "removed", "MODIFIED": "modified", "RENAMED": "renamed", "COPIED": "copied",
           "CHANGED": "changed"}


def changed_files(gh, repo: str, pr: dict) -> list[dict]:
    """A listed pull request's changed files: [{path, change}] (`added`, `removed`, `modified`,
    `renamed`, ...). The listing gives the first 100; a pull request with more is read from the REST
    listing (rare), which also names the old path of a renamed file (`previous`)."""
    files = pr.get("files") or {}
    nodes = [f for f in files.get("nodes") or [] if isinstance(f, dict)]
    if int(files.get("totalCount") or 0) <= len(nodes):
        return [{"path": f.get("path", ""), "change": CHANGES.get(f.get("changeType") or "", "modified")}
                for f in nodes]
    out = []
    for f in gh.api(f"repos/{repo}/pulls/{pr['number']}/files?per_page=100", paginate=True) or []:
        item = {"path": f.get("filename", ""), "change": f.get("status") or "modified"}
        if f.get("previous_filename"):
            item["previous"] = f["previous_filename"]
        out.append(item)
    return out


def label_names(gh, repo: str, pr: dict) -> list[str]:
    """Every label of a listed pull request: the listing's first page, and, when it has more, all of them
    from the REST listing of its labels (`issues/N/labels`, every page; rare). When that read fails the
    first page stands: a review label among those left out is then found added by the pull request's own
    read under the reviews lock, which gives every label, and the pull request is left to the next run
    (`intake.sync_pr_reviews`)."""
    labels = pr.get("labels") or {}
    names = [x.get("name", "") for x in labels.get("nodes") or [] if isinstance(x, dict)]
    if not (labels.get("pageInfo") or {}).get("hasNextPage"):
        return names
    try:
        every = gh.api(f"repos/{repo}/issues/{pr['number']}/labels?per_page=100", paginate=True) or []
    except GHError:
        return names
    return [x.get("name", "") for x in every if isinstance(x, dict)]


def head_date(pr: dict) -> str:
    """The committer date of a listed pull request's head commit (ISO 8601 in UTC, as GitHub gives it),
    which a push of a new commit, a rebase or a merge of the base branch sets: when the head was made.
    '' when the listing does not give it for that head."""
    nodes = [n for n in ((pr.get("commits") or {}).get("nodes") or []) if isinstance(n, dict)]
    commit = (nodes[-1].get("commit") or {}) if nodes else {}
    return str(commit.get("committedDate") or "") if commit.get("oid") == pr.get("headRefOid") else ""


def inventory(gh, repo: str, dirs: tuple[str, ...], any_file: bool = False, skip=(),
              aggregates: list[dict] | None = None, numbers=None) -> list[dict]:
    """The repository's open pull requests that touch a roadmap folder: number, title, author, head,
    the date of the head commit (`pushed`, `head_date`), draft, labels, the roadmap folders they touch
    (`roadmap_folders`), and every changed file with how it changes (`changed_files`). With `any_file`,
    also those whose only changes under `dirs` are other files (an extra Lean file of a roadmap).
    `skip`: pull request numbers that are left out (`[prreview] aggregate_prs`: an aggregate
    carries folders its members are reviewed in, and is nobody's roadmap pull request). When the list
    `aggregates` is given, the entry of each of them that touches a roadmap folder is appended to it
    instead (the same entry, with `aggregate: True`), so that what it carries can be found and read.

    One GraphQL request per 50 open pull requests, each with its labels, its last commit and first 100
    changed files.
    The change of a file is a field of the file nodes the request lists anyway, so it costs nothing:
    GitHub prices a request by the nodes its connections may return, not by their fields (about one
    point of the 5,000 an hour per page). A pull request with more than 100 changed files costs one
    REST read more, and one with more than 50 labels another (`label_names`: its labels are all read).

    `numbers`: those pull requests alone, read by number (`by_number`, one request per 50), the open
    ones among them as the listing would give them."""
    owner, name = repo.split("/", 1)
    out, after, skipped = [], None, {int(n) for n in skip}
    wanted = sorted({int(n) for n in numbers}) if numbers is not None else None
    while True:
        if wanted is not None:
            nodes = []
            for i in range(0, len(wanted), 50):
                found = gh.graphql(by_number(wanted[i:i + 50]), owner=owner, name=name).get("repository") or {}
                nodes += [found[f"p{n}"] for n in wanted[i:i + 50]
                          if isinstance(found.get(f"p{n}"), dict) and found[f"p{n}"].get("state") == "OPEN"]
            page = {"nodes": nodes}
        else:
            data = gh.graphql(QUERY, owner=owner, name=name, after=after)
            page = ((data.get("repository") or {}).get("pullRequests") or {})
        for pr in page.get("nodes") or []:
            aggregate = pr.get("number") in skipped
            if aggregate and aggregates is None:
                continue
            files = changed_files(gh, repo, pr)
            paths = [f["path"] for f in files]
            folders = roadmap_folders(paths, dirs)
            under = any_file and any(p.startswith(d.rstrip("/") + "/") for p in paths for d in dirs)
            if folders or under:
                entry = {"pr": pr["number"], "title": pr.get("title", ""), "head": pr.get("headRefOid", ""),
                         "pushed": head_date(pr),
                         "author": (pr.get("author") or {}).get("login", ""), "draft": bool(pr.get("isDraft")),
                         # a human has approved it: the board files nothing that could push to it
                         "approved": pr.get("reviewDecision") == "APPROVED",
                         "labels": label_names(gh, repo, pr),
                         "roadmaps": list(folders), "folders": folders, "files": files}
                if aggregate:
                    aggregates.append({**entry, "aggregate": True})
                else:
                    out.append(entry)
        info = page.get("pageInfo") or {}
        if not info.get("hasNextPage"):
            return out
        after = info.get("endCursor")


def readme_folders(gh, repo: str, branch: str, active_dir: str) -> set[str]:
    """The folders under `active_dir` that hold a README.md on `branch`, relative to it
    (`RepresentationTheory/CompactGroups`), at any depth: one REST read of the branch's recursive tree
    (GitHub truncates it past 100,000 entries, far beyond a roadmap repository)."""
    data = gh.api(f"repos/{repo}/git/trees/{quote(branch, safe='')}?recursive=1") or {}
    prefix, tail = active_dir.rstrip("/") + "/", "/README.md"
    paths = (t.get("path", "") for t in data.get("tree") or [] if isinstance(t, dict) and t.get("type") == "blob")
    return {p[len(prefix):-len(tail)] for p in paths if p.startswith(prefix) and p.endswith(tail)}


def _main_ref(branch: str) -> str:
    return f"refs/heads/{branch}"


def main_roadmaps(state: Path, branch: str, dirs: tuple[str, ...]) -> dict[str, str]:
    """Roadmap name -> its folder on main, in the mirror: every folder under the roadmap directories
    that holds a README.md, at any depth."""
    out = {}
    listing = git(mirror(state), "ls-tree", "-r", "--name-only", _main_ref(branch), "--", *dirs, check=False)
    for path in listing.splitlines():
        parts = path.split("/")
        if len(parts) >= 3 and parts[-1] == "README.md":
            out.setdefault(parts[-2], "/".join(parts[:-1]))
    return out


def load(state: Path) -> dict:
    try:
        data = json.loads(index_path(state).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def age(index: dict, now: dt.datetime | None = None) -> float:
    try:
        built = dt.datetime.fromisoformat(index["at"].replace("Z", "+00:00"))
    except (KeyError, ValueError, AttributeError):
        return float("inf")
    return ((now or dt.datetime.now(dt.UTC)) - built).total_seconds()


def _head_from_merge(repo_dir: Path, number: int, want: str) -> bool:
    """Write the open ref of pull request `number` from GitHub's test merge of it, whose second parent
    is the head, when the remote has the merge ref and that parent is `want`, the head GitHub lists."""
    scratch = f"refs/open-merge/{number}"
    try:
        git(repo_dir, "fetch", "-q", "--no-tags", "origin", f"+refs/pull/{number}/merge:{scratch}")
        head = git(repo_dir, "rev-parse", "--verify", "-q", f"{scratch}^2").strip()
        if not head or head != want:
            return False
        git(repo_dir, "update-ref", pr_ref(number), head)
        return True
    except gitops.GitError:
        return False
    finally:
        git(repo_dir, "update-ref", "-d", scratch, check=False)


def refresh(gh, cfg, *, force: bool = False, now: dt.datetime | None = None, any_file: bool = False,
            max_age: float = MAX_AGE) -> dict:
    """The index of open roadmap pull requests, rebuilt when older than `max_age` (or `force`): the
    listing from GitHub, every head fetched into the shared mirror, stale heads dropped. With
    `any_file`, it also lists the pull requests whose only changes under the roadmap directories are
    other files (an extra Lean file of a roadmap: `inventory`). A pull request whose head ref the
    remote does not have is read from its test merge when that has the listed head as second parent
    (`_head_from_merge`); otherwise it is left out and its number recorded under `unfetched`. Raises
    on any other GitHub or git failure; the caller decides what a missing index means.

    The aggregate pull requests (`[prreview] aggregate_prs`) are not in `prs`: everything done roadmap
    by roadmap or pull request by pull request leaves them out. Their heads are fetched all the same and
    their entries kept under `aggregates`, so that a roadmap only an aggregate carries can be found and
    read (`sources_for`, `read`, `rows`, `grep`); one whose head cannot be fetched is left out (and
    not listed under `unfetched`, which names pull requests of `prs`)."""
    state, repo, branch = cfg.state_dir(), cfg.repositories.content, cfg.project.branch
    dirs = (cfg.roadmap.active_dir, cfg.roadmap.completed_dir)
    with _lock(state):
        current = load(state)
        if not force and current.get("repo") == repo and age(current, now) < max_age:
            current["tags_only"] = bool(cfg.prreview.tags_only)
            return current
        # GitHub first: nothing is cloned when it cannot be read
        aggregates: list[dict] = []
        prs = inventory(gh, repo, dirs, any_file=any_file, skip=cfg.prreview.aggregate_prs, aggregates=aggregates)
        if not (mirror(state) / "HEAD").exists():
            mirror(state).parent.mkdir(parents=True, exist_ok=True)
            git(None, "clone", "-q", "--bare", "--no-tags", gitops.url(repo), str(mirror(state)))
        heads = {p["pr"]: f"+refs/pull/{p['pr']}/head:{pr_ref(p['pr'])}" for p in prs + aggregates}
        refspecs = [f"+refs/heads/{branch}:{_main_ref(branch)}"] + list(heads.values())
        unfetched: list[int] = []
        for i in range(0, len(refspecs), FETCH_BATCH):
            batch = refspecs[i:i + FETCH_BATCH]
            while batch:
                try:
                    git(mirror(state), "fetch", "-q", "--no-tags", "origin", *batch)
                    break
                except gitops.GitError as exc:
                    found = MISSING_HEAD.search(str(exc))
                    gone = heads.get(int(found.group(1))) if found else None
                    if gone is None or gone not in batch:
                        raise
                    batch.remove(gone)
                    unfetched.append(int(found.group(1)))
        listed = {p["pr"]: p.get("head", "") for p in prs + aggregates}
        unfetched = [n for n in unfetched if not _head_from_merge(mirror(state), n, listed[n])]
        prs = [p for p in prs if p["pr"] not in unfetched]
        numbers = {p["pr"] for p in aggregates}
        aggregates = [p for p in aggregates if p["pr"] not in unfetched]
        unfetched = [n for n in unfetched if n not in numbers]
        keep = {pr_ref(p["pr"]) for p in prs + aggregates}
        for ref in git(mirror(state), "for-each-ref", "--format=%(refname)", "refs/open/").split():
            if ref not in keep:
                git(mirror(state), "update-ref", "-d", ref, check=False)
        on_main = main_roadmaps(state, branch, dirs)
        for p in prs + aggregates:
            p["adds"] = [n for n in p["roadmaps"] if n not in on_main]
        index = {"at": (now or dt.datetime.now(dt.UTC)).strftime("%Y-%m-%dT%H:%M:%SZ"), "repo": repo, "branch": branch,
                 "main": git(mirror(state), "rev-parse", _main_ref(branch)).strip(), "dirs": list(dirs),
                 "main_roadmaps": sorted(on_main), "main_folders": on_main, "prs": prs,
                 "unfetched": sorted(unfetched),
                 # `[prreview] tags_only` as it was when the index was built (`overlaps._changes` reads it)
                 "tags_only": bool(cfg.prreview.tags_only)}
        if aggregates:
            index["aggregates"] = aggregates
        tmp = index_path(state).with_suffix(".tmp")
        tmp.write_text(json.dumps(index, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, index_path(state))
        return index


def aggregate_label(p: dict) -> str:
    """How an aggregate pull request is named wherever a roadmap it carries is found: `#123 (aggregate)`."""
    return f"#{p['pr']} (aggregate)"


def _carried(index: dict) -> set[str]:
    """The roadmaps on main or in an open roadmap pull request of `prs`: those an aggregate need not
    stand for."""
    return set(index.get("main_roadmaps", [])) | {n for p in index.get("prs", []) for n in p["roadmaps"]}


def rows(index: dict) -> list[str]:
    """One line per open roadmap pull request, for `list` and the briefs, then one per aggregate with
    the roadmaps it carries (`(only here)`: neither on main nor in another open pull request)."""
    out = []
    for p in index.get("prs", []):
        names = ", ".join(f"{n} (new)" if n in p.get("adds", []) else n for n in p["roadmaps"])
        out.append(f"#{p['pr']}  {names}  @{p['author']}  {p['head'][:7]}{'  draft' if p.get('draft') else ''}  "
                   f"{p['title'][:100]}")
    carried, aggregates = _carried(index), index.get("aggregates", [])
    for p in aggregates:
        elsewhere = carried | {n for q in aggregates if q is not p for n in q["roadmaps"]}
        names = ", ".join(n if n in elsewhere else f"{n} (only here)" for n in p["roadmaps"])
        out.append(f"{aggregate_label(p)}  {names}  @{p['author']}  {p['head'][:7]}"
                   f"{'  draft' if p.get('draft') else ''}  {p['title'][:100]}")
    return out


def _paths(index: dict, name: str, files=FILES, pr: dict | None = None) -> list[str]:
    """The files of roadmap `name` in a pull request's tree (its folder there) or on main."""
    folder = ((pr or {}).get("folders") or {}).get(name) or (index.get("main_folders") or {}).get(name)
    folders = [folder] if folder else [f"{d}/{name}" for d in index.get("dirs", [])]
    return [f"{f}/{file}" for f in folders for file in files]


def sources_for(index: dict, name: str, aggregates: bool = True) -> list[tuple[str, str]]:
    """(label, tree-ish) of every place the roadmap `name` can be read: main, then each open pull
    request that carries it, at its head, then (unless `aggregates` is false) each aggregate pull
    request that carries it, at its head (`#123 (aggregate)`)."""
    out = []
    if name in index.get("main_roadmaps", []):
        out.append(("main", _main_ref(index.get("branch", "main"))))
    out += [(f"#{p['pr']}", pr_ref(p["pr"])) for p in index.get("prs", []) if name in p["roadmaps"]]
    if aggregates:
        out += [(aggregate_label(p), pr_ref(p["pr"])) for p in index.get("aggregates", []) if name in p["roadmaps"]]
    return out


def read(state: Path, index: dict, treeish: str, name: str, file: str = "README.md") -> str:
    """The text of roadmap `name`'s `file` at a tree-ish of the mirror ('' when absent): main, or the
    head of an open pull request or of an aggregate."""
    pr = next((p for p in [*index.get("prs", []), *index.get("aggregates", [])] if pr_ref(p["pr"]) == treeish),
              None)
    for path in _paths(index, name, (file,), pr):
        text = git(mirror(state), "show", f"{treeish}:{path}", check=False)
        if text:
            return text
    return ""


def grep(state: Path, index: dict, pattern: str, *, fixed: bool = False, ignore_case: bool = False,
         lean: bool = True, readme: bool = True, limit: int = 200) -> list[str]:
    """Matching lines of the roadmaps on main and of the folders each open pull request carries, at its
    head: `main: <path>:<line>: <text>` or `#<pr> <Name> (@author): <path>:<line>: <text>`. An
    aggregate is searched only in the folders of the roadmaps that neither main nor an open pull
    request of `prs` carries (the others are found there), as `#<pr> (aggregate) <Name> (@author)`."""
    files = tuple(f for f, on in (("README.md", readme), ("Suggested.lean", lean)) if on)
    if not files:
        return []
    flags = ["-n", "-I", "-F" if fixed else "-E"] + (["-i"] if ignore_case else [])
    targets = []          # open work first: main is in every worker's checkout already
    for p in index.get("prs", []):
        paths = [path for n in p["roadmaps"] for path in _paths(index, n, files, p)]
        targets.append((f"#{p['pr']} {', '.join(p['roadmaps'])} (@{p['author']})", pr_ref(p["pr"]), paths))
    carried = _carried(index)
    for p in index.get("aggregates", []):
        names = [n for n in p["roadmaps"] if n not in carried]
        carried |= set(names)            # a second aggregate carrying them is not searched again
        if names:
            paths = [path for n in names for path in _paths(index, n, files, p)]
            targets.append((f"{aggregate_label(p)} {', '.join(names)} (@{p['author']})", pr_ref(p["pr"]), paths))
    targets.append(("main", _main_ref(index.get("branch", "main")),
                    [f"{d}/*/{f}" for d in index.get("dirs", []) for f in files]))
    out, more = [], 0
    for label, ref, paths in targets:
        result = subprocess.run(["git", "-C", str(mirror(state)), "grep", *flags, "-e", pattern, ref, "--", *paths],
                                capture_output=True, text=True)
        if result.returncode not in (0, 1):
            raise ValueError(result.stderr.strip()[:300] or "git grep failed")
        for line in result.stdout.splitlines():
            line = line.removeprefix(ref + ":")
            path, _, rest = line.partition(":")
            number, _, text = rest.partition(":")
            text = " ".join(text.split())
            if len(out) < limit:
                out.append(f"{label}: {path}:{number}: {text[:TEXT_WIDTH]}")
            else:
                more += 1
    if more:
        out.append(f"... {more} more matching lines: narrow the pattern")
    return out


# --- resolving a README's citations ----------------------------------------------------------------

CAMEL = r"[A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*)+"
MIN_NAME = 8      # shorter CamelCase words before a section sign are source keys (`McNinch §2.2`, `TopK T1.5`)
NOT_ROADMAPS = {"TauCeti", "TauCetiRoadmap", "Mathlib", "GitHub", "LeanSearch", "MathOverflow", "ArXiv", "Loogle"}
CITE_TAIL = (r",?\s+(?:§§?\s?(?P<sec>[0-9A-Za-z](?:[\w.]*[0-9A-Za-z])?)|Layers?\s+(?P<layer>\d+)"
             r"|(?P<pre>[A-Z]{1,3}\d+(?:\.[0-9A-Za-z]+)+))")
# What every match of CITE_TAIL contains (a section sign, "Layer", or an id such as A1.2): a line without it
# cites no id, and need not be searched with a `cite_pattern` of hundreds of names.
CITE_HINT = re.compile(r"§|Layer|[A-Z]\d+\.[0-9A-Za-z]")
LEAN_NAME = re.compile(r"`(@?[A-Za-z_][\w'!?₀-₉]*(?:\.[A-Za-z_][\w'!?₀-₉]*)+)`")
TOKEN = re.compile(r"[A-Za-z_][\w'!?₀-₉ₐ-ₜ]*")
ADDITIVE = (("add", "mul"), ("Add", "Mul"), ("zero", "one"), ("Zero", "One"), ("neg", "inv"), ("Neg", "Inv"),
            ("sub", "div"), ("Sub", "Div"), ("nsmul", "pow"), ("zsmul", "zpow"), ("sum", "prod"), ("Sum", "Prod"))


def cite_pattern(names) -> re.Pattern | None:
    """The cross-roadmap citations of the roadmaps `names` (`Name §1.2`, `Name Layer 3`, `Name A1.2`),
    the longest name tried first; None when there are no names."""
    names = sorted(set(names), key=len, reverse=True)
    return re.compile(r"\b(" + "|".join(map(re.escape, names)) + r")\b" + CITE_TAIL) if names else None


def cited_id(m: re.Match) -> tuple[str, bool]:
    """(the cited id, whether it is a layer number) of a `cite_pattern` match."""
    return (m.group("layer") or m.group("sec") or m.group("pre")).rstrip("."), bool(m.group("layer"))


def _labelled(text: str, token: str) -> bool:
    """`token` appears in a heading or at the start of a bold label or bullet of `text`."""
    tok = re.compile(r"(?<![\w.])§?\s?" + re.escape(token) + r"(?![\w])")
    for line in text.split("\n"):
        head = line.lstrip()
        if head.startswith(("#", "**", "- **", "* **", "<a ")) and tok.search(line):
            return True
    return False


def present(text: str, token: str, layer: bool = False) -> bool:
    """The cited id occurs in the roadmap: literally, or as item N of a numbered list under the heading
    or label of its parent id (`B1.4` is the fourth item under `## B1. Principal bundles`)."""
    if layer:
        return re.search(r"\bLayers?\s+" + re.escape(token) + r"\b", text) is not None
    if re.search(r"(?<![\w.])" + re.escape(token) + r"(?![\w])", text):
        return True
    parent, _, last = token.rpartition(".")
    return bool(parent and last.isdigit()) and _enumerated(text, parent, int(last))


FOREIGN = re.compile(CAMEL + r",?\s*$")      # text ending in a roadmap name: what follows is its id


@lru_cache(maxsize=2048)
def _id_pattern(token: str, layer: bool) -> re.Pattern:
    """An id where `defined` looks for it: after "Layer" for a layer, else not inside another id."""
    return re.compile((r"\bLayers?\s+" + re.escape(token) + r"(?!\d)") if layer else
                      (r"(?<![\w.])" + re.escape(token) + r"(?![\w])"))


def _lines_with(text: str, needle: str):
    """(start, end) of each line of `text` that contains `needle`, in order. One README is asked about every
    id its citations name, and a line without the id cannot define it: the text is searched, not split."""
    i = text.find(needle)
    while i >= 0:
        start, end = text.rfind("\n", 0, i) + 1, text.find("\n", i)
        end = len(text) if end < 0 else end
        yield start, end
        i = text.find(needle, end + 1)


def defined(text: str, token: str, layer: bool = False) -> bool:
    """The id is defined in the roadmap, not only mentioned: it occurs in a heading or a bold label (a
    bullet's too), anywhere in it (`### 1.3 Theta`, `### 1.1 Spinors (G1.1)`, `- **B1.2**`, `## Layer
    3: ...`) but not right after another roadmap's name (`## 2.1 Uses ModularForms §1.3` cites), or
    it is item N of the numbered list under its parent id. Stricter than `present`, which another
    roadmap's equal number cited in the text satisfies: two versions of one README are compared by
    this."""
    tok = _id_pattern(token, layer)
    for start, end in _lines_with(text, token):
        line = text[start:end]
        if not line.lstrip().startswith(("#", "**", "- **", "* **")):
            continue
        if any(not FOREIGN.search(line[:m.start()].rstrip("§ ")) for m in tok.finditer(line)):
            return True
    parent, _, last = token.rpartition(".")
    return not layer and bool(parent and last.isdigit()) and _enumerated(text, parent, int(last))


NUMBERED = re.compile(r"\s*\d+\.\s")


def _enumerated(text: str, parent: str, n: int) -> bool:
    """Whether the section headed by `parent` (a heading or bold label naming it) has at least n
    numbered items before the next heading."""
    tok = re.compile(r"(?<![\w.])§?\s?" + re.escape(parent) + r"(?![\w])")
    for start, end in _lines_with(text, parent):
        line = text[start:end]
        if line.lstrip().startswith(("#", "**")) and tok.search(line):
            items, at = 0, end + 1
            while at <= len(text):                  # the lines after it
                stop = text.find("\n", at)
                stop = len(text) if stop < 0 else stop
                following = text[at:stop]
                if following.startswith("#"):
                    break
                if NUMBERED.match(following):
                    items += 1
                at = stop + 1
            if items >= n:
                return True
    return False


def citation_problems(state: Path, index: dict, readme: str, own: str = "") -> list[str]:
    """`<line>: <citation>: <why>` for each cross-roadmap citation of `readme` found nowhere (a roadmap
    only an aggregate carries is found, at the aggregate's head). `readme` and the cited texts are read
    without their section tags (`sectiontags.strip_tags`): the line numbers are the file's."""
    readme = sectiontags.strip_tags(readme or "")
    known = _carried(index) | {n for p in index.get("aggregates", []) for n in p["roadmaps"]}
    cite = cite_pattern(known)
    unknown = re.compile(r"(?<![\w./])(" + CAMEL + r")" + CITE_TAIL)
    texts: dict[str, list[tuple[str, str]]] = {}
    out, seen = [], set()
    for number, line in enumerate(readme.split("\n"), 1):
        for m in unknown.finditer(line):
            name = m.group(1)
            if (name not in known and name != own and name not in NOT_ROADMAPS and len(name) >= MIN_NAME
                    and (name, "?") not in seen):
                seen.add((name, "?"))
                out.append(f"{number}: {m.group(0).strip()}: no roadmap {name} on main or in an open pull request")
        for m in cite.finditer(line) if cite else ():
            name = m.group(1)
            if name == own:
                continue
            token, layer = cited_id(m)
            if (name, token) in seen:
                continue
            seen.add((name, token))
            if name not in texts:
                texts[name] = [(label, sectiontags.strip_tags(read(state, index, ref, name) or ""))
                               for label, ref in sources_for(index, name)]
            where = texts[name]
            if any(present(text, token, layer=layer) for _label, text in where):
                continue
            checked = ", ".join(label for label, _t in where) or "nowhere"
            out.append(f"{number}: {m.group(0).strip()}: {name} has no {'Layer ' if layer else ''}{token} "
                       f"(checked {checked})")
    return out


def packages_dir(content: Path | None = None) -> Path | None:
    """The pinned Lake packages to resolve Lean names against: the content checkout's (wired to its
    pin every round, so never another pin's), else, without a checkout, the host's shared ones
    (`TAUCETI_ROADMAP_LAKE_PACKAGES`)."""
    if content:
        candidate = Path(content) / ".lake" / "packages"
    elif os.environ.get("TAUCETI_ROADMAP_LAKE_PACKAGES"):
        candidate = Path(os.environ["TAUCETI_ROADMAP_LAKE_PACKAGES"])
    else:
        return None
    return candidate if (candidate / "mathlib").is_dir() else None


def library_tokens(state: Path, packages: Path) -> set[str]:
    """Every identifier token of the pinned Mathlib and Tau Ceti sources, cached per pin under the
    state directory (the first build reads every source file once)."""
    roots = [packages / "mathlib" / "Mathlib", packages / "TauCeti" / "TauCeti"]
    revs = [git(r.parent, "rev-parse", "HEAD", check=False).strip() or str(r.stat().st_mtime if r.exists() else 0)
            for r in roots]
    cache = home(state) / f"tokens-{hashlib.sha256('|'.join(revs).encode()).hexdigest()[:16]}.txt"
    if cache.is_file():
        return set(cache.read_text(encoding="utf-8").split("\n"))
    tokens: set[str] = set()
    for root in roots:
        for path in root.rglob("*.lean") if root.is_dir() else ():
            try:
                tokens.update(TOKEN.findall(path.read_text(encoding="utf-8", errors="replace")))
            except OSError:
                continue
    cache.parent.mkdir(parents=True, exist_ok=True)
    tmp = cache.with_suffix(".tmp")
    tmp.write_text("\n".join(sorted(tokens)), encoding="utf-8")
    os.replace(tmp, cache)
    return tokens


def _multiplicative(name: str) -> str:
    for add, mul in ADDITIVE:
        name = name.replace(add, mul)
    return name


def name_problems(state: Path, index: dict, readme: str, lean: str, tokens: set[str] | None,
                  own: str = "") -> list[str]:
    """`<where>: <name>: <why>` for each backticked Lean name of the README (and each name Suggested.lean
    uses after `TauCetiRoadmap.`) that occurs nowhere: `TauCetiRoadmap.<Name>.x` in that roadmap's
    Suggested.lean on main or at an open head; any other qualified name in the pinned sources."""
    out, seen = [], set()
    roadmap_lean: dict[str, str] = {}
    first: dict[str, int] = {}           # each name at its first line, in document order
    for n, line in enumerate(readme.split("\n"), 1):
        for m in LEAN_NAME.finditer(line):
            first.setdefault(m.group(1).lstrip("@"), n)
    for full, n in sorted(first.items(), key=lambda item: (item[0], item[1])):
        where = f"README {n}"
        if full in seen:
            continue
        seen.add(full)
        parts = full.split(".")
        last = parts[-1]
        if parts[0] == "TauCetiRoadmap" and len(parts) >= 3:
            target = parts[1]
            if target not in roadmap_lean:
                roadmap_lean[target] = lean if target == own else "\n".join(
                    read(state, index, ref, target, "Suggested.lean") for _l, ref in sources_for(index, target))
            text = roadmap_lean[target]
            if text and not present(text, last):
                out.append(f"{where}: {full}: not in {target}'s Suggested.lean on main or at an open head")
            continue
        if tokens is None or parts[0] in ("TauCetiRoadmap",):
            continue
        if last not in tokens and _multiplicative(last) not in tokens:
            out.append(f"{where}: {full}: `{last}` occurs nowhere in the pinned Mathlib and Tau Ceti sources "
                       "(a generated name? check it with #check)")
    return out


def resolve(state: Path, index: dict, readme: str, *, own: str = "", lean: str = "",
            packages: Path | None = None) -> tuple[list[str], list[str], str]:
    """(citation problems, name problems, a note on what could not be checked)."""
    note = ""
    tokens = None
    if packages is not None:
        try:
            tokens = library_tokens(state, packages)
        except OSError as exc:
            note = f"Lean names were not checked: the pinned sources could not be read ({exc})"
    else:
        note = "Lean names outside TauCetiRoadmap were not checked: no pinned Lake packages on this host"
    return citation_problems(state, index, readme, own), name_problems(state, index, readme, lean, tokens, own), note


def report(citations: list[str], names: list[str], note: str, index: dict, what: str) -> str:
    """The resolver's result as Markdown, for a job's scratch folder and the command line."""
    count = len(index.get("aggregates", []))
    also = f" and {count} aggregate{'s' if count != 1 else ''}" if count else ""
    lines = [f"# Citations of {what}", "",
             f"Checked against main ({index.get('main', '')[:7]}) and {len(index.get('prs', []))} open roadmap pull "
             f"requests{also} at their heads (index of {index.get('at', '?')}). Only what is found nowhere is listed; "
             "these are leads to check, not verdicts.", ""]
    lines += ["## Cross-roadmap citations found nowhere", ""] + ([f"- {c}" for c in citations] or ["None."]) + [""]
    lines += ["## Lean names found nowhere", ""] + ([f"- {n}" for n in names] or ["None."])
    if note:
        lines += ["", note + "."]
    return "\n".join(lines) + "\n"
