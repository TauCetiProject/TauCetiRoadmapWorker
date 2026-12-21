"""The board pull request of a design or package, kept open while it is reviewed and red-teamed.

`board intake` does not merge a design or package submission: it labels the pull request
`needs-review`, pins the review brief as its first comment, records the author, and creates the
review job, which names the pull request (`board_pr`). From then on every step is on that pull
request: a review or red-team pass is a comment in the shape prreviews.py reads (from a worker,
or from a browser model a listed login drives), a fix pushes to its branch, and the next round
reviews the new head. `scan` (run by `board intake`) reads the comments and advances:

* a review: accepted moves a design on (the pull request is merged, the package job follows) and
  a package to its red-team rounds; needs_changes opens the fix round for the pull request's owner;
  rejected, or too many rounds, parks it for a human;
* a red-team pass completes its pass job at the head it reviewed; a round whose passes all reviewed
  one package opens the round's fix, and a pass done at a head whose package has changed since is
  reopened for the current head;
* a fix that was pushed is done, and the next review or red-team round follows; after the last
  red-team round's fix the pull request is merged, the port job created and the roadmap inserted
  into the merge order when it is absent (moved after its last supplier when the order lists it
  above one). A merge the intake's checks refuse leaves the fix
  submitted, and every scan tries the merge again (no new push needed).

At every merge a pull request may carry the deliverables of the jobs that wrote it, and, for an
explorer import, the files its import marker declares (`explorer.import_deliverables`: the
explorer's review.json, which no board job writes), each through the same checks.

A comment counts only from a login of `[review] comment_reviewers`, the board's bots, or the
worker that claimed the job (its claim note on the job's issue names the login); it must review
the current head (an older one is answered once as stale), be independent of the authors in the
configured separation mode, and keep the contract the review and red-team lanes keep
(`prreviews.contract_problems`: no acceptance with a P1 or P2 finding, the adversarial table, only
declared gaps, a pass by its job's family of models), else it is answered once as not counted.
`reviewing` from a listed login claims an open review; a worker that holds one is never preempted,
and both reviews count. Reports and the verdict are copied to the board's main when a round ends,
so they outlive the pull request.
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import re
import time
import tomllib

from . import board, claims, depgraph, explorer, filed, prompts, prreviews, sources
from .board import Job, Outcome
from .config import STAMP, adds_to_suppliers, gap_mode, held_mode, stamp, stamped
from .gh import GHError, check_fence, not_found
from .lanes.base import scope_decision_values

NEEDS_REVIEW = "needs-review"
BRIEF_MARK = "tauceti-roadmap-review-brief"
AUTHOR_NOTE = "Intake: authored by `{login}` ({agent}, {model}) in #{pr}."   # board.AUTHOR_NOTE reads it
COMMENT_CLAIM_TTL = 4 * 3600   # a `reviewing` comment holds the review this long (a browser review takes hours)


def now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


def written(comment: dict) -> float | None:
    """When a comment was written (its `created_at`, epoch seconds), or None when it does not say."""
    try:
        return dt.datetime.fromisoformat(str(comment.get("created_at") or "")).timestamp()
    except ValueError:
        return None


def repo(ctx) -> str:
    return ctx.cfg.repositories.packages_repo()


def jobs_of(pr: int, jobs: list[Job]) -> list[Job]:
    """The reviews, red-team passes and fixes working on a board pull request."""
    return [j for j in jobs if j.inputs.get("board_pr") == pr]


def authors_of(pr: int, sub_job: str, jobs: list[Job]) -> list[Job]:
    """The design or package a board pull request carries and the fixes pushed to it."""
    return [j for j in jobs if (j.inputs.get("review_pr") == pr or j.id == sub_job
                                or (j.kind == "fix" and j.inputs.get("board_pr") == pr))
            and j.kind in ("design", "package", "fix")]


def put_file(ctx, path: str, text: str, message: str) -> None:
    """Write a file to the board's main through the contents API (replacing it if it exists)."""
    payload = {"message": message, "content": base64.b64encode(text.encode()).decode()}
    try:
        payload["sha"] = ctx.gh.api(f"repos/{repo(ctx)}/contents/{path}")["sha"]
    except (GHError, KeyError, TypeError):
        pass
    ctx.gh.write("PUT", f"repos/{repo(ctx)}/contents/{path}", payload)


# --- the brief pinned on the pull request ------------------------------------------------------------

def raw(ctx, sha: str, path: str) -> str:
    return f"https://raw.githubusercontent.com/{repo(ctx)}/{sha}/{path}"


def brief(ctx, job: Job, pr: dict) -> str:
    """The brief a browser model reads on the pull request: the job, the files at the head, the
    principles, the review shape, the rules for sources it cannot hold, and the maintainers' recorded
    decisions on scope as every reviewing brief gives them (`lanes.base.scope_decision_values`)."""
    cfg, head = ctx.cfg, pr["head"]["sha"]
    pkg = board.package_dir(cfg.board.packages_dir, job.name)
    j = board.parse_job_id(job.id)
    design = j.subject == "DESIGN" or job.kind == "design"
    names = ("design/README.md", "design/plan.json", "sources.toml") if design else \
        ("README.md", "Suggested.lean", "metadata.toml", "sources.toml")
    mode = "contract" if design else web_mode(ctx, job, pkg, head)
    if mode == "add":
        names += web_addition_files(ctx, pkg, head)
    files = "\n".join(f"- {raw(ctx, head, f'{pkg}/{n}')}" for n in names)
    head_line = (prreviews.redteam_head(j.round, j.pass_ or "a", "<agent>", head) if job.kind == "redteam"
                 else prreviews.review_head("<agent>", head))
    values = {"JOB": job.id, "ROADMAP": job.name, "SUBJECT": "design" if design else "package", "ROUND": str(j.round),
              "FILES": files, "HEAD": head[:7], "HEAD_LINE": head_line,
              "PR": f"https://github.com/{repo(ctx)}/pull/{pr['number']}",
              "ORDER": raw(ctx, "main", cfg.roadmap.merge_order_file) if cfg.roadmap.merge_order_repo == "packages"
              else f"`{cfg.roadmap.merge_order_file}` in {cfg.repositories.content}",
              "CONTENT_REPO": cfg.repositories.content, "ACTIVE_DIR": cfg.roadmap.active_dir,
              "COMPLETED_DIR": cfg.roadmap.completed_dir, "MAX_LEAN_LINES": str(cfg.gates.max_lean_lines),
              "KIND": "red-team pass" if job.kind == "redteam" else "review", "GAPS": web_gaps(ctx, pkg, head),
              "SIGN": web_signing(ctx, job), "PACKAGE": pkg, "FILED": web_filed(ctx, job, pkg, head),
              **scope_decision_values(cfg)}
    if design:
        mode = gap_mode(cfg)
    return (prompts.render("review-web", values, mode=mode)
            + f"\n<!-- {BRIEF_MARK} {json.dumps({'job': job.id, **stamp(mode)})} -->\n")


def web_filed(ctx, job: Job, pkg: str, head: str) -> str:
    """The web brief's filed text (`filed`): the package's `filed.md` at the head, as a link, with the fixed words
    `filed.CUT` when the file says that part of it may be cut (`filed.is_cut`); else, when GitHub answers that the
    head has no such file, the board issue of the target the roadmap came from (`filed.origin_issue`), whose first
    post holds its form as filed; else the fixed words `filed.NONE`. Any other failed read is raised: the pin is
    tried again at the next run, as every other failed read of the intake is."""
    path = f"{pkg}/{filed.FILE}"
    try:
        text = ctx.gh.raw_file(repo(ctx), path, head)
        return (f"{raw(ctx, head, path)} (each target's form under fixed headings, every line quoted as data)"
                + (filed.CUT if filed.is_cut(text) else ""))
    except GHError as exc:
        if not not_found(exc):
            raise
    number = filed.origin_issue(job)
    if number:
        return (f"https://github.com/{ctx.cfg.repositories.board_repo()}/issues/{number} (the board issue of the "
                "target this roadmap was made from: its first post holds the form as filed; the comments below it "
                "are not the filed text)")
    return filed.NONE


def web_mode(ctx, job: Job, pkg: str, head: str) -> str:
    """The `[roadmap] supplier_gaps` mode a comment review of a package follows: the configuration's, except
    that a red-team pass follows the mode the package was accepted in, which its acceptance stamped on the
    jobs it released (`config.held_mode` of the pass's inputs, `lanes.base.accepted_mode`)."""
    if job.kind == "redteam":
        return held_mode(ctx.cfg, job.inputs)
    return gap_mode(ctx.cfg)


def comment_mode(ctx, comments: list[dict], comment: dict, parsed) -> str:
    """The mode a review comment was written in: the stamp of its worker's marker, else that of the brief
    pinned on the pull request (`brief_mode`)."""
    return stamped(parsed.worker) if parsed.worker else brief_mode(ctx, comments, comment)


def acceptance_mode(ctx, reviews) -> str:
    """The mode an acceptance by the comment reviews `reviews` is made in: "add" when the configuration is
    "add" and every accepting review was written in it (`Parsed.mode`); "contract" otherwise, so that a
    review written from a brief under "contract" accepts the package under "contract"."""
    return "add" if adds_to_suppliers(ctx.cfg) and reviews and all(p.mode == "add" for _c, p in reviews) \
        else "contract"


def brief_mode(ctx, comments: list[dict], review: dict) -> str:
    """The mode of the brief a comment review without a worker's marker was written from: the stamp of the
    brief pinned on the pull request (`BRIEF_MARK`), "contract" when it has none or was rewritten after the
    review was posted (the review read an earlier text)."""
    for c in comments:
        body = c.get("body") or ""
        if BRIEF_MARK in body and (c.get("user") or {}).get("login") in (ctx.cfg.board.bot_logins + [ctx.operator]):
            m = re.search(re.escape(BRIEF_MARK) + r" (\{.*?\}) -->", body)
            try:
                data = json.loads(m.group(1)) if m else {}
            except ValueError:
                data = {}
            posted, rewritten = str(review.get("created_at") or ""), str(c.get("updated_at") or "")
            return "contract" if posted and rewritten and rewritten > posted else stamped(data)
    return "contract"


