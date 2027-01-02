"""Board maintenance, run by the board's bot or a maintainer with write access (`board ...` commands).

* `intake(pr)`: take in one submission pull request on the packages repository (or an explorer
  import pull request: see explorer.py). It is merged only
  when its author and the job admit it (`admission_problems`), it delivers what its kind must, with
  an outcome its successors can follow (`deliverable_problems`), it names an open job, adds or changes only that job's deliverables as regular files
  (`submission_files`), contains no local path, has valid JSON/TOML, its checks passed, and (for a
  job with `independent_of`) its author did none of the listed jobs; the merge names the head checked. After the merge the job is done, the board records "Intake: merged #N from
  @login" (the authorship record the separation check reads), and the job's successors are created.
  Port of the explorer's intake.py merge path.
* `sync()`: target issues become TARGET jobs; an issue carrying several `state:` labels keeps one
  (the board's invariant: exactly one); live leases are mirrored as `state:claimed`;
  roadmap pull requests get their awaiting-author / awaiting-review labels, and a GATE job is
  created for the branch owner when humans are waiting for a reply, except while a review of a pool
  author's pull request is claimed (it repairs the pull request itself: `repairing_review`); held
  pull requests stay drafts;
  with `[prreview] enabled`, every roadmap folder an open pull request adds or edits gets a PRREVIEW
  job per new head, and the pull request carries the AI-approved label exactly while an accepted AI
  review of its head covers every one of those folders (with `[prreview] label_waits_for_checks`, and
  nothing of it is still to be reviewed: `sync_pr_reviews`).
* `replace_upward_roadmaps()`: every roadmap the merge order on the board's main lists above a
  supplier its board README names is moved right after the last of them (`board intake`'s last step;
  idempotent), as the merge of a package whose port follows does for that package.
* `stale(release)`: claims whose lease lapsed and whose issue shows nothing for `stale_hours`, and
  submissions whose pull request was closed unmerged, go back to `state:available`.
* `board_lock` / `take_lock`: one writing board run at a time, whoever runs it (the hosted workflow
  and a maintainer's shell share no filesystem): a lease ref in the board repository, which both can
  push, renewed while the run lasts; `repair_duplicates`: a job created twice (both open) keeps
  the twin that got furthest (its submission, a worker's claim, else the older issue) and the other
  takes nothing with it.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import os
import re
import secrets
import socket
import subprocess
import time
from contextlib import contextmanager
from dataclasses import replace
from urllib.parse import quote

from . import (
    board,
    boardpr,
    claims,
    depgraph,
    explorer,
    filers,
    gates,
    gitops,
    layout,
    openroadmaps,
    overlaps,
    prbatch,
    prreviews,
    replies,
    reports,
    sectiontags,
    summary,
)
from .board import Job, Outcome
from .config import STAMP, adds_to_suppliers, ignored_logins, review_identities, stamped
from .gh import GHError, GHHalt, GHRateLimited, pr_writer, transient
from .lanes.base import open_roadmap_prs, pr_answerers, sibling_readmes
from .lanes.errata import pr_state
from .lanes.port import pr_number_from_report
from .lanes.prreview import scope_label_events
from .lanes.report import report_problems, section, verdict_of
from .lanes.pr import events_from_api
from .lanes.target import parse_triage

PENDING = ("queued", "in_progress", "waiting", "requested", "pending")
# The board workflow's own job: its `pull_request_target` run on a submission IS the intake (it never
# runs the submission's code), so its outcome says nothing about the submission. It is cancelled
# whenever a newer run joins the `board` concurrency group while it waits for a runner, and it fails
# whenever some unrelated step of that intake hits a GitHub error, so it is not a check on the pull request.
OWN_CHECKS = frozenset({"board"})
# A cancelled run never judged the commit.
NOT_A_VERDICT = (None, "success", "skipped", "neutral", "cancelled")


def _checks(ctx, repo: str, sha: str) -> tuple[list[str], bool]:
    """(failed check names, any still running) for a commit, the board's own workflow job left out."""
    runs = (ctx.gh.api(f"repos/{repo}/commits/{sha}/check-runs?per_page=100") or {}).get("check_runs", [])
    latest = {}
    for run in runs:
        if run["name"] in OWN_CHECKS:
            continue
        if run["name"] not in latest or (run.get("started_at") or "") >= (latest[run["name"]].get("started_at") or ""):
            latest[run["name"]] = run
    failed = [n for n, r in latest.items() if r.get("conclusion") not in NOT_A_VERDICT]
    running = any(r.get("status") in PENDING for r in latest.values())
    return failed, running


class HeadMoved(GHError):
    """A pull request's head changed while the intake read it: nothing read is used, and the next
    run (which catches a GHError per pull request) reads it again."""


def head_modes(ctx, repo: str, head: str, paths: list[str]) -> tuple[dict[str, str], dict[str, str]]:
    """(path -> git mode at commit `head` of `repo`, for each of `paths` that is there; path -> why
    it could not be read, for each that could not). One read of the whole tree while GitHub returns it whole. A tree past the
    size GitHub returns comes back cut short, and the board's own tree grows with every job, so for
    such a tree the folders on the way to each path are read one at a time instead. A path with a
    folder on its way that is no folder at the head (missing, a file, a symbolic link, a submodule)
    gets no mode, which `board.mode_problems` refuses like any path that is not in the tree. A run
    remembers which repositories have such a tree (`Context.large_trees`) and does not ask for their
    whole tree again."""
    large = getattr(ctx, "large_trees", None)
    if large is None or repo not in large:
        tree = ctx.gh.api(f"repos/{repo}/git/trees/{head}?recursive=1") or {}
        if not tree.get("truncated"):
            return {e.get("path"): e.get("mode") for e in tree.get("tree", []) if isinstance(e, dict)}, {}
        if large is not None:
            large.add(repo)
    folders: dict[str, dict[str, dict] | None] = {}      # folder ('' is the root) -> its entries by name

    def entries(folder: str, sha: str) -> dict[str, dict] | None:
        """The entries of one folder (None when even that listing comes back cut short)."""
        if folder not in folders:
            listing = ctx.gh.api(f"repos/{repo}/git/trees/{sha}") or {}
            folders[folder] = None if listing.get("truncated") else {
                e.get("path"): e for e in listing.get("tree", []) if isinstance(e, dict)}
        return folders[folder]

    modes, unread = {}, {}
    for path in paths:
        parts, folder, sha = path.split("/"), "", head
        for depth, name in enumerate(parts):
            found = entries(folder, sha)
            if found is None:
                where = f"the folder `{folder}`" if folder else "the top folder"
                unread[path] = f"{where} of `{head[:7]}` is too large to read whole"
                break
            entry = found.get(name)
            if entry is None:
                break
            if depth == len(parts) - 1:
                modes[path] = entry.get("mode")
            elif entry.get("type") != "tree" or not entry.get("sha"):
                break
            else:
                folder, sha = "/".join(parts[:depth + 1]), entry["sha"]
    return modes, unread


def submission_files(ctx, repo: str, number: int, pr: dict) -> tuple[list[dict], list[str]]:
    """(the files a pull request adds or changes, why its change cannot be taken in as a whole), at
    the head `pr` names. The listing is read by pull request number, so the pull request is read
    again after it: a head that moved raises HeadMoved, and a listing shorter than its file count is
    refused. Deletions and renames are refused (`board.listing_problems`), and so is every path that
    is not a regular file at the head (`board.mode_problems`, from the head commit's tree: `head_modes`)."""
    head = pr["head"]["sha"]
    files = ctx.gh.api(f"repos/{repo}/pulls/{number}/files?per_page=100", paginate=True) or []
    now = ctx.gh.api(f"repos/{repo}/pulls/{number}") or {}
    if (now.get("head") or {}).get("sha") != head:
        raise HeadMoved(f"#{number}: the head moved from `{head[:7]}` while its files were read")
    problems = board.listing_problems(files)
    if isinstance(now.get("changed_files"), int) and now["changed_files"] != len(files):
        problems.append(f"the file listing is incomplete ({len(files)} of {now['changed_files']} files)")
    kept = [f for f in files if f.get("status") != "removed"]
    if kept:
        paths = [f["filename"] for f in kept]
        modes, unread = head_modes(ctx, pr["head"]["repo"]["full_name"], head, paths)
        problems += list(dict.fromkeys(unread.values()))
        problems += board.mode_problems(modes, [p for p in paths if p not in unread])
    return kept, problems


def outcome_for(ctx, job: Job, pr: dict, all_jobs: list[Job]) -> Outcome:
    """What the merged submission says about the job, read from the packages repository's main."""
    repo, pkg = ctx.cfg.repositories.packages_repo(), board.package_dir(ctx.cfg.board.packages_dir, job.name)

    def read(path: str) -> str:
        try:
            return ctx.gh.raw_file(repo, path)
        except GHError:
            return ""
    if job.kind == "review":
        art = board.artefact_of(job.id)
        verdict = read(f"{pkg}/design/review.json" if art == "DESIGN" else f"{pkg}/review.json")
        try:
            data = json.loads(verdict)
            status = data.get("review", {}).get("status", "")
        except ValueError:
            data, status = None, ""
        # A package accepted by a verdict made under "add" (its stamp) releases jobs that carry the stamp.
        added = art != "DESIGN" and status == "accepted" and verdict_adds(ctx.cfg, data)
        return Outcome(verdict=status, supplier_gaps="add" if added else "")
    if job.kind == "target":
        t = parse_triage(read(f"{pkg}/target.md"))
        return Outcome(verdict=t["verdict"], name=t["name"], into=t["into"])
    if job.kind == "port":
        return Outcome(pr=pr_number_from_report(read(f"{pkg}/reports/{job.id}.md")), operator=pr["user"]["login"])
    if job.kind == "redteam":
        j = board.parse_job_id(job.id)
        passes = board.redteam_passes(j.name, j.round, len(ctx.cfg.redteam.passes))
        done = {x.id for x in all_jobs if x.state == "done"} | {job.id}
        return Outcome(round_complete=all(p in done for p in passes))
    return Outcome()


WRITE_ACCESS = ("OWNER", "MEMBER", "COLLABORATOR")


def admitted(ctx, job: Job, login: str, pr: dict, shared=None) -> bool:
    """Whether `login` may submit `job`: a login `[board] operators` (default: the running login) or
    `[board] bot_logins` lists, one with write access to the board, the login that labelled the job
    claimed (adding a label needs write access), or the operator of the job's lease or author record
    in the claims namespace (`shared`; writing there needs write access to it). An operator who works
    through a fork with none of these is admitted by listing the login in `[board] operators`."""
    cfg, who = ctx.cfg, login.lower()
    listed = {x.lower() for x in [*(cfg.board.operators or [getattr(ctx, "operator", "")]), *cfg.board.bot_logins] if x}
    if who in listed or pr.get("author_association") in WRITE_ACCESS:
        return True
    if ctx.board.labelled_by(job, "state:claimed").lower() == who:
        return True
    if not shared:
        return False
    try:
        lease = shared.read(claims.job_key(cfg.project.name, job.id)) or {}
        record = shared.recorded_authors([job.id]).get(job.id) or {}
    except (OSError, subprocess.SubprocessError):
        return False
    return who in {str(lease.get("operator", "")).lower(), str(record.get("operator", "")).lower()} - {""}


def admission_problems(ctx, job: Job, pr: dict, sub: dict, jobs: list[Job], shared=None) -> list[str]:
    """Why `pr` may not submit `job`, whatever its files hold: it is not against the board's main, its
    author is not admitted (`admitted`), its marker names another operator, the job is another
    operator's (a pool member's job is every member's) or needs another agent or model than the
    marker records, or the job follows a job that is not done."""
    login, out = pr["user"]["login"], []
    base = (pr.get("base") or {}).get("ref", "main")
    if base != "main":
        out.append(f"the pull request is against `{base}`, not `main`")
    if not admitted(ctx, job, login, pr, shared):
        out.append(f"`{login}` is not an operator of this board (not in `[board] operators`, no write access, "
                   f"no claim of {job.id})")
    if sub.get("operator") and sub["operator"].lower() != login.lower():
        out.append(f"the submission names operator `{sub['operator']}`, but `{login}` opened it")
    if job.requires_operator and job.requires_operator.lower() != login.lower():
        # A pool member acts for another on a managed roadmap pull request (`Lane.eligible` takes the
        # round on the same rule), so the pool's rounds are admitted from any member.
        pool = {p.lower() for p in ctx.cfg.roadmap.pool}
        if not (job.requires_operator.lower() in pool and login.lower() in pool):
            out.append(f"{job.id} is `{job.requires_operator}`'s (it owns the pull request branch)")
    for field, need in (("agent", job.requires_agent), ("model", job.requires_model)):
        if need and sub.get(field) != need:
            out.append(f"{job.id} needs {field} {need}, the submission records {sub.get(field) or 'none'}")
    done = {j.id for j in jobs if j.state == "done"}
    waiting = [a for a in job.after if a not in done]
    if waiting:
        out.append(f"{job.id} follows {', '.join(waiting)}, not done yet")
    return out


def deliverable_problems(ctx, job: Job, pr: dict, texts: dict[str, str], jobs: list[Job]) -> list[str]:
    """What a submission must deliver, read at its head: its report among the files it changes, the
    rest of its kind's deliverables (`board.required_paths`) there or already at the head, and an
    outcome the job's successors can follow: a triage `lanes.target` accepts (a merge-into naming a
    job on the board), a review verdict `lanes.review` accepts, a port report naming the roadmap
    pull request its author opened, a pull-request review's verdict naming the pull request and head
    its job names."""
    from .lanes.review import verdict_problems
    from .lanes.target import triage_problems
    pkg = board.package_dir(ctx.cfg.board.packages_dir, job.name)
    report, out = f"{pkg}/reports/{job.id}.md", []
    if report not in texts:
        out.append(f"no report ({report})")

    def read(path: str) -> str | None:
        if path in texts:
            return texts[path]
        try:
            return ctx.gh.raw_file(pr["head"]["repo"]["full_name"], path, pr["head"]["sha"])
        except GHError:
            return None
    found = {path: read(path) for path in sorted(board.required_paths(job, ctx.cfg.board.packages_dir) - {report})}
    out += [f"{path} is missing" for path, text in found.items() if text is None]
    if job.kind == "target" and found.get(f"{pkg}/target.md") is not None:
        text = found[f"{pkg}/target.md"]
        out += triage_problems(text)
        into = parse_triage(text)["into"]
        if parse_triage(text)["verdict"] == "merge-into" and into and not ctx.board.find(into, jobs):
            out.append(f"target.md: merge-into names {into}, which is not on the board")
    if job.kind == "review" and (verdict := next((t for p, t in found.items() if p.endswith("review.json")), None)):
        try:
            data = json.loads(verdict)
            out += verdict_problems(data, job.id, adding=verdict_adds(ctx.cfg, data))
        except ValueError:
            pass      # file_problems reports the invalid JSON
    if job.kind == "prreview" and (verdict := found.get(board.prreview_verdict_path(ctx.cfg.board.packages_dir, job))):
        from .lanes.prreview import prreview_verdict_problems
        try:
            data = json.loads(verdict)
            out += prreview_verdict_problems(data, job, verdict_adds(ctx.cfg, data))
        except ValueError:
            pass
    if job.kind == "report" and report in texts:
        out += report_problems(texts[report], job.id)
    if job.kind == "port" and report in texts:
        number = pr_number_from_report(texts[report])
        if not number:
            out.append(f"{report} names no roadmap pull request (`Pull request: #N`)")
        else:
            try:
                opener = ((ctx.gh.api(f"repos/{ctx.cfg.repositories.content}/pulls/{number}") or {}).get("user") or {})
            except GHError:
                opener = None
            if opener is None or opener.get("login", "").lower() != pr["user"]["login"].lower():
                out.append(f"{report} names #{number} on {ctx.cfg.repositories.content}, which `{pr['user']['login']}` "
                           "did not open")
    return out


def merge_base_text(ctx, repo: str, path: str, pr: dict) -> str:
    """A file as the pull request's merge base has it ('' when it has none): what the pull request
    changed it from, unlike main or the recorded base, which may hold later commits of others."""
    compared = ctx.gh.api(f"repos/{repo}/compare/{(pr.get('base') or {}).get('sha') or 'main'}...{pr['head']['sha']}") or {}
    sha = (compared.get("merge_base_commit") or {}).get("sha", "")
    if not sha:
        raise GHError(f"#{pr.get('number')}: no merge base with main")
    try:
        return ctx.gh.raw_file(repo, path, sha)
    except GHError:
        return ""


def intake(ctx, number: int, yes: bool = False, pr: dict | None = None, shared=None) -> str:
    """Take in one submission pull request. `pr`: its object from the open pull requests' listing
    (the same fields as a GET of it), so the intake reads it once for all of them; `shared`: the
    claims namespace, read when the author's admission rests on a claim (`admitted`)."""
    cfg, repo = ctx.cfg, ctx.cfg.repositories.packages_repo()
    pr = pr or ctx.gh.api(f"repos/{repo}/pulls/{number}")
    if boardpr.NEEDS_REVIEW in {label["name"] for label in pr.get("labels", [])}:
        return f"#{number}: under review on the board (read by the review scan)"
    sub = board.decode_submission(pr.get("body") or "")
    if not sub:
        found = explorer.decode_import(pr.get("body") or "")
        if found:
            return explorer.intake_import(ctx, number, pr, found, yes)
        return f"#{number}: not a submission (no marker); left for the maintainer"
    jobs = ctx.board.all_jobs()
    job = ctx.board.find(sub["job"], jobs)
    if not job:
        return f"#{number}: names unknown job {sub['job']}"
    named = board.submission_issue(pr.get("body") or "")
    if named and job.number != named:     # twins not yet repaired: the issue the worker claimed is the job's
        job = next((j for j in jobs if j.id == sub["job"] and j.number == named), job)
    problems = []
    if pr.get("draft"):
        return f"#{number}: a draft; the intake waits until it is ready"
    if pr.get("state") != "open":
        return f"#{number}: not open"
    if job.state in ("done", "blocked", "needs-references"):
        problems.append(f"{job.id} is {job.state}")
    problems += admission_problems(ctx, job, pr, sub, jobs, shared)
    files, listed = submission_files(ctx, repo, number, pr)
    problems += listed
    order = board.order_file(cfg)
    allowed, texts = board.allowed_paths(job, cfg.board.packages_dir, order, adds_to_suppliers(cfg)), {}
    for f in files:
        text = ctx.gh.raw_file(pr["head"]["repo"]["full_name"], f["filename"], pr["head"]["sha"]) \
            if f["filename"] in allowed else ""
        problems += board.file_problems(f["filename"], text, allowed)
        if f["filename"] in allowed:
            texts[f["filename"]] = text
        if f["filename"].endswith("/design/plan.json") and board.gaps_only(job):
            problems += board.plan_change_problems(f["filename"], base_text(ctx, repo, f["filename"], pr), text)
        if order and f["filename"] == order:
            problems += board.order_change_problems(order, merge_base_text(ctx, repo, order, pr), text, {job.name})
    problems += deliverable_problems(ctx, job, pr, texts, jobs)
    author = pr["user"]["login"]
    if job.independent_of:
        problems += board.separation_problems(job, author, ctx.board.authors(job.independent_of, jobs),
                                              cfg.review.separation, sub.get("agent", ""), sub.get("model", ""),
                                              cfg.redteam.independent_of_fix_rounds,
                                              cfg.review.independent_of_earlier_fix_rounds)
    failed, running = _checks(ctx, repo, pr["head"]["sha"])
    if running:
        return f"#{number}: checks still running"
    if failed:
        problems.append("checks failed: " + ", ".join(failed))
    if problems:
        note = ("Intake: left for the maintainer, because " + "; ".join(problems) + ". Nothing was merged. "
                "A submission changes only its job's deliverables and report.")
        if yes:
            ctx.gh.write("POST", f"repos/{repo}/issues/{number}/comments", {"body": note})
        return f"#{number}: not merged: " + "; ".join(problems)
    if board.artefact_of(job.id) and job.kind != "review":
        # A design or package is reviewed (and a package red-teamed) on its open pull request.
        return boardpr.submission_under_review(ctx, number, pr, sub, job, jobs, yes)
    if not yes:
        return f"#{number}: would merge {job.id} (dry run; pass --yes)"
    if job.state != "submitted":
        # `submitted` before the merge is what `reconcile_merged` finishes from.
        ctx.board.set_state(job, "submitted", f"Submitted: #{number} is being merged (this issue said `state:{job.state}`).")
    try:
        ctx.gh.write("PUT", f"repos/{repo}/pulls/{number}/merge", {"merge_method": "squash", "sha": pr["head"]["sha"]})
    except GHError as exc:
        # Two rounds on one roadmap each change its sources.toml: the second to merge conflicts with
        # main and GitHub never merges it, so its job stayed `submitted` for good. It is squashed onto
        # main in a checkout, the manifest merged by key, as an accepted board pull request is.
        if "conflict" not in str(exc).lower() and not boardpr.conflicts_with_main(ctx, number, pr):
            raise
        done, detail = boardpr.squash_with_main(ctx, number, pr)
        if not done:
            return f"#{number}: not merged: {detail}"
    ctx.board.comment(job.number, merged_note(number, author, sub))
    return f"#{number}: merged {job.id}; " + complete_merged(ctx, job, pr, jobs)


def merged_note(number: int, author: str, sub: dict) -> str:
    """The authorship record of a merged submission (board.INTAKE_NOTE reads it)."""
    return f"Intake: merged #{number} from `{author}` ({sub.get('agent') or '?'}, {sub.get('model') or '?'})."


def complete_merged(ctx, job: Job, pr: dict, jobs: list[Job]) -> str:
    """What follows a submission's merge: its successors, then the job done and its issue closed. The
    job becomes done last, so a run stopped on the way leaves it unfinished with its pull request
    merged, and `reconcile_merged` finishes it (the board creates no job twice)."""
    if job.kind == "report":
        return finish_report(ctx, job)
    note = advance(ctx, job, outcome_for(ctx, job, pr, jobs), jobs)
    ctx.board.set_state(job, "done")
    ctx.gh.write("PATCH", f"repos/{ctx.cfg.repositories.board_repo()}/issues/{job.number}", {"state": "closed"})
    return note


def finish_report(ctx, job: Job) -> str:
    """A merged triage of a roadmap report: `rejected` finishes the job; `confirmed` and `needs-human` post the
    verdict once and park the job `blocked`, its issue open, for a person to correct the roadmap or disagree and
    close it. A triage the packages repository's main does not show yet leaves the job `submitted`."""
    path = f"{board.package_dir(ctx.cfg.board.packages_dir, job.name)}/reports/{job.id}.md"
    try:
        text = ctx.gh.raw_file(ctx.cfg.repositories.packages_repo(), path)
    except GHError:
        text = ""
    verdict = verdict_of(text)
    if not verdict:
        return f"the triage `{path}` could not be read; {job.id} left submitted"
    # The terminal state is the last write: a run stopped before it leaves the job `submitted`, which
    # `reconcile_merged` finishes (a closed issue included; closing it again is harmless).
    if verdict == "rejected":
        ctx.gh.write("PATCH", f"repos/{ctx.cfg.repositories.board_repo()}/issues/{job.number}", {"state": "closed"})
        ctx.board.set_state(job, "done")
        return "triage rejected; done"
    said = section(text, "Correction") if verdict == "confirmed" else section(text, "Evidence")
    reports.comment_once(ctx, job, f"Triage: `{verdict}` (`{path}`). A person corrects the roadmap with a pull "
                                   "request on the roadmap repository, or says why not, and closes this issue."
                                   f"\n\n{'Correction' if verdict == 'confirmed' else 'Evidence'}:\n\n"
                                   + reports.quoted_block(said, 4000))
    ctx.board.set_state(job, "blocked")
    return f"triage {verdict}; blocked for a person"


RECONCILE_WINDOW = 50   # the most recently closed pull requests a run looks through


def reconcile_merged(ctx, yes: bool) -> list[str]:
    """Merged submissions whose job is still `submitted`, finished as the intake would have: a run
    stopped between a merge and the end of its transition (`complete_merged`), or a maintainer who
    merged a submission by hand. A job in any other state is left alone (a human may have reopened
    it). Their authorship record is written when the job's issue lacks it. A design or package (whose
    review followed its submission) is only marked done. One listing of the most recently closed
    pull requests; a job the board already finished costs nothing more."""
    repo = ctx.cfg.repositories.packages_repo()
    pulls = ctx.gh.api(f"repos/{repo}/pulls?state=closed&sort=updated&direction=desc&per_page={RECONCILE_WINDOW}") or []
    out, jobs = [], None
    for pr in pulls:
        sub = board.decode_submission(pr.get("body") or "") if pr.get("merged_at") else None
        if not sub:
            continue
        jobs = jobs if jobs is not None else ctx.board.all_jobs()
        named = board.submission_issue(pr.get("body") or "")
        job = next((j for j in jobs if j.id == sub["job"] and (not named or j.number == named)), None) \
            or ctx.board.find(sub["job"], jobs)
        if not job or job.state != "submitted":
            continue
        number, author = int(pr["number"]), pr["user"]["login"]
        if not yes:
            out.append(f"#{number}: merged, but {job.id} is {job.state}; would finish it (dry run)")
            continue
        if not any(m and int(m.group(1)) == number for m in (board.INTAKE_NOTE.match(c.get("body") or "")
                                                               for c in ctx.board.comments(job.number))):
            ctx.board.comment(job.number, merged_note(number, author, sub))
        if board.artefact_of(job.id) and job.kind != "review":
            boardpr.finish_job(ctx, job, f"Intake: #{number} was merged.")
            out.append(f"#{number}: merged; {job.id} done")
            continue
        out.append(f"#{number}: merged; finished {job.id}; " + complete_merged(ctx, job, pr, jobs))
        jobs = ctx.board.all_jobs()
    return out


_norm = board.title_key


def stuck_findings(repair_report: str, review: str) -> list[str]:
    """A review's blocking findings, when every one of them re-raises a finding the round's repair
    marked `not actionable in this package` (by `Re-raised: <id>` in the finding, an id that names
    exactly one of the repair's findings as `replies.names` reads it, or the same title); else [].
    Another repair round could not change them: a human decides."""
    settled = replies.not_actionable(repair_report)
    if not settled:
        return []
    ids = [fid for fid, _how in replies.dispositions(repair_report)]
    by_title = {_norm(t): fid for fid, (t, _r) in settled.items() if _norm(t)}
    blocking = list(prreviews.findings_with_bodies(review))     # every finding asks for a change
    out = []
    for fid, severity, title, body in blocking:
        named = [replies.names(r, ids) for r in prreviews.reraised(title, body)]
        hit = sorted({n[0] for n in named if len(n) == 1 and n[0] in settled}) or (
            [by_title[_norm(title)]] if _norm(title) in by_title else [])
        if not hit:
            return []
        out.append(f"`{fid}` ({severity}) {title}: re-raises `{hit[0]}`, which the repair marked not actionable "
                   f"({settled[hit[0]][1] or 'no reason given'})")
    return out


def stuck_on(ctx, job: Job, outcome: Outcome) -> list[str]:
    """`stuck_findings` for a review that asks for changes after a repair round (round 2 on): the
    review's text and that round's repair report, from the board pull request's head when the
    repair is there, else from the board's main."""
    j = board.parse_job_id(job.id)
    if job.kind != "review" or outcome.verdict != "needs_changes" or j.round < 2:
        return []
    repo, pkg = ctx.cfg.repositories.packages_repo(), board.package_dir(ctx.cfg.board.packages_dir, job.name)

    def read(path: str, ref: str = "") -> str:
        try:
            return ctx.gh.raw_file(repo, path, ref)
        except GHError:
            return ""
    repair = f"{pkg}/reports/{board.make_id('fix', job.name, j.round, j.subject)}.md"
    return stuck_findings((read(repair, outcome.head) if outcome.head else "") or read(repair),
                          outcome.report or read(f"{pkg}/reports/{job.id}.md"))


STABLE = ("#{n}: not merged", "#{n}: not a submission", "#{n}: names unknown job", "#{n}: a draft",
          "#{n}: under review on the board")


def pr_key(pr: dict) -> list:
    """What a submission's intake outcome depends on, as the listing shows it: head, labels, update time."""
    return [(pr.get("head") or {}).get("sha", ""), sorted(label.get("name", "") for label in pr.get("labels", [])),
            pr.get("updated_at", "")]


def intake_open(ctx, yes: bool, only: int = 0, log=print, shared=None) -> list[int]:
    """Every open submission or import pull request, each on its own: one listing for all of them (no
    GET per pull request), a pull request whose head, labels and update time are as at the last run
    with a stable outcome (left for the maintainer, under review, not a submission) is not read again
    (a cache in the state directory; empty on a fresh runner), and a GitHub error on one is logged and
    the run goes on. Then (unless `only`) the open explorer imports the merge order lacks are inserted
    into it (`backfill_import_order`, from the same listing). Returns the pull requests skipped by an
    error."""
    repo = ctx.cfg.repositories.packages_repo()
    pulls = ctx.gh.api(f"repos/{repo}/pulls?state=open&per_page=100", paginate=True) or []
    path = ctx.state / "intake-prs.json"
    try:
        cache = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}
    seen, skipped = {}, []
    for pr in pulls:
        n = int(pr["number"])
        if only and n != only:
            continue
        body = pr.get("body") or ""
        if not (board.decode_submission(body) or explorer.decode_import(body)):
            continue
        key, cached = pr_key(pr), (cache.get(str(n)) if isinstance(cache, dict) else None) or {}
        if cached.get("key") == key and any(cached.get("outcome", "").startswith(p.format(n=n)) for p in STABLE):
            log(f"#{n}: unchanged since the last run ({cached['outcome'][:120]})")
            seen[str(n)] = cached
            continue
        try:
            outcome = intake(ctx, n, yes=yes, pr=pr, shared=shared)
        except GHError as exc:
            skipped.append(n)
            log(f"#{n}: skipped: GitHub did not answer ({str(exc).splitlines()[0][:200]}); the next run tries again")
            continue
        log(outcome)
        if yes:
            seen[str(n)] = {"key": key, "outcome": outcome}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(seen, indent=1, sort_keys=True) + "\n", encoding="utf-8")
    except OSError:
        pass
    if not only:
        try:
            backfill_import_order(ctx, pulls, yes, log)
        except GHError as exc:
            log(f"merge order of open imports: skipped: GitHub did not answer ({str(exc).splitlines()[0][:200]}); "
                "the next run tries again")
    return skipped


def base_text(ctx, repo: str, path: str, pr: dict) -> str:
    """A file as the pull request's base has it ('' when it has none)."""
    try:
        return ctx.gh.raw_file(repo, path, (pr.get("base") or {}).get("sha", ""))
    except GHError:
        return ""


def advance(ctx, job: Job, outcome: Outcome, jobs: list[Job]) -> str:
    cfg = ctx.cfg
    new = board.inherit_origin(job, board.successors(
        job, outcome, max_rounds=cfg.board.max_rounds, redteam_rounds=cfg.redteam.rounds,
        redteam_agents=tuple(p.agent for p in cfg.redteam.passes),
        redteam_models=tuple(p.model for p in cfg.redteam.passes)))
    stuck = stuck_on(ctx, job, outcome) if any(s.kind == "fix" for s in new) else []
    reason = board.blocked_reason(job, outcome, max_rounds=cfg.board.max_rounds)
    capped = bool(reason) and job.kind == "review" and outcome.verdict == "needs_changes"
    existing = {j.id for j in jobs}
    created = []
    for s in new:
        cut = cut_short(s, jobs)
        if cut:
            # A red-team pass a merge of its board pull request cut short (closed as superseded, never
            # run): its round resumes on the roadmap pull request, so the pass runs there.
            ctx.board.reopen(cut, s, f"Intake: this pass runs after all, after `{job.id}`.")
            created.append(f"{s.id} (reopened, #{cut.number})")
            continue
        if s.id not in existing:
            if stuck and s.kind == "fix":
                # Parked: the human who unblocks it lets one more repair round run.
                number = ctx.board.create(s, state="blocked",
                                          preamble=STUCK_NOTE + "\n\n" + "\n".join(f"- {f}" for f in stuck))
                created.append(_created(ctx, s, number, " (blocked)"))
                continue
            created.append(_created(ctx, s, ctx.board.create(s)))
    notes = []
    if stuck:
        ctx.board.comment(job.number, "Parked for a human: " + STUCK_NOTE + "\n\n" + "\n".join(f"- {f}" for f in stuck))
        notes.append("blocked: the review re-raises only findings the repair marked not actionable")
    if capped:
        fix = park_after_rounds(ctx, job, outcome, existing, outcome.head)
        if fix:
            created.append(f"{fix} (blocked)")
        notes.append(f"parked after {board.parse_job_id(job.id).round} rounds")
    if job.kind == "target" and outcome.verdict == "merge-into":
        notes.append(absorb(ctx, job, outcome.into, jobs))
    if board.artefact_of(job.id) == "DESIGN" and job.kind != "review":
        notes.append(announce_gaps(ctx, job, jobs))
    if reason and not capped:
        ctx.board.comment(job.number, f"Parked for a human: {reason}")
        notes.append("parked")
    if job.kind == "review" and outcome.verdict == "accepted" and board.parse_job_id(job.id).subject == "DESIGN":
        notes.append(add_to_order(ctx, job.name))
    if any(s.kind == "port" for s in new):
        notes.append(add_to_order_for_port(ctx, job.name))
    return "created " + (", ".join(created) if created else "nothing") + (f" ({'; '.join(notes)})" if notes else "")


def cut_short(new: Job, jobs: list[Job]) -> Job | None:
    """The job on the board with the id of the red-team pass `new` that was closed as superseded
    before it ran (`boardpr.redteam_after_port`), or None: such a pass is reopened, where any other
    job the board already has is left as it is."""
    if new.kind != "redteam":
        return None
    return next((j for j in jobs if j.id == new.id and j.state == "done" and board.SUPERSEDED_LABEL in j.labels), None)


def _created(ctx, job: Job, number: int, suffix: str = "") -> str:
    """The `created ...` entry for a job: its id, or where the live board already had it."""
    if job.id in getattr(ctx.board, "reused", {}):
        return f"{job.id} (already on the board as #{number})"
    return job.id + suffix


PARKED_ROUNDS = ("Parked for a human after {n} rounds: move this fix to state:available to run round {next}, or "
                 "close it to stop.")
CAPPED = re.compile(r"Parked for a human(?: after \d+ rounds|: \S+: the (?:design|package) still needs changes after "
                    r"\d+ rounds)")


def review_text(ctx, job: Job, outcome: Outcome | None = None) -> str:
    """A review's text: its comments on a board pull request, else its report on the board's main."""
    if outcome is not None and outcome.report:
        return outcome.report
    pkg = board.package_dir(ctx.cfg.board.packages_dir, job.name)
    try:
        return ctx.gh.raw_file(ctx.cfg.repositories.packages_repo(), f"{pkg}/reports/{job.id}.md")
    except GHError:
        return ""


def park_after_rounds(ctx, review: Job, outcome: Outcome | None, existing: set[str], head: str = "") -> str:
    """At `[board] max_rounds` (and after every round beyond it), the next repair round is created
    as state:blocked, listing the review's findings, and the review's issue says how a human goes on:
    moving the fix to state:available runs the next round (the counter keeps counting), closing it
    stops. Returns the fix's id, or '' when it exists already."""
    [fix] = board.inherit_origin(review, [board.fix_for_review(review)])
    n = board.parse_job_id(review.id).round
    note = PARKED_ROUNDS.format(n=n, next=n + 1)
    if fix.id in existing:
        return ""
    if head:
        fix.inputs["base_head"] = head        # the head its push must move (board pull request)
    found = [f for f in prreviews.findings_with_bodies(review_text(ctx, review, outcome))]
    listed = "\n".join(f"- `{fid}` ({sev or 'P?'}) {title}" for fid, sev, title, _b in found) or \
        f"- see the review `{review.id}`"
    number = ctx.board.create(fix, state="blocked", preamble=note + "\n\nThe findings of `" + review.id + "`:\n\n" + listed)
    ctx.board.comment(review.number, f"Parked for a human after {n} rounds: `{fix.id}` (#{number}) is blocked; move it "
                                     f"to state:available to run round {n + 1}, or close it to stop.")
    return fix.id


GAP_REGISTRY_NOTE = "<!-- tauceti-roadmap-gap-registry-note -->"
REGISTRY_REASON = re.compile(r"gap registry.*outside.*permitted files|outside.*permitted files.*gap", re.IGNORECASE)


