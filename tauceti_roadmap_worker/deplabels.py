"""The dependency label (`roadmaps dependency-labels`), recomputed from the open pull requests as they are.

The label (`--label`, else `[prreview] dependency_label`; `awaiting-dependencies` on the content
repository) is on an open roadmap pull request exactly while it waits for another pull request. Every
run works it out again from the current state, and nothing is kept between runs:

* every open pull request that changes a file under the roadmap directories, its head fetched into the
  host's mirror for this run (`openroadmaps.refresh(force=True, any_file=True)`); a refresh that fails
  stops the run before anything is written, except that an open pull request whose head ref GitHub
  does not have is left out of the run, its labels as they are, and logged;
* every open pull request's current description, and the state (and, once closed, the added files) of
  every other pull request a description names, read in batches (`pull_states`);
* main as it is.

What a pull request waits for is `overlaps.dependency_record` of each roadmap folder it touches
(`roadmap_folders`, by full path: the folder of every README.md, Suggested.lean or metadata.toml it
changes, and the deepest folder holding a README.md above any other Lean file it changes; a progress
report touches none), read at its head: the README and every
Lean file of the folder, a nested roadmap's aside:

* every supplier roadmap its README names or its Lean files import that is not on main (with the open
  pull requests that add it, or none: a roadmap that exists nowhere waits too), and every open revision
  whose numbering it cites, less what the folder's own README already cites on main or at the merge
  base, supplier by supplier and id by id (`record_of`: a pin bump does not wait for a supplier its
  roadmap has long named); a supplier that a roadmap on main newly names is an UPWARD edge, which the
  dependency check rejects: it waits all the same, and the run logs it for the author to drop;
* every dependency its description declares (its `<!-- depends-on -->` block, then its prose), until
  `met`: a pull request that merged, or the one that added a roadmap another pull request has since
  brought to main (`added_at_base`: no folder of that name at its merge base); one closed without
  merging that did not add its roadmap never brings what is cited, so it still waits.

So a head whose AI acceptance was carried over a small repair, a description edited since the last
review, a supplier opened after it, or the first run on a backlog, are all read as they are now.

The label is added while a pull request waits for something and removed once it waits for nothing. A
pull request whose description, or the state of a pull request its description names, GitHub did not
give keeps its label as it is; only GitHub's `HTTP 404` says that a number is no pull request. A merged
pull request that still carries the label loses it.

The approval label (`--approval-label`, else `[prreview] approval_label`; none when both are empty) is
kept by the same run, on an open roadmap pull request exactly while a human approval is all that stands
between it and a merge: it carries the acceptance label (`[prreview] label`: the AI review accepted its
current head and, with `[prreview] label_waits_for_checks`, a run of `board sync` that can label, the
only writer that puts it on then, found no review round of it under way and no check of its title and
description due; that wait does not apply to a pull request of `operator_prs` or with the checks paused,
`text_per_run` or `per_run` 0) and not the label of a review its author has yet to answer (`[replies]
awaiting_author`), nor the label of a review that flagged its roadmap as possibly out of scope
(`[prreview] scope_label`), it waits for nothing (as above, and every answer came), it is no draft, no approving
review stands, no reviewer requests changes, it is not in the merge queue, and it does not conflict with
its base branch
(`merge_states`, read afresh for the pull requests the rest admits). A pull
request GitHub gave no answer for, or whose mergeability it had not computed after `TRIES` readings,
keeps the label as it is. Merged pull requests lose it.

Before GitHub is asked about them, the pull requests the rest admits have their imports checked
(`pinnedimports`): the Lean files a pull request adds or changes must import no library module that the
pins of its merge lack (the base branch's `lake-manifest.json`, or its own when it changes that file),
each pin's module list read once a run. A `build` check is from the last push, and on 2026-12-12 two
pull requests importing a module that main's new Tau Ceti pin had split into a directory carried the
label, were approved, and failed the merge queue 19 times. One with such an import is not ready
(`<file> imports <module>, which <package> at <rev> does not have`); one whose imports could not be
checked (the manifest not read, a module list not fetched) keeps the label as it is.

Last, `[prreview] approval_check` names a check run of the content repository (`sections`). It is not
required for merging, and it is from the last push: a citation of a supplier that has merged since is still
red there. So a pull request whose newest such run failed has the two scripts of that check run here, main's
copies, on its merge with main as it is (`section_verdicts`): one that still fails is not ready, one that
passes is, and one that could not be checked keeps the label as it is. A check run GitHub did not give
holds nothing back.

A pull request an operator handed to the maintainers (`[prreview] handed_over_prs`) is the exception:
the maintainers merge it on their own reading, without the acceptance label, so the approval label is
on it whatever else it carries or waits for, until an approving review stands or it merges. The scope
label is the exception to that: a pull request that carries it never has the approval label, handed over
or not, since whether it belongs in the project is still to be decided.
"""