def web_addition_files(ctx, pkg: str, head: str) -> tuple[str, ...]:
    """Under `[roadmap] supplier_gaps = "add"`: the package's record of its supplier additions and the units it
    adds to other roadmaps (`additions/<slug>.md`), for the brief's list of files; none without a record."""
    from . import additions
    try:
        data = json.loads(ctx.gh.raw_file(repo(ctx), f"{pkg}/{additions.RECORDS}", head))
    except (GHError, ValueError):
        return ()
    items = data.get("additions") if isinstance(data, dict) else None
    own = pkg.rsplit("/", 1)[-1]
    slugs = [str(r.get("slug")) for r in items or [] if isinstance(r, dict) and r.get("slug") and r.get("supplier")
             and str(r.get("supplier")).rsplit("/", 1)[-1] != own and additions.SLUG.fullmatch(str(r.get("slug")))]
    return (additions.RECORDS, *(f"{additions.FOLDER}/{slug}.md" for slug in slugs))


def web_signing(ctx, job: Job) -> str:
    """Which agent names a browser model signs with, for the brief: any for a review; for a red-team
    pass, a name of the family of models each pass of the round is for (`prreviews.contract_problems`)."""
    if job.kind != "redteam":
        return "with your agent's name in the brackets, for example `chatgpt`"
    passes = [f"pass {chr(ord('a') + k)} is for the family of `{p.agent}` (sign "
              + " or ".join(f"`{n}`" for n in claims.family_names(p.agent)) + ")"
              for k, p in enumerate(ctx.cfg.redteam.passes)]
    return ("with your agent's name in the brackets and the letter of the pass you take; each pass is for one family "
            "of models, and a pass signed with a name of another family is not counted: " + "; ".join(passes))


def web_gaps(ctx, pkg: str, head: str) -> str:
    """The supplier gaps the plan at the head declares, for the brief."""
    from .lanes.design import gaps_listing
    try:
        plan = json.loads(ctx.gh.raw_file(repo(ctx), f"{pkg}/design/plan.json", head))
    except (GHError, ValueError):
        return "none declared (no readable design/plan.json at this head)"
    return gaps_listing(plan if isinstance(plan, dict) else {})


def web_citing_units(ctx, job: Job, head: str) -> list | None:
    """Under `[roadmap] supplier_gaps = "add"`: the sections of the package at `head` that it adds or changes
    against the roadmap on the content repository's main (all of them for a new roadmap) and whose
    `*Needs:*` cites another roadmap (`additions.citing_units`), for the contract of a comment review of a
    package; none for a design, or when the package's README cannot be read; None when the roadmaps on main
    cannot be listed (`main_names`): which names are roadmaps is then not known, and the next scan decides."""
    from . import additions
    if board.parse_job_id(job.id).subject == "DESIGN" or job.kind == "design":
        return []
    pkg = board.package_dir(ctx.cfg.board.packages_dir, job.name)
    try:
        new = ctx.gh.raw_file(repo(ctx), f"{pkg}/README.md", head)
    except GHError:
        return []
    try:
        old = ctx.gh.raw_file(ctx.cfg.repositories.content, f"{ctx.cfg.roadmap.active_dir}/{job.name}/README.md",
                              ctx.cfg.project.branch)
    except GHError:
        old = None
    names = main_names(ctx)
    if names is None:
        return None
    return additions.citing_units(old, new, job.name, names)


MAIN_NAMES_SECONDS = 3600         # how long the board keeps its list of the roadmaps on the content repository's main


def main_names(ctx) -> set[str] | None:
    """The roadmaps on the content repository's main (`intake.main_roadmaps`: one tree read), kept on the
    context for `MAIN_NAMES_SECONDS`, for the table of supplier citations a comment review owes (a name that
    is none, a source's label, owes no row); None when it cannot be read (a comment review that would owe the
    table is then left to the next scan, never judged on a guess)."""
    kept = getattr(ctx, "main_names_kept", None)
    if kept and time.monotonic() - kept[0] < MAIN_NAMES_SECONDS:
        return kept[1]
    from .intake import main_roadmaps
    try:
        names = main_roadmaps(ctx) or None
    except GHError:
        return None
    try:
        ctx.main_names_kept = (time.monotonic(), names)
    except AttributeError:
        pass
    return names


def declared_gaps(ctx, name: str, head: str) -> set[str] | None:
    """The gap slugs the plan at the head declares (none when there is no plan, or it is not JSON), or
    None when GitHub did not serve it (anything but a 404): the next scan reads it again."""
    from .lanes.review import plan_slugs
    try:
        text = ctx.gh.raw_file(repo(ctx), f"{board.package_dir(ctx.cfg.board.packages_dir, name)}/design/plan.json", head)
    except GHError as exc:
        return set() if not_found(exc) else None
    try:
        return plan_slugs(json.loads(text))
    except ValueError:
        return set()


def pin_brief(ctx, number: int, job: Job, pr: dict, comments: list[dict] | None = None) -> None:
    """Post the brief as the pull request's first bot comment, or refresh it in place."""
    text = brief(ctx, job, pr)
    for c in comments if comments is not None else ctx.gh.api(
            f"repos/{repo(ctx)}/issues/{number}/comments?per_page=100", paginate=True) or []:
        if BRIEF_MARK in (c.get("body") or "") and (c.get("user") or {}).get("login") in (
                ctx.cfg.board.bot_logins + [ctx.operator]):
            if c.get("body") != text:
                ctx.gh.write("PATCH", f"repos/{repo(ctx)}/issues/comments/{c['id']}", {"body": text})
            return
    ctx.gh.write("POST", f"repos/{repo(ctx)}/issues/{number}/comments", {"body": text})


# --- opening a pull request for review ---------------------------------------------------------------

def open_for_review(ctx, number: int, pr: dict, new: list[Job], all_jobs: list[Job], yes: bool) -> str:
    """Keep a board pull request open for its reviews: create the review (or red-team) jobs naming
    it, pin the brief, and label it. The label comes last because it hands the pull request to the
    review scan, which reads only the jobs that name it: a run stopped before the label leaves the
    pull request to the next intake, which finishes the step (the board creates no job twice)."""
    owner = pr["user"]["login"]
    for job in new:
        job.inputs["board_pr"] = number
        job.inputs.setdefault("operator", owner)
    existing = {j.id for j in all_jobs}
    todo = [j for j in new if j.id not in existing]
    if not yes:
        return f"#{number}: would keep it open for review and create {', '.join(j.id for j in todo) or 'nothing'} (dry run)"
    comments = ctx.gh.api(f"repos/{repo(ctx)}/issues/{number}/comments?per_page=100", paginate=True) or []
    for job in todo:   # earlier comments answer earlier rounds: only a review of this head counts from them
        job.inputs["after_comment"] = max((int(c.get("id") or 0) for c in comments), default=0)
    created = [board.made_note(ctx.board, j, ctx.board.create(j)) for j in todo]
    pin_brief(ctx, number, new[0], pr, comments)
    ctx.gh.write("POST", f"repos/{repo(ctx)}/issues/{number}/labels", {"labels": [NEEDS_REVIEW]})
    return f"#{number}: open for review; created " + (", ".join(created) or "nothing")


def submission_under_review(ctx, number: int, pr: dict, sub: dict, job: Job, jobs: list[Job], yes: bool) -> str:
    """A design or package submission that passed the intake's checks: it stays open, its author is
    recorded, and its review follows on it."""
    login = pr["user"]["login"]
    new = board.inherit_origin(job, board.successors(job, Outcome()))
    if not yes:
        return open_for_review(ctx, number, pr, new, jobs, yes)
    if not any(m and int(m.group(4)) == number for m in (board.AUTHOR_NOTE.match(c.get("body") or "")
                                                          for c in ctx.board.comments(job.number))):
        ctx.board.comment(job.number, AUTHOR_NOTE.format(login=login, agent=sub.get("agent") or "?",
                                                         model=sub.get("model") or "?", pr=number))
    job.inputs["review_pr"] = number      # not `board_pr`: a redone design or package opens its own pull request
    ctx.board.update_spec(job)
    if job.state in ("available", "claimed"):
        # The worker set `submitted` on another issue (a twin closed under it) or could not write the
        # board: a job under review on its pull request is never available for another worker.
        ctx.board.set_state(job, "submitted", f"Submitted: #{number} is this job's open submission (this issue said "
                                              f"`state:{job.state}`).")
    return open_for_review(ctx, number, pr, new, jobs, yes)


# --- reading the comments ----------------------------------------------------------------------------

def trusted(ctx, login: str, parsed: prreviews.Parsed, job: Job, shared=None) -> bool:
    """A listed login, the board's bot, or the worker that did this job: its marker names the job,
    and its login is the one the claims namespace recorded for the job, or the one that labelled
    the job claimed (adding a label needs write access to the board; a comment anyone can write)."""
    if login in ctx.cfg.review.comment_reviewers or login in ctx.cfg.board.bot_logins:
        return True
    if parsed.worker.get("job") != job.id:
        return False
    if shared:
        record = shared.recorded_authors([job.id]).get(job.id) or {}
        if str(record.get("operator", "")).lower() == login.lower():
            return True
    return ctx.board.labelled_by(job, "state:claimed").lower() == login.lower()


def independent(ctx, login: str, parsed: prreviews.Parsed, job: Job, jobs: list[Job], shared) -> bool:
    others = board.independence_scope(job.id, job.independent_of, ctx.cfg.redteam.independent_of_fix_rounds,
                                      ctx.cfg.review.independent_of_earlier_fix_rounds)
    if not others:
        return True
    mode = ctx.cfg.review.separation
    reviewer = (login, *parsed.provenance)
    records = ctx.board.authors(others, jobs)
    if shared:
        for jid, rec in shared.recorded_authors(others).items():
            records.setdefault(jid, []).append(rec)
    return all(claims.independent(mode, reviewer, claims.authorship(r)) for rs in records.values() for r in rs)