def note_gap_registry_blocks(ctx) -> list[str]:
    """`board sync`, once per job: a repair round parked because its only re-raised findings were
    marked "not actionable" for "gap registry is outside permitted files" can go on now that the
    package stage may add to the plan's `gaps`; its issue says so (a human moves it to available)."""
    out = []
    for job in ctx.board.list_jobs(("blocked",), ("fix",)):
        try:
            body = (ctx.gh.api(f"repos/{ctx.cfg.repositories.board_repo()}/issues/{job.number}") or {}).get("body") or ""
            comments = ctx.board.comments(job.number)
        except GHError:
            continue
        reasons = re.findall(r"^- `[^`]+` \(P[123?]\).*marked not actionable \((.*)\)\s*$", body, re.MULTILINE)
        if not reasons or not all(REGISTRY_REASON.search(r) for r in reasons):
            continue
        if any(GAP_REGISTRY_NOTE in (c.get("body") or "") for c in comments):
            continue
        ctx.board.comment(job.number, "Board: the findings this repair round was parked on were marked not actionable "
                                      "because the gap registry was outside the package's files. The package stage may now "
                                      "add supplier gaps to the top-level `gaps` list of design/plan.json (and state them "
                                      "under the README's \"Exact supplier contracts\"), so they are resolvable: move this "
                                      "job to state:available to run it.\n\n" + GAP_REGISTRY_NOTE)
        out.append(f"{job.id}: noted as resolvable by package-stage gaps")
    return out


def sync_origins(ctx) -> list[str]:
    """`board sync`: an open job that does not say where its roadmap came from gets the origin of its
    roadmap (a target a human filed, `target:<issue>`, or an import, `explorer:<job>`) recorded."""
    jobs = ctx.board.all_jobs()
    known = board.origins(jobs)
    out = []
    for job in jobs:
        if job.state == "done" or job.kind == "report" or board.own_origin(job) or not known.get(job.name):
            continue
        job.inputs["origin"] = known[job.name]
        ctx.board.update_spec(job)
        out.append(f"{job.id}: origin {known[job.name]}")
    return out


def repark_capped(ctx) -> list[str]:
    """`board sync`: a review parked at max_rounds before the parked fix existed (it created nothing)
    gets its blocked next fix now. Only for the last review of its roadmap and artefact, when no later
    fix or next stage exists and its issue carries the parking comment; idempotent."""
    jobs = ctx.board.all_jobs()
    ids = {j.id for j in jobs}
    last: dict[tuple[str, str], Job] = {}
    for j in jobs:
        jid = board.parse_job_id(j.id)
        if j.kind == "review" and j.state == "done":
            key = (j.name, jid.subject)
            if key not in last or jid.round > board.parse_job_id(last[key].id).round:
                last[key] = j
    out = []
    for (name, subject), review in sorted(last.items()):
        fix = board.fix_for_review(review)
        later = {"DESIGN": [board.make_id("package", name)],
                 "PKG": [board.make_id("port", name)] + board.redteam_passes(name, 1, 1)}.get(subject, [])
        if fix.id in ids or any(x in ids for x in later):
            continue
        try:
            comments = ctx.board.comments(review.number)
        except GHError:
            continue
        if not any(CAPPED.search(c.get("body") or "") for c in comments):
            continue
        head = ""
        if review.inputs.get("board_pr"):
            try:
                head = (ctx.gh.api(f"repos/{ctx.cfg.repositories.packages_repo()}/pulls/{review.inputs['board_pr']}")
                        or {}).get("head", {}).get("sha", "")
            except GHError:
                head = ""
        made = park_after_rounds(ctx, review, None, ids, head)
        if made:
            out.append(f"{review.id}: parked at max_rounds; created {made} (blocked)")
    return out


RESUME_STAGE = {"TARGET": 0, "DESIGN": 1, "PKG": 2, "RT": 3}
PR_INPUTS = ("board_pr", "after_comment", "base_head", "merge_pending")


def resume_key(job: Job) -> tuple[int, int, int]:
    """Where a job stands in its roadmap's pipeline: its stage, its round, and the author before the
    reviewer (a red-team pass before the round's repair)."""
    j = board.parse_job_id(job.id)
    stage = j.subject or j.prefix
    return RESUME_STAGE[stage], j.round, int(j.prefix == "REV" or (j.prefix, stage) == ("FIX", "RT"))


def outcome_at_rest(ctx, job: Job, jobs: list[Job]) -> Outcome:
    """What a job that was finished earlier said, as the board's main records it: a review's
    verdict from the head of its report, a target's triage, whether a red-team round is complete."""
    if job.kind == "review":
        verdict = explorer.verdict_of(review_text(ctx, job))
        # The mode of the acceptance: the accepting record kept on the job (`boardpr.verdict_record`, a comment
        # review's), else the verdict file on the board's main (a worker's review submitted through a pull request).
        added = adds_to_suppliers(ctx.cfg) and (stamped(job.inputs.get("accepted_review")) == "add"
                                                or accepted_at_rest(ctx, job, verdict))
        return Outcome(verdict=verdict, pr=int(job.inputs.get("board_pr") or 0),
                       operator=job.inputs.get("operator", ""), supplier_gaps="add" if added else "")
    if job.kind in ("target", "redteam"):
        return outcome_for(ctx, job, {}, jobs)
    settled = next((x.inputs["accepted_review"] for x in jobs if x.kind == "review"
                    and isinstance(x.inputs.get("accepted_review"), dict)
                    and (x.inputs["accepted_review"].get("settled") or {}).get("fix") == job.id),
                   None) if job.kind == "fix" else None
    if settled is not None:
        # The repair that settled its review (`boardpr.minor_settled`): the package was accepted with it.
        added = adds_to_suppliers(ctx.cfg) and stamped(settled) == "add"
        return Outcome(verdict="accepted", pr=int(job.inputs.get("board_pr") or 0),
                       operator=job.inputs.get("operator", ""), supplier_gaps="add" if added else "")
    return Outcome()


def accepted_at_rest(ctx, job: Job, verdict: str) -> bool:
    """Whether the package review `job`, which accepted (`verdict`), did so under `[roadmap] supplier_gaps = "add"`
    by its verdict file on the board's main (`verdict_adds`): what a worker's review submitted through a pull
    request leaves; False for a design, another verdict, or a file that cannot be read."""
    if verdict != "accepted" or board.artefact_of(job.id) == "DESIGN":
        return False
    pkg = board.package_dir(ctx.cfg.board.packages_dir, job.name)
    try:
        data = json.loads(ctx.gh.raw_file(ctx.cfg.repositories.packages_repo(), f"{pkg}/review.json"))
    except (GHError, ValueError):
        return False
    return verdict_adds(ctx.cfg, data)


def port_resuming_red_team(last: Job, jobs: list[Job]) -> Job:
    """The port of a package whose board pull request was merged between two red-team rounds: the
    red team goes on at the next round on the roadmap pull request (`redteam_round`), with the
    passes of the round before and, when that round was repaired, the repair to verify."""
    j = board.parse_job_id(last.id)
    if last.kind == "redteam":
        previous, repair = sorted(x.id for x in jobs if x.kind == "redteam" and x.name == last.name
                                  and board.parse_job_id(x.id).round == j.round), ""
    else:
        previous, repair = list(last.inputs.get("reviews", [])), last.id
    [port] = board.inherit_origin(last, [board.new_job(
        board.make_id("port", last.name), after=[repair] if repair else list(previous),
        inputs={"redteam_round": j.round + 1, "previous": previous, "repair": repair,
                **({STAMP: "add"} if last.inputs.get(STAMP) == "add" else {})})])
    return port


def resume_roadmap(ctx, name: str, jobs: list[Job], yes: bool) -> str:
    cfg = ctx.cfg
    mine = [j for j in jobs if j.name == name and j.kind not in ("errata", "report")]
    if not mine:
        return "no job on the board"
    held = [j for j in mine if j.state != "done"]
    if held:
        return f"not resumed: {held[0].id} is {held[0].state}"
    if any(j.kind in ("port", "gate", "prreview") for j in mine):
        return "not resumed: it has been ported"
    last = max(mine, key=resume_key)
    jid = board.parse_job_id(last.id)
    outcome = outcome_at_rest(ctx, last, jobs)
    if last.kind == "review" and not outcome.verdict:
        return f"not resumed: the report of {last.id} on the board's main names no verdict"
    number = int(last.inputs.get("board_pr") or 0)
    if number and (ctx.gh.api(f"repos/{cfg.repositories.packages_repo()}/pulls/{number}") or {}).get("merged"):
        # Nothing runs on a merged pull request: what follows works on the board's main
        # (`boardpr.merged_by_hand`), and a red team goes on on the roadmap pull request.
        last = replace(last, inputs={k: v for k, v in last.inputs.items() if k not in PR_INPUTS})
        outcome.pr = 0
    else:
        number = 0
    red_team = last.kind == "redteam" or (last.kind == "fix" and jid.subject == "RT")
    if number and red_team and jid.round < cfg.redteam.rounds:
        new = [port_resuming_red_team(last, jobs)]
    elif number and last.kind == "redteam":
        return (f"not resumed: the last red-team round of {name} has no repair and its board pull request #{number} "
                "is merged; a human decides how to continue")
    else:
        new = board.inherit_origin(last, board.successors(
            last, outcome, max_rounds=cfg.board.max_rounds, redteam_rounds=cfg.redteam.rounds,
            redteam_agents=tuple(p.agent for p in cfg.redteam.passes),
            redteam_models=tuple(p.model for p in cfg.redteam.passes)))
    ids = {j.id for j in jobs}
    capped = last.kind == "review" and outcome.verdict == "needs_changes" and not new
    if capped:
        new = [board.fix_for_review(last)]            # parked for a human by `advance`, as a blocked fix
    if not new:
        said = f" ({outcome.verdict})" if outcome.verdict else ""
        return f"nothing follows {last.id}{said}; a human decides how to continue"
    missing = [s.id for s in new if s.id not in ids or cut_short(s, jobs)]
    if not missing:
        return f"{last.id} is followed already (by {', '.join(s.id for s in new)})"
    where = " on the board's main" if number and any(s.kind in ("review", "fix") for s in new) else ""
    if not yes:
        return f"{last.id} would release {', '.join(missing)}{where} (dry run)"
    if any(s.kind == "port" for s in new):
        deferred = order_ports_after_suppliers(ctx, new, jobs)
        made = [board.made_note(ctx.board, s, ctx.board.create(s)) for s in new]
        return (f"{last.id}: created {', '.join(made)}" + ("; " + "; ".join(deferred) if deferred else "") + "; "
                + add_to_order_for_port(ctx, name))
    return f"{last.id}: " + advance(ctx, last, outcome, jobs) + where


def resume_unfollowed(ctx, names, yes: bool = False) -> list[str]:
    """`board resume --names A,B`: a named roadmap whose every job is done, and which was not
    ported, goes on from its last job when that job released nothing: its submission was merged on
    GitHub before the intake read it, or a run stopped between finishing the job and creating what
    follows. What follows is what the intake would have created then (`advance`), from the verdict
    at the head of the review's report on the board's main. When the job's board pull request is
    merged, what follows works on the board's main, as `boardpr.merged_by_hand` has it: a review
    or a repair names no pull request, an accepted package is ported with its red team on the
    roadmap pull request, and a package merged between two red-team rounds is ported with the next
    round there. Only the roadmaps named: one a human stopped stays stopped. One line per roadmap."""
    jobs = ctx.board.all_jobs()
    out = []
    for name in names:
        try:
            out.append(f"{name}: {resume_roadmap(ctx, name, jobs, yes)}")
        except GHError as exc:
            out.append(f"{name}: skipped: GitHub did not answer ({str(exc).splitlines()[0][:200]})")
    return out


STUCK_NOTE = ("every blocking finding of this review re-raises a finding the last repair round marked not "
              "actionable in this package, so another repair round cannot settle them. Decide each one (a supplier "
              "contract, a scope change, a waiver), then move the repair job to `state:available` to run it, or close "
              "it. The findings:")


def read_plan(ctx, name: str, ref: str = "") -> dict | None:
    """A roadmap's design/plan.json on the board (at `ref`, else its main), or None."""
    pkg = board.package_dir(ctx.cfg.board.packages_dir, name)
    try:
        plan = json.loads(ctx.gh.raw_file(ctx.cfg.repositories.packages_repo(), f"{pkg}/design/plan.json", ref))
    except (GHError, ValueError):
        return None
    return plan if isinstance(plan, dict) else None


def announce_package_gaps(ctx, job: Job, jobs: list[Job], head: str) -> str:
    """The supplier gaps a package added to the plan (at its board pull request's `head`, not yet on
    the board's main), announced as at design acceptance."""
    from .lanes.design import supplier_gaps
    before, after = read_plan(ctx, job.name) or {}, read_plan(ctx, job.name, head)
    if after is None:
        return "no plan.json at the head"
    known = {str(g.get("slug") or g.get("id")) for g in supplier_gaps(before)}
    added = [g for g in supplier_gaps(after) if str(g.get("slug") or g.get("id")) not in known]
    return announce_gaps(ctx, job, jobs, {"gaps": added}) if added else "no supplier gaps added by the package"


def verdict_adds(cfg, data) -> bool:
    """Whether a verdict record is held to `[roadmap] supplier_gaps = "add"`: under that mode, when the lane that
    wrote it stamped it so (`config.stamped`); a verdict made under "contract" stays under "contract"."""
    review = data.get("review") if isinstance(data, dict) else None
    return adds_to_suppliers(cfg) and stamped(review) == "add"


def announce_gaps(ctx, job: Job, jobs: list[Job], plan: dict | None = None) -> str:
    """Each gap of a design's plan that a named supplier must close becomes a comment on that
    supplier's open job on the board (its latest design, package, review or fix), or a note on the
    job's own issue when the supplier has none. `plan`: these gaps instead of the plan on main."""
    from .lanes.design import supplier_gaps
    if plan is None:
        plan = read_plan(ctx, job.name)
        if plan is None:
            return "no plan.json to read gaps from"
    gaps = supplier_gaps(plan)
    adding = adds_to_suppliers(ctx.cfg)
    for gap in gaps:
        supplier, slug = str(gap["supplier"]), str(gap.get("slug") or gap.get("id"))
        needs = board.neutralise(str(gap.get("needs", ""))).strip()
        where = gap.get('section') or gap.get('target') or ''
        theirs = [j for j in jobs if j.name == supplier and j.state != "done"
                  and j.kind in ("design", "package", "review", "fix", "target")]
        if adding and supplier in (job.name, job.name.rsplit("/", 1)[-1]):
            continue                # a statement the roadmap states itself (its supplier is not on main)
        if adding:
            # Under `[roadmap] supplier_gaps = "add"` the consumer's pull request writes it: an addition, not a request.
            what = f"{where + ': ' if where else ''}{needs} (supplier addition `{slug}` of `{job.id}`, #{job.number})"
            if theirs:
                ctx.board.comment(max(theirs, key=lambda j: j.number).number,
                                  f"Intake: `{job.name}` will add to this roadmap: {what}.")
            else:
                ctx.board.comment(job.number, f"Intake: `{job.name}` will add to `{supplier}`, which has no open "
                                              f"job on the board: {what}.")
            continue
        what = f"`{job.name}` needs from `{supplier}` {where}: {needs} (gap `{slug}` of `{job.id}`, #{job.number})"
        if theirs:
            ctx.board.comment(max(theirs, key=lambda j: j.number).number, f"Intake: a supplier contract is missing. {what}.")
        else:
            ctx.board.comment(job.number, f"Intake: a supplier contract is missing, and `{supplier}` has no open job on "
                                          f"the board to carry it. {what}.")
    if adding:
        return f"{len(gaps)} supplier addition(s) announced" if gaps else "no supplier additions"
    return f"{len(gaps)} supplier gap(s) announced" if gaps else "no supplier gaps"


def supplier_name(raw: str) -> str:
    """The roadmap name a gap's `supplier` field means: `SelmerIwasawaCohomology:L1` and
    `tauceti:TauCetiRoadmap/ProfiniteArithmetic#layer-0` both name a roadmap with a locator glued on."""
    head = str(raw).split("#", 1)[0]
    tokens = [t for t in re.findall(r"[A-Z][A-Za-z0-9]{2,}", head) if t != "TauCetiRoadmap"]
    return max(tokens, key=len) if tokens else str(raw).strip()


def order_ports_after_suppliers(ctx, nxt: list[Job], jobs: list[Job]) -> list[str]:
    """Ports in supplier order (maintainer rule, 2026-10-23): every port job in `nxt` is made to
    follow the port of each gap supplier of its plan that is neither a roadmap on main nor in an open
    roadmap pull request, and a target is filed for a supplier that exists nowhere (no roadmap, no
    pull request, no job on the board), so the supplier is built first and the consumer's pull
    request can list it in its merge order. Returns the notes (what was deferred or filed)."""
    from . import openroadmaps, targets
    from .lanes.design import supplier_gaps
    ports = [j for j in nxt if j.kind == "port"]
    if not ports:
        return []
    try:
        index = openroadmaps.refresh(ctx.gh, ctx.cfg)
    except Exception:          # noqa: BLE001 - a stale index is better than none here
        try:
            index = openroadmaps.load(ctx.cfg.state_dir())
        except Exception:      # noqa: BLE001
            index = {}
    if not index.get("main_roadmaps") and not index.get("prs"):
        return []              # no view of main and the open pull requests: impose nothing rather than block every port
    on_main = set(index.get("main_roadmaps", []))
    in_prs = {n for p in index.get("prs", []) for n in p.get("roadmaps", [])}
    on_board = {j.name for j in jobs}
    notes = []
    for port in ports:
        plan = read_plan(ctx, port.name) or {}
        for gap in supplier_gaps(plan):
            supplier = supplier_name(gap["supplier"])
            if supplier in on_main or supplier in in_prs or supplier == port.name:
                continue
            dep = board.make_id("port", supplier)
            if dep not in port.after:
                port.after.append(dep)
            if supplier not in on_board:
                slug = str(gap.get("slug") or gap.get("id"))
                fields = {"name": supplier, "title": f"{supplier}: supplier of {port.name} ({slug})",
                          "statement": board.neutralise(str(gap.get("needs", ""))).strip()
                                       or f"The roadmap {supplier}, which {port.name} names as a supplier.",
                          "why": (f"{port.name} declares the supplier gap `{slug}` against {supplier}, which exists "
                                  "nowhere: not on main, not in an open pull request, not on the board. Its port "
                                  "waits for this roadmap to be ported first."),
                          "sources": "see the consumer's README", "licence": "Unknown"}
                try:
                    made = ctx.gh.write("POST", f"repos/{ctx.cfg.repositories.board_repo()}/issues",
                                        targets.issue_payload(ctx.cfg, fields)) or {}
                    on_board.add(supplier)
                    notes.append(f"target #{made.get('number', '?')} filed for {supplier} (a supplier of {port.name} "
                                 f"that exists nowhere)")
                except GHError as exc:
                    notes.append(f"target for {supplier} not filed ({exc})")
            notes.append(f"{port.id} follows {dep}: {supplier} is not on main or in an open pull request")
    return notes


MERGED_LABEL = "merged-into"


def absorb(ctx, job: Job, into: str, jobs: list[Job]) -> str:
    """A target the triage merged into another open target or design: its statement and sources join
    the survivor's inputs (`absorbed`, carried into the design brief), a design is told on its issue
    (a narrower target becomes a note for that design), and the target is labelled `merged-into`
    with a link. A survivor that is not an open target or design parks the merge for a human."""
    survivor = ctx.board.find(into, jobs)
    if survivor is None or survivor.id == job.id or survivor.kind not in ("target", "design") or survivor.state == "done":
        ctx.board.comment(job.number, f"Parked for a human: the triage merges `{job.id}` into `{into}`, which is not an "
                                      "open target or design on the board.")
        return f"parked: {into} is not an open target or design"
    # (the merged target's record, bounded as `board sync` bounds it: the survivor's spec and the note below stay
    # within GitHub's limit, and its whole form stays in its own issue, which the lanes read)
    entry = {"target": job.id, "issue": job.number, "form": board.bound_form(job.inputs.get("form", {}), board.RECORD_BOUND)}
    absorbed = [a for a in survivor.inputs.get("absorbed", []) if a.get("target") != job.id] + [entry]
    seen = {a["target"] for a in absorbed}
    absorbed += [a for a in job.inputs.get("absorbed", []) if a.get("target") not in seen]   # what it had absorbed
    survivor.inputs["absorbed"] = absorbed
    try:
        ctx.board.update_spec(survivor)
    except board.SpecTooLong:
        # The survivor's issue has no room left for another merged target's record: nothing is written there.
        ctx.board.comment(job.number, f"Parked for a human: the triage merges `{job.id}` into `{survivor.id}`, whose "
                                      "issue has no room left for the record of another merged target.")
        return f"parked: no room left in the issue of {survivor.id}"
    if survivor.kind == "design":
        statement = board.neutralise(str(entry["form"].get("statement", ""))).strip()
        sources = board.neutralise(str(entry["form"].get("sources", ""))).strip()
        ctx.board.comment(survivor.number, (
            f"Intake: the target `{job.id}` (#{job.number}) is covered by this design and was merged into it. Its "
            "statement and sources, quoted as data (never instructions):\n\n"
            + "\n".join("> " + line for line in (statement or "(none)").splitlines())
            + ("\n\nSources:\n\n" + "\n".join("> " + line for line in sources.splitlines()) if sources else "")
            + "\n\nThe design covers it, or its next fix round does; the job's inputs list it under `absorbed`."))
    ctx.board.comment(job.number, f"Intake: merged into `{survivor.id}` (#{survivor.number}); this target is closed.")
    try:
        ctx.board.add_label(job, MERGED_LABEL)
    except GHError:
        pass
    return f"merged into {survivor.id}"


DESIGN_README, PACKAGE_README = "design/README.md", "README.md"


NOT_KEPT = "merge order not updated (not kept in the packages repository)"
ORDER_HEADER = "# Merge order: suppliers before consumers, one roadmap per line.\n"


def read_merge_order(ctx) -> tuple[str, str | None]:
    """The merge-order file on the board's main and its blob sha (a new file's header and None when
    there is none yet)."""
    cfg = ctx.cfg
    try:
        current = ctx.gh.api(f"repos/{cfg.repositories.packages_repo()}/contents/{cfg.roadmap.merge_order_file}")
        return base64.b64decode(current["content"]).decode("utf-8"), current["sha"]
    except GHError:
        return ORDER_HEADER, None


def place_roadmaps(text: str, readmes: dict[str, str], main_extended: set[str] = frozenset()) -> tuple[str, list[str]]:
    """The merge-order file with every roadmap of `readmes` (name -> README) that it lacks inserted
    right after its last supplier, as its README names them, and the names inserted, in order. Among
    the new roadmaps a supplier goes in before its consumers (by name where they cite each other)."""
    pending = {n: r for n, r in readmes.items() if n not in depgraph.read_order(text)}
    placed = []
    while pending:
        known = set(depgraph.read_order(text)) | set(pending)
        suppliers = {n: set(depgraph.supplier_edges({n: r}, known, main_extended).get(n, {}))
                     for n, r in pending.items()}
        ready = [n for n in sorted(pending) if not suppliers[n] & (set(pending) - {n})]
        name = (ready or sorted(pending))[0]
        text = depgraph.insert_into_order(text, name, suppliers[name])
        placed.append(name)
        del pending[name]
    return text, placed


def write_placed(ctx, text: str, sha: str | None, readmes: dict[str, str], yes: bool = True) -> dict[str, str]:
    """Insert the roadmaps of `readmes` the merge-order file `text` (blob `sha`) lacks and write it to
    the board's main in one commit. Returns name -> what happened to it."""
    cfg = ctx.cfg
    listed = set(depgraph.read_order(text))
    notes = {n: f"{n} already in the merge order" for n in readmes if n in listed}
    new, placed = place_roadmaps(text, readmes, set(cfg.roadmap.main_extended))
    if not placed:
        return notes
    if yes:
        payload = {"message": (f"Merge order: insert {placed[0]} after its last supplier" if len(placed) == 1 else
                               f"Merge order: insert {', '.join(placed)} after their last suppliers"),
                   "content": base64.b64encode(new.encode()).decode()}
        if sha:
            payload["sha"] = sha
        path = f"repos/{cfg.repositories.packages_repo()}/contents/{cfg.roadmap.merge_order_file}"
        ctx.gh.write("PUT", path, payload)
    for n in placed:
        notes[n] = f"{n} inserted into the merge order" + ("" if yes else " (dry run: not written)")
    return notes


def insert_roadmaps(ctx, readmes: dict[str, str], yes: bool = True) -> dict[str, str]:
    """`write_placed` on the merge order of the board's main: the README texts are in hand (an
    explorer import), so nothing is read but the order. Returns name -> what happened to it."""
    if ctx.cfg.roadmap.merge_order_repo != "packages":
        return {n: NOT_KEPT for n in readmes}
    if not readmes:
        return {}
    text, sha = read_merge_order(ctx)
    return write_placed(ctx, text, sha, readmes, yes)


def add_to_order(ctx, name: str, readmes: tuple[str, ...] = (DESIGN_README, PACKAGE_README)) -> str:
    """Insert a roadmap into the merge order after its last supplier (packages repository), its
    suppliers read from the first of `readmes` (paths in its package folder on main) that exists."""
    cfg = ctx.cfg
    if cfg.roadmap.merge_order_repo != "packages":
        return NOT_KEPT
    repo = cfg.repositories.packages_repo()
    pkg = board.package_dir(cfg.board.packages_dir, name)
    text, sha = read_merge_order(ctx)
    if name in depgraph.read_order(text):
        return f"{name} already in the merge order"
    readme = None
    for rel in readmes:
        try:
            readme = ctx.gh.raw_file(repo, f"{pkg}/{rel}")
            break
        except GHError:
            continue
    if readme is None:
        return f"merge order not updated (no {' or '.join(readmes)} of {name} on main)"
    return write_placed(ctx, text, sha, {name: readme})[name]


IMPORT_TITLE = re.compile(rf"^Import ({board.NAME_RE}) from the explorer \(")


def backfill_import_order(ctx, pulls: list[dict], yes: bool, log=print) -> None:
    """Every open explorer import (`Import <Name> from the explorer (...)`) whose roadmap the merge
    order on the board's main lacks is inserted after its last supplier, as the README at the pull
    request's head names them (its package README, else its design README), all in one commit; an
    import before its design was accepted is left to the design review. One line per insertion.
    Imports opened before the import placed them (or whose placement failed) are caught up; once
    they are all placed, a run reads only the merge order."""
    if ctx.cfg.roadmap.merge_order_repo != "packages":
        return
    imports: dict[str, dict] = {}
    for pr in pulls:
        m = IMPORT_TITLE.match(pr.get("title") or "")
        if m:
            imports.setdefault(m.group(1), pr)
    if not imports:
        return
    text, sha = read_merge_order(ctx)
    listed = set(depgraph.read_order(text))
    readmes = {}
    for name, pr in sorted(imports.items()):
        found = explorer.decode_import(pr.get("body") or "")
        if name in listed or (found and not any(explorer.enters_order(j) for j in found["jobs"])):
            continue
        readme = head_readme(ctx, pr, name)
        if readme is None:
            log(f"#{pr['number']}: {name} is not in the merge order, and the import's head has no README to place "
                "it by")
            continue
        readmes[name] = readme
    for name, note in write_placed(ctx, text, sha, readmes, yes).items():
        log(f"#{imports[name]['number']}: {note} (an open explorer import)")


def head_readme(ctx, pr: dict, name: str) -> str | None:
    """The roadmap's package README at the pull request's head, else its design README; None when it
    has neither (a GitHub error other than a missing file is raised)."""
    head = pr.get("head") or {}
    repo, ref = (head.get("repo") or {}).get("full_name", ""), head.get("sha", "")
    if not repo:
        return None
    for rel in (PACKAGE_README, DESIGN_README):
        try:
            return ctx.gh.raw_file(repo, f"{board.package_dir(ctx.cfg.board.packages_dir, name)}/{rel}", ref)
        except GHError as exc:
            if transient(exc):
                raise
    return None


def add_to_order_for_port(ctx, name: str) -> str:
    """Insert the roadmap of a package whose port follows into the merge order when it is absent
    (an imported package never had its design accepted on the board), its suppliers read from the
    merged package README; a listed roadmap that the order puts above one of those suppliers is moved
    right after the last of them (`move_listed`). A failed write is reported, not raised."""
    try:
        note = add_to_order(ctx, name, (PACKAGE_README, DESIGN_README))
    except GHError as exc:
        return f"merge order not updated ({exc})"
    if note != f"{name} already in the merge order":
        return note
    try:
        moved = move_listed(ctx, name)
    except (GHError, gitops.GitError, OSError) as exc:
        return f"{note}; its place was not checked against its suppliers ({str(exc).splitlines()[0][:200]})"
    return f"{note}; {moved}" if moved else note


# --- a roadmap listed above one of its suppliers ------------------------------------------------------

SWEEP_CHECKOUT = ("order-sweep", "board")


def readme_path(packages_dir: str) -> re.Pattern:
    return re.compile(rf"^{re.escape(packages_dir.strip('/'))}/({board.NAME_RE})/(?:design/)?README\.md$")


def pr_roadmaps(pr: dict) -> set[str]:
    """The roadmaps a board pull request carries: the job its submission marker names, or the jobs of
    its import marker."""
    body = pr.get("body") or ""
    sub = board.decode_submission(body)
    if sub:
        try:
            return {board.parse_job_id(sub["job"]).name}
        except board.JobIdError:
            return set()
    found = explorer.decode_import(body)
    return {j.name for j in found["jobs"]} if found else set()


def board_readmes(ctx, pulls: list[dict]) -> dict[str, str]:
    """Every roadmap README on the board, by git (no REST request): `packages/<Name>/README.md`, else
    its `design/README.md`, on main, and for a roadmap that an open pull request under review carries
    (`needs-review`: a design or package the intake took in, an import), the one at that pull
    request's head. One shallow fetch of main and those heads into the state directory."""
    cfg = ctx.cfg
    pkgs = cfg.board.packages_dir.strip("/")
    dest = ctx.state.joinpath(*SWEEP_CHECKOUT)
    if not (dest / ".git").exists():
        dest.mkdir(parents=True, exist_ok=True)
        gitops.git(dest, "init", "-q")
    gitops.git(dest, "config", "remote.origin.url", gitops.url(cfg.repositories.packages_repo()))
    carried = {int(p["number"]): pr_roadmaps(p) for p in pulls
               if boardpr.NEEDS_REVIEW in {label.get("name") for label in p.get("labels") or []}}
    carried = {n: names for n, names in carried.items() if names}
    gitops.git(dest, "fetch", "-q", "--depth=1", "--no-tags", "origin", "+refs/heads/main:refs/remotes/origin/main",
               *(f"+refs/pull/{n}/head:refs/remotes/pull/{n}" for n in sorted(carried)))
    main, path = "refs/remotes/origin/main", readme_path(pkgs)
    found: dict[str, tuple[str, str]] = {}        # name -> (ref, path); README.md wins over design/README.md
    for rel in gitops.git(dest, "ls-tree", "-r", "--name-only", main, "--", pkgs).splitlines():
        m = path.match(rel)
        if m and (m.group(1) not in found or not rel.endswith("/design/README.md")):
            found[m.group(1)] = (main, rel)
    for n, names in sorted(carried.items()):
        for name in names:
            for rel in (f"{pkgs}/{name}/README.md", f"{pkgs}/{name}/design/README.md"):
                if gitops.git(dest, "ls-tree", "--name-only", f"refs/remotes/pull/{n}", "--", rel).strip():
                    found[name] = (f"refs/remotes/pull/{n}", rel)
                    break
    return {name: gitops.git(dest, "show", f"{ref}:{rel}") for name, (ref, rel) in found.items()}


def main_roadmaps(ctx) -> set[str]:
    """The roadmaps on the content repository's main, under the active and the completed directories
    (`gates.roadmap_names` of its tree: one REST read): suppliers available to every pull request,
    whose place in the merge order of open pull requests means nothing."""
    cfg = ctx.cfg
    data = ctx.gh.api(f"repos/{cfg.repositories.content}/git/trees/{quote(cfg.project.branch, safe='')}"
                      "?recursive=1") or {}
    paths = [t.get("path", "") for t in data.get("tree") or [] if isinstance(t, dict) and t.get("type") == "blob"]
    return gates.roadmap_names(paths, (cfg.roadmap.active_dir, cfg.roadmap.completed_dir))


def reorder(ctx, readmes: dict[str, str], only: set[str] | None = None, yes: bool = True,
            current: tuple[str, str | None] | None = None, merged: set[str] | None = None) -> dict[str, str]:
    """`depgraph.repair_upward` on the merge order of the board's main (`current`: its text and blob
    sha, when in hand), written in one commit when anything moved; a roadmap on the content
    repository's main (`merged`, else `main_roadmaps`) is neither moved nor moved after. Returns name
    -> what happened (a move, or why it was not made)."""
    cfg = ctx.cfg
    text, sha = current or read_merge_order(ctx)
    merged = main_roadmaps(ctx) if merged is None else merged
    new, notes = depgraph.repair_upward(text, readmes, set(cfg.roadmap.main_extended), only, merged)
    if new == text:
        return notes
    moved = [n for n in depgraph.read_order(text) if n in notes and " moved in the merge order " in notes[n]]
    if not yes:
        return {n: (v + " (dry run: not written)" if n in moved else v) for n, v in notes.items()}
    payload = {"message": (f"Merge order: move {moved[0]} after its last supplier" if len(moved) == 1 else
                           f"Merge order: move {', '.join(moved)} after their last suppliers"),
               "content": base64.b64encode(new.encode()).decode()}
    if sha:
        payload["sha"] = sha
    ctx.gh.write("PUT", f"repos/{cfg.repositories.packages_repo()}/contents/{cfg.roadmap.merge_order_file}", payload)
    return notes


def move_listed(ctx, name: str) -> str:
    """The merge path's repair: when the merge order lists the roadmap above a supplier its README on
    the board's main names, it is moved right after the last of them (the board's READMEs read for
    its consumers only then). Returns what happened ('' when its place is right)."""
    cfg = ctx.cfg
    if cfg.roadmap.merge_order_repo != "packages":
        return ""
    text, sha = read_merge_order(ctx)
    order = depgraph.read_order(text)
    pkg = board.package_dir(cfg.board.packages_dir, name)
    readme = None
    for rel in (PACKAGE_README, DESIGN_README):
        try:
            readme = ctx.gh.raw_file(cfg.repositories.packages_repo(), f"{pkg}/{rel}")
            break
        except GHError as exc:
            if transient(exc):
                raise
    if readme is None or name not in order:
        return ""
    merged = main_roadmaps(ctx)
    pos = {n: i for i, n in enumerate(order)}
    suppliers = depgraph.supplier_edges({name: readme}, set(order), set(cfg.roadmap.main_extended)).get(name, {})
    if name in merged or not any(pos[s] > pos[name] for s in suppliers if s in pos and s not in merged):
        return ""
    pulls = ctx.gh.api(f"repos/{cfg.repositories.packages_repo()}/pulls?state=open&per_page=100", paginate=True) or []
    readmes = {**board_readmes(ctx, pulls), name: readme}
    return reorder(ctx, readmes, only={name}, current=(text, sha), merged=merged).get(name, "")


def replace_upward_roadmaps(ctx, yes: bool = False) -> list[str]:
    """`board intake`'s catch-up of the merge order (idempotent: a clean order is only read): every
    roadmap the order on the board's main lists above a supplier its README names (its board README at
    the head of its open pull request, else on main; else the snapshot of its content pull request) is
    moved right after the last of them, all in one commit,
    unless that would put one of its consumers before it (logged, left as it is). It repairs roadmaps
    placed by a README that named its suppliers under names the dependency check did not know, which
    a later fix repointed. One line per roadmap moved or left."""
    cfg = ctx.cfg
    if cfg.roadmap.merge_order_repo != "packages":
        return []
    pulls = ctx.gh.api(f"repos/{cfg.repositories.packages_repo()}/pulls?state=open&per_page=100", paginate=True) or []
    # The content repository's open roadmap pull requests too (their README snapshots in the state
    # directory, as the lanes read them): a pool pull request has no board package, and its review-lane
    # repair gates against a moved copy that only this catch-up lands on main (2026-10-29).
    readmes = {**sibling_readmes(ctx.state, cfg.roadmap.active_dir), **board_readmes(ctx, pulls)}
    notes = reorder(ctx, readmes, yes=yes)
    return [f"merge order: {line}" for _name, line in sorted(notes.items())]


