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
    """GitHub REST for the board's issue comments: `threads` maps an issue number to its comments."""

    def __init__(self, threads: dict):
        self.threads = threads

    def api(self, path: str, paginate: bool = False):
        return list(self.threads.get(int(path.split("/issues/")[1].split("/")[0]), []))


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
    assert ctx.board.specs[-1][0] == job.id
    assert ctx.board.specs[-1][1]["inputs"]["operator_comments"] == ["comment-7002"]

    # The worker writes `state:blocked` with that reason, and `status` lists it under the job.
    claim = {"body": f"Claimed for `{job.id}` by worker `w1` (`{OWNER}`, codex).", "user": {"login": OWNER}}
    board = NotingBoard(comments={job.number: [claim]})
    job.state = "claimed"
    worker_mod.release(dataclasses.replace(ctx, board=board), job, result, log=lambda line: None)
    assert board.states == [(job.id, "blocked")]
    assert board.threads[job.number][-1]["body"] == f"Blocked by worker `w1`: {reason} A human decides how to continue."
    issue = {**job_issue(job.number, job.id, "blocked", inputs=job.inputs), "updated_at": "2026-10-24T12:00:00Z"}
    text = watch.status(Board(example_config(), CommentsGH(board.threads)), [issue], {}, "P",
                        at=dt.datetime(2026, 10, 24, 13, 0, tzinfo=dt.UTC))
    assert text.splitlines() == ["blocked (1)", f"  #{job.number}     GATE-Foo~1     1h  ?",
                                 f"          reason: {reason}"]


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
    job2, ws2, _lane2, problems = round_(worker, gh, 2, f"## H01 ({REVIEWER}) — applied\nLayer 2 now reads `iso`.\n")
    read = tar.reviews_read(ws2)
    assert "comment-7003" in read and "comment-7002" not in read and problems == []
    # Its reply (posted under the author's login) answers the new comment and settles nothing left to the operator.
    assert tar.finish(worker(gh), job2, ws2, f"## H01 ({REVIEWER}) — applied\nLayer 2 now reads `iso`.\n").endswith(
        "(awaiting-author)")
    new = gh.comments[-2]
    assert replies.answered_by(gh.comments[-1]["body"]) == {"comment-7003": replies.text_version(new["body"])}
    done = tar.gate_round(2, "done")
    out, board = tar.sync(tmp_path, gh, [blocked_round(), done])
    assert NOT_FILED in out and f"#{N} Foo: awaiting-author" in out and board.created == []

    # The author's later comment, in any words, settles it: awaiting-review, and still no round.
    gh.comments.append(tar.comment(7004, "2026-10-24T15:00:00Z", "The name stays Foo: the family index uses it.",
                                   user=OWNER))
    out, board = tar.sync(tmp_path, gh, [blocked_round(), done])
    assert f"#{N} Foo: awaiting-review" in out and NOT_FILED not in out and board.created == []
    assert gh.labels == ["awaiting-review"]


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
    assert reason("Parked for a human:  the review\n re-raises only R01.") == "the review re-raises only R01."
    assert reason("Released by worker `w1`: failed.") == ""
    long = reason("Blocked by worker `w1`: " + "x" * 400 + " A human decides how to continue.")
    assert len(long) == watch.REASON_LIMIT and long.endswith("x...")

    class Unreadable:
        def api(self, path, paginate=False):
            raise GHError("HTTP 502")
    assert reason("Blocked: anything.", gh=Unreadable()) == ""
    # A job no longer blocked shows no reason, whatever its issue said before.
    issue = {**job_issue(8, "GATE-Foo~2", "available"), "updated_at": "2026-10-24T12:00:00Z"}
    earlier = CommentsGH({8: [{"body": "Blocked by worker `w1`: an earlier reason. A human decides how to continue."}]})
    text = watch.status(Board(example_config(), earlier), [issue], {}, "P",
                        at=dt.datetime(2026, 10, 24, 13, 0, tzinfo=dt.UTC))
    assert text.splitlines() == ["available (1)", "  #8      GATE-Foo~2     1h  ?"]


