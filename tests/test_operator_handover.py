"""A gate round leaves to the operator a request it may not or cannot carry out (a rename of the roadmap):
the reply says the request stays open for the pull request's author, its record never counts the comment
as answered, the pull request stays awaiting its author, no round answers the unchanged comment again, a
new comment gets its round, the author's later word settles it, and the job is blocked with what is to be
done. A round that changes nothing for a person's comment says of every point what it is, or is refused.
Without an `operator` point the reply, its record, the labels and the job are what they were."""

import dataclasses
import datetime as dt
from types import SimpleNamespace

import pytest

from tauceti_roadmap_worker import gitops, intake, replies, watch
from tauceti_roadmap_worker import worker as worker_mod
from tauceti_roadmap_worker.board import Board, new_job
from tauceti_roadmap_worker.gates import GateResult
from tauceti_roadmap_worker.gh import GHError
from tauceti_roadmap_worker.lanes import base as lane_base
from tauceti_roadmap_worker.lanes import gate as lane_gate
from tauceti_roadmap_worker.lanes import lane_for
from tauceti_roadmap_worker.lanes import prreview as lane_prreview
from tauceti_roadmap_worker.lanes.pr import events_from_api

from . import test_answered_reviews as tar
from . import test_replies as trp
from .fakes import FakeBoard, example_config, job_issue
from .test_answered_reviews import worker  # noqa: F401 - the gate worker fixture

N = tar.PR["pr"]
OWNER, REVIEWER, MATE = tar.OWNER, "reviewer-q", "pool-mate"
SHA = tar.SHA
MARKERS, HOUSE = tar.MARKERS, tar.HOUSE
GATE = GateResult("Foo", counts={"build": 0, "readme-ids-missing": 0, "depcheck": 0})
LEFT = "left open for the pull request's author"
ASK = tar.comment(7002, "2026-10-24T10:00:00Z", "Can we not change the roadmap's canonical name to `BetterFoo`? The "
                  "title at the top of the README is not what I mean.", user=REVIEWER)
WHAT = "rename the roadmap Foo to BetterFoo (its folder, its module path and its name in metadata.toml)"
WHY = "This round commits only inside the roadmap's folder, so it cannot rename the folder or the module path."
HANDED = f"## H01 ({REVIEWER}, comment-7002) — operator: {WHAT}\n{WHY}\n"
VALIDATION = ("At `abc1234`: the build succeeded with `sorry` as the only warning; every name the README gives in "
              "code font as this roadmap's own is declared in Suggested.lean; every supplier comes earlier in the "
              "merge order; every automatic check passed.")
NOT_FILED = f"#{N}: gate round not filed: comment-7002 left to the operator, open for the pull request's author"


@pytest.fixture(autouse=True)
def one_pull_request(monkeypatch):
    monkeypatch.setattr(intake, "open_roadmap_prs", lambda ctx: [tar.PR])


def round_(worker, gh, n: int, report: str):  # noqa: F811
    """Gate round n prepared on the pull request, its report written and read by the lane's report check
    (`GateLane.settling`): (job, workspace, lane, problems)."""
    job = tar.gate_job(n)
    ws = tar.prepare(worker(gh), job)
    ws.report.parent.mkdir(parents=True, exist_ok=True)
    ws.report.write_text(report, encoding="utf-8")
    lane = lane_for(job)
    return job, ws, lane, lane.settling(ws)


def deliver(worker, gh, job, ws):  # noqa: F811
    """The round's delivery as a worker makes it, after its checks passed: (result, context)."""
    ws.extra["gate"] = GATE
    ctx = dataclasses.replace(worker(gh), dry_run=False)
    return lane_for(job).deliver(job, ctx, ws), ctx


def blocked_round(n: int = 1, comments=("comment-7002",)):
    job = tar.gate_round(n, "blocked")
    if comments:
        job.inputs["operator_comments"] = list(comments)
    return job


class NotingBoard(FakeBoard):
    """FakeBoard whose state changes post their note, as the board's issues do."""

    def set_state(self, job, state: str, comment: str = "", expect: str = "", labels=()) -> bool:
        written = super().set_state(job, state, comment, expect, labels)
        if written and comment:
            self.comment(job.number, comment)
        return written


class CommentsGH:
    """GitHub REST for the board's issue comments: `threads` maps an issue number to its comments; `reads`
    counts the reads."""

    def __init__(self, threads: dict):
        self.threads, self.reads = threads, 0

    def api(self, path: str, paginate: bool = False):
        self.reads += 1
        return list(self.threads.get(int(path.split("/issues/")[1].split("/")[0]), []))


AT = dt.datetime(2026, 10, 24, 13, 0, tzinfo=dt.UTC)


# --- the rename case, end to end on fakes ------------------------------------------------------------

def test_a_rename_the_round_cannot_make_is_left_to_the_operator_and_the_job_is_blocked(worker):  # noqa: F811
    gh = tar.PullGH(comments=[ASK])
    job, ws, _lane, problems = round_(worker, gh, 1, HANDED)
    assert f"## {REVIEWER} at 2026-10-24T10:00:00Z (comment-7002)" in tar.reviews_read(ws)   # the agent can name it
    assert problems == [] and ws.extra["operator"] == [("H01", ["comment-7002"], WHAT, WHY)]
    result, ctx = deliver(worker, gh, job, ws)

    # The reply: what was asked, that this round cannot make the change, that it stays open for the author.
    body = gh.comments[-1]["body"]
    assert body == (f"Fixed in `abc1234` (reply to the review, no change made; 1 request {LEFT}):\n\n"
                    f"- **H01** ({LEFT}) — Requested: {WHAT}. This reply round cannot make that change. {WHY} The "
                    "request stays open for the pull request's author.\n\n" + VALIDATION + "\n"
                    + replies.answered_marker("GATE-Foo~1", {}, worker="w1", head=SHA,
                                              operator={"comment-7002": replies.text_version(ASK["body"])}) + "\n")
    assert "no change needed" not in body
    # Its record: the comment is the operator's, never answered; the pull request stays awaiting its author.
    assert replies.answered_by(body) == {}
    assert replies.operator_by(body) == {"comment-7002": replies.text_version(ASK["body"])}
    assert gh.labels == ["awaiting-author"]

    # The job: blocked with the pull request, the comment and what is to be done; no board submission owed.
    reason = f"#{N} comment-7002 by `{REVIEWER}`: to do: {WHAT}. Not done by the gate round: {WHY}"
    assert (result.status, result.detail) == ("blocked", reason)
    assert lane_base.read_pending(ctx, job) is None
    assert not (ws.job_dir / lane_base.PENDING_DIR).exists() and not ws.workdir.exists()   # the run is over
    assert ctx.board.specs[-1][0] == job.id
    assert ctx.board.specs[-1][1]["inputs"]["operator_comments"] == ["comment-7002"]
    assert ctx.board.specs[-1][1]["inputs"]["operator_reason"] == reason

    # The worker writes `state:blocked` with that reason, and `status` lists it under the job.
    claim = {"body": f"Claimed for `{job.id}` by worker `w1` (`{OWNER}`, codex).", "user": {"login": OWNER}}
    board = NotingBoard(comments={job.number: [claim]})
    job.state = "claimed"
    worker_mod.release(dataclasses.replace(ctx, board=board), job, result, log=lambda line: None)
    assert board.states == [(job.id, "blocked")]
    assert board.threads[job.number][-1]["body"] == f"Blocked by worker `w1`: {reason} A human decides how to continue."
    issue = {**job_issue(job.number, job.id, "blocked", inputs=job.inputs), "updated_at": "2026-10-24T12:00:00Z"}
    reads = CommentsGH(board.threads)
    text = watch.status(Board(example_config(), reads), [issue], {}, "P", at=AT)
    assert text.splitlines() == ["blocked (1)", f"  #{job.number}     GATE-Foo~1     1h  ?",
                                 f"          reason: {reason}"]
    assert reads.reads == 0                     # the reason is the job's own: no read of its issue