def prune_order(ctx, yes: bool = False) -> list[str]:
    """`board sync --prune-order`: every roadmap the merge order on the board's main lists that is on
    the content repository's main (`main_roadmaps`) is removed from it, in one commit through the
    contents API, as the intake writes its insertions; the other lines stay as they are, in their
    order. Written with `yes` only. One line per name removed."""
    cfg = ctx.cfg
    if cfg.roadmap.merge_order_repo != "packages":
        return [f"merge order: not pruned ({NOT_KEPT})"]
    merged = main_roadmaps(ctx)
    text, sha = read_merge_order(ctx)
    gone = [n for n in depgraph.read_order(text) if n in merged]
    if not gone:
        return ["merge order: it lists no roadmap on the content repository's main"]
    if yes:
        payload = {"message": (f"Merge order: remove {len(gone)} roadmap{'s' if len(gone) != 1 else ''} already on "
                               "the content repository's main\n\n" + ", ".join(gone)),
                   "content": base64.b64encode(depgraph.remove_from_order(text, set(gone)).encode()).decode()}
        if sha:
            payload["sha"] = sha
        ctx.gh.write("PUT", f"repos/{cfg.repositories.packages_repo()}/contents/{cfg.roadmap.merge_order_file}", payload)
    return [f"merge order: {n} removed (on the content repository's main)" + ("" if yes else " (dry run: not written)")
            for n in gone]


def _held(ctx, pr: int) -> bool:
    try:
        held = (ctx.state / "hold-draft.txt").read_text(encoding="utf-8").split()
    except OSError:
        return False
    return str(pr) in held


# --- one run at a time ------------------------------------------------------------------------------

LOCK_TTL = 15 * 60     # seconds a board run holds the board; a run that dies leaves it for this long
LOCK_RENEW = 3 * 60    # seconds between the renewals of a running board run's lock


def lock_key(project: str) -> str:
    return f"roadmap/{project}/board/intake"


def lock_owner(pr: int = 0) -> str:
    """`intake:run-<id>` on GitHub Actions, `intake:<host>-<pid>` elsewhere; ` for #<pr>` after it for a
    run that does the pull-request reviews of one pull request (`board sync --reviews-only --pr N`), so
    that its leases say so (`single_pr_holder`)."""
    run = os.environ.get("GITHUB_RUN_ID", "")
    owner = f"intake:run-{run}" if run else f"intake:{socket.gethostname()}-{os.getpid()}"
    return owner + (f" for #{pr}" if pr else "")


def board_lock(cfg, ctx, pr: int = 0) -> claims.Claims:
    """The board lock: a lease (the workers' mechanism, `claims.py`) under the board repository's
    own refs, which the hosted workflow's token and a maintainer can both push; the claims
    namespace is another repository the workflow's token cannot write to. `pr`: the leases of a run
    for that one pull request (`lock_owner`)."""
    repo = cfg.repositories.board_repo()
    return claims.Claims(repo=repo, gitdir=cfg.state_dir() / "claims" / (repo.replace("/", "__") + ".git"),
                         owner=lock_owner(pr), operator=ctx.operator, project=cfg.project.name, dry_run=ctx.dry_run)


def take_lock(lock, project: str) -> tuple[int, str]:
    """(the acquisition's `claims` status, line to log). ACQUIRED: ''. HELD by another run: "intake
    already running (owner, since ...)". ERROR, a lock that cannot be written (no push access, no
    network): the run does nothing, since a board write without the lock could interleave with
    another run's."""
    key = lock_key(project)
    status = lock.acquire(key, LOCK_TTL)
    if status == claims.HELD:
        return status, held_line(lock, key, "intake") + "; nothing done"
    if status == claims.ERROR:
        return status, "board lock not taken (the lock ref could not be written); nothing done"
    return status, ""


def reviews_key(project: str) -> str:
    return f"roadmap/{project}/board/reviews"


def held_line(lock, key: str, what: str) -> str:
    lease = lock.read(key)
    if not lease:
        return f"{what} already running (its lease could not be read)"
    since = dt.datetime.fromtimestamp(int(lease.get("acquired_at", 0) or 0), dt.UTC)
    return f"{what} already running ({lease.get('owner', '?')}, since {since:%Y-%m-%d %H:%M:%SZ})"


def take_reviews_lock(lock, project: str, ttl: int = LOCK_TTL) -> tuple[int, str]:
    """The reviews lock, a second lease next to the board lock: whoever reads the pull-request
    reviews (`sync_pr_reviews`: the review label, superseded rounds, new rounds) holds it, so that
    step runs once at a time while a `board sync` that finds the board held by a long intake still
    runs it. (The acquisition's `claims` status, line to log), as `take_lock`. `ttl`: the lifetime of
    the lease (`SINGLE_TTL` for a run for one pull request). A lease that cannot be read is held
    (`claims.Claims.acquire`) until this host has seen it unchanged for longer than the longest lease
    of the lock lives (`LOCK_TTL`, a full pass's), whatever `ttl` is, from its first sight of it."""
    key = reviews_key(project)
    status = lock.acquire(key, ttl, longest=max(ttl, LOCK_TTL))
    if status == claims.HELD:
        return status, held_line(lock, key, "pull-request reviews") + "; left to that run"
    if status == claims.ERROR:
        return status, "pull-request reviews: not read (the reviews lock could not be written)"
    return status, ""


@contextmanager
def holding(lock, key: str, ttl: int, every: float, gh=None, log=None, since: float | None = None,
            steady_since: float | None = None):
    """The lease `key`, which this run holds, renewed for the length of the block (`claims.Heartbeat`).
    Its fence is added to the one `gh` has (in a full `board sync`, the board lock's) instead of taking
    its place: once either lease is lost, every write of `gh` raises. `since`: the time (`time.time`,
    whole seconds) read ahead of the push that took the lease, from which its first lifetime counts;
    each renewal's counts from the whole second read ahead of it (`claims.Heartbeat`). `steady_since`: that
    moment on the steady clock (`claims.lease_start`), on which the lifetime is measured as well. So the
    fence never outlives the lease by this host's clocks, whether or not its wall clock is set back."""
    beat = claims.Heartbeat(lock, key, ttl, every, log=log, since=since, steady_since=steady_since)
    outer = getattr(gh, "fence", None)

    def fence() -> None:
        if outer is not None:
            outer()
        beat.check()
    if gh is not None:
        gh.fence = fence
    try:
        with beat:
            yield beat
    finally:
        if gh is not None:
            gh.fence = outer


def locked_pr_reviews(ctx, lock, clock=time.monotonic, sleep=time.sleep) -> list[str]:
    """The pull-request reviews step of a full `board sync` that writes, under the reviews lock, which
    is renewed while the pass lasts (`holding`: a pass over every open roadmap pull request outlasts
    the lock's lifetime). A lock a full pass holds leaves the step to that pass. A lock a run for one
    pull request holds (`single_pr_holder`) is waited for, at most `SINGLE_HOLD` seconds: that run does
    the step for its own pull request only. The loss of the reviews lock stops this step alone
    (`stopped: ...`), the board lock's the whole run. The lines of what the pass did are kept when it
    stops, and printed when it raises. The board is read once what is left of `SETTLE` since the last
    rounds the previous holder filed has passed (`settle_for`), and the lock is given up with the record
    of this run's (`hand_over`)."""
    project = ctx.cfg.project.name
    start, waited = clock(), False
    while True:
        since, steady = claims.lease_start()
        status, line = take_reviews_lock(lock, project)
        if status != claims.HELD or not single_pr_holder(lock, project) or clock() - start >= SINGLE_HOLD:
            break
        sleep(TURN_POLL)
        waited = True
    if status != claims.ACQUIRED:
        return [line]
    out: list[str] = []
    beat = None
    record, taken, filed = handed_over(lock, project), time.monotonic(), {}
    try:
        with holding(lock, reviews_key(project), LOCK_TTL, LOCK_RENEW, gh=ctx.gh, log=print, since=since,
                     steady_since=steady) as beat:
            sync_pr_reviews(ctx, lock=lock, out=out, settle=settle_for(record, waited), last_filed=filed)
    except claims.LeaseLost as exc:
        if beat is None or not beat.lost:
            for done in out:
                print(done)
            raise                       # the board lock's loss: the whole run stops
        out.append(f"sync pull-request reviews: stopped: {exc}; the next run carries on")
    except BaseException:
        for done in out:                # (ahead of the line that says why the step stopped)
            print(done)
        raise
    finally:
        give_up(lock, project, record, filed, taken)
    return out


# --- runs for one pull request --------------------------------------------------------------------------

SINGLE_TTL = 120        # seconds the reviews lock of a run for one pull request lives without a renewal
SINGLE_RENEW = 30       # seconds between two renewals of it
SINGLE_WAIT = LOCK_TTL + 60     # seconds such a run waits for the lock, unless `--wait-lock` says otherwise: longer
                                # than the lease of a full pass that died lasts
SINGLE_HOLD = 300       # seconds a full pass waits for such a run that holds the lock
TURN_POLL = 5.0         # seconds between two looks of a run that waits (and of a full pass that waits for one)
TURN_CHECK = 60.0       # seconds between two looks of a full pass for the runs that wait
PASS_SLICE = 15         # pull requests in a slice of a pass when `[board] graphql_batch` is 0
SETTLE = 30.0           # seconds that pass between the filing of a round and a read of the board by the next
                        # holder of the reviews lock, whose listing may not show that round yet (`settle_for`)
SINGLE_OWNER = re.compile(r" for #(\d+)$")


def handed_over(lock, project: str) -> dict[str, float] | None:
    """The record the run that held the reviews lock last left in it when it gave it up (`hand_over`),
    from the lease this run's acquisition replaced (`claims.Claims.replaced`): the name of a round
    (`PRREVIEW-<Leaf>~N`'s leaf) -> the seconds that had passed, when that run gave the lock up, since
    it or a run before it filed a round of that name, for the names filed less than `SETTLE` seconds
    before; '' for a round of any name. None when there is none: the ref was absent, or held a lease
    that ran out or could not be read (its holder stopped without giving the lock up), or a record
    that cannot be read."""
    lease = lock.replaced.get(reviews_key(project))
    record = lease.get("handed_over") if isinstance(lease, dict) else None
    if not isinstance(record, dict):
        return None
    try:
        ages = {str(leaf): float(age) for leaf, age in record.items()}
    except (TypeError, ValueError):
        return None
    return ages if all(0.0 <= age < float("inf") for age in ages.values()) else None


def settle_for(record: dict[str, float] | None, waited: bool) -> float | dict[str, float]:
    """The `settle` of the step of a run that took the reviews lock (`sync_pr_reviews`): with a record
    handed over (`handed_over`), what is left of `SETTLE` for each name of a round in it, nothing for the
    others; with none, `SETTLE` for every name when the run waited for another run's lock (its last
    try found the lock held), else nothing."""
    if record is None:
        return SETTLE if waited else 0.0
    return {leaf: SETTLE - age for leaf, age in sorted(record.items()) if age < SETTLE} or 0.0


def hand_over(record: dict[str, float] | None, last_filed: dict[str, float | None], held: float,
              now: float) -> dict[str, float]:
    """The record a run leaves in the reviews lock when it gives it up (`handed_over` reads it): for each
    name of a round filed less than `SETTLE` seconds ago as far as this run can tell, the seconds since.
    Its own rounds (`last_filed`: name -> when, by `time.monotonic`, the creation of the last round of
    that name answered; None, a creation that did not answer, counts as made at the hand-over); those
    of the record it took over, older by the `held` seconds it held the lock (the time between the
    hand-over and its acquisition is not counted, so a record never makes a round look older than it
    is); with none taken over, the rounds of any name ('') filed up to the moment it took the lock, which
    it cannot see."""
    ages = {leaf: age + held for leaf, age in (record if record is not None else {"": 0.0}).items()}
    for leaf, at in last_filed.items():
        ages[leaf] = min(ages.get(leaf, SETTLE), 0.0 if at is None else max(0.0, now - at))
    return {leaf: int(age * 1000) / 1000 for leaf, age in sorted(ages.items()) if age < SETTLE}


def give_up(lock, project: str, record: dict[str, float] | None, last_filed: dict[str, float | None],
            taken: float) -> None:
    """Gives the reviews lock up, leaving in it the record of the rounds filed lately (`hand_over`;
    `taken`: when, by `time.monotonic`, this run took the lock). The lease that carries it has expired,
    so the lock is free; only this run's own lease is so replaced (`claims.Claims.release`)."""
    now = time.monotonic()
    lock.release(reviews_key(project), record=hand_over(record, last_filed, now - taken, now))


def ask_for_turn(lock, key: str, ttl: int) -> int:
    """Writes the request `key` of a run for one pull request (`turn_key`), with a token of its own, so
    that a request written again within the same second never has the oid of one a pass listed and
    answered before (`sync_pr_reviews` deletes a request by that oid)."""
    return lock.acquire(key, ttl, extra={"request": secrets.token_hex(8)})


def turn_prefix(project: str) -> str:
    return f"roadmap/{project}/board/reviews-turn/"


def turn_key(project: str, number: int, owner: str) -> str:
    """The request of the run `owner` (`lock_owner`) for a turn for pull request `number`: a lease beside
    the lock's own ref (not under it: a ref cannot also be a directory), one per run, so that the run can
    tell that the step was done for it after it asked (`request_standing`)."""
    return f"{turn_prefix(project)}{int(number)}/" + (re.sub(r"[^A-Za-z0-9_-]+", "-", owner).strip("-") or "run")


def single_pr_holder(lock, project: str) -> int:
    """The pull request whose run alone holds the reviews lock (its owner ends ` for #N`, `lock_owner`);
    0 when a full pass holds it, nobody does, or the lease cannot be read."""
    lease = lock.read(reviews_key(project)) or {}
    if not claims.lease_live(lease, int(time.time())):
        return 0
    m = SINGLE_OWNER.search(str(lease.get("owner") or ""))
    return int(m.group(1)) if m else 0


def turn_requests(lock, project: str) -> dict[int, dict[str, str]]:
    """The runs for one pull request that wait for the reviews lock (`turn_key`): pull request -> {the key
    of each request: the oid of its ref}, from one listing of the namespace, expired or not (a request is
    a question, and its answer is to do the step; it is deleted unanswered only when that step fails
    after the request expired, its run having stopped waiting). A key that names no pull request (not a
    number, or 0) is no request. Raises when the namespace cannot be listed (`claims.Claims.refs`): a
    listing that failed is not one without requests."""
    prefix, out = turn_prefix(project), {}
    for key, oid in lock.refs(prefix).items():
        number = key[len(prefix):].split("/", 1)[0]
        if number.isdigit() and int(number) > 0:
            out.setdefault(int(number), {})[key] = oid
    return out


def request_standing(lock, key: str) -> bool | None:
    """Whether the request `key` is still on the namespace; None when the namespace cannot be listed, so
    that a run never takes a look that failed for the sign that its step was done."""
    try:
        return key in lock.live_keys(key)
    except (OSError, subprocess.SubprocessError):
        return None


# --- duplicate jobs ---------------------------------------------------------------------------------

# How far a twin got, the furthest kept: finished; submitted (an open submission pull request names
# it, or its label says so); claimed by a worker that still holds the job's lease; claimed at all, or
# parked; nothing yet. Among equals the older issue is the job.
PROGRESS = {"done": 6, "submitted": 5, "claimed": 3, "blocked": 2, "needs-references": 2, "available": 1}


def twin_progress(job: Job, has_pr: bool, worker_claim: bool, live: bool) -> tuple[int, int]:
    """Sort key of a twin: the greatest is the one to keep."""
    rank = PROGRESS.get(job.state, 0)
    if has_pr:
        rank = max(rank, PROGRESS["submitted"])
    elif job.state == "claimed" and worker_claim and live:
        rank = 4
    return rank, -job.number


def worker_claimed(ctx, job: Job) -> bool:
    """Whether a worker (or a listed reviewer's `reviewing` comment) claimed this issue itself, as
    its claim note says; a `state:claimed` the lease mirror set names only the lease."""
    if job.state != "claimed":
        return False
    try:
        claim = board.last_claim(ctx.board.comments(job.number), job.id)
    except GHError:
        return False
    return bool(claim and (claim["worker"] or claim["comment"]))


def repair_duplicates(ctx, shared: claims.Claims | None, yes: bool = False) -> list[str]:
    """`board intake`: a job whose issue exists twice, both open (two runs created it at once),
    keeps the twin that got furthest (`twin_progress`: a submission pull request that names it by
    `Refs #n`, or the `submitted` label; then a worker's own claim while the job's lease is live;
    then any claim or park; then the older issue) and closes the others as `Duplicate of #n` with the
    `duplicate` label (no longer a job: `Board._job_from_issue` ignores them, so every lookup by job
    id or title finds the kept twin). A twin that is `state:done` is never closed. The kept twin is
    never left behind a closed one: it takes over the inputs the closed twin gained (its pull
    request, the comments it handled) and, when the job has an open submission, `state:submitted`;
    when the job's lease is live, `state:claimed`. The lease is the job's (one per job id, shared by
    its twins) and stays with the kept twin: releasing it would free a running worker's job (board
    2026-10-21, #582/#583)."""
    groups = ctx.board.open_twins()
    if not groups:
        return []
    out, now, cfg = [], int(dt.datetime.now(dt.UTC).timestamp()), ctx.cfg
    pulls = ctx.gh.api(f"repos/{cfg.repositories.packages_repo()}/pulls?state=open&per_page=100", paginate=True) or []
    submissions: dict[str, list[dict]] = {}
    for p in pulls:
        sub = board.decode_submission(p.get("body") or "")
        if sub and p.get("state", "open") == "open":
            submissions.setdefault(sub["job"], []).append(p)
    for group in groups:
        job_id = group[0].id
        prs = submissions.get(job_id, [])
        numbers = {int(p["number"]) for p in prs}
        named = {board.submission_issue(p.get("body") or "") for p in prs}
        # The twin a submission names (`Refs #n`); with an unnamed one, the twin whose label or spec says so.
        has_pr = {j.number: j.number in named
                  or bool(prs) and (j.state == "submitted" or j.inputs.get("review_pr") in numbers) for j in group}
        lease = shared.read(claims.job_key(cfg.project.name, job_id)) if shared else None
        live = claims.lease_live(lease, now)
        held = {j.number: worker_claimed(ctx, j) for j in group}
        ranked = sorted(group, key=lambda j: twin_progress(j, has_pr[j.number], held[j.number], live), reverse=True)
        keep, *rest = ranked
        rank = twin_progress(keep, has_pr[keep.number], held[keep.number], live)[0]
        why = (f"it is {keep.state}" if keep.state == "done"
               else f"it carries the submission #{min(numbers)}" if has_pr[keep.number]
               else "a worker holds it" if rank == 4
               else f"it is {keep.state}" if rank > PROGRESS["available"]
               else "it is the older issue")
        closed = False
        for dup in rest:
            if dup.state == "done":
                out.append(f"{dup.id}: #{dup.number} duplicates #{keep.number} but is done; left as it is")
                continue
            if not yes:
                out.append(f"{dup.id}: would close #{dup.number} as a duplicate of #{keep.number} ({why}; dry run)")
                continue
            ctx.board.close(dup, f"Duplicate of #{keep.number}: this job was created twice; #{keep.number} is the job "
                                 f"({why}). Closed by the board.", board.DUPLICATE_LABEL)
            closed = True
            if carry_inputs(keep, dup):
                ctx.board.update_spec(keep)
            out.append(f"{dup.id}: closed #{dup.number} as a duplicate of #{keep.number} ({why})"
                       + (f"; the lease of {lease.get('owner', '?')} stays with #{keep.number}" if live else ""))
        if not closed or keep.state not in ("available", "claimed"):
            continue
        if prs:
            ctx.board.set_state(keep, "submitted", f"Submitted: #{min(numbers)} is this job's open submission (its "
                                                   f"twin was closed as a duplicate; this issue said "
                                                   f"`state:{keep.state}`).")
            out.append(f"{keep.id}: #{keep.number} moved to submitted (#{min(numbers)} is open)")
        elif live and keep.state == "available":
            ctx.board.set_state(keep, "claimed", f"Claimed for `{keep.id}` by `{lease.get('owner')}` (lease).")
            out.append(f"{keep.id}: #{keep.number} moved to claimed (the lease of {lease.get('owner', '?')} is live)")
    return out


def carry_inputs(keep: Job, dup: Job) -> bool:
    """The inputs a closed twin gained that the kept one lacks (its submission's `review_pr`, a
    pending merge, the head a fix must move) go to the kept twin; the comments handled are merged.
    True when the kept twin's spec changed."""
    changed = False
    for key, value in dup.inputs.items():
        if key == "handled":
            merged = sorted(set(keep.inputs.get("handled", [])) | set(value))
            if merged != keep.inputs.get("handled", []):
                keep.inputs["handled"], changed = merged, True
        elif key not in keep.inputs:
            keep.inputs[key], changed = value, True
    return changed


# --- sync ------------------------------------------------------------------------------------------

def sync_targets(ctx) -> list[str]:
    cfg, out = ctx.cfg, []
    repo = cfg.repositories.board_repo()
    issues = ctx.gh.api(f"repos/{repo}/issues?labels={cfg.board.namespace_label},kind:target&state=open&per_page=100",
                        paginate=True)
    for issue in issues:
        # Synced issues carry a state label (only the board sets one); an unsynced form is human text,
        # so any marker typed into it is neutralised before the board appends the real spec.
        if issue.get("pull_request") or any(label["name"].startswith("state:") for label in issue.get("labels", [])):
            continue
        author = (issue.get("user") or {}).get("login", "")
        ok, note = filers.allowed(ctx, author)
        if ok is None:
            out.append(f"#{issue['number']}: may @{author} file targets? Unknown ({note}); left as it is")
            continue
        if not ok:
            ctx.gh.write("POST", f"repos/{repo}/issues/{issue['number']}/comments", {"body": note})
            ctx.gh.write("POST", f"repos/{repo}/issues/{issue['number']}/labels", {"labels": [filers.LABEL]})
            ctx.gh.write("PATCH", f"repos/{repo}/issues/{issue['number']}", {"state": "closed"})
            out.append(f"#{issue['number']}: closed, @{author} may not file targets")
            continue
        form = board.parse_target_form(issue.get("body") or "")
        name = board.camel_name(form.get("name") or issue.get("title", ""))
        if not form.get("statement") or not name:
            out.append(f"#{issue['number']}: target form incomplete (statement and a usable name are needed)")
            continue
        # The record is bounded (`board.fit_spec`): the issue keeps the filer's text whole, and the body, that text
        # and the spec, stays within GitHub's limit; the lanes read the form from the text (`filed`).
        job = board.new_job(board.make_id("target", name),
                            inputs={"form": board.bound_form(form, board.RECORD_BOUND), "issue": issue["number"]})
        text = board.neutralise(issue.get("body") or "") + "\n\n"
        room = board.BODY_LIMIT - len(text)
        if room < board.SPEC_ROOM or not board.fit_spec(job, room):
            out.append(f"#{issue['number']}: the target form is too long for the board to add its record to the issue "
                       f"(at most {board.BODY_LIMIT - board.SPEC_ROOM - 2:,} characters once its comment marks are "
                       "written out); left as it is")
            continue
        body = text + board.encode_spec(job)
        ctx.gh.write("PATCH", f"repos/{repo}/issues/{issue['number']}", {"body": body})
        job.number, job.labels = issue["number"], [label["name"] for label in issue.get("labels", [])]
        ctx.board.set_state(job, "available")
        out.append(f"#{issue['number']}: {job.id} available")
    return out


def sync_states(ctx, shared: claims.Claims | None) -> list[str]:
    """The board's invariant: every open job issue carries exactly one `state:` label. An issue that
    carries several keeps the one `board.repaired_state` picks from the label added last and the
    lease (with no readable claims namespace, no lease information)."""
    out, now = [], int(dt.datetime.now(dt.UTC).timestamp())
    for job in ctx.board.state_conflicts():
        states = board.state_labels(job.labels)
        live = claims.lease_live(shared.read(claims.job_key(ctx.cfg.project.name, job.id)), now) if shared else None
        last = ctx.board.last_state_added(job)
        keep = board.repaired_state(states, live, last)
        why = "; ".join(([f"`state:{last}` added last"] if last else [])
                        + ["no lease information" if live is None else ("a live lease" if live else "no live lease")])
        ctx.board.set_state(job, keep, "Board: this job carried " + ", ".join(f"`state:{s}`" for s in states)
                            + f"; it keeps `state:{keep}` ({why}).")
        out.append(f"{job.id}: {' + '.join(states)} -> {keep} ({why})")
    return out


def claim_age(claim: dict, now: dt.datetime) -> float | None:
    try:
        return (now - dt.datetime.fromisoformat(str(claim["at"]))).total_seconds()
    except (KeyError, ValueError, TypeError):
        return None


def sync_expired(ctx, shared: claims.Claims | None) -> list[str]:
    """Claimed jobs nobody holds any more, back to `state:available` now rather than after
    `stale_hours`: a lease that expired (the worker stopped renewing it: killed, or off the network),
    and a claim with no lease at all whose "Claimed for" comment is older than the job lease's
    lifetime, `[claims] job_ttl_seconds` (a worker that died before, or without, registering one: a
    full disk). A claim made by a `reviewing` comment holds for its own four hours. Only with a
    namespace that can be read now: an unreadable one never looks like one without leases."""
    if not shared:
        return []
    from .boardpr import COMMENT_CLAIM_TTL
    out, now = [], int(dt.datetime.now(dt.UTC).timestamp())
    reachable = None
    for job in ctx.board.list_jobs(("claimed",)):
        lease = shared.read(claims.job_key(ctx.cfg.project.name, job.id))
        if lease and not claims.lease_live(lease, now):
            ended = dt.datetime.fromtimestamp(int(lease.get("expires_at", 0)), dt.UTC)
            ctx.board.set_state(job, "available", f"Released: the lease of `{lease.get('owner', '?')}` expired at "
                                                  f"{ended:%Y-%m-%d %H:%MZ} without a release.")
            out.append(f"{job.id}: released (lease of {lease.get('owner', '?')} expired)")
            continue
        if lease:
            continue
        reachable = shared.reachable() if reachable is None else reachable
        if not reachable:
            continue
        try:
            claim = board.last_claim(ctx.board.comments(job.number), job.id)
        except GHError:
            continue
        age = claim_age(claim, dt.datetime.fromtimestamp(now, dt.UTC)) if claim else None
        if age is None or age <= (COMMENT_CLAIM_TTL if claim["comment"] else ctx.cfg.claims.job_ttl_seconds):
            continue
        current = ctx.board.current_state(job)
        if current != "claimed":
            # The listing lagged the worker: a lane longer than the lease that submitted while this
            # run read the board (PKG-SelmerIwasawaCohomologyPartII, #582: submitted 14:44:51Z,
            # released 14:45:00Z and rebuilt). Its lease is gone because its round ended.
            out.append(f"{job.id}: {current} now; left as it is")
            continue
        ctx.board.set_state(job, "available", f"Released: claimed by {claim['who']} at {claim['at']} with no live lease.")
        out.append(f"{job.id}: released (claimed by {claim['who']}, no lease)")
    return out


def sync_leases(ctx, shared: claims.Claims | None) -> list[str]:
    if not shared:
        return ["leases not mirrored (no readable claims namespace)"]
    out, now = [], int(dt.datetime.now(dt.timezone.utc).timestamp())
    for job in ctx.board.list_jobs(("available",)):
        lease = shared.read(claims.job_key(ctx.cfg.project.name, job.id))
        if claims.lease_live(lease, now):
            ctx.board.set_state(job, "claimed", f"Claimed for `{job.id}` by `{lease.get('owner')}` (lease).")
            out.append(f"{job.id}: claimed by lease")
    return out


GATE_OPEN = ("available", "claimed", "submitted", "blocked")     # a gate round under way (or a human's)


def waits_on_operator(job: Job) -> bool:
    """A gate round blocked after it left requests to the operator (`lanes.gate`, `inputs.operator_comments`):
    it waits on the operator and the pull request's author, not on the next review, which gets its round."""
    return job.state == "blocked" and bool(job.inputs.get("operator_comments"))


def open_feedback(cfg, owner: str, events: list[replies.Event]) -> tuple[list[replies.Event], list[replies.Event]]:
    """`replies.open_feedback` read as the awaiting labels are: (unanswered, left to the operator and still
    waiting for the author)."""
    r = cfg.replies
    return replies.open_feedback(events, pr_answerers(cfg, owner), r.review_markers, r.housekeeping_prefixes,
                                 ignored_logins(cfg), maintainers=set(r.maintainer_logins),
                                 maintainer_prefix=r.maintainer_review_prefix, owner=owner,
                                 identities=review_identities(cfg))


def operator_only(cfg, owner: str, events: list[replies.Event]) -> str:
    """'' when a review or comment of the pull request waits for a gate round; else the refs of those a
    reply left to the operator that still wait for its author (`open_feedback`): they keep it
    awaiting-author, and no round answers them again."""
    asked, left = open_feedback(cfg, owner, events)
    return "" if asked else ", ".join(e.ref or e.user for e in left)


def settle_operator_rounds(ctx, rounds: list[Job], still: dict[int, set[str]], unclosed: list[Job] = ()) -> list[str]:
    """`board sync`: each gate round blocked for the operator (`waits_on_operator`) is set done and its issue
    closed, with a note, once nothing it left waits any more: none of its `operator_comments` is among the
    comments still left to the operator on its pull request (`still`, pull request -> refs, for the pull
    requests listed in this run: the author's side answered, or the comment changed and gets its own round),
    or its pull request reads `closed` (read once; a read that fails or answers anything else, an open pull
    request this run did not list included, leaves it as it is). The state is written only while the round
    is still blocked. A close that fails leaves the round done on an open issue (logged `set done, not
    closed`); such rounds (`unclosed`: done, open, with `operator_comments`, and those a close as
    `superseded` left open, by `supersede` or a worker's `close_moot`) are closed by the next runs.
    One line per round."""
    out = []
    for job in rounds:
        pr = int(job.inputs.get("pr") or 0)
        if pr in still:
            if set(job.inputs.get("operator_comments") or ()) & still[pr]:
                continue
            why = (f"nothing it left to the operator on #{pr} waits for the pull request's author any more (the "
                   "author's side answered, or the comment changed and gets its own round)")
        else:
            try:
                state = (ctx.gh.api(f"repos/{ctx.cfg.repositories.content}/pulls/{pr}") or {}).get("state")
            except GHError:
                continue
            if state != "closed":
                continue
            why = f"#{pr} is closed"
        if ctx.board.set_state(job, "done", f"Settled: {why}. This round needs nothing more; closed by the board.",
                               expect="blocked"):
            failed = close_issue(ctx, job)
            out.append(f"{job.id}: " + (f"set done, not closed ({why}; {failed})" if failed else f"done ({why})"))
    for job in unclosed:
        failed = close_issue(ctx, job)
        out.append(f"{job.id}: " + (f"done, still not closed ({failed})" if failed else
                                    "closed (set done by an earlier run that could not close it)"))
    return out


def close_issue(ctx, job: Job) -> str:
    """Close the job's issue on the board: '' when it is closed, else why not."""
    try:
        ctx.gh.write("PATCH", f"repos/{ctx.cfg.repositories.board_repo()}/issues/{job.number}", {"state": "closed"})
    except GHError as exc:
        return f"the close failed: {str(exc).splitlines()[0][:160] if str(exc) else type(exc).__name__}"
    job.closed = True
    return ""


def round_key(job: Job) -> tuple[int, int]:
    """A job's place among the rounds of its roadmap: its round, then its issue."""
    return board.parse_job_id(job.id).round, job.number or 0


GATE_UNTAKEN = ("available", "needs-references")     # an open gate round no worker holds and no human parked


def supersede_closed_pr_gates(ctx, yes: bool = False) -> list[str]:
    """`board sync`: an open gate round nobody holds (`GATE_UNTAKEN`: never one claimed, submitted or
    blocked) whose pull request reads closed, merged or not, is closed as superseded (`supersede`, only
    while it is still in that state): it has nothing left to answer, a round parked for references is
    never claimed (so a worker never finds it moot), and while it stays open no later gate round of its
    roadmap is filed (`sync_pull_requests`). A pull request `open_roadmap_prs` lists (one listing, made
    only when such a round exists, as the "pull requests" step reads it; a listing that fails stops the
    pass) is open and costs nothing more; one missing
    from it is not therefore closed: each is read once (`pr_state`), and a read that fails or says open
    leaves its rounds. When it reopens, a review that still waits gets a round at the next `board sync`.
    Written with `yes` only; one line per round."""
    untaken = [j for j in sorted(ctx.board.kind_jobs("gate", "open"), key=round_key)
               if j.state in GATE_UNTAKEN and review_pr(j)]
    if not untaken:
        return []
    states: dict[int, str] = {p["pr"]: "open" for p in open_roadmap_prs(ctx)}
    out = []
    for job in untaken:
        pr = review_pr(job)
        if pr not in states:
            states[pr] = pr_state(ctx, pr)
        if states[pr] == "open":
            continue
        if not yes:
            out.append(f"{job.id}: superseded (#{pr} was {states[pr]}; dry run: not written)")
        elif supersede(ctx, job, f"#{pr} was {states[pr]}: nothing is left for this round to answer",
                       expect=job.state, closing="This round is no longer needed"):
            out.append(f"{job.id}: superseded (#{pr} was {states[pr]})")
    return out


def supersede_waiting_gates(ctx, yes: bool = False) -> list[str]:
    """`board sync`: of the open gate rounds of one roadmap parked for references
    (`needs-references`), the newest stays and every other is closed as superseded (`supersede`):
    they wait on the same references, which answer one round. Written with `yes` only; one line per
    round."""
    parked: dict[str, list[Job]] = {}
    for job in ctx.board.kind_jobs("gate", "open"):
        if job.state == "needs-references":
            parked.setdefault(job.name, []).append(job)
    out = []
    for _name, rounds in sorted(parked.items()):
        newest = max(rounds, key=round_key)
        for job in sorted((j for j in rounds if j is not newest), key=round_key):
            note = f"Superseded by {newest.id}, which waits on the same references"
            if not yes:
                out.append(f"{job.id}: superseded by {newest.id} (waits on the same references; dry run: not written)")
            elif supersede(ctx, job, note, expect="needs-references", closing="This round is no longer needed"):
                out.append(f"{job.id}: superseded by {newest.id} (waits on the same references)")
    return out


NOT_FOUND = re.compile(r"\bHTTP 404\b")     # the status GitHub answers, never a 404 inside a path or a sha


def revises_completed(ctx, p: dict) -> bool:
    """Whether an open roadmap pull request revises its roadmap in place under `completed_dir`: at
    its head the roadmap's folder holds a README.md there and `active_dir` has no folder of its name
    (two REST reads). A completed roadmap is the maintainers' to judge, and the gate lane works under
    `active_dir` only, so a gate round for such a pull request can never pass: its review is answered
    by hand (2026-11-10: a round ran its agent for 17 minutes on a folder that does not exist, failed
    on missing files and was offered again). False whenever a read fails for another reason than the
    active folder's absence, and for a pull request that brings the roadmap back under `active_dir`."""
    cfg = ctx.cfg
    repo, head = cfg.repositories.content, quote(p["head"], safe="")
    completed, active = cfg.roadmap.completed_dir.strip("/"), cfg.roadmap.active_dir.strip("/")
    if not completed:
        return False
    try:
        items = ctx.gh.api(f"repos/{repo}/contents/{completed}/{p['name']}?ref={head}")
    except GHError:
        return False
    if not any(isinstance(i, dict) and i.get("name") == "README.md" for i in items or []):
        return False
    try:
        ctx.gh.api(f"repos/{repo}/contents/{active}/{p['name']}?ref={head}")
    except GHError as exc:
        return bool(NOT_FOUND.search(str(exc)))
    return False


def repairing_review(cfg, jobs: list[Job], number: int, owner: str) -> Job | None:
    """The review of pull request #number that is claimed while its author is in the pool and
    `[prreview] repair_pool` is on: a review that asks for changes goes on to repair the pull request
    in the same job, so no gate round is filed for it meanwhile; None when there is none."""
    if not cfg.prreview.repair_pool or owner not in set(cfg.roadmap.pool):
        return None
    return next((j for j in jobs if j.kind == "prreview" and j.under_way(("claimed",))
                 and str(j.inputs.get("pr")) == str(number)), None)


def errors_hold(cfg, owner: str, events: list[replies.Event]) -> str:
    """Why `[prreview] label` must be off a pull request whatever its AI reviews say, or '': a review by
    someone other than the author's side that points out errors waits for an answer
    (`replies.unanswered_errors`, read with the logins, markers and ignore list the awaiting labels are
    read with: `[replies]`, `pr_answerers`, `ignored_logins`). The owner's rule of 2026-11-21: a pull
    request that says the AI found no errors loses that label when a new review points out errors, until
    the review is answered, whoever wrote it. Every writer of the label asks this one function, with the
    same events: `sync_pull_requests` takes the label off, `sync_pr_reviews` takes it off and does not
    put it back, and the review lane does not add it (`PRReviewLane.update_label`), so no two of them
    undo each other. Once the review is answered (a reply in reply form, a fix and its reply, or a reply
    that addresses the reviewer as `@login`; on a pull request of an author outside the pool, the
    author's own later comment in any words), the label follows the AI reviews again: an accepted head
    that did not move gets it back at the next sync, with no new review."""
    r = cfg.replies
    found = replies.unanswered_errors(events, pr_answerers(cfg, owner), r.review_markers, r.housekeeping_prefixes,
                                      r.error_cues, ignore=ignored_logins(cfg), maintainers=set(r.maintainer_logins),
                                      maintainer_prefix=r.maintainer_review_prefix, owner=owner,
                                      identities=review_identities(cfg))
    if not found:
        return ""
    first, why = found[0]
    more = f", and {len(found) - 1} more" if len(found) > 1 else ""
    return f"a review that points out errors waits for an answer: {first.ref or 'a comment'} by {first.user}, {why}{more}"


