"""The scope gate (`[prreview] scope_label` set): a review checks scope and fit first and stops there when the
check fails. Its report is short, its verdict `scope_check`; the worker posts one comment that says the roadmap
was not reviewed, labels the pull request, takes the acceptance label off and closes the round as done. While
the label is on, `board sync` files no round, no check of the text and no gate round, closes the rounds nobody
took and keeps the acceptance label off; once a maintainer has taken it off, a full review is filed, whose
brief says that the scope is decided. A pass before the final review that stops at the check decides nothing.
A board without the label keeps the flag only."""

import json
from types import SimpleNamespace

import pytest

from tauceti_roadmap_worker import board, config, intake, prompts, prreviews, replies
from tauceti_roadmap_worker.board import Outcome, new_job
from tauceti_roadmap_worker.lanes import base as lane_base
from tauceti_roadmap_worker.lanes import lane_for
from tauceti_roadmap_worker.lanes import prreview as lane_prreview

from .fakes import FakeBoard, example_config
from .test_answered_reviews import PR as GATE_PR
from .test_answered_reviews import REVIEW_A, PullGH, comment
from .test_lane_dry_run import ctx as dry_ctx  # noqa: F401 (fixture)
from .test_prreview import (
    H1,
    H2,
    READY,
    REPO,
    REPORT,
    ContentGH,
    finished_ws,
    lane_ctx,
    node,
    pass_job,
    review_env,  # noqa: F401 (fixture)
    review_job,
    sync,
    verdict_file,
)
from .test_scope_flag import FLAGGED, MAINSTREAM, REASON, SCOPE_LABEL, ScopeGH, report_with

SHOWN = "T" + REASON[1:]
LABEL = "ai-found-no-errors"
NOT_REVIEWED = ("This roadmap has not been reviewed. A maintainer decides whether it belongs in the project; the "
                f"review runs once the label `{SCOPE_LABEL}` is removed.")
DECIDED = ("A maintainer has decided that this pull request is in scope: do not stop at the scope check. Write the "
           "`Scope:` line as a statement of fact all the same.")
QUESTION = "- Does a model of planetary orbits in physical units belong in the project?"
SHORT = ("# Review of Foo (pull request #905 at {h7})\n**Verdict:** scope check\n\n" + FLAGGED + "\n\n"
         "The headline targets are orbit laws of an invented solar model in physical units; the one source of "
         "both, `Notes2024`, is a deposit by the pull request's author, and no refereed source states them.\n\n"
         "## For the human reviewers\n\n" + QUESTION + "\n")
STOPPED_FIRST = "report: a review that stops at the scope check writes the `Scope:` line in its second form"


def stopped_ws(env, ctx, job, report=None):
    """A workspace whose review stopped at the scope check: the short report and a `scope_check` verdict."""
    lane, ws = finished_ws(env, ctx, job, "accepted")
    ws.report.write_text((SHORT if report is None else report).format(h7=H1[:7]))
    path = lane.verdict_file(job, ctx, ws)
    data = json.loads(path.read_text())
    data["review"].update(status="scope_check", findings=0, blocking=0)
    path.write_text(json.dumps(data))
    return lane, ws


def gated_ctx(env, gh, label=SCOPE_LABEL):
    ctx = lane_ctx(env, gh=gh)
    ctx.cfg.prreview.label_waits_for_checks = False
    ctx.cfg.prreview.scope_label = label
    return ctx


def job_of(round_=1, **inputs):
    return new_job(f"PRREVIEW-Foo~{round_}", inputs={"pr": 905, "head": H1, "owner": "carol", "name": "Foo", **inputs})


@pytest.fixture
def quiet_git(monkeypatch):
    monkeypatch.setattr(lane_prreview.gitops, "git",
                        lambda cwd, *args, **kw: H1 + "\n" if args[0] == "rev-parse" else "")


# --- the short report ---------------------------------------------------------------------------------------