class FailingReplyGH(tar.PullGH):
    """PullGH on which posting a comment fails as GitHub's 5xx does, until `fixed`."""
    fixed = False

    def write(self, method: str, path: str, payload: dict | None = None):
        if method == "POST" and path.endswith("/comments") and not self.fixed:
            raise GHError(f"POST {path}: HTTP 502")
        return super().write(method, path, payload)


def test_a_round_whose_reply_failed_owes_only_the_reply_and_then_blocks(worker, monkeypatch):  # noqa: F811
    monkeypatch.setattr(lane_base.Lane, "sleep", staticmethod(lambda seconds: None))
    gh = FailingReplyGH(comments=[ASK])
    job, ws, _lane, _problems = round_(worker, gh, 1, HANDED)
    result, ctx = deliver(worker, gh, job, ws)
    assert result.status == "failed" and gh.comments == [ASK]
    # No board submission is owed by a round that leaves a point to the operator: the reply alone.
    assert lane_base.read_pending(ctx, job)["outstanding"] == ["content-comment"]
    gh.fixed = True
    result, ctx = deliver(worker, gh, job, ws)
    assert result.status == "blocked" and len(gh.comments) == 2 and lane_base.read_pending(ctx, job) is None


def test_a_kept_run_holds_its_report_to_the_comments_its_agent_read(worker):  # noqa: F811
    """A person's comment that arrives after the agent of a kept run read only the board's review does
    not hold that run's report to the backstop: the reply answers what its agent read."""
    gh = tar.PullGH(comments=[AI_REVIEW])
    job = tar.gate_job(1)
    ws = tar.prepare(worker(gh), job)
    assert ws.extra["people"] == []
    lane_base.save_pending(worker(gh), job, ws, "push refused")
    gh.comments.append(dict(ASK, created_at="2026-10-24T11:00:00Z"))
    resumed = tar.prepare(worker(gh), job)
    assert set(resumed.extra["answered"]) == {"comment-7011"} and resumed.extra["people"] == []


def test_the_comment_left_to_the_operator_gets_no_second_round_and_a_new_comment_gets_one(tmp_path, worker):  # noqa: F811
    gh = tar.PullGH(comments=[ASK])
    job, ws, _lane, _problems = round_(worker, gh, 1, HANDED)
    assert deliver(worker, gh, job, ws)[0].status == "blocked"
    # No round for the unchanged comment: the blocked round open, closed by the operator, or gone.
    closed = blocked_round()
    closed.closed = True
    for jobs in ([blocked_round()], [closed], []):
        out, board = tar.sync(tmp_path, gh, jobs)
        assert NOT_FILED in out and f"#{N} Foo: awaiting-author" in out and board.created == [], jobs
    # A blocked round that does not record its comments holds back the next round, as any blocked round does.
    out, board = tar.sync(tmp_path, gh, [blocked_round(comments=())])
    assert NOT_FILED not in out and board.created == []

    # The reviewer writes again: a new comment, and its round, the blocked one notwithstanding.
    gh.comments.append(tar.comment(7003, "2026-10-24T13:00:00Z", "Then fix the typo in Layer 2 too: `isom` for `iso`.",
                                   user=REVIEWER))
    out, board = tar.sync(tmp_path, gh, [blocked_round()])
    assert f"#{N}: GATE-Foo~2 created for @{OWNER}" in out
    gh.clock = "2026-10-24T14:00:00Z"
    satisfied = f"## H01 ({REVIEWER}) — already satisfied: README.md, Layer 2\nLayer 2 reads `iso`.\n"
    job2, ws2, _lane2, problems = round_(worker, gh, 2, satisfied)
    read = tar.reviews_read(ws2)
    assert "comment-7003" in read and "comment-7002" not in read and problems == []
    # Its reply (posted under the author's login) answers the new comment and settles nothing left to the operator.
    assert tar.finish(worker(gh), job2, ws2, satisfied).endswith("(awaiting-author)")
    new = gh.comments[-2]
    assert replies.answered_by(gh.comments[-1]["body"]) == {"comment-7003": replies.text_version(new["body"])}
    done = tar.gate_round(2, "done")
    out, board = tar.sync(tmp_path, gh, [blocked_round(), done])
    assert NOT_FILED in out and f"#{N} Foo: awaiting-author" in out and board.created == []
    assert board.states == []                   # the blocked round stays: its comment still waits

    # The author's later comment, in any words, settles it: awaiting-review, still no round, and the blocked
    # round is set done and closed.
    gh.comments.append(tar.comment(7004, "2026-10-24T15:00:00Z", "The name stays Foo: the family index uses it.",
                                   user=OWNER))
    left = blocked_round()
    out, board = tar.sync(tmp_path, gh, [left, done])
    assert f"#{N} Foo: awaiting-review" in out and NOT_FILED not in out and board.created == []
    assert gh.labels == ["awaiting-review"]
    assert board.states == [("GATE-Foo~1", "done")] and left.closed
    assert (f"GATE-Foo~1: done (nothing it left to the operator on #{N} waits for the pull request's author any more "
            "(the author's side answered, or the comment changed and gets its own round))") in out


def test_an_edit_of_the_comment_left_to_the_operator_is_a_new_version_and_gets_a_round(tmp_path, worker):  # noqa: F811
    gh = tar.PullGH(comments=[dict(ASK)])
    job, ws, _lane, _problems = round_(worker, gh, 1, HANDED)
    deliver(worker, gh, job, ws)
    gh.comments[0]["body"] += " Or `FooTheory`."
    out, _board = tar.sync(tmp_path, gh, [blocked_round()])
    assert f"#{N}: GATE-Foo~2 created for @{OWNER}" in out and NOT_FILED not in out


@pytest.mark.parametrize("state", ["available", "claimed", "submitted"])
def test_a_round_that_records_its_comments_but_is_not_blocked_still_holds_back_the_next(tmp_path, worker, state):  # noqa: F811
    """Only the blocked state lets a later comment past the round: one still claimed (its blocked state not
    written yet) or made available again by the operator is a round under way."""
    gh = tar.PullGH(comments=[ASK])
    job, ws, _lane, _problems = round_(worker, gh, 1, HANDED)
    deliver(worker, gh, job, ws)
    gh.comments.append(tar.comment(7003, "2026-10-24T13:00:00Z", "One more point on Layer 2.", user=REVIEWER))
    under_way = blocked_round()
    under_way.state = state
    out, board = tar.sync(tmp_path, gh, [under_way])
    assert board.created == [] and f"#{N} Foo: awaiting-author" in out