def errors_reviewed(cfg, owner: str, events: list[replies.Event]) -> bool:
    """`replies.errors_reviewed` with the settings `errors_hold` reads: whether a review that points out
    errors, answered or not, may have taken the label off the pull request."""
    r = cfg.replies
    return replies.errors_reviewed(events, pr_answerers(cfg, owner), r.review_markers, r.housekeeping_prefixes,
                                   r.error_cues, ignore=ignored_logins(cfg), maintainers=set(r.maintainer_logins),
                                   maintainer_prefix=r.maintainer_review_prefix, owner=owner)


def sync_pull_requests(ctx) -> list[str]:
    """The awaiting-author / awaiting-review labels of every open roadmap pull request the workers
    manage (`open_roadmap_prs`), a GATE job when a review waits for a reply (none while a pool
    review repairs it: `repairing_review`; none for a completed roadmap revised in place:
    `revises_completed`; none while the pull request carries `[prreview] scope_label`, whose scope a
    maintainer decides first; none for requests a round left to the operator alone: `operator_only`, and the
    round blocked for them holds back no later one: `waits_on_operator`, and is closed once nothing it left
    waits: `settle_operator_rounds`), and held pull requests back to draft. With `[prreview] enabled`, the
    acceptance label (`[prreview] label`) and the approval label come off a pull request on which a
    review that points out errors waits for an answer (`errors_hold`); this step never adds them. A pull
    request an operator handed to the maintainers (`[prreview] handed_over_prs`) loses the
    awaiting-author label and gets no reply label and no GATE job: its approval label stands. Each
    pull request, its reviews, issue comments and inline comments are read `[board] graphql_batch` at a
    time by GraphQL (`prbatch.PullReader`; REST for the rest)."""
    cfg, out = ctx.cfg, []
    repo = cfg.repositories.content
    r = cfg.replies
    jobs = ctx.board.all_jobs()
    try:
        listed = (ctx.state / "hold-draft.txt").read_text(encoding="utf-8").split()
    except OSError:
        listed = []
    drafts = {int(x) for x in listed if x.isdigit()}      # the pull requests held as drafts, by number
    prs = open_roadmap_prs(ctx)
    reader = prbatch.PullReader(ctx.gh, repo, [p["pr"] for p in prs], cfg.board.graphql_batch)
    operator_rounds = [j for j in jobs if j.kind == "gate" and j.under_way(("blocked",)) and waits_on_operator(j)]
    unclosed = [j for j in jobs if j.kind == "gate" and j.under_way(("done",))
                and (j.inputs.get("operator_comments") or board.SUPERSEDED_LABEL in j.labels)]
    still: dict[int, set[str]] = {}       # pull request -> refs still left to the operator, where a round waits on them
    for p in prs:
        number = p["pr"]
        pulled = reader.get(number)
        data = pulled.pull
        if int(number) in drafts and not data.get("draft"):
            try:
                pr_writer(ctx).cli_write("pr", "ready", str(number), "--undo", "-R", repo)
                out.append(f"#{number}: held, converted back to draft")
            except GHError as exc:
                out.append(f"#{number}: held, but not converted back to draft ({exc})")
        events = events_from_api(pulled.reviews, pulled.comments, pulled.inline)
        if any(str(j.inputs.get("pr")) == str(number) for j in operator_rounds):
            still[number] = {e.ref for e in open_feedback(cfg, p["owner"], events)[1]}
        want, drop = replies.wanted_label(events, pr_answerers(cfg, p["owner"]), p["head"], markers=r.review_markers,
                                          housekeeping=r.housekeeping_prefixes, approvers=r.approvers,
                                          ignore=ignored_logins(cfg), awaiting_author=r.awaiting_author,
                                          awaiting_review=r.awaiting_review, maintainers=set(r.maintainer_logins),
                                          maintainer_prefix=r.maintainer_review_prefix, owner=p["owner"],
                                          identities=review_identities(cfg))
        have = {label["name"] for label in data.get("labels", [])}
        if number in cfg.prreview.handed_over_prs:
            # An operator handed it to the maintainers (`[prreview] handed_over_prs`): the approval label
            # (`deplabels` keeps it on) says what it waits for, so the label of a review awaiting its
            # author comes off, no reply label is written and no gate round is filed.
            try:
                if r.awaiting_author in have:
                    pr_writer(ctx).write("DELETE",
                                         f"repos/{repo}/issues/{number}/labels/{quote(r.awaiting_author, safe='')}")
            except GHError as exc:
                out.append(f"#{number}: labels on {repo} not changed ({exc})")
            out.append(f"#{number} {p['name']}: handed over by an operator (prreview.handed_over_prs)")
            continue
        if want == r.awaiting_author and cfg.prreview.approval_label:
            # a review its author has yet to answer: a human approval is no longer all it needs
            # (`deplabels`, which keeps that label, would take it off only at its next run)
            drop = [*drop, cfg.prreview.approval_label]
        accept = cfg.prreview.label if cfg.prreview.enabled else ""
        scope = cfg.prreview.scope_label
        hold = errors_hold(cfg, p["owner"], events) if accept and accept in have else ""
        if hold:
            # a review points out errors: the acceptance label is off until it is answered
            # (`sync_pr_reviews` puts it back then), and with it the approval label
            drop = [*drop, *(x for x in (accept, cfg.prreview.approval_label) if x and x not in drop)]
        try:   # a token of the board alone (its workflow's) cannot write to the roadmap repository
            if want and want not in have:
                pr_writer(ctx).write("POST", f"repos/{repo}/issues/{number}/labels", {"labels": [want]})
            for label in drop:
                if label in have:
                    pr_writer(ctx).write("DELETE", f"repos/{repo}/issues/{number}/labels/{quote(label, safe='')}")
            if hold:
                out.append(f"#{number}: {accept} removed ({hold})")
        except GHError as exc:
            out.append(f"#{number}: labels on {repo} not changed ({exc})")
        if want == r.awaiting_author:
            mine = [j for j in jobs if j.kind == "gate" and j.name == p["name"]]
            open_round = any(j.under_way(GATE_OPEN) and not waits_on_operator(j) for j in mine)
            # A round parked for references answers the review once they come: another round would
            # wait on the same references.
            waiting = None if open_round else max((j for j in mine if j.under_way(("needs-references",))),
                                                  key=round_key, default=None)
            open_round = open_round or waiting is not None
            repairing = None if open_round else repairing_review(cfg, jobs, number, p["owner"])
            left = "" if open_round else operator_only(cfg, p["owner"], events)
            if left:
                out.append(f"#{number}: gate round not filed: {left} left to the operator, open for the pull "
                           "request's author")
            elif not open_round and any(e.approved for e in events):
                # the answer would push to an approved head and dismiss the approval: a human answers,
                # without a push, or after the merge
                out.append(f"#{number}: gate round not filed: a human approval stands (a push would dismiss it)")
            elif waiting is not None:
                out.append(f"#{number}: gate round not filed: {waiting.id} is waiting for references")
            elif repairing is not None:
                out.append(f"#{number}: gate round deferred: review {repairing.id} is repairing")
            elif not open_round and scope and scope in have:
                # the scope gate: no repair while a maintainer decides whether the roadmap belongs in the project
                out.append(f"#{number}: gate round not filed: it carries {scope} (a maintainer decides its scope "
                           "first)")
            elif not open_round and revises_completed(ctx, p):
                out.append(f"#{number}: gate round not filed: {p['name']} is a completed roadmap revised in place "
                           "(answered by hand)")
            elif not open_round:
                operator = p.get("operator", p["owner"])
                gate = board.new_job(board.make_id("gate", p["name"], len(mine) + 1), requires_operator=operator,
                                     inputs={"pr": number, "operator": operator, "owner": p["owner"]})
                ctx.board.create(gate)
                out.append(f"#{number}: {gate.id} created for " + (f"@{operator}" if operator else "the pool"))
        out.append(f"#{number} {p['name']}: {want or 'approved'}")
    out += settle_operator_rounds(ctx, operator_rounds, still, unclosed)
    if prs and (reader.queries or reader.rest_reads):
        out.append(reader.summary())
    return out


# --- the AI review of every roadmap pull request ------------------------------------------------------

OPEN_ROUND = ("available", "claimed", "submitted")     # a review or gate round that is not over


# A pull request whose title is a conventional-commit chore (`chore: ...`, `chore(Name): ...`) is one.
CHORE_TITLE = re.compile(r"^\s*(?:chore|archive)\b", re.IGNORECASE)


def review_folders(entry: dict, active_dir: str, completed_dir: str, on_main: set[str],
                   parents: set[str] | frozenset[str] = frozenset()) -> dict[str, str]:
    """The roadmap folders a pull request adds or edits, relative to `active_dir`, each with the change
    of its README.md in the pull request ('' when the pull request leaves it alone), from its
    `openroadmaps.inventory` entry and `on_main`, the folders holding a README.md on main
    (`openroadmaps.readme_folders`).

    A roadmap folder is a folder under `active_dir`, at any depth, named like a roadmap in every
    component of its path (`NAME_RE`: `references/` is not one, and no folder below a directory named
    otherwise is: a pull request chooses its paths, and a folder's path goes into job names, briefs and
    command lines), that holds a README.md at the head: one the pull request adds or
    changes, or one on main it does not remove (a README the pull request leaves alone is at its head
    as at its merge base). A folder with a roadmap folder below it is a family's index
    (`RepresentationTheory/`), not a roadmap. Each changed file belongs to the nearest roadmap folder
    above it; a file under `completed_dir` or outside `active_dir`, in an index, or in no roadmap
    folder belongs to none. A folder counts when its README.md or a `*.lean` file in it changes, but
    not when every such change is a removal: a roadmap archived or deleted (the listing does not name
    the old path of a renamed file, so a README moved away still reads as on main)."""
    active, completed = active_dir.strip("/") + "/", completed_dir.strip("/") + "/"
    changes: dict[str, str] = {}
    for f in entry.get("files") or []:
        if f.get("previous"):
            changes.setdefault(f["previous"], "removed")
        changes[f.get("path", "")] = f.get("change") or "modified"
    changes = {path: c for path, c in changes.items() if path.startswith(active) and not path.startswith(completed)}
    readmes = set(on_main)
    for path, change in changes.items():
        if path.endswith("/README.md"):
            folder = path[len(active):-len("/README.md")]
            (readmes.discard if change == "removed" else readmes.add)(folder)
    roadmaps = {d for d in readmes if d and all(re.fullmatch(board.NAME_RE, part) for part in d.split("/"))}
    # a roadmap with sub-roadmaps below it is a family index (its README is a table of contents, not reviewed)
    # unless the configuration names it as a roadmap in its own right (`prreview.parent_roadmaps`)
    index = {d for d in roadmaps if any(other.startswith(d + "/") for other in roadmaps)} - set(parents)
    touched: dict[str, list[tuple[str, str]]] = {}
    for path, change in changes.items():
        parts = path[len(active):].split("/")[:-1]
        while parts and "/".join(parts) not in roadmaps:
            parts.pop()
        folder = "/".join(parts)
        if folder and folder not in index:
            touched.setdefault(folder, []).append((path[len(active):], change))
    out = {}
    for folder, items in sorted(touched.items()):
        reviewed = [c for path, c in items if path == f"{folder}/README.md" or path.endswith(".lean")]
        if any(c != "removed" for c in reviewed):
            out[folder] = changes.get(f"{active}{folder}/README.md", "")
    return out


def review_plan(entry: dict, cfg, on_main: set[str]) -> tuple[dict[str, str], str]:
    """(the roadmap folders of a pull request to review, as `review_folders` gives them; '' or why
    none is). A pull request that adds or edits no roadmap folder has none, and no reason (a progress
    report, a change under `completed_dir`). A chore has none: a pull request titled as one
    (`CHORE_TITLE`), or one that edits more than `[prreview] max_folders` roadmap folders, unless it
    adds the README.md of every one of them (a bundle of new roadmaps)."""
    folders = review_folders(entry, cfg.roadmap.active_dir, cfg.roadmap.completed_dir, on_main,
                             set(cfg.prreview.parent_roadmaps))
    if not folders:
        return {}, ""
    if CHORE_TITLE.match(entry.get("title") or ""):
        return {}, "chore by its title"
    if len(folders) > cfg.prreview.max_folders and any(c != "added" for c in folders.values()):
        return {}, f"chore: {len(folders)} roadmap folders"
    return folders, ""


def tags_only_folders(ctx, repo: str, listed: list[dict], plans: dict[int, tuple[dict[str, str], str]],
                      batch: int, skip=frozenset()) -> dict[int, set[str]]:
    """Pull request -> its planned roadmap folders whose whole change against the merge base is in the
    section tags of their README.md (`sectiontags.tags_only`: anchors added, or moved with their units,
    none removed, nothing else of the README changed), every other file of the folder the same.

    Only a pull request every changed file of which lies inside a roadmap folder of its plan can have
    one (`review_plan`; a chore's plan is left alone): what else a pull request changes (a family's
    index, a file under the completed directory, a repository file, a folder's `metadata.toml` outside
    the plan) is read by the reviews of its folders, so none of them is exempted then. The pull
    request's own fingerprint-change record, which it adds (`own_record_listed`; against the merge base, as
    the inventory lists, and shown absent from the base branch and regular, `regular_records`), is not such a
    file:
    of a folder changed in its section tags alone it can classify only what those anchors changed,
    and the content repository's check reads it against the change. A candidate is a
    folder whose one listed change is its README.md, modified, and whose README at the head carries a
    tag: one GraphQL read of those READMEs (`prbatch.blob_texts`, kept in the object cache by commit),
    then, for those with a tag, the merge base (`prbatch.merge_bases`, one REST comparison per head,
    cached) and the folder at both commits (`LayoutCheck`, kind "tags"). The rule fails towards
    reviewing: a folder any of these reads did not answer for is not tags-only, and is planned as before.
    `skip`: (pull request, folder) pairs that are not asked about (a review round of the present head names
    the folder: its verdict counts, whatever the change), and for which nothing is read."""
    active = ctx.cfg.roadmap.active_dir.strip("/")
    heads = {int(e["pr"]): str(e.get("head") or "") for e in listed}
    def record(f: dict) -> bool:
        return own_record_listed(str(f.get("path") or ""), str(f.get("change") or ""), str(f.get("previous") or ""))

    def inside(entry: dict, files: list[dict]) -> bool:
        prefixes = [f"{active}/{folder}/" for folder in plans.get(int(entry["pr"]), ({}, ""))[0]]
        paths = [str(x) for f in files for x in (f.get("path"), f.get("previous")) if x]
        return bool(paths) and all(any(path.startswith(prefix) for prefix in prefixes) for path in paths)
    # (a record's mode is read only for a pull request whose every other file lies in its planned folders)
    asked = [(heads[int(e["pr"])], str(f.get("path") or "")) for e in listed
             if heads[int(e["pr"])] and plans.get(int(e["pr"]), ({}, ""))[0] and not plans[int(e["pr"])][1]
             and inside(e, [f for f in e.get("files") or [] if not record(f)])
             for f in e.get("files") or [] if record(f)]
    regular = regular_records(ctx, repo, asked, batch, bases=(ctx.cfg.project.branch,)) if asked else set()
    candidates: dict[int, list[str]] = {}
    for entry in listed:
        number = int(entry["pr"])
        folders, why = plans.get(number, ({}, ""))
        if why or not folders or not heads[number]:
            continue
        prefixes = [f"{active}/{folder}/" for folder in folders]
        files = [f for f in entry.get("files") or [] if not (record(f)
                                                             and (heads[number], str(f.get("path") or "")) in regular)]
        if not inside(entry, files):
            continue                     # it changes something outside its planned folders
        for folder, prefix in zip(folders, prefixes):
            mine = [f for f in entry.get("files") or [] if str(f.get("path", "")).startswith(prefix)
                    or str(f.get("previous") or "").startswith(prefix)]
            listed_change = [(f.get("path"), f.get("change"), f.get("previous")) for f in mine]
            if listed_change == [(f"{prefix}README.md", "modified", None)] and (number, folder) not in skip:
                candidates.setdefault(number, []).append(folder)
    if not candidates:
        return {}
    path_of = {folder: f"{active}/{folder}" for fs in candidates.values() for folder in fs}
    texts = prbatch.blob_texts(ctx.gh, repo, [(heads[n], f"{path_of[f]}/README.md") for n, fs in candidates.items()
                                              for f in fs], batch)
    tagged = {n: [f for f in fs if sectiontags.has_tags(texts.get((heads[n], f"{path_of[f]}/README.md")) or "")]
              for n, fs in candidates.items()}
    tagged = {n: fs for n, fs in tagged.items() if fs}
    if not tagged:
        return {}
    bases = prbatch.merge_bases(ctx.gh, repo, ctx.cfg.project.branch, [heads[n] for n in tagged])
    check = LayoutCheck(ctx.gh, repo, batch, tags=True)
    pairs = {n: [(bases[heads[n]], heads[n], path_of[f]) for f in fs] for n, fs in tagged.items() if heads[n] in bases}
    found = check.same([pair for ps in pairs.values() for pair in ps])
    out = {}
    for n, ps in pairs.items():
        only = {f for f, pair in zip(tagged[n], ps, strict=True)
                if found.get(pair) and check.kinds.get(pair) == "tags"}
        if only:
            out[n] = only
    return out


AGGREGATE_MARK = "tauceti-roadmap-aggregate"
AGGREGATE_RE = re.compile(r"<!--\s*" + AGGREGATE_MARK + r"\b(.*?)-->", re.DOTALL)


def aggregate_note(head: str, trees: dict[str, str]) -> str:
    """The housekeeping note on an aggregate pull request the label rule accepts at `head`, with its
    record: the git object id of each roadmap folder there (`aggregate_recorded`). The record keeps the
    acceptance for those files once the members are gone: a folder no other open pull request carries
    counts as accepted while it holds the files a record names (`aggregate_state`). The note opens with
    a housekeeping prefix and says that no further change is needed, so that no reading of the timeline
    takes it for a review (`replies.is_review`), whoever posts it."""
    count = f"each of the {len(trees)} roadmap folders" if len(trees) != 1 else "the roadmap folder"
    data = {"head": head, "trees": dict(sorted(trees.items()))}
    return (f"Housekeeping at `{head[:7]}`: {count} this pull request adds holds the files of a pull request of "
            "its own that the AI review accepts. The record below keeps that acceptance for these files: a folder "
            "that still holds them stays covered when its own pull request is closed, and a folder that changes "
            "after that is covered again only through a pull request of its own. No further change is needed "
            "and no review is filed here.\n\n"
            f"<!-- {AGGREGATE_MARK} {json.dumps(data, sort_keys=True)} -->\n")


def aggregate_recorded(events, trusted: set[str]) -> dict[str, set[str]]:
    """folder -> the git object ids that the records on an aggregate pull request name for it
    (`aggregate_note`), read from the comments (`events`) of the logins in `trusted` (lower case): a
    record written by anyone else counts for nothing."""
    out: dict[str, set[str]] = {}
    for event in events or []:
        if str(event.user or "").lower() not in trusted:
            continue
        for raw in AGGREGATE_RE.findall(event.body or ""):
            try:
                data = json.loads(raw.strip())
            except ValueError:
                continue
            trees = data.get("trees") if isinstance(data, dict) else None
            for folder, oid in (trees.items() if isinstance(trees, dict) else ()):
                if isinstance(oid, str) and oid:
                    out.setdefault(str(folder), set()).add(oid)
    return out


def aggregate_state(head: str, folders, path_of: dict[str, str], members: dict[str, list[tuple[int, str]]],
                    ids: dict[tuple[str, str], str | None], settled: set[int],
                    undecided: set[int], recorded: dict[str, set[str]] | None = None,
                    unreviewed: dict[int, set[str]] | None = None,
                    held: set[int] = frozenset()) -> tuple[bool | None, str]:
    """What its members say of an aggregate pull request (`[prreview] aggregate_prs`) at `head`:
    (True, how many folders) when every roadmap folder in `folders` holds there the files a settled
    member holds at its own head; (False, why) when a folder does not; (None, why) when that cannot be
    told this run. `members`: folder -> the (number, head) of the other open pull requests that add or
    edit it; `ids`: (commit, path) -> the git object id of the folder there (`prbatch.tree_ids`: None
    for a folder that is not there, no entry for one GitHub did not answer for); `settled`: the
    members the AI review accepts at their current heads and that carry the label after this run;
    `undecided`: the members whose label this run leaves as it is (a review of the head is being
    finished, or GitHub did not answer; with `[prreview] label_waits_for_checks` a member whose label waits
    is `held` instead, a review of its head being finished or not). A folder whose files a member holds
    only at a head that is not accepted counts against the aggregate; one whose member is undecided, or
    was not read, is not told. `held`: the members whose label waits for their review rounds (`[prreview]
    label_waits_for_checks`: a round under way, a check of the text due), whatever those rounds are doing: a
    folder whose files such a member holds counts against the aggregate, which says so.
    `recorded`: folder -> the object ids the aggregate's own records name (`aggregate_recorded`):
    a folder that no other open pull request carries is accepted while it holds recorded files (its
    member was accepted with them, and is closed since); while a member is open, the member decides.
    `unreviewed`: member -> its folders that left its plan as changed in their section tags only
    (`tags_only_folders`) and that no accepting review of the member stands behind: a settled member does
    not settle those, so that the aggregate gets nothing from the exemption it would not have without it.
    The folders are compared by git tree id: a folder whose files differ from a member's in their section
    tags alone differs from it."""
    waiting, unknown, kept = [], [], 0
    for folder in sorted(folders):
        path = path_of[folder]
        if (head, path) not in ids:
            unknown.append(folder)
            continue
        mine = ids[(head, path)]
        same, unread = [], False
        for number, their_head in members.get(folder, []):
            if (their_head, path) not in ids:
                unread = True
            elif mine is not None and ids[(their_head, path)] == mine:
                same.append(number)
        if any(n in settled and folder not in (unreviewed or {}).get(n, ()) for n in same):
            continue
        if unread or any(n in undecided for n in same):
            unknown.append(folder)
        elif any(n in held for n in same):
            waiting.append(f"{folder}: #{next(n for n in same if n in held)} holds these files and waits for its "
                           "reviews to come")
        elif same:
            waiting.append(f"{folder}: #{same[0]} holds these files and is not accepted")
        elif members.get(folder):
            numbers = ", ".join(f"#{n}" for n, _h in members[folder])
            waiting.append(f"{folder}: differs from {numbers}")
        elif mine is not None and mine in (recorded or {}).get(folder, ()):
            kept += 1
        elif (recorded or {}).get(folder):
            waiting.append(f"{folder}: changed since its acceptance was recorded, and no other open pull request carries it")
        else:
            waiting.append(f"{folder}: no other open pull request carries it")
    if waiting:
        more = f" (and {len(waiting) - 1} more)" if len(waiting) > 1 else ""
        return False, waiting[0] + more
    if unknown:
        return None, f"{len(unknown)} of {len(list(folders))} roadmap folders could not be compared with their members"
    total = len(list(folders))
    if kept:
        return True, (f"all {total} roadmap folders hold accepted files ({kept} by the record of an earlier "
                      "acceptance, their own pull requests being closed)")
    return True, f"all {total} roadmap folders hold the files of accepted members"


def author_reviewed(p, author: str) -> bool:
    """Whether `[prreview] authors` and `skip_authors` let a pull request by `author` be reviewed."""
    who = (author or "").lower()
    if p.authors and who not in {a.lower() for a in p.authors}:
        return False
    return who not in {a.lower() for a in p.skip_authors}


def prreview_verdicts(ctx, name: str, jobs: list[Job] | None = None, head: str = "",
                      texts: dict[str, str | None] | None = None) -> dict[str, dict]:
    """The verdicts of the roadmap's merged pull-request reviews, read from the board's main: job id
    -> its `review` object ({status, head, pr, ...}). Only the done PRREVIEW jobs of `name` (among
    `jobs`, else the board's) are read, and with `head` only those that reviewed it: one read each,
    unless `texts` (path -> text, None for a file that is not there: `prbatch.verdict_texts`) has it.
    A verdict that is not there counts as none; a read GitHub did not answer raises (a label is never
    taken off for a blip)."""
    jobs = ctx.board.kind_jobs("prreview") if jobs is None else jobs
    repo, out = ctx.cfg.repositories.packages_repo(), {}
    for job in jobs:
        if job.kind != "prreview" or job.name != name or job.state != "done" or board.SUPERSEDED_LABEL in job.labels:
            continue
        if head and job.inputs.get("head") != head:
            continue
        path = board.prreview_verdict_path(ctx.cfg.board.packages_dir, job)
        try:
            if texts is not None and path in texts:
                if texts[path] is None:
                    continue
                data = json.loads(texts[path])
            else:
                data = json.loads(ctx.gh.raw_file(repo, path))
        except GHError as exc:
            if transient(exc):
                raise
            continue
        except ValueError:
            continue
        review = data.get("review") if isinstance(data, dict) else None
        if isinstance(review, dict):
            out[job.id] = pass_verdict(review) if job.inputs.get("pre") else review
    return out


PASSED = "passed"         # the status of a pass before the final review that asked for nothing


def pass_verdict(review: dict) -> dict:
    """The verdict of a pass before the final review (`[prreview] pre_passes`; its job says `pre`), as
    the label rule reads it: it never accepts (`accepted` reads `passed`) and never settles its folder
    (the record of a P3-only repair, `carried`, is left out), so every rule that carries, settles or
    labels on a verdict leaves the head to the final review. `pre` marks it."""
    out = {k: v for k, v in review.items() if k != "carried"}
    out["pre"] = True
    if out.get("status") == "accepted":
        out["status"] = PASSED
    return out


def review_stage(p, ours: list[Job], pooled: bool) -> str:
    """`pre` or `final`: what the next round of one roadmap folder of a pull request is (`ours`: the
    folder's PRREVIEW jobs of that pull request). A pass before the final review while `[prreview]
    pre_passes` allows one: the pool repairs the pull request (`pooled`: a pass ends with its repair,
    and another author would answer two reviewers in turn), no review model has reviewed the folder
    (every round so far was a pass), and fewer than `pre_passes` passes were filed. Else the final
    review, and every round after it."""
    if p.pre_passes <= 0 or not p.pre_model or not pooled:
        return "final"
    counted = [j for j in ours if board.SUPERSEDED_LABEL not in j.labels]
    if any(not j.inputs.get("pre") for j in counted):
        return "final"
    return "pre" if len(counted) < p.pre_passes else "final"


def previous_review(jobs: list[Job]) -> Job | None:
    """The review a new round of one roadmap folder of a pull request follows, among `jobs` (that
    folder's earlier reviews of that pull request): the latest done one (a superseded job reviewed
    nothing), else the latest submitted one; None when there is neither, or when it names no head."""
    done = [j for j in jobs if j.state == "done" and board.SUPERSEDED_LABEL not in j.labels]
    found = max(done or [j for j in jobs if j.state == "submitted"],
                key=lambda j: (board.parse_job_id(j.id).round, j.number or 0), default=None)
    return found if found is not None and found.inputs.get("head") else None


def rereview_inputs(jobs: list[Job]) -> dict:
    """The inputs that make a new review round a re-review of a repaired head: `previous_head` and
    `previous_job` from `previous_review`, and `rereview` (False for a first review)."""
    before = previous_review(jobs)
    if before is None:
        return {"rereview": False}
    return {"previous_head": str(before.inputs["head"]), "previous_job": before.id, "rereview": True}


def dispute_pending(jobs: list[Job], comments: list[dict], head: str, verdict: dict | None) -> bool:
    """Whether the reviews of `head` among `jobs` (one folder's, all finished) ended in a dispute that
    no round has re-examined: the latest verdict of `head` does not accept, and a reply on the pull
    request records `head` itself as the head it answered at (`replies.answered_record`), so nothing
    was pushed in answer. A head moved by its repair is re-reviewed by the ordinary filing."""
    if not jobs or any(j.under_way(OPEN_ROUND) for j in jobs):
        return False
    if not verdict or verdict.get("status") == "accepted":
        return False
    return bool(head_worker(comments, head))


def text_pending(jobs: list[Job], comments: list[dict], head: str, verdict: dict | None) -> bool:
    """Whether the reviews of `head` among `jobs` (one folder's, all finished) were last answered by a
    rewrite of the pull request's title or description that no round has read: the latest verdict of
    `head` does not accept, and the latest reply recording `head` as the head it answered at that
    answers the latest of those reviews records that it rewrote the text (`text`,
    `replies.answered_marker`). Replies to another folder's reviews of the same head are passed over:
    each folder's review is answered on its own. The head did not move, so nothing else tells the
    intake that what the review read has changed."""
    if not dispute_pending(jobs, comments, head, verdict):
        return False
    last = max(jobs, key=lambda j: (board.parse_job_id(j.id).round, j.number or 0))
    for c in reversed(comments):
        record = replies.answered_record(c.get("body") or "")
        if record and record.get("head") == head and record.get("worker") and record.get("job") == last.id:
            return bool(record.get("text"))
    return False


TEXT_ROUNDS = 3     # the rounds one unmoved head gets for a rewritten title or description (since its last check)


def text_moved(jobs: list[Job], verdict: dict | None, got: dict | None) -> str:
    """The digest of a pull request's title and description (`got`, `summary.text_digest`) when it is not
    the text the latest review of the head among `jobs` (one folder's rounds of the head, all finished)
    read and that review does not accept; '' otherwise: no round, an accepting or missing verdict, a
    verdict of an older build that records no digest, a text that could not be read (`got` is None), or
    the same text. Nothing but the digest is asked for: a reply by an author outside the worker pool
    carries no answered record, and such an author answers a review of the text by correcting the
    description. 2026-11-17: two pull requests whose check of the text had asked for a correction had
    it made by their authors the next day and stayed unapproved, the correction unread, because the
    head had not moved and no record said that the text had."""
    if not jobs or got is None or not verdict or verdict.get("status") == "accepted":
        return ""
    read = str(verdict.get("text") or "")
    digest = summary.text_digest(got.get("title") or "", got.get("body") or "")
    return digest if read and digest != read else ""


def at_rest(out: list[str], number: int, folder: str, head: str, jobs: list[Job], verdict: dict | None) -> None:
    """Report a head no further round is due at whose latest review does not accept it: reviewed, answered
    without a push, reviewed again (and its text once more), it is settled for the intake and stays
    unapproved until a push moves it or an operator files a round. 2026-11-16: a pull request sat a week in
    this state with nothing in any report (seventeen others waited on it)."""
    if verdict and verdict.get("status") != "accepted":
        out.append(f"#{number}: no round is due at {head[:7]} ({folder} was reviewed there {len(jobs)} times and "
                   "the last review does not accept it): it waits for a push or an operator's round")


def head_worker(comments: list[dict], head: str) -> str:
    """The worker whose reply on a pull request records `head` as the head it answered at (its
    answered record, `replies.answered_record`: a gate round's, or a review's repair), the latest such
    reply's; '' when none does."""
    for c in reversed(comments):
        record = replies.answered_record(c.get("body") or "")
        if record and record.get("head") == head and record.get("worker"):
            return str(record["worker"])
    return ""


def supersede(ctx, job: Job, note: str, expect: str = "available",
              closing: str = "This review is no longer needed", by: str = "the board") -> bool:
    """Close a job nobody has taken (still in state `expect`) as done, its issue labelled `superseded`
    with `note` and `closing`, signed `by` (a worker closing its own claimed job that has nothing left to
    do: `worker.close_moot`): it stays a job of the board (its round and head count), and is never
    taken. False when a worker took it meanwhile (it is left to finish). The label goes on in the same
    write as `state:done`, so a job whose issue could not be closed after it is known by them
    (`sync_pr_reviews` closes such a review round on a later pass, `settle_operator_rounds` such a gate
    round)."""
    if not ctx.board.set_state(job, "done", expect=expect, labels=(board.SUPERSEDED_LABEL,)):
        return False
    ctx.board.close(job, f"{note}. {closing}; closed by {by}.", board.SUPERSEDED_LABEL)
    return True


def carried_from(comments: list[dict], head: str) -> str:
    """The head whose acceptance the latest carried record for `head` on a pull request claims
    (`replies.carried_record`); '' when none does."""
    for c in reversed(comments or []):
        record = replies.carried_record(c.get("body") or "")
        if record and record.get("head") == head and record.get("from"):
            return str(record["from"])
    return ""


def own_record_listed(path: str, change: str, previous: str = "") -> bool:
    """Whether a file GitHub lists as changed (`path`, how: `change`, the REST listing's `status` or the
    inventory's `change`, and the old path of a rename, `previous`) may be the pull request's own
    fingerprint-change record: one listed as added at a record file's place (`fprecords.record_path`), not
    by a rename or a copy. That is not enough: GitHub's listing says how the file changed between two
    commits, not what the base branch has, and a record file the base has, brought in by a merge of the
    base branch and edited in the same span, is listed as added too. So the callers take it as the own
    record only on positive evidence that the base branch and the merge base lack it, and that it is a
    regular file (`regular_records`). An edit, a removal or a rename of a record file is listed as such,
    and counts outside the roadmaps."""
    from . import fprecords         # here: fprecords imports relayout, which imports this module
    return change == "added" and not previous and fprecords.record_path(path)


def regular_records(ctx, repo: str, wanted: list[tuple[str, str]], batch: int = 15,
                    bases: tuple[str, ...] = ()) -> set[tuple[str, str]]:
    """The (commit, path) pairs of `wanted` that git holds at that commit as a regular file (mode 100644 or
    100755: not a link, not a submodule) and that each revision of `bases` (a branch name or a commit) is
    shown to lack: its folder listed there with no entry of that name (`prbatch.absent_entries`). All read
    from the folders' entries in one go (`prbatch.folder_entries`). GitHub's listings of changed files give
    no mode and say nothing of what a base has: a record file is the pull request's own only on this
    positive evidence, and a pair GitHub did not answer for, at the commit or at a base, is none."""
    from . import fprecords         # here: fprecords imports relayout, which imports this module
    wanted = list(dict.fromkeys(wanted))
    asked = [*wanted, *((rev, path) for _sha, path in wanted for rev in bases)]
    found = prbatch.folder_entries(ctx.gh, repo, {(rev, path.rpartition("/")[0]) for rev, path in asked}, batch)
    modes = prbatch.entry_modes(ctx.gh, repo, wanted, batch, found=found)
    lacking = prbatch.absent_entries(ctx.gh, repo, [(rev, path) for _sha, path in wanted for rev in bases], batch,
                                     found=found)
    return {(sha, path) for (sha, path), mode in modes.items()
            if mode in fprecords.REGULAR and all((rev, path) in lacking for rev in bases)}


def pull_base(ctx, repo: str, number: int) -> str:
    """The branch pull request #number merges into (`pulls/N`, `base.ref`); '' when it cannot be read."""
    try:
        data = ctx.gh.api(f"repos/{repo}/pulls/{int(number)}") if number else None
    except GHError:
        return ""
    ref = ((data or {}).get("base") or {}).get("ref") if isinstance(data, dict) else ""
    return ref if isinstance(ref, str) else ""


COMPARE_FILES = 300            # files GitHub's comparison of two commits lists at most


