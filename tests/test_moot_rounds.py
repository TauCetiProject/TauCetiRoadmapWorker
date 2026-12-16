"""A round whose job has nothing left to do (`LaneMoot`: its pull request was merged or closed, every review
it was filed for has been answered) is closed as `superseded`, never released to be claimed and stopped
again by every worker process; the board closes the gate rounds no worker holds whose pull request is
closed; and the closed rounds hold back nothing and come back nowhere. `LaneBlocked` still sets the job
`state:blocked`, and an ordinary `LaneError` still releases it to `state:available` as `setup-failed`."""

import dataclasses
from types import SimpleNamespace

import pytest

from tauceti_roadmap_worker import cli, claims, intake, worker
from tauceti_roadmap_worker.board import Board, new_job
from tauceti_roadmap_worker.gh import GH, GHError, GHRateLimited
from tauceti_roadmap_worker.lanes import LaneResult, lane_for
from tauceti_roadmap_worker.lanes import base as lane_base
from tauceti_roadmap_worker.lanes import fix as lane_fix
from tauceti_roadmap_worker.lanes import gate as lane_gate
from tauceti_roadmap_worker.lanes import redteam as lane_redteam

from . import test_answered_reviews as tar
from .fakes import FakeBoard, FakeClaims, FakeIssuesGH, example_config, job_issue
from .test_answered_reviews import worker as gate_worker  # noqa: F401 - the gate worker fixture
from .test_work_loop import Stop, parsed

JOB = "GATE-Foo~3"
N = tar.PR["pr"]
CLOSED_NOTE = "Pull request #905 was merged. This job has nothing left to do; closed by worker `w1`."


# --- the worker's round: the close ----------------------------------------------------------------------

class Ends:
    """A lane that stops before its agent with `outcome`, after `meanwhile` (what happens on the board while
    it runs)."""

    agent_started = False

    def __init__(self, outcome, meanwhile=None):
        self.outcome, self.meanwhile = outcome, meanwhile

    def eligible(self, job, ctx):
        return ""

    def run(self, job, ctx):
        if self.meanwhile:
            self.meanwhile()
        raise self.outcome


class Refusing(FakeIssuesGH):
    """FakeIssuesGH that refuses the writes whose method and path suffix `refuse` names, and answers those
    `limit` names with GitHub's spent rate limit."""

    def __init__(self, issues):
        super().__init__(issues)
        self.refuse: set[tuple[str, str]] = set()
        self.limit: set[tuple[str, str]] = set()

    def write(self, method, path, payload=None):
        if any(method == m and path.endswith(end) for m, end in self.limit):
            raise GHRateLimited(f"{method} {path}: API rate limit exceeded", 0.0)
        if any(method == m and path.endswith(end) for m, end in self.refuse):
            raise GHError(f"{method} {path}: HTTP 502")
        return super().write(method, path, payload)


@pytest.fixture
def round_ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("TAUCETI_PROJECT_STATE", str(tmp_path / "state"))
    cfg = example_config()
    gh = Refusing([job_issue(1, JOB, "available", inputs={"pr": N, "operator": "alice"})])
    ctx = lane_base.Context(cfg=cfg, gh=gh, board=Board(cfg, gh), claims=FakeClaims(owner="alice/w1"),
                            worker_id="w1", operator="alice", agent="codex", model="m")
    return ctx, gh


def run(ctx, lane, lines=None):
    job = ctx.board.list_jobs(("available",))[0]
    return job, worker.run_job(ctx, job, lane, claims.job_key(ctx.cfg.project.name, JOB),
                               log=(lines if lines is not None else []).append)