from __future__ import annotations

import re
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import quote

from . import openroadmaps, overlaps, pinnedimports
from .gh import GHError, pr_writer

BATCH = 40
NOT_FOUND = re.compile(r"\(HTTP 404\)|\bHTTP 404\b")          # the status, never a pull request numbered 404
QUERY = "query($owner: String!, $name: String!) { repository(owner: $owner, name: $name) { %s } }"
BODY = "p%d: issueOrPullRequest(number: %d) { __typename ... on PullRequest { state body } }"
FILES = ("p%d: issueOrPullRequest(number: %d) { __typename ... on PullRequest { state "
         "files(first: 100) { totalCount nodes { path changeType } } } }")
STATES = {"OPEN": "open", "MERGED": "merged", "CLOSED": "closed"}
MERGE = ("p%d: issueOrPullRequest(number: %d) { __typename ... on PullRequest { state isDraft reviewDecision "
         "mergeable isInMergeQueue } }")
READ_BATCH = 50                # roadmap folders of a pull request read from the mirror at a time (`_texts`)
FAILED = frozenset({"failure", "timed_out", "startup_failure"})
CHECK_WORKERS = 4              # merges checked at once (`section_verdicts`), each about 40 s
CHECK_BUDGET = 8 * 60          # seconds for all of them; one not reached in time keeps its label
ERRORS = re.compile(r"^check_sections: .*?(\d+) errors?\.$", re.M)
TRIES = 3                      # readings of a mergeability GitHub has not computed yet (it computes on request)
PAUSE = 5.0                    # seconds between them


def rest_state(gh, repo: str, number: int, files: bool = False) -> dict | None:
    """{state, body} (with `files`: {state, added}, the paths it adds) of one pull request by REST;
    {"state": "absent"} when GitHub answers HTTP 404 (no such pull request: an issue's number, say);
    None when it gave no answer (a network error, a 5xx, a 403)."""
    try:
        data = gh.api(f"repos/{repo}/pulls/{number}") or {}
        listing = gh.api(f"repos/{repo}/pulls/{number}/files?per_page=100", paginate=True) or [] if files else []
        changes = {status: [f.get("filename", "") for f in listing if f.get("status") == status]
                   for status in ("added", "removed")}
    except GHError as exc:
        return {"state": "absent"} if NOT_FOUND.search(str(exc)) else None
    merged = data.get("merged") or data.get("merged_at")
    state = "open" if data.get("state") == "open" else "merged" if merged else "closed"
    return {"state": state, **changes} if files else {"state": state, "body": data.get("body") or ""}