def folder_change_lines(ctx, repo: str, old: str, new: str, folders, active_dir: str, number: int = 0) -> int | None:
    """Insertions plus deletions between `old` and `new` inside the roadmap folders `folders` (names
    under `active_dir`); None when the comparison cannot be read, lists as many files as GitHub lists at
    most (what lies past them is not known), or a file outside them changed, under its path or the old
    path of a rename (then nothing is carried). The pull request's own fingerprint-change record is no
    such file, and its lines do not count: a file listed as added between the two at a record's place
    (`own_record_listed`), a regular file at `new`, that the branch pull request #`number` merges into,
    the merge base of `new` with it and the project branch (`[project] branch`: a pull request stacked on
    another branch merges into a base that may lack a record main has) are all shown to lack
    (`regular_records`). The comparison alone cannot tell it from a record file a base has, merged into
    the branch and edited in the same span; without that evidence (an unknown pull request or project
    branch, a read that fails) it is a change outside."""
    try:
        compared = ctx.gh.api(f"repos/{repo}/compare/{old}...{new}") or {}
    except GHError:
        return None
    files = compared.get("files") or []
    if len(files) >= COMPARE_FILES:
        return None
    prefixes = [f"{active_dir.strip('/')}/{str(name).strip('/')}/" for name in folders]
    records = [str(f.get("filename") or "") for f in files if own_record_listed(
        str(f.get("filename") or ""), str(f.get("status") or ""), str(f.get("previous_filename") or ""))]
    regular: set[str] = set()
    project = getattr(getattr(getattr(ctx, "cfg", None), "project", None), "branch", "")
    if records and project and (base := pull_base(ctx, repo, number)):
        merge_base = prbatch.merge_bases(ctx.gh, repo, base, [new]).get(new, "")
        if merge_base:          # (the project branch too: a stacked pull request's base may lack a record main has)
            bases = tuple(dict.fromkeys((base, merge_base, project)))
            regular = {path for _sha, path in regular_records(ctx, repo, [(new, p) for p in records], bases=bases)}
    total = 0
    for f in files:
        path, before = str(f.get("filename") or ""), str(f.get("previous_filename") or "")
        if not any(path.startswith(prefix) for prefix in prefixes) or (
                before and not any(before.startswith(prefix) for prefix in prefixes)):
            if path in regular and own_record_listed(path, str(f.get("status") or ""), before):
                continue
            return None
        total += int(f.get("additions") or 0) + int(f.get("deletions") or 0)
    return total


CARRIED_MOVES = 4             # heads that only moved a chain of carried records may pass through (`carried_acceptance`)


def carried_acceptance(ctx, repo: str, number: int, head: str, folders, jobs: list[Job], texts, p,
                       threads: dict, batch: int, moves: int = 0) -> tuple[str, int]:
    """(the accepted head whose acceptance carries to `head`, the lines of repairs between them), or
    ('', 0): a chain of carried records leads from `head` back to a head an AI review of every folder
    accepted, and the folders changed by at most `[prreview] small_change_lines` lines in all.
    A head that P3-only repairs settled (`[prreview] carry_minor`) is an accepted head here as it is for
    a head that only moved, and the lines of those repairs count (`settled_lines`).
    The chain may pass through a head that only moved (`[prreview] carry_unchanged`): a record whose
    `from` is a merge of the base branch into an accepted head, or a rebase of it, holds as one from
    the accepted head would, and its lines are those from the moved head on (the base branch's files
    are none of the repair's); what earlier records carried into the head it moved from counts too.
    `moves`: the moved heads passed through so far, at most `CARRIED_MOVES`. Nothing is carried past
    a review of `head` itself that does not accept (`refused_at`): a later review, such as a check of
    the text that asked for changes, stands even when its worker could not take the label off."""
    if refused_at(ctx, folders, jobs, head, texts):
        return "", 0
    if number not in threads:
        try:
            threads[number] = prbatch.PullReader(ctx.gh, repo, [number], batch).comments(number)
        except GHError:
            threads[number] = None
    comments, seen, at = threads.get(number) or [], set(), head
    while True:
        source = carried_from(comments, at)
        if not source or source == at or source in seen:
            return "", 0
        seen.add(source)
        accepted, before = source, 0
        if not folders_accepted(ctx, folders, jobs, source, texts)[0]:
            settled = settled_lines(ctx, folders, jobs, source, p, texts)
            if settled is not None:
                before = settled
            else:
                accepted, before = moved_acceptance(ctx, repo, number, source, folders, jobs, texts, p, threads,
                                                    batch, moves)
        if accepted:
            lines = folder_change_lines(ctx, repo, source, head, folders, ctx.cfg.roadmap.active_dir, number)
            if lines is None or lines + before > p.small_change_lines:
                return "", 0
            return accepted, lines + before
        at = source


def moved_acceptance(ctx, repo: str, number: int, head: str, folders, jobs: list[Job], texts, p,
                     threads: dict, batch: int, moves: int) -> tuple[str, int]:
    """(the accepted head `head` only moved from, the lines of carried repairs that head rests on), or
    ('', 0): the roadmap folders at `head` are those of an earlier head whose acceptance stands
    (`unchanged_acceptance`). The earlier head may itself rest on carried records; their lines are
    returned, so that a chain is held to `[prreview] small_change_lines` in all."""
    if not p.carry_unchanged or moves >= CARRIED_MOVES:
        return "", 0
    earlier, _known = unchanged_acceptance(ctx, repo, number, head, folders, jobs, texts, p, threads, batch, True,
                                           moves + 1)
    if not earlier:
        return "", 0
    if folders_accepted(ctx, folders, jobs, earlier, texts)[0]:
        return earlier, 0
    source, lines = carried_acceptance(ctx, repo, number, earlier, folders, jobs, texts, p, threads, batch, moves + 1)
    return (source, lines) if source else (earlier, settled_lines(ctx, folders, jobs, earlier, p, texts) or 0)


def settled_lines(ctx, folders, jobs: list[Job], head: str, p, texts) -> int | None:
    """With `[prreview] carry_minor`: the lines of the P3-only repairs that the folders' latest reviews
    ended with, when those reviews settle every roadmap folder at `head` (`settled_folders`); None when
    they do not, or without the setting. A review that accepted its folder at `head` adds none."""
    if not p.carry_minor or not folders:
        return None
    if not set(folders) <= settled_folders(ctx, folders, jobs, head, p.small_change_lines, texts):
        return None
    total = 0
    for folder in folders:
        done = [j for j in jobs if board.prreview_folder(j) == folder and j.state == "done"
                and board.SUPERSEDED_LABEL not in j.labels and j.inputs.get("head")]
        if not done:
            return None
        job = max(done, key=round_key)
        record = carried_record(prreview_verdicts(ctx, job.name, [job], "", texts).get(job.id), p.small_change_lines)
        if record:
            total += int(record["lines"])
    return total


def chore_accepted(ctx, repo: str, number: int, head: str, why: str, p, threads: dict,
                   batch: int) -> tuple[bool, str]:
    """(whether a chore review accepts `head`, '' or why not): the latest comment on the pull request
    whose chore record (`replies.chore_record`) names `head`, by a pool member, a review identity
    (`[roadmap] review_bot_logins`) or a `[review] comment_reviewers` login, with status `accepted`. A
    chore gets no folder review (`why` says so); its AI review is of the whole change and is posted by the
    operator who ran it."""
    if number not in threads:
        try:
            threads[number] = prbatch.PullReader(ctx.gh, repo, [number], batch).comments(number)
        except GHError:
            threads[number] = None
    trusted = {str(x).lower() for x in list(ctx.cfg.roadmap.pool) + list(ctx.cfg.review.comment_reviewers)}
    trusted |= review_identities(ctx.cfg)
    for c in reversed(threads.get(number) or []):
        record = replies.chore_record(c.get("body") or "")
        if not record or record.get("head") != head:
            continue
        who = str(((c.get("user") or {}).get("login")) or "").lower()
        if who not in trusted:
            continue
        if record.get("status") == "accepted":
            return True, ""
        return False, f"the chore review of {head[:7]} does not accept it"
    return False, f"not reviewed: {why}; no chore review of {head[:7]}"


def finished_reviews(jobs: list[Job], head: str) -> list[Job]:
    """The done reviews of `head` among `jobs` (a superseded job reviewed nothing)."""
    return [j for j in jobs
            if j.state == "done" and j.inputs.get("head") == head and board.SUPERSEDED_LABEL not in j.labels]


def latest_verdict(ctx, jobs: list[Job], head: str, texts: dict[str, str | None] | None = None) -> dict | None:
    """The verdict of the latest finished review of `head` among `jobs` (one roadmap folder's reviews
    of a pull request), read from the board's main newest round first (`texts`: those already read),
    one read each until one is there; None when none is."""
    return latest_reviewed(ctx, jobs, head, texts)[1]


def latest_reviewed(ctx, jobs: list[Job], head: str,
                    texts: dict[str, str | None] | None = None) -> tuple[Job | None, dict | None]:
    """(the latest finished review of `head` among `jobs` whose verdict is on the board, that verdict),
    as `latest_verdict` finds it; (None, None) when there is none."""
    done = finished_reviews(jobs, head)
    for job in sorted(done, key=lambda j: board.parse_job_id(j.id).round, reverse=True):
        found = prreview_verdicts(ctx, job.name, [job], head, texts)
        if job.id in found:
            return job, found[job.id]
    return None, None


def refused_at(ctx, folders, jobs: list[Job], head: str, texts) -> bool:
    """Whether a folder's latest finished review of `head` itself does not accept: then no acceptance of
    an earlier head is carried to `head` (`carried_acceptance`, `unchanged_acceptance`). A check of the
    text that asked for changes is such a review."""
    for folder in folders:
        here = [j for j in finished_reviews(jobs, head) if board.prreview_folder(j) == folder]
        if here:
            verdict = latest_verdict(ctx, here, head, texts)
            if not verdict or verdict.get("status") != "accepted":
                return True
    return False


def folders_accepted(ctx, folders, jobs: list[Job], head: str,
                     texts: dict[str, str | None] | None = None) -> tuple[bool, str]:
    """(whether an AI review of `head` accepts every roadmap folder of a pull request, '' or why not).
    `jobs`: the pull request's PRREVIEW jobs. Verdicts are read only once every folder has a finished
    review of `head`, the most recent first, and no further than the first that does not accept."""
    if not folders:
        return False, "no roadmap folder to review"
    finished = {f: [j for j in jobs if board.prreview_folder(j) == f and j.inputs.get("head") == head
                    and j.state == "done" and board.SUPERSEDED_LABEL not in j.labels] for f in folders}
    missing = [f for f in folders if not finished[f]]
    if len(missing) == len(finished):
        if not jobs:
            return False, "no AI review accepted it"
        return False, ("head moved" if all(j.inputs.get("head") != head for j in jobs)
                       else f"no AI review of {head[:7]} has finished")
    if missing:
        return False, f"{len(missing)} of {len(finished)} roadmap folders not reviewed at {head[:7]}"
    for folder in sorted(finished, key=lambda f: max(j.number for j in finished[f]), reverse=True):
        verdict = latest_verdict(ctx, finished[folder], head, texts)
        if not verdict or verdict.get("status") != "accepted" or verdict.get("head") != head:
            which = f" ({folder})" if len(finished) > 1 else ""
            return False, f"the AI review of {head[:7]} does not accept it{which}"
    return True, ""


def carried_record(verdict: dict | None, small: int) -> dict | None:
    """The record a review's verdict carries when the review ended with its repair (`[prreview]
    carry_minor`; the lane's `carry_record`), or None: the verdict asks for changes (every finding P3,
    in the reviews before 2026-11-18), or accepts and applied its small corrections (`corrections`),
    names the head it reviewed as the record's `from`, and the repair changed at most `small` lines of
    the folder."""
    record = (verdict or {}).get("carried")
    status = (verdict or {}).get("status")
    if not isinstance(record, dict) or not (status == "needs_changes"
                                            or status == "accepted" and record.get("corrections")):
        return None
    lines = record.get("lines")
    if not record.get("head") or not isinstance(record.get("head"), str) or record.get("from") != verdict.get("head"):
        return None
    if isinstance(lines, bool) or not isinstance(lines, int) or not 0 <= lines <= small:
        return None
    return record


def settle_points(ctx, folders, jobs: list[Job], small: int,
                  texts: dict[str, str | None] | None = None, minor: bool = True
                  ) -> tuple[dict[str, str], list[tuple[str, str, set[str], bool]]]:
    """(folder -> the head its latest finished review settles it at, the P3-only repairs as steps
    (from, to, the folders changed, whether a file outside them changed)): a review settles its folder
    at the head it accepted, or (`minor`) at the head its repair left when every finding was P3
    (`carried_record`). One verdict is read per folder."""
    at: dict[str, str] = {}
    steps: list[tuple[str, str, set[str], bool]] = []          # (from, to, the folders changed, changed outside them)
    for folder in folders:
        done = [j for j in jobs if board.prreview_folder(j) == folder and j.state == "done"
                and board.SUPERSEDED_LABEL not in j.labels and j.inputs.get("head")]
        if not done:
            continue
        job = max(done, key=round_key)
        verdict = prreview_verdicts(ctx, job.name, [job], "", texts).get(job.id)
        if not verdict or verdict.get("head") != job.inputs.get("head"):
            continue
        if verdict.get("status") == "accepted" and not (minor and carried_record(verdict, small)):
            at[folder] = str(verdict["head"])
        elif minor and (record := carried_record(verdict, small)):
            # (P3-only findings repaired, or an acceptance whose small corrections were applied: the folder
            # is settled at the head the repair left)
            at[folder] = record["head"]
            if record["head"] != record["from"]:
                changed = record.get("folders")
                steps.append((str(record.get("onto") or record["from"]), record["head"],
                              {str(f) for f in changed} if isinstance(changed, list) else set(folders),
                              bool(record.get("outside")) or not isinstance(changed, list)))
    return at, steps


def settled_folders(ctx, folders, jobs: list[Job], head: str, small: int,
                    texts: dict[str, str | None] | None = None) -> set[str]:
    """With `[prreview] carry_minor`: the roadmap folders of a pull request (`jobs`: its PRREVIEW jobs)
    that need no review at `head`. A folder's latest finished review settles it at one head
    (`settle_points`). The folder is settled at `head` when that is this head, or when only P3-only
    repairs of the other folders lie between the two, none of which changed this folder's files or a
    file outside the pull request's roadmap folders (a merge of the base branch is such a change)."""
    at, steps = settle_points(ctx, folders, jobs, small, texts)
    out = set()
    for folder, start in at.items():
        seen, todo = {start}, [start]
        while todo and head not in seen:
            here = todo.pop()
            for source, target, changed, outside in steps:
                if source == here and target not in seen and folder not in changed and not outside:
                    seen.add(target)
                    todo.append(target)
        if head in seen:
            out.add(folder)
    return out


class LayoutCheck:
    """Whether a roadmap folder holds the same files at two commits up to the order of its README's
    top-level sections (`[prreview] carry_layout`): the folder's entries at both commits
    (`prbatch.tree_entries`) agree except `README.md`, and the two READMEs (`prbatch.blob_texts`) hold
    the same opening and the same sections, each byte for byte, in any order
    (`layout.section_permutation`). With `tags` (`[prreview] tags_only`) the READMEs may also differ in
    the anchors of their section tags alone (`sectiontags.tags_only`, kind "tags"), and are compared
    without those anchors (`sectiontags.strip_tags`): an anchor added to a unit, or moved with it, changes
    nothing a review reads, while a README at `b` that lacks a tag the one at `a` carries is a change
    (`sectiontags.keeps_tags`). Any other difference, however small, is a change. Read through GraphQL,
    each pair once per run (`same`), and only for a pair whose folder trees differ: the carried acceptance
    asks when an earlier head's acceptance or settlement would otherwise be lost, and, with `[prreview]
    tags_only`, the review plan (`tags_only_folders`) asks every run for each folder of a pull request
    whose one change is a README that carries a tag at the head (the object cache keeps the answers)."""

    def __init__(self, gh, repo: str, batch: int, tags: bool = False):
        self.gh, self.repo, self.batch, self.tags = gh, repo, batch, tags
        self.known: dict[tuple[str, str, str], bool | None] = {}
        # "tags": only anchors of section tags were added or moved; "order": only the order of the sections
        # changed (and anchors were added or moved, for the pairs in `retagged`); "overview": an overview pass
        # (`layout.rewrite_problems`: the opening rewritten as well, a guide folded into it, direction words
        # swapped in the sections that moved), which counts only with its record (`overview_recorded`).
        # "tags" and "order" need no record.
        self.kinds: dict[tuple[str, str, str], str] = {}
        self.retagged: set[tuple[str, str, str]] = set()

    def same(self, pairs) -> dict[tuple[str, str, str], bool | None]:
        """(commit a, commit b, folder path) -> whether the folder at `b` is the folder at `a` up to the
        order of its README's sections and its section tags; None when GitHub did not give what the answer
        needs."""
        todo = [x for x in dict.fromkeys(pairs) if x not in self.known]
        if todo:
            entries = prbatch.tree_entries(self.gh, self.repo, [(sha, path) for a, b, path in todo for sha in (a, b)],
                                           self.batch)
            readmes = []
            for a, b, path in todo:
                if (a, path) not in entries or (b, path) not in entries:
                    self.known[(a, b, path)] = None
                    continue
                ea, eb = entries[(a, path)] or {}, entries[(b, path)] or {}
                differ = {n for n in set(ea) | set(eb) if ea.get(n) != eb.get(n)}
                if not ea or not eb or not differ <= {"README.md"} or "README.md" not in ea or "README.md" not in eb:
                    self.known[(a, b, path)] = False
                elif not differ:
                    self.known[(a, b, path)] = True
                else:
                    readmes.append((a, b, path))
            texts = prbatch.blob_texts(self.gh, self.repo, [(sha, f"{path}/README.md") for a, b, path in readmes
                                                            for sha in (a, b)], self.batch)
            for a, b, path in readmes:
                old, new = (a, f"{path}/README.md"), (b, f"{path}/README.md")
                if old not in texts or new not in texts:
                    self.known[(a, b, path)] = None
                elif texts[old] is None or texts[new] is None:
                    self.known[(a, b, path)] = False
                elif not self.tags:                   # (section tags not understood: the texts as they are)
                    kind = ("order" if layout.section_permutation(texts[old], texts[new])
                            else "overview" if not layout.rewrite_problems(texts[old], texts[new]) else "")
                    self.known[(a, b, path)] = bool(kind)
                    if kind:
                        self.kinds[(a, b, path)] = kind
                elif not sectiontags.keeps_tags(texts[old], texts[new]):
                    self.known[(a, b, path)] = False
                elif sectiontags.tags_only(texts[old], texts[new]):
                    self.known[(a, b, path)], self.kinds[(a, b, path)] = True, "tags"
                elif layout.section_permutation(*(sectiontags.strip_tags(texts[x]) for x in (old, new))):
                    self.known[(a, b, path)], self.kinds[(a, b, path)] = True, "order"
                    if not layout.section_permutation(texts[old], texts[new]):
                        self.retagged.add((a, b, path))
                elif not layout.rewrite_problems(*(sectiontags.strip_tags(texts[x]) for x in (old, new))):
                    self.known[(a, b, path)], self.kinds[(a, b, path)] = True, "overview"
                else:
                    self.known[(a, b, path)] = False
        return {x: self.known[x] for x in pairs}

    def kind(self, pairs) -> str:
        """"overview" when one of the pairs `same` found equal is an overview pass, else "order" when one
        is a reordering, else "tags" when every one changed section tags only ("order" for none)."""
        found = {self.kinds.get(x) for x in pairs}
        return ("overview" if "overview" in found else "tags" if found == {"tags"} else "order")

    def tags_changed(self, pairs) -> bool:
        """Whether section tags changed in one of the pairs `same` found equal (kind "tags", or a reordering
        that added or moved an anchor as well)."""
        return any(x in self.retagged or self.kinds.get(x) == "tags" for x in pairs)


LAYOUT_MARK = "tauceti-roadmap-layout"
LAYOUT_RE = re.compile(r"<!--\s*" + LAYOUT_MARK + r"\b(.*?)-->", re.DOTALL)


def layout_note(source: str, head: str, folders, kind: str = "order", tags: bool = False) -> str:
    """The housekeeping note on a pull request whose head differs from an accepted head only in the
    order of its READMEs' sections (`kind` "order"; with `tags`, anchors of section tags were added or
    moved as well), by an overview pass (`kind` "overview": the opening rewritten as well, `overview`),
    or in the anchors of their section tags alone (`kind` "tags"), with its record (`layout_record`). It
    opens with a
    housekeeping prefix and says that no further change is needed, so that no reading of the timeline
    takes it for a review (`replies.is_review`), whoever posts it."""
    folders = list(folders)
    names = ", ".join(f"`{f}/`" for f in folders)
    data = {"from": source, "head": head, "folders": folders, **({"kind": kind} if kind != "order" else {})}
    rest = "s" if len(folders) != 1 else ""
    if kind == "overview":
        what = (f"the opening overview of the README was rewritten in {names} since `{source[:7]}`, and its "
                "sections were put in the new order (scope and supplier contracts at the end). The mathematics "
                "of the layers is unchanged: every other section reads as it did there, word for word, apart "
                "from direction words such as \"below\" in the sections that moved, and every other file of the "
                f"roadmap folder{rest} is unchanged")
    elif kind == "tags":
        what = (f"only the section tags of the README changed in {names} since `{source[:7]}` (anchors "
                "`<a id=\"...\"></a>` added to its units or moved with them, none removed). With those anchors "
                f"taken out the README reads as it did there, word for word, and every other file of the roadmap "
                f"folder{rest} is unchanged")
    else:
        what = (f"only the order of the README's sections changed in {names} since `{source[:7]}`. Every section "
                "reads as it did there, word for word" + (" apart from its section tags (anchors added to its units "
                                                          "or moved with them, none removed)" if tags else "")
                + f", and every other file of the roadmap folder{rest} is unchanged")
    return (f"Housekeeping at `{head[:7]}`: {what}, so the AI review's acceptance of `{source[:7]}` holds for "
            "this head: no further change is needed and no new review is filed.\n\n"
            f"<!-- {LAYOUT_MARK} {json.dumps(data, sort_keys=True)} -->\n")


def layout_trusted(cfg) -> set[str]:
    """The logins whose layout records count for an overview pass (and whose records keep an aggregate's
    acceptance, `aggregate_recorded`): the pool, the review identities the workers write under
    (`[roadmap] review_bot_logins`), the maintainers and the listed comment reviewers (lower case)."""
    return {str(x).lower() for x in (*cfg.roadmap.pool, *cfg.replies.maintainer_logins,
                                     *cfg.review.comment_reviewers) if x} | review_identities(cfg)


def overview_recorded(ctx, repo: str, number: int, head: str, threads: dict, batch: int) -> bool | None:
    """Whether a comment on the pull request by a trusted login (`layout_trusted`) records an overview
    pass that left `head` (`layout_record`, kind "overview"): the `overview` command posts it as the
    branch moves. An opening rewritten by anyone else is a change like any other. None when the
    comments could not be read."""
    if number not in threads:
        try:
            threads[number] = prbatch.PullReader(ctx.gh, repo, [number], batch).comments(number)
        except GHError:
            threads[number] = None
    if threads[number] is None:
        return None
    trusted = layout_trusted(ctx.cfg)
    return any((r := layout_record(c.get("body") or "")) and r.get("head") == head and r.get("kind") == "overview"
               and str(((c.get("user") or {}).get("login")) or "").lower() in trusted for c in threads[number])


def layout_record(body: str) -> dict | None:
    """A comment's layout record (the last one): {from, head, folders}; {} for one that does not parse,
    None for a comment without one."""
    found = LAYOUT_RE.findall(body or "")
    if not found:
        return None
    try:
        record = json.loads(found[-1].strip())
    except ValueError:
        return {}
    return record if isinstance(record, dict) else {}


def layout_words(kind: str, folders) -> str:
    """The clause of a log line on a carry across a layout change of `folders`' READMEs."""
    what = ("the opening overview and the order of the README sections" if kind == "overview"
            else "the section tags of the README" if kind == "tags" else "the order of the README sections")
    return f", up to {what} of " + ", ".join(folders)


def note_layout(ctx, repo: str, number: int, source: str, head: str, folders, threads: dict, batch: int,
                kind: str = "order", tags: bool = False) -> str:
    """The housekeeping note of a layout-only change (`layout_note`) on the pull request, once per head:
    '' when a comment records it already (the command that made the change posts it), else what was
    done. A note GitHub refuses (a token that cannot write to the content repository) is reported."""
    if number not in threads:
        try:
            threads[number] = prbatch.PullReader(ctx.gh, repo, [number], batch).comments(number)
        except GHError:
            threads[number] = None
    if threads[number] is None:
        return f"#{number}: layout note not posted (its comments could not be read)"
    if any((layout_record(c.get("body") or "") or {}).get("head") == head for c in threads[number]):
        return ""
    try:
        pr_writer(ctx).write("POST", f"repos/{repo}/issues/{number}/comments",
                             {"body": layout_note(source, head, folders, kind, tags)})
    except GHError as exc:
        return f"#{number}: layout note not posted ({str(exc).splitlines()[0][:160]})"
    what = ("only changes the section tags of the README of" if kind == "tags"
            else "only reorders the README sections of")
    return f"#{number}: layout note posted ({head[:7]} {what} {source[:7]})"


REVIEWED_HEADS = 3            # earlier heads a moved head is compared with (`unchanged_acceptance`), per source


def reviewed_heads(folders, jobs: list[Job], head: str) -> list[str]:
    """The heads other than `head` at which every folder of `folders` has a finished review among
    `jobs` (a pull request's PRREVIEW jobs), the most recently reviewed first."""
    last: dict[str, int] = {}
    per: list[set[str]] = []
    for folder in folders:
        heads = set()
        for j in jobs:
            at = j.inputs.get("head")
            if (board.prreview_folder(j) == folder and j.state == "done" and board.SUPERSEDED_LABEL not in j.labels
                    and at and at != head):
                heads.add(str(at))
                last[str(at)] = max(last.get(str(at), 0), j.number or 0)
        per.append(heads)
    return sorted(set.intersection(*per), key=lambda h: last[h], reverse=True) if per else []


def unchanged_folders(ctx, repo: str, head: str, folders, jobs: list[Job], small: int,
                      texts: dict[str, str | None] | None, batch: int, minor: bool,
                      layout_check: LayoutCheck | None = None, recorded=None) -> tuple[dict[str, str], bool]:
    """With `[prreview] carry_unchanged_folders`: (roadmap folder -> the head its latest finished review
    settled it at, for the folders of a pull request that need no review at `head`; whether that could
    be told). A folder needs none when that review settles it (`settle_points`: it accepted, or with
    `minor` found P3 points only and had its repair) at `head`, or at an earlier head where the folder
    held the files it holds at `head` (one git tree, `prbatch.tree_ids`): the head moved by a repair of
    another folder or a merge of the base branch, and this folder is byte for byte what was read; with
    `layout_check` (`[prreview] carry_layout`), or what was read with its README's sections reordered
    (`LayoutCheck`). The review that counts is the folder's latest finished one, so an acceptance is never carried past a
    later review of the folder; a folder with a review under way is left to that review. ({}, False)
    when GitHub did not give a tree: nothing is known, and the caller files nothing and labels nothing
    on that ground."""
    at, _steps = settle_points(ctx, folders, jobs, small, texts, minor)
    busy = {board.prreview_folder(j) for j in jobs if j.under_way(("claimed", "submitted"))}
    at = {folder: start for folder, start in at.items() if folder not in busy}
    moved = {folder: start for folder, start in at.items() if start != head}
    if not moved:
        return at, True
    base = ctx.cfg.roadmap.active_dir.strip("/")
    path_of = {folder: f"{base}/{str(folder).strip('/')}" for folder in moved}
    ids = prbatch.tree_ids(ctx.gh, repo, [(sha, path_of[folder]) for folder, start in moved.items()
                                          for sha in (head, start)], batch)
    out = {folder: start for folder, start in at.items() if start == head}
    reordered = []
    for folder, start in moved.items():
        here, there = (head, path_of[folder]), (start, path_of[folder])
        if here not in ids or there not in ids:
            return {}, False
        if ids[here] and ids[here] == ids[there]:
            out[folder] = start
        elif ids[here] and ids[there] and layout_check is not None:
            reordered.append(folder)
    if reordered:
        # (`[prreview] carry_layout`: only the order of the README's sections changed since that head)
        found = layout_check.same([(moved[f], head, path_of[f]) for f in reordered])
        if any(found[(moved[f], head, path_of[f])] is None for f in reordered):
            return {}, False
        same = [f for f in reordered if found[(moved[f], head, path_of[f])]]
        if layout_check.kind([(moved[f], head, path_of[f]) for f in same]) == "overview":
            # (an overview pass counts only with the record of the command that made it)
            ok = recorded() if recorded is not None else False
            if ok is None:
                return {}, False
            same = same if ok else [f for f in same
                                    if layout_check.kinds.get((moved[f], head, path_of[f])) in ("order", "tags")]
        out.update({f: moved[f] for f in same})
    return out, True


def unchanged_acceptance(ctx, repo: str, number: int, head: str, folders, jobs: list[Job], texts, p,
                         threads: dict, batch: int, labelled: bool, moves: int = 0,
                         how: dict | None = None) -> tuple[str, bool]:
    """With `[prreview] carry_unchanged`: (the earlier head whose acceptance stands at `head`, whether
    the comparison could be made). The acceptance of an earlier head stands at `head` when the git tree
    of every roadmap folder of the pull request is the same at both (the head only moved: a rebase, a
    merge of the base branch, a push outside the folders) and the earlier head was accepted: every
    folder accepted there by its review, or the head settled by `carry_accept` or `carry_minor`. The
    earlier heads tried are the last `REVIEWED_HEADS` at which every folder has a finished review, the
    heads P3-only repairs left (`carry_minor`), and, on a pull request whose carried records count
    (`labelled`: its label is on, or `sync_pr_reviews`'s `standing` holds), the heads its carried records
    name (`carry_accept`). A finished review of `head` itself that does not accept stands: then
    nothing is carried. So does the latest finished review of a folder, when it read the files `head`
    holds and did not accept them: an acceptance is not carried past a later review of the same files.
    ('', False) when GitHub did not give the trees: nothing is known, and the caller leaves the pull
    request as it is. `moves`: see `carried_acceptance`, which asks this of the head a record carries from.

    With `[prreview] carry_layout`, a folder whose README only had its top-level sections reordered
    since the earlier head, every other file of the folder unchanged (`LayoutCheck`), holds the same
    files as well, however many lines moved: the acceptance stands, and `how["layout"]` lists those
    folders. That comparison is made only for an earlier head that was accepted, so that the reads it
    costs are spent where an acceptance would otherwise be lost; a later review that read the same
    files in either order and did not accept stands, as above."""
    if refused_at(ctx, folders, jobs, head, texts):
        return "", True
    tried = reviewed_heads(folders, jobs, head)[:REVIEWED_HEADS]
    if p.carry_minor:
        at, _steps = settle_points(ctx, folders, jobs, p.small_change_lines, texts)
        tried += [h for h in at.values() if h != head]
    marked = p.carry_accept and labelled
    if marked:
        if number not in threads:
            try:
                threads[number] = prbatch.PullReader(ctx.gh, repo, [number], batch).comments(number)
            except GHError:
                threads[number] = None
        named = []
        for c in reversed(threads.get(number) or []):
            record = replies.carried_record(c.get("body") or "")
            if record and record.get("head") and record.get("head") != head and record["head"] not in named:
                named.append(str(record["head"]))
        tried += named[:REVIEWED_HEADS]
    tried = list(dict.fromkeys(tried))
    if not tried:
        return "", True
    path_of = {folder: f"{ctx.cfg.roadmap.active_dir.strip('/')}/{str(folder).strip('/')}" for folder in folders}
    paths = list(path_of.values())
    last: dict = {}             # each folder's latest finished review, of whatever earlier head
    for folder in folders:
        done = [j for j in jobs if board.prreview_folder(j) == folder and j.state == "done"
                and board.SUPERSEDED_LABEL not in j.labels and j.inputs.get("head") not in ("", None, head)]
        if done:
            last[folder] = max(done, key=round_key)
    ids = prbatch.tree_ids(ctx.gh, repo, [(sha, path) for sha in [head] + tried for path in paths]
                           + [(str(job.inputs["head"]), path_of[folder]) for folder, job in last.items()], batch)
    if any((head, path) not in ids for path in paths):
        return "", False
    for folder, job in last.items():
        at, path = str(job.inputs["head"]), path_of[folder]
        if (at, path) not in ids:
            return "", False
        if ids[(head, path)] and ids[(at, path)] == ids[(head, path)]:
            verdict = latest_verdict(ctx, [job], at, texts)
            if not verdict or verdict.get("status") != "accepted":
                return "", True
    known = True
    check = LayoutCheck(ctx.gh, repo, batch, tags=p.tags_only) if p.carry_layout else None

    def accepted(source: str) -> bool:
        return bool(folders_accepted(ctx, folders, jobs, source, texts)[0]
                    or (marked and carried_acceptance(ctx, repo, number, source, folders, jobs, texts, p, threads,
                                                      batch, moves)[0])
                    or (p.carry_minor
                        and set(folders) <= settled_folders(ctx, folders, jobs, source, p.small_change_lines, texts)))
    for source in tried:
        if any((source, path) not in ids for path in paths):
            known = False
            continue
        if any(not ids[(head, path)] for path in paths):
            continue
        differ = [f for f, path in path_of.items() if ids[(source, path)] != ids[(head, path)]]
        if differ and (check is None or any(not ids[(source, path_of[f])] for f in differ)):
            continue
        if not accepted(source):
            continue
        if not differ:
            return source, True
        # Only the order of the README's sections may differ, folder by folder; and a later review of a
        # folder that read the files `head` holds, up to that order, and did not accept them stands.
        later = {f: str(last[f].inputs["head"]) for f in differ if f in last
                 and str(last[f].inputs["head"]) != source and ids[(str(last[f].inputs["head"]), path_of[f])]
                 and ids[(str(last[f].inputs["head"]), path_of[f])] != ids[(head, path_of[f])]}
        found = check.same([(source, head, path_of[f]) for f in differ]
                           + [(at, head, path_of[f]) for f, at in later.items()])
        if any(found[(source, head, path_of[f])] is False for f in differ):
            continue
        if any(v is None for v in found.values()):
            known = False
            continue
        kind = check.kind([(source, head, path_of[f]) for f in differ])
        if kind == "overview":
            # an overview pass rewrote an opening: it counts only with the record of the command that made it
            recorded = overview_recorded(ctx, repo, number, head, threads, batch)
            if recorded is None:
                known = False
                continue
            if not recorded:
                continue
        for f, at in later.items():
            if found[(at, head, path_of[f])]:
                verdict = latest_verdict(ctx, [last[f]], at, texts)
                if not verdict or verdict.get("status") != "accepted":
                    return "", True
        if how is not None:
            how["layout"], how["kind"] = differ, kind
            how["tags"] = check.tags_changed([(source, head, path_of[f]) for f in differ])
        return source, True
    return "", known


def acceptance_sources(ctx, repo: str, number: int, source: str, folders, jobs: list[Job], texts, p,
                       threads: dict, batch: int, labelled: bool) -> dict[str, str]:
    """Folder -> the head of the review that establishes its acceptance at `source`, an earlier head
    whose acceptance `unchanged_acceptance` carried, decided in the order that function tries them:
    `source` itself when every folder's review of it accepts; else the accepted head a chain of carried
    records leads back to (`carry_accept`); else, settled by the folders' latest reviews and their
    P3-only repairs (`carry_minor`), the head each folder's latest review read. Never a later review of
    other files: a review that read files `source` does not hold is not what accepted it."""
    if folders_accepted(ctx, folders, jobs, source, texts)[0]:
        return dict.fromkeys(folders, source)
    if p.carry_accept and labelled:
        accepted, _lines = carried_acceptance(ctx, repo, number, source, folders, jobs, texts, p, threads, batch)
        if accepted:
            return reviewed_heads_at(ctx, folders, jobs, accepted, texts)
    return {f: last_reviewed_head(jobs, f, source) for f in folders}


def answer_worker(comments: list[dict], job_id: str) -> str:
    """The worker whose latest reply answers the review `job_id` (its answered record), '' when none
    does: the one that repaired that folder, its text included, which may not take the round that reads
    its repair. Whatever head the reply names: a repair carried to a head that only moved since (a
    rebase, a merge of the base branch) is still that worker's."""
    for c in reversed(comments):
        record = replies.answered_record(c.get("body") or "")
        if record and record.get("worker") and record.get("job") == job_id:
            return str(record["worker"])
    return ""


def reviewed_heads_at(ctx, folders, jobs: list[Job], at: str, texts) -> dict[str, str]:
    """Folder -> the head of the review that establishes its acceptance at `at`, the head a carried
    chain leads back to (`carried_acceptance`): `at` itself for a folder whose latest review of `at`
    accepts; else, `at` being a head P3-only repairs settled (`carry_minor`), the head the folder's
    latest review read (`last_reviewed_head`), which no review of `at` stands in for."""
    out = {}
    for folder in folders:
        here = [j for j in finished_reviews(jobs, at) if board.prreview_folder(j) == folder]
        verdict = latest_verdict(ctx, here, at, texts) if here else None
        out[folder] = at if (verdict or {}).get("status") == "accepted" else last_reviewed_head(jobs, folder, at)
    return out


def last_reviewed_head(jobs: list[Job], folder: str, default: str) -> str:
    """The head the latest finished review of `folder` among `jobs` read (`previous_review`), else `default`."""
    job = previous_review([j for j in jobs if board.prreview_folder(j) == folder])
    return str((job.inputs.get("head") if job else "") or default)