def test_a_moot_round_closes_its_job_as_superseded_and_counts_nothing(round_ctx):
    ctx, gh = round_ctx
    job = ctx.board.list_jobs(("available",))[0]
    lane_base.write_pending(ctx, job, {"issue": 1, "tries": 1, "error": "push refused"})
    _job, result = run(ctx, Ends(lane_base.LaneMoot("pull request #905 was merged")))
    assert (result.status, result.detail) == ("moot", "pull request #905 was merged")
    assert gh.states(1) == ["done"] and "superseded" in gh.labels(1) and gh.issues[1]["state"] == "closed"
    assert gh.comments[1][0].startswith("Claimed for") and gh.comments[1][1:] == [CLOSED_NOTE]
    assert worker.failures(ctx) == {} and ctx.claims.released == [claims.job_key(ctx.cfg.project.name, JOB)]
    assert lane_base.read_pending(ctx, job) is None       # never claimed again: its kept run goes
    assert cli.ROUND_EXIT["moot"] == 0                    # a one-shot round that closed its job did something


@pytest.mark.parametrize("outcome, status, state, note", [
    (lane_base.LaneMoot("#905: no unanswered review is left"), "moot", "done",
     "#905: no unanswered review is left. This job has nothing left to do; closed by worker `w1`."),
    (lane_base.LaneBlocked("merge order: a cycle"), "blocked", "blocked",
     "Blocked by worker `w1`: merge order: a cycle A human decides how to continue."),
    (lane_base.LaneError("#905: the checkout failed"), "setup-failed", "available",
     "Released by worker `w1`: setup-failed (LaneError: #905: the checkout failed)."),
])
def test_only_a_moot_round_closes_its_job(round_ctx, outcome, status, state, note):
    ctx, gh = round_ctx
    _job, result = run(ctx, Ends(outcome))
    assert result.status == status and gh.states(1) == [state] and gh.comments[1][1:] == [note]
    assert ("superseded" in gh.labels(1)) == (status == "moot")
    assert (gh.issues[1]["state"] == "closed") == (status == "moot")
    assert worker.failures(ctx) == {}


def test_a_job_another_worker_holds_now_is_left_as_it_is(round_ctx):
    ctx, gh = round_ctx

    def taken_over():
        gh.comments[1].append(f"Claimed for `{JOB}` by worker `w2` (`bob`, codex).")
    lines = []
    _job, result = run(ctx, Ends(lane_base.LaneMoot("pull request #905 was merged"), taken_over), lines)
    assert result.status == "moot" and gh.states(1) == ["claimed"] and gh.issues[1]["state"] == "open"
    assert not any(c.startswith("Pull request #905") for c in gh.comments[1])
    assert f"{JOB}: left as it is, not closed: its last claim is by worker `w2` (`bob`, codex)" in lines


def test_a_job_the_board_moved_on_is_left_as_it_is(round_ctx):
    ctx, gh = round_ctx

    def submitted():
        gh.issues[1]["labels"] = [x for x in gh.issues[1]["labels"] if not x["name"].startswith("state:")]
        gh.add_label(1, "state:submitted")
    lines = []
    run(ctx, Ends(lane_base.LaneMoot("pull request #905 was merged"), submitted), lines)
    assert gh.states(1) == ["submitted"] and "superseded" not in gh.labels(1)
    assert f"{JOB}: left as it is, not closed: its issue is no longer `state:claimed`" in lines


def test_a_board_that_refuses_the_close_raises_nothing_and_counts_nothing(round_ctx):
    """The state write refused: the job stays claimed, for the stale-claim release to put back. The state
    written but the close refused: done on an open issue, which the next `board sync` closes."""
    ctx, gh = round_ctx
    lines = []
    job, result = run(ctx, Ends(lane_base.LaneMoot("pull request #905 was merged"),
                                lambda: gh.refuse.add(("POST", "/issues/1/labels"))), lines)
    assert result.status == "moot" and gh.states(1) == ["claimed"] and worker.failures(ctx) == {}
    assert f"{JOB}: left as it is, not closed: the board refused a write (POST " in "\n".join(lines)

    gh.refuse.clear()
    gh.issues[1]["labels"] = [x for x in gh.issues[1]["labels"] if not x["name"].startswith("state:")]
    gh.add_label(1, "state:available")                       # released by the stale-claim release
    lines = []
    job, result = run(ctx, Ends(lane_base.LaneMoot("pull request #905 was merged"),
                                lambda: gh.refuse.add(("PATCH", "/issues/1"))), lines)
    assert result.status == "moot" and gh.states(1) == ["done"] and "superseded" in gh.labels(1)
    assert gh.issues[1]["state"] == "open" and worker.failures(ctx) == {}
    assert f"{JOB}: set done, not closed: the board refused a write (PATCH " in "\n".join(lines)