def test_the_status_listing_reads_the_reason_of_blocked_jobs_only():
    def reason(*bodies, gh=None):
        threads = {7: [{"body": b} for b in bodies]}
        return watch.blocked_reason(Board(example_config(), gh or CommentsGH(threads)), 7)
    assert reason("Claimed for `GATE-Foo~1` by worker `w1`.", "Blocked: the pull request moved; a human rebases it.",
                  "Released by worker `w1`: failed.") == "the pull request moved; a human rebases it."
    assert reason("Blocked: an older reason.", "Blocked: the latest reason.") == "the latest reason."
    assert reason("Parked for a human:  the review\n re-raises only R01.") == "the review re-raises only R01."
    assert reason("Released by worker `w1`: failed.") == ""
    long = reason("Blocked by worker `w1`: " + "x" * 400 + " A human decides how to continue.")
    assert len(long) == watch.REASON_LIMIT and long.endswith("x...")

    class Unreadable:
        def api(self, path, paginate=False):
            raise GHError("HTTP 502")
    assert reason("Blocked: anything.", gh=Unreadable()) == ""
    # A job no longer blocked shows no reason, whatever its issue said before; a closed issue is not read.
    earlier = CommentsGH({8: [{"body": "Blocked by worker `w1`: an earlier reason. A human decides how to continue."}]})
    for state in ("available", "claimed"):
        issue = {**job_issue(8, "GATE-Foo~2", state), "updated_at": "2026-10-24T12:00:00Z"}
        text = watch.status(Board(example_config(), earlier), [issue], {}, "P", at=AT)
        assert text.splitlines() == [f"{state} (1)", "  #8      GATE-Foo~2     1h  ?"]
    closed = {**job_issue(8, "GATE-Foo~2", "blocked"), "updated_at": "2026-10-24T12:00:00Z", "state": "closed"}
    assert watch.status(Board(example_config(), earlier), [closed], {}, "P", at=AT, include_done=True).splitlines() == [
        "blocked (1)", "  #8      GATE-Foo~2     1h  ?"]
    assert earlier.reads == 0
    # An open blocked job is read for its note; a round that keeps its reason is not, and shows a line a point.
    issue = {**job_issue(8, "GATE-Foo~2", "blocked"), "updated_at": "2026-10-24T12:00:00Z"}
    assert watch.status(Board(example_config(), earlier), [issue], {}, "P", at=AT).splitlines()[-1] == (
        "          reason: an earlier reason.")
    assert earlier.reads == 1
    second = f"#{N} comment-2: to do: "
    kept_reason = f"#{N} comment-1: to do: a | " + second + "b" * 400 + "."
    kept = {**job_issue(8, "GATE-Foo~2", "blocked", inputs={"operator_reason": kept_reason}),
            "updated_at": AT.isoformat()}
    lines = watch.status(Board(example_config(), earlier), [kept], {}, "P", at=AT).splitlines()
    assert lines[2:] == [f"          reason: #{N} comment-1: to do: a",
                         "          reason: " + second + "b" * (watch.REASON_LIMIT - len(second) - 3) + "..."]
    assert earlier.reads == 1


def test_the_gate_brief_says_how_a_request_is_settled():
    from tauceti_roadmap_worker import prompts

    from .test_prompts import all_values
    text = " ".join(prompts.render("gate", all_values()).split())
    assert ("A request by a person is settled only by doing it, by showing where the head already does it (`already "
            "satisfied: <where>`), by disputing it with a reason, or by leaving it to the operator (`operator`, "
            "below): \"it can be done\" is not an answer to \"can we do X\", and a request is never "
            "`answered`.") in text
    assert "a decision that belongs to the pull request's author (withdrawing or splitting the pull request" in text
    assert ("In a round that answers a person's comment, every section: `applied` or `applied differently` only for "
            "a change this round commits, `disputed` only with its reason on the heading line, and every other one of "
            "`answered: question`, `already satisfied: <where>` or `operator: <what>`.") in text
    assert "that heads a section in another style than `## `" in text
    assert "`answered: question` is for a question that asks for information, and the section gives it" in text
    assert ("Its section is `## H01 (<their login>, comment-123) — operator: rename the roadmap QuuxForms to "
            "QuuxModularForms (its folder, its module path and its name in metadata.toml)`") in text
    assert ("`## H01 (<reviewer's login>) — <applied | applied differently | disputed: <the reason in a few words> | "
            "answered: question | already satisfied: <where at the head> | operator: <what would have to be "
            "done>>`") in text


# --- who settles what was left to the operator ---------------------------------------------------------

def event(n: int, t: str, user: str, body: str, ref: str = "") -> replies.Event:
    return replies.Event(t, user, body, ref=ref or f"comment-{n}", version=replies.text_version(body))


Q = event(1, "2026-11-01T10:00:00Z", REVIEWER, "Please rename the roadmap to `BetterFoo`.")
HANDOVER = event(2, "2026-11-01T11:00:00Z", OWNER, f"Fixed in `abc1234` (reply to the review, no change made; "
                 f"1 request {LEFT}):\n\n- **H01** ...\n"
                 + replies.answered_marker("GATE-Foo~1", {}, operator={Q.ref: Q.version}))
LATER = "2026-11-01T12:00:00Z"


@pytest.mark.parametrize("word, settles", [
    (event(3, LATER, OWNER, "I would rather keep the name."), True),                       # the author, any words
    (event(3, LATER, OWNER, "Fixed in `def5678` (reply to the review): renamed."), True),  # a hand reply (reply form)
    (event(3, LATER, OWNER, "I would rather keep it.", ref="inline-3"), True),            # an inline comment too
    (event(3, LATER, MATE, "I would rather keep the name."), False),                      # another answerer's own words
    (event(3, LATER, MATE, "Reply to reviewer-q: the name stays.", ref="inline-3"), True),  # ... or in reply form
    (event(3, LATER, OWNER, "Fixed in `def5678` (reply to the review):\n\n- **H01** (applied) — x\n"
           + replies.answered_marker("GATE-Foo~2", {"comment-9": "v"})), False),          # a later round's reply
    (event(3, LATER, OWNER, "Folded a stray file.\n\n" + replies.carried_marker("a" * 40, "b" * 40)), False),
    (event(3, LATER, OWNER, "Pins look fine.\n\n" + replies.chore_marker("b" * 40, "accepted")), False),
    (event(3, LATER, OWNER, "Housekeeping at abc1234: rebased on main."), False),
    (event(3, LATER, OWNER, "Maintainer review: one more point on Layer 2."), False),
    (event(3, LATER, OWNER, "AI review (codex, m) of " + "b" * 40 + "\n\nVerdict: APPROVE\n"), False),
])
def test_only_a_later_word_of_the_authors_side_settles_what_was_left_to_the_operator(word, settles):
    asked, left = replies.open_feedback([Q, HANDOVER, word], {OWNER, MATE}, MARKERS, HOUSE, maintainers={OWNER},
                                        owner=OWNER)
    assert Q not in asked                                         # never answered again by a round
    assert left == ([] if settles else [Q])
    before = replies.open_feedback([Q, HANDOVER], {OWNER, MATE}, MARKERS, HOUSE, owner=OWNER)
    assert before == ([], [Q])
    want = replies.wanted_label([Q, HANDOVER, word], {OWNER, MATE}, SHA, markers=MARKERS, housekeeping=HOUSE,
                                approvers=[], maintainers={OWNER}, owner=OWNER)[0]
    assert (want == "awaiting-author") == (not settles or bool(asked))


def test_a_left_request_that_points_out_an_error_still_holds_the_acceptance_label():
    q = event(1, "2026-11-01T10:00:00Z", REVIEWER, "Request changes: the name Foo is wrong for this roadmap; "
              "please rename it.")
    handover = event(2, "2026-11-01T11:00:00Z", OWNER, "Fixed in `abc1234` (reply to the review): x\n"
                     + replies.answered_marker("GATE-Foo~1", {}, operator={q.ref: q.version}))
    cues = example_config().replies.error_cues
    found = replies.unanswered_errors([q, handover], {OWNER, MATE}, MARKERS, HOUSE, cues, owner=OWNER)
    assert [(e.ref, why) for e, why in found] == [("comment-1", "its words state an error")]
    answered = event(2, handover.t, OWNER, "Fixed in `abc1234` (reply to the review): x\n"
                     + replies.answered_marker("GATE-Foo~1", {q.ref: q.version}))
    assert replies.unanswered_errors([q, answered], {OWNER, MATE}, MARKERS, HOUSE, cues, owner=OWNER) == []


# --- the backstop: every point of a person's comment is applied, disputed, or says what it is ------------

QUESTION = tar.comment(7010, "2026-10-24T10:00:00Z", "Which theorem of the source does Check 3 rest on? And state "
                       "the hypothesis on p in `foo`.", user=REVIEWER)
AI_REVIEW = tar.comment(7011, "2026-10-24T10:00:00Z", "\U0001f916 AI review (codex, m) of " + SHA + "\n\nVerdict: "
                        "CHANGES NEEDED\n\n1. **F01** (P1) the hypothesis on p", user="ai-poster")
