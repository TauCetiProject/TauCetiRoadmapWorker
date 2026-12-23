"""The worker round: pick the most useful eligible job, take its lease, run its lane, release.

Order (`rank`, configurable under `[board]`): jobs whose roadmap descends from a target a human filed
before imported ones (`human_first`), then by stage closest to delivery first (`priority`: GATE, PORT,
FIX-RT, PRREVIEW, RT, FIX-PKG, REV-PKG, PKG, FIX-DESIGN, REV-DESIGN, DESIGN, TARGET, ERRATA; within
PRREVIEW, the re-reviews of a repaired head first), then the oldest issue. A lease is renewed by a heartbeat while the agent runs, so a long run is not mistaken
for a dead one; once the heartbeat loses it, the round writes nothing more to GitHub and keeps its
run for the next attempt. The lease is released when the round ends, whatever the outcome (a
submitted job is then held by its pull request, a parked one by its request). A round that stops
before either puts the job back to `state:available`, unless the board has moved it on from this
worker's claim meanwhile; one whose job has nothing left to do (`moot`) closes it as superseded.
"""

from __future__ import annotations

import dataclasses
import datetime as dt
import fcntl
import os
import shutil
import socket
import time

import json
from pathlib import Path

from . import board, claims
from .agents import keep_change_note, last_run_change, release_memory
from .board import Job
from .config import AGENTS, STAGE_ORDER
from .gh import GHError, GHHalt, GHRateLimited
from .lanes import Context, LaneResult, lane_for
from .lanes.base import LIMIT_WORK_NOTED, LaneBlocked, LaneDeferred, LaneMoot, clear_pending, pending_path

MAX_ATTEMPTS = 3
EX_HALTED = 78     # TauCetiWorker's code for a worker that GitHub's answers about the account stopped


def halt_path(ctx) -> Path | None:
    """`<state>/halt.json`: written when GitHub refuses the account, read by every worker of the host
    before each round. A human deletes it after looking at the account."""
    state = getattr(ctx, "state", None)
    return Path(state) / "halt.json" if state else None


def halt_record(ctx) -> dict | None:
    path = halt_path(ctx)
    try:
        return json.loads(path.read_text(encoding="utf-8")) if path else None
    except (OSError, ValueError):
        return None


def record_halt(ctx, detail: str) -> None:
    path = halt_path(ctx)
    if not path:
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"at": f"{now():%Y-%m-%dT%H:%MZ}", "worker": getattr(ctx, "worker_id", ""),
                                    "detail": detail[:600]}, indent=1) + "\n", encoding="utf-8")
    except OSError:
        pass


def attempts_path(ctx: Context) -> Path:
    return ctx.wdir / "attempts.json"