@pytest.mark.parametrize("limited, state", [(("POST", "/issues/1/comments"), "done"),
                                            (("POST", "/issues/1/labels"), "claimed")])
def test_github_s_limit_during_the_close_goes_on_and_a_written_state_forgets_the_kept_run(round_ctx, limited,
                                                                                         state):
    ctx, gh = round_ctx
    job = ctx.board.list_jobs(("available",))[0]
    lane_base.write_pending(ctx, job, {"issue": 1, "tries": 1, "error": "push refused"})
    with pytest.raises(GHRateLimited):
        run(ctx, Ends(lane_base.LaneMoot("pull request #905 was merged"), lambda: gh.limit.add(limited)))
    assert gh.states(1) == [state] and worker.failures(ctx) == {}
    assert ctx.claims.released == [claims.job_key(ctx.cfg.project.name, JOB)]
    assert (lane_base.read_pending(ctx, job) is None) == (state == "done")


def test_the_loop_never_takes_a_moot_job_again(monkeypatch):
    """Not even once the stale-claim release has put it back (a close that did not go through)."""
    seen, sleeps = [], []
    rounds = iter([LaneResult(JOB, "moot", "pull request #905 was merged"), LaneResult("", "idle", "no eligible job")])

    def work_once(base, only, job_id="", order=None, log=print, avoid=None, **kw):
        seen.append(set(avoid))
        try:
            return next(rounds)
        except StopIteration:
            raise Stop from None
    monkeypatch.setattr(worker, "work_once", work_once)
    with pytest.raises(Stop):
        worker.work_loop(SimpleNamespace(cfg=parsed(), board=FakeBoard()), None, list, log=lambda line: None,
                         sleep=sleeps.append)
    assert seen == [set(), {JOB}, {JOB}] and sleeps[0] == worker.AFTER_ROUND


def test_a_moot_job_put_back_is_skipped_by_the_process_that_found_it(round_ctx, monkeypatch):
    ctx, gh = round_ctx
    gh.issues[2] = {**job_issue(2, "GATE-Bar~1", "available", inputs={"pr": 906}), "state": "open"}
    monkeypatch.setattr(worker, "lane_for", lambda job: Ends(lane_base.LaneError("not this one")))
    result = worker.work_once(ctx, None, log=lambda line: None, avoid={JOB})
    assert result.job == "GATE-Bar~1" and gh.states(1) == ["available"]


# --- the gate lane: when its round is moot ---------------------------------------------------------------

class StateGH(tar.PullGH):
    """PullGH whose pull request reads `state` ("merged": closed with a merge time; None: the read fails)."""

    def __init__(self, state, **kw):
        super().__init__(**kw)
        self.state, self.reads = state, 0

    def api(self, path: str, paginate: bool = False):
        if path.split("?")[0] == f"repos/{tar.REPO}/pulls/{N}":
            self.reads += 1
            if self.state is None:
                raise GHError("HTTP 502")
            return {"number": N, "state": "open" if self.state == "open" else "closed",
                    "merged_at": "2026-12-07T10:00:00Z" if self.state == "merged" else None}
        return super().api(path, paginate)


@pytest.mark.parametrize("state", ["merged", "closed"])
def test_a_gate_round_whose_pull_request_is_closed_is_moot(gate_worker, monkeypatch, state):  # noqa: F811
    monkeypatch.setattr(lane_gate, "open_roadmap_prs", lambda ctx: [])
    with pytest.raises(lane_base.LaneMoot, match=f"^pull request #905 was {state}$"):
        tar.prepare(gate_worker(StateGH(state, reviews=[tar.REVIEW_A])), tar.gate_job())