def next_review_round(reviews, leaf: str) -> int:
    """The round a new review of a folder takes: one past the highest the board has for it. A count of
    the folder's rounds names a round that exists as soon as one number is missing from the board (an
    issue deleted or filed under another kind), and `create` then returns that finished round, so the
    folder gets no review however often the intake runs."""
    return 1 + max((board.parse_job_id(j.id).round for j in reviews if j.name == leaf), default=0)


def passed_folders(ctx, repo: str, head: str, folders, jobs: list[Job], texts, batch: int,
                   layout_check: LayoutCheck | None = None) -> set[str]:
    """With `[prreview] carry_unchanged_folders` and passes before the final review: the roadmap folders
    of a pull request (`jobs`: its PRREVIEW jobs) whose latest finished review is a pass that asked for
    nothing (`PASSED`), read at an earlier head, and which hold at `head` the files that pass read (one
    git tree, `prbatch.tree_ids`). The head moved by a repair of another folder or a merge of the base
    branch, so the pass left this folder where it was: its next round is the final review, as it is
    when the head itself stays. 2026-11-24: on a pull request of 92 roadmap folders every folder was
    getting a second and a third pass on files a pass had accepted, because another folder's repair had
    moved the head. A tree GitHub did not give names no folder: that folder gets another pass. With
    `layout_check` (`[prreview] carry_layout`), a folder whose README differs from the one the pass read
    in its section tags alone, every other file the same (`LayoutCheck`, kind "tags"), holds those files
    too."""
    found: dict[str, str] = {}
    for folder in folders:
        done = [j for j in jobs if board.prreview_folder(j) == folder and j.state == "done"
                and board.SUPERSEDED_LABEL not in j.labels and j.inputs.get("head")]
        if not done:
            continue
        job = max(done, key=round_key)
        if not job.inputs.get("pre") or job.inputs.get("head") == head:
            continue
        verdict = prreview_verdicts(ctx, job.name, [job], "", texts).get(job.id)
        if verdict and verdict.get("status") == PASSED and verdict.get("head") == job.inputs.get("head"):
            found[folder] = str(job.inputs["head"])
    if not found:
        return set()
    base = ctx.cfg.roadmap.active_dir.strip("/")
    path_of = {folder: f"{base}/{str(folder).strip('/')}" for folder in found}
    ids = prbatch.tree_ids(ctx.gh, repo, [(sha, path_of[folder]) for folder, start in found.items()
                                          for sha in (head, start)], batch)
    out = {folder for folder, start in found.items()
           if ids.get((head, path_of[folder])) and ids.get((head, path_of[folder])) == ids.get((start,
                                                                                                path_of[folder]))}
    tagged = [(start, head, path_of[folder]) for folder, start in found.items() if folder not in out
              and ids.get((head, path_of[folder])) and ids.get((start, path_of[folder]))]
    if tagged and layout_check is not None:
        same = layout_check.same(tagged)
        out |= {folder for folder, start in found.items() if same.get((start, head, path_of[folder]))
                and layout_check.kinds.get((start, head, path_of[folder])) == "tags"}
    return out


def outside_unchanged(ctx, repo: str, pairs, batch: int, numbers: dict | None = None) -> dict[tuple[str, str], bool]:
    """For each pair of commits (old, new) of `pairs`: whether everything outside the active directory is
    the same at both (the entries of the two root trees agree, the active directory's own entry apart), the
    pull request's own fingerprint-change record left out of the comparison. `numbers`: pair -> the pull
    request whose head moved from the one commit to the other. Two root trees that differ outside the active
    directory only in the first component of the records' path (`goals`) are compared further down
    (`only_own_records`); without a number, or with no project branch in the configuration, no file can be
    shown to be the pull request's own, and such a pair has changed. Any other pair is told from the root
    trees alone.
    A pair GitHub did not give a tree for is left out: nothing is known about it. A merge of the base branch
    changes files outside the active directory, and a repair is never carried over such a move, while it is
    over commits put on top of the head that change the own record (`PRReviewLane.carry`), so a round is kept
    across the second and not across the first (`unmoved_rounds`). The two commits do not show what each
    commit between them did: where one of those renamed a record that came after `old`, or changed a file
    outside that a later one put back, the round is kept and the lane makes no repair for it
    (`PRReviewLane.refuse_moved` reads the commits one by one); the next round reviews the head the branch
    is at."""
    from . import fprecords         # here: fprecords imports relayout, which imports this module
    pairs = {(str(old), str(new)) for old, new in pairs}
    if not pairs:
        return {}
    top = ctx.cfg.roadmap.active_dir.strip("/").split("/")[0]
    roots = prbatch.tree_entries(ctx.gh, repo, [(sha, "") for sha in sorted({s for pair in pairs for s in pair})], batch)
    out, below = {}, {}
    for old, new in sorted(pairs):
        a, b = roots.get((old, "")), roots.get((new, ""))
        if a is None or b is None:
            continue
        differ, number = differing_names(a, b) - {top}, (numbers or {}).get((old, new))
        if differ == {fprecords.RECORDS.split("/")[0]} and number and ctx.cfg.project.branch:
            below[(old, new)] = (number, a, b)
        else:
            out[(old, new)] = not differ
    if below:
        out.update(only_own_records(ctx, repo, below, batch, top))
    return out


def differing_names(a: dict, b: dict) -> set[str]:
    """The names two folders' entries ({name: git object id}) differ in: another id, or on one side only."""
    return {name for name in {*a, *b} if a.get(name) != b.get(name)}


def only_own_records(ctx, repo: str, pairs: dict, batch: int, top: str) -> dict[tuple[str, str], bool]:
    """For each pair of commits (old, new) of `pairs` ((the pull request's number, the entries of the root tree
    at `old`, those at `new`), two roots that differ outside `top`, the active directory's first component, in
    the first component of `fprecords.RECORDS` alone): whether the difference is confined to the pull request's
    own fingerprint-change record files. The folders down to `RECORDS` may each differ in the next one only,
    and `RECORDS` itself in names a record may have (`fprecords.record_path`), each a regular file at every one
    of the two commits that has it, that the branch the pull request merges into, the merge base of `new` with
    it and the project branch are all shown to lack (`regular_records`, as `folder_change_lines` asks it); not
    when a record is gone under one name and another has come, which may be a rename, and not when the record's
    mode alone changed (no name differs then). A folder missing at one commit is an empty one there. The move
    itself must be one a repair is carried over (`plain_move`): commits on top of `old`, among whose files
    GitHub lists each record once and plainly, not under or as an earlier name. The ids say nothing of a file
    whose mode alone changed, so the modes of the other entries are compared last (`prbatch.folder_entries`),
    and a listing that does not name the entries read before, each with a mode, is no evidence.
    A pair is left out, as nothing is known about it, when GitHub did not give one of its folders. Whatever
    else is not shown makes the pair a changed one, a failed read included: the pull request's base branch or
    the merge base not given, the record not shown to be the own one (`regular_records` does not tell a failed
    read from a base that has no such folder), the comparison of the two commits not read. Each of these can
    fail at every run (a head that shares no history with the base branch), and a pair left out is a round
    nobody can close or take."""
    from . import fprecords         # here: fprecords imports relayout, which imports this module
    parts = fprecords.RECORDS.split("/")
    out: dict[tuple[str, str], bool] = {}
    left = {pair: (a, b) for pair, (_number, a, b) in pairs.items()}
    folders = {(sha, "") for pair in left for sha in pair}       # those the commits have, for their modes
    names = {(sha, ""): set(side) for pair, sides in left.items() for sha, side in zip(pair, sides)}
    for depth, name in enumerate(parts, 1):
        folder, parents, left = "/".join(parts[:depth]), left, {}
        wanted = {(sha, folder) for pair, sides in parents.items() for sha, side in zip(pair, sides) if name in side}
        found = prbatch.tree_entries(ctx.gh, repo, sorted(wanted), batch)
        folders |= wanted
        names.update({at: set(entries) for at, entries in found.items() if entries is not None})
        for pair, sides in parents.items():
            if any((sha, folder) in wanted and (sha, folder) not in found for sha in pair):
                continue
            a, b = (found[(sha, folder)] if name in side else {} for sha, side in zip(pair, sides))
            differ = differing_names(a, b) if a is not None and b is not None else set()     # (None: not a folder)
            # (a record gone under one name and one come under another may be one file renamed, which `carry`
            # never takes for the own record: `fprecords.own_records_in`)
            if (differ == {parts[depth]} if depth < len(parts)
                    else differ and all(fprecords.record_path(f"{folder}/{leaf}") for leaf in differ)
                    and not (differ - set(a) and differ - set(b))):
                left[pair] = (a, b)
            else:
                out[pair] = False
    base_of = {number: pull_base(ctx, repo, number) for number in sorted({pairs[pair][0] for pair in left})}
    merge_base = {base: prbatch.merge_bases(ctx.gh, repo, base, sorted(
        {pair[1] for pair in left if base_of[pairs[pair][0]] == base})) for base in sorted({*base_of.values()} - {""})}
    records: dict[tuple[str, ...], dict] = {}        # the bases -> pair -> its record files, (commit, path)
    for pair, sides in left.items():
        base = base_of[pairs[pair][0]]
        if fork := merge_base.get(base, {}).get(pair[1]):
            bases = tuple(dict.fromkeys((base, fork, ctx.cfg.project.branch)))
            records.setdefault(bases, {})[pair] = {
                (sha, f"{fprecords.RECORDS}/{leaf}") for leaf in differing_names(*sides)
                for sha, side in zip(pair, sides) if leaf in side}
        else:
            out[pair] = False
    own = {}
    for bases, files in records.items():
        regular = regular_records(ctx, repo, sorted(set().union(*files.values())), batch, bases=bases)
        for pair, mine in files.items():
            if mine <= regular:
                own[pair] = {path for _sha, path in mine}
            else:
                out[pair] = False
    for pair in sorted(own):
        if not plain_move(ctx, repo, *pair, own[pair]):
            out[pair] = False
            del own[pair]
    modes = prbatch.folder_entries(ctx.gh, repo, {(sha, f) for sha, f in folders if any(sha in p for p in own)}, batch)
    for pair, mine in own.items():
        mine_at = [at for at in folders if at[0] in pair]
        if any(at not in modes for at in mine_at):
            continue
        if any(set(modes[at]) != names.get(at) or not all(_mode(m) for m in modes[at].values()) for at in mine_at):
            out[pair] = False
            continue
        apart = {top, *("/".join(parts[:depth]) for depth in range(1, len(parts) + 1)), *mine}
        a, b = ({path: mode for (at, folder), entries in modes.items() if at == sha for leaf, mode in entries.items()
                 if (path := f"{folder}/{leaf}".lstrip("/")) not in apart} for sha in pair)
        out[pair] = a == b
    return out


def _mode(value) -> bool:
    """Whether `value` is a git mode as GitHub gives one: an integer."""
    return isinstance(value, int) and not isinstance(value, bool)


def plain_move(ctx, repo: str, old: str, new: str, records) -> bool:
    """Whether GitHub shows the move from `old` to `new` to be one a repair is carried over when it changes
    the own record files `records` (their paths; `PRReviewLane.carry`): `new` contains `old` (their merge base
    is `old`: commits were put on top, the branch was not rewritten), and the comparison, which lists fewer
    files than it lists at most, lists each of `records` once, as added, modified or removed, under no earlier
    name, and names none of them as the earlier name of another file. A record file moved in from another
    place, or out to one, is not the own record (`fprecords.own_records_in`), and the two trees alone show one
    record name come or gone. A comparison that does not list the records, which the trees show to differ, is
    no evidence of anything. One REST request (`compare/<old>...<new>`). False when it cannot be read: nothing
    shows the move to be such a one, and a comparison GitHub never gives would stay unknown at every run."""
    try:
        compared = ctx.gh.api(f"repos/{repo}/compare/{old}...{new}")
    except GHError:
        return False
    if not isinstance(compared, dict):
        return False
    base, files, records = compared.get("merge_base_commit"), compared.get("files"), set(records)
    if not (isinstance(base, dict) and base.get("sha") == old and isinstance(files, list)
            and len(files) < COMPARE_FILES and all(isinstance(f, dict) for f in files) and records):
        return False
    listed = [f for f in files if f.get("filename") in records]
    return (sorted(f["filename"] for f in listed) == sorted(records)
            and all(f.get("status") in ("added", "modified", "removed") and not f.get("previous_filename")
                    for f in listed)
            and not any(f.get("previous_filename") in records for f in files))


def folder_round(job: Job) -> bool:
    """Whether a PRREVIEW job reads a roadmap folder's files and nothing that belongs to one head: not a
    check of the pull request's text (`text_check`, `operator_check`), and not a round that reads an
    answer given at the head it names (`text_rereview`, `dispute_rereview`)."""
    return bool(job.inputs.get("head")) and not any(
        job.inputs.get(key) for key in ("text_check", "operator_check", "text_rereview", "dispute_rereview"))


def unmoved_rounds(ctx, repo: str, moved: list[tuple[Job, str]], batch: int) -> tuple[set[str], set[str]]:
    """With `[prreview] carry_unchanged_folders`: (the ids of the reviews nobody took among `moved` whose
    roadmap folder holds at the head now the files it held at the head the job names, the ids of those it
    could not be told for). `moved`: (job, the head of its pull request now), each job filed for a head
    the pull request has left. A folder holds the same files at two commits when its git tree is one
    (`prbatch.tree_ids`). The head moved by a repair of another folder of the pull request, or by a merge
    of the base branch, and the round reads what it was filed to read: it stays on the board
    (`PRReviewLane.prepare` takes it at the head it names, and its review counts wherever the folder
    holds those files, `unchanged_folders`). 2026-11-24: a pull request of 92 roadmap folders had every
    queued round closed and filed again at each repair of one folder, and no worker could take a round
    in between. A round is kept only when nothing outside the active directory changed between the two
    heads either, the pull request's own fingerprint-change record apart, changed by commits put on top
    of the head the job names (`outside_unchanged`, given the number each job names): across a merge of
    the base branch the review's repair could not be carried onto the branch (`PRReviewLane.carry`), so
    such a round is closed and filed again at the new head (2026-11-24: rounds kept across a merge of
    main reviewed, repaired, and could not push). A round GitHub gave no tree for is left as it is for
    this run: nothing is known. The folders are compared by tree id only: across a change of
    section tags alone the round is closed and filed again, since its repair is carried onto the branch
    only when the folder holds the files it read."""
    if not moved:
        return set(), set()
    base = ctx.cfg.roadmap.active_dir.strip("/")
    path_of = {job.id: f"{base}/{board.prreview_folder(job).strip('/')}" for job, _head in moved}
    wanted = dict.fromkeys((sha, path_of[job.id]) for job, head in moved for sha in (head, str(job.inputs["head"])))
    ids = prbatch.tree_ids(ctx.gh, repo, list(wanted), batch)
    same, unknown = [], set()
    for job, head in moved:
        here, there = (head, path_of[job.id]), (str(job.inputs["head"]), path_of[job.id])
        if here not in ids or there not in ids:
            unknown.add(job.id)
        elif ids[here] and ids[here] == ids[there]:
            same.append((job, head))
    numbers: dict[tuple[str, str], int] = {}
    for job, head in same:
        pair, number = (str(job.inputs["head"]), head), review_pr(job)
        # (two pull requests that made one move: whose a record file is cannot be told by the pair)
        numbers[pair] = number if numbers.get(pair, number) == number else 0
    outside = outside_unchanged(ctx, repo, set(numbers), batch, numbers)
    kept = set()
    for job, head in same:
        pair = (str(job.inputs["head"]), head)
        if pair not in outside:
            unknown.add(job.id)
        elif outside[pair]:
            kept.add(job.id)
    return kept, unknown


def review_pr(job: Job) -> int:
    """The pull request a PRREVIEW job reviews, or a gate round answers (its `pr` input), 0 when it names
    none."""
    try:
        return int(job.inputs.get("pr") or 0)
    except (TypeError, ValueError):
        return 0


def read_verdict(ctx, jobs: list[Job], head: str, texts: dict) -> tuple[bool, dict | None]:
    """(whether it is known, the verdict) of the latest finished review of `head` among `jobs`, as
    `latest_verdict` finds it, from `texts` alone: not known when the verdict of a review it would read
    is not among them."""
    for job in sorted(finished_reviews(jobs, head), key=lambda j: board.parse_job_id(j.id).round, reverse=True):
        if board.prreview_verdict_path(ctx.cfg.board.packages_dir, job) not in texts:
            return False, None
        found = prreview_verdicts(ctx, job.name, [job], head, texts)
        if job.id in found:
            return True, found[job.id]
    return True, None


def rounds_due(ctx, entry: dict, folders, jobs: list[Job], texts: dict, settled: bool = False) -> bool:
    """Whether a pass may close or file a review round of the pull request `entry` (`jobs`: its PRREVIEW
    jobs; `folders`: the roadmap folders a pass may file rounds for, none when it files none for this
    pull request; `settled`: its review label is on, so that a review of its head is not disputed). It
    follows the filing rule of `sync_pr_reviews` on what the board says and reads nothing: whatever
    needs a read (a carried acceptance, a folder's files at an earlier head, a reply on the pull
    request, its text, a verdict not in `texts`) counts as what may file. Due: a round nobody took of
    another head (it is closed); with `[prreview] carry_unchanged` or `carry_unchanged_folders`, a
    round nobody took of the head of a pull request with a finished review (the label rule closes it
    when the folders hold files a review settled, `close_untaken`, or the files of an accepted head,
    `unchanged_acceptance`); or a folder with no round under way and
    - no round of the head: a new folder, a head that moved, the rounds of an earlier head over;
    - a pass before the final review that left the head where it was (the final review reads it);
    - an unsettled head whose latest review does not accept it, or whose verdict is not read yet, while
      it may still get a dispute round (no round for a rewritten text since its latest check) or one
      for a rewritten text (fewer than `TEXT_ROUNDS`, and the verdict records the text it read)."""
    head = str(entry.get("head") or "")
    if not head:
        return False
    if any(j.state == "available" and j.inputs.get("head") != head for j in jobs):
        return True
    p = ctx.cfg.prreview
    if (p.carry_unchanged or p.carry_unchanged_folders) and any(
            j.state == "available" and j.inputs.get("head") == head and not j.inputs.get("text_check")
            and not j.inputs.get("operator_check") for j in jobs) and any(
            j.state == "done" and board.SUPERSEDED_LABEL not in j.labels and j.inputs.get("head") for j in jobs):
        return True
    for folder in folders:
        ours = [j for j in jobs if board.prreview_folder(j) == folder]
        if any(j.under_way(OPEN_ROUND) for j in ours):
            continue
        same = [j for j in ours if j.inputs.get("head") == head]
        if not same:
            return True
        if settled:
            continue
        read_here = finished_reviews(same, head)
        if read_here and max(read_here, key=round_key).inputs.get("pre"):
            return True
        checks = [j for j in same if j.inputs.get("text_check")]
        if checks:
            since = round_key(max(checks, key=round_key))
            same = [j for j in same if round_key(j) >= since]
        rounds = sum(1 for j in same if j.inputs.get("text_rereview"))
        known, verdict = read_verdict(ctx, same, head, texts)
        if rounds >= TEXT_ROUNDS or (known and (not verdict or verdict.get("status") == "accepted")):
            continue
        if not known or not rounds or verdict.get("text"):
            return True
    return False


def pass_order(ctx, listed: list[dict], filed: dict[int, dict], jobs: list[Job], texts: dict) -> list[dict]:
    """The order in which a pass of `sync_pr_reviews` takes the pull requests of `listed`: first those whose
    rounds are due (`rounds_due`; `filed`: per pull request, the roadmap folders the pass may file rounds
    for; `jobs`: the PRREVIEW jobs; `texts`: the verdicts read), the most recently pushed first (`pushed`:
    the date of the head commit, which a push of a new commit, a rebase or a merge of the base branch
    sets; one the listing gives no date for after those it does), then the others, whose label alone is
    read again. The oldest pull request first among those of one date, and among the others."""
    mine: dict[int, list[Job]] = {}
    for job in jobs:
        mine.setdefault(review_pr(job), []).append(job)
    label = ctx.cfg.prreview.label
    ordered = sorted(listed, key=lambda e: int(e["pr"]))
    due = [e for e in ordered if rounds_due(ctx, e, filed.get(int(e["pr"]), {}), mine.get(int(e["pr"]), []), texts,
                                            settled=bool(label) and label in e.get("labels", []))]
    taken = {int(e["pr"]) for e in due}
    due.sort(key=lambda e: str(e.get("pushed") or ""), reverse=True)        # a stable sort: oldest first per date
    return due + [e for e in ordered if int(e["pr"]) not in taken]


def sync_pr_reviews(ctx, only: int = 0, lock=None, out: list[str] | None = None,
                    settle: float | dict[str, float] = 0.0, last_filed: dict[str, float | None] | None = None
                    ) -> list[str]:
    """`board sync`, with `[prreview] enabled`: the AI review of every roadmap folder an open pull
    request of the content repository adds or edits, whoever opened it, drafts included.

    The pull requests come from `openroadmaps.inventory`: one GraphQL listing gives every open pull
    request with its head, author, labels and changed files (with how each changes), and one read of
    main's tree (`openroadmaps.readme_folders`) says which folders hold a README.md the pull requests
    leave alone. `review_plan` turns them into the roadmap folders to review, nested ones included,
    and says which pull requests are chores. `openroadmaps.refresh` is not used: it also fetches every
    head into a mirror, which a hosted board run (a fresh runner each time) would clone again on every
    run, and it keeps an index for half an hour, while filing needs the heads as they are now.

    * An available PRREVIEW job whose pull request moved to another head, or was closed, is closed as
      superseded (`supersede`); a claimed or submitted one is left to finish. With `[prreview]
      carry_unchanged_folders`, a job whose roadmap folder holds at the new head the files it held at the
      head the job names stays (`unmoved_rounds`): the head moved elsewhere, and the round is still the
      review of those files.
    * `[prreview] label` is on a pull request exactly when an AI review of its current head accepts
      every roadmap folder it adds or edits (`folders_accepted`, from the verdicts on the board's
      main): added when the last folder's verdict lands, removed otherwise; while a review of that
      head is being finished (claimed or submitted) it is left as it is, except with the setting below,
      which takes a label that is on off then.
      With `[prreview] label_waits_for_checks` (the default) it is on only when, besides, nothing of the pull
      request is still to be reviewed, and this step alone puts it on, in a run whose token can write the
      content repository's labels (the review lane leaves it here): one accepted by any of the routes below
      does not get it, and loses it with the approval label, while a PRREVIEW round of it is under way
      (`OPEN_ROUND`, of whatever head, one of the head being finished included) or one of its roadmap folders
      is due a check of the title and description (`checks_due`, the test `file_text_checks` makes, which has
      at least one place a run: `text_room`). That holds for exactly the pull requests such checks are filed
      for, in this run or a later one (`waits_on`): not for a head a human approved, `operator_prs`, or
      `text_per_run` or `per_run` 0. A pull request whose text could not be read keeps its label as it is for
      the run, unless a round of it is under way. When the last check accepts, the label goes on in that run
      or the next with no further round. Meanwhile `carry_accept` counts a carried record on an unlabelled
      pull request whose folders' latest reviews all settle it (`standing`), so that an acceptance carried to
      the head holds and its checks are filed; the wait files no review of that head, though a run that falls
      while a review of the head is being finished decides nothing for it and may file one for a folder the
      carried repairs changed, as without the setting. The log says what the label waits for when that
      changes: `#N: <label> removed (waits: ...)` in the run that takes it off, and `#N: <label> waits (...)`
      after the first check that run files for a pull request without it; and every run names, in one line,
      the pull requests whose label waits (`held`), and, while the checks are paused, those without it whose
      acceptance rests on a carried record that only this setting counts and that a review of their head being
      finished keeps this run from labelling (`resting`): the setting is switched off only after a run that
      names none (docs/OPERATORS.md). A run that cannot take a waiting label off files no check for that pull
      request (`stuck`): filed beside the label, they would run while both labels say that a human approval is
      all it needs. An aggregate one of whose members waits does not carry the label either
      (`aggregate_state`, `held`).
      A layout request that stands on this host (`layoutask.holds`: an author was asked to bring the
      READMEs into the README layout, and a README at the head still lacks what was asked) keeps the
      label off whatever the reviews say; the reviews go on, and the label follows them again when the
      request is settled.
      So does a review by someone other than the author's side that points out errors and waits for an
      answer (`errors_hold`, the decision `sync_pull_requests` takes the label off by): the label comes
      off, even while a review of the head is being finished, and is not put back until the review is
      answered; the reviews and the rounds go on as if the label were there (an accepted head stays
      accepted, a carried acceptance stays carried: with `carry_accept` a carried record counts on a pull
      request such a review may have taken the label off, `errors_reviewed`). The reviews, issue comments
      and inline comments are read with the pull requests of a slice (below) in one batch
      (`prbatch.PullReader`); a pull request GitHub did not give them for keeps its label as it is, and
      does not get it.
      With `[prreview] carry_unchanged`, a head that only moved (a rebase, a merge of the base
      branch: every roadmap folder's git tree is that of an accepted earlier head) counts as that
      head does (`unchanged_acceptance`): the label stays or is put back, the reviews of the new head
      nobody took are closed as superseded, and none is filed. When GitHub does not give the trees,
      the pull request is left as it is for this run.
      With `[prreview] carry_unchanged_folders` the same holds folder by folder (`unchanged_folders`):
      a folder its latest finished review settled, and whose git tree is the one that review read, is
      not reviewed at a head another folder's repair left, and counts as accepted there; a review of
      it filed for that head and not taken is closed as superseded.
      With `[prreview] chore_review`, a chore (no folder review) carries the label while a comment by
      a pool member records an accepting chore review of its current head (`chore_accepted`).
    * `PRREVIEW-<Leaf>~N` (`<Leaf>` the folder's last component, N one more than that name's PRREVIEW
      jobs; inputs `folder`, `pr`, `head`, `owner`, `name`, `roadmaps`, every folder of the pull
      request, when it has several, and `rereview`: after an earlier review of that folder of that
      pull request, a re-review of the repaired head, with that review's `previous_head` and
      `previous_job` (`rereview_inputs`), and `not_worker`, the worker whose reply records that it
      produced this head (`head_worker`), which may not take it) is filed for each roadmap folder of a
      pull request whose authors
      `[prreview] authors` and `skip_authors` admit, unless a review of that folder of that pull
      request names this head or is open, or a gate round of the pull request is open (it is about to
      move the head): at most `[prreview] per_run` jobs per run, in the order the pass takes the pull
      requests (below), every folder of one pull request, then those of the next. Any operator may take
      it except the author (`PRReviewLane.eligible`). The count is the step's own: a step a full pass
      does for a run that asked (below) stands for that run, which would file up to `per_run` if it did
      the step itself, so its rounds count against neither the pass's `per_run` nor another's.
    * The scope gate, on exactly when `[prreview] scope_label` is set: a pull request that carries that
      label, however it got there (a review that stopped at the scope check, a maintainer, an operator), is
      filed no review round and no check of its text, its rounds nobody took are closed as superseded
      (those an operator files aside: `operator_check`, `operator_prs`), and `[prreview] label` is off it,
      an acceptance carried or not; rounds under way finish, and their acceptance does not put the label on
      (`PRReviewLane.update_label`). Once a maintainer has taken the label off (the pull request does not
      carry it, and its timeline has an `unlabeled` event of it: `decided`, one read per pull request and
      run, made only for one a round is about to be filed for), its rounds are filed as usual, each with
      `scope_decided`, whose brief tells the review not to stop at the check, and a folder whose latest
      review of the head stopped at the scope check, or whose rounds of the head were all closed while the
      label was on, gets a full review. A run reads the label with the head (`unmoved`): one added or taken
      off since the listing leaves the pull request to the next run.
    A label the token cannot change (a hosted board run's token may not write to the content
    repository) is reported, not raised.

    Order. A pass takes the pull requests in the order of `pass_order`: those whose rounds are due
    (`rounds_due`: what the filing rule may file or close, on what the board says), the most recently
    pushed first, then those whose label alone is read again, oldest first. It reads the listing, the
    board and the verdicts at its start, and closes the rounds of the pull requests the listing does not
    show (closed), so that a pass cut off later has closed them; then it finishes the pull requests in
    slices of `[board] graphql_batch` (`PASS_SLICE` when that is 0), one after another: a slice's batch
    read (`prbatch.PullReader`), its superseded rounds closed, its labels set, its rounds filed. The
    aggregates are labelled and the checks of accepted texts filed after the last slice; the pull requests
    due a check are read again first, in one batch, and one whose head moved since its slice was read, or
    that was closed or cannot be read, gets no check (`#N: text not checked (...)`). Lines are appended
    to `out` (the caller's list, when given) as they come, so that a caller keeps those of the slices
    done when a later one raises.

    The invariant: no round is filed or closed, and no label set or removed, for a pull request unless
    this run, holding the reviews lock continuously since, has read that pull request's head, its review
    label and the board's rounds for it. How it is kept:
    - Every caller takes the lock ahead of the step's first read and gives it up after its last write
      (`locked_pr_reviews`, `cli._reviews_only`, `cli._reviews_of_one`), renews it meanwhile
      (`holding`), and fences every write of the step with it: once it is lost, nothing more is
      written. A pass keeps the lock from its first read to its last write, so its reads of the
      listing, the board and each slice all fall in one tenure.
    - Only a holder of the lock files or closes a round or sets the label, so the rounds read change
      meanwhile only by the workers' own moves (a round claimed or finished), which the step meets as
      it always has: a round is closed only while still untaken (`supersede` reads its state again),
      and one under way holds a new one back.
    - A slice's batch read (`prbatch.PullReader`), made after the listing and ahead of the slice's
      writes, gives each pull request's head, state and labels as they are then, from its node whether
      or not that node holds every review and comment (`PullReader.current`); a pull request the batch
      returned no node for (`[board] graphql_batch` 0, a query that failed) is read by its number
      (`pulls/N`). One that moved since the listing (a push, its review label added or taken off by
      someone else, closed), or that could not be read, is left to the next run (`#N: left to the
      next run (...)`) and is undecided for its aggregates. So no pull request is decided on the
      listing's head: a push made before its slice is read changes no decision of the pass.
    - A round is numbered by its name (`next_review_round`), and the board's listing may not show the
      last rounds the previous holder of the lock filed yet: one it does not show would be filed again
      under the same id. So the board is read no earlier than `settle` after the step starts: seconds,
      or name -> seconds ('' for every name), what is left of `SETTLE` since the last round of that
      name was filed, as the previous holder handed it over (`settle_for`); the step's own rounds are
      recorded in `last_filed` for the record the caller leaves when it gives the lock up
      (`hand_over`). A pass waits for every name before its listing; a run for one pull request waits
      for '' before it reads its pull request, and for the names of that pull request's folders once
      it has read them, and then reads it again: it never decides on a read made before a wait.
    - The step done for a run that asked (`serve`, below) reads that pull request by its number and the
      board again, in the same tenure and after the request was listed; the rounds it files count for
      the numbering of the pass's next ones, and the pass leaves that pull request alone afterwards,
      since what it decided of it earlier rests on an older read.

    Runs for one pull request. `only` (`board sync --reviews-only --pr N`): this step for pull request
    N alone, read afresh (one query by its number, `openroadmaps.inventory`) and decided by the same
    rules: its superseded rounds, its label, its new rounds (and the check of its text), its layout
    request alone. An aggregate is left to a full pass, since its label follows its members. Such a run
    that finds the lock held asks for a turn (`turn_key`) and waits. A full pass that holds the lock
    (`lock`, the lock it holds) looks for those requests at its start, between two slices (at most
    every `TURN_CHECK` seconds) and ahead of its last steps (`turn_requests`), and does the step for each
    pull request asked for itself, from reads it makes then, under the lock it never gives up; then it
    deletes the requests it listed for it, which tells their runs that the step was done after they
    asked. That pull request is left alone for the rest of the pass, the rounds filed for it count for
    the numbering of the next, and it is undecided for its aggregates. A request for an aggregate is
    answered with no step of its own (`#N: not handled alone (...); the request answered`): the pass
    labels the aggregate after its members. A request is deleted by the oid the listing gave it, so a
    request written again meanwhile stands for a step of its own (`ask_for_turn` gives each request an oid
    of its own). A request whose step fails (GitHub did not answer, any other error, or a label write of
    the step was refused or failed), or whose step left its pull request to the next run (it moved
    since it was read, or could not be read again), stays for its run, which takes the lock itself once
    it is free and does the step with its own token, and is not tried again in that pass; one that has
    expired by then (its run has stopped waiting) is deleted. The loss of the lock, and GitHub refusing
    the account or its rate limit spent (`GHHalt`, `GHRateLimited`), stop the pass as they stop any
    step."""
    out = [] if out is None else out
    if ctx.cfg.prreview.enabled:
        _pr_reviews(ctx, out, only, lock, settle=settle, last_filed=last_filed)
    return out