def pull_states(gh, repo: str, numbers, *, files: bool = False, batch: int = BATCH) -> dict[int, dict | None]:
    """number -> {"state": "open" | "merged" | "closed", "body": ...} for a pull request (with `files`:
    "added", the paths it adds, instead of "body"), {"state": "absent"} for an issue's number or one
    GitHub says does not exist, None when GitHub did not answer. One GraphQL query per `batch`
    numbers; a batch the query fails for, a number it leaves empty, and a pull request with more than
    100 files are read one by one by REST (`rest_state`)."""
    owner, name = repo.split("/", 1)
    wanted = sorted({int(n) for n in numbers})
    out: dict[int, dict | None] = {}
    for i in range(0, len(wanted), batch):
        chunk = wanted[i:i + batch]
        try:
            data = gh.graphql(QUERY % " ".join((FILES if files else BODY) % (n, n) for n in chunk),
                              owner=owner, name=name) or {}
            nodes = data.get("repository") or {}
        except GHError:
            nodes = None
        for n in chunk:
            node = nodes.get(f"p{n}") if nodes is not None else None
            listing = (node or {}).get("files") or {}
            if not node or (files and int(listing.get("totalCount") or 0) > len(listing.get("nodes") or [])):
                out[n] = rest_state(gh, repo, n, files)
            elif node.get("__typename") != "PullRequest":
                out[n] = {"state": "absent"}
            elif files:
                out[n] = {"state": STATES.get(node.get("state") or "", "closed"),
                          **{key: [f.get("path", "") for f in listing.get("nodes") or [] if f.get("changeType") == kind]
                             for key, kind in (("added", "ADDED"), ("removed", "DELETED"))}}
            else:
                out[n] = {"state": STATES.get(node.get("state") or "", "closed"), "body": node.get("body") or ""}
    return out


def merge_states(gh, repo: str, numbers, *, batch: int = BATCH) -> dict[int, dict | None]:
    """number -> the node GitHub gives now for a pull request (`state`, `isDraft`, `reviewDecision`,
    `mergeable`, `isInMergeQueue`), None when it gave none. A `mergeable` of UNKNOWN means GitHub has not
    computed it; asking makes it compute, so those are read again, up to `TRIES` readings in all,
    `PAUSE` seconds apart."""
    owner, name = repo.split("/", 1)
    out: dict[int, dict | None] = {int(n): None for n in numbers}
    wanted = sorted(out)
    for attempt in range(max(TRIES, 1)):
        if not wanted:
            break
        if attempt:
            time.sleep(PAUSE)
        for i in range(0, len(wanted), batch):
            chunk = wanted[i:i + batch]
            try:
                nodes = (gh.graphql(QUERY % " ".join(MERGE % (n, n) for n in chunk), owner=owner, name=name)
                         or {}).get("repository") or {}
            except GHError:
                continue
            for n in chunk:
                node = nodes.get(f"p{n}")
                if node and node.get("__typename") == "PullRequest":
                    out[n] = node
        wanted = [n for n in wanted if out[n] is None or out[n].get("mergeable") == "UNKNOWN"]
    return out


def failed_checks(gh, repo: str, heads: dict[int, str], check: str) -> tuple[set[int], list[int]]:
    """(the pull requests of `heads`, number -> head commit, whose newest completed check run named `check`
    failed, those GitHub gave no answer for). Read over REST, which gives a public repository's check runs to a
    token without `checks: read`."""
    failed, unread = set(), []
    for number, head in sorted(heads.items()):
        try:
            got = gh.api(f"repos/{repo}/commits/{head}/check-runs?check_name={quote(check, safe='')}&per_page=100")
        except GHError:
            unread.append(number)
            continue
        done = [r for r in (got or {}).get("check_runs") or [] if r.get("name") == check and r.get("completed_at")]
        if done and max(done, key=lambda r: r["completed_at"]).get("conclusion") in FAILED:
            failed.add(number)
    return failed, unread