TYPO = tar.comment(7005, "2026-10-24T10:05:00Z", "Also a typo in Layer 2: `isom` for `iso`.", user=REVIEWER)
PLAIN = f"## H01 ({REVIEWER}) — answered\nYes, it can change: this roadmap is not on main.\n"
BACKSTOP = ("report: this round answers a person's comment, so every point it neither applies nor disputes says which "
            "it is, and {ids} not: ")
UNMOVED = "report: H01 says `{how}`, but this round's head did not move, so nothing was applied"
NO_REASON = "report: H01 disputes the point without a reason"
OTHER_WORDS = "report: H02 leaves its point to someone in other words"


def settle(worker, comments, report: str, moved: bool = False) -> list[str]:  # noqa: F811
    """The report check of round 1 answering `comments` (API dicts), its head moved or not."""
    job = tar.gate_job(1)
    ws = tar.prepare(worker(tar.PullGH(comments=comments)), job)
    ws.report.parent.mkdir(parents=True, exist_ok=True)
    ws.report.write_text(report, encoding="utf-8")
    if moved:
        ws.extra["head"] = "f" * 40        # the round committed: HEAD is no longer the head it read
    return lane_for(job).settling(ws)


def test_a_no_change_reply_to_a_persons_request_without_saying_what_it_is_is_refused(worker, monkeypatch):  # noqa: F811
    monkeypatch.setattr(lane_gate, "gate_problems", lambda *a, **k: pytest.fail("the push gate ran"))
    gh = tar.PullGH(comments=[ASK])
    job, ws, lane, problems = round_(worker, gh, 1, PLAIN)
    assert len(problems) == 1 and problems[0].startswith(BACKSTOP.format(ids="H01 does"))
    assert "`answered: question`" in problems[0]
    # The lane's check refuses it before the push gate, and nothing is posted.
    assert lane.check(job, worker(gh), ws) == problems and gh.comments == [ASK]


# Rounds answering the rename request (and a typo, or the board's review): each refused, whatever the other
# sections of the report say.
@pytest.mark.parametrize("comments, report, moved, problem", [
    ([ASK], f"## H01 ({REVIEWER}) — applied\nThe roadmap can be renamed to BetterFoo.\n", False,
     UNMOVED.format(how="applied")),
    ([ASK], f"## H01 ({REVIEWER}) — applied differently\nThe name can change; the folder lies outside this round.\n",
     False, UNMOVED.format(how="applied differently")),
    ([ASK], f"## H01 ({REVIEWER}) — disputed\n", False, NO_REASON),
    ([ASK], f"## H01 ({REVIEWER}) — disputed\n", True, NO_REASON),                     # a moved head as well
    ([ASK], f"## H01 ({REVIEWER}) — disputed\nThe name is the one the family index uses.\n", False, NO_REASON),
    # The build outcome below the last section is no reason.
    ([ASK], (f"## H01 ({REVIEWER}) — disputed\n\nBuild: `lake build` succeeded with `sorry` as the only warning.\n"
             "Gate: every check passed.\n"), False, NO_REASON),
    ([ASK], f"## H01 ({REVIEWER}) — disputed:\nNo reason after the colon.\n", False, NO_REASON),
    ([ASK], f"## H01 ({REVIEWER}) — disputed — the family index uses this name\nIts README lists it.\n", False,
     NO_REASON),
    ([ASK], f"## H01 ({REVIEWER}) — disputed (the family index uses this name)\nIts README lists it.\n", False,
     NO_REASON),
    ([ASK, TYPO], f"## H01 ({REVIEWER}) — applied\nLayer 2 now reads `iso`.\n\n" + PLAIN.replace("H01", "H02"), True,
     BACKSTOP.format(ids="H02 does")),
    ([ASK, TYPO], f"## H01 ({REVIEWER}) — disputed\n`isom` is the source's notation.\n\n"
     + PLAIN.replace("H01", "H02"), False, BACKSTOP.format(ids="H02 does")),
    ([AI_REVIEW, ASK], "## H01 (ai-poster) — applied\nThe hypothesis on p is added.\n\n" + PLAIN.replace("H01", "H02"),
     True, BACKSTOP.format(ids="H02 does")),
    ([ASK, TYPO], (f"## H01 ({REVIEWER}) — applied\nLayer 2 now reads `iso`.\n\n## H02 ({REVIEWER}, comment-7002) — "
                   "left to the operator: rename the roadmap\nThis round cannot.\n"), True, OTHER_WORDS),
    ([ASK], f"## H01 ({REVIEWER}) — answered\nYes.\n\n## H02 ({REVIEWER}) — answered\nIt can.\n", True,
     BACKSTOP.format(ids="H01, H02 do")),
    ([QUESTION], f"## H01 ({REVIEWER}) — already satisfied\n`foo` assumes it.\n", False,
     BACKSTOP.format(ids="H01 does")),
])
def test_every_point_of_a_persons_comment_is_held_to_what_the_lane_can_see(worker, comments, report, moved, problem):  # noqa: F811
    problems = settle(worker, comments, report, moved)
    assert [p for p in problems if p.startswith(problem)], problems


@pytest.mark.parametrize("comments, report, moved", [
    ([ASK], f"## H01 ({REVIEWER}) — applied differently\nThe folder is renamed in this round's commit.\n", True),
    ([ASK], f"## H01 ({REVIEWER}) — disputed: the family index uses this name\nIts README lists it.\n", False),
    ([ASK], f"## H01 ({REVIEWER}) — Disputed: the family index uses this name\n", False),
    ([ASK], f"## H01 ({REVIEWER}) — disputed: the family index uses this name\nIts README lists it.\n", True),
    ([ASK, TYPO], f"## H01 ({REVIEWER}) — already satisfied: README.md, Layer 2\nIt reads `iso`.\n\n" + HANDED.replace(
        "H01", "H02"), False),
    ([ASK], f"## H01 ({REVIEWER}) — applied differently: stated for left modules\nDone.\n", True),
    ([ASK], f"## H01 ({REVIEWER}) — applied: the operator norm bound is stated\nDone.\n", True),
    # Text after a form is the agent's own, never read for a hand-over (mathematics and authors' conventions).
    ([ASK], (f"## H01 ({REVIEWER}) — already satisfied: README.md, Layer 3, the bound for the operator norm\n"
             "It is there.\n"), False),
    ([ASK], (f"## H01 ({REVIEWER}) — already satisfied: README.md, References, the pointer to the author's paper\n"
             "It is there.\n"), False),
    ([ASK], f"## H01 ({REVIEWER}) — applied: the factors now read left to right\nDone.\n", True),
    ([ASK], f"## H01 ({REVIEWER}) — applied: stated with the author's convention\nDone.\n", True),
    ([ASK], f"## H01 ({REVIEWER}) — disputed: the source defers the proof to §4\nSo does the README.\n", False),
    # A round that answers the board's own review alone keeps its words, as before.
    ([AI_REVIEW], PLAIN, False),
    ([AI_REVIEW], "## H01 (ai-poster) — applied\nDone.\n", False),
    ([AI_REVIEW], "## H01 (ai-poster) — disputed\nThe hypothesis is in Layer 2.\n", False),
    ([AI_REVIEW], "## H01 (ai-poster) — not actionable here\nFree text.\n", False),
    ([AI_REVIEW], "## H01 (ai-poster) — answered: the general case is left to Part II\nIt says so.\n", False),
    ([AI_REVIEW], "## H01 (ai-poster) — applied differently: the case p = 2 is left for Part II\nDone.\n", False),
    ([AI_REVIEW], "## H01 (ai-poster) — disputed: the map is adjoint to the operator T, as Layer 2 says\nSee it.\n",
     False),
])
def test_what_the_lane_can_see_passes(worker, comments, report, moved):  # noqa: F811
    assert settle(worker, comments, report, moved) == []