def test_the_short_report_is_taken_and_a_long_one_with_a_first_form_line_is_refused(
        review_env, quiet_git):  # noqa: F811
    ctx = gated_ctx(review_env, ScopeGH())
    job = job_of()
    lane, ws = stopped_ws(review_env, ctx, job)
    assert prreviews.stopped_at_scope(ws.report.read_text()) and lane.check(job, ctx, ws) == []
    # No adversarial table, no `Source independence:` or `Research link:` line, no finding: none is owed.
    # A full report that writes the line in its first form and calls itself a scope check is refused for the line.
    long = (REPORT.replace("**Verdict:** {v}", "**Verdict:** scope check").replace("{findings}", "")
            .replace("\n## Not verifiable", f"\n{MAINSTREAM}\n\n## Not verifiable")
            + "\n## For the human reviewers\n\n" + QUESTION + "\n")
    lane, ws = stopped_ws(review_env, ctx, job, long)
    [problem] = lane.check(job, ctx, ws)
    assert problem.startswith(STOPPED_FIRST)
    # Nor does it go on with the review, or leave out its verdict line or its question.
    remark = SHORT.replace("## For the human", "## C01 — a typo in 2.1\n\nFix it.\n\n## For the human")
    for report, why in ((remark, "makes no finding, small correction or format note"),
                        (SHORT.replace("**Verdict:** scope check", "**Verdict:** needs changes"),
                         "says so under its first line: `**Verdict:** scope check`"),
                        (SHORT.replace(QUESTION, "- none"), "asks the maintainers its one question")):
        lane, ws = stopped_ws(review_env, ctx, job, report)
        assert [p for p in lane.check(job, ctx, ws) if why in p], why


def test_the_verdict_is_a_fourth_status_the_board_takes_and_which_releases_nothing():
    job = job_of(2)
    verdict = {"review": {"status": "scope_check", "reviewer": f"independent-review-{job.id}", "head": H1, "pr": 905,
                          "folder": "Foo", "findings": 0, "blocking": 0}}
    assert lane_prreview.prreview_verdict_problems(verdict, job) == []
    verdict["review"]["findings"] = 1
    assert lane_prreview.prreview_verdict_problems(verdict, job) == [(
        "verdict file: a review that stopped at the scope check counts no finding (`findings` and `blocking` 0): "
        "nothing else of the review is done")]
    verdict["review"]["findings"] = 0
    # The intake takes the submission (its deliverables, its verdict), and the round asks for no repair or fix.
    texts = {f"packages/Foo/reports/{job.id}.md": SHORT.format(h7=H1[:7]),
             board.prreview_verdict_path("packages", job): json.dumps(verdict)}
    ctx = SimpleNamespace(cfg=example_config(), gh=None, board=FakeBoard())
    pr = {"head": {"sha": "f" * 40, "repo": {"full_name": "o/b"}}}
    assert intake.deliverable_problems(ctx, job, pr, texts, []) == []
    assert board.successors(job, Outcome(verdict="scope_check")) == []
    assert board.blocked_reason(job, Outcome(verdict="scope_check")) == ""
    # A board review keeps its three verdicts.
    other = {"review": {**verdict["review"], "reviewer": "independent-review-REV-PKG-Foo"}}
    assert lane_prreview.verdict_problems(other, "REV-PKG-Foo") == [
        "verdict file: status must be accepted, needs_changes or rejected"]


@pytest.mark.parametrize("label,inputs,why", [("", {}, "this board does not stop a review at the scope check"),
                                              (SCOPE_LABEL, {"scope_decided": True}, "a maintainer has decided")])
def test_a_round_that_may_not_stop_at_the_check_is_refused_when_it_does(
        review_env, quiet_git, label, inputs, why):  # noqa: F811
    ctx = gated_ctx(review_env, ScopeGH(), label)
    job = job_of(**inputs)
    lane, ws = stopped_ws(review_env, ctx, job)
    [problem] = lane.check(job, ctx, ws)
    assert problem.startswith("verdict file: status scope_check: " + why)


# --- an author whose pull requests a maintainer decided are in scope ----------------------------------------

LABEL_SAID = f"The label `{SCOPE_LABEL}` marks the pull request until then."