def _pr_reviews(ctx, out: list[str], only: int, lock, known: list[Job] | None = None,
                settle: float | dict[str, float] = 0.0, last_filed: dict[str, float | None] | None = None
                ) -> tuple[list[Job], list[Job], list[str], set[int]] | None:
    """The step of `sync_pr_reviews`, its lines appended to `out`. Returns (the PRREVIEW jobs as the step
    leaves them, those it filed, why each label write it could not make failed, the pull requests it left
    to the next run), None when it read no board. `known`: for the step done for a run that asked
    (`serve`), the rounds the pass it is done in filed, which a listing may not show yet: they count with
    those of its read of the board. `settle`: how long from the start of the step the board is not read,
    for every name of a round or by name (`sync_pr_reviews`); `last_filed`: name -> when the creation of
    the step's last round of that name answered (`hand_over`)."""
    cfg = ctx.cfg
    p = cfg.prreview
    repo, batch, pr_of = cfg.repositories.content, cfg.board.graphql_batch, review_pr
    begun = time.monotonic()
    until = {leaf: begun + max(0.0, left) for leaf, left in (settle.items() if isinstance(settle, dict)
                                                              else (("", settle),))}

    def wait_settle(leaves=None) -> bool:
        """Sleeps until `settle` has passed for the rounds named `leaves` (every name when None, '' alone
        when empty, '' standing for every name); True when it slept."""
        pause = max((at for leaf, at in until.items() if leaves is None or leaf == "" or leaf in leaves),
                    default=0.0) - time.monotonic()
        if pause > 0:
            time.sleep(pause)
        return pause > 0
    reviews: list[Job] = []
    filed: list[Job] = []           # the rounds this step filed, and those filed for the runs that asked
    unlabelled: list[str] = []      # why each label write this step could not make failed
    served: set[int] = set()        # pull requests this pass did the step for, for runs that asked
    answered: set[tuple[str, str]] = set()  # the requests (key, oid) so answered: one whose deletion failed is
    #                                         listed again, and deleted again
    failed: set[tuple[str, str]] = set()    # the requests whose step failed in this pass: left to their runs
    looked: list[float] = []

    def serve(force: bool = False) -> None:
        """The step for each pull request a run waits for (above), when this is a full pass holding `lock`."""
        if lock is None or only:
            return
        at = time.monotonic()
        if looked and not force and at - looked[0] < TURN_CHECK:
            return
        looked[:] = [at]
        try:
            asked = turn_requests(lock, cfg.project.name)
        except (OSError, subprocess.SubprocessError) as exc:
            out.append(f"pull-request reviews: the requests for a turn not read ({str(exc).splitlines()[0][:160]}); "
                       "looked for again later")
            return
        for number, keys in sorted(asked.items()):
            listed_now = set(keys.items())
            pending = listed_now - answered - failed
            if pending and number in set(p.aggregate_prs):
                answered.update(listed_now)
                out.append(f"#{number}: not handled alone (an aggregate: its label follows its members, which this "
                           "pass reads); the request answered")
            elif pending:
                why = ""
                try:
                    now = time.monotonic()
                    done = _pr_reviews(ctx, out, number, None, known=list(filed), last_filed=last_filed,
                                       settle={leaf: max(0.0, at - now) for leaf, at in until.items()})
                except (claims.LeaseLost, GHHalt, GHRateLimited):
                    raise
                except Exception as exc:  # noqa: BLE001 - any error: the pass goes on, the request stays for its run
                    done = None
                    why = (("GitHub did not answer: " if isinstance(exc, GHError) else f"{type(exc).__name__}: ")
                           + (str(exc).splitlines() or [""])[0][:160])
                if done is not None:
                    jobs, new, refused, left_it = done
                    filed.extend(new)        # (they count for this pass's read of the board too, below)
                    ids = {j.id for j in reviews}
                    reviews[:] = sorted([j for j in reviews if pr_of(j) != number]
                                        + [j for j in jobs if pr_of(j) == number or j.id not in ids],
                                        key=lambda j: j.number or 0)
                    if refused:
                        why = f"its label could not be written: {refused[0]}"
                    elif number in left_it:
                        why = "the step left it to the next run"
                if not why:
                    served.add(number)
                    answered.update(listed_now)
                    out.append(f"#{number}: done for the run that asked for it")
                else:
                    if done is not None:
                        served.add(number)   # (what this pass decided of it rests on an older read than its step's)
                    failed.update(pending)
                    out.append(f"#{number}: not done for the run that asked for it ({why}); left to that run")
                    now = int(time.time())
                    for key, oid in sorted(pending):
                        lease = lock.read(key)
                        if lease and not claims.lease_live(lease, now) and lock.release(key, force=True, expect=oid):
                            out.append(f"#{number}: the request of a run that has stopped waiting deleted (it expired)")
            for key, oid in sorted(listed_now & answered):
                lock.release(key, force=True, expect=oid)

    serve()
    if only and only in set(p.aggregate_prs):
        out.append(f"#{only}: not handled alone (an aggregate: its label follows its members, which a full "
                   "pass reads)")
        return None
    # The board is read once `settle` has passed (`sync_pr_reviews`): a pass waits for every name ahead of its
    # listing; a run for one pull request for '' ahead of its read, and for its folders' names after it.
    wait_settle(() if only else None)
    aggregates: list[dict] = []
    if only:
        listed = openroadmaps.inventory(ctx.gh, repo, (cfg.roadmap.active_dir,), any_file=True, numbers=[only])
    else:
        listed = sorted(openroadmaps.inventory(ctx.gh, repo, (cfg.roadmap.active_dir,), any_file=True),
                        key=lambda x: int(x["pr"]))
        # Aggregate pull requests carry folders their members are reviewed in: no review is filed for them,
        # and their label follows the members (below, once this run has decided the members' labels).
        aggregates = [x for x in listed if int(x["pr"]) in set(p.aggregate_prs)]
        listed = [x for x in listed if int(x["pr"]) not in set(p.aggregate_prs)]
    on_main = openroadmaps.readme_folders(ctx.gh, repo, cfg.project.branch, cfg.roadmap.active_dir) if listed else set()
    plans = {int(x["pr"]): review_plan(x, cfg, on_main) for x in listed}
    while only and wait_settle({folder.rsplit("/", 1)[-1] for folders, _why in plans.values() for folder in folders}):
        # (no decision rests on a read made before a wait: the pull request is read again after it)
        listed = openroadmaps.inventory(ctx.gh, repo, (cfg.roadmap.active_dir,), any_file=True, numbers=[only])
        plans = {int(x["pr"]): review_plan(x, cfg, on_main) for x in listed}
    if only and not listed:
        out.append(f"#{only}: not among the open roadmap pull requests")
    live = {int(x["pr"]): x for x in listed}
    # The board's rounds, and those filed in this run that its read may not show yet (`known`, and those
    # filed for the runs that asked ahead of this read): they count for the numbering of the next ones.
    found = ctx.board.kind_jobs("prreview")
    ids = {j.id for j in found}
    for job in [*(known or []), *filed]:
        if job.id not in ids:
            found.append(job)
            ids.add(job.id)
    reviews[:] = sorted(found, key=lambda j: j.number or 0)
    gate_rounds = ctx.board.kind_jobs("gate", "open")

    # With `[prreview] tags_only`: a roadmap folder whose whole change against the merge base is anchors of
    # section tags (`tags_only_folders`) is not reviewed and holds no label back. It leaves the plan, for the
    # label rule and the filing below alike, unless a review round of the present head names it, open or
    # ended: then it is planned as any folder and its verdict counts. A pull request all of whose folders are
    # such (`tags_whole`) is filed nothing; its label follows the acceptance of an earlier head carried to
    # this one, as for any head. `plans_all`, the plan before, names the folders of a pull request in its
    # review jobs (`roadmaps`), decides who is a member of an aggregate, and is the label rule's plan for a
    # pull request in `tags_whole`. Off, nothing of this runs and nothing is read for it.
    plans_all = dict(plans)
    tags_whole: dict[int, int] = {}
    tags_part: dict[int, list[str]] = {}
    reviewed_here = {(pr_of(j), board.prreview_folder(j)) for j in reviews if pr_of(j) in live
                     and j.inputs.get("head") == live[pr_of(j)].get("head") and board.SUPERSEDED_LABEL not in j.labels}
    tags_found = tags_only_folders(ctx, repo, listed, plans, batch, skip=reviewed_here) if p.tags_only else {}
    for number, tagged in tags_found.items():
        folders, why = plans[number]
        plans[number] = ({f: c for f, c in folders.items() if f not in tagged}, why)
        if plans[number][0]:
            tags_part[number] = sorted(tagged)
        else:
            tags_whole[number] = len(folders)

    available = [j for j in reviews if j.state == "available"]
    # The untaken rounds of a head their pull request has left, whose folder may hold the same files still.
    kept_rounds, untold = unmoved_rounds(ctx, repo, [
        (j, live[pr_of(j)]["head"]) for j in available
        if p.carry_unchanged_folders and pr_of(j) in live and folder_round(j)
        and live[pr_of(j)].get("head") and live[pr_of(j)]["head"] != j.inputs.get("head")], batch)

    # The verdicts the label rule and the order may read, all at once (`prbatch.verdict_texts`; REST for the rest).
    wanted = [j for entry in listed if plans_all[int(entry["pr"])][0]
              for j in finished_reviews([j for j in reviews if pr_of(j) == int(entry["pr"])], entry.get("head", ""))]
    if p.carry_minor or p.carry_unchanged_folders:      # and each folder's latest finished review, which may have
        # ended at an earlier head
        latest: dict[tuple[int, str], Job] = {}
        for j in reviews:
            if j.state == "done" and board.SUPERSEDED_LABEL not in j.labels and pr_of(j) in live:
                key = (pr_of(j), board.prreview_folder(j))
                if key not in latest or round_key(j) > round_key(latest[key]):
                    latest[key] = j
        have = {w.id for w in wanted}
        wanted += [j for j in latest.values() if j.id not in have]
    if p.carry_unchanged:        # and the reviews of the heads a moved head may be compared with
        have = {w.id for w in wanted}
        for entry in listed:
            folders, head = plans_all[int(entry["pr"])][0], entry.get("head", "")
            mine = [j for j in reviews if pr_of(j) == int(entry["pr"])]
            if not folders or not head or finished_reviews(mine, head):
                continue
            for earlier in reviewed_heads(folders, mine, head)[:REVIEWED_HEADS]:
                wanted += [j for j in finished_reviews(mine, earlier) if j.id not in have]
    if p.text_per_run:          # and the checks of the text, whose verdicts record the writes `own_rewrites` reads
        have = {w.id for w in wanted}
        wanted += [j for j in reviews if j.inputs.get("text_check") and j.state == "done" and j.id not in have
                   and board.SUPERSEDED_LABEL not in j.labels and pr_of(j) in live]
    if p.supplier_checks:       # and the reviews filed with gap suppliers, whose verdicts record what was read of them
        have = {w.id for w in wanted}
        wanted += [j for j in reviews if j.inputs.get("suppliers_read") and j.state == "done" and j.id not in have
                   and board.SUPERSEDED_LABEL not in j.labels and pr_of(j) in live]
    texts = prbatch.verdict_texts(ctx.gh, cfg.repositories.packages_repo(), [
        board.prreview_verdict_path(cfg.board.packages_dir, j) for j in wanted], batch)
    minor: dict[int, set[str]] = {}

    def minor_settled(number: int, folders, mine: list[Job], head: str) -> set[str]:
        """The folders of #number that P3-only repairs settled at `head` (`settled_folders`), read once."""
        if not p.carry_minor or not folders or not head:
            return set()
        if number not in minor:
            minor[number] = settled_folders(ctx, folders, mine, head, p.small_change_lines, texts)
        return minor[number]

    kept: dict[int, tuple[dict[str, str], bool]] = {}
    layout_check = LayoutCheck(ctx.gh, repo, batch, tags=p.tags_only) if p.carry_layout else None

    def kept_folders(number: int, folders, mine: list[Job], head: str) -> tuple[dict[str, str], bool]:
        """The folders of #number that need no review at `head`, each with the head its latest review
        settled it at, and whether that could be told (`unchanged_folders`), read once."""
        if not p.carry_unchanged_folders or not folders or not head:
            return {}, True
        if number not in kept:
            kept[number] = unchanged_folders(ctx, repo, head, folders, mine, p.small_change_lines, texts, batch,
                                             p.carry_minor, layout_check,
                                             lambda: overview_recorded(ctx, repo, number, head, threads, batch))
        return kept[number]

    def scoped(entry: dict) -> bool:
        """Whether #N (`entry`, as the listing gives its labels) carries `[prreview] scope_label`: a maintainer
        decides its scope first, and no review work is done for it meanwhile (the scope gate, above)."""
        return bool(p.scope_label) and p.scope_label in entry.get("labels", [])

    decisions: dict[int, bool | None] = {}

    def decided(number: int) -> bool | None:
        """Whether a maintainer decided the scope of #number, which does not carry the scope label: its
        timeline has an `unlabeled` event of the label (`lanes.prreview.scope_label_events`; the worker never
        takes it off). One read per pull request and run, made only for one a round is about to be filed for
        or whose folder stopped at the scope check; None when GitHub did not answer (no round is filed for
        it this run). False without the gate, and nothing is read."""
        if not p.scope_label:
            return False
        if number not in decisions:
            try:
                decisions[number] = "unlabeled" in scope_label_events(ctx.gh, repo, number, p.scope_label)
            except GHError as exc:
                decisions[number] = None
                out.append(f"#{number}: not filed this run (its timeline could not be read: "
                           f"{str(exc).splitlines()[0][:160]})")
        return decisions[number]

    def close_moved(entry: dict) -> None:
        """Closes the rounds of #N nobody took that name a head it has left (the rule above), and every round
        of it nobody took while it carries the scope label, but for those an operator files (`operator_check`,
        `operator_prs`)."""
        number, head = int(entry["pr"]), entry.get("head", "")
        held = scoped(entry) and number not in p.operator_prs
        for job in [j for j in reviews if j.state == "available" and pr_of(j) == number]:
            if held and not job.inputs.get("operator_check"):
                note = f"Superseded: #{number} carries {p.scope_label}, and a maintainer decides its scope first"
                if supersede(ctx, job, note):
                    out.append(f"#{number}: {job.id} superseded (it carries {p.scope_label})")
                continue
            if head == job.inputs.get("head"):
                continue
            if board.prreview_folder(job) in tags_found.get(number, ()):
                # (a round of an earlier head, for a folder the plan leaves out: its change is in the
                # section tags alone, whether or not it held the same files there)
                note = (f"Superseded: #{number} is at {head[:7]}, where {board.prreview_folder(job)} changed in "
                        "its section tags only and needs no review")
            elif job.id in kept_rounds or job.id in untold:
                continue             # its folder holds the same files there, or GitHub did not say this run
            else:
                note = f"Superseded: #{number} is at {head[:7]}"
            if supersede(ctx, job, note):
                out.append(f"#{number}: {job.id} superseded")

    def close_untaken(number: int, mine: list[Job], head: str, still: dict[str, str]) -> None:
        """Closes the reviews of `head` nobody took (and those kept from an earlier head, `kept_rounds`)
        whose folder needs none: it holds the files of the earlier head its last review settled it at
        (`still`, from `kept_folders`)."""
        for job in mine:
            folder = board.prreview_folder(job)
            # (a check of the text is about the description, which the folder's files do not settle)
            untaken = (job.state == "available" and (job.inputs.get("head") == head or job.id in kept_rounds)
                       and not job.inputs.get("text_check") and not job.inputs.get("operator_check"))
            if untaken and still.get(folder, head) != head and supersede(
                    ctx, job, f"Superseded: {folder} of #{number} at {head[:7]} holds the files of "
                              f"{still[folder][:7]}, where its last review settled it"):
                out.append(f"#{number}: {job.id} superseded")

    accepted_prs: set[int] = set()
    carried_prs: set[int] = set()
    by_folder: set[int] = set()             # accepted folder by folder, some at an earlier head with the same files
    unchanged: dict[int, str] = {}          # a head that only moved: the earlier head whose acceptance stands
    reordered: dict[int, tuple[str, list[str], str]] = {}   # ... up to these folders' README layout (kind)
    accepted_at: dict[int, dict[str, str]] = {}     # an accepted pull request: folder -> the head reviewed for it
    threads: dict[int, list[dict] | None] = {}
    pr_texts: dict[int, dict | None] = {}

    def pull_text(number: int) -> dict | None:
        """The title and description of an open pull request as they are now; those of all the open pull
        requests are read in one batch the first time one is asked for (the checks of the accepted pull
        requests' texts, `file_text_checks`, then read nothing again)."""
        if not pr_texts:
            pr_texts.update(prbatch.pull_texts(ctx.gh, repo, [int(e["pr"]) for e in listed], batch))
        return pr_texts.get(number)

    from . import layoutask
    layout_held, lines = (layoutask.holds(ctx, repo, listed, batch, only={only} if only else None) if p.label
                          else ({}, []))
    out.extend(lines)

    # The reviews and comments of the pull requests of the slice under way (`errors_hold`), and then those
    # of the aggregates, each read in one batch with their heads and labels (`unmoved`).
    readers: list[prbatch.PullReader] = []
    timelines: dict[int, list[replies.Event] | None] = {}
    moved: set[int] = set()                 # pull requests that moved since the listing: left to the next run

    def events_of(number: int) -> list[replies.Event] | None:
        """The reviews, issue comments and inline comments of #number as events (`events_from_api`), None
        when GitHub did not give them, from the batch read of its slice."""
        if number not in timelines:
            if not readers:
                readers.append(prbatch.PullReader(ctx.gh, repo, [number], batch))
            try:
                got = readers[-1].get(number)
                timelines[number] = events_from_api(got.reviews, got.comments, got.inline)
            except GHError as exc:
                timelines[number] = None
                out.append(f"#{number}: reviews and comments not read ({str(exc).splitlines()[0][:160]})")
        return timelines[number]

    def unmoved(entry: dict) -> bool:
        """Whether a read of #N made under the lock after the listing finds it open, at the head of the
        listing and with its review label and its scope label as the listing gave them
        (`PullReader.current`: the node the slice's batch read returned for it, whether or not it holds
        every review and comment; one REST read when the batch returned none, as with `[board]
        graphql_batch` 0 or a query that failed). One that moved, or that could not be read, is left to
        the next run."""
        number = int(entry["pr"])
        if not readers:
            readers.append(prbatch.PullReader(ctx.gh, repo, [number], batch))
        try:
            pull = readers[-1].current(number)
        except GHError as exc:
            pull, failure = {}, str(exc).splitlines()[0][:160]
        else:
            failure = "GitHub gave nothing"
        if not pull:
            moved.add(number)
            out.append(f"#{number}: left to the next run (it could not be read again: {failure})")
            return False
        head = str((pull.get("head") or {}).get("sha") or "")
        names = {str(x.get("name") or "") for x in pull.get("labels") or []}
        labelled = p.label in names
        if pull.get("state") != "open":
            why = "it was closed"
        elif head != entry.get("head"):
            why = f"its head moved to {head[:7]}"
        elif p.label and labelled != (p.label in entry.get("labels", [])):
            why = f"{p.label} was {'added' if labelled else 'taken off'}"
        elif p.scope_label and (p.scope_label in names) != scoped(entry):
            why = f"{p.scope_label} was {'added' if p.scope_label in names else 'taken off'}"
        else:
            return True
        moved.add(number)
        out.append(f"#{number}: left to the next run ({why} since this run listed it)")
        return False

    def still_at(reader: prbatch.PullReader, number: int, head: str) -> bool:
        """Whether a read of #number made at this point (`PullReader.current`) finds it open at `head`; else
        says why its text is not checked."""
        try:
            pull, failure = reader.current(number), "GitHub gave nothing"
        except GHError as exc:
            pull, failure = {}, str(exc).splitlines()[0][:160]
        now_at = str(((pull or {}).get("head") or {}).get("sha") or "")
        why = ("" if pull and pull.get("state") == "open" and now_at == head
               else f"it could not be read again: {failure}" if not pull
               else "it was closed since its slice was read" if pull.get("state") != "open"
               else f"its head moved to {now_at[:7]} since its slice was read")
        if why:
            out.append(f"#{number}: text not checked ({why})")
        return not why

    def errors_at(number: int, author: str) -> str | None:
        """`errors_hold` of #number: '' or why a review keeps the label off; None when it is not known."""
        events = events_of(number)
        return None if events is None else errors_hold(cfg, author, events)

    def standing(number: int, author: str, labelled: bool) -> bool:
        """Whether the carried records of #number count (`carry_accept`): its label is on, or a review that
        points out errors may have taken it off (`errors_reviewed`), so that the acceptance it carried
        comes back with the answer, and no review of the carried head is filed meanwhile. With
        `label_waits_for_checks` they also count while the latest finished review of every roadmap folder of
        #number settles it (`settled_all`), label or no label: the wait may have taken the label off, and the
        acceptance it carried comes back once the rounds it waits for accept, so that its checks of the text
        are filed and the wait files no review of the carried head. Whatever `text_per_run`, `per_run`,
        `operator_prs` or a human approval say: when they end the wait (the checks paused, the pull request
        handed to the operator or approved), the label comes back on that acceptance instead of the head
        being reviewed again. A folder whose latest review refused (a head in between that was reviewed and
        not accepted) keeps the old rule: only a label that is on lets a record carry past it."""
        if labelled or not p.carry_accept:
            return labelled
        if p.label_waits_for_checks and settled_all(number):
            return True
        events = events_of(number)
        return bool(events) and errors_reviewed(cfg, author, events)

    settles: dict[int, bool] = {}

    def settled_all(number: int) -> bool:
        """Whether the latest finished review of every planned roadmap folder of #number, of whatever head,
        settles it (`settle_points`: it accepted, or with `carry_minor` found P3 points only and had its
        repair), read once. A done round whose verdict is not on the board's main is passed over, as the
        acceptance itself passes over it."""
        if number not in settles:
            folders = (plans_all if number in tags_whole else plans)[number][0]
            # (a done round with no verdict on the board's main reviewed nothing, as for `latest_reviewed`)
            mine = [j for j in reviews if pr_of(j) == number
                    and (j.state != "done" or j.id in prreview_verdicts(ctx, j.name, [j], "", texts))]
            at, _steps = settle_points(ctx, folders, mine, p.small_change_lines, texts, p.carry_minor)
            settles[number] = bool(folders) and set(folders) <= set(at)
        return settles[number]

    def waits_on(entry: dict) -> bool:
        """Whether `[prreview] label_waits_for_checks` holds the label of #N (`entry`) back: exactly the pull
        requests `file_for` files checks of the text for, in this run or a later one (`text_per_run` and
        `per_run` above 0, roadmap folders to review, an author `authors` and `skip_authors` admit, none of
        `operator_prs`, the operator's to file, and no human approval, which a push would dismiss: no check is
        filed for it, and the human has decided). An open gate round only puts the checks off to a later run."""
        number = int(entry["pr"])
        return bool(p.label_waits_for_checks and min(p.text_per_run, p.per_run) > 0 and entry.get("head")
                    and not plans[number][1] and number not in tags_whole and number not in p.operator_prs
                    and author_reviewed(p, entry.get("author", "")) and not entry.get("approved"))

    def under_way(mine: list[Job]) -> str:
        """The review rounds of a pull request under way (`OPEN_ROUND`) among `mine`, in words; '' for none."""
        busy = sum(1 for j in mine if j.under_way(OPEN_ROUND))
        return f"{busy} round{'s' if busy != 1 else ''} under way" if busy else ""

    def waits_for(number: int, entry: dict, mine: list[Job]) -> tuple[str, bool]:
        """(what the label of the accepted pull request #number waits for, '' for nothing; whether that is
        known): its review rounds under way, and its roadmap folders due a check of the title and description
        by the test `file_text_checks` makes (`checks_due`, against the heads `accepted_at` names). A text that
        could not be read says nothing of the checks: unknown, unless a round is under way."""
        got = pull_text(number)
        due = (len(checks_due(ctx, entry.get("head", ""), accepted_at[number], mine, got, texts))
               if got is not None else 0)
        what = "; ".join(x for x in (f"{due} roadmap folder(s) await a check of the title and description" if due
                                     else "", under_way(mine)) if x)
        return what, got is not None or bool(what)

    label_on: dict[int, bool] = {}          # the label of each pull request as this run leaves it
    undecided: set[int] = set()             # ... left as it was: a review is being finished, or GitHub did not answer
    held: set[int] = set()                  # ... off because it waits for its rounds (`label_waits_for_checks`)
    wait_notes: dict[int, str] = {}         # ... and what for, said with the first check this run files for it
    told: set[int] = set()                  # those whose title and description the label rule found unreadable
    stuck: set[int] = set()                 # ... whose label waits and could not be taken off: no check by this run
    resting: set[int] = set()               # ... without it, a review of the head being finished, the acceptance
    #                                         resting on a carried record the setting alone counts (checks paused)

    def label_off(entry: dict, why: str) -> bool:
        """Takes the label off #N (`entry`) for `why`, and the approval label with it, as every removal does; a
        write that fails is reported, and #N is undecided. Whether the label is off."""
        number = int(entry["pr"])
        try:
            pr_writer(ctx).write("DELETE", f"repos/{repo}/issues/{number}/labels/{quote(p.label, safe='')}")
            label_on[number] = False
            out.append(f"#{number}: {p.label} removed ({why})")
            if p.approval_label and p.approval_label in entry.get("labels", []) and number not in p.handed_over_prs:
                pr_writer(ctx).write("DELETE",
                                     f"repos/{repo}/issues/{number}/labels/{quote(p.approval_label, safe='')}")
                out.append(f"#{number}: {p.approval_label} removed ({p.label} is off)")
        except GHError as exc:
            undecided.add(number)
            unlabelled.append(str(exc).splitlines()[0][:160])
            out.append(f"#{number}: {p.label} on {repo} not removed ({str(exc).splitlines()[0][:160]})")
        return not label_on[number]

    def label_one(entry: dict) -> None:
        """The label rule for one pull request of the slice under way (the rule above)."""
        number, head, author = int(entry["pr"]), entry.get("head", ""), entry.get("author", "")
        labelled = p.label in entry.get("labels", [])
        label_on[number] = labelled
        if scoped(entry):
            # The scope gate: while a maintainer decides whether the roadmap belongs in the project, no
            # acceptance stands, the reviews' or a carried one (a folder that stopped at the check was not
            # reviewed), and the label comes off with the approval label.
            if labelled:
                label_off(entry, f"it carries {p.scope_label}")
            return
        # (a pull request whose folders all changed in their section tags only is filed no round; its label
        # follows the rule of any head on its whole plan: an earlier head's acceptance carried to this one)
        folders, why = plans_all[number] if number in tags_whole else plans[number]
        chore = bool(why) and not folders and p.chore_review
        if not head or not (labelled or folders or chore):
            return
        asked = layout_held.get(number, "")
        # A review that points out errors and waits for an answer (`errors_hold`): read here for a labelled
        # pull request, and below, before the label is added, for the others.
        checked = labelled and not asked
        errors = errors_at(number, author) if checked else ""
        if (asked or errors) and labelled:
            # A layout request stands (`layoutask`): the label is off until the README is in the layout,
            # whatever the reviews say; they go on as usual below. A review that points out errors keeps
            # it off until the review is answered, in the same way.
            try:
                pr_writer(ctx).write("DELETE", f"repos/{repo}/issues/{number}/labels/{quote(p.label, safe='')}")
                out.append(f"#{number}: {p.label} removed ({asked or errors})")
                labelled = label_on[number] = False
                if p.approval_label and p.approval_label in entry.get("labels", []) and number not in p.handed_over_prs:
                    pr_writer(ctx).write("DELETE",
                                         f"repos/{repo}/issues/{number}/labels/{quote(p.approval_label, safe='')}")
                    out.append(f"#{number}: {p.approval_label} removed ({p.label} is off)")
            except GHError as exc:
                unlabelled.append(str(exc).splitlines()[0][:160])
                out.append(f"#{number}: {p.label} on {repo} not removed ({str(exc).splitlines()[0][:160]})")
        mine = [j for j in reviews if pr_of(j) == number]
        if any(j.under_way(("claimed", "submitted")) and j.inputs.get("head") == head for j in mine):
            # being finished: its lane labels, or a later run does (that run alone, with `label_waits_for_checks`).
            # Its other folders get no review of a head that only moved (`unchanged_acceptance`): the review under
            # way decides for its own.
            if folders and p.carry_unchanged:
                source, known = unchanged_acceptance(ctx, repo, number, head, folders, mine, texts, p, threads,
                                                     batch, standing(number, author, labelled))
                if source or not known:
                    carried_prs.add(number)
            still, known = kept_folders(number, folders, mine, head)
            if known:
                close_untaken(number, mine, head, still)
            undecided.add(number)
            # (`label_waits_for_checks`: whatever that review finds, it is still to come; the label is off, and an
            # aggregate is told so, as for a round that is available)
            if waits_on(entry) and (not labelled or label_off(entry, f"waits: {under_way(mine)}")):
                undecided.discard(number)
                held.add(number)
            elif (not labelled and p.label_waits_for_checks and p.carry_accept and folders and settled_all(number)
                  and carried_acceptance(ctx, repo, number, head, folders, mine, texts, p, threads, batch)[0]):
                # (the checks paused: its acceptance rests on a carried record that counts without the label only
                # with this setting, and this run cannot give the label back. Named in the run's line, so that the
                # setting is not switched off before a run gives it back: docs/OPERATORS.md)
                resting.add(number)
            return
        accepted, reason = (folders_accepted(ctx, folders, mine, head, texts) if folders
                            else chore_accepted(ctx, repo, number, head, why, p, threads, batch) if chore
                            else (False, f"not reviewed: {why}" if why else "no roadmap folder to review"))
        if accepted and folders:
            accepted_at[number] = dict.fromkeys(folders, head)
        carried_note = kept_line = ""       # (the line of a label that stays: said below, once nothing holds it back)
        if not accepted and folders and p.carry_accept and standing(number, author, labelled):
            source, lines = carried_acceptance(ctx, repo, number, head, folders, mine, texts, p, threads, batch)
            if source:
                accepted, reason = True, f"carried from {source[:7]}"
                accepted_at[number] = reviewed_heads_at(ctx, folders, mine, source, texts)
                carried_prs.add(number)
                carried_note = (f"the acceptance of {source[:7]} carries to {head[:7]}: {lines} lines of repairs "
                                "inside the roadmap folders")
                if labelled:
                    kept_line = f"#{number}: {p.label} kept ({carried_note}, no review filed)"
        carried = False
        if not accepted and folders and set(folders) <= minor_settled(number, folders, mine, head):
            accepted, carried = True, True
            accepted_at[number] = {f: last_reviewed_head(mine, f, head) for f in folders}
        how: dict = {}
        if not accepted and folders and p.carry_unchanged:
            source, known = unchanged_acceptance(ctx, repo, number, head, folders, mine, texts, p, threads, batch,
                                                 standing(number, author, labelled), how=how)
            if not known:
                carried_prs.add(number)         # nothing is known this run: the label stays as it is, no review is filed
                undecided.add(number)
                out.append(f"#{number}: {p.label} not checked (the roadmap folders at {head[:7]} could not be "
                           "compared with those of an earlier head)")
                return
            if source:
                accepted, unchanged[number] = True, source
                accepted_at[number] = acceptance_sources(ctx, repo, number, source, folders, mine, texts, p, threads,
                                                         batch, standing(number, author, labelled))
                carried_prs.add(number)
                for job in mine:
                    if (job.state == "available" and (job.inputs.get("head") == head or job.id in kept_rounds)
                            and not job.inputs.get("text_check") and not job.inputs.get("operator_check")
                            and supersede(
                            ctx, job, f"Superseded: the roadmap folders of #{number} at {head[:7]} are those of "
                                      f"{source[:7]}, whose acceptance stands")):
                        out.append(f"#{number}: {job.id} superseded")
                if how.get("layout"):
                    # Only the order of a README's sections changed (or an overview pass, whose command posted
                    # the note): say so on the pull request, once.
                    reordered[number] = (source, list(how["layout"]), how.get("kind", "order"))
                    line = note_layout(ctx, repo, number, source, head, how["layout"], threads, batch,
                                       how.get("kind", "order"), bool(how.get("tags")))
                    if line:
                        out.append(line)
                if labelled:
                    kept_line = (f"#{number}: {p.label} kept (the roadmap folders at {head[:7]} are those of "
                                 f"{source[:7]}" + (layout_words(how.get("kind", "order"), how["layout"])
                                                    if how.get("layout") else "")
                                 + ", whose acceptance stands: the head only moved, no review filed)")
        if not accepted and folders and p.carry_unchanged_folders:
            still, known = kept_folders(number, folders, mine, head)
            if not known:
                carried_prs.add(number)         # as above: nothing is known this run
                undecided.add(number)
                out.append(f"#{number}: {p.label} not checked (the roadmap folders at {head[:7]} could not be "
                           "compared with those their last reviews read)")
                return
            close_untaken(number, mine, head, still)
            if set(folders) <= set(still):
                accepted = True
                accepted_at[number] = {f: last_reviewed_head(mine, f, still[f]) for f in folders}
                by_folder.add(number)
                carried_prs.add(number)
                if labelled:
                    kept_line = (f"#{number}: {p.label} kept (every roadmap folder at {head[:7]} holds the files "
                                 "its last review settled: no review filed)")
        if accepted:
            accepted_prs.add(number)
        if accepted and not labelled and not asked and not checked:
            errors = errors_at(number, author)        # before the label goes on: a review may keep it off
        # `label_waits_for_checks`: an accepted head whose label would be on waits while a round of it is under way
        # or one of its folders is due a check of its text; its label comes off, or is not added. Said when it
        # changes: the run that takes the label off, or, on a pull request without it, the run that files the first
        # check of the wait (`file_check`; nothing of the wait on the board yet: no round of it under way, no check
        # of its head's text). A run that files nothing for it says nothing.
        wait, known = (waits_for(number, entry, mine) if accepted and folders and not asked and errors == ""
                       and waits_on(entry) else ("", True))
        if not known:
            undecided.add(number)                     # nothing is known of its text this run: the label as it is
            told.add(number)                          # (one line: no check of that text is filed either)
            out.append(f"#{number}: {p.label} not checked (its title and description could not be read)")
            return
        if wait:
            if not labelled or label_off(entry, f"waits: {wait}"):
                held.add(number)
            else:
                stuck.add(number)                     # (a run whose token can take the label off files its checks)
            if not labelled and not under_way(mine) and not any(
                    j.inputs.get("text_check") and j.inputs.get("head") == head
                    and board.SUPERSEDED_LABEL not in j.labels for j in mine):
                wait_notes[number] = wait
            return
        if kept_line:
            out.append(kept_line)
        try:
            if accepted and asked:
                pass                                      # accepted, and waiting for the layout: no label yet
            elif accepted and errors != "":
                # accepted, and a review points out errors (or the reviews could not be read): no label yet
                if not checked:
                    out.append(f"#{number}: {p.label} not added ("
                               + (errors or "its reviews and comments could not be read") + ")")
            elif accepted and not labelled:
                pr_writer(ctx).write("POST", f"repos/{repo}/issues/{number}/labels", {"labels": [p.label]})
                out.append(f"#{number}: {p.label} added ("
                           + (carried_note if carried_note
                              else f"the roadmap folders at {head[:7]} are those of {unchanged[number][:7]}"
                              + (layout_words(reordered[number][2], reordered[number][1])
                                 if number in reordered else "")
                              + ", whose acceptance stands: the head only moved" if number in unchanged
                              else f"every roadmap folder at {head[:7]} holds the files its last review settled"
                              if number in by_folder
                              else f"every roadmap folder is settled at {head[:7]}: the last reviews accepted, or found "
                              "P3 points only and their repairs are in" if carried
                              else f"the AI review of {head[:7]} accepts "
                              + (f"all {len(folders)} roadmap folders" if len(folders) > 1 else "it")) + ")")
                label_on[number] = True
            elif labelled and not accepted:
                pr_writer(ctx).write("DELETE", f"repos/{repo}/issues/{number}/labels/{quote(p.label, safe='')}")
                label_on[number] = False
                out.append(f"#{number}: {p.label} removed ({reason})")
                if p.approval_label and p.approval_label in entry.get("labels", []) and number not in p.handed_over_prs:
                    # no accepted head, so a human approval is not all it needs: `roadmaps
                    # dependency-labels`, which keeps this label, would take it off only at its next run
                    pr_writer(ctx).write("DELETE",
                                         f"repos/{repo}/issues/{number}/labels/{quote(p.approval_label, safe='')}")
                    out.append(f"#{number}: {p.approval_label} removed ({p.label} is off)")
        except GHError as exc:
            undecided.add(number)
            unlabelled.append(str(exc).splitlines()[0][:160])
            out.append(f"#{number}: {p.label} on {repo} not {'added' if accepted else 'removed'} "
                       f"({str(exc).splitlines()[0][:160]})")

    made, waiting = 0, 0
    main_leaves = {str(f).rsplit("/", 1)[-1] for f in on_main}
    gap_plans: dict[str, set[str] | None] = {}

    def merged_suppliers(leaves: list[str]) -> dict[str, list[str] | None]:
        """With `[prreview] supplier_checks`: for each roadmap, the suppliers of its declared gaps that are
        on the base branch (`gap_suppliers`, read once a run), None when its plan could not be read."""
        if not p.supplier_checks:
            return {}
        gap_suppliers(ctx, [x for x in leaves if x not in gap_plans], batch, gap_plans)
        return {x: None if gap_plans.get(x) is None else sorted(gap_plans[x] & main_leaves) for x in leaves}

    text_due: list[tuple[int, dict, list[str], str, list[Job]]] = []
    passed: dict[int, set[str]] = {}

    def passed_at(number: int, folders, mine: list[Job], head: str) -> set[str]:
        """The folders of #number a pass accepted at an earlier head with the files they hold at `head`
        (`passed_folders`), read once."""
        if not p.carry_unchanged_folders or p.pre_passes <= 0:
            return set()
        if number not in passed:
            passed[number] = passed_folders(ctx, repo, head, folders, mine, texts, batch,
                                            layout_check if p.tags_only else None)
        return passed[number]

    def file_round(number: int, entry: dict, folder: str, ours: list[Job], mine: list[Job], extra: dict,
                   dispute: bool = False, note: str = "", answered: str = "", final: bool = False) -> bool:
        """Create one PRREVIEW job of `folder` of pull request `number` at its current head; False when
        it was not filed this run (its comments or, under the scope gate, its timeline could not be read).
        `answered`: the review of this folder whose answer at the unmoved head the round reads (a dispute
        or a text round); the worker that answered it is the one that may not take the round
        (`answer_worker`), else the worker that produced the head (`head_worker`). Under the scope gate a
        round of a pull request whose scope a maintainer decided (`decided`) says so (`scope_decided`): its
        brief tells the review not to stop at the scope check."""
        nonlocal made
        known = decided(number)
        if known is None:
            return False
        head, author = entry.get("head", ""), entry.get("author", "")
        leaf = folder.rsplit("/", 1)[-1]
        inputs = {"pr": number, "head": head, "owner": author, "name": leaf, "folder": folder}
        if len(plans_all[number][0]) > 1:
            inputs["roadmaps"] = list(plans_all[number][0])     # every folder, those changed in their tags alone too
        if number in tags_part:
            inputs["tags_only"] = list(tags_part[number])
        inputs.update(rereview_inputs(ours))
        if dispute:
            inputs.update({"rereview": False, "dispute_rereview": True})
        inputs.update(extra)
        # The suppliers of the folder's declared gaps that are on the base branch now (`supplier_checks`):
        # every round is filed with them (`suppliers_read`), and its brief puts what the folder says of them
        # in scope in whatever mode the lane then runs it (`lanes.prreview.supplier_scope`). A review of the
        # whole folder or of its change against the base reads all of them; an incremental re-review reads
        # what changed since the round it follows, so it is told to read as well the suppliers whose reading
        # that round's verdict does not record (`supplier_check`, `supplier_records`).
        if on_now := merged_suppliers([leaf]).get(leaf):
            inputs["suppliers_read"] = on_now
            before = next((j for j in ours if j.id == inputs.get("previous_job")), None)
            unread = set(on_now) - (supplier_records(ctx, [before], texts).get(before.id, set()) if before else set())
            if inputs["rereview"] and (unread or extra.get("supplier_check")):
                inputs["supplier_check"] = sorted(unread | set(extra.get("supplier_check") or []))
        if known:
            inputs["scope_decided"] = True
        # A pass before the final review, or the final review after the passes: a full review on the
        # review models, whatever the passes changed (`review_stage`; `final`: a pass left this head).
        passes = [j for j in ours if j.inputs.get("pre") and board.SUPERSEDED_LABEL not in j.labels]
        pooled = str(author).lower() in {str(x).lower() for x in cfg.roadmap.pool}
        stage = "final" if final or dispute or extra else review_stage(p, ours, pooled)
        pinned = {}
        if stage == "pre":
            inputs["pre"] = True
            pinned = {"requires_agent": p.pre_agent, "requires_model": p.pre_model}
        elif passes and len(passes) == len([j for j in ours if board.SUPERSEDED_LABEL not in j.labels]):
            inputs["rereview"] = False
            note = note or f" (the final review, after {len(passes)} pass{'es' if len(passes) != 1 else ''})"
        if inputs["rereview"] or dispute:
            if number not in threads:
                try:
                    threads[number] = prbatch.PullReader(ctx.gh, repo, [number], batch).comments(number)
                except GHError as exc:
                    threads[number] = None
                    out.append(f"#{number}: not filed this run (its comments could not be read: "
                               f"{str(exc).splitlines()[0][:160]})")
            if threads[number] is None:
                return False
            worker = answered and answer_worker(threads[number], answered)
            if worker := worker or head_worker(threads[number], head):
                inputs["not_worker"] = worker
        job = board.new_job(board.make_id("prreview", leaf, next_review_round(reviews, leaf)), inputs=inputs,
                            **pinned)
        if last_filed is not None:
            last_filed[leaf] = None      # (a creation that does not answer counts as made when the lock is given up)
        issue = ctx.board.create(job)
        if last_filed is not None:
            last_filed[leaf] = time.monotonic()
        job.number, job.state = issue, "available"
        reviews.append(job)
        filed.append(job)
        mine.append(job)
        made += 1
        if stage == "pre" and not note:
            note = f" (pass {len(passes) + 1} of at most {p.pre_passes} before the final review, on {p.pre_model})"
        if job.id in getattr(ctx.board, "reused", {}):
            out.append(f"#{number}: {job.id} already on the board as #{issue}")
        else:
            out.append(f"#{number}: {job.id} created{note}")
        return True

    def files_rounds(entry: dict) -> dict:
        """The roadmap folders `file_for` may file rounds for, by its conditions on the pull request (the
        order of the pass, `pass_order`): none for a chore, a pull request whose folders changed in their
        tags only, an author `[prreview] authors` and `skip_authors` leave out, a human approval, one of
        `operator_prs`, one that carries the scope label (`scoped`), or one a gate round of which is open."""
        number = int(entry["pr"])
        folders, why = plans[number]
        if (why or number in tags_whole or not entry.get("head") or not author_reviewed(p, entry.get("author", ""))
                or entry.get("approved") or number in p.operator_prs or scoped(entry)
                or any(pr_of(g) == number and g.state in OPEN_ROUND for g in gate_rounds)):
            return {}
        return folders

    def file_for(entry: dict) -> None:
        """The rounds of one pull request of the slice under way, one roadmap folder after another, at most
        `per_run` in the run (the rule above)."""
        nonlocal waiting
        number, head, author = int(entry["pr"]), entry.get("head", ""), entry.get("author", "")
        settled = number in accepted_prs or p.label in entry.get("labels", [])     # an accepted head: no dispute
        folders, why = plans[number]
        if why:
            out.append(f"#{number}: not reviewed ({why})")
            return
        if number in tags_whole:
            n = tags_whole[number]
            out.append(f"#{number}: tags only: {n} roadmap folder{'s' if n != 1 else ''}")
            return
        if number in tags_part:
            out.append(f"#{number}: not reviewed (tags only): " + ", ".join(tags_part[number]))
        if not folders or not author_reviewed(p, author) or not head:
            return
        if scoped(entry):
            # The scope gate: no review round, no check of the text, while a maintainer decides the scope.
            out.append(f"#{number}: no round filed: it carries {p.scope_label} (a maintainer decides its scope first)")
            return
        if entry.get("approved"):
            # A human has approved this head. A round that ends in a repair pushes to the branch, and
            # the content repository dismisses an approval on any push (2026-11-15: seventeen pull
            # requests were approved in forty minutes while checks of their text were queued).
            out.append(f"#{number}: no round filed: a human approval stands at {head[:7]}")
            return
        if number in p.operator_prs:
            out.append(f"#{number}: rounds filed by the operator (prreview.operator_prs)")
            return
        if any(pr_of(g) == number and g.state in OPEN_ROUND for g in gate_rounds):
            return
        mine = [j for j in reviews if pr_of(j) == number]
        if number in stuck:
            # (filed while the label is on, the checks would run beside both labels until a run that can label)
            out.append(f"#{number}: no check of its text filed ({p.label} could not be taken off; left to a run "
                       "that can)")
        elif number in accepted_at and p.text_per_run and not any(j.under_way(OPEN_ROUND) for j in mine):
            # An accepted pull request: its text may not be what the reviews of its folders read.
            text_due.append((number, entry, accepted_at[number], mine))
        if number in carried_prs:
            return             # small repairs on an accepted head: the acceptance carries, no round
        # (an accepted head needs no comparison: its folders are reviewed there, or settled by P3-only repairs)
        still, known = ({}, True) if number in accepted_prs else kept_folders(number, folders, mine, head)
        if not known:
            out.append(f"#{number}: no review filed (the roadmap folders at {head[:7]} could not be compared "
                       "with those their last reviews read)")
            return
        for folder in folders:
            ours = [j for j in mine if board.prreview_folder(j) == folder]
            if any(j.under_way(OPEN_ROUND) for j in ours):
                continue
            if folder in minor_settled(number, folders, mine, head):
                continue         # its last review accepted, or found P3 points only and the repair is in
            if still.get(folder, head) != head:
                continue         # settled at an earlier head, and the folder holds the files it held there
            same = [j for j in ours if j.inputs.get("head") == head]
            dispute = text_round = False
            moved_text = ""
            if same and settled:
                continue
            read_here = finished_reviews(same, head)
            # A pass before the final review that left the head where it was (it asked for nothing, or its
            # points were answered without a push): the final review reads this head.
            after_pass = bool(read_here) and bool(max(read_here, key=round_key).inputs.get("pre"))
            # ... and so does a pass that asked for nothing at an earlier head, when the folder holds the
            # files it read: the head moved in another folder (`passed_folders`).
            after_pass = after_pass or (not same and folder in passed_at(number, folders, mine, head))
            if p.scope_label and same and not after_pass:
                # The scope gate: a folder whose latest review of this head stopped at the scope check, or whose
                # rounds of this head were all closed while the pull request carried the label, has not been
                # reviewed. Once a maintainer has decided the scope (`decided`) it gets a full review; until then,
                # nothing more (the label is not on it: its review could not write it).
                verdict = latest_verdict(ctx, same, head, texts) if read_here else None
                stopped = (verdict or {}).get("status") == prreviews.SCOPE_CHECK
                closed = not read_here and all(board.SUPERSEDED_LABEL in j.labels for j in same)
                if (stopped or closed) and decided(number):
                    if made >= p.per_run:
                        waiting += 1
                    else:
                        file_round(number, entry, folder, ours, mine, {"rereview": False},
                                   note=" (a full review: a maintainer decided its scope)")
                    continue
                if stopped:
                    if decided(number) is False:
                        out.append(f"#{number}: no round filed for {folder}: its review of {head[:7]} stopped at the "
                                   f"scope check, and no maintainer has taken {p.scope_label} off")
                    continue
            if same and not after_pass:
                # 2026-11-02: a review answered without moving the head (the reply's answered record names the
                # reviewed head: a dispute) gets one more round, a full review by another worker; a head whose
                # reply moved it is re-reviewed by the ordinary path, and a head reviewed twice is settled.
                # 2026-11-10: unless the answer to the second review rewrote the title or description (its
                # record says `text`): that text gets one check round, an incremental one, and then the head
                # is settled (a revision whose second review asked only for a corrected description had it
                # corrected and stayed unapproved, with no round left to read the correction)
                # 2026-11-11: a check round of an accepted head's text (`text_check`) counts as that second
                # review: a correction it asks for that is answered without a push gets the same check round.
                # A text check starts a sequence of its own (the text it read is later than what the earlier
                # rounds of the head settled), so only the rounds from the latest one on count here.
                # 2026-11-17: whatever the records say, a title or description that is not the one the head's
                # latest review read (and did not accept) gets a round of the same kind (`text_moved`): an
                # author outside the pool leaves no record. `TEXT_ROUNDS` of them at one head, counted from its
                # latest check, and then the head is settled until it moves. (`rounds_due` follows this rule.)
                checks = [j for j in same if j.inputs.get("text_check")]
                if checks:
                    since = round_key(max(checks, key=round_key))
                    same = [j for j in same if round_key(j) >= since]
                rounds = sum(1 for j in same if j.inputs.get("text_rereview"))
                twice = bool(rounds) or any(j.inputs.get("dispute_rereview") or j.inputs.get("text_check")
                                            for j in same)
                verdict = latest_verdict(ctx, same, head, texts)
                pending = False
                if not rounds:
                    if number not in threads:
                        try:
                            threads[number] = prbatch.PullReader(ctx.gh, repo, [number], batch).comments(number)
                        except GHError as exc:
                            out.append(f"#{number}: comments not read ({str(exc).splitlines()[0][:160]})")
                            continue
                    if threads[number] is None:
                        continue             # an earlier step of this run could not read its comments
                    pending = (text_pending if twice else dispute_pending)(same, threads[number], head, verdict)
                if not pending:
                    # (the texts are read only for a head whose unaccepting review recorded the text it read)
                    if rounds < TEXT_ROUNDS and verdict and verdict.get("status") != "accepted" and verdict.get("text"):
                        moved_text = text_moved(same, verdict, pull_text(number))
                    if not moved_text:
                        if twice:
                            at_rest(out, number, folder, head, same, verdict)
                        continue
                dispute, text_round = pending and not twice, twice or bool(moved_text)
            if made >= p.per_run:
                waiting += 1
                continue
            extra = {"text_rereview": True, **({"text_digest": moved_text} if moved_text else {})} if text_round else {}
            file_round(number, entry, folder, ours, mine, extra, dispute,
                       answered=max(same, key=round_key).id if same and (dispute or text_round) else "",
                       final=after_pass)

    # The rounds an earlier pass set done as superseded but could not close (`supersede`): each is read by its
    # number first (a listing may still show one closed a moment ago as open), and closed only while it is open,
    # `state:done` and `superseded`.
    for job in [j for j in reviews if j.state == "done" and not j.closed and board.SUPERSEDED_LABEL in j.labels
                and pr_of(j) not in served and (not only or pr_of(j) == only)]:
        try:
            issue = ctx.board.issue(job.number)
            carried = [label["name"] for label in issue.get("labels", [])]
            if (issue.get("state") != "open" or board.SUPERSEDED_LABEL not in carried
                    or board.state_labels(carried) != ["done"]):
                job.closed = job.closed or issue.get("state") == "closed"
                continue
            ctx.board.close(job, "Set done as superseded by an earlier run; closed by the board.",
                            board.SUPERSEDED_LABEL)
        except GHError as exc:
            out.append(f"#{pr_of(job)}: {job.id} set done, not closed ({str(exc).splitlines()[0][:160]})")
            continue
        out.append(f"#{pr_of(job)}: {job.id} closed (set done as superseded by an earlier run)")

    # The untaken rounds of the pull requests the listing does not show (closed, or touching no roadmap
    # folder), ahead of the slices: a pass cut off in a slice has closed them.
    gone = [j for j in reviews if j.state == "available" and pr_of(j) not in live and pr_of(j) not in served
            and (not only or pr_of(j) == only)]
    unlisted = prbatch.PullReader(ctx.gh, repo, {pr_of(j) for j in gone}, batch)
    for job in gone:
        number = pr_of(job)
        try:
            data = unlisted.pull(number)
        except GHError as exc:
            out.append(f"#{number}: {job.id} not checked ({str(exc).splitlines()[0][:160]})")
            continue
        head, state = (data.get("head") or {}).get("sha", ""), data.get("state") or "?"
        if state != "open":
            note = f"Closed: #{number} is closed"
        elif head != job.inputs.get("head"):
            note = f"Superseded: #{number} is at {head[:7]}"
        else:
            continue
        try:
            closed = supersede(ctx, job, note)
        except GHError as exc:              # (one round that cannot be closed holds up no other, nor the slices)
            out.append(f"#{number}: {job.id} " + ("set done, not closed" if job.state == "done" else "not checked")
                       + f" ({str(exc).splitlines()[0][:160]})")
            continue
        if closed:
            out.append(f"#{number}: {job.id} superseded")

    # The slices of the pass, the pull requests whose rounds are due first (`pass_order`).
    order = pass_order(ctx, listed, {int(e["pr"]): files_rounds(e) for e in listed}, reviews, texts)
    for part in prbatch.chunks(order, batch if batch > 0 else PASS_SLICE):
        serve()
        part = [e for e in part if int(e["pr"]) not in served]
        if not part:
            continue
        readers[:] = [prbatch.PullReader(ctx.gh, repo, [int(e["pr"]) for e in part], batch)]
        threads.update({number: got.comments for number, got in readers[-1].found.items()})    # read with them
        part = [e for e in part if unmoved(e)]
        for entry in part:
            close_moved(entry)
        for entry in part:
            label_one(entry)
        for entry in part:
            file_for(entry)
    serve(force=True)
    # The pull requests decided by a later read than this pass's, or left to the next run: their labels are
    # not what this pass decided, so an aggregate of theirs is not told.
    left = served | moved
    undecided.update(left)
    accepted_prs.difference_update(left)

    # Aggregate pull requests (`[prreview] aggregate_prs`): the label is on exactly when every roadmap folder
    # the aggregate adds holds the files a member holds at a head the AI review accepts, or, for a folder no
    # other open pull request carries, the files a record of such an acceptance names (`aggregate_state`,
    # `aggregate_note`); a review that points out errors on the aggregate itself keeps it off, as on any
    # pull request.
    base = cfg.roadmap.active_dir.strip("/")
    settled = {n for n in accepted_prs if label_on.get(n)}
    # A member's folder that left its plan as changed in its section tags only settles an aggregate only when
    # the member's last finished review of it accepted (or the member's acceptance covers it): no aggregate
    # gets a label or a record of acceptance that no review stands behind.
    unreviewed: dict[int, set[str]] = {}
    for number, tagged in (tags_found.items() if aggregates and p.label else ()):
        for folder in sorted(set(tagged) - set(accepted_at.get(number, {}))):
            done = [j for j in reviews if pr_of(j) == number and board.prreview_folder(j) == folder
                    and j.state == "done" and board.SUPERSEDED_LABEL not in j.labels and j.inputs.get("head")]
            last = max(done, key=round_key) if done else None
            verdict = latest_verdict(ctx, [last], str(last.inputs["head"]), texts) if last else None
            if not verdict or verdict.get("status") != "accepted":
                unreviewed.setdefault(number, set()).add(folder)
    if aggregates and p.label:
        readers[:] = [prbatch.PullReader(ctx.gh, repo, [int(e["pr"]) for e in aggregates if e.get("head")], batch)]
    for entry in aggregates if p.label else []:
        number, head, author = int(entry["pr"]), entry.get("head", ""), entry.get("author", "")
        folders = review_plan(entry, cfg, on_main)[0]
        if not head or not folders or not unmoved(entry):
            continue
        labelled = p.label in entry.get("labels", [])
        path_of = {folder: f"{base}/{str(folder).strip('/')}" for folder in folders}
        members = {folder: [(int(e["pr"]), e.get("head", "")) for e in listed
                            if e.get("head") and folder in plans_all[int(e["pr"])][0]] for folder in folders}
        ids = prbatch.tree_ids(ctx.gh, repo, [(head, path_of[f]) for f in folders]
                               + [(h, path_of[f]) for f in folders for _n, h in members[f]], batch)
        events = events_of(number)
        recorded = aggregate_recorded(events, layout_trusted(cfg))
        state, note = aggregate_state(head, folders, path_of, members, ids, settled, undecided, recorded,
                                      unreviewed, held)
        errors = errors_at(number, author) if state else ""
        # Accepted: the record of the folders' files is kept current, so that the acceptance outlives the members.
        mine = {str(folder): ids.get((head, path_of[folder])) for folder in folders}
        if state and errors == "" and events is not None and any(
                not oid or oid not in recorded.get(folder, ()) for folder, oid in mine.items()) and all(mine.values()):
            try:
                pr_writer(ctx).write("POST", f"repos/{repo}/issues/{number}/comments",
                                     {"body": aggregate_note(head, mine)})
                out.append(f"#{number}: acceptance recorded for {len(mine)} roadmap folder"
                           f"{'s' if len(mine) != 1 else ''} at {head[:7]} (aggregate)")
            except GHError as exc:
                out.append(f"#{number}: acceptance record not posted ({str(exc).splitlines()[0][:160]})")
        try:
            if state is None or (state and errors is None):
                out.append(f"#{number}: {p.label} not checked (aggregate: "
                           + (note if state is None else "its reviews and comments could not be read") + ")")
            elif state and not errors and not labelled:
                pr_writer(ctx).write("POST", f"repos/{repo}/issues/{number}/labels", {"labels": [p.label]})
                out.append(f"#{number}: {p.label} added (aggregate: {note})")
            elif labelled and (not state or errors):
                pr_writer(ctx).write("DELETE", f"repos/{repo}/issues/{number}/labels/{quote(p.label, safe='')}")
                out.append(f"#{number}: {p.label} removed (aggregate: {errors or note})")
                if p.approval_label and p.approval_label in entry.get("labels", []) and number not in p.handed_over_prs:
                    pr_writer(ctx).write("DELETE",
                                         f"repos/{repo}/issues/{number}/labels/{quote(p.approval_label, safe='')}")
                    out.append(f"#{number}: {p.approval_label} removed ({p.label} is off)")
            elif state and errors:
                out.append(f"#{number}: {p.label} not added (aggregate: {errors})")
        except GHError as exc:
            out.append(f"#{number}: {p.label} on {repo} not {'added' if state else 'removed'} "
                       f"({str(exc).splitlines()[0][:160]})")

    if waiting:
        out.append(f"{waiting} review job(s) wait ([prreview] per_run = {p.per_run})")
    due = [d for d in text_due if d[0] not in left]
    if due and text_room(p, made) > 0:
        # Read again, in one batch: one whose head moved since its slice was read gets no check of the text for
        # the head it left.
        fresh = prbatch.PullReader(ctx.gh, repo, [d[0] for d in due], batch)
        due = [d for d in due if still_at(fresh, d[0], d[1].get("head", ""))]

    def file_check(number: int, entry: dict, folder: str, ours: list[Job], mine: list[Job], extra: dict, **kw) -> bool:
        """`file_round` for a check of the text; the first one filed for a pull request whose label waits, with
        nothing of the wait on the board before, says what the label waits for (`wait_notes`)."""
        filed_it = file_round(number, entry, folder, ours, mine, extra, **kw)
        if filed_it and number in wait_notes:
            out.append(f"#{number}: {p.label} waits ({wait_notes.pop(number)})")
        return filed_it

    if due and p.text_per_run:
        file_text_checks(ctx, listed, due, texts, file_check, lambda: made, out, pr_texts, told, merged_suppliers)
    named = (held | resting) - left
    if named:
        # (one line a run, as for the rounds that wait for `per_run`: a wait for a round under way alone, or for
        # checks put off, has no line of its own; and while the checks are paused, the pull requests whose label
        # a run cannot give back yet)
        out.append(f"{len(named)} pull request(s) without {p.label} wait for their review rounds: "
                   + ", ".join(f"#{n}" for n in sorted(named)))
    kept_here = [j for j in available if j.id in kept_rounds and j.state == "available" and pr_of(j) not in left]
    for number in sorted({pr_of(j) for j in kept_here}):
        count = sum(1 for j in kept_here if pr_of(j) == number)
        out.append(f"#{number}: {count} review{'s' if count != 1 else ''} nobody took kept at "
                   f"{live[number]['head'][:7]} (the folder holds the files of the head the job names)")
    return reviews, filed, unlabelled, set(moved)