@pytest.mark.parametrize("state", ["open", None])
def test_a_pull_request_only_missing_from_the_listing_does_not_close_the_round(gate_worker, monkeypatch,  # noqa: F811
                                                                              state):
    monkeypatch.setattr(lane_gate, "open_roadmap_prs", lambda ctx: [])
    gh = StateGH(state, reviews=[tar.REVIEW_A])
    with pytest.raises(lane_base.LaneError, match="^pull request #905 is not an open roadmap pull request$") as info:
        tar.prepare(gate_worker(gh), tar.gate_job())
    assert not isinstance(info.value, lane_base.LaneMoot) and gh.reads == 1


REPLY_AT = "2026-10-24T12:00:00Z"
ANSWERED = tar.answered_reply(REPLY_AT, tar.REVIEW_A)          # GATE-Foo~1's reply to the review of 10:00
KEPT = "#905: no unanswered review"                             # the message of every round that is kept


def filed(job, at: str):
    job.filed = at
    return job


def at(stamp: str, seconds: float = 0) -> float:
    return lane_gate.utc_seconds(stamp) + seconds


def clock(monkeypatch, now: float) -> None:
    monkeypatch.setattr(lane_gate.GateLane, "clock", staticmethod(lambda: now))


def outcome(ctx, job) -> lane_base.LaneError:
    with pytest.raises(lane_base.LaneError) as info:
        tar.prepare(ctx, job)
    return info.value


@pytest.mark.parametrize("when", ["2026-10-24T11:00:00Z", "2026-10-24T13:30:00+02:00"])   # (11:30 UTC)
def test_a_round_answered_since_it_was_filed_is_moot_unless_its_submission_has_started(gate_worker, when):  # noqa: F811
    gh = tar.PullGH(reviews=[tar.REVIEW_A], comments=[ANSWERED])
    ctx, job = gate_worker(gh), filed(tar.gate_job(2), when)
    with pytest.raises(lane_base.LaneMoot, match="^#905: no unanswered review is left$"):
        tar.prepare(ctx, job)
    # A kept run whose submission changed something on GitHub finishes it: its own reply may be the last one.
    lane_base.write_pending(ctx, job, {"issue": job.number, "done": ["content-push"], "tries": 1})
    ws = tar.prepare(ctx, job)
    assert ws.extra["pr"] == N and ws.extra["answered"] == {}


@pytest.mark.parametrize("reviews, comments, when", [
    ([tar.REVIEW_A], [ANSWERED], "2026-10-24T13:00:00Z"),     # answered before the round was filed
    ([tar.REVIEW_A], [ANSWERED], "2026-10-24T14:30:00+02:00"),   # (12:30 UTC)
    ([], [], "2026-10-24T13:00:00Z"),                         # a read that returns no events
    ([tar.REVIEW_A], [ANSWERED], ""),                          # a round whose filing time is not known
])
def test_a_round_nothing_happened_on_since_it_was_filed_is_kept(gate_worker, reviews, comments, when):  # noqa: F811
    kept = outcome(gate_worker(tar.PullGH(reviews=reviews, comments=comments)), filed(tar.gate_job(2), when))
    assert type(kept) is lane_base.LaneError and str(kept) == KEPT


def test_times_are_compared_as_instants():
    assert lane_gate.utc_seconds("2026-10-24T14:00:00+02:00") == lane_gate.utc_seconds("2026-10-24T12:00:00Z")
    assert lane_gate.utc_seconds("2026-10-24T12:00:00") == lane_gate.utc_seconds("2026-10-24T12:00:00Z")
    assert lane_gate.utc_seconds("") is None and lane_gate.utc_seconds("yesterday") is None