def test_a_round_of_a_decided_authors_pull_request_may_not_stop_at_the_check(review_env, quiet_git):  # noqa: F811
    ctx = gated_ctx(review_env, ScopeGH())
    ctx.cfg.worker.scope_decided_authors = ["Carol"]                 # the login in any case
    job = job_of()                                                   # by carol
    assert lane_prreview.scope_author(ctx.cfg, job) and lane_prreview.scope_settled(ctx.cfg, job)
    assert lane_prreview.scope_gate(ctx.cfg, job) == lane_prreview.SCOPE_DECIDED
    assert lane_prreview.no_scope_stop(ctx.cfg, job).startswith("a maintainer has decided")
    lane, ws = stopped_ws(review_env, ctx, job)
    [problem] = lane.check(job, ctx, ws)
    assert problem.startswith("verdict file: status scope_check: a maintainer has decided")
    # The case of either side is no matter; the login is matched whole.
    ctx.cfg.worker.scope_decided_authors = ["carol"]
    assert lane_prreview.scope_author(ctx.cfg, job_of(owner="CaRoL"))
    ctx.cfg.worker.scope_decided_authors = ["carolyn", "car", "x-carol"]
    assert not lane_prreview.scope_author(ctx.cfg, job) and not lane_prreview.scope_settled(ctx.cfg, job)
    # Another author's round stops as before, and so does a round that names no author; a label taken off
    # decides a round whoever wrote the pull request.
    ctx.cfg.worker.scope_decided_authors = ["Carol"]
    for inputs in ({"owner": "dave"}, {"owner": ""}, {"owner": None}):
        other = job_of(**inputs)
        assert not lane_prreview.scope_author(ctx.cfg, other) and not lane_prreview.scope_settled(ctx.cfg, other)
        assert lane_prreview.no_scope_stop(ctx.cfg, other) == ""
        assert lane_prreview.scope_gate(ctx.cfg, other) == lane_prreview.SCOPE_GATE_ON.format(label=SCOPE_LABEL)
    taken_off = job_of(owner="dave", scope_decided=True)
    assert lane_prreview.scope_settled(ctx.cfg, taken_off) and not lane_prreview.scope_author(ctx.cfg, taken_off)
    # No list, nobody: the setting is empty unless the host's operator fills it.
    assert example_config().worker.scope_decided_authors == []
    ctx.cfg.worker.scope_decided_authors = []
    assert not lane_prreview.scope_settled(ctx.cfg, job) and lane_prreview.no_scope_stop(ctx.cfg, job) == ""
    # Without the gate the setting changes nothing: the brief's sentence and the reason are those of a board
    # that stops nothing.
    ctx.cfg.worker.scope_decided_authors = ["carol"]
    ctx.cfg.prreview.scope_label = ""
    assert lane_prreview.scope_gate(ctx.cfg, job) == lane_prreview.SCOPE_GATE_OFF
    assert lane_prreview.no_scope_stop(ctx.cfg, job).startswith("this board does not stop a review")


def decided_round(env, gh, authors, status="accepted", round_=1, line=FLAGGED, **inputs):
    """The summary of a finished review of #905 (by carol) on a host whose list is `authors`."""
    ctx = gated_ctx(env, gh)
    ctx.cfg.worker.scope_decided_authors = authors
    job = job_of(round_, **inputs)
    lane, ws = finished_ws(env, ctx, job, status)
    ws.report.write_text(report_with(line, status))
    return lane.finish(job, ctx, ws)