def section_verdict(state, branch: str, number: int, work: Path, deadline: float) -> tuple[bool | None, str]:
    """Whether the content repository's section and fingerprint checks pass on the merge of a pull request's
    head with `branch`, both as the mirror has them and with `branch`'s scripts: (True, ""), (False, why), or
    (None, why) when they gave no answer. The reason holds counts only, never the pull request's text."""
    from . import fprecords, sections          # here: fprecords imports the intake, which imports this module's callers
    base = f"refs/heads/{branch}"
    with fprecords.MergedTree(openroadmaps.mirror(state), base, head=openroadmaps.pr_ref(number), base=base,
                              work=work, base_name=branch) as tree:
        if not tree.ready:
            return None, "its section check could not be run"
        tree.deadline = deadline
        left = int(deadline - time.monotonic())
        if left < 1:
            return None, "its section check was not reached in this run"
        done = sections.execute(tree.tree, [sys.executable, "-B", "-E", "-s", sections.SCRIPT, "--base", tree.base],
                                min(left, sections.TIMEOUT), env={"TMPDIR": str(work)})
        if done.failure or done.returncode not in (0, 1) or sections.TRACEBACK in done.errors:
            return None, "its section check did not complete"
        if done.returncode:
            found = ERRORS.search(done.output)
            return False, f"its section check fails on {branch}" + (f" ({found[1]} errors)" if found else "")
        marks = tree.run()
        if not marks.completed:
            return None, "its fingerprint check did not complete"
        if marks.returncode and (marks.early or not marks.counts):
            return False, f"its fingerprint record cannot be read on {branch}: the check stopped at an error in it"
        if marks.returncode:
            lacking, wrong, moved = (marks.counts.get(k, 0) for k in ("unclassified", "problems", "moved"))
            return False, (f"its fingerprint record fails on {branch} ({lacking} changes unclassified, "
                           f"{wrong} problems with the record"
                           + (f", {moved} items a goal moves to another line of their key" if moved else "") + ")")
    return True, ""


def section_verdicts(state, branch: str, numbers) -> dict[int, tuple[bool | None, str]]:
    """`section_verdict` of each pull request of `numbers`, `CHECK_WORKERS` at once, in `CHECK_BUDGET` seconds."""
    numbers, deadline = sorted(numbers), time.monotonic() + CHECK_BUDGET
    if not numbers:
        return {}

    def one(number: int) -> tuple[bool | None, str]:
        if time.monotonic() >= deadline:
            return None, "its section check was not reached in this run"
        try:
            with tempfile.TemporaryDirectory(prefix="section-verdict-") as work:
                return section_verdict(state, branch, number, Path(work), deadline)
        except Exception as exc:  # noqa: BLE001 - one pull request's check never stops the run
            return None, f"its section check could not be run ({type(exc).__name__})"

    with ThreadPoolExecutor(CHECK_WORKERS) as pool:
        return dict(zip(numbers, pool.map(one, numbers)))


HANDED = "handed over by an operator: prreview.handed_over_prs"


def only_approval(node: dict | None) -> tuple[bool | None, str]:
    """Whether a human approval is all an accepted pull request that waits for nothing still needs, from
    its `merge_states` node, and why not: (True, ""), (False, the reason), or (None, the reason) when
    GitHub did not say."""
    if node is None:
        return None, "its state was not read"
    if node.get("state") != "OPEN":
        return False, "it is no longer open"
    if node.get("isDraft"):
        return False, "it is a draft"
    if node.get("reviewDecision") == "APPROVED":
        return False, "it is approved"
    if node.get("reviewDecision") == "CHANGES_REQUESTED":
        return False, "a reviewer requests changes"
    if node.get("isInMergeQueue"):
        return False, "it is in the merge queue"
    if node.get("mergeable") == "CONFLICTING":
        return False, "it conflicts with its base branch"
    if node.get("mergeable") != "MERGEABLE":
        return None, "GitHub has not said whether it merges"
    return True, ""


def _tree(state, ref: str, paths) -> list[str]:
    result = subprocess.run(["git", "-C", str(openroadmaps.mirror(state)), "ls-tree", "-r", "--name-only", ref, "--",
                             *paths], capture_output=True, text=True, check=False)
    return result.stdout.splitlines() if result.returncode == 0 else []