@pytest.mark.parametrize("disposition", [
    "left to the operator: rename the roadmap", "handed over: rename the roadmap", "for the author to decide",
    "deferred to a later round", "escalated: rename the roadmap", "left open: the name", "to the maintainers",
    "handover to the board", "leaves it open", "with the maintainers", "the author's decision",
])
def test_a_point_left_to_anyone_in_other_words_is_refused_in_every_round(worker, disposition):  # noqa: F811
    report = f"## H01 (ai-poster) — applied\nDone.\n\n## H02 (ai-poster, comment-7011) — {disposition}\nNot here.\n"
    assert [p for p in settle(worker, [AI_REVIEW], report, True) if p.startswith(OTHER_WORDS)]


AFTER_FORM = "report: H01 leaves its point to someone after its form"


@pytest.mark.parametrize("disposition, moved", [
    ("disputed: left to the operator, the folder lies outside this round", False),
    ("already satisfied: left to the operator", False),
    ("answered: question, left to the operator", False),
    ("applied differently: the title is changed, the folder is left to the operator", True),
    ("disputed: deferred to the maintainers", False),
    ("applied: the rest handed over to the author", True),
    ("disputed: escalated to the operator", False),
    ("disputed: left open for the pull request's author", False),
])
def test_a_point_left_to_someone_after_its_form_is_refused_in_every_round(worker, disposition, moved):  # noqa: F811
    for comments, login in (([ASK], REVIEWER), ([AI_REVIEW], "ai-poster")):
        problems = settle(worker, comments, f"## H01 ({login}) — {disposition}\nNot here.\n", moved)
        found = [p for p in problems if p.startswith(AFTER_FORM)]
        assert found and "`## H01 (<login>, <comment>) — operator: <what would have to be done>`" in found[0], login


@pytest.mark.parametrize("disposition, moved", [
    ("disputed: the source defers the proof to §4", False),
    ("applied: the factors now read left to right", True),
    ("applied: stated with the author's convention", True),
    ("already satisfied: README.md, References, the pointer to the author's paper", False),
    ("applied differently: the case p = 2 is left for Part II", True),
    ("disputed: the map is adjoint to the operator T, as Layer 2 says", False),
    ("already satisfied: README.md, Layer 3, the bound for the operator norm", False),
    ("applied differently: left to right with the author's sign convention", True),
    ("applied: the operator norm bound is stated", True),
    ("disputed: the left adjoint is the operator the author uses", False),
])
def test_a_form_whose_words_leave_nothing_to_anyone_passes_in_every_round(worker, disposition, moved):  # noqa: F811
    for comments, login in (([ASK], REVIEWER), ([AI_REVIEW], "ai-poster")):
        assert settle(worker, comments, f"## H01 ({login}) — {disposition}\nAs Layer 2 says.\n", moved) == []


@pytest.mark.parametrize("how, text", [
    ("answered: question", "Check 3 rests on Theorem 4.2 of the source."),
    ("already satisfied: Suggested.lean, `foo`, line 4", "`foo` already assumes `[Fact p.Prime]`."),
])
def test_each_classification_is_accepted_and_replied_as_an_answer(worker, how, text):  # noqa: F811
    gh = tar.PullGH(comments=[QUESTION])
    report = f"## H01 ({REVIEWER}) — {how}\n{text}\n"
    job, ws, _lane, problems = round_(worker, gh, 1, report)
    assert problems == [] and ws.extra["operator"] == []
    assert tar.finish(worker(gh), job, ws, report).endswith("(awaiting-review)")
    body = gh.comments[-1]["body"]
    assert body.startswith(f"Fixed in `abc1234` (reply to the review, no change needed):\n\n- **H01** ({how}) — {text}")
    assert replies.answered_by(body) == {"comment-7010": replies.text_version(QUESTION["body"])}
    assert replies.operator_by(body) == {} and gh.labels == ["awaiting-review"]


NO_WHAT = "report: H01 leaves a point to the operator without saying what would have to be done"
NO_WHY = "report: H01 leaves a point to the operator without saying why this round cannot do it"
NO_REF = "report: H01 leaves a point to the operator but names none of the comments this round answers"
NOT_ITS_AUTHOR = "report: H01 names comment-7011, which ai-poster wrote, but not its author"


@pytest.mark.parametrize("comments, report, problem", [
    ([ASK], f"## H01 ({REVIEWER}, comment-7002) — operator\n{WHY}\n", NO_WHAT),
    ([ASK], f"## H01 ({REVIEWER}, comment-7002) — operator decision\n{WHY}\n", NO_WHAT),
    ([ASK], f"## H01 ({REVIEWER}, comment-7002) — operator-side change applied\n{WHY}\n", NO_WHAT),
    ([ASK], f"## H01 ({REVIEWER}, comment-7002) — operator: {WHAT}\n", NO_WHY),
    ([ASK], f"## H01 ({REVIEWER}) — operator: {WHAT}\n{WHY}\n", NO_REF),
    ([ASK], f"## H01 ({REVIEWER}, comment-1) — operator: {WHAT}\n{WHY}\n", NO_REF),      # not a comment of this round
    ([ASK], f"## H01 ({REVIEWER}) — operator: {WHAT}\n{WHY} comment-7002 asks it.\n", NO_REF),   # named below only
    ([AI_REVIEW, ASK], f"## H01 ({REVIEWER}, comment-7011) — operator: {WHAT}\n{WHY}\n", NOT_ITS_AUTHOR),
    ([AI_REVIEW, ASK], f"## H01 ({REVIEWER}, comment-7011) — operator: ask ai-poster to {WHAT}\n{WHY}\n",
     NOT_ITS_AUTHOR),
])
def test_a_point_left_to_the_operator_says_what_why_which_comment_and_whose(worker, comments, report, problem):  # noqa: F811
    _job, _ws, _lane, problems = round_(worker, tar.PullGH(comments=comments), 1, report)
    assert [p for p in problems if p.startswith(problem)], problems


def test_the_author_is_the_login_named_whole_in_any_case_for_every_record_named(worker):  # noqa: F811
    assert settle(worker, [ASK], HANDED.replace(f"({REVIEWER},", "(Reviewer-Q,")) == []
    wrong = f"report: H01 names comment-7002, which {REVIEWER} wrote, but not its author"
    assert [p for p in settle(worker, [ASK], HANDED.replace(f"({REVIEWER},", f"({REVIEWER}q,")) if p.startswith(wrong)]
    both = HANDED.replace("comment-7002)", "comment-7002, comment-7011)")
    assert [p for p in settle(worker, [AI_REVIEW, ASK], both) if p.startswith(NOT_ITS_AUTHOR)]


HIDDEN = "report: this line reads as a section heading but is not one of the report's `## ` headings: "


@pytest.mark.parametrize("line", [
    # another heading style
    "**H02 — answered.** Yes, it can change: this roadmap is not on main.",
    "1. **H02 — answered.** Yes, it can change.", "- **H02 — answered.** Yes, it can change.",
    "- **H02 — left to the operator: rename.**", "**2 — answered.** Yes, it can change.",
    # near variants of a `## ` heading
    "**H02** — answered", f"### H02 ({REVIEWER}) — answered", "H02 — answered", "  - **H02 — answered.**",
    f"## H02 ({REVIEWER}) - answered", f"## H02 ({REVIEWER}) – answered", f"## H02 ({REVIEWER}): answered",
    f"### H02 ({REVIEWER}) — disputed: it can change", "H02 — already satisfied: README.md, the title",
    "**H02 — operator: rename the roadmap.** Not here.",
    # an explanation line the pattern cannot tell from a heading: refused, quoted, to be reworded
    "- F02: applied to the Tate module, the operator T acts by the trace.",
])
def test_a_line_that_reads_as_a_heading_is_refused_and_quoted(worker, line):  # noqa: F811
    report = f"## H01 ({REVIEWER}) — applied\nLayer 2 reads `iso`.\n\n{line}\n"
    assert [p for p in settle(worker, [ASK, TYPO], report, True) if p == HIDDEN + f"`{line.strip()}`. Head that "
            "section `## <id> (<login>) — <disposition>`, or, if the line belongs to an explanation, reword it so "
            "that it does not open with a section id followed by a dash or a colon and a disposition"], line
    # In a round of the board's review alone too: the check reads `## ` headings only.
    assert [p for p in settle(worker, [AI_REVIEW], report.replace(REVIEWER, "ai-poster")) if p.startswith(HIDDEN)]