def test_a_flagged_review_of_a_decided_authors_pull_request_does_not_label_it(review_env):  # noqa: F811
    def label_writes(gh):
        return [w for w in gh.writes if SCOPE_LABEL in w[1] or w[2].get("labels") == [SCOPE_LABEL]]

    # Accepted or not, the flagged review labels nothing, reads no timeline, and its summary, which goes to
    # the board, says nothing of the label: the setting is the host's.
    for k, status in enumerate(("accepted", "needs_changes"), 1):
        gh = ScopeGH(labels=["awaiting-review"])
        summary = decided_round(review_env, gh, ["CAROL"], status=status, round_=k)
        assert SCOPE_LABEL not in gh.labels and label_writes(gh) == [] and gh.timeline_reads == 0, status
        assert SCOPE_LABEL not in summary and "scope" not in summary.lower(), status
        # The review states the scope all the same: its comment opens with the warning, which does not say
        # that a label marks the pull request.
        [comment_] = gh.comments
        assert "> **Possibly out of scope.**" in comment_["body"] and LABEL_SAID not in comment_["body"], status
        assert (LABEL in gh.labels) == (status == "accepted"), status        # its acceptance stands
    # A label that is on such a pull request (a person put it) is left where it is, and holds the acceptance.
    gh = ScopeGH(labels=[SCOPE_LABEL], events=[{"event": "labeled", "label": {"name": SCOPE_LABEL}}])
    summary = decided_round(review_env, gh, ["carol"], round_=3)
    assert gh.labels == [SCOPE_LABEL] and label_writes(gh) == [] and gh.timeline_reads == 0
    assert summary.endswith(f"not labelled {LABEL}: #905 carries {SCOPE_LABEL}")
    # Another author's flagged review labels as before, and its comment says that the label marks it.
    gh = ScopeGH()
    assert f"labelled {SCOPE_LABEL}" in decided_round(review_env, gh, ["dave"], round_=4)
    assert gh.labels == [SCOPE_LABEL] and LABEL_SAID in gh.comments[0]["body"]
    # A pull request the label was taken off, by an author the host does not list: the timeline is read, the
    # summary says why nothing was written, and the warning does not say that a label marks it either.
    gh = ScopeGH(events=[{"event": "labeled", "label": {"name": SCOPE_LABEL}},
                         {"event": "unlabeled", "label": {"name": SCOPE_LABEL}}])
    summary = decided_round(review_env, gh, ["dave"], round_=5, scope_decided=True)
    assert f"not labelled {SCOPE_LABEL}: it was taken off #905 before, and a maintainer decides" in summary
    assert gh.timeline_reads == 1 and label_writes(gh) == [] and LABEL_SAID not in gh.comments[0]["body"]
    assert "> **Possibly out of scope.**" in gh.comments[0]["body"]
    # A review of a listed author's pull request that flags nothing says and writes nothing about scope.
    gh = ScopeGH()
    summary = decided_round(review_env, gh, ["carol"], round_=6, line=MAINSTREAM)
    assert label_writes(gh) == [] and gh.timeline_reads == 0 and "[!WARNING]" not in gh.comments[0]["body"]


def test_the_brief_of_a_decided_authors_round_says_that_the_scope_is_decided(dry_ctx):  # noqa: F811
    dry_ctx.cfg.prreview.scope_label = SCOPE_LABEL
    stops = f"A roadmap that fails it is labelled `{SCOPE_LABEL}` and is not reviewed"
    for authors, said, unsaid in ((["Carol"], DECIDED, stops), (["dave"], stops, DECIDED), ([], stops, DECIDED)):
        dry_ctx.cfg.worker.scope_decided_authors = authors
        brief = brief_of(dry_ctx, {})                                # by carol, and no label was taken off
        assert said in brief and brief.index(said) < brief.index("1. **Principles.**") and unsaid not in brief
    # The re-review briefs leave the stop to step 0, which is where a decided round reads that it may not stop.
    for text in (lane_prreview.INCREMENTAL, lane_prreview.CHANGE):
        assert "it stops this review too, unless that step says not to stop" in " ".join(text.split())


# --- the comment, the labels, the round --------------------------------------------------------------------

def test_a_review_that_stops_posts_one_comment_labels_and_takes_the_acceptance_label_off(review_env):  # noqa: F811
    gh = ScopeGH(labels=[LABEL, "awaiting-review"])
    ctx = gated_ctx(review_env, gh)
    job = job_of()
    lane, ws = stopped_ws(review_env, ctx, job)
    summary = lane.finish(job, ctx, ws)
    [comment_] = gh.comments
    body = comment_["body"]
    assert body.split("\n")[:9] == [f"\U0001f916 AI review (codex, gpt-x) of {H1}", "",
                                    "Verdict: NOT REVIEWED — SCOPE CHECK NEEDED (roadmap `Foo`)", "", "> [!WARNING]",
                                    f"> **Possibly out of scope.** {SHOWN}", ">", f"> {NOT_REVIEWED}", ""]
    marker = prreviews.prreview_marker(body)
    assert (marker["verdict"], marker["scope"], marker["job"], marker["head"]) == ("scope_check", "flagged", job.id, H1)
    assert body.rstrip("\n").split("\n")[9:] == [
        f"<!-- tauceti-roadmap-prreview {json.dumps(marker, sort_keys=True)} -->"]
    # Labelled for a maintainer, the acceptance label off, the awaiting labels untouched; no repair follows.
    assert gh.labels == ["awaiting-review", SCOPE_LABEL]
    assert f"labelled {SCOPE_LABEL}" in summary and f"{LABEL} removed" in summary and "scope check" in summary
    assert lane_base.read_pending(ctx, job)["done"] == ["content-comment"]
    # The label rules of the flag stand: never put back once a maintainer took it off.
    gh = ScopeGH(events=[{"event": "labeled", "label": {"name": SCOPE_LABEL}},
                         {"event": "unlabeled", "label": {"name": SCOPE_LABEL}}])
    ctx = gated_ctx(review_env, gh)
    lane, ws = stopped_ws(review_env, ctx, job_of(2))
    assert "it was taken off #905 before" in lane.finish(job_of(2), ctx, ws) and SCOPE_LABEL not in gh.labels