def test_a_worker_reading_the_pull_request_otherwise_closes_one_round_per_event(tmp_path, gate_worker,  # noqa: F811
                                                                                 monkeypatch):
    """The board reads the review as waiting; the worker, its configuration not reloaded yet, does not. The
    round is closed once something happened since it was filed; the round the board files after that close,
    with nothing new on the pull request, is kept, and holds back the next one."""
    monkeypatch.setattr(intake, "open_roadmap_prs", lambda ctx: [tar.PR])
    lagging = example_config()
    lagging.replies.ignore_logins = [*lagging.replies.ignore_logins, tar.REVIEWER]
    note = tar.comment(801, "2026-10-24T12:00:00Z", "Housekeeping at `abc1234`: merged main into the branch.",
                       user=tar.OWNER)
    gh = tar.PullGH(reviews=[tar.REVIEW_A], comments=[note])
    out, board = tar.sync(tmp_path, gh, [])
    [(first, _state, _preamble)] = board.created
    first.number, first.state, first.filed = 41, "claimed", "2026-10-24T11:00:00Z"        # before the note
    assert isinstance(outcome(dataclasses.replace(gate_worker(gh), cfg=lagging), first), lane_base.LaneMoot)
    first.state, first.labels, first.closed = "done", ["superseded"], True
    out, board = tar.sync(tmp_path, gh, [first])
    [(second, _state, _preamble)] = board.created
    second.number, second.state, second.filed = 42, "claimed", "2026-10-24T13:00:00Z"     # after every event
    kept = outcome(dataclasses.replace(gate_worker(gh), cfg=lagging), second)
    assert second.id == "GATE-Foo~2" and type(kept) is lane_base.LaneError and str(kept) == KEPT
    second.state = "available"                                                            # released
    out, board = tar.sync(tmp_path, gh, [first, second])
    assert board.created == [] and "#905 Foo: awaiting-author" in out


def test_a_round_whose_own_reply_is_recent_waits_for_the_worker_that_posted_it(gate_worker, monkeypatch):  # noqa: F811
    """The kept run of another worker (its `pending-push.json`, which this one does not read) may still owe
    the board submission. Past OWN_REPLY_WAIT nobody is finishing it, and the round is closed; one that left
    points to the operator submits nothing more, and is closed at once."""
    gh = tar.PullGH(reviews=[tar.REVIEW_A], comments=[ANSWERED])
    job = filed(tar.gate_job(1), "2026-10-24T11:00:00Z")
    for age, moot in ((60, False), (lane_gate.OWN_REPLY_WAIT - 60, False), (lane_gate.OWN_REPLY_WAIT + 60, True)):
        clock(monkeypatch, at(REPLY_AT, age))
        ended = outcome(gate_worker(gh), job)
        assert isinstance(ended, lane_base.LaneMoot) == moot
        assert str(ended) == ("#905: no unanswered review is left" if moot else KEPT)
    clock(monkeypatch, at(REPLY_AT, 60))
    job.inputs["operator_comments"] = ["comment-7002"]
    assert isinstance(outcome(gate_worker(gh), job), lane_base.LaneMoot)


def test_the_round_s_own_reply_is_known_whatever_the_case_of_its_login(gate_worker, monkeypatch):  # noqa: F811
    """The pool as the configuration spells it (`Bob`), the reply under the login GitHub gives (`bob`)."""
    cfg = example_config()
    cfg.roadmap.pool = [tar.OWNER, "Bob"]
    gh = tar.PullGH(reviews=[tar.REVIEW_A], comments=[dict(ANSWERED, user={"login": "bob"})])
    clock(monkeypatch, at(REPLY_AT, 60))
    kept = outcome(dataclasses.replace(gate_worker(gh), cfg=cfg), filed(tar.gate_job(1), "2026-10-24T11:00:00Z"))
    assert type(kept) is lane_base.LaneError and str(kept) == KEPT