def claim(ctx, job: Job, login: str, agent: str, shared, asked: float | None = None) -> str | None:
    """A `reviewing` comment from a listed login takes an available review job (a lease under that
    login, held as long as an author record). None when the job's lease could not be read: the comment
    is tried again at the next scan, and takes the job once the host has seen that lease unread for longer
    than the longest lease a holder of a job takes (`claims.Claims.acquire`, which keeps the first sight
    for every call). `asked`: when the comment was written (epoch seconds; None: not known). A comment
    older than the claim it would take lives (`COMMENT_CLAIM_TTL`) that waited for such a lease (the host
    keeps a first sight of it) claims nothing: a line says so, and the comment is handled."""
    if job.state != "available":
        return ""
    if shared:
        holder = claims.Claims(repo=shared.repo, gitdir=shared.gitdir, owner=f"{login}/comment", operator=login,
                               project=shared.project, dry_run=shared.dry_run, clock=getattr(shared, "clock", None),
                               steady=getattr(shared, "steady", None), boot=getattr(shared, "boot", None),
                               unread=getattr(shared, "unread", {}))
        key = claims.job_key(ctx.cfg.project.name, job.id)
        late = (f"{job.id}: claim by {login} not taken: it waited for a lease that could not be read longer than "
                f"a comment's claim lives ({COMMENT_CLAIM_TTL // 3600} h)"
                if asked is not None and now().timestamp() - asked > COMMENT_CLAIM_TTL else "")
        if late and holder.sighted(key):
            return late
        if holder.acquire(key, COMMENT_CLAIM_TTL, extra={"agent": agent or "browser"},
                          longest=max(COMMENT_CLAIM_TTL, ctx.cfg.claims.job_ttl_seconds)) == claims.HELD:
            return (late or None) if holder.held_unread else ""
    ctx.board.set_state(job, "claimed", f"Claimed for `{job.id}` by `{login}` ({agent or 'browser'}), by a comment on "
                                        f"#{job.inputs.get('board_pr')}.")
    return f"{job.id} claimed by {login}"


def worker_pending(ctx, job: Job, reviews: list, shared) -> bool:
    """A worker holds the job and has not posted its review yet: wait for it (it is never preempted)."""
    if not shared:
        return False
    lease = shared.read(claims.job_key(ctx.cfg.project.name, job.id))
    if not claims.lease_live(lease, int(now().timestamp())) or str(lease.get("owner", "")).endswith("/comment"):
        return False
    return not any(p.worker for _c, p in reviews)


def note(ctx, number: int, text: str) -> None:
    ctx.gh.write("POST", f"repos/{repo(ctx)}/issues/{number}/comments", {"body": text})


def reviews_for(ctx, job: Job, comments: list[dict], head: str, jobs: list[Job], shared, number: int,
                out: list[str]) -> list[tuple[dict, prreviews.Parsed]]:
    """The valid comments for this job at the current head; claims, stale and dependent reviews
    are acted on or answered once."""
    handled = set(job.inputs.get("handled", []))
    j = board.parse_job_id(job.id)
    found = []
    for c in comments:
        parsed = prreviews.parse(c.get("body") or "")
        login = (c.get("user") or {}).get("login", "")
        if not parsed or login in ctx.cfg.board.bot_logins and BRIEF_MARK in (c.get("body") or ""):
            continue
        cid = int(c.get("id") or 0)
        if cid <= int(job.inputs.get("after_comment", 0)) and not (parsed.kind != "claim" and head.startswith(parsed.sha)):
            continue        # it answered an earlier round
        if parsed.kind == "claim":
            if cid not in handled and (login in ctx.cfg.review.comment_reviewers):
                done = claim(ctx, job, login, parsed.agent, shared, written(c))
                if done is None:
                    out.append(f"{job.id}: claim by {login} waits (its lease could not be read); tried again")
                    continue
                if done:
                    out.append(done)
                handled.add(cid)
            continue
        if job.kind == "review" and parsed.kind != "review":
            continue
        if job.kind == "redteam" and (parsed.kind != "redteam" or parsed.round != j.round or parsed.pass_ != j.pass_):
            continue
        if not trusted(ctx, login, parsed, job, shared):
            continue
        refused = ""
        if not head.startswith(parsed.sha):
            refused = (f"Not counted: `{login}`'s {parsed.kind} is of `{parsed.sha[:7]}`, but the head is `{head[:7]}`. "
                       "Review the current head.")
        elif not independent(ctx, login, parsed, job, jobs, shared):
            refused = (f"Not counted for `{job.id}`: `{login}` ({parsed.agent}) is not independent of its authors "
                       f"(separation by {ctx.cfg.review.separation}).")
        else:
            declared = declared_gaps(ctx, job.name, head) if parsed.conditional else set()
            if declared is None:
                continue
            # A review written from a brief rendered under "contract" (no mode stamp) is held to "contract".
            mode = parsed.mode = comment_mode(ctx, comments, c, parsed)
            adding = adds_to_suppliers(ctx.cfg) and mode == "add"
            cites = web_citing_units(ctx, job, head) if adding else []
            if cites is None:
                continue                        # the roadmaps on main could not be listed: the next scan decides
            problems = prreviews.contract_problems(parsed, job, declared, adding=adding, cites=cites,
                                                   body=c.get("body") or "")
            if problems:
                refused = f"Not counted for `{job.id}`: `{login}`'s {parsed.kind}: " + "; ".join(problems) + "."
        if refused:
            if cid not in handled:
                note(ctx, number, refused)
                handled.add(cid)
                if parsed.worker and job.state in ("submitted", "claimed"):
                    ctx.board.set_state(job, "available", f"Released by the board: {refused}")   # another worker retakes it
            continue
        found.append((c, parsed))
    if handled != set(job.inputs.get("handled", [])):
        job.inputs["handled"] = sorted(handled)
        ctx.board.update_spec(job)
    return found


# --- advancing -----------------------------------------------------------------------------------------

def report_text(reviews: list[tuple[dict, prreviews.Parsed]]) -> str:
    return "\n\n---\n\n".join(f"<!-- from {(c.get('user') or {}).get('login', '?')}, {c.get('html_url', '')} -->\n"
                              + (c.get("body") or "").strip() for c, _p in reviews) + "\n"


def finish_job(ctx, job: Job, text: str) -> None:
    ctx.board.set_state(job, "done", text)
    ctx.gh.write("PATCH", f"repos/{ctx.cfg.repositories.board_repo()}/issues/{job.number}", {"state": "closed"})


def imported_files(ctx, pr: dict) -> set[str]:
    """The files an explorer import pull request placed on itself (none for a board submission)."""
    return explorer.import_deliverables(explorer.decode_import(pr.get("body") or ""), ctx.cfg.board.packages_dir)


def merge_problems(ctx, number: int, pr: dict, jobs: list[Job]) -> list[str]:
    """The intake's checks again, on the head about to be merged (fixes pushed since the submission):
    only the deliverables of the jobs that wrote it (and of an explorer import, the files its marker
    declares), no source material, local path or bad data, and passing checks."""
    from .intake import _checks, submission_files
    sub = board.decode_submission(pr.get("body") or "") or {}
    od = board.order_file(ctx.cfg)
    writers = authors_of(number, sub.get("job", ""), jobs)
    adding = adds_to_suppliers(ctx.cfg)
    allowed = board.union_paths(board.allowed_paths(j, ctx.cfg.board.packages_dir, od, adding) for j in writers)
    if not allowed:
        allowed = board.union_paths(board.allowed_paths(j, ctx.cfg.board.packages_dir, od, adding)
                                    for j in jobs_of(number, jobs))
    allowed |= imported_files(ctx, pr)
    # A pull request that carries a package (no job of the design stage wrote it) changes plan.json in its gaps only.
    gaps_only = bool(writers) and all(board.gaps_only(j) for j in writers)
    files, problems = submission_files(ctx, repo(ctx), number, pr)
    for f in files:
        text = ctx.gh.raw_file(pr["head"]["repo"]["full_name"], f["filename"], pr["head"]["sha"]) \
            if f["filename"] in allowed else ""
        problems += board.file_problems(f["filename"], text, allowed)
        if f["filename"].endswith("/design/plan.json") and gaps_only:
            from .intake import base_text
            problems += board.plan_change_problems(f["filename"], base_text(ctx, repo(ctx), f["filename"], pr), text)
    failed, running = _checks(ctx, repo(ctx), pr["head"]["sha"])
    if running:
        problems.append("checks still running")
    if failed:
        problems.append("checks failed: " + ", ".join(failed))
    return problems


def merge(ctx, number: int, pr: dict, jobs: list[Job], verdict: dict | None, blocker: Job | None = None,
          last: Job | None = None) -> str:
    """Merge the pull request at the head that was reviewed, after the intake's checks; then write
    its verdict file and close the jobs that wrote it (`merged`), except `last`, which the caller
    closes once what follows the merge exists. Returns '' when merged, else why not (then nothing
    was closed and the next scan tries again)."""
    problems = merge_problems(ctx, number, pr, jobs)
    if problems:
        note(ctx, number, "Intake: not merged yet, because " + "; ".join(problems) + ".")
        return "; ".join(problems)
    try:
        ctx.gh.write("PUT", f"repos/{repo(ctx)}/pulls/{number}/merge", {"merge_method": "squash", "sha": pr["head"]["sha"]})
    except GHError as exc:
        if "conflict" not in str(exc).lower() and not conflicts_with_main(ctx, number, pr):
            return f"merge failed ({exc})"
        done, detail = squash_with_main(ctx, number, pr)
        if not done:
            if blocker is not None and detail.startswith("conflicts with main in "):
                ctx.board.set_state(blocker, "blocked", f"Blocked: the pull request #{number} {detail}; a human "
                                                        "rebases it.")
            return f"merge failed ({detail})"
    pr["merged"] = True
    merged(ctx, number, pr, jobs, verdict, last)
    return ""


def merged(ctx, number: int, pr: dict, jobs: list[Job], verdict: dict | None, last: Job | None = None) -> None:
    """After a board pull request's merge: its verdict file on main, and the jobs that wrote it done
    (all but `last`)."""
    if verdict:
        put_file(ctx, verdict["path"], json.dumps({"review": verdict["review"]}, indent=1) + "\n",
                 f"Board: verdict of #{number}")
    sub = board.decode_submission(pr.get("body") or "") or {}
    for j in authors_of(number, sub.get("job", ""), jobs):
        if j.state != "done" and (last is None or j.id != last.id):
            finish_job(ctx, j, f"Intake: merged #{number} from `{pr['user']['login']}` ({sub.get('agent') or '?'}, "
                               f"{sub.get('model') or '?'}).")