def test_the_comment_reads_back_and_asks_its_author_for_nothing():
    head = prreviews.pr_review_head("codex", "gpt-x", H1)
    marker = {"job": "PRREVIEW-Foo~1", "head": H1, "verdict": "scope_check"}
    body = prreviews.render_scope_check(head, SHORT.format(h7=H1[:7]), marker, roadmap="Foo", scope_label=SCOPE_LABEL)
    p = prreviews.read_posted(body)
    assert p.verdict == "scope_check" and p.scope.endswith(NOT_REVIEWED) and not p.summary
    assert prreviews.render_posted(p) == body and prreviews.reformat_posted(body, "0" * 12) == body
    assert prreviews.review_folder(body) == "Foo"
    markers, house = config.Config().replies.review_markers, config.Config().replies.housekeeping_prefixes
    event = replies.Event("2026-12-01T10:00:00Z", "review-bot", body)
    assert not replies.is_review(event, {"carol"}, markers, owner="carol")
    assert replies.unanswered([event], {"carol"}, markers, house) == []
    # The review it follows is superseded by it: nothing of the folder waits for an answer.
    report = REPORT.format(h7=H1[:7], v="needs changes", findings="## R01 (P1) — wrong\n\nIt is.\n\n")
    blocking = replies.Event("2026-11-30T10:00:00Z", "review-bot", prreviews.render_pr_review(
        head, "needs_changes", report, {"job": "PRREVIEW-Foo~1", "head": H1}, H1))
    assert replies.unanswered([blocking], {"carol"}, markers, house)
    assert replies.unanswered([blocking, event], {"carol"}, markers, house) == []
    # A person's comment that happens to say it is no board review: it is read as before.
    assert replies.is_review(replies.Event("2026-12-01T11:00:00Z", "kim", "Verdict: NOT REVIEWED, see above"),
                             {"carol"}, markers, owner="carol")


def test_a_running_rounds_acceptance_does_not_label_while_the_scope_label_is_on(review_env):  # noqa: F811
    gh = ScopeGH(labels=[SCOPE_LABEL, LABEL])
    ctx = gated_ctx(review_env, gh)
    job = job_of()
    lane, ws = finished_ws(review_env, ctx, job, "accepted")
    ws.report.write_text(ws.report.read_text().replace("\n## Not verifiable", f"\n{MAINSTREAM}\n\n## Not verifiable"))
    summary = lane.finish(job, ctx, ws)
    assert gh.labels == [SCOPE_LABEL] and summary.endswith(f"{LABEL} removed (#905 carries {SCOPE_LABEL})")


# --- the passes -------------------------------------------------------------------------------------------------