def test_the_rounds_that_are_kept_say_the_same_on_the_job_s_issue(gate_worker, monkeypatch):  # noqa: F811
    """Nothing since the round was filed, the round's own recent reply, a review by a login this host
    answers by hand: each keeps its round on its own, and the message, which goes onto the job's issue,
    tells none of them from the others."""
    clock(monkeypatch, at(REPLY_AT, 60))
    held = example_config()
    held.worker.held_logins = [tar.REVIEWER]
    cases = {"nothing since": (example_config(), [ANSWERED], filed(tar.gate_job(2), "2026-10-24T13:00:00Z")),
             "own reply": (example_config(), [ANSWERED], filed(tar.gate_job(1), "2026-10-24T11:00:00Z")),
             # (filed before the held login's review, with no reply: only the hold keeps it)
             "held login": (held, [], filed(tar.gate_job(2), "2026-10-24T09:00:00Z"))}
    said = {}
    for name, (cfg, comments, job) in cases.items():
        ended = outcome(dataclasses.replace(gate_worker(tar.PullGH(reviews=[tar.REVIEW_A], comments=comments)),
                                            cfg=cfg), job)
        assert type(ended) is lane_base.LaneError, name
        said[name] = str(ended)
    assert said["nothing since"] == said["own reply"] == said["held login"] == KEPT
    # Without the hold, the held login's review is answered as any other.
    assert tar.prepare(gate_worker(tar.PullGH(reviews=[tar.REVIEW_A])), cases["held login"][2]).extra["pr"] == N


def test_a_review_this_host_answers_by_hand_is_no_moot_round(gate_worker):  # noqa: F811
    """`[worker] held_logins` is a host's own: a board sync without it filed the round, and would file it
    again; another host's worker answers it."""
    ctx = gate_worker(tar.PullGH(reviews=[tar.REVIEW_A]))
    cfg = example_config()
    cfg.worker.held_logins = [tar.REVIEWER]
    with pytest.raises(lane_base.LaneError, match="no unanswered review") as info:
        tar.prepare(dataclasses.replace(ctx, cfg=cfg), tar.gate_job())
    # (the message goes onto the job's issue: it says nothing of the host's holds)
    assert not isinstance(info.value, lane_base.LaneMoot) and str(info.value).endswith("no unanswered review")


class ClaimingBoard(FakeBoard):
    """FakeBoard that posts a state change's comment, as the board does (the claim a worker's close checks)."""

    def set_state(self, job, state: str, comment: str = "", expect: str = "", labels=()) -> bool:
        written = super().set_state(job, state, comment, expect, labels)
        if written and comment:
            self.comment(job.number, comment)
        return written


@pytest.mark.parametrize("comments, listed, note", [
    ([], [], CLOSED_NOTE),
    # GATE-Foo~1's reply answered the review after this round was filed
    ([ANSWERED], [tar.PR], "#905: no unanswered review is left. This job has nothing left to do; closed by worker "
                           "`w1`."),
])
def test_a_moot_gate_round_is_closed_by_its_worker(gate_worker, monkeypatch, comments, listed, note):  # noqa: F811
    monkeypatch.setattr(lane_gate, "open_roadmap_prs", lambda ctx: listed)
    monkeypatch.setattr(lane_base, "free_gb", lambda path: None)
    board = ClaimingBoard()
    gh = StateGH("merged", reviews=[tar.REVIEW_A], comments=comments)
    ctx = dataclasses.replace(gate_worker(gh), board=board, dry_run=False)
    job = filed(tar.gate_job(3), "2026-10-24T11:00:00Z")
    job.state = "available"
    result = worker.run_job(ctx, job, lane_for(job), "key", log=lambda line: None)
    assert result.status == "moot" and job.state == "done" and job.closed
    assert board.states == [(job.id, "claimed"), (job.id, "done")] and "superseded" in job.labels
    assert board.posted[-1] == (job.number, note) and worker.failures(ctx) == {}


# --- the red-team pass and its fix on a roadmap pull request: moot once it is merged ------------------------