def test_the_gate_brief_says_how_a_request_is_settled():
    from tauceti_roadmap_worker import prompts

    from .test_prompts import all_values
    text = " ".join(prompts.render("gate", all_values()).split())
    assert ("A request by a person is settled only by doing it, by disputing it with a reason, or by leaving it to "
            "the operator (`operator`, below): \"it can be done\" is not an answer to \"can we do X\", and a request "
            "is never `answered`.") in text
    assert "`answered: question` is for a question that asks for information, and the section gives it" in text
    assert ("Its section is `## H01 (<their login>, comment-123) — operator: rename the roadmap QuuxForms to "
            "QuuxModularForms (its folder, its module path and its name in metadata.toml)`") in text
    assert ("`## H01 (<reviewer's login>) — <applied | applied differently | disputed | answered: question | already "
            "satisfied: <where at the head> | operator: <what would have to be done>>`") in text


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
    (event(3, LATER, OWNER, "I would rather keep it.", ref="inline-3"), False),           # an inline comment
    (event(3, LATER, MATE, "I would rather keep the name."), False),                      # another answerer's own words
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


# --- the backstop: a reply that changes nothing for a person's comment says what each point is ----------

QUESTION = tar.comment(7010, "2026-10-24T10:00:00Z", "Which theorem of the source does Check 3 rest on? And state "
                       "the hypothesis on p in `foo`.", user=REVIEWER)
AI_REVIEW = tar.comment(7011, "2026-10-24T10:00:00Z", "\U0001f916 AI review (codex, m) of " + SHA + "\n\nVerdict: "
                        "CHANGES NEEDED\n\n1. **F01** (P1) the hypothesis on p", user="ai-poster")
PLAIN = f"## H01 ({REVIEWER}) — answered\nYes, it can change: this roadmap is not on main.\n"
BACKSTOP = ("report: this round changes nothing and applies or disputes nothing, so every point of a person's comment "
            "says which it is, and H01 does not: ")


def test_a_no_change_reply_to_a_persons_request_without_saying_what_it_is_is_refused(worker, monkeypatch):  # noqa: F811
    monkeypatch.setattr(lane_gate, "gate_problems", lambda *a, **k: pytest.fail("the push gate ran"))
    gh = tar.PullGH(comments=[ASK])
    job, ws, lane, problems = round_(worker, gh, 1, PLAIN)
    assert len(problems) == 1 and problems[0].startswith(BACKSTOP) and "`answered: question`" in problems[0]
    # The lane's check refuses it before the push gate, and nothing is posted.
    assert lane.check(job, worker(gh), ws) == problems and gh.comments == [ASK]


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


@pytest.mark.parametrize("comments, report, moved", [
    ([ASK], PLAIN, True),                                                                  # the head moved
    ([QUESTION], f"## H01 ({REVIEWER}) — applied\nDone.\n\n" + PLAIN.replace("H01", "H02"), False),   # one applied
    ([QUESTION], f"## H01 ({REVIEWER}) — disputed\nNo.\n\n" + PLAIN.replace("H01", "H02"), False),    # one disputed
    ([AI_REVIEW], PLAIN, False),                                                           # the board's own review
])
def test_the_backstop_holds_only_for_a_no_change_reply_to_a_person(worker, comments, report, moved):  # noqa: F811
    gh = tar.PullGH(comments=comments)
    job = tar.gate_job(1)
    ws = tar.prepare(worker(gh), job)
    ws.report.parent.mkdir(parents=True, exist_ok=True)
    ws.report.write_text(report, encoding="utf-8")
    if moved:
        ws.extra["head"] = "f" * 40        # the round committed: HEAD is no longer the head it read
    assert lane_for(job).settling(ws) == []


NO_WHAT = "report: H01 leaves a point to the operator without saying what would have to be done"
NO_WHY = "report: H01 leaves a point to the operator without saying why this round cannot do it"
NO_REF = "report: H01 leaves a point to the operator but names none of the comments this round answers"


@pytest.mark.parametrize("report, problem", [
    (f"## H01 ({REVIEWER}, comment-7002) — operator\n{WHY}\n", NO_WHAT),
    (f"## H01 ({REVIEWER}, comment-7002) — operator: {WHAT}\n", NO_WHY),
    (f"## H01 ({REVIEWER}) — operator: {WHAT}\n{WHY}\n", NO_REF),
    (f"## H01 ({REVIEWER}, comment-1) — operator: {WHAT}\n{WHY}\n", NO_REF),      # not a comment of this round
])
def test_a_point_left_to_the_operator_says_what_why_and_which_comment(worker, report, problem):  # noqa: F811
    _job, _ws, _lane, problems = round_(worker, tar.PullGH(comments=[ASK]), 1, report)
    assert [p for p in problems if p.startswith(problem)], problems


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
        job, ws, _lane, problems = round_(worker, gh, 1, report)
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