def test_a_pass_that_stops_at_the_check_decides_nothing(review_env):  # noqa: F811
    gh = ScopeGH(labels=[LABEL])
    ctx = gated_ctx(review_env, gh)
    job = job_of(pre=True)
    lane, ws = stopped_ws(review_env, ctx, job)
    summary = lane.finish(job, ctx, ws)
    assert gh.comments == [] and gh.writes == [] and gh.timeline_reads == 0 and gh.labels == [LABEL]
    assert "a pass before the final review: nothing posted, the final review decides" in summary
    # The final review follows it at that head, and reads its reasons as claims, in a full review.
    one = pass_job(40, 1, 12, H1)
    gh = TimelineGH([node(12, H1)], files=verdict_file(one, "scope_check", H1), events={12: []})
    out, fake = sync(gh, [one], scope_label=SCOPE_LABEL, pre_passes=2, pre_model="claude-opus-5-5", pool=["carol"])
    [(final, _s, _p)] = fake.created
    assert "pre" not in final.inputs and final.inputs["rereview"] is False and "scope_decided" not in final.inputs
    assert out == ["#12: PRREVIEW-Foo~2 created (the final review, after 1 pass)"]
    extra = {"previous_report": "/x/previous.md", "previous_scope": True, "change_lines": 0}
    assert lane_prreview.review_mode(final, example_config(), extra) == "full"
    assert ("The previous round stopped at the scope check and reviewed nothing else: its report gives its reasons, "
            "which are claims, not findings.") in lane_prreview.mode_text("full", final, example_config(), extra)
    # A re-review after a round that stopped is never incremental: there is nothing to build on.
    again = job_of(2, rereview=True, previous_head=H1)
    assert lane_prreview.review_mode(again, example_config(), extra) == "full"
    assert lane_prreview.review_mode(again, example_config(), {**extra, "previous_scope": False}) == "incremental"


# --- board sync -------------------------------------------------------------------------------------------------

class TimelineGH(ContentGH):
    """`ContentGH` with each pull request's timeline (`events`: number -> its events), counting the reads."""

    def __init__(self, *args, events=None, **kw):
        super().__init__(*args, **kw)
        self.events, self.timeline_reads = dict(events or {}), 0

    def api(self, path, paginate=False):
        for number, events in self.events.items():
            if path == f"repos/{REPO}/issues/{number}/timeline?per_page=100":
                self.timeline_reads += 1
                return [dict(e) for e in events]
        return super().api(path, paginate)


TAKEN_OFF = [{"event": "labeled", "label": {"name": SCOPE_LABEL}},
             {"event": "unlabeled", "label": {"name": SCOPE_LABEL}, "actor": {"login": "maintainer"}}]


def test_no_review_work_while_the_label_is_on():
    stopped, untaken = review_job(40, 1, 12, H1, "done"), review_job(41, 1, 12, H1, "available", name="Bar")
    claimed = review_job(42, 1, 12, H1, "claimed", name="Baz")
    gh = TimelineGH([node(12, H1, labels=[SCOPE_LABEL, LABEL, READY])], files=verdict_file(stopped, "scope_check", H1),
                    events={12: TAKEN_OFF[:1]})
    out, fake = sync(gh, [stopped, untaken, claimed], scope_label=SCOPE_LABEL, approval_label=READY, text_per_run=5)
    assert fake.created == [] and gh.timeline_reads == 0
    assert fake.states == [(untaken.id, "done")]                          # a round under way finishes
    labels = f"repos/{REPO}/issues/12/labels"
    assert [w for w in gh.writes if "/labels" in w[1]] == [("DELETE", f"{labels}/{LABEL}", {}),
                                                          ("DELETE", f"{labels}/{READY}", {})]
    assert out == [f"#12: {untaken.id} superseded (it carries {SCOPE_LABEL})",
                   f"#12: {LABEL} removed (it carries {SCOPE_LABEL})", f"#12: {READY} removed ({LABEL} is off)",
                   f"#12: no round filed: it carries {SCOPE_LABEL} (a maintainer decides its scope first)"]
    # However the label got there: on a pull request whose every folder was accepted, it holds the label off too.
    accepted = review_job(43, 1, 13, H1, "done")
    gh = TimelineGH([node(13, H1, labels=[SCOPE_LABEL])], files=verdict_file(accepted, "accepted", H1))
    out, fake = sync(gh, [accepted], scope_label=SCOPE_LABEL)
    assert gh.writes == [] and fake.created == []