@pytest.mark.parametrize("line", [
    "- **F01 — the hypothesis on p.** Added to `foo`.", "**2 — the second case.** It holds for p = 2.",
    "**L2 — norm bound.** The bound is stated.", "1. **H1 — the first cohomology vanishes.** By Hilbert 90.",
    "**0 errors — build succeeded**, the gate passed.", "H01 is the cohomology group, and the map is applied to it.",
    "- **H02** see below", "1. **Note.** Layer 2 reads `iso`.", "**Build — succeeded.**",
    "1. Layer 2 — applied the corrected bound.", "2-adic valuations: answered by the second Check.",
    "  H01 : applied_lemma x", "- **H01** (applied) — The hypothesis is added.",
])
def test_an_explanation_line_that_does_not_read_as_a_heading_passes(worker, line):  # noqa: F811
    report = f"## H01 ({REVIEWER}) — applied\nLayer 2 reads `iso`.\n{line}\n"
    assert settle(worker, [ASK, TYPO], report, True) == []
    assert settle(worker, [AI_REVIEW], report.replace(REVIEWER, "ai-poster")) == []


def test_the_rest_of_a_report_is_checked_after_a_line_that_reads_as_a_heading(worker):  # noqa: F811
    report = f"## H01 ({REVIEWER}) — answered\nYes, it can change.\n\n**H02 — answered.** Yes.\n"
    problems = settle(worker, [ASK], report)
    assert [p for p in problems if p.startswith(HIDDEN)] and [p for p in problems if p.startswith(BACKSTOP.format(
        ids="H01 does"))]


def test_a_persons_round_needs_its_sections_headed(worker):  # noqa: F811
    """A report in another style alone has no `## ` section to check; in a round of the board's reviews alone it
    passes when its lines do not read as headings with a form, as on the base."""
    other = "**H01 — fixed.** It can change.\n"
    unheaded = ("report: no section is headed `## H01 (<login>) — <disposition>`: in a round that answers a person's "
                "comment every section is")
    assert settle(worker, [ASK], other) == [unheaded]
    assert settle(worker, [AI_REVIEW], other) == []


def test_a_comment_whose_author_is_not_known_is_not_held_to_a_login():
    report = f"## H01 (someone, comment-7002) — operator: {WHAT}\n{WHY}\n"
    assert replies.settling_problems(report, {"comment-7002": "v"}, True, False, {}) == []
    assert replies.settling_problems(report, {"comment-7002": "v"}, True, False, {"comment-7002": REVIEWER})


def test_a_review_repair_may_not_leave_a_point_to_the_operator(tmp_path, monkeypatch):
    monkeypatch.setattr(gitops, "git", lambda *a, **k: "")
    job = new_job("PRREVIEW-Foo~1", inputs={"pr": N, "head": SHA, "owner": OWNER, "name": "Foo"})
    ctx, ws = SimpleNamespace(cfg=example_config()), SimpleNamespace(workdir=tmp_path, extra={})
    report = tmp_path / "repair-report.md"
    report.write_text(HANDED, encoding="utf-8")
    refused = ("report: H01 is left to the operator, which only a gate round does: settle it as the brief says "
               "(applied, applied differently, disputed)")
    assert lane_for(job).repair_answer_problems(job, ctx, ws, "", report) == [refused]
    report.write_text(f"## H01 ({REVIEWER}) — applied\nDone.\n", encoding="utf-8")
    assert lane_for(job).repair_answer_problems(job, ctx, ws, "", report) == []
    # Under `defer_outside` the refusal and the brief name the repair's own form for such a point.
    ctx.cfg.prreview.defer_outside = True
    report.write_text(HANDED, encoding="utf-8")
    assert lane_for(job).repair_answer_problems(job, ctx, ws, "", report) == [
        refused.replace("disputed)", "disputed, `outside this folder: <where>`)")]
    assert "`outside this folder: <where>` (above)" in lane_prreview.no_operator_brief(True)
    assert "disputed, with where the change belongs" in lane_prreview.no_operator_brief(False)
    assert all("it leaves no point to the operator" in lane_prreview.no_operator_brief(x) for x in (True, False))


# --- several points, a moved head, an inline comment ---------------------------------------------------

MOVE = tar.comment(7006, "2026-10-24T10:10:00Z", "This belongs under the Geometry family: please move it there.",
                   user="other-rev")
OLD = "f" * 40


class MovedGH(tar.PullGH):
    """PullGH whose pull request reports the pushed head, for a round that commits."""

    def api(self, path: str, paginate: bool = False):
        found = super().api(path, paginate)
        if path.split("?")[0].endswith(f"/pulls/{N}"):
            found = {**found, "head": {"sha": SHA}, "state": "open"}
        return found


def test_a_round_that_commits_repairs_and_leaves_two_requests(worker, monkeypatch):  # noqa: F811
    pushed = []
    monkeypatch.setattr(gitops, "push", lambda wt, fork, branch, dry_run=False, expected=None:
                        pushed.append((fork, branch, expected)))
    gh = MovedGH(comments=[ASK, TYPO, MOVE])
    why2 = "This round commits only inside the roadmap's folder, so it cannot move it."
    report = (HANDED.rstrip("\n") + " comment-7005 is repaired below.\n"      # a record named below the heading
              + f"\n## H02 ({REVIEWER}) — applied\nLayer 2 now reads `iso`.\n\n"
              "## H03 (other-rev, comment-7006) — operator: move the roadmap under the Geometry family index\n"
              f"{why2}\n")
    job = tar.gate_job(1)
    ws = tar.prepare(worker(gh), job)
    ws.extra.update(head=OLD, head_repo="fork-owner/TauCetiRoadmap")      # the round committed on the head it read
    ws.report.parent.mkdir(parents=True, exist_ok=True)
    ws.report.write_text(report, encoding="utf-8")
    assert lane_for(job).settling(ws) == []
    result, _ctx = deliver(worker, gh, job, ws)
    assert pushed == [("fork-owner/TauCetiRoadmap", "roadmap/foo", OLD)]
    body = gh.comments[-1]["body"]
    assert body.startswith(f"Fixed in `abc1234` (reply to the review; 2 requests {LEFT}):\n\n")
    assert "- **H02** (applied) — Layer 2 now reads `iso`." in body
    # The comment repaired is answered; the two whose requests stay open are the operator's.
    assert replies.answered_by(body) == {"comment-7005": replies.text_version(TYPO["body"])}
    assert set(replies.operator_by(body)) == {"comment-7002", "comment-7006"}
    assert gh.labels == ["awaiting-author"]
    assert result.status == "blocked" and result.detail == (
        f"#{N} comment-7002 by `{REVIEWER}`: to do: {WHAT}. Not done by the gate round: {WHY[:-1]} | "
        f"#{N} comment-7006 by `other-rev`: to do: move the roadmap under the Geometry family index. Not done by the "
        f"gate round: {why2}")


def test_an_inline_comment_can_be_left_to_the_operator(worker):  # noqa: F811
    review = tar.review(7020, "2026-10-24T10:00:00Z", "", user=REVIEWER)
    line = tar.inline(7021, 7020, "2026-10-24T10:00:00Z", "Rename the roadmap to `BetterFoo` here.", user=REVIEWER)
    gh = tar.PullGH(reviews=[review], inline=[line])
    report = f"## H01 ({REVIEWER}, inline-7021) — operator: {WHAT}\n{WHY}\n"
    job, ws, _lane, problems = round_(worker, gh, 1, report)
    read = tar.reviews_read(ws)
    assert f"## {REVIEWER} at 2026-10-24T10:00:00Z (review-7020)" in read
    assert f"## {REVIEWER} at 2026-10-24T10:00:00Z (inline-7021)" in read
    assert problems == [] and ws.extra["operator"][0][1] == ["inline-7021"]
    assert deliver(worker, gh, job, ws)[0].status == "blocked"
    body = gh.comments[-1]["body"]
    assert set(replies.answered_by(body)) == {"review-7020"} and set(replies.operator_by(body)) == {"inline-7021"}
    assert gh.labels == ["awaiting-author"]