MANIFEST = "sources.toml"


def conflicts_with_main(ctx, number: int, pr: dict) -> bool:
    """Whether GitHub reports the pull request as conflicting with main (`mergeable_state: dirty`,
    `mergeable: false`), read from `pr` when it carries the fields (a single pull request's record),
    else fetched (a list entry lacks them). A merge the API refuses with any error, a 403 included,
    is then resolved in a checkout; one of a clean pull request is a real failure."""
    if "mergeable_state" not in pr and "mergeable" not in pr:
        try:
            pr = ctx.gh.api(f"repos/{repo(ctx)}/pulls/{number}") or {}
        except GHError:
            return False
    return pr.get("mergeable_state") == "dirty" or pr.get("mergeable") is False


def order_after_squash(ctx, dest, main_text: str, pr: dict) -> tuple[str, list[str]]:
    """Main's merge-order file, with every roadmap the pull request carries that it lacks inserted
    right after its last supplier, as the README in the squashed tree names them (the package README,
    else the design README; a roadmap with neither stays out). Returns the text and the names inserted."""
    from .intake import DESIGN_README, PACKAGE_README, place_roadmaps, pr_roadmaps
    listed = set(depgraph.read_order(main_text))
    readmes = {}
    for name in sorted(pr_roadmaps(pr) - listed):
        pkg = dest / board.package_dir(ctx.cfg.board.packages_dir, name)
        for rel in (PACKAGE_README, DESIGN_README):
            if (pkg / rel).is_file():
                readmes[name] = (pkg / rel).read_text(encoding="utf-8")
                break
    return place_roadmaps(main_text, readmes, set(ctx.cfg.roadmap.main_extended))


def squash_with_main(ctx, number: int, pr: dict) -> tuple[bool, str]:
    """The merge of an accepted board pull request that conflicts with main: squashed onto main in a
    checkout of the board, each conflicting file resolved, committed with the pull request's author,
    pushed to main, and the pull request closed with a note. A conflicting sources.toml (the intake
    rewrote the roadmap's manifest on main with answers while the branch changed it too) is merged by
    key, main's answered entries kept. A conflicting merge-order file (an older import branch placed
    its roadmap in the order itself while the intake rewrote the order on main) is taken from main,
    which is authoritative, with the pull request's roadmap inserted after its last supplier when
    main's copy lacks it. Any other conflicting file stops it: (False, "conflicts with main in <files>")."""
    from . import gitops
    board_repo = repo(ctx)
    dest = ctx.state / "mainmerge" / "board"
    head, title = pr["head"]["sha"], pr.get("title") or f"#{number}"
    author = (pr.get("user") or {}).get("login", "board")
    order_file = board.order_file(ctx.cfg)
    try:
        gitops.sync_checkout(board_repo, dest, "main")
        gitops.set_identity(dest, ctx.operator or "github-actions[bot]")
        gitops.git(dest, "fetch", "-q", "origin", f"pull/{number}/head")
        if gitops.git(dest, "rev-parse", "FETCH_HEAD").strip() != head:
            return False, "the pull request moved while it was being merged"
        gitops.git(dest, "merge", "--squash", "FETCH_HEAD", check=False)
        conflicts = [f for f in gitops.git(dest, "diff", "--name-only", "--diff-filter=U").splitlines() if f.strip()]
        others = [f for f in conflicts if not f.endswith("/" + MANIFEST) and not (order_file and f == order_file)]
        if others:
            gitops.git(dest, "reset", "-q", "--hard", "origin/main")
            return False, "conflicts with main in " + ", ".join(sorted(others))
        resolved = []
        for path in conflicts:
            main_text = gitops.git(dest, "show", f":2:{path}", check=False)
            if path == order_file:
                text, placed = order_after_squash(ctx, dest, main_text, pr)
                resolved.append(f"{path} taken from main" + (f" with {', '.join(placed)} inserted after its last supplier"
                                                              if placed else ""))
            else:
                pr_text = gitops.git(dest, "show", f":3:{path}", check=False)
                merged = sources.merge_manifests(tomllib.loads(pr_text or ""), tomllib.loads(main_text or ""))
                text = sources.dump_manifest(merged)
                resolved.append(f"{path} merged by key (main's answered entries kept)")
            (dest / path).write_text(text, encoding="utf-8")
            gitops.git(dest, "add", "--", path)
        how = "; ".join(resolved)
        message = (f"{title} (#{number})\n\nMerged by the board's intake onto main" + (f", with {how}" if how else "") + ".")
        gitops.git(dest, "commit", "-q", "--author", f"{author} <{author}@users.noreply.github.com>", "-m", message)
        check_fence(ctx.gh)
        gitops.git(dest, "push", "-q", "origin", "HEAD:refs/heads/main")
        sha = gitops.git(dest, "rev-parse", "HEAD").strip()
    except (gitops.GitError, tomllib.TOMLDecodeError, OSError) as exc:
        return False, f"could not merge it with main ({str(exc).splitlines()[0][:200]})"
    note(ctx, number, f"Intake: merged as `{sha[:7]}` on main: the pull request conflicted with main"
                      + (f": {how}" if how else "") + ". Closing it.")
    ctx.gh.write("PATCH", f"repos/{board_repo}/pulls/{number}", {"state": "closed"})
    return True, sha


def conclude_review(ctx, job: Job, reviews, number: int, pr: dict, jobs: list[Job], yes: bool) -> str:
    cfg = ctx.cfg
    verdicts = {p.verdict for _c, p in reviews}
    verdict = "rejected" if "rejected" in verdicts else "needs_changes" if "needs_changes" in verdicts else "accepted"
    if not yes:
        return f"#{number}: {job.id} {verdict} (dry run)"
    pkg = board.package_dir(cfg.board.packages_dir, job.name)
    j = board.parse_job_id(job.id)
    if job.kind == "review" and verdict == "accepted" and j.subject == "DESIGN":
        # Merge first: a merge that fails leaves the review open in `merge_pending` (the reviewed head
        # and the accepting comments), and every scan retries it.
        why = merge(ctx, number, pr, jobs, {"path": f"{pkg}/design/review.json",
                                            "review": verdict_record(job, reviews, "accepted")}, blocker=job)
        if why:
            if job.state != "blocked":
                job.inputs["merge_pending"] = {"head": pr["head"]["sha"],
                                               "comments": [int(c.get("id") or 0) for c, _p in reviews]}
                ctx.board.update_spec(job)
            return f"#{number}: {job.id} accepted, but not merged yet ({why}); the intake retries the merge"
    return after_verdict(ctx, job, verdict, reviews, number, pr, jobs)


def after_verdict(ctx, job: Job, verdict: str, reviews, number: int, pr: dict, jobs: list[Job],
                  open_pr: bool = True) -> str:
    """A concluded review's report and verdict on the board, its job closed, and what follows created
    (`open_pr` false: its pull request is merged already, so nothing more runs on it)."""
    pkg = board.package_dir(ctx.cfg.board.packages_dir, job.name)
    j = board.parse_job_id(job.id)
    put_file(ctx, f"{pkg}/reports/{job.id}.md", report_text(reviews), f"Board: {job.id} ({verdict})")
    who = ", ".join(f"`{(c.get('user') or {}).get('login', '?')}` ({p.agent})" for c, p in reviews)
    job.inputs.pop("merge_pending", None)
    finish_job(ctx, job, f"Intake: {verdict} on #{number} by {who}.")
    accepts_package = job.kind == "review" and verdict == "accepted" and j.subject != "DESIGN"
    mode = acceptance_mode(ctx, reviews) if accepts_package else "contract"
    outcome = Outcome(verdict=verdict, pr=number if open_pr else 0, operator=pr["user"]["login"],
                      report=report_text(reviews), head=pr["head"]["sha"],
                      supplier_gaps="add" if mode == "add" else "")
    if job.kind == "review" and verdict == "accepted" and j.subject == "DESIGN":
        from .intake import announce_gaps
        design = next((x for x in jobs if x.id == board.make_id("design", job.name)), None)
        if design:
            announce_gaps(ctx, design, jobs)
    elif job.kind == "review" and verdict == "accepted":
        job.inputs["accepted_review"] = verdict_record(job, reviews, "accepted", mode)   # written when the PR merges
        ctx.board.update_spec(job)
        from .intake import announce_package_gaps
        package = next((x for x in jobs if x.id == board.make_id("package", job.name)), job)
        announce_package_gaps(ctx, package, jobs, pr["head"]["sha"])
    return f"#{number}: {job.id} {verdict}; " + advance_on(ctx, job, outcome, jobs, number, pr)


def verdict_record(job: Job, reviews, status: str, mode: str = "contract") -> dict:
    """The verdict file of a review concluded by comment reviews, with the mode stamp of an acceptance made
    under "add" (`mode`, `acceptance_mode`)."""
    record = {"status": status, "reviewer": f"independent-review-{job.id}", "date": now().date().isoformat(),
              "findings": sum(len(p.findings) for _c, p in reviews), "blocking": sum(p.blocking for _c, p in reviews),
              "notes": "comment review on the board pull request by " + ", ".join(
                  f"`{(c.get('user') or {}).get('login', '?')}` ({p.agent}) of {p.sha[:7]}" for c, p in reviews)}
    conditional = sorted({g for _c, p in reviews for g in p.conditional})
    if conditional and status == "accepted":
        record["conditional_gaps"] = conditional
    return {**record, **stamp(mode)}