def test_once_a_maintainer_takes_the_label_off_a_full_review_is_filed_and_its_brief_says_so(dry_ctx):  # noqa: F811
    stopped = review_job(40, 1, 12, H1, "done")
    gh = TimelineGH([node(12, H1)], files=verdict_file(stopped, "scope_check", H1), events={12: TAKEN_OFF})
    out, fake = sync(gh, [stopped], scope_label=SCOPE_LABEL)
    [(job, _s, _p)] = fake.created
    assert job.inputs == {"pr": 12, "head": H1, "owner": "carol", "name": "Foo", "folder": "Foo", "rereview": False,
                          "previous_head": H1, "previous_job": stopped.id, "scope_decided": True}
    assert out == ["#12: PRREVIEW-Foo~2 created (a full review: a maintainer decided its scope)"]
    assert gh.timeline_reads == 1
    # Its brief says that the scope is decided, in step 0; any other round's brief says that the check stops it.
    dry_ctx.cfg.prreview.scope_label = SCOPE_LABEL
    for inputs, said in (({"scope_decided": True}, DECIDED),
                         ({}, f"A roadmap that fails it is labelled `{SCOPE_LABEL}` and is not reviewed")):
        brief = brief_of(dry_ctx, inputs)
        assert said in brief and brief.index(said) < brief.index("1. **Principles.**")
    # Every round of that pull request says so, the rounds of a later head too; the timeline is read once a run.
    paths = ("TauCetiRoadmap/Foo/README.md", "TauCetiRoadmap/Bar/README.md")
    later = TimelineGH([node(12, H2, paths=paths)], files=verdict_file(stopped, "scope_check", H1),
                       events={12: TAKEN_OFF})
    _out, fake = sync(later, [stopped], scope_label=SCOPE_LABEL)
    assert [j.inputs.get("scope_decided") for j, _s, _p in fake.created] == [True, True]
    assert later.timeline_reads == 1
    # A pull request whose review stopped and from which nobody took the label (it could not be written) waits.
    gh = TimelineGH([node(12, H1)], files=verdict_file(stopped, "scope_check", H1), events={12: []})
    out, fake = sync(gh, [stopped], scope_label=SCOPE_LABEL)
    assert fake.created == [] and out == [(f"#12: no round filed for Foo: its review of {H1[:7]} stopped at the "
                                           f"scope check, and no maintainer has taken {SCOPE_LABEL} off")]
    # A timeline GitHub does not give files nothing this run.
    out, fake = sync(TimelineGH([node(12, H2)], files=verdict_file(stopped, "scope_check", H1)), [stopped],
                     scope_label=SCOPE_LABEL)
    assert fake.created == [] and out[0].startswith("#12: not filed this run (its timeline could not be read: ")


def test_rounds_closed_while_the_label_was_on_are_filed_again_once_it_is_off():
    closed = review_job(41, 1, 12, H1, "done", name="Bar", folder="Bar")
    closed.labels.append(board.SUPERSEDED_LABEL)
    bar = node(12, H1, paths=("TauCetiRoadmap/Bar/README.md",))
    _out, fake = sync(TimelineGH([bar], events={12: TAKEN_OFF}), [closed], scope_label=SCOPE_LABEL)
    [(job, _s, _p)] = fake.created
    assert (job.id, job.inputs["scope_decided"], job.inputs["rereview"]) == ("PRREVIEW-Bar~2", True, False)
    # Without a maintainer's decision such a round is left as before (no gate: nothing is read).
    _out, fake = sync(TimelineGH([bar]), [closed])
    assert fake.created == []


def test_a_label_added_since_the_listing_leaves_the_pull_request_to_the_next_run(monkeypatch):
    listed = intake.openroadmaps.inventory
    monkeypatch.setattr(intake.openroadmaps, "inventory",                 # (the listing was made before the label)
                        lambda *args, **kw: [{**e, "labels": []} for e in listed(*args, **kw)])
    gh = TimelineGH([node(12, H1, labels=[SCOPE_LABEL])])
    out, fake = sync(gh, [], scope_label=SCOPE_LABEL)
    assert fake.created == []
    assert out == [f"#12: left to the next run ({SCOPE_LABEL} was added since this run listed it)"]