def test_an_inline_request_left_to_the_operator_is_not_read_again_with_its_edited_review(tmp_path, worker):  # noqa: F811
    review = tar.review(7020, "2026-10-24T10:00:00Z", "Changes needed: see the inline comments.", user=REVIEWER)
    line = tar.inline(7021, 7020, "2026-10-24T10:00:00Z", "Rename the roadmap to `BetterFoo` here.", user=REVIEWER)
    gh = tar.PullGH(reviews=[review], inline=[line])
    job, ws, _lane, problems = round_(worker, gh, 1, f"## H01 ({REVIEWER}, inline-7021) — operator: {WHAT}\n{WHY}\n")
    assert problems == [] and deliver(worker, gh, job, ws)[0].status == "blocked"
    # The reviewer edits the review: a new version, and a round for it, which does not read the inline request
    # again and so cannot record it as answered.
    review["body"] += " Also: Layer 2 says `isom` for `iso`."
    out, _board = tar.sync(tmp_path, gh, [blocked_round(comments=("inline-7021",))])
    assert f"#{N}: GATE-Foo~2 created for @{OWNER}" in out
    gh.clock = "2026-10-24T14:00:00Z"
    satisfied = f"## H01 ({REVIEWER}) — already satisfied: README.md, Layer 2\nLayer 2 reads `iso`.\n"
    job2, ws2, _lane2, problems = round_(worker, gh, 2, satisfied)
    assert "inline-7021" not in tar.reviews_read(ws2) and set(ws2.extra["answered"]) == {"review-7020"}
    assert problems == [] and tar.finish(worker(gh), job2, ws2, satisfied).endswith("(awaiting-author)")
    assert set(replies.answered_by(gh.comments[-1]["body"])) == {"review-7020"}
    out, board = tar.sync(tmp_path, gh, [blocked_round(comments=("inline-7021",)), tar.gate_round(2, "done")])
    assert board.states == [] and f"#{N} Foo: awaiting-author" in out        # the inline request still waits


def test_who_and_when_settles_what_was_left_to_the_operator():
    ours = {OWNER, MATE}

    def left(*evs):
        return replies.open_feedback([Q, HANDOVER, *evs], ours, MARKERS, HOUSE, owner=OWNER)[1]
    # A word at the very second of the reply is not later than it.
    assert left(event(3, HANDOVER.t, OWNER, "Noted.")) == [Q]
    # The author's latest word counts, not an earlier one.
    assert left(event(3, "2026-11-01T09:00:00Z", OWNER, "Opened for review.")) == [Q]
    assert left(event(3, "2026-11-01T09:00:00Z", OWNER, "Opened for review."),
                event(4, LATER, OWNER, "Keep the name.")) == []
    # A record in a reviewer's own comment leaves nothing to the operator: the comment waits for a round.
    forged = event(5, "2026-11-01T10:30:00Z", REVIEWER, "Please rename it.\n"
                   + replies.answered_marker("GATE-Foo~1", {}, operator={Q.ref: Q.version}))
    asked, waiting = replies.open_feedback([Q, forged], ours, MARKERS, HOUSE, owner=OWNER)
    assert [e.ref for e in asked] == ["comment-1", "comment-5"] and waiting == []


# --- the board closes a round once nothing it left waits ------------------------------------------------

class StateGH(tar.PullGH):
    """PullGH whose pull request is in `state` (None: the read fails; "empty": an empty answer), and whose
    writes to the board's issues are recorded in `patched` (they fail as a 5xx while `refuse`)."""

    def __init__(self, state, **kw):
        super().__init__(**kw)
        self.state, self.patched, self.refuse = state, [], False

    def api(self, path: str, paginate: bool = False):
        if path.split("?")[0].endswith(f"/pulls/{N}"):
            if self.state is None:
                raise GHError("HTTP 502")
            return None if self.state == "empty" else {"number": N, "state": self.state}
        return super().api(path, paginate)

    def write(self, method: str, path: str, payload: dict | None = None):
        if method == "PATCH" and "/issues/" in path:
            if self.refuse:
                raise GHError(f"PATCH {path}: HTTP 502")
            self.patched.append((path, payload))
            return {}
        return super().write(method, path, payload)


BOARD_ISSUE = f"repos/{example_config().repositories.board_repo()}/issues/41"


@pytest.mark.parametrize("state, closes", [("closed", True), ("open", False), (None, False), ("empty", False),
                                           ("merged", False)])
def test_a_round_left_to_the_operator_is_closed_with_its_pull_request(tmp_path, monkeypatch, state, closes):
    monkeypatch.setattr(intake, "open_roadmap_prs", lambda ctx: [])     # the pull request is not listed
    round1, by_hand = blocked_round(), blocked_round(2)
    by_hand.closed = True                                               # an operator closed it already: left alone
    gh = StateGH(state, comments=[ASK])
    out, board = tar.sync(tmp_path, gh, [round1, by_hand])
    assert board.states == ([("GATE-Foo~1", "done")] if closes else []) and round1.closed == closes
    assert gh.patched == ([(BOARD_ISSUE, {"state": "closed"})] if closes else [])
    assert (f"GATE-Foo~1: done (#{N} is closed)" in out) == closes


def test_a_round_set_done_whose_issue_could_not_be_closed_is_closed_by_the_next_run(tmp_path, monkeypatch):
    monkeypatch.setattr(intake, "open_roadmap_prs", lambda ctx: [])
    gh = StateGH("closed", comments=[ASK])
    gh.refuse = True
    round1 = blocked_round()
    out, board = tar.sync(tmp_path, gh, [round1])
    assert board.states == [("GATE-Foo~1", "done")] and not round1.closed and gh.patched == []
    assert (f"GATE-Foo~1: set done, not closed (#{N} is closed; the close failed: PATCH {BOARD_ISSUE}: HTTP 502)"
            in out)
    out, board = tar.sync(tmp_path, gh, [round1])                        # the close fails again
    assert f"GATE-Foo~1: done, still not closed (the close failed: PATCH {BOARD_ISSUE}: HTTP 502)" in out
    assert not any("closed (set done by an earlier run" in line for line in out) and not round1.closed
    gh.refuse = False
    other = tar.gate_round(3, "done")                                    # done and open, nothing left to the operator
    out, board = tar.sync(tmp_path, gh, [round1, other])                 # done, its issue open: closed now
    assert board.states == [] and round1.closed and gh.patched == [(BOARD_ISSUE, {"state": "closed"})]
    assert "GATE-Foo~1: closed (set done by an earlier run that could not close it)" in out
    out, board = tar.sync(tmp_path, gh, [round1])                        # closed: nothing more
    assert gh.patched == [(BOARD_ISSUE, {"state": "closed"})] and not any("GATE-Foo~1" in line for line in out)


class LiveBoard(FakeBoard):
    """FakeBoard whose jobs may have moved on since the run listed them (`live`: job id -> state now)."""

    def __init__(self, live: dict, **kw):
        super().__init__(**kw)
        self.live = live

    def set_state(self, job, state: str, comment: str = "", expect: str = "", labels=()) -> bool:
        if expect and self.live.get(job.id, job.state) != expect:
            return False
        return super().set_state(job, state, comment, "", labels)