def conclude_pass(ctx, job: Job, reviews, number: int, pr: dict, jobs: list[Job], yes: bool) -> str:
    """A red-team pass done at the head, which it records (`reviewed_head`). Its round is complete
    when every pass is done at a head whose package is the current head's; a done pass that reviewed
    another package is reopened for the head first (`reopen_passes`: a scan that stops part-way
    finds it again), and the round waits for it."""
    c, p = reviews[0]
    if not yes:
        return f"#{number}: {job.id} done (dry run)"
    j = board.parse_job_id(job.id)
    passes = board.redteam_passes(j.name, j.round, len(ctx.cfg.redteam.passes))
    stale = stale_passes(ctx, [x for x in jobs if x.id in passes and x.id != job.id and x.state == "done"],
                         number, pr, jobs)
    if stale is None:
        return (f"#{number}: {job.id} not concluded yet: the changes since an earlier pass's head could not be read; "
                "the next scan tries again")
    reopened = reopen_passes(ctx, stale, number, pr) if stale else ""
    pkg = board.package_dir(ctx.cfg.board.packages_dir, job.name)
    put_file(ctx, f"{pkg}/reports/{job.id}.md", report_text([(c, p)]), f"Board: {job.id}")
    job.inputs["reviewed_head"] = pr["head"]["sha"]
    ctx.board.update_spec(job)
    finish_job(ctx, job, f"Intake: red-team pass on #{number} by `{(c.get('user') or {}).get('login', '?')}` "
                         f"({p.agent}) of `{pr['head']['sha'][:7]}`, {len(p.findings)} finding(s).")
    done = {x.id for x in jobs if x.state == "done"} | {job.id}
    complete = all(x in done for x in passes) and not stale
    return f"#{number}: {job.id} done; " + reopened + advance_on(ctx, job, Outcome(round_complete=complete), jobs,
                                                                 number, pr)


def stale_passes(ctx, done: list[Job], number: int, pr: dict, jobs: list[Job]) -> list[tuple[Job, str]] | None:
    """The done passes of a round that reviewed another package than the head's, each with the reason:
    the pull request's own deliverables changed since the head it reviewed (`owned_changes`, which
    sets sources.toml aside), or that head is unknown. A pass concluded before passes recorded their
    head is read from its report (`report_head`). None when a change cannot be read."""
    head, sub = pr["head"]["sha"], (board.decode_submission(pr.get("body") or "") or {}).get("job", "")
    out = []
    for x in done:
        seen = x.inputs.get("reviewed_head", "") or report_head(ctx, x)
        if seen and head.startswith(seen):
            continue
        if not seen:
            out.append((x, "the head it reviewed is unknown"))
            continue
        changed = owned_changes(ctx, number, seen, head, jobs, sub, pr)
        if changed is None:
            return None
        if changed:
            out.append((x, f"it reviewed `{seen[:7]}`, and {', '.join(changed)} changed since"))
    return out


def report_head(ctx, job: Job) -> str:
    """The head a pass's report on the board's main names in its first line (the comment
    `conclude_pass` copied there), or ''."""
    path = f"{board.package_dir(ctx.cfg.board.packages_dir, job.name)}/reports/{job.id}.md"
    try:
        text = ctx.gh.raw_file(repo(ctx), path)
    except GHError:
        return ""
    parsed = prreviews.parse(re.sub(r"^\s*<!--.*?-->\s*", "", text or "", count=1, flags=re.S))
    return parsed.sha if parsed and parsed.kind == "redteam" else ""


def reopen_passes(ctx, stale: list[tuple[Job, str]], number: int, pr: dict) -> str:
    """Done passes open again for the pull request's head, so that every pass of their round reviews
    one package: each issue reopened and back to `available`, answering only comments from now on,
    with a note on the pull request saying why; the brief then names the head."""
    head = pr["head"]["sha"]
    comments = ctx.gh.api(f"repos/{repo(ctx)}/issues/{number}/comments?per_page=100", paginate=True) or []
    out = []
    for job, why in stale:
        job.inputs["after_comment"] = max((int(c.get("id") or 0) for c in comments), default=0)
        ctx.board.update_spec(job)
        ctx.gh.write("PATCH", f"repos/{ctx.cfg.repositories.board_repo()}/issues/{job.number}", {"state": "open"})
        ctx.board.set_state(job, board.transition("done", "reopen"),
                            f"Reopened by the board for `{head[:7]}` on #{number}: {why}.")
        note(ctx, number, f"Intake: `{job.id}` is open again for `{head[:7]}`: {why}. Every pass of a red-team round "
                          "reviews the same package.")
        out.append(f"{job.id} reopened for `{head[:7]}` ({why}); ")
    pin_brief(ctx, number, stale[0][0], pr, comments)
    return "".join(out)


def advance_on(ctx, job: Job, outcome: Outcome, jobs: list[Job], number: int, pr: dict) -> str:
    """The intake's advance, then the new reviews and passes on this pull request take it up: they
    answer only comments after their creation (or reviews of the current head), and the brief shows
    the new round."""
    from .intake import advance
    before = {j.id for j in ctx.board.all_jobs()}
    note_ = advance(ctx, job, outcome, jobs)
    created = [j for j in ctx.board.all_jobs() if j.id not in before and j.inputs.get("board_pr") == number]
    for fix in (j for j in created if j.kind == "fix"):
        fix.inputs["base_head"] = pr["head"]["sha"]     # the head its push must move
        ctx.board.update_spec(fix)
    new = [j for j in created if j.kind in ("review", "redteam")]
    if new and not pr.get("merged"):
        comments = ctx.gh.api(f"repos/{repo(ctx)}/issues/{number}/comments?per_page=100", paginate=True) or []
        last = max((int(c.get("id") or 0) for c in comments), default=0)
        for j in new:
            j.inputs["after_comment"] = last
            ctx.board.update_spec(j)
        pin_brief(ctx, number, new[0], pr, comments)
    return note_


def pusher(comments: list[dict], fix: Job) -> dict:
    """Who pushed a fix: the login and the marker of its `Fix ... pushed` comment."""
    for c in reversed(comments):
        parsed = prreviews.MARK_RE.findall(c.get("body") or "")
        if parsed and (c.get("body") or "").startswith(f"Fix `{fix.id}` pushed"):
            try:
                marker = json.loads(parsed[-1])
            except ValueError:
                marker = {}
            marker = {k: v for k, v in marker.items() if isinstance(v, str)} if isinstance(marker, dict) else {}
            return {"login": (c.get("user") or {}).get("login", ""), **marker}
    return {}


def package_lines(ctx, old: str, new: str, name: str) -> int | None:
    """Insertions plus deletions between two heads of a board pull request in the package folder of
    `name` (its design too), the reports aside (a repair writes its own); None when the comparison
    cannot be read, is cut short by GitHub (300 files), or lists a file outside the folder (a merge
    of main, another roadmap)."""
    try:
        compared = ctx.gh.api(f"repos/{repo(ctx)}/compare/{old}...{new}") or {}
    except GHError:
        return None
    files = compared.get("files")
    if not isinstance(files, list) or len(files) >= 300:
        return None
    pkg = board.package_dir(ctx.cfg.board.packages_dir, name) + "/"
    total = 0
    for f in files:
        path = str(f.get("filename") or "")
        if not path.startswith(pkg):
            return None
        if not path.startswith(pkg + "reports/"):
            total += int(f.get("additions") or 0) + int(f.get("deletions") or 0)
    return total


def minor_settled(ctx, fix: Job, number: int, head: str, jobs: list[Job]) -> dict | None:
    """With `[board] settle_minor`: the record that the design or package review `fix` repairs ends
    with this repair, or None when another review round follows. It ends when every finding of the
    review is P3 (its report on the board's main) and the repair, from the head it was asked at
    (`base_head`) to `head`, changed at most `[prreview] small_change_lines` lines of the package
    folder and nothing outside it. `review`, `fix`, `from`, `head`, `findings` and `lines`, as the
    verdict file records them."""
    from .intake import review_text
    j = board.parse_job_id(fix.id)
    base = str(fix.inputs.get("base_head") or "")
    if not ctx.cfg.board.settle_minor or j.prefix != "FIX" or j.subject not in ("DESIGN", "PKG") or not base \
            or base == head:
        return None
    review = next((x for x in jobs if x.kind == "review" and x.id == fix.inputs.get("review")), None)
    if review is None or int(review.inputs.get("board_pr") or 0) != number:
        return None
    found = prreviews.findings_with_bodies(review_text(ctx, review))
    if not found or any(severity != "P3" for _fid, severity, _title, _body in found):
        return None
    lines = package_lines(ctx, base, head, fix.name)
    if lines is None or lines > ctx.cfg.prreview.small_change_lines:
        return None
    return {"review": review.id, "fix": fix.id, "from": base, "head": head, "findings": len(found), "lines": lines}


MINOR_NOTE = ("Intake: every finding of `{review}` is P3 ({findings}) and `{fix}` changes {lines} line{s} of the "
              "{what} at `{head}`, so no further review round is filed: the {what} goes on as an accepted one.")
MINOR_RECORD = ("every finding of `{review}` ({findings}) was P3 and `{fix}` repaired them at `{head}`, changing "
                "{lines} line{s} of the {what}; no further review round was filed")


def settled_words(settled: dict) -> dict:
    """The fields of `MINOR_NOTE` and `MINOR_RECORD` for a settled review."""
    return {"review": settled["review"], "findings": settled["findings"], "fix": settled["fix"],
            "lines": settled["lines"], "s": "" if settled["lines"] == 1 else "s", "head": settled["head"][:7],
            "what": "design" if board.parse_job_id(settled["review"]).subject == "DESIGN" else "package"}


def settled_record(review: Job, settled: dict, mode: str = "contract") -> dict:
    """The accepting verdict record of a review that ended with its repair (`minor_settled`): no
    finding stands, and `settled` says which repair ended it, between which heads; with the mode stamp of
    an acceptance made under "add" (`mode`: the configuration's, which the repair ran in)."""
    return {"status": "accepted", "reviewer": f"independent-review-{review.id}", "date": now().date().isoformat(),
            "findings": 0, "blocking": 0, "settled": dict(settled),
            "notes": MINOR_RECORD.format(**settled_words(settled)), **stamp(mode)}


def settled_outcome(settled: dict | None, number: int, pr: dict, mode: str = "contract") -> Outcome:
    """What a pushed fix tells `board.successors`: an acceptance when it settled its review, made in `mode`."""
    return (Outcome(verdict="accepted", pr=number, operator=pr["user"]["login"],
                    supplier_gaps="add" if mode == "add" else "") if settled else Outcome())