def failures(ctx: Context) -> dict[str, int]:
    try:
        return json.loads(attempts_path(ctx).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def record_failure(ctx: Context, job_id: str) -> int:
    data = failures(ctx)
    data[job_id] = data.get(job_id, 0) + 1
    try:
        attempts_path(ctx).parent.mkdir(parents=True, exist_ok=True)
        attempts_path(ctx).write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    except OSError:      # a full disk must not crash the worker: the count is lost, the job is released
        pass
    return data[job_id]


def sweep_worktrees(ctx: Context, log=print) -> list[str]:
    """At worker start: remove this worker's pr/<Name> and port/<Name> roadmap worktrees whose
    roadmap has no open job left."""
    from .lanes.pr import sweep_worktrees as sweep
    content = ctx.wdir / "content"
    if not (content / ".git").exists():
        return []
    try:
        open_names = {j.name for j in ctx.board.list_jobs(OPEN_STATES)}
    except (GHError, AttributeError):
        return []
    removed = sweep(ctx.wdir, content, open_names)
    for name in removed:
        log(f"removed the worktree {name}: its roadmap has no open job")
    return removed


OPEN_STATES = ("available", "claimed", "submitted", "needs-references", "blocked")


def prune_job_dirs(ctx: Context, log=print, keep: tuple[str, ...] = (), clock=time.time) -> list[str]:
    """At worker start and when a round starts: remove this worker's job folders
    (`workers/<id>/jobs/<JOB>/`: briefs, agent logs, scratch) that nothing has written to for
    `[worker] keep_job_days` days (0: none is removed). A folder's age is that of its newest
    modification, its own or that of an entry directly inside it. Kept whatever their age: the
    folders of the jobs in `keep` (the job the round is about to run), of every job whose
    submission stopped part-way (`pending-push.json`: the next attempt finishes it from the run
    and the records kept in its folder). A folder whose last run's session changed model
    (`agents.last_run_change`) is emptied down to a note of that change
    (`agents.keep_change_note`) and stays: its log is what tells the job's next round to keep
    nothing of the run, and the note says it in the log's place. Only directories directly under
    this worker's `jobs/` are removed; a symbolic link there is neither followed nor removed.
    Best effort: a folder that cannot be read or removed stays, the log gets one line for the
    pass, and nothing is raised. Returns the names of the folders removed."""
    wdir = getattr(ctx, "wdir", None)
    days = ctx.cfg.worker.keep_job_days
    if not wdir or days <= 0 or ctx.dry_run:
        return []
    why = "it is not a table of jobs"
    try:
        pending = json.loads(pending_path(ctx).read_text(encoding="utf-8"))
    except FileNotFoundError:
        pending = {}
    except (OSError, ValueError) as exc:
        pending, why = None, str(exc)
    if not isinstance(pending, dict):
        # Which runs are kept for a later attempt is unknown: nothing goes until the record reads again.
        log(f"job folders not pruned: {pending_path(ctx)} cannot be read ({why})")
        return []
    kept = {claims.ref_safe(str(job_id)) for job_id in (*keep, *pending) if job_id}
    cutoff = clock() - days * 86400
    removed, noted, left = [], [], []
    try:
        with os.scandir(Path(wdir) / "jobs") as found:
            entries = sorted(found, key=lambda e: e.name)
    except FileNotFoundError:
        return []
    except OSError as exc:
        log(f"job folders not pruned: {exc}")
        return []
    for entry in entries:
        if entry.name in kept:
            continue
        try:
            if not entry.is_dir(follow_symlinks=False):
                continue
            with os.scandir(entry.path) as inside:
                newest = max([entry.stat(follow_symlinks=False).st_mtime,
                              *(e.stat(follow_symlinks=False).st_mtime for e in inside)])
            if newest >= cutoff:
                continue
            change = last_run_change(Path(entry.path))
            if change:
                if keep_change_note(Path(entry.path), change):
                    noted.append(entry.name)
                continue
            shutil.rmtree(entry.path)
        except OSError as exc:
            left.append(f"{entry.name}: {exc}")
            continue
        removed.append(entry.name)
    if removed:
        log(f"pruned {len(removed)} job folder(s) not written to for {days} days: {', '.join(removed[:5])}"
            + (f" and {len(removed) - 5} more" if len(removed) > 5 else ""))
    if noted:
        log(f"{len(noted)} job folder(s) whose last run changed model keep only the note of it: {', '.join(noted[:5])}"
            + (f" and {len(noted) - 5} more" if len(noted) > 5 else ""))
    if left:
        log(f"{len(left)} job folder(s) could not be pruned and stay ({left[0]})")
    return removed


def rank(jobs: list[Job], order: list[str] | None = None, priority: list[str] | tuple[str, ...] = STAGE_ORDER,
         human_first: bool = True, known: dict[str, str] | None = None, late=None) -> list[Job]:
    """The jobs in the order a worker takes them: the reviews `late` picks out (`late_review`: pull
    requests by `[prreview] late_authors`) after every other job; before them, those whose roadmap
    descends from a target a human
    filed first (`human_first`), then imported ones (an unknown origin counts as imported); within
    each, by stage in `priority` (closest to delivery first, unlisted stages after), then the
    re-reviews of a repaired head before the other reviews of roadmap pull requests (`rereview`), the
    errata of a roadmap in a pull request before those of one on main (the former can still be
    repaired), then oldest first. `order` (the merge order) is no longer a key; it is accepted for
    callers that pass it."""
    known = known if known is not None else board.origins(jobs)
    stage = {s: i for i, s in enumerate(priority)}

    def key(j: Job):
        human = board.origin_of(j, known).startswith("target:")
        first_review = j.kind == "prreview" and not j.inputs.get("rereview")
        on_main = j.kind == "errata" and not j.inputs.get("pr")
        return (bool(late and late(j)), 0 if human or not human_first else 1,
                stage.get(board.stage_of(j.id), len(stage)), first_review, on_main, j.number)
    return sorted(jobs, key=key)


def late_review(p, own=None):
    """Whether a job is a review of a pull request by one of `[prreview] late_authors` that
    `late_except` does not name (`p`: the `[prreview]` table), or by one of this host's own
    `[worker] late_authors` that its `late_except` does not name (`own`: the `[worker]` table)."""
    authors, kept = {a.lower() for a in p.late_authors}, {int(n) for n in p.late_except}
    if own is not None:
        authors |= {a.lower() for a in own.late_authors}
        kept |= {int(n) for n in own.late_except}

    def late(job: Job) -> bool:
        if job.kind != "prreview" or str(job.inputs.get("owner") or "").lower() not in authors:
            return False
        try:
            return int(job.inputs.get("pr") or 0) not in kept
        except (TypeError, ValueError):
            return True
    return late


class WorkerBusy(Exception):
    """Another process holds this worker id's state directory."""


def hold_worker_dir(wdir: Path):
    """An exclusive lock on `workers/<id>/worker.lock`, held as long as the returned file stays
    open (a worker process's lifetime): two processes with one worker id would reset each other's
    checkouts and release each other's jobs. Raises WorkerBusy, naming the holder, when it is held."""
    wdir.mkdir(parents=True, exist_ok=True)
    handle = open(wdir / "worker.lock", "a+", encoding="utf-8")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        handle.seek(0)
        holder = handle.read().strip() or "another process"
        handle.close()
        raise WorkerBusy(f"worker {wdir.name} is already running here ({holder}; lock {wdir / 'worker.lock'}): "
                         "stop it, or start this one with another --worker-id") from None
    handle.seek(0)
    handle.truncate()
    handle.write(f"pid {os.getpid()} on {socket.gethostname()}\n")
    handle.flush()
    return handle


PAUSED = "paused by a usage limit"


def for_job(ctx: Context, job: Job, paused: dict[str, dt.datetime] | None = None) -> tuple[Context | None, str]:
    """(the context a job runs in, '') or (None, why this worker leaves it). The family is the
    operator's `--agent`, else the agent the job requires, else its lane's. The model is the one the
    job requires (a red-team pass), else the one its lane pins for that family (`[agents.lanes.<kind>]
    model`, `codex_model`, `claude_model`), else the family's default. A worker pinned with `--model`
    leaves a job that needs another model; one pinned with `--agent` only lets the lane pick it. A
    family in `paused` (a usage limit, until when) is left until then."""
    cfg = ctx.cfg
    refused = no_review_reason(cfg, job)       # the operator's own choice, before anything the job names
    if refused:
        return None, refused
    agent = ctx.agent if ctx.agent_fixed else (job.requires_agent or cfg.lane_agent(job.kind)[0])
    if job.requires_agent and job.requires_agent != agent:
        return None, f"needs agent {job.requires_agent}"
    if paused and agent in paused:
        return None, f"{agent} {PAUSED} until {paused[agent]:%Y-%m-%dT%H:%MZ}"
    pinned = "" if job.requires_model else author_model(cfg, job)
    if pinned:        # the operator's own choice for this author's pull requests: only its workers on that model
        if ctx.model != pinned:
            return None, f"this host takes the reviews of this author's pull requests on {pinned}"
        return ctx, ""
    want = job.requires_model or cfg.lane_model(job.kind, agent)
    if ctx.model_fixed:
        if want and ctx.model != want:
            allowed = [job.requires_model] if job.requires_model else list(cfg.lane_models(job.kind).values())
            return None, f"{job.id} needs {' or '.join(dict.fromkeys(allowed))}; this worker is pinned to {ctx.model}"
        model = ctx.model
    else:
        model = want or (ctx.model if agent == ctx.agent else cfg.model_for(agent))
    if agent == ctx.agent and model == ctx.model:
        return ctx, ""
    if agent != ctx.agent and not shutil.which(agent):
        return None, "its agent is not installed here"
    return dataclasses.replace(ctx, agent=agent, model=model), ""


def no_review_reason(cfg, job: Job) -> str:
    """Why no worker of this host takes a job, or '': it is a review of a pull request that the host's
    `[worker] no_review_prs` names, or of one by one of its `no_review_authors` that its
    `no_review_except` does not name."""
    own = getattr(cfg, "worker", None)
    if job.kind != "prreview":
        return ""
    try:
        number = int(job.inputs.get("pr") or 0)
    except (TypeError, ValueError):
        number = 0
    if number and number in {int(n) for n in getattr(own, "no_review_prs", None) or []}:
        return "this host takes no review of this pull request"
    authors = {str(a).lower() for a in getattr(own, "no_review_authors", None) or []}
    if not authors or number in {int(n) for n in getattr(own, "no_review_except", None) or []}:
        return ""
    if str(job.inputs.get("owner") or "").lower() in authors:
        return "this host takes no review of this author's pull requests"
    return ""


def no_review(cfg, job: Job) -> bool:
    """Whether no worker of this host takes a job (see `no_review_reason`)."""
    return bool(no_review_reason(cfg, job))


def author_model(cfg, job: Job) -> str:
    """The model this host's workers take a pull-request review on, when `[worker] author_models` names
    the pull request's author and `[worker] late_except` does not name the pull request; else ''."""
    own = getattr(cfg, "worker", None)
    models = {str(k).lower(): str(v) for k, v in (getattr(own, "author_models", None) or {}).items()}
    if job.kind != "prreview" or not models:
        return ""
    try:
        number = int(job.inputs.get("pr") or 0)
    except (TypeError, ValueError):
        number = 0
    if number in {int(n) for n in getattr(own, "late_except", None) or []}:
        return ""
    return models.get(str(job.inputs.get("owner") or "").lower(), "")


def other_family(ctx: Context, job: Job, lane, paused: dict | None = None) -> Context | None:
    """The context of another agent family this worker can run that is eligible for the job (a review
    the author's family may not take), or None. A worker pinned with --agent or --model never switches."""
    if ctx.agent_fixed or ctx.model_fixed:
        return None
    for agent in sorted(usable_families(ctx) - {ctx.agent} - set(paused or {})):
        model = ctx.cfg.lane_model(job.kind, agent) or ctx.cfg.model_for(agent)
        alt = dataclasses.replace(ctx, agent=agent, model=model)
        if not lane.eligible(job, alt):
            return alt
    return None


def waited_minutes(job: Job, now: dt.datetime | None = None) -> float | None:
    """How long a job can have waited: the minutes since its issue was filed (`Job.filed`; a job
    released by the worker that had it has waited since then at least); None when the board did not
    say. The filing time, not the issue's last change: a comment or a relabel must not keep a job
    from the overflow workers for ever."""
    try:
        since = dt.datetime.fromisoformat(job.filed.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return None
    if since.tzinfo is None:
        since = since.replace(tzinfo=dt.UTC)
    return ((now or dt.datetime.now(dt.UTC)) - since).total_seconds() / 60


def held_back(base: Context, job: Job, now: dt.datetime | None = None) -> bool:
    """Whether this worker leaves `job` to the workers that have its kind first: the worker is the
    overflow for that kind (`Context.overflow`: kind -> minutes) and the job has waited less than
    that. A job whose wait the board does not give is taken."""
    minutes = (base.overflow or {}).get(job.kind)
    if not minutes:
        return False
    waited = waited_minutes(job, now)
    return waited is not None and waited < minutes


NAMED_JOB_WAITS = (15, 30, 45)     # seconds between readings of the board for a job asked for by name


def named_job(base: Context, job_id: str, only: tuple[str, ...] | None, jobs: list[Job], log=print,
              pause=None) -> list[Job]:
    """The job asked for by name, as a list of at most one. GitHub's listing can lag an issue filed
    seconds ago, and a supervisor that files a round and starts its worker at once found nothing and
    ended idle with the round left untaken: the board is read again, a few times, before giving up."""
    for wait in (*NAMED_JOB_WAITS, 0):
        found = [j for j in jobs if j.id == job_id]
        if found or not wait:
            return found
        log(f"{job_id} is not in the listing of available jobs yet: reading the board again in {wait} s")
        (pause or time.sleep)(wait)
        jobs = base.board.list_jobs(("available",), tuple(only) if only else None)
    return []


ORIGINS_TTL = 30 * 60      # seconds one reading of the whole board's origins is reused by the workers of a host
ORIGINS_RETRY = 5 * 60     # seconds after a reading that failed before a worker of the host tries again


def origins_path(ctx: Context) -> Path:
    return ctx.state / "board-origins.json"


def kept_origins(path: Path, now=time.time) -> tuple[dict[str, str], float | None, float | None]:
    """(the origins of the reading kept in `path`, its age in seconds, the seconds since a reading last
    failed): an age of None when there is no usable reading, a None last when none is recorded."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        kept, at = dict(data["origins"]), float(data["at"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}, None, None
    try:
        failed = now() - float(data["failed"])
    except (KeyError, TypeError, ValueError):
        failed = None
    return kept, (now() - at if at else None), failed


def keep_origins(path: Path, data: dict) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(data) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    except (OSError, AttributeError):
        pass


def board_origins(ctx: Context, jobs: list[Job], now=time.time) -> dict[str, str]:
    """Roadmap name -> origin, for ranking the jobs of a round (`rank`). The jobs listed say most of
    it. For a roadmap none of them says, the whole board is read: over a hundred pages on a busy
    board, and every worker of a host read it at the start of every round (a job whose roadmap has
    no origin anywhere on the board asks for it every time), which spent the host's hourly GitHub
    quota on listings. One reading is kept in `<state>/board-origins.json` and reused by every
    worker of the host for ORIGINS_TTL: an origin does not change once it is set, and a roadmap
    newer than the reading ranks as imported until the next one. A reading that fails leaves the
    older one in use; a state directory that cannot be written costs a reading a round, as before.

    One worker of the host reads at a time (a lock beside the file, never waited for: the others rank
    with the older reading meanwhile), and after a reading that failed none tries again for
    ORIGINS_RETRY. 2026-11-24: a board of 22,000 issues is 220 pages a reading; when the kept reading
    ran out, the workers that started a round in the minutes one reading takes each made their own,
    and once GitHub's limit was hit every reading failed part-way and every round began another: nine
    workers spent the hour's quota of the App and then of the operator on listings."""
    known = board.origins(jobs)
    if all(board.origin_of(j, known) for j in jobs):
        return known
    try:
        path = origins_path(ctx)
    except AttributeError:
        path = None
    kept, age, failed = kept_origins(path, now) if path is not None else ({}, None, None)

    def due(age: float | None, failed: float | None) -> bool:
        return (age is None or not 0 <= age < ORIGINS_TTL) and not (failed is not None and 0 <= failed < ORIGINS_RETRY)

    if not due(age, failed):
        return {**kept, **known}
    lock = None
    try:
        if path is not None:
            try:
                path.parent.mkdir(parents=True, exist_ok=True)
                lock = open(path.with_name(path.name + ".lock"), "a", encoding="utf-8")      # noqa: SIM115
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return {**kept, **known}            # another worker of the host is reading the board now
            except OSError:
                lock = None                         # no lock can be had here: a reading a round, as before
            else:
                kept, age, failed = kept_origins(path, now)      # a reading that ended while this one was deciding
                if not due(age, failed):
                    return {**kept, **known}
        try:
            read = board.origins(ctx.board.all_jobs())
        except (GHError, AttributeError):
            if path is not None:
                keep_origins(path, {"at": (now() - age) if age is not None else 0, "origins": kept, "failed": now()})
            return {**kept, **known}
        kept = read
        if path is not None:
            keep_origins(path, {"at": now(), "origins": kept})
    finally:
        if lock is not None:
            lock.close()
    return {**kept, **known}


def work_once(base: Context, only: tuple[str, ...] | None, job_id: str = "", order: list[str] | None = None,
              log=print, avoid: set[str] | None = None, paused: dict[str, dt.datetime] | None = None,
              noted: dict[str, dt.datetime] | None = None) -> LaneResult:
    """One round. `avoid`: jobs this process already failed to set up or found moot (left alone, silently).
    `paused`: agent families out of quota, until when; their jobs are skipped, logged once per pause
    (`noted` keeps which pauses were logged). A worker that is the overflow for a kind (`work
    --overflow`, `held_back`) leaves the jobs of that kind that have not waited long enough, silently;
    a job named with `job_id` is taken whatever its wait, and looked for again when the listing does
    not show it yet (`named_job`)."""
    jobs = base.board.list_jobs(("available",), tuple(only) if only else None)
    if job_id:
        jobs = named_job(base, job_id, only, jobs, log)
    waiting = 0
    if not job_id and base.overflow:
        kept = [j for j in jobs if not held_back(base, j)]
        waiting, jobs = len(jobs) - len(kept), kept
    failed_before = failures(base)
    known = board_origins(base, jobs)
    cfg = base.cfg.board
    for job in rank(jobs, order or [], cfg.priority, cfg.human_first, known, late_review(base.cfg.prreview, base.cfg.worker)):
        if avoid and job.id in avoid:
            continue
        if failed_before.get(job.id, 0) >= MAX_ATTEMPTS:
            log(f"skip {job.id}: failed {MAX_ATTEMPTS} times on this worker (see its jobs/ folder)")
            continue
        ctx, why = for_job(base, job, paused)
        if ctx is None:
            family = why.split(" ", 1)[0]
            if PAUSED not in why:
                log(f"skip {job.id}: {why}")
            elif noted is None or noted.get(family) != paused[family]:
                log(f"skip {family} jobs (first: {job.id}): {why}")
                if noted is not None:
                    noted[family] = paused[family]
            continue
        lane = lane_for(job)
        reason = lane.eligible(job, ctx)
        if reason and job.independent_of and not job.requires_agent:
            # Separation by family: a worker with another family installed takes the review with it.
            other = other_family(ctx, job, lane, paused)
            if other is not None:
                ctx, reason = other, ""
        if reason:
            log(f"skip {job.id}: {reason}")
            continue
        key = claims.job_key(ctx.cfg.project.name, job.id)
        ttl = ctx.cfg.claims.job_ttl_seconds
        status = take_job_lease(ctx.claims, key, ttl) if ctx.claims and not ctx.dry_run else claims.ERROR
        if status == claims.HELD:
            log(f"skip {job.id}: " + ("its lease could not be read" if ctx.claims.held_unread
                                      else "another worker holds it"))
            continue
        if status == claims.ERROR and ctx.claims and not ctx.dry_run:
            log(f"{job.id}: the lease could not be registered; proceeding unclaimed (fail-open)"
                + (f": {ctx.claims.last_push_error}" if getattr(ctx.claims, "last_push_error", "") else ""))
        return run_job(ctx, job, lane, key, log, held=status == claims.ACQUIRED)
    return LaneResult("", "idle", "no eligible job" + (f" ({waiting} left to the workers that have them first)"
                                                       if waiting else ""))


def take_job_lease(lock: claims.Claims, key: str, ttl: int) -> int:
    """This worker's acquisition of a job's lease (`claims.Claims.acquire`). A lease of the job that cannot
    be read is held until the host has seen it unread for longer than the longest lease a holder of a job
    key takes (`job_bound`), counted from the host's first sight of it, which outlives a restart
    (`claims.Claims._sights`). The heartbeat of a run that goes on unclaimed waits as long (`run_job`)."""
    return lock.acquire(key, ttl, longest=job_bound(ttl))


def job_bound(ttl: int) -> int:
    """The longest lease a holder of a job key takes: a worker's (`ttl`) or a `reviewing` comment's
    (`boardpr.COMMENT_CLAIM_TTL`)."""
    from .boardpr import COMMENT_CLAIM_TTL
    return max(ttl, COMMENT_CLAIM_TTL)


class NotAvailable(Exception):
    """The job's issue was not `state:available` any more when this worker went to claim it."""


# Outcomes after which the job goes back to `state:available`: the lane stopped before it submitted
# or parked the job (a submission holds it as `submitted`, a request as `needs-references`).
# `setup-failed` is an exception before any agent ran (a brief that does not render, a checkout):
# the operator's side, so it is not counted against the job, and this process leaves the job alone.
RELEASED = ("failed", "setup-failed", "limited", "skipped", "interrupted", "lease-lost")


def run_job(ctx: Context, job: Job, lane, key: str, log=print, held: bool = True) -> LaneResult:
    """Claim, run the lane, and end the round in one place: the lease is always released, and every
    way a lane can stop before it submits (a failure it reports, an exception from git, GitHub or
    anything else, a usage limit, an interrupt, the lease lost) goes through `release`. While the
    lane runs, a heartbeat renews the lease (`held`: it was acquired; otherwise it tries to take it)
    and fences `ctx.gh`: after the lease is lost, every GitHub write the lane attempts raises. Before
    the lane runs, the worker's old job folders are removed (`prune_job_dirs`), never this job's."""
    interrupt = None
    try:
        if not ctx.dry_run:
            try:
                # The listing a job is picked from lags the board by seconds: the claim is written only
                # while the issue is still `state:available`, so a job the board has since closed
                # (`done`) or another worker has claimed is never put back into circulation.
                claimed = ctx.board.set_state(job, "claimed", f"Claimed for `{job.id}` by worker `{ctx.worker_id}` "
                                                              f"(`{ctx.operator}`, {ctx.agent}).", expect="available")
            except GHError:
                claimed = True  # no write access to the board: the lease is the claim; `board sync` mirrors it
            if not claimed:
                raise NotAvailable(f"{job.id} is no longer `state:available`")
        log(f"start {job.id} ({lane.__class__.__name__}, {ctx.agent} {ctx.model})")
        prune_job_dirs(ctx, log, keep=(job.id,))
        ttl, every = ctx.cfg.claims.job_ttl_seconds, ctx.cfg.claims.renew_seconds
        with claims.Heartbeat(None if ctx.dry_run else ctx.claims, key, ttl, every, held=held, gh=ctx.gh, log=log,
                              longest=job_bound(ttl)):
            result = lane.run(job, ctx)
        result.agent = result.agent or ctx.agent
    except NotAvailable as exc:
        result = LaneResult(job.id, "taken", str(exc))
    except LaneDeferred as exc:
        # As a job that was not eligible: released, no failure counted, and `eligible` leaves it from now on.
        log(f"skip {job.id}: {exc}")
        result = LaneResult(job.id, "skipped", str(exc))
    except LaneBlocked as exc:
        result = LaneResult(job.id, "blocked", str(exc))
    except LaneMoot as exc:       # (a LaneError too: before the clause that releases every other one)
        result = LaneResult(job.id, "moot", str(exc))
    except GHHalt as exc:
        result = LaneResult(job.id, "halted", str(exc))
    except GHRateLimited as exc:
        result = LaneResult(job.id, "github-limited", str(exc), retry_at=dt.datetime.fromtimestamp(exc.until, dt.UTC))
    except claims.LeaseLost as exc:
        result = LaneResult(job.id, "lease-lost", str(exc))
    except Exception as exc:  # noqa: BLE001 - git, GitHub, the lane's own errors or a bug: all release the job
        status = "failed" if getattr(lane, "agent_started", True) else "setup-failed"
        result = LaneResult(job.id, status, f"{type(exc).__name__}: {exc}")
    except BaseException as exc:  # noqa: BLE001 - Ctrl-C or SystemExit: release the job, then stop
        interrupt, result = exc, LaneResult(job.id, "interrupted", type(exc).__name__)
    finally:
        if ctx.claims and not ctx.dry_run:
            ctx.claims.release(key)
    if result.status in ("halted", "github-limited"):
        # Nothing more is sent: `board sync` puts the job back once its lease is gone.
        return result
    if result.status == "taken":
        log(f"skip {job.id}: no longer available (closed or claimed since it was listed)")
        return result   # the issue is as the board or the other worker left it: nothing is written
    release(ctx, job, result, log)
    request_board_run(ctx, result, log)
    if interrupt is not None:
        raise interrupt
    return result


DISPATCH_GAP = 60          # seconds: a worker asks for a board run at most this often
_last_dispatch = [0.0]


def request_board_run(ctx: Context, result: LaneResult, log=print, clock=time.monotonic) -> bool:
    """After a round that submitted, parked, blocked, closed or released a job, ask GitHub to run the board
    workflow now (`workflow_dispatch`), so the intake does not wait for an unreliable schedule. Off
    with `[board] dispatch = false`; failures are ignored (the schedule stays the fallback)."""
    cfg = ctx.cfg.board
    if not cfg.dispatch or ctx.dry_run or result.status in ("dry-run", "idle", "skipped"):
        return False
    if clock() - _last_dispatch[0] < DISPATCH_GAP:
        return False
    try:
        ctx.gh.cli_write("workflow", "run", cfg.dispatch_workflow, "-R", ctx.cfg.repositories.board_repo())
    except (GHError, AttributeError):
        return False
    _last_dispatch[0] = clock()
    log("board run requested")
    return True


def release(ctx: Context, job: Job, result: LaneResult, log=print) -> None:
    """End a round that did not submit or park the job: count a failure, and put the job back to
    `state:available` (the only state label it keeps), or to `state:blocked` when it needs a human.
    Either move is made only while the job is as this round left it, `claimed` by this worker
    (`claim_problem`, then its labels read again just before the write): a job another worker or the
    board has moved on since (taken over, submitted, done) is left as it is, so a stale round never
    overwrites a newer state. A round whose job has nothing left to do (`moot`) closes it instead
    (`close_moot`)."""
    if ctx.dry_run:
        return
    if result.status == "moot":
        close_moot(ctx, job, result, log)
        return
    if result.status == "blocked":
        state = "blocked"
        note = f"Blocked by worker `{ctx.worker_id}`: {result.detail[:600]} A human decides how to continue."
    elif result.status in RELEASED:
        state, note = "available", f"Released by worker `{ctx.worker_id}`: {result.status} ({result.detail[:300]})."
    else:
        return
    if result.status == "failed":
        record_failure(ctx, job.id)
    why = claim_problem(ctx, job)
    try:
        if not why and not ctx.board.set_state(job, state, note, expect="claimed"):
            why = "its issue is no longer `state:claimed`"
    except GHError:
        return  # no write access to the board: `board stale --release` frees the claim later
    if why:
        log(f"{job.id}: left as it is, not set to {state}: {why}")


def close_moot(ctx: Context, job: Job, result: LaneResult, log=print) -> None:
    """End a round whose job has nothing left to do (`LaneMoot`): the job is closed the way the board closes
    a round nobody needs (`intake.supersede`: `state:done` with the `superseded` label, a comment saying
    why, the issue closed), only while it is still `claimed` by this worker (`claim_problem`, then
    `expect="claimed"`), and its kept run, if any, is forgotten. No failure is counted. A job moved on since
    is left as it is. A board that refuses a write leaves the job as far as the writes went: still claimed
    (the stale-claim release puts it back, and a later attempt finds it moot again), or done on an open
    issue, which no listing of jobs to take shows (`board sync` closes a gate round's:
    `intake.settle_operator_rounds`). `GHRateLimited` and `GHHalt` go on to the caller, as from `release`."""
    from .intake import supersede      # here, as `job_bound` imports boardpr: none of the board's code at import
    why = claim_problem(ctx, job)
    detail = result.detail[:600]
    try:
        if not why and not supersede(ctx, job, detail[:1].upper() + detail[1:], expect="claimed",
                                     closing="This job has nothing left to do", by=f"worker `{ctx.worker_id}`"):
            why = "its issue is no longer `state:claimed`"
    except GHError as exc:
        why = f"the board refused a write ({str(exc).splitlines()[0][:200] if str(exc) else type(exc).__name__})"
    finally:
        # Never claimed again once its state is written, whatever stops the close after that (a refused
        # write, or GitHub's limit or halt, which go on to the caller): a run kept for it has nothing to finish.
        if job.state == "done":
            clear_pending(ctx, job)
    if why:
        log(f"{job.id}: " + ("set done, not closed" if job.state == "done" else "left as it is, not closed")
            + f": {why}")


def claim_problem(ctx: Context, job: Job) -> str:
    """'' when the job's issue still carries this worker's claim: its newest "Claimed for" comment
    names this worker id and operator, and no other owner holds a live lease on it; else why not."""
    try:
        claim = board.last_claim(ctx.board.comments(job.number), job.id)
    except (GHError, AttributeError):
        return "its comments could not be read"
    if not claim:
        return "its issue carries no claim"
    if claim["worker"] != ctx.worker_id or claim["operator"].lower() != (ctx.operator or "").lower():
        return f"its last claim is by {claim['who']}"
    lease = ctx.claims.read(claims.job_key(ctx.cfg.project.name, job.id)) if ctx.claims else None
    if claims.lease_live(lease, int(time.time())) and lease.get("owner") != getattr(ctx.claims, "owner", ""):
        return f"{lease.get('owner')} holds its lease"
    return ""


QUICK_POLL = 60     # seconds: the latest first poll after a failure or after a parked job is answered
AFTER_ROUND = 20    # seconds between a round that did something and the next
PARKED_WATCH = 3 * 3600   # idle seconds a parked job is watched for its answer; then the idle poll finds it
LIMIT_MARGIN = 300        # seconds after a usage limit's reset before its family is tried again
LIMIT_UNKNOWN = 1800      # seconds a usage limit with no reset time pauses its family
LIMIT_UNKNOWN_MAX = 4 * 3600   # the longest such pause: each such limit in a row doubles it, up to this


def release_leftovers(ctx: Context, log=print) -> list[str]:
    """Jobs this worker id still holds from a process that ended without releasing them (killed
    before it could, or crashed): its leases, and the claimed jobs whose last "Claimed for" comment
    names this worker id and operator, lease or not (a process that died before it wrote one). A
    worker id runs one process at a time (`hold_worker_dir`), so at startup they go back to
    `state:available`, each while its issue still reads `state:claimed`. Returns the jobs released."""
    if ctx.dry_run:
        return []
    prefix = f"roadmap/{ctx.cfg.project.name}/job/"
    mine = []
    if ctx.claims:
        try:
            keys = ctx.claims.live_keys(prefix)
            mine = [k for k in keys if (ctx.claims.read(k) or {}).get("owner") == ctx.claims.owner]
        except Exception:  # noqa: BLE001 - fail-open, like every lease operation
            mine = []
    try:
        claimed = {claims.job_key(ctx.cfg.project.name, j.id): j for j in ctx.board.list_jobs(("claimed",))}
    except GHError:
        claimed = {}
    out = released_by_comment(ctx, claimed, set(mine), log)
    for key in mine:
        ctx.claims.release(key)
        job = claimed.get(key)
        if job:
            try:
                ctx.board.set_state(job, "available", f"Released by worker `{ctx.worker_id}` at its start: its previous "
                                                      "process ended without releasing the job.", expect="claimed")
            except GHError:
                pass
        out.append(job.id if job else key[len(prefix):])
        log(f"released {out[-1]}: left claimed by this worker's previous process")
    return out


def released_by_comment(ctx: Context, claimed: dict, leased: set[str], log=print) -> list[str]:
    """The claimed jobs whose claim comment names this worker id and operator but that hold no lease
    of this worker (those `release_leftovers` releases by their lease), unless another owner holds a
    live lease on them."""
    out = []
    for key, job in claimed.items():
        if key in leased or claim_problem(ctx, job):
            continue
        try:
            if not ctx.board.set_state(job, "available", f"Released by worker `{ctx.worker_id}` at its start: its "
                                       "previous process claimed the job and ended without a release (no lease).",
                                       expect="claimed"):
                continue
        except GHError:
            continue
        out.append(job.id)
        log(f"released {job.id}: claimed by this worker's previous process, with no lease")
    return out


def current_build() -> str:
    from .build import build_id
    return build_id()


def usable_families(ctx: Context) -> set[str]:
    """The agent families this worker can run: the pinned one (`--agent` or `--model`), else every
    installed one."""
    agent = getattr(ctx, "agent", "")
    if getattr(ctx, "agent_fixed", False) or getattr(ctx, "model_fixed", False):
        return {agent} - {""}
    return {a for a in AGENTS if shutil.which(a)} | ({agent} - {""})


def pause_until(result: LaneResult, repeats: int = 0) -> dt.datetime:
    """When a usage limit ends, with a margin: its reset time plus five minutes, else half an hour.
    `repeats`: the limits with no reset time and no work that came just before this one; each
    doubles the half hour, up to LIMIT_UNKNOWN_MAX (an account out of credits has no reset to wait
    for, and every try claims a job, holds it for minutes and releases it)."""
    if result.retry_at:
        wake = result.retry_at if result.retry_at.tzinfo else result.retry_at.replace(tzinfo=dt.UTC)
        return wake.astimezone(dt.UTC) + dt.timedelta(seconds=LIMIT_MARGIN)
    return now() + dt.timedelta(seconds=min(LIMIT_UNKNOWN * 2 ** repeats, LIMIT_UNKNOWN_MAX))


def blind_limit(result: LaneResult) -> bool:
    """A usage limit that names no reset time and stopped the agent before it did any work: the
    sign of an account that is out of credits, as against a quota that comes back on a schedule."""
    return result.status == "limited" and not result.retry_at and result.worked < LIMIT_WORK_NOTED


CONF_POLL = 300   # seconds between two looks at the configuration by a looping worker


def work_loop(ctx: Context, only, order_fn, idle_sleep: int | None = None, log=print, sleep=time.sleep,
              build: str = "", conf=None, conf_started: str = "", clock=time.monotonic) -> str:
    """Rounds until interrupted: sleep through idle periods and usage limits. A usage limit pauses
    only the family that hit it (until its reset plus five minutes): the worker goes on with jobs
    of its other families and leaves that family's jobs alone until then; a worker whose every
    usable family is paused sleeps until the first pause ends. A limit with no reset time pauses
    its family for half an hour; each further one in a row that came before any work doubles the
    pause, up to four hours, and a submitted round of the family ends the row. An idle worker sleeps
    `[worker] idle_seconds`, except that the next poll comes within QUICK_POLL seconds after a
    failure (the job was released and may be due again), and after the board answers a job this
    worker parked for references (looked up every QUICK_POLL seconds of idle time, for at most
    PARKED_WATCH seconds per job). A board that cannot be read counts as an idle round. With `build`
    (the build it started on), every round boundary compares it with the installed build and
    returns "restart" when they differ. With `conf` (a function giving the fingerprint of the
    configuration a worker starting now would load, `config.fingerprint`) and `conf_started` (the one
    this worker loaded), a round boundary also compares those two, at most every CONF_POLL seconds,
    and returns "restart" when they differ: a worker holds the configuration it started with, so a
    change of the project's file or of the operator's overlay would otherwise reach it only at its
    next restart (2026-11-24: `[prreview] review_changes_of_merged` was switched on, and every
    running worker went on reviewing in full). A configuration that cannot be read, or that does not
    validate, has no fingerprint and restarts nothing. GitHub's refusal of the account (`GHHalt`), here or on another
    worker of the host (`halt.json`), returns "halted"; a spent primary rate limit sleeps until it
    resets."""
    idle = idle_sleep or ctx.cfg.worker.idle_seconds
    parked: dict[str, float] = {}   # jobs this worker parked -> idle seconds left to watch for the answer
    quick = False                    # the next idle wait is short
    avoid: set[str] = set()          # jobs this process failed to set up or found moot
    paused: dict[str, dt.datetime] = {}   # agent family -> end of its usage limit
    noted: dict[str, dt.datetime] = {}    # pauses already logged by work_once
    blind: dict[str, int] = {}            # agent family -> its limits in a row with no reset time and no work
    conf_seen: float | None = None        # when the configuration was last looked at
    while True:
        for family in [f for f, until in paused.items() if until <= now()]:
            del paused[family]
            noted.pop(family, None)
            log(f"{now():%Y-%m-%dT%H:%MZ} {family}'s usage limit is over: its jobs are eligible again")
        if build:
            installed = current_build()
            if not installed:
                log(f"{now():%Y-%m-%dT%H:%MZ} the installed build cannot be read (being replaced?); going on with {build}")
            elif installed != build:
                log(f"{now():%Y-%m-%dT%H:%MZ} installed build changed ({build} → {installed}); exiting for restart")
                return "restart"
        at = clock() if conf and conf_started else 0.0
        if conf and conf_started and (conf_seen is None or at - conf_seen >= CONF_POLL):
            conf_seen = at
            present = conf()
            if present and present != conf_started:
                log(f"{now():%Y-%m-%dT%H:%MZ} the configuration changed ({conf_started} → {present}); "
                    "exiting for restart")
                return "restart"
        if halt := halt_record(ctx):
            log(f"{now():%Y-%m-%dT%H:%MZ} halted: {halt.get('detail', '')} ({halt_path(ctx)}, {halt.get('at', '')})")
            return "halted"
        try:
            result = work_once(ctx, only, order=order_fn(), log=log, avoid=avoid, paused=paused, noted=noted)
        except GHHalt as exc:
            result = LaneResult("", "halted", str(exc))
        except GHRateLimited as exc:
            result = LaneResult("", "github-limited", str(exc), retry_at=dt.datetime.fromtimestamp(exc.until, dt.UTC))
        except GHError as exc:
            result = LaneResult("", "idle", f"the board could not be read: {exc}")
        except OSError as exc:     # a full disk (ENOSPC) and the like: wait, never crash-loop
            result = LaneResult("", "idle", f"the host failed the round ({exc}); waiting before the next one")
        log(f"{now():%Y-%m-%dT%H:%MZ} {result.job or '-'} {result.describe()}")
        release_memory()
        if result.status == "halted":
            record_halt(ctx, result.detail)
            log(f"{now():%Y-%m-%dT%H:%MZ} GitHub refused the account: no more rounds on this host until a human "
                f"looks at it and deletes {halt_path(ctx)}")
            return "halted"
        if result.status == "github-limited":
            sleep(max(QUICK_POLL, (result.retry_at - now()).total_seconds()))
            continue
        if result.status == "needs-references":
            parked[result.job] = PARKED_WATCH
        else:
            parked.pop(result.job, None)
        if result.status in ("setup-failed", "moot"):     # a moot job too, should its close not have gone through
            avoid.add(result.job)
        if result.status == "submitted":
            blind.pop(result.agent, None)
        if result.status == "limited":
            family = result.agent or getattr(ctx, "agent", "")
            repeats = blind.get(family, 0) if blind_limit(result) else 0
            blind[family] = repeats + 1 if blind_limit(result) else 0
            paused[family] = max(pause_until(result, repeats), paused.get(family, now()))
            if repeats:
                log(f"{now():%Y-%m-%dT%H:%MZ} {family}: {repeats + 1} usage limits in a row with no reset time and "
                    f"no work done; its next job is tried at {paused[family]:%Y-%m-%dT%H:%MZ}")
            usable = usable_families(ctx) or {family}
            if usable <= set(paused):
                sleep(max(LIMIT_MARGIN, (min(paused[f] for f in usable) - now()).total_seconds()))
            else:
                log(f"{now():%Y-%m-%dT%H:%MZ} {family} {PAUSED} until {paused[family]:%Y-%m-%dT%H:%MZ}; "
                    f"going on with {', '.join(sorted(usable - set(paused)))}")
                sleep(AFTER_ROUND)
        elif result.status == "idle" and quick:
            quick = False
            sleep(min(QUICK_POLL, idle))
        elif result.status == "idle":
            answered = wait_idle(ctx, idle, parked, sleep)
            if answered:
                log(f"{now():%Y-%m-%dT%H:%MZ} {', '.join(sorted(answered))} answered on the board: polling now")
            quick = bool(answered)
        else:
            quick = result.status == "failed"    # the job was released: if the next poll misses it, retry soon
            sleep(AFTER_ROUND)


def wait_idle(ctx: Context, seconds: float, parked: dict[str, float], sleep=time.sleep) -> set[str]:
    """Sleep up to `seconds`. While jobs this worker parked are waiting for references, look every
    QUICK_POLL seconds whether one has left `state:needs-references` (the board answered it): then
    stop early, forget those jobs and return them. A job watched for its whole PARKED_WATCH is
    forgotten too: the ordinary idle poll finds it when it is answered."""
    left = seconds
    while left > 0:
        step = min(left, QUICK_POLL) if parked else left
        sleep(step)
        left -= step
        for job_id in list(parked):
            parked[job_id] -= step
            if parked[job_id] <= 0:
                del parked[job_id]
        if not parked:
            continue
        try:
            waiting = {job.id for job in ctx.board.list_jobs(("needs-references",))}
        except GHError:
            continue
        answered = set(parked) - waiting
        if answered:
            for job_id in answered:
                del parked[job_id]
            return answered
    return set()


def now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


__all__ = ["work_once", "work_loop", "rank"]