def roadmap_folders(state, index: dict, pr: dict) -> dict[str, list[str]]:
    """Roadmap folder -> the paths at the pull request's head of its README.md and of every Lean file in
    it, a nested roadmap's (a subfolder holding its own README.md) aside, for each roadmap folder
    the pull request touches: the folder of every README.md, Suggested.lean or metadata.toml it changes
    (`overlaps.folders_of`, by full path, so two folders of the same name are both here), and for every
    other Lean file it changes under the roadmap directories, the deepest folder above it that holds a
    README.md at the head (a progress report touches none). A folder without a README.md at the head (the pull request
    deletes the roadmap) waits for nothing."""
    ref, dirs = openroadmaps.pr_ref(pr["pr"]), tuple(index.get("dirs", []))
    folders = set(overlaps.folders_of(pr, dirs))
    others = [f["path"] for f in pr.get("files") or [] if f.get("path", "").split("/")[0] in dirs
              and f.get("path", "").endswith(".lean") and f.get("path", "").rsplit("/", 1)[0] not in folders]
    if others:
        listing = set(_tree(state, ref, sorted({p.split("/")[0] for p in others})))
        for path in others:
            parts = path.split("/")[:-1]
            for depth in range(len(parts), 1, -1):
                if "/".join(parts[:depth]) + "/README.md" in listing:
                    folders.add("/".join(parts[:depth]))
                    break
    out = {}
    listing = _tree(state, ref, [folder + "/" for folder in sorted(folders)]) if folders else []
    for folder in sorted(folders):
        files = [f for f in listing if f.startswith(folder + "/")]
        if folder + "/README.md" not in files:
            continue
        nested = {f.rsplit("/", 1)[0] for f in files if f.endswith("/README.md") and f.rsplit("/", 1)[0] != folder}
        leans = [f for f in files if f.endswith(".lean") and not any(f.startswith(n + "/") for n in nested)]
        out[folder] = [folder + "/README.md", *leans]
    return out


def _texts(state, ref: str, earlier: list[str], folders: dict[str, list[str]]):
    """(folder, its paths, its README at `ref`, its Lean files at `ref` joined, its README at each of
    `earlier` or None) for each folder of `roadmap_folders`, read from the mirror `READ_BATCH` folders at a
    time: a pull request that revises hundreds of roadmaps is a few reads, not a few for each."""
    items = list(folders.items())
    for i in range(0, len(items), READ_BATCH):
        chunk = items[i:i + READ_BATCH]
        specs = []
        for _folder, paths in chunk:
            specs += [f"{ref}:{path}" for path in paths] + [f"{at}:{paths[0]}" for at in earlier]
        texts = iter(overlaps._batch(state, specs))
        for folder, paths in chunk:
            head = [next(texts) for _ in paths]
            yield folder, paths, head[0] or "", "\n".join(t or "" for t in head[1:]), [next(texts) for _ in earlier]