def accept_settled(ctx, settled: dict, number: int, jobs: list[Job]) -> None:
    """A settled review's acceptance on the board: the verdict record the pull request's merge writes
    (`accepted_verdict`) kept on the review's job, the supplier gaps the package added announced as
    at an acceptance, and a note on the pull request. Once: a scan that comes here again (a run
    stopped on the way) finds the record and adds nothing."""
    review = next((j for j in jobs if j.id == settled["review"]), None)
    if review is None or review.inputs.get("accepted_review"):
        return
    review.inputs["accepted_review"] = settled_record(review, settled, gap_mode(ctx.cfg))
    ctx.board.update_spec(review)
    from .intake import announce_package_gaps
    package = next((x for x in jobs if x.id == board.make_id("package", review.name)), review)
    announce_package_gaps(ctx, package, jobs, settled["head"])
    note(ctx, number, MINOR_NOTE.format(**settled_words(settled)))


def design_settled(ctx, fix: Job, settled: dict, number: int, pr: dict, jobs: list[Job], comments: list[dict]) -> str:
    """A design repair that settled its review (`minor_settled`): the design is accepted as by an
    accepting review. Its pull request is merged at the repaired head with the verdict file; then
    the pusher is recorded, the acceptance kept on the review's job, the plan's supplier gaps
    announced, the package job created and the roadmap placed in the merge order. The fix becomes
    done last: a merge that fails leaves it submitted, and the next scan comes here again."""
    from .intake import add_to_order, announce_gaps
    review = next(j for j in jobs if j.id == settled["review"])
    record = settled_record(review, settled)
    pkg = board.package_dir(ctx.cfg.board.packages_dir, fix.name)
    why = merge(ctx, number, pr, jobs, {"path": f"{pkg}/design/review.json", "review": record}, blocker=fix, last=fix)
    if why:
        return f"#{number}: {fix.id} pushed and {review.id} settled, but not merged yet ({why})"
    record_pusher(ctx, fix, number, comments)
    review.inputs["accepted_review"] = record
    ctx.board.update_spec(review)
    note(ctx, number, MINOR_NOTE.format(**settled_words(settled)))
    design = next((x for x in jobs if x.id == board.make_id("design", fix.name)), None)
    if design is not None:
        announce_gaps(ctx, design, jobs)
    nxt = board.inherit_origin(fix, board.successors(fix, settled_outcome(settled, 0, pr)))
    existing = {j.id for j in ctx.board.all_jobs()}
    created = [board.made_note(ctx.board, j, ctx.board.create(j)) for j in nxt if j.id not in existing]
    order = add_to_order(ctx, fix.name)
    if fix.state != "done":
        finish_job(ctx, fix, f"Intake: fix pushed to #{number} at `{pr['head']['sha'][:7]}`. Every finding of "
                             f"`{review.id}` was P3: no further review round.")
    return (f"#{number}: {fix.id} done; {review.id} settled (P3 only, {settled['lines']} lines); merged; created "
            + (", ".join(created) or "nothing") + "; " + order)


def settle_untaken(ctx, job: Job, number: int, pr: dict, jobs: list[Job], yes: bool) -> str:
    """With `[board] settle_minor`: a package review round nobody has taken, filed after a repair that
    settled the review before it (the switch was turned on since), is closed as superseded and the
    red team follows on the pull request. '' when the round stands: it is taken or reviewed, its
    repair settled nothing, or no red team is configured (then the round runs)."""
    j = board.parse_job_id(job.id)
    if not ctx.cfg.board.settle_minor or (job.kind, j.subject, job.state) != ("review", "PKG", "available"):
        return ""
    fix = next((x for x in jobs if x.id in job.after and x.kind == "fix" and x.state == "done"), None)
    settled = minor_settled(ctx, fix, number, pr["head"]["sha"], jobs) if fix else None
    if not settled:
        return ""
    nxt = board.inherit_origin(fix, board.successors(
        fix, settled_outcome(settled, number, pr, gap_mode(ctx.cfg)), max_rounds=ctx.cfg.board.max_rounds,
        redteam_rounds=ctx.cfg.redteam.rounds, redteam_agents=tuple(p.agent for p in ctx.cfg.redteam.passes),
        redteam_models=tuple(p.model for p in ctx.cfg.redteam.passes)))
    if not nxt or any(x.kind != "redteam" for x in nxt):
        return ""
    if not yes:
        return f"#{number}: {job.id} would be superseded: {fix.id} settled {settled['review']} (dry run)"
    from .intake import supersede
    if not supersede(ctx, job, f"Every finding of `{settled['review']}` was P3 and `{fix.id}` repaired them in "
                               f"{settled['lines']} line{'' if settled['lines'] == 1 else 's'} of the package",
                     closing="No further review round is needed"):
        return ""
    accept_settled(ctx, settled, number, jobs)
    opened = open_for_review(ctx, number, pr, nxt, jobs, yes)
    return opened.replace("open for review", f"{job.id} superseded ({fix.id} settled {settled['review']}: P3 only)")


def fix_pushed(ctx, fix: Job, number: int, pr: dict, jobs: list[Job], yes: bool, comments: list[dict]) -> str:
    """A fix the pull request's owner pushed: recorded as its author, the next round created (or,
    after the last red-team round, the merge and the port), then the fix done. A fix that did not
    move the head goes back to available. A design or package fix that settled its review
    (`minor_settled`: P3 findings only, a small repair) is followed by what an acceptance releases,
    not by a review: a package by its red team, a design by its merge and its package (`design_settled`)."""
    if not yes:
        return f"#{number}: {fix.id} pushed; the next round follows (dry run)"
    head = pr["head"]["sha"]
    if fix.inputs.get("base_head") and head == fix.inputs["base_head"]:
        # `pr` is the listing's entry, read before the comments: a push made during this pass is
        # not in it. Read the head again before calling the fix unpushed.
        try:
            fresh = ctx.gh.api(f"repos/{repo(ctx)}/pulls/{number}") or {}
        except GHError:
            fresh = {}
        if (fresh.get("head") or {}).get("sha"):
            pr, head = fresh, fresh["head"]["sha"]
    if fix.inputs.get("base_head") and head == fix.inputs["base_head"]:
        ctx.board.set_state(fix, "available", f"Released by the board: #{number} is still at `{head[:7]}`; the fix "
                                              "was not pushed.")
        return f"#{number}: {fix.id} did not move the head; available again"
    settled = minor_settled(ctx, fix, number, head, jobs)
    if settled and board.parse_job_id(fix.id).subject == "DESIGN":
        return design_settled(ctx, fix, settled, number, pr, jobs, comments)
    nxt = board.inherit_origin(fix, board.successors(
        fix, settled_outcome(settled, number, pr, gap_mode(ctx.cfg)), max_rounds=ctx.cfg.board.max_rounds,
        redteam_rounds=ctx.cfg.redteam.rounds, redteam_agents=tuple(p.agent for p in ctx.cfg.redteam.passes),
        redteam_models=tuple(p.model for p in ctx.cfg.redteam.passes)))
    if settled:
        accept_settled(ctx, settled, number, jobs)
    if any(j.kind == "port" for j in nxt):
        why = merge(ctx, number, pr, jobs, accepted_verdict(ctx, fix, number, jobs), blocker=fix, last=fix)
        if why:
            return f"#{number}: {fix.id} pushed, but not merged yet ({why})"
        return after_last_fix(ctx, fix, nxt, number, pr, jobs, comments)
    record_pusher(ctx, fix, number, comments)
    for j in nxt:
        j.inputs["board_pr"] = number
    # The fix becomes done last: a run stopped on the way leaves it submitted, and the next scan
    # comes here again (the board creates no job twice). Done first, a stopped run left an open
    # pull request that no unfinished job named, which no scan reads.
    opened = open_for_review(ctx, number, pr, nxt, jobs, yes)
    if fix.state != "done":
        finish_job(ctx, fix, f"Intake: fix pushed to #{number} at `{head[:7]}`."
                   + (f" Every finding of `{settled['review']}` was P3: no further review round." if settled else ""))
    return opened.replace("open for review", f"{fix.id} done; " + (
        f"{settled['review']} settled (P3 only, {settled['lines']} lines); no further review" if settled else "next round"))


def accepted_verdict(ctx, fix: Job, number: int, jobs: list[Job]) -> dict | None:
    """The package's verdict file as the merge of its last red-team fix writes it: the accepting
    review recorded on the review job, or None."""
    accepted = next((j.inputs.get("accepted_review") for j in jobs if j.kind == "review"
                     and j.inputs.get("board_pr") == number and j.inputs.get("accepted_review")), None)
    pkg = board.package_dir(ctx.cfg.board.packages_dir, fix.name)
    return {"path": f"{pkg}/review.json", "review": accepted} if accepted else None


def record_pusher(ctx, fix: Job, number: int, comments: list[dict]) -> None:
    """The fix's authorship record, from its `Fix ... pushed` comment, unless the fix's issue has it."""
    who = pusher(comments, fix)
    if not who.get("login") or any(m and int(m.group(4)) == number for m in (
            board.AUTHOR_NOTE.match(c.get("body") or "") for c in ctx.board.comments(fix.number))):
        return
    ctx.board.comment(fix.number, AUTHOR_NOTE.format(login=who["login"], agent=who.get("agent") or "?",
                                                     model=who.get("model") or "?", pr=number))


def after_last_fix(ctx, fix: Job, nxt: list[Job], number: int, pr: dict, jobs: list[Job], comments: list[dict]) -> str:
    """What follows the merge of a package's last red-team fix: its pusher recorded, the port
    created and the roadmap placed in the merge order, then the fix done. The fix becomes done last,
    so a run stopped on the way leaves it submitted on a merged pull request, and
    `unfinished_last_fixes` finishes it (the board creates no job twice)."""
    from .intake import add_to_order_for_port, order_ports_after_suppliers
    record_pusher(ctx, fix, number, comments)
    deferred = order_ports_after_suppliers(ctx, nxt, jobs)
    existing = {j.id for j in ctx.board.all_jobs()}
    created = [board.made_note(ctx.board, j, ctx.board.create(j)) for j in nxt if j.id not in existing]
    order = add_to_order_for_port(ctx, fix.name)
    if fix.state != "done":
        finish_job(ctx, fix, f"Intake: fix pushed to #{number} at `{pr['head']['sha'][:7]}`.")
    return (f"#{number}: {fix.id} done; merged; created " + (", ".join(created) or "nothing")
            + ("; " + "; ".join(deferred) if deferred else "") + "; " + order)