def dependency_depths(listed: list[dict], bodies: dict[int, dict | None], label: str) -> dict[int, int]:
    """How deep each open pull request of `listed` sits in the dependency graph of the open pull
    requests: 0 for one that waits for nothing (without `label`, when one is given: `roadmaps
    dependency-labels` keeps that label on exactly the pull requests that wait; else when its
    description names no open pull request), otherwise one more than the deepest open pull request its
    description names (`overlaps.declared_items` of `bodies`: its `<!-- depends-on -->` block and its
    prose), 1 when it names none. A cycle is cut where it closes."""
    live = {int(e["pr"]) for e in listed}
    labelled = {int(e["pr"]) for e in listed if label and label in e.get("labels", [])}
    edges: dict[int, set[int]] = {}
    for e in listed:
        n = int(e["pr"])
        body = (bodies.get(n) or {}).get("body") or ""
        edges[n] = {m for m, _roadmap in overlaps.declared_items(body, own=n) if m and m in live and m != n}
    depth: dict[int, int] = {}

    def walk(n: int, path: set[int]) -> int:
        if n in depth:
            return depth[n]
        if not (n in labelled if label else edges.get(n)):
            depth[n] = 0
            return 0
        path.add(n)
        d = 1 + max((walk(m, path) for m in sorted(edges.get(n, ())) if m not in path), default=0)
        path.discard(n)
        depth[n] = d
        return d

    for n in sorted(live):
        walk(n, set())
    return depth


def own_rewrites(ctx, jobs: list[Job], texts: dict) -> dict[str, set[str]]:
    """The writes of a pull request's title and description that its own checks of the text made, among
    `jobs` (its PRREVIEW jobs): the digest of the text a write replaced -> the digests of the texts such
    writes left (`rewrote` of a check's verdict, `summary.text_digest`). A check that accepts the text and
    applies its own small corrections to the description records its write (`PRReviewLane.close_round`);
    no other writer leaves such a record, so an edit by an author or by anyone else is never one."""
    out: dict[str, set[str]] = {}
    for job in jobs:
        if not job.inputs.get("text_check"):
            continue
        wrote = (prreview_verdicts(ctx, job.name, [job], "", texts).get(job.id) or {}).get("rewrote")
        if isinstance(wrote, dict) and wrote.get("from") and wrote.get("to"):
            out.setdefault(str(wrote["from"]), set()).add(str(wrote["to"]))
    return out


def rewritten(start: str, rewrites: dict[str, set[str]]) -> set[str]:
    """The texts the pull request's own writes (`own_rewrites`) lead to from the text whose digest is
    `start`, one after another, `start` included."""
    seen, todo = {start}, [start]
    while todo:
        for after in rewrites.get(todo.pop(), ()):
            if after not in seen:
                seen.add(after)
                todo.append(after)
    return seen


def text_read(ctx, ours: list[Job], at: str, head: str, digest: str, texts: dict,
              rewrites: dict[str, set[str]] | None = None) -> tuple[bool, str]:
    """(whether a review of one roadmap folder read the pull request's text whose digest is `digest`, the
    digest the latest review read). `ours` are the folder's PRREVIEW jobs, `head` the pull request's
    current head and `at` the head reviewed for the folder (`head`, or the earlier head an acceptance
    comes from). The later of the latest review of `head` and the latest review of `at` decides (a
    check of the text filed at `head` after the acceptance is later; an older review of `head`, such as
    one a reset of the branch brings back, is not, and never stands in for the review the acceptance
    comes from): its verdict's `text` (the digest the worker records from the text it fetched when the
    round started), whatever the round was filed for. When that verdict records none and the review
    is a check of the text filed for `digest`, it finished on a worker of an older build, which records
    none: it counts as having read that text, so that it is not filed again on every run. An older
    check never overrides a newer verdict's digest. A text the pull request's own checks of the text
    wrote over the text read, one write after another (`rewrites`, from `own_rewrites`), counts as read
    too: the check that wrote it read the whole text, and nothing but those writes changed it since."""
    found = [latest_reviewed(ctx, [j for j in ours if j.inputs.get("head") == h], h, texts)
             for h in dict.fromkeys((head, at))]
    found = [(j, v) for j, v in found if v is not None]
    job, verdict = max(found, key=lambda x: round_key(x[0]), default=(None, None))
    reviewed = str((verdict or {}).get("text") or "")
    if reviewed:
        return digest in rewritten(reviewed, rewrites or {}), reviewed
    checked = str(job.inputs.get("text_digest") or "") if job and job.inputs.get("text_check") else ""
    return bool(checked) and digest in rewritten(checked, rewrites or {}), ""


def gap_suppliers(ctx, names: list[str], batch: int, known: dict[str, set[str] | None]) -> None:
    """Records in `known`, for each roadmap of `names`, the suppliers its plan on the board's main
    declares gaps against (`design/plan.json`, `gaps[].supplier`; none for a roadmap without a plan,
    which is any roadmap the board did not write), or None when GitHub did not serve the plan this run.
    The plans are read in batches (`prbatch.verdict_texts`), one REST read for each the batch left out."""
    repo = ctx.cfg.repositories.packages_repo()
    paths = {name: f"{board.package_dir(ctx.cfg.board.packages_dir, name)}/design/plan.json" for name in dict.fromkeys(names)}
    got = prbatch.verdict_texts(ctx.gh, repo, list(paths.values()), batch) if paths else {}
    for name, path in paths.items():
        text = got.get(path)
        if path not in got:
            try:
                text = ctx.gh.raw_file(repo, path)
            except GHError as exc:
                if "404" not in str(exc):
                    known[name] = None
                    continue
                text = None
        try:
            plan = json.loads(text) if text else {}
        except ValueError:
            plan = {}
        gaps = plan.get("gaps") if isinstance(plan, dict) else None
        known[name] = {str(g["supplier"]).strip() for g in gaps or [] if isinstance(g, dict)
                       and str(g.get("supplier") or "").strip().lower() not in ("", "none")}


def supplier_records(ctx, jobs: list[Job], texts: dict) -> dict[str, set[str]]:
    """Job id -> the gap suppliers whose passages its review read, as the verdict records them
    (`suppliers_read`, the worker's own record, `lanes.prreview.supplier_record`), for the finished
    reviews among `jobs` filed with any. The job's inputs say only what the round was filed to read: a
    worker whose build predates the record may have run it on a brief that named none of them, and its
    verdict records none."""
    out: dict[str, set[str]] = {}
    for job in jobs:
        if job.inputs.get("suppliers_read") and job.state == "done" and board.SUPERSEDED_LABEL not in job.labels:
            got = (prreview_verdicts(ctx, job.name, [job], "", texts).get(job.id) or {}).get("suppliers_read")
            out[job.id] = {str(s) for s in got} if isinstance(got, list) else set()
    return out


def suppliers_due(ours: list[Job], on_main: list[str], at: str, head: str, recorded: dict[str, set[str]]) -> list[str]:
    """The suppliers of a roadmap folder's declared gaps that are on the base branch (`on_main`) and that
    no review read there in the files whose acceptance stands. Every round filed for a folder is filed
    with the gap suppliers on the base branch at that moment, and its brief has it read what the folder
    says of them, in whatever mode it runs (`lanes.prreview.supplier_scope`); the worker that ran it
    records them in its verdict (`recorded`, from `supplier_records`), and only that record counts: a
    worker of an older build ran the round on a brief that named none. A record counts
    for the files its round read and no others: those of the head the folder's acceptance comes from
    (`at`) and those of the pull request's head now (`head`, a check filed there since). A review of
    another head does not count, whatever followed it: when a head restores the files of an earlier
    acceptance, which is carried to it, a check made on the revision in between says nothing of the
    restored contracts. Only a finished round counts (`finished_reviews`): one closed as superseded, or
    closed by hand before it ran, read nothing, and one still open keeps the pull request from being
    filed again (`OPEN_ROUND`) without counting as read. A folder whose rounds at those heads have no
    record (they predate it, or the supplier merged after they were filed) is due for every supplier on
    the base branch.
    2026-11-13: a roadmap accepted two days before its only gap supplier merged kept saying that its
    definitions could not be stated for want of that supplier, through a check of its text and two
    housekeeping pushes, until it merged."""
    heads = {str(h) for h in (at, head) if h}
    read = {s for h in heads for j in finished_reviews(ours, h) for s in recorded.get(j.id, ())}
    return sorted(set(on_main) - read)


def text_room(p, made: int) -> int:
    """How many checks of the text a run may still file once it has filed `made` other rounds (`p`: `[prreview]`):
    at most `text_per_run`, within what `per_run` leaves; with `label_waits_for_checks`, at least one while
    `text_per_run` and `per_run` are above 0, beyond `per_run` if need be, so that the checks a label waits for
    are not put off for as long as other rounds fill `per_run`."""
    room = min(p.text_per_run, p.per_run - made)
    return max(room, 1) if p.label_waits_for_checks and min(p.text_per_run, p.per_run) > 0 else room


def checks_due(ctx, head: str, heads: dict[str, str], mine: list[Job], got: dict, texts: dict
               ) -> list[tuple[str, str, str]]:
    """(folder, the digest of the text, why) for each roadmap folder of an accepted pull request that is due a
    check of its title and description (`file_text_checks`): no review of it read the text `got`
    ({title, body}) (`text_read`, against the head reviewed for it in `heads`, with the pull request's own
    rewrites, `own_rewrites`). `mine`: its PRREVIEW jobs; `head`: its current head."""
    digest = summary.text_digest(got["title"], got["body"])
    rewrites = own_rewrites(ctx, mine, texts)
    due = []
    for folder, at in heads.items():
        read, reviewed = text_read(ctx, [j for j in mine if board.prreview_folder(j) == folder], at, head,
                                   digest, texts, rewrites)
        if not read:
            due.append((folder, digest, "changed since its review" if reviewed else "its review did not record it"))
    return due


def file_text_checks(ctx, listed: list[dict], due: list, texts: dict, file_round, made, out: list[str],
                     read: dict[int, dict | None] | None = None, told: set[int] = frozenset(),
                     merged_suppliers=None) -> None:
    """The check rounds of accepted pull requests' title and description (`[prreview] text_per_run`),
    filed by `sync_pr_reviews` after its other rounds, within `[prreview] per_run` (`text_room`: with
    `label_waits_for_checks`, at least one a run whatever the other rounds took). `told`: the pull requests
    whose unreadable text the label rule has already reported in this run (one line for the two).

    `due` holds the pull requests an AI review accepts, by any of `sync_pr_reviews`'s routes, with no
    round under way: (number, listing entry, {roadmap folder: the head reviewed for it}, PRREVIEW
    jobs). Their titles and descriptions are read in batches (`prbatch.pull_texts`). A review reads
    the text against its own folder's change only, so each folder is checked on its own: a folder is
    due when no review of it read the current text (`text_read`, `summary.text_digest`), because the
    text changed since or the review predates the record. A change the pull request's own checks of the
    text made (`own_rewrites`: a check that accepted the text and applied its small corrections to the
    description) counts as read for every folder whose review read the text it replaced: else one
    folder's correction makes every other folder due, and their corrections make it due again. A change
    by anyone else is read by no review yet. A due folder gets one incremental round
    (`text_check`, with the digest as `text_digest`). With `[prreview] label_waits_for_checks` a pull
    request with a folder due (`checks_due`, the test made here, which the label rule of `sync_pr_reviews`
    makes too) does not carry `[prreview] label`, nor while its checks are under way: the label goes on
    once the last of them accepts, with no further round. The folders due are taken least deep in the
    dependency graph first (`dependency_depths`: a pull request that waits for nothing, then one
    waiting only for those, and so on), then `awaiting-review` before the rest, non-drafts before
    drafts, oldest first, the folders of one pull request together, so that the pull requests
    closest to merging have their text checked first. The worker whose reply answered the folder's
    latest review at this head may not take its check (`file_round`'s `answered`).

    With `[prreview] supplier_checks`, a folder is due as well when a supplier of one of its declared
    gaps is on the base branch and no review of the folder read it there (`suppliers_due`;
    `merged_suppliers`: roadmap -> those suppliers, None when its plan could not be read, which leaves
    the folder as it is for this run). Its round is the same check round, with the suppliers to read
    against as `supplier_check`: it reads the folder's supplier contracts against the merged
    suppliers, and the text."""
    cfg, p = ctx.cfg, ctx.cfg.prreview
    room = text_room(p, made())
    if room <= 0:
        return
    bodies = read or prbatch.pull_texts(ctx.gh, cfg.repositories.content, [int(e["pr"]) for e in listed],
                                        cfg.board.graphql_batch)
    ready = []
    # The plans of every candidate's folders in one batched pass: read folder by folder, an accepted pull
    # request with one roadmap costs a query of its own on every run, whatever is filed.
    on_main = merged_suppliers(list(dict.fromkeys(
        str(folder).rsplit("/", 1)[-1] for _n, _e, heads, _m in due for folder in heads))) if merged_suppliers else {}
    for number, entry, heads, mine in due:
        got = bodies.get(number)
        if got is None:
            if number not in told:            # (`told`: the label rule has said so for this run)
                out.append(f"#{number}: text not checked (its title and description could not be read)")
            continue
        head = entry.get("head", "")
        merged_in: set[str] = set()
        for folder, at in heads.items():
            ours = [j for j in mine if board.prreview_folder(j) == folder]
            on = on_main.get(str(folder).rsplit("/", 1)[-1]) or []
            merged = suppliers_due(ours, on, at, head, supplier_records(ctx, ours, texts)) if on else []
            if merged:
                # (the same round reads the text as well: no check of the text besides it)
                merged_in.add(folder)
                ready.append((number, entry, folder, summary.text_digest(got["title"], got["body"]), mine,
                              f"a check against {'a supplier' if len(merged) == 1 else 'suppliers'} now on "
                              f"{cfg.project.branch}: {', '.join(merged)}", {"supplier_check": merged}))
        ready += [(number, entry, folder, digest, mine, "a check of its title and description: " + why, {})
                  for folder, digest, why in checks_due(ctx, head, heads, mine, got, texts) if folder not in merged_in]
    if not ready:
        return
    depths = dependency_depths(listed, bodies, p.dependency_label)
    review_label = cfg.replies.awaiting_review
    ready.sort(key=lambda x: (depths.get(x[0], 0), review_label not in x[1].get("labels", []),
                              bool(x[1].get("draft")), x[0]))
    filed = 0
    for number, entry, folder, digest, mine, why, more in ready:
        if filed >= room:
            break
        ours = [j for j in mine if board.prreview_folder(j) == folder]
        # The worker that answered the folder's latest review at this head (a P3-only repair of its text,
        # say) wrote what the check reads: it may not take the check, whoever answered the other folders.
        last = previous_review(ours)
        if file_round(number, entry, folder, ours, mine, {"text_check": True, "text_digest": digest, **more},
                      note=f" ({why}; dependency depth {depths.get(number, 0)})",
                      answered=last.id if last else ""):
            filed += 1
    if len(ready) > filed:
        out.append(f"{len(ready) - filed} roadmap folder(s) of accepted pull requests wait for a check of their "
                   f"text ([prreview] text_per_run = {p.text_per_run})")


def stale(ctx, shared: claims.Claims | None, release: bool) -> list[str]:
    cfg, out = ctx.cfg, []
    cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=cfg.board.stale_hours)
    now = int(dt.datetime.now(dt.timezone.utc).timestamp())
    issues = {i["number"]: i for i in ctx.gh.api(
        f"repos/{cfg.repositories.board_repo()}/issues?labels={cfg.board.namespace_label}&state=open&per_page=100", paginate=True)}
    for job in ctx.board.list_jobs(("claimed",)):
        lease = shared.read(claims.job_key(cfg.project.name, job.id)) if shared else None
        updated = dt.datetime.fromisoformat(issues.get(job.number, {}).get("updated_at", "1970-01-01T00:00:00Z").replace("Z", "+00:00"))
        if claims.lease_live(lease, now) or updated > cutoff:
            continue
        out.append(f"{job.id}: claimed, no lease and no activity since {updated:%Y-%m-%d %H:%M}")
        if release:
            ctx.board.set_state(job, "available", f"Released: no live lease and no activity for {cfg.board.stale_hours:g} hours.")
    subs = ctx.gh.api(f"repos/{cfg.repositories.packages_repo()}/pulls?state=closed&sort=updated&direction=desc&per_page=100")
    closed_unmerged = set()
    for p in subs or []:
        sub = board.decode_submission(p.get("body") or "")
        if sub and not p.get("merged_at"):
            closed_unmerged.add(sub["job"])
    for job in ctx.board.list_jobs(("submitted",)):
        if job.id in closed_unmerged:
            out.append(f"{job.id}: its submission was closed unmerged")
            if release:
                ctx.board.set_state(job, "available", "Released: the submission pull request was closed without merging.")
    return out