def record_of(state, index: dict, pr: dict, body: str, changed) -> dict:
    """What the pull request brings that waits: the union of `overlaps.dependency_record` over the roadmap
    folders it touches, read at its head (`roadmap_folders`: every Lean file of a folder with its
    README). A supplier the same README already names on main or at the merge base, or an id of an
    open revision it already cites there, is not this pull request's to wait for (a pin bump or a
    progress edit of a roadmap whose README names an open supplier does not wait for it), unless its
    Lean files import the supplier or its description declares it. The same README is the folder's own,
    at its path; a folder new at its path has none, unless the pull request moves a roadmap there
    (`overlaps.rename_source`).

    The dependency check rejects an edge from a roadmap on main to one that is not as UPWARD
    (`depgraph.check_order`), and the remedy it asks of the author is to drop the edge, the newer
    roadmap consuming the one on main if anything. Until the edge is dropped, merging the pull request
    first would leave main citing a roadmap it lacks, so a supplier not on main that the README or Lean
    of a folder on main newly names is a wait like any other, and also `upward` (roadmap -> {prs, on})
    for the run to log."""
    ref = openroadmaps.pr_ref(pr["pr"])
    main_ref = f"refs/heads/{index.get('branch', 'main')}"
    base = overlaps._merge_base(state, main_ref, ref)
    kept = {r for _n, r in overlaps.declared_items(body, own=pr["pr"]) if r}
    suppliers: dict[str, set[int]] = {}
    upward: dict[str, dict[str, set]] = {}
    revisions: set[tuple[int, str]] = set()
    declared: set[tuple[int, str | None]] = set()
    main = set(index.get("main_roadmaps", []))
    earlier = [main_ref] + ([base] if base else [])
    for folder, paths, readme, lean, texts in _texts(state, ref, earlier, roadmap_folders(state, index, pr)):
        name = folder.rsplit("/", 1)[-1]
        record = overlaps.dependency_record(state, index, readme, lean, name, pr=pr["pr"], body=body, changed=changed)
        source = (overlaps.rename_source(state, base, ref, folder, pr.get("files") or [],
                                         index.get("main_folders") or {}, tuple(index.get("dirs", [])))
                  if not any(texts) else None)
        if source:
            texts = overlaps._batch(state, [f"{at}:{source}/README.md" for at in earlier])
        had: set[str] = set()
        cited: set[tuple[int, str]] = set()
        for text in dict.fromkeys(t for t in texts if t):     # main's and the merge base's, once when they agree
            before = overlaps.dependency_record(state, index, text, "", name, pr=pr["pr"], changed=changed)
            had |= {s["roadmap"] for s in before["suppliers"]}
            cited |= {(r["pr"], i) for r in before["revisions"] for i in r["ids"]}
        on_main = name in main and any(texts)
        had -= kept | set(overlaps.LEAN_IMPORT.findall(lean))
        for s in record["suppliers"]:
            if s["roadmap"] in had:
                continue
            suppliers.setdefault(s["roadmap"], set()).update(s["prs"])
            if on_main and s["cited"]:
                got = upward.setdefault(s["roadmap"], {"prs": set(), "on": set()})
                got["prs"].update(s["prs"])
                got["on"].add(name)
        revisions |= {(r["pr"], r["roadmap"]) for r in record["revisions"]
                      if any((r["pr"], i) not in cited for i in r["ids"])}
        declared |= {(d["pr"], d["roadmap"]) for d in record["declared"]}
    return {"suppliers": suppliers, "revisions": revisions, "declared": declared, "upward": upward}


def added_at_base(state, index: dict, number: int, roadmap: str) -> bool:
    """Whether the open pull request `number` was opened to add `roadmap`, which is on main now: no
    folder of that name holds a README.md anywhere under the roadmap directories at the merge base of
    main and its head (wherever main keeps it now: a roadmap main has since moved to Completed/ was
    there all along)."""
    main_ref = f"refs/heads/{index.get('branch', 'main')}"
    base = overlaps._merge_base(state, main_ref, openroadmaps.pr_ref(number))
    if not base:
        return False
    listing = _tree(state, base, index.get("dirs", []))
    return bool(listing) and not any(p.endswith(f"/{roadmap}/README.md") for p in listing)


def met(number: int, roadmap: str | None, state, index: dict, open_prs: set[int],
        states: dict[int, dict | None]) -> bool | None:
    """Whether a declared dependency (a pull request, with the roadmap a block item names when that is
    on main) is met: True, False, or None when GitHub did not say. A merged pull request is met, and so
    is a number that is no pull request. The pull request that added a roadmap (`added_at_base` while
    open, its added files once closed) is met once that roadmap is on main, whichever pull request
    brought it (a closed one that also removed a README of that name moved the roadmap, and added
    nothing); any other open one, or one closed without merging, is not."""
    if number in open_prs:
        return bool(roadmap) and added_at_base(state, index, number, roadmap)
    got = states.get(number)
    if got is None:
        return None
    if got["state"] in ("merged", "absent"):
        return True
    readme = f"/{roadmap}/README.md"
    return (bool(roadmap) and any(p.endswith(readme) for p in got.get("added") or [])
            and not any(p.endswith(readme) for p in got.get("removed") or []))


def merged_with(gh, repo: str, label: str) -> list[int] | None:
    """The merged pull requests that still carry `label` (one search, at most 100), or None when the
    search was not answered."""
    try:
        found = gh.api(f"search/issues?q={quote(f'repo:{repo} is:pr is:merged label:{label}')}&per_page=100") or {}
    except GHError:
        return None
    return sorted(int(i["number"]) for i in found.get("items") or [])