def test_a_round_no_longer_blocked_when_it_is_written_is_left_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(intake, "open_roadmap_prs", lambda ctx: [])
    gh = StateGH("closed", comments=[ASK])
    board = LiveBoard({"GATE-Foo~1": "available"}, jobs=[blocked_round()])     # an operator made it available
    out = intake.sync_pull_requests(SimpleNamespace(cfg=example_config(), gh=gh, board=board, state=tmp_path))
    assert board.states == [] and gh.patched == [] and not any("GATE-Foo~1" in line for line in out)


def test_a_round_that_left_two_comments_stays_while_one_of_them_waits(tmp_path, worker):  # noqa: F811
    gh = tar.PullGH(comments=[dict(ASK), dict(MOVE)])
    handed2 = "## H02 (other-rev, comment-7006) — operator: move the roadmap\nNot in this folder.\n"
    job, ws, _lane, problems = round_(worker, gh, 1, HANDED + "\n" + handed2)
    assert problems == [] and deliver(worker, gh, job, ws)[0].status == "blocked"
    both = blocked_round(comments=("comment-7002", "comment-7006"))
    gh.comments[1]["body"] += " Or under Algebra."                        # one of them changes: a new round
    out, board = tar.sync(tmp_path, gh, [both])
    assert board.states == [] and f"#{N}: GATE-Foo~2 created for @{OWNER}" in out


def test_one_word_of_the_author_settles_every_round_left_on_the_pull_request(tmp_path, worker):  # noqa: F811
    gh = tar.PullGH(comments=[ASK, MOVE])
    handed2 = "## H01 (other-rev, comment-7006) — operator: move the roadmap\nNot in this folder.\n"
    for n, report, comments in ((1, HANDED, ["comment-7002"]), (2, handed2, ["comment-7006"])):
        job, ws, _lane, problems = round_(worker, gh, n, report)
        ws.extra["answered"] = {r: v for r, v in ws.extra["answered"].items() if r in comments}
        assert problems == [] and deliver(worker, gh, job, ws)[0].status == "blocked"
    rounds = [blocked_round(1), blocked_round(2, comments=("comment-7006",))]
    out, board = tar.sync(tmp_path, gh, rounds)
    assert board.states == [] and f"#{N} Foo: awaiting-author" in out
    gh.comments.append(tar.comment(7007, "2026-10-24T15:00:00Z", "Both stay as they are.", user=OWNER))
    out, board = tar.sync(tmp_path, gh, rounds)
    assert board.states == [("GATE-Foo~1", "done"), ("GATE-Foo~2", "done")] and f"#{N} Foo: awaiting-review" in out


# --- without an `operator` point, everything is as before ------------------------------------------------
# The values below were produced by the worker before the `operator` point existed, over the existing
# reply fixtures (`test_replies.REPORT`, `test_answered_reviews.REVIEW_A`, an AI review answered without
# a change); they must not move by a byte.

BEFORE_BULLETS = ("- **R01** (applied) — The hypothesis `[IsNoetherianRing A]` is added to `foo_bar`. See the source.\n"
                  "- **R02** (disputed) — The locator is right: Thm 3.2 on p. 41 states it.\n")
BEFORE = {
    "person-applied": ([tar.REVIEW_A], [], f"## H01 ({REVIEWER}) — applied\nThe hypothesis on p is added to `foo`.\n",
                       "- **H01** (applied) — The hypothesis on p is added to `foo`.",
                       '{"review-71": "714e34cf04dd"}'),
    "person-disputed": ([tar.REVIEW_A], [],
                        f"## H01 ({REVIEWER}) — disputed\nThe hypothesis is already in `foo`, line 3.\n",
                        "- **H01** (disputed) — The hypothesis is already in `foo`, line 3.",
                        '{"review-71": "714e34cf04dd"}'),
    "ai-answered": ([], [tar.comment(950, "2026-10-28T10:00:00Z", "\U0001f916 AI review (codex, m) of " + SHA
                                     + "\n\nVerdict: CHANGES NEEDED\n\n1. **F01** (P1) the hypothesis on p",
                                     user="ai-poster")],
                    "## F01 (P1) — answered\nThe hypothesis is stated in Layer 2.\n",
                    "- **F01** (answered) — The hypothesis is stated in Layer 2.", '{"comment-950": "a8a37d56c9bc"}'),
}


def test_without_an_operator_point_the_reply_its_record_the_labels_and_the_job_are_as_before(tmp_path, worker):  # noqa: F811
    for intro in ("reply to the review", "reply to the review, no change needed"):
        assert replies.build_reply("abc1234", trp.REPORT, VALIDATION, intro, trp.MARKERS) == (
            f"Fixed in `abc1234` ({intro}):\n\n" + BEFORE_BULLETS + "\n" + VALIDATION + "\n")
        styles = "1. **R03 — applied.** Done.\n\n- **S01 — applied differently.** Reason.\n"
        assert replies.build_reply("abc1234", styles, VALIDATION, intro, trp.MARKERS) == (
            f"Fixed in `abc1234` ({intro}):\n\n- **R03** (applied) — Done.\n\n" + VALIDATION + "\n")
    assert replies.answered_marker("GATE-Foo~1", {"review-71": "v1"}) == (
        '<!-- tauceti-roadmap-answered {"answered": {"review-71": "v1"}, "job": "GATE-Foo~1"} -->')
    assert replies.answered_marker("GATE-Foo~1", {"review-71": "v1", "comment-9": "v2"}, worker="w1", head="a" * 40,
                                   text=True, operator={}) == (
        '<!-- tauceti-roadmap-answered {"answered": {"comment-9": "v2", "review-71": "v1"}, "head": '
        '"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", "job": "GATE-Foo~1", "text": true, "worker": "w1"} -->')
    for key, (reviews, comments, report, bullet, answered) in BEFORE.items():
        gh = tar.PullGH(reviews=reviews, comments=comments)
        job, ws, lane, problems = round_(worker, gh, 1, report)
        if key == "person-applied":
            # `applied` on a person's comment holds for a round that committed: refused on the head the round read,
            # passed on a moved one. `finish` makes the reply below of the report either way.
            assert [p[:len(UNMOVED.format(how="applied"))] for p in problems] == [UNMOVED.format(how="applied")]
            ws.extra["head"] = "f" * 40
            problems = lane.settling(ws)
            ws.extra["head"] = SHA
        if key == "person-disputed":
            # A dispute of a person's comment carries its reason on the heading line.
            assert [p[:len(NO_REASON)] for p in problems] == [NO_REASON]
            ws.report.write_text(report.replace("— disputed", "— disputed: `foo` has it"), encoding="utf-8")
            problems = lane.settling(ws)
        assert problems == [] and ws.extra["operator"] == [], key
        ctx = worker(gh)
        assert tar.finish(ctx, job, ws, report) == f"answered the review on #{N} at abc1234 (awaiting-review)", key
        assert gh.comments[-1]["body"] == (
            "Fixed in `abc1234` (reply to the review, no change needed):\n\n" + bullet + "\n\n" + VALIDATION + "\n"
            + '<!-- tauceti-roadmap-answered {"answered": ' + answered
            + ', "head": "abc1234000000000000000000000000000000000", "job": "GATE-Foo~1", "worker": "w1"} -->\n'), key
        assert gh.labels == ["awaiting-review"], key
        # The job goes on to its board submission, as before: every effect after the reply still owed.
        pending = lane_base.read_pending(ctx, job)
        assert (pending["done"], pending["outstanding"]) == (["content-comment"], ["push", "pull-request", "submitted"])
        out, board = tar.sync(tmp_path, gh, [])
        assert out == [f"#{N} Foo: awaiting-review", "pull requests read: 0 by GraphQL in 0 queries, 1 by REST"], key
        assert board.created == [], key
        lane_base.clear_pending(ctx, job)
    # And on the existing timelines the label and the gate rounds read as before (`test_answered_reviews`).
    evs = events_from_api([tar.REVIEW_A], [])
    assert replies.open_feedback(evs, {OWNER}, MARKERS, HOUSE) == (replies.unanswered(evs, {OWNER}, MARKERS, HOUSE), [])