SQUASHED = "Intake: merged as `"     # squash_with_main's note on the pull request it closes


def unfinished_last_fixes(ctx, open_numbers: set[int], jobs: list[Job], yes: bool) -> list[str]:
    """Last red-team fixes still submitted on a board pull request that was merged (by GitHub, or
    closed by `squash_with_main` after pushing to main): a scan stopped after the merge. Their
    pull request's verdict and authors are finished, then `after_last_fix` runs."""
    out = []
    for fix in [j for j in jobs if j.kind == "fix" and j.state == "submitted" and j.inputs.get("board_pr")
                and int(j.inputs["board_pr"]) not in open_numbers]:
        nxt = board.inherit_origin(fix, board.successors(
            fix, Outcome(), max_rounds=ctx.cfg.board.max_rounds, redteam_rounds=ctx.cfg.redteam.rounds,
            redteam_agents=tuple(p.agent for p in ctx.cfg.redteam.passes),
            redteam_models=tuple(p.model for p in ctx.cfg.redteam.passes)))
        if not any(j.kind == "port" for j in nxt):
            continue
        number = int(fix.inputs["board_pr"])
        try:
            pr = ctx.gh.api(f"repos/{repo(ctx)}/pulls/{number}") or {}
            comments = ctx.gh.api(f"repos/{repo(ctx)}/issues/{number}/comments?per_page=100", paginate=True) or []
        except GHError:
            continue
        bots = set(ctx.cfg.board.bot_logins) | {ctx.operator}
        if not pr.get("merged") and not any((c.get("user") or {}).get("login") in bots
                                            and (c.get("body") or "").startswith(SQUASHED) for c in comments):
            continue
        if not yes:
            out.append(f"#{number}: merged, but {fix.id} is submitted; would finish it (dry run)")
            continue
        merged(ctx, number, pr, jobs, accepted_verdict(ctx, fix, number, jobs), last=fix)
        out.append(after_last_fix(ctx, fix, nxt, number, pr, jobs, comments))
    return out


def accepted_reviews(ctx, job: Job, comments: list[dict], shared, ids: list[int] | None = None):
    """The accepting review comments of a job: those recorded in `merge_pending` (by id), else the
    last review of the job from a trusted login when it accepts; [] when there is none."""
    found = []
    for c in comments:
        parsed = prreviews.parse(c.get("body") or "")
        if not parsed or parsed.kind != "review":
            continue
        parsed.mode = comment_mode(ctx, comments, c, parsed)
        if ids is not None:
            if int(c.get("id") or 0) in ids:
                found.append((c, parsed))
            continue
        if trusted(ctx, (c.get("user") or {}).get("login", ""), parsed, job, shared):
            found = [(c, parsed)]
    return [(c, p) for c, p in found if p.verdict == "accepted"]


def owned_changes(ctx, number: int, old: str, new: str, jobs: list[Job], sub_job: str,
                  pr: dict | None = None) -> list[str] | None:
    """What a pull request's own deliverables (with an import's declared files) changed between two
    heads, sources.toml aside (a human rebase that merged main, whose answers rewrote the manifest);
    None when it cannot be read."""
    try:
        compared = ctx.gh.api(f"repos/{repo(ctx)}/compare/{old}...{new}") or {}
    except GHError:
        return None
    od = board.order_file(ctx.cfg)
    owned = board.union_paths(board.allowed_paths(j, ctx.cfg.board.packages_dir, od, adds_to_suppliers(ctx.cfg))
                              for j in authors_of(number, sub_job, jobs)) | imported_files(ctx, pr or {})
    return sorted(f["filename"] for f in compared.get("files", [])
                  if f.get("filename") in owned and not f["filename"].endswith("/sources.toml"))


def retry_merges(ctx, number: int, pr: dict, jobs: list[Job], comments: list[dict], shared, yes: bool) -> list[str]:
    """Accepted designs whose merge failed (`merge_pending`): merged now while the head is the
    reviewed one, or a new head whose own deliverables did not change beyond sources.toml (a human
    rebase); a new head with other changes needs a fresh review."""
    out = []
    sub = (board.decode_submission(pr.get("body") or "") or {}).get("job", "")
    for job in [j for j in jobs_of(number, jobs) if j.kind == "review" and j.inputs.get("merge_pending")
                and j.state not in ("done", "blocked")]:
        pending, head = job.inputs["merge_pending"], pr["head"]["sha"]
        if head != pending.get("head"):
            changed = owned_changes(ctx, number, pending.get("head", ""), head, jobs, sub, pr)
            if changed is None:
                continue
            if changed:
                job.inputs.pop("merge_pending")
                ctx.board.update_spec(job)
                note(ctx, number, f"Intake: the head moved from `{pending.get('head', '')[:7]}` to `{head[:7]}` and "
                                  f"changed {', '.join(changed)} since the accepted review: review the new head.")
                out.append(f"#{number}: {job.id} needs a fresh review (the head changed {', '.join(changed)})")
                continue
        reviews = accepted_reviews(ctx, job, comments, shared, pending.get("comments"))
        if not reviews or not yes:
            out.append(f"#{number}: {job.id} accepted, merge to retry" + ("" if reviews else " (no accepting review found)"))
            continue
        pkg = board.package_dir(ctx.cfg.board.packages_dir, job.name)
        why = merge(ctx, number, pr, jobs, {"path": f"{pkg}/design/review.json",
                                            "review": verdict_record(job, reviews, "accepted")}, blocker=job)
        if why:
            if head != pending.get("head"):
                job.inputs["merge_pending"] = {**pending, "head": head}   # the rebased head is the one to merge
                ctx.board.update_spec(job)
            out.append(f"#{number}: {job.id} accepted, but still not merged ({why})")
            continue
        out.append(after_verdict(ctx, job, "accepted", reviews, number, pr, jobs))
    return out


def merged_by_hand(ctx, open_numbers: set[int], jobs: list[Job], shared, yes: bool) -> list[str]:
    """Jobs whose board pull request was merged on GitHub (not by the intake). A review with an
    accepting review is finished from it, and what follows created, never reopened. A package
    merged that way skips the board red team (there is no open pull request for it): its port
    follows, and the red team runs on the roadmap pull request.

    Nothing can run on a closed pull request, so the rounds a merge cut short go on as rounds did
    before the board pull requests: a review without an accepting review reads the board's main
    (`review_on_main`), a repair reads its review there and is a submission (`fix_on_main`), and a
    red-team round resumes on the roadmap pull request after the port (`redteam_after_port`)."""
    out = []
    pending = [j for j in jobs if j.kind in ("review", "redteam", "fix") and j.state != "done" and j.inputs.get("board_pr")
               and int(j.inputs["board_pr"]) not in open_numbers]
    by_pr: dict[int, list[Job]] = {}        # grouped first: a round that goes on on the main stops naming its pull request
    for j in pending:
        by_pr.setdefault(int(j.inputs["board_pr"]), []).append(j)
    for number, mine in sorted(by_pr.items()):
        try:
            pr = ctx.gh.api(f"repos/{repo(ctx)}/pulls/{number}") or {}
            if not pr.get("merged"):
                continue
            comments = ctx.gh.api(f"repos/{repo(ctx)}/issues/{number}/comments?per_page=100", paginate=True) or []
        except GHError:
            continue
        sub = board.decode_submission(pr.get("body") or "") or {}
        for job in [j for j in mine if j.kind == "review"]:
            reviews = accepted_reviews(ctx, job, comments, shared, (job.inputs.get("merge_pending") or {}).get("comments"))
            if not reviews:
                out += review_on_main(ctx, job, number, yes)
                continue
            if not yes:
                out.append(f"#{number}: merged on GitHub; would finish {job.id} from its accepted review (dry run)")
                continue
            for author in authors_of(number, sub.get("job", ""), jobs):
                if author.state != "done":
                    finish_job(ctx, author, f"Intake: #{number} was merged on GitHub.")
            pkg = board.package_dir(ctx.cfg.board.packages_dir, job.name)
            verdict = f"{pkg}/design/review.json" if board.parse_job_id(job.id).subject == "DESIGN" else f"{pkg}/review.json"
            mode = acceptance_mode(ctx, reviews) if board.parse_job_id(job.id).subject != "DESIGN" else "contract"
            record = verdict_record(job, reviews, "accepted", mode)
            put_file(ctx, verdict, json.dumps({"review": record}, indent=1) + "\n",
                     f"Board: verdict of #{number}")
            if board.parse_job_id(job.id).subject != "DESIGN":
                job.inputs.pop("board_pr", None)     # no open pull request to red-team: the port and its red team follow
            out.append(f"#{number}: merged on GitHub; " + after_verdict(ctx, job, "accepted", reviews, number, pr, jobs,
                                                                     open_pr=False))
        for fix in [j for j in mine if j.kind == "fix" and board.artefact_of(j.id)]:
            out += fix_on_main(ctx, fix, number, pr, jobs, comments, yes)
        passes = [j for j in mine if j.kind == "redteam"]
        if passes:
            out += redteam_after_port(ctx, passes, number, pr, jobs, yes)
    return out


MERGED_FIRST = "Intake: #{number} was merged on GitHub before this {what} ran."


def off_the_pull_request(ctx, job: Job) -> None:
    """The job no longer names its (merged) board pull request: its lane works on the board's main."""
    for key in ("board_pr", "after_comment", "base_head", "merge_pending"):
        job.inputs.pop(key, None)
    ctx.board.update_spec(job)