def run(ctx, label: str, approval: str = "") -> list[str]:
    """Bring `label` in line with what every open roadmap pull request waits for now (module docstring),
    and take it off merged pull requests; with `approval`, keep that label on the accepted pull requests
    a human approval alone would let merge. The log: one line per label written or left alone for want
    of an answer."""
    cfg = ctx.cfg
    repo, state = cfg.repositories.content, cfg.state_dir()
    index = openroadmaps.refresh(ctx.gh, cfg, force=True, any_file=True)
    prs = index.get("prs", [])
    lost = [f"#{n}: left out of this run, its labels as they are (GitHub has no head ref for it to fetch)"
            for n in index.get("unfetched", [])]
    open_prs = {p["pr"] for p in prs}
    bodies = {n: (got or {}).get("body") for n, got in pull_states(ctx.gh, repo, open_prs).items()}
    changed = overlaps.revisions(state, index)
    records = {p["pr"]: record_of(state, index, p, bodies[p["pr"]], changed) for p in prs
               if bodies.get(p["pr"]) is not None}
    named = {n for r in records.values() for n, _roadmap in r["declared"]} - open_prs
    states = pull_states(ctx.gh, repo, named, files=True)
    out = lost

    def write(method: str, number: int, why: str, label: str = label) -> None:
        path = f"repos/{repo}/issues/{number}/labels"
        try:
            if method == "POST":
                pr_writer(ctx).write("POST", path, {"labels": [label]})
            else:
                pr_writer(ctx).write("DELETE", f"{path}/{quote(label, safe='')}")
            out.append(f"#{number}: {label} {'added' if method == 'POST' else 'removed'} ({why})")
        except GHError as exc:
            out.append(f"#{number}: {label} not {'added' if method == 'POST' else 'removed'} "
                       f"({str(exc).splitlines()[0][:160]})")

    free: dict[int, bool | None] = {}          # waits for nothing: True, False, or None when not all was read
    for p in sorted(prs, key=lambda x: x["pr"]):
        number, labelled = p["pr"], label in p.get("labels", [])
        record = records.get(number)
        free[number] = None
        if record is None:
            if labelled:
                out.append(f"#{number}: {label} left as it is (its description was not read)")
            continue
        waits = {f"{s} ({', '.join(f'#{n}' for n in sorted(adders)) or 'in no open pull request'})"
                 for s, adders in record["suppliers"].items()}
        waits |= {f"#{n} (revision of {r})" for n, r in record["revisions"]}
        known = True
        for n, roadmap in record["declared"]:
            ok = met(n, roadmap, state, index, open_prs, states)
            if ok is None:
                known = False
            elif not ok:
                waits.add(f"#{n} (declared{'' if n in open_prs else ', closed without merging'})")
        waits = sorted(waits)
        free[number] = False if waits else True if known else None
        for s, got in sorted(record.get("upward", {}).items()):
            out.append(f"#{number}: UPWARD: {', '.join(sorted(got['on']))} (on main) -> {s} "
                       f"({', '.join(f'#{n}' for n in sorted(got['prs'])) or 'in no open pull request'}); "
                       f"waited for until {s} is on main or the edge is dropped")
        if waits and not labelled:
            write("POST", number, "waits for " + ", ".join(waits))
        elif labelled and not waits and known:
            write("DELETE", number, "it waits for no open pull request")
        elif labelled and not waits:
            out.append(f"#{number}: {label} left as it is (a pull request its description names was not read)")
    merged = merged_with(ctx.gh, repo, label)
    if merged is None:
        out.append(f"merged pull requests carrying {label}: not searched (GitHub did not answer)")
    for number in merged or []:
        write("DELETE", number, "merged")
    if approval:
        _approval(ctx, index, prs, free, approval, write, out)
    return out