@pytest.mark.parametrize("module, job_id", [(lane_redteam, "RT-Foo~1a"), (lane_fix, "FIX-RT-Foo~1")])
@pytest.mark.parametrize("state, moot", [("merged", True), ("closed", False), ("open", False), (None, False)])
def test_a_red_team_job_is_moot_once_its_pull_request_is_merged(monkeypatch, module, job_id, state, moot):
    monkeypatch.setattr(lane_base.Lane, "prepare", lambda self, job, ctx: SimpleNamespace(extra={}))
    monkeypatch.setattr(module, "open_roadmap_prs", lambda ctx: [])
    monkeypatch.setattr(module, "sibling_checkouts", lambda *a, **k: [])
    job = new_job(job_id, inputs={"pr": N, "operator": "alice", "reviews": ["RT-Foo~1a"]})
    ctx = SimpleNamespace(cfg=example_config(), gh=StateGH(state), state=None)
    with pytest.raises(lane_base.LaneError) as info:
        lane_for(job).prepare(job, ctx)
    assert isinstance(info.value, lane_base.LaneMoot) == moot
    assert str(info.value) == ("pull request #905 was merged" if moot
                               else "pull request #905 is not an open roadmap pull request")


# --- the board: gate rounds of closed pull requests, and what it does with a closed round --------------------

class PullsGH:
    """GitHub REST for the board's own passes: each pull request in `states` ("merged", "closed", "open";
    None: the read fails), every read counted, and the issue closes recorded."""

    def __init__(self, states: dict):
        self.states, self.reads, self.patched = states, [], []

    def api(self, path: str, paginate: bool = False):
        number = int(path.rsplit("/", 1)[1])
        self.reads.append(number)
        state = self.states[number]
        if state is None:
            raise GHError(f"GET {path}: HTTP 502")
        return {"number": number, "state": "open" if state == "open" else "closed",
                "merged_at": "2026-12-07T10:00:00Z" if state == "merged" else None}

    def write(self, method: str, path: str, payload=None):
        self.patched.append((method, path, payload))
        return {}


def gate_round(n: int, state: str, pr: int = N, name: str = "Foo", number: int = 0):
    job = new_job(f"GATE-{name}~{n}", inputs={"pr": pr, "operator": "alice"})
    job.number, job.state = number or 40 + n, state
    return job


def listing(monkeypatch, *numbers: int) -> list[int]:
    """`open_roadmap_prs` answering the pull requests `numbers`; returns the record of its calls."""
    calls = []
    monkeypatch.setattr(intake, "open_roadmap_prs",
                        lambda ctx: calls.append(1) or [{**tar.PR, "pr": n} for n in numbers])
    return calls


def test_board_sync_closes_the_untaken_gate_rounds_of_closed_pull_requests(monkeypatch):
    jobs = [gate_round(1, "needs-references"), gate_round(2, "available"), gate_round(3, "claimed"),
            gate_round(4, "submitted"), gate_round(5, "blocked"), gate_round(6, "done"),
            gate_round(1, "needs-references", 906, "Bar", 51), gate_round(1, "available", 907, "Baz", 52),
            gate_round(2, "needs-references", 908, "Baz", 53), gate_round(1, "available", 909, "Qux", 54)]
    board = FakeBoard(jobs=jobs)
    gh = PullsGH({905: "merged", 906: "open", 907: None, 908: "closed"})
    listed = listing(monkeypatch, 909)              # listed: open, never read
    ctx = SimpleNamespace(cfg=example_config(), gh=gh, board=board)
    expected = ["GATE-Foo~1: superseded (#905 was merged)", "GATE-Foo~2: superseded (#905 was merged)",
                "GATE-Baz~2: superseded (#908 was closed)"]
    assert intake.supersede_closed_pr_gates(ctx, yes=False) == [
        line.replace(")", "; dry run: not written)") for line in expected]
    assert board.states == [] and board.posted == [] and sorted(gh.reads) == [905, 906, 907, 908]
    gh.reads.clear()
    assert intake.supersede_closed_pr_gates(ctx, yes=True) == expected
    assert sorted(gh.reads) == [905, 906, 907, 908] and len(listed) == 2     # one listing, one read each a run
    assert board.states == [("GATE-Foo~1", "done"), ("GATE-Foo~2", "done"), ("GATE-Baz~2", "done")]
    merged = ("#905 was merged: nothing is left for this round to answer. This round is no longer needed; closed "
              "by the board.")
    assert board.posted == [(41, merged), (42, merged), (53, merged.replace("#905 was merged", "#908 was closed"))]
    assert board.labels == [("GATE-Foo~1", "superseded"), ("GATE-Foo~2", "superseded"), ("GATE-Baz~2", "superseded")]
    assert [j.state for j in jobs] == ["done", "done", "claimed", "submitted", "blocked", "done",
                                       "needs-references", "available", "done", "available"]
    gh.reads.clear()
    assert intake.supersede_closed_pr_gates(ctx, yes=True) == []      # closed: nothing left
    assert sorted(gh.reads) == [906, 907]