def review_on_main(ctx, job: Job, number: int, yes: bool) -> list[str]:
    """A review that has no accepting review on its merged pull request: it reviews the board's
    main, where the merge put the design or package, and its report is a submission. One that was
    submitted (a comment the merge left unread, or one that was not counted) is run again."""
    if job.state not in ("available", "submitted"):
        return []                           # claimed: its worker is refused and releases it; blocked: a human's
    if not yes:
        return [f"#{number}: merged on GitHub; {job.id} would review the board's main (dry run)"]
    note_ = MERGED_FIRST.format(number=number, what="review") + " It reviews the board's main; its report is a submission."
    if job.state == "submitted":
        ctx.board.set_state(job, "available", note_)
    else:
        ctx.board.comment(job.number, note_)
    off_the_pull_request(ctx, job)
    return [f"#{number}: merged on GitHub; {job.id} reviews the board's main"]


def fix_on_main(ctx, fix: Job, number: int, pr: dict, jobs: list[Job], comments: list[dict], yes: bool) -> list[str]:
    """A repair of a design or package whose pull request was merged. Pushed before the merge
    (`submitted`): it is on the main, so it is done and the next review reads the main. Not run yet
    (`available`, or `blocked` for a human): it repairs the board's main, and is a submission."""
    if fix.state not in ("available", "blocked", "submitted"):
        return []
    if not yes:
        return [f"#{number}: merged on GitHub; {fix.id} would go on on the board's main (dry run)"]
    if fix.state != "submitted":
        ctx.board.comment(fix.number, MERGED_FIRST.format(number=number, what="repair")
                          + " It repairs the board's main; it is a submission.")
        off_the_pull_request(ctx, fix)
        return [f"#{number}: merged on GitHub; {fix.id} repairs the board's main"]
    from .intake import advance
    record_pusher(ctx, fix, number, comments)
    off_the_pull_request(ctx, fix)
    finish_job(ctx, fix, f"Intake: fix pushed to #{number} at `{pr['head']['sha'][:7]}`, which was merged on GitHub.")
    return [f"#{number}: merged on GitHub; {fix.id} done; " + advance(ctx, fix, Outcome(), jobs)]


def redteam_after_port(ctx, passes: list[Job], number: int, pr: dict, jobs: list[Job], yes: bool) -> list[str]:
    """A red-team round whose pull request was merged before every pass was done: the package's
    verdict is written and its authors are done (as when the intake merges it), its port is
    created, and the passes are closed as superseded. The port names the round (`redteam_round`,
    with the earlier passes and their repair), so the red team resumes there on the roadmap pull
    request. A pass a worker holds waits for the next scan (the worker is refused and releases it)."""
    from .intake import add_to_order_for_port, order_ports_after_suppliers, supersede
    if any(j.state not in ("available", "submitted") for j in passes):
        return []
    first = min(passes, key=lambda j: (board.parse_job_id(j.id).round, j.id))
    name, round_ = first.name, board.parse_job_id(first.id).round
    if not yes:
        return [f"#{number}: merged on GitHub; would port {name} and resume its red team at round {round_} on the "
                "roadmap pull request (dry run)"]
    out = []
    port = new_port(name, first, round_)
    if not any(j.id == port.id for j in jobs):
        merged(ctx, number, pr, jobs, accepted_verdict(ctx, first, number, jobs))
        deferred = order_ports_after_suppliers(ctx, [port], jobs)
        made = board.made_note(ctx.board, port, ctx.board.create(port))
        out.append(f"#{number}: merged on GitHub; created {made} (red team from round {round_} on the roadmap pull request)"
                   + ("; " + "; ".join(deferred) if deferred else "") + "; " + add_to_order_for_port(ctx, name))
    for job in passes:
        if supersede(ctx, job, f"#{number} was merged on GitHub: the red team of {name} runs on the roadmap pull request, "
                               f"after `{port.id}`", expect=job.state, closing="This pass is no longer needed"):
            out.append(f"#{number}: {job.id} superseded")
    return out


def new_port(name: str, first: Job, round_: int) -> Job:
    """The port that follows a package whose red-team round `round_` did not finish on the board."""
    inputs = {"redteam_round": round_}
    if round_ > 1:
        inputs.update(previous=list(first.inputs.get("previous", [])), repair=first.inputs.get("repair", ""))
    if first.inputs.get(STAMP) == "add":
        inputs[STAMP] = "add"          # the mode the package was accepted in (`board.successors`)
    [port] = board.inherit_origin(first, [board.new_job(board.make_id("port", name), after=list(first.after),
                                                         inputs=inputs)])
    return port


def scan(ctx, shared=None, yes: bool = False) -> list[str]:
    """Every open `needs-review` pull request on the board, advanced as its comments allow; accepted
    designs whose merge failed are merged when they can be; reviews of pull requests merged on
    GitHub are finished from their accepting review."""
    out, jobs = [], ctx.board.all_jobs()
    concluded: dict[str, Job] = {}     # the jobs this scan finished, as it left them

    def listing() -> list[Job]:
        """The board's jobs read again, with this scan's own conclusions in place of what the listing
        says of them: GitHub's listing lags its own writes, and a pass shown open again a few seconds
        after it was concluded made the next pass find its round incomplete, so the round's fix was
        never created (2026-11-14, one scan, both passes of a round seven seconds apart)."""
        return [concluded.get(j.id, j) for j in ctx.board.all_jobs()]
    pulls = ctx.gh.api(f"repos/{repo(ctx)}/pulls?state=open&per_page=100", paginate=True) or []
    out += merged_by_hand(ctx, {int(p["number"]) for p in pulls}, jobs, shared, yes)
    out += unfinished_last_fixes(ctx, {int(p["number"]) for p in pulls}, jobs, yes)
    # Oldest first: a run that its time limit cuts short has served the pull requests that waited longest.
    for pr in sorted(pulls, key=lambda p: int(p["number"])):
        if NEEDS_REVIEW not in {label["name"] for label in pr.get("labels", [])}:
            continue
        number, head = pr["number"], pr["head"]["sha"]
        mine = [j for j in jobs_of(number, jobs) if j.state != "done"]
        pushed = [j for j in mine if j.kind == "fix" and j.state == "submitted"]
        open_jobs = [j for j in mine if j.kind in ("review", "redteam") and not j.inputs.get("merge_pending")]
        retrying = [j for j in mine if j.inputs.get("merge_pending")]
        if not pushed and not open_jobs and not retrying:
            continue
        try:
            comments = ctx.gh.api(f"repos/{repo(ctx)}/issues/{number}/comments?per_page=100", paginate=True) or []
            if retrying:
                out += retry_merges(ctx, number, pr, jobs, comments, shared, yes)
                jobs = listing()
            if pushed:
                out += [fix_pushed(ctx, f, number, pr, jobs, yes, comments) for f in pushed]
                continue
            for job in sorted(open_jobs, key=lambda j: j.id):
                found = reviews_for(ctx, job, comments, head, jobs, shared, number, out)
                if not found and (line := settle_untaken(ctx, job, number, pr, jobs, yes)):
                    out.append(line)
                    if job.state == "done":
                        concluded[job.id] = job
                    jobs = listing()
                    continue
                if not found or worker_pending(ctx, job, found, shared):
                    continue
                conclude = conclude_review if job.kind == "review" else conclude_pass
                out.append(conclude(ctx, job, found, number, pr, jobs, yes))
                if job.state == "done":
                    concluded[job.id] = job
                jobs = listing()
        except GHError as exc:     # one pull request's trouble never stops the scan of the others
            out.append(f"#{number}: skipped: GitHub did not answer ({str(exc).splitlines()[0][:200]}); the next run "
                       "tries again")
    return out


# --- the review queue: what a browser reviewer can pick up ---------------------------------------------

QUEUE_LABEL = "review-queue"
QUEUE_MARK = "<!-- tauceti-roadmap-review-queue -->"


def queue_body(ctx, jobs: list[Job], pulls: list[dict]) -> str:
    """Every open review and red-team pass on a board pull request, with direct links."""
    lines = [("Reviews and red-team passes open on the job board's pull requests. To take one: open the pull "
              "request, read the brief pinned as its first comment, comment `reviewing`, then leave your review as "
              "one comment in the shape the brief gives. Comments are read only from the logins the project lists."), ""]
    rows = []
    for pr in sorted(pulls, key=lambda p: p["number"]):
        if NEEDS_REVIEW not in {label["name"] for label in pr.get("labels", [])}:
            continue
        number, head = pr["number"], pr["head"]["sha"]
        for job in sorted((j for j in jobs_of(number, jobs) if j.kind in ("review", "redteam") and j.state != "done"),
                          key=lambda j: j.id):
            rows.append(f"- [#{number}](https://github.com/{repo(ctx)}/pull/{number}) `{job.name}`: `{job.id}` "
                        f"({job.state}), head `{head[:7]}`")
    lines += rows or ["Nothing is waiting for a review."]
    return "\n".join(lines) + "\n\n" + QUEUE_MARK + "\n"


def review_queue(ctx, yes: bool = False) -> list[str]:
    """Keep the board's pinned "Review queue" issue current (edited in place, never a new comment)."""
    board_repo = ctx.cfg.repositories.board_repo()
    pulls = ctx.gh.api(f"repos/{repo(ctx)}/pulls?state=open&per_page=100", paginate=True) or []
    body = queue_body(ctx, ctx.board.all_jobs(), pulls)
    issues = ctx.gh.api(f"repos/{board_repo}/issues?labels={QUEUE_LABEL}&state=open&per_page=100", paginate=True) or []
    mine = next((i for i in issues if QUEUE_MARK in (i.get("body") or "")), None)
    if mine and mine.get("body") == body:
        return []
    if not yes:
        return ["review queue: would update" if mine else "review queue: would create and pin it"]
    if mine:
        ctx.gh.write("PATCH", f"repos/{board_repo}/issues/{mine['number']}", {"body": body})
        return [f"review queue #{mine['number']} updated"]
    made = ctx.gh.write("POST", f"repos/{board_repo}/issues", {"title": "Review queue", "body": body,
                                                                 "labels": [QUEUE_LABEL]}) or {}
    if made.get("number"):
        try:
            ctx.gh.cli_write("issue", "pin", str(made["number"]), "-R", board_repo)
        except GHError:
            pass
    return [f"review queue #{made.get('number', '?')} created"]