def pinned_verdicts(state, index: dict, prs: list[dict], numbers, packages: dict[str, str],
                    trusted: frozenset[str] | set[str] = frozenset()) -> dict[int, tuple]:
    """Number -> (False, the first missing import and how many more) for each pull request of `numbers` whose
    Lean files import a library module its merge's pins lack (`pinnedimports.check`), (None, why) for one
    with no answer, (True, "") for the rest. Each module list is read once for all of them. `trusted`: the
    logins whose own `lake-manifest.json` is read when their pull request changes it (the pool)."""
    libraries, by_number, out = pinnedimports.Libraries(state), {p["pr"]: p for p in prs}, {}
    for number in numbers:
        found, why = pinnedimports.check(state, index, by_number[number], packages, libraries, trusted)
        out[number] = ((None, f"its imports were not checked: {why}") if found is None else
                       (False, pinnedimports.reason(found)) if found else (True, ""))
    return out


def _approval(ctx, index: dict, prs: list[dict], free: dict[int, bool | None], approval: str, write,
              out: list[str]) -> None:
    """Keep `approval` (module docstring) on the open pull requests of `prs`, given which of them wait
    for nothing (`free`), and take it off merged ones."""
    repo, accept, author = ctx.cfg.repositories.content, ctx.cfg.prreview.label, ctx.cfg.replies.awaiting_author
    scope = ctx.cfg.prreview.scope_label
    verdicts: dict[int, tuple[bool | None, str]] = {}
    ask = []
    handed = set(ctx.cfg.prreview.handed_over_prs)
    for p in prs:
        number = p["pr"]
        if scope and scope in p.get("labels", []):
            # a review flagged it as possibly out of scope: a maintainer decides that before any approval
            verdicts[number] = (False, f"it carries {scope}")
        elif number in handed:
            # an operator handed it to the maintainers: their approval is all it is given to wait for
            verdicts[number] = (False, "it is approved") if p.get("approved") else (True, HANDED)
        elif accept not in p.get("labels", []):
            verdicts[number] = (False, f"it does not carry {accept}")
        elif author and author in p.get("labels", []):
            verdicts[number] = (False, f"it carries {author}")
        elif free.get(number) is False:
            verdicts[number] = (False, "it waits for another pull request")
        elif free.get(number) is None:
            verdicts[number] = (None, "what it waits for was not read")
        elif p.get("draft"):
            verdicts[number] = (False, "it is a draft")
        elif p.get("approved"):
            verdicts[number] = (False, "it is approved")
        else:
            ask.append(number)
    # A missing import settles it without GitHub; an import not checked holds back only a "ready".
    pinned = pinned_verdicts(ctx.cfg.state_dir(), index, prs, ask, ctx.cfg.prreview.pinned_packages,
                             set(ctx.cfg.roadmap.pool))
    for number, node in merge_states(ctx.gh, repo, [n for n in ask if pinned[n][0] is not False]).items():
        verdicts[number] = only_approval(node)
        if verdicts[number][0] and pinned[number][0] is None:
            verdicts[number] = pinned[number]
    if check := ctx.cfg.prreview.approval_check:
        failed, unread = failed_checks(ctx.gh, repo, {p["pr"]: p["head"] for p in prs if p["pr"] in ask
                                                      and verdicts.get(p["pr"], (None,))[0]}, check)
        if unread:
            out.append(f"{check} check not read, so it holds nothing back: "
                       + ", ".join(f"#{n}" for n in unread))
        for number, got in section_verdicts(ctx.cfg.state_dir(), index.get("branch", "main"), failed).items():
            if not got[0]:
                verdicts[number] = got
    verdicts.update({n: got for n, got in pinned.items() if got[0] is False})
    for p in sorted(prs, key=lambda x: x["pr"]):
        number, labelled = p["pr"], approval in p.get("labels", [])
        ready, why = verdicts[number]
        if ready and not labelled:
            write("POST", number, why or f"{accept}, waits for nothing, and no approving review yet", approval)
        elif ready is False and labelled:
            write("DELETE", number, why, approval)
        elif ready is None and (labelled or number in ask):
            out.append(f"#{number}: {approval} left as it is ({why})")
    merged = merged_with(ctx.gh, repo, approval)
    if merged is None:
        out.append(f"merged pull requests carrying {approval}: not searched (GitHub did not answer)")
    for number in merged or []:
        write("DELETE", number, "merged", approval)