def test_the_pass_lists_nothing_without_an_untaken_round_and_closes_nothing_when_the_listing_fails(monkeypatch):
    gh = PullsGH({N: "closed"})
    listed = listing(monkeypatch)
    ctx = SimpleNamespace(cfg=example_config(), gh=gh, board=FakeBoard(jobs=[gate_round(1, "claimed")]))
    assert intake.supersede_closed_pr_gates(ctx, yes=True) == [] and listed == [] and gh.reads == []

    def fails(ctx):
        raise GHError("GET repos/o/r/pulls?state=open: HTTP 502")
    monkeypatch.setattr(intake, "open_roadmap_prs", fails)
    board = FakeBoard(jobs=[gate_round(1, "available")])
    with pytest.raises(GHError):                  # (`board sync` logs the step as skipped)
        intake.supersede_closed_pr_gates(SimpleNamespace(cfg=example_config(), gh=gh, board=board), yes=True)
    assert board.states == [] and gh.reads == []


def test_a_round_a_worker_took_meanwhile_is_left_to_it(monkeypatch):
    listing(monkeypatch)
    round1 = gate_round(1, "available")
    board = FakeBoard(jobs=[round1])
    real = board.set_state

    def claimed_meanwhile(job, state, comment="", expect="", labels=()):
        job.state = "claimed"
        return real(job, state, comment, expect, labels)
    board.set_state = claimed_meanwhile
    ctx = SimpleNamespace(cfg=example_config(), gh=PullsGH({N: "closed"}), board=board)
    assert intake.supersede_closed_pr_gates(ctx, yes=True) == []
    assert round1.state == "claimed" and board.posted == []


def test_a_closed_moot_round_holds_back_nothing_and_counts_as_a_round(tmp_path, monkeypatch):
    """A new review gets the next round, numbered after it; a review round is filed beside it."""
    monkeypatch.setattr(intake, "open_roadmap_prs", lambda ctx: [tar.PR])
    moot = tar.gate_round(2, "done")
    moot.labels, moot.closed = ["superseded"], True
    out, board = tar.sync(tmp_path, tar.PullGH(reviews=[tar.REVIEW_A]), [tar.gate_round(1, "done"), moot])
    assert "#905: GATE-Foo~3 created for @alice" in out and [j.id for j, _s, _p in board.created] == ["GATE-Foo~3"]


def test_a_superseded_round_left_open_is_closed_by_the_next_board_sync(tmp_path, monkeypatch):
    monkeypatch.setattr(intake, "open_roadmap_prs", lambda ctx: [tar.PR])
    moot = tar.gate_round(2, "done")
    moot.labels = ["superseded"]                                     # its worker's close was refused
    out, _board = tar.sync(tmp_path, tar.PullGH(), [moot])
    assert "GATE-Foo~2: closed (set done by an earlier run that could not close it)" in out and moot.closed
    out, _board = tar.sync(tmp_path, tar.PullGH(), [moot])
    assert not any("GATE-Foo~2" in line for line in out)


def test_board_resume_leaves_a_roadmap_with_a_closed_gate_round_alone():
    moot = tar.gate_round(2, "done")
    moot.labels, moot.closed = ["superseded"], True
    ctx = SimpleNamespace(cfg=example_config(), gh=None, board=FakeBoard(jobs=[moot]))
    assert intake.resume_roadmap(ctx, "Foo", [moot], yes=True) == "not resumed: it has been ported"