def test_no_gate_round_answers_a_pull_request_that_carries_the_label(tmp_path, monkeypatch):
    monkeypatch.setattr(intake, "open_roadmap_prs", lambda ctx: [GATE_PR])
    cfg = example_config()
    cfg.prreview.scope_label = SCOPE_LABEL
    gh = PullGH(reviews=[REVIEW_A])
    gh.labels.append(SCOPE_LABEL)
    out = intake.sync_pull_requests(SimpleNamespace(cfg=cfg, gh=gh, board=FakeBoard(), state=tmp_path))
    assert f"#905: gate round not filed: it carries {SCOPE_LABEL} (a maintainer decides its scope first)" in out
    # Without the label the review is answered by a gate round, as before.
    gh.labels.remove(SCOPE_LABEL)
    board_ = FakeBoard()
    out = intake.sync_pull_requests(SimpleNamespace(cfg=cfg, gh=gh, board=board_, state=tmp_path))
    assert [j.id for j, _s, _p in board_.created] == ["GATE-Foo~1"]
    # The review that stopped at the scope check is no review to answer: the pull request awaits review.
    marker = {"job": "PRREVIEW-Foo~1", "head": GATE_PR["head"], "verdict": "scope_check"}
    stop = prreviews.render_scope_check(prreviews.pr_review_head("codex", "m", GATE_PR["head"]),
                                        SHORT.format(h7="abc1234"), marker, roadmap="Foo", scope_label=SCOPE_LABEL)
    gh = PullGH(comments=[comment(80, "2026-10-24T13:00:00Z", stop, user="review-bot")])
    board_ = FakeBoard()
    out = intake.sync_pull_requests(SimpleNamespace(cfg=cfg, gh=gh, board=board_, state=tmp_path))
    assert board_.created == [] and "#905 Foo: awaiting-review" in out


# --- a board without the label ---------------------------------------------------------------------------------

def test_a_board_without_the_label_files_and_reviews_as_before(dry_ctx):  # noqa: F811
    # A label of that name is just a label: the round is filed, and no timeline is read.
    gh = TimelineGH([node(12, H1, labels=[SCOPE_LABEL])], events={12: TAKEN_OFF})
    out, fake = sync(gh, [], scope_label="")
    assert [j.id for j, _s, _p in fake.created] == ["PRREVIEW-Foo~1"]
    assert "scope_decided" not in fake.created[0][0].inputs
    assert gh.timeline_reads == 0 and out == ["#12: PRREVIEW-Foo~1 created"]
    # The brief says that the check stops nothing (a verdict that stops there is refused: above).
    brief = brief_of(dry_ctx, {})
    assert " ".join(lane_prreview.SCOPE_GATE_OFF.split()) in " ".join(brief.split())
    assert "A maintainer has decided" not in brief


# --- the briefs ---------------------------------------------------------------------------------------------------

def brief_of(dry_ctx, inputs):  # noqa: F811
    job = new_job("PRREVIEW-Foo~1", inputs={"pr": 905, "head": "abc1234" + "0" * 33, "owner": "carol",
                                            "name": "Foo", **inputs})
    job.number = 7
    lane = lane_for(job)
    ws = lane.prepare(job, dry_ctx)
    return prompts.render("prreview", {**lane.common_values(job, dry_ctx, ws), **lane.values(job, dry_ctx, ws)})


def test_the_check_is_the_first_step_of_every_brief_with_its_stop_rule_and_short_report():
    text = " ".join(prompts.render("prreview", {k: f"<{k}>" for k in prompts.placeholders("prreview")}).split())
    first = text.index("0. **Scope and fit, first.**")
    assert first < text.index("1. **Principles.**") < text.index("## Deliverables")
    for phrase in ("**When it fails, stop there**",
                   "a lemma of the contributor's own devising attached to an existing roadmap fails, however correct",
                   "When in doubt, the check fails", "**Verdict:** scope check", '"status": "scope_check"',
                   "at most 200 words", "- <the one question a maintainer decides",
                   '"accepted" | "needs_changes" | "rejected" | "scope_check"', "`NOT REVIEWED — SCOPE CHECK NEEDED`"):
        assert phrase in text, phrase
    # The incremental and change briefs check what the diff adds first, and carry an earlier line when it adds nothing.
    for brief in (lane_prreview.INCREMENTAL, lane_prreview.CHANGE):
        words = " ".join(brief.split())
        assert words.index("0. **Scope and fit of what the") < words.index("1. **")
        assert "no section, no target and no source" in words and "do not repeat the check" in words
    # The Scope bullet has its four tests in every reviewing brief; the board's own reviews keep the flag only.
    for lane in ("review", "review-web", "redteam", "prreview"):
        words = " ".join(prompts.render(lane, {k: f"<{k}>" for k in prompts.placeholders(lane)}).split())
        assert "*Personal mathematics.*" in words and "*Importance and fit.*" in words, lane
        assert "Make four tests" in words and ("scope_check" in words) == (lane == "prreview"), lane
