"""The review identity (`[worker] review_token_command`, `[roadmap] review_bot_logins`): the worker's own
writes on roadmap pull requests (comments, labels, titles and descriptions, draft and ready) go out under a
GitHub App with a write budget of its own and the operator as the fallback, and every reading of a pull
request's comments takes a comment under a listed App login as the same comment of a pool member: one of the
workers' own, never a review by another party to answer, never a word of the author's side. A comment under
an App login that is not listed is read as before. Threads mix both: years of comments under operator
logins, and the identity's from now on."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from tauceti_roadmap_worker import cli, config, intake, layoutask, mergeorder, overview, reformat, relayout, replies
from tauceti_roadmap_worker import gh as ghmod
from tauceti_roadmap_worker import summary
from tauceti_roadmap_worker.board import new_job
from tauceti_roadmap_worker.gh import GH, GHError, GHHalt, GHRateLimited, Identity, pr_writer
from tauceti_roadmap_worker.lanes import base as lane_base
from tauceti_roadmap_worker.lanes.base import Lane, pr_answerers
from tauceti_roadmap_worker.lanes.port import PortLane
from tauceti_roadmap_worker.lanes.pr import events_from_api, flip_labels
from tauceti_roadmap_worker.lanes.prreview import REPAIR_DESCRIPTION, PRReviewLane, same_review

from . import test_prreview
from .fakes import FakeBoard, example_config
from .test_errors_reviews import live  # noqa: F401 (fixture)
from .test_prreview import H1, H2, REPO, ContentGH, node, review_job, two_folder_pr, verdict_file
from .test_reformat import comment as posted, fixture, pulls_gh, threads
from .test_summary import BODY, REV_TEXT, agent_writing, context, revision_hub

APP, STRANGER = "review-app[bot]", "other-app[bot]"   # the project's review App; an App the project never listed
OWNER, MEMBER, OUTSIDER = "alice", "bob", "reviewer1"
PR = 905
HOUSE = config.Replies().housekeeping_prefixes


def cfg(listed=(APP,), pool=(OWNER, MEMBER), **worker):
    c = example_config()
    c.roadmap.pool, c.roadmap.review_bot_logins = list(pool), list(listed)
    for key, value in worker.items():
        setattr(c.worker, key, value)
    return c


class Rec:
    """A GH that records its writes (REST and `gh` subcommands); `fail` is raised by every write."""

    def __init__(self, fail=None, dry_run=False):
        self.writes, self.fail, self.dry_run, self.fence = [], fail, dry_run, None

    def write(self, method, path, payload=None):
        if self.fail is not None:
            raise self.fail
        self.writes.append((method, path, payload))
        return {"id": 77, "html_url": "https://example.invalid/77"}

    def cli_write(self, *args):
        if self.fail is not None:
            raise self.fail
        self.writes.append(("gh", *args))
        return ""


class App(Rec):
    """The review App's `GH`: `login` is the login its token writes as (`GH.viewer`; '' when GitHub did not say)."""

    def __init__(self, login=APP, **kw):
        super().__init__(**kw)
        self.login = login

    def viewer(self):
        return self.login


# --- the comments of a thread ----------------------------------------------------------------------------

def note(cid, at, body, user):
    return {"id": cid, "user": {"login": user}, "created_at": at, "body": body}


def ai_review(cid, at, user, head=H1):
    return note(cid, at, f"🤖 AI review (claude, fable) of `{head[:7]}`\n\nVerdict: CHANGES NEEDED\n\n"
                         "1. **F01 — 3.4 is false for p = 2.** Add the hypothesis that p is odd.\n", user)


def gate_reply(cid, at, user, answers, head=H2):
    """A gate round's reply to the comments `answers` (as `push_and_reply` posts it, with its record)."""
    record = replies.answered_marker("GATE-Foo~1", {f"comment-{c['id']}": replies.text_version(c["body"])
                                                    for c in answers}, worker="w1", head=head)
    return note(cid, at, f"Fixed in `{head[:7]}` (reply to the review):\n\n- **F01** (applied) — 3.4 assumes p odd.\n\n"
                         f"At `{head[:7]}`: every automatic check passed.\n{record}\n", user)


def review_body(job, head, verdict, worker, text="1. **F01 — 3.4 is false for p = 2.** Add the hypothesis.\n"):
    """A pull-request review's comment as the review lane posts it, reduced to its text and its marker."""
    marker = json.dumps({"job": job.id, "head": head, "verdict": verdict, "worker": worker}, sort_keys=True)
    return f"🤖 AI review (claude, fable) of `{head[:7]}`\n\n{text}\n<!-- tauceti-roadmap-prreview {marker} -->\n"


def events(*comments):
    return events_from_api([], list(comments))


def unanswered(c, owner, evts):
    """The refs `board sync` finds waiting for an answer (what puts `awaiting-author` on and files a gate
    round), read as `sync_pull_requests` reads them."""
    return [e.ref for e in intake.open_feedback(c, owner, evts)[0]]


# --- configuration ---------------------------------------------------------------------------------------

def test_the_settings_default_to_nothing_and_change_nothing():
    c = example_config()
    assert c.roadmap.review_bot_logins == [] and c.worker.review_token_command == ""
    assert config.review_identities(c) == set() and config.review_identities(SimpleNamespace()) == set()
    assert pr_answerers(c, OWNER) == {OWNER}
    assert cli._review_identity(c, GH()) is None


@pytest.mark.parametrize("logins, why", [
    (["alice"], "must list the logins of GitHub Apps"),
    (["review app[bot]"], "must list the logins of GitHub Apps"),
    (["github-actions[bot]"], "github-actions\\[bot\\] is the login of every workflow"),
])
def test_only_an_apps_own_login_may_be_a_review_identity(logins, why):
    text = ('schema_version = 2\n[project]\nname = "P"\n\n[roadmap]\nreview_bot_logins = '
            + str(logins).replace("'", '"') + "\n")
    with pytest.raises(config.ConfigError, match=why):
        config.parse(text, "conf.toml")
    ok = config.parse('schema_version = 2\n[project]\nname = "P"\n\n[roadmap]\n'
                      'review_bot_logins = ["Review-App[bot]"]\n', "conf.toml")
    assert config.review_identities(ok) == {APP}


def test_a_review_identity_the_ignore_list_names_is_refused():
    text = ('schema_version = 2\n[project]\nname = "P"\n\n[roadmap]\nreview_bot_logins = ["review-app[bot]"]\n\n'
            '[replies]\nignore_logins = ["github-actions[bot]", "review-app[bot]"]\n')
    with pytest.raises(config.ConfigError, match="would never be answered"):
        config.parse(text, "conf.toml")


def test_a_review_token_command_is_used_only_with_a_listed_login(tmp_path, monkeypatch):
    unlisted = config.parse('[project]\nname = "P"\n', "conf.toml", overlay={"worker": {"review_token_command": "app"}})
    assert any("review_token_command is not used" in w for w in unlisted.warnings)
    monkeypatch.setattr(config.Config, "state_dir", lambda self: tmp_path)
    own = GH()
    assert cli._review_identity(unlisted, own) is None
    c = cfg(review_token_command="print-app-token")
    made = cli._review_identity(c, own)
    assert isinstance(made, Identity) and made.gh is own and made.writer is not own
    assert made.logins == {APP}                                          # it writes only as a listed login
    assert made.writer.token_command == "print-app-token" and made.writer.cache_dir is None
    assert made.writer.throttle.path == tmp_path / "gh-writes-review.json"          # a bucket of its own
    assert cli._board(c, own).writer is own                                          # the board's is another
    assert cli._review_identity(c, GH(dry_run=True)) is None                         # a dry run writes nothing


# --- the writes ------------------------------------------------------------------------------------------

def test_pr_writer_is_the_operator_unless_the_host_has_a_review_identity():
    own, app = Rec(), Rec()
    assert pr_writer(SimpleNamespace(gh=own)) is own
    assert pr_writer(SimpleNamespace(gh=own, review_identity=None)) is own
    made = Identity(own, app)
    assert pr_writer(SimpleNamespace(gh=own, review_identity=made)) is made
    made.write("POST", f"repos/{REPO}/issues/{PR}/comments", {"body": "a note"})
    made.cli_write("pr", "ready", str(PR), "--undo", "-R", REPO)
    assert app.writes == [("POST", f"repos/{REPO}/issues/{PR}/comments", {"body": "a note"}),
                          ("gh", "pr", "ready", str(PR), "--undo", "-R", REPO)]
    assert own.writes == [] and made.refused == 0


@pytest.mark.parametrize("failure", [
    GHError("gh api -X POST: HTTP 403: Resource not accessible by integration"),
    GHError("token command: exit 1, no token"),
    GHHalt("gh api -X POST: HTTP 401: Bad credentials"),
    GHRateLimited("secondary rate limit", 0.0),
])
def test_a_refused_review_identity_falls_back_to_the_operator_and_counts_it(failure):
    own, app = Rec(), Rec(fail=failure)
    made = Identity(own, app)
    made.write("POST", f"repos/{REPO}/issues/{PR}/labels", {"labels": ["awaiting-review"]})
    made.cli_write("pr", "ready", str(PR), "--undo", "-R", REPO)
    assert own.writes == [("POST", f"repos/{REPO}/issues/{PR}/labels", {"labels": ["awaiting-review"]}),
                          ("gh", "pr", "ready", str(PR), "--undo", "-R", REPO)]
    assert made.refused == 2


def test_a_failure_of_the_request_itself_and_a_lost_lease_are_not_retried_as_the_operator():
    own, app = Rec(), Rec(fail=GHError("gh api -X PATCH: HTTP 422: Validation Failed"))
    with pytest.raises(GHError, match="422"):
        Identity(own, app).write("PATCH", f"repos/{REPO}/pulls/{PR}", {"body": "x"})
    assert own.writes == []

    def lost():
        raise GHError("the lease is lost: nothing more is written")
    own, app = Rec(), Rec()
    own.fence = lost
    made = Identity(own, app)
    with pytest.raises(GHError, match="lease is lost"):
        made.write("POST", f"repos/{REPO}/issues/{PR}/comments", {"body": "x"})
    assert own.writes == app.writes == [] and app.fence is not None            # the App asks the same fence
    own, app = Rec(dry_run=True), Rec()
    Identity(own, app).write("POST", f"repos/{REPO}/issues/{PR}/comments", {"body": "x"})
    assert app.writes == [] and len(own.writes) == 1                             # a dry run prints as the operator


def test_a_reply_goes_out_once_under_the_identity_and_an_earlier_try_is_found_under_its_login():
    own, app = ContentGH(comments={PR: []}), Rec()
    ctx = SimpleNamespace(cfg=cfg(), gh=own, operator=MEMBER, worker_id="bob-gate", review_identity=Identity(own, app))
    lane, body = Lane(), "Fixed in `2222222` (reply to the review): done.\n"
    lane.comment_once(ctx, REPO, PR, body, lambda text: text == body, review=True)
    assert app.writes == [("POST", f"repos/{REPO}/issues/{PR}/comments", {"body": body})] and own.writes == []
    # An earlier try's comment under the App's login, or under the operator's: nothing posted again.
    for login in (APP, MEMBER):
        own.comments[PR] = [note(1, "2026-12-01T10:00:00Z", body, login)]
        assert lane.comment_once(ctx, REPO, PR, body, lambda text: text == body, review=True)["id"] == 1
    assert len(app.writes) == 1
    # A board pull request's comment stays the operator's, and only the operator's earlier one counts.
    own.comments[PR] = [note(1, "2026-12-01T10:00:00Z", body, APP)]
    lane.comment_once(ctx, REPO, PR, body, lambda text: text == body)
    assert own.writes == [("POST", f"repos/{REPO}/issues/{PR}/comments", {"body": body})] and len(app.writes) == 1
    # An App the project does not list is nobody's earlier try.
    own.comments[PR] = [note(1, "2026-12-01T10:00:00Z", body, STRANGER)]
    lane.comment_once(ctx, REPO, PR, body, lambda text: text == body, review=True)
    assert len(app.writes) == 2


def test_the_awaiting_labels_go_out_under_the_identity():
    class LabelsGH(Rec):
        def api(self, path, paginate=False):
            return [{"name": "awaiting-author"}]
    own, app = LabelsGH(), Rec()
    ctx = SimpleNamespace(cfg=cfg(), gh=own, review_identity=Identity(own, app))
    review = ai_review(11, "2026-12-01T09:00:00Z", MEMBER)
    evts = events(review, gate_reply(12, "2026-12-01T10:00:00Z", APP, [review]))
    assert flip_labels(ctx, PR, evts, H2, OWNER, pr_answerers(ctx.cfg, OWNER)) == "awaiting-review"
    assert [(m, p) for m, p, _x in app.writes] == [("POST", f"repos/{REPO}/issues/{PR}/labels"),
                                                   ("DELETE", f"repos/{REPO}/issues/{PR}/labels/awaiting-author")]
    assert own.writes == []


def test_board_syncs_acceptance_label_goes_out_under_the_identity_and_falls_back_when_refused():
    foo, bar = review_job(41, 1, 1164, H1, "done", folder="Foo"), review_job(42, 1, 1164, H1, "done", name="Bar", folder="Bar")
    files = {**verdict_file(foo, "accepted", H1), **verdict_file(bar, "accepted", H1)}
    added = ("POST", f"repos/{REPO}/issues/1164/labels", {"labels": ["ai-found-no-errors"]})
    for app, where in ((Rec(), "app"), (Rec(fail=GHError("HTTP 403: Resource not accessible by integration")), "own")):
        gh = ContentGH([two_folder_pr(H1)], files=files)
        made = Identity(gh, app)
        c = cfg()
        c.prreview.enabled, c.prreview.text_per_run = True, 0
        out = intake.sync_pr_reviews(SimpleNamespace(cfg=c, gh=gh, board=FakeBoard(jobs=[foo, bar]), operator="board-bot",
                                                     dry_run=False, review_identity=made))
        assert out == [f"#1164: ai-found-no-errors added (the AI review of {H1[:7]} accepts all 2 roadmap folders)"]
        assert (app.writes, gh.writes) == (([added], []) if where == "app" else ([], [added]))
        assert made.refused == (where == "own")


def test_a_held_pull_request_goes_back_to_draft_under_the_identity(live, tmp_path):  # noqa: F811
    gh, _board, run = live()
    app = Rec()
    run.ctx.cfg.roadmap.review_bot_logins = [APP]
    run.ctx.review_identity = Identity(gh, app)
    (tmp_path / "hold-draft.txt").write_text(f"{PR}\n")
    out = intake.sync_pull_requests(run.ctx)
    assert app.writes == [("gh", "pr", "ready", str(PR), "--undo", "-R", REPO)] and gh.writes == []
    assert f"#{PR}: held, converted back to draft" in out


def test_a_layout_note_goes_out_under_the_identity_and_the_push_stays_the_operators():
    class GitGH(Rec):
        def __init__(self, refuse_ref=False):
            super().__init__()
            self.refuse_ref = refuse_ref

        def api(self, path, paginate=False):
            return {"tree": {"sha": "tree0"}} if "/git/commits/" in path else {"head": {"sha": H1}}

        def write(self, method, path, payload=None):
            if self.refuse_ref and "/git/refs/" in path:
                raise GHError("gh api -X PATCH: HTTP 422: Update is not a fast forward")
            super().write(method, path, payload)
            return {"sha": "tree1" if path.endswith("/trees") else H2}
    for refused in (False, True):
        own, app = GitGH(refused), Rec()
        ctx = SimpleNamespace(cfg=cfg(), gh=own, review_identity=Identity(own, app))
        call = lambda: relayout.push_files(ctx, PR, H1, "alice/fork", "roadmap/foo",  # noqa: E731
                                           {"TauCetiRoadmap/Foo/README.md": "x"}, "Foo: layout", lambda sha: "note")
        if refused:
            with pytest.raises(GHError, match="fast forward"):
                call()
        else:
            assert call() == H2
        kinds = [next(k for k in ("trees", "commits", "refs") if f"/git/{k}" in p) for _m, p, _x in own.writes]
        assert kinds == ["trees", "commits", *(() if refused else ("refs",))]           # the push: the operator's
        assert [(m, p) for m, p, _x in app.writes] == [("POST", f"repos/{REPO}/issues/{PR}/comments"), *(
            (("DELETE", f"repos/{REPO}/issues/comments/77"),) if refused else ())]


def test_a_withdrawn_layout_suggestion_is_said_under_the_identity(tmp_path):
    own, app = Rec(), Rec()
    layoutask.save(tmp_path, {str(PR): {"head": H1}})
    ctx = SimpleNamespace(cfg=cfg(), gh=own, state=tmp_path, review_identity=Identity(own, app))
    assert layoutask.withdraw(ctx, [PR], write=True, report=lambda line: None) == [
        f"#{PR}: suggestion withdrawn; the label follows the reviews again"]
    assert [(m, p) for m, p, _x in app.writes] == [("POST", f"repos/{REPO}/issues/{PR}/comments")] and own.writes == []


# --- the readings ----------------------------------------------------------------------------------------

def test_the_answerers_of_every_pull_request_include_the_listed_identities():
    assert pr_answerers(cfg(), OWNER) == {OWNER, MEMBER, APP}
    assert pr_answerers(cfg(), "carol") == {"carol", APP}            # outside the pool: its own worker's replies
    assert pr_answerers(cfg(listed=()), OWNER) == {OWNER, MEMBER}


@pytest.mark.parametrize("owner", [OWNER, "carol"])               # a pool member's pull request, and one outside
def test_a_gate_reply_under_the_identity_answers_the_review_and_an_unlisted_apps_does_not(owner):
    review = ai_review(11, "2026-12-01T09:00:00Z", MEMBER)
    evts = events(review, gate_reply(12, "2026-12-01T10:00:00Z", APP, [review]))
    assert unanswered(cfg(), owner, evts) == []
    # Not listed: today's reading, the App's reply is another party's review waiting for the author.
    assert unanswered(cfg(listed=()), owner, evts) == ["comment-11", "comment-12"]
    stranger = events(review, gate_reply(12, "2026-12-01T10:00:00Z", STRANGER, [review]))
    assert unanswered(cfg(), owner, stranger) == ["comment-11", "comment-12"]


def test_the_identitys_ai_review_is_a_review_to_answer_as_a_pool_members_is():
    for user in (MEMBER, APP):
        assert unanswered(cfg(), OWNER, events(ai_review(11, "2026-12-01T09:00:00Z", user))) == ["comment-11"]


@pytest.mark.parametrize("body", [
    "Merged main into this branch at `2222222`: its Lake pins were behind.",
    "Red-team repairs at `2222222`: 3 of 4 internal findings applied, the rest disputed with evidence.",
    "Small corrections applied at `2222222`.\n\n" + replies.carried_marker(H1, H2, "w1"),
])
def test_the_identitys_housekeeping_notes_and_carried_records_are_no_reviews(body):
    evts = events(note(13, "2026-12-01T11:00:00Z", body, APP))
    assert unanswered(cfg(), OWNER, evts) == []
    assert unanswered(cfg(listed=()), OWNER, evts) == ["comment-13"]          # another party's words, as before
    assert unanswered(cfg(), OWNER, events(note(13, "2026-12-01T11:00:00Z", body, MEMBER))) == []


def test_nothing_under_the_identity_is_a_word_of_the_authors_side():
    """A request a gate round left to the operator waits for the author's side to speak; a note of the
    workers never does, even in reply form and without a record, under the identity's login."""
    review = ai_review(11, "2026-12-01T09:00:00Z", OUTSIDER)
    record = replies.answered_marker("GATE-Foo~1", {}, worker="w1", head=H2,
                                     operator={"comment-11": replies.text_version(review["body"])})
    left = note(12, "2026-12-01T10:00:00Z", "Fixed in `2222222` (reply to the review; 1 request left open for the "
                                            f"pull request's author):\n\n- **H01** ...\n{record}\n", APP)
    assert [e.ref for e in intake.open_feedback(cfg(), OWNER, events(review, left))[1]] == ["comment-11"]
    # A comment that speaks for the author (reply form, no record) is a word of the author's side under a pool
    # member's login, and never under the identity's.
    word = note(13, "2026-12-01T11:00:00Z", "Reply to reviewer1: the hypothesis stays, see remark 2.3.", APP)
    ours = pr_answerers(cfg(), OWNER)
    assert replies.author_spoke(events(word), ours, HOUSE, owner=OWNER) == word["created_at"]
    assert replies.author_spoke(events(word), ours, HOUSE, owner=OWNER, identities={APP}) == ""
    assert replies.author_spoke(events(word | {"user": {"login": MEMBER}}), ours, HOUSE, owner=OWNER,
                                identities={APP}) == word["created_at"]


def test_errors_hold_reads_the_identitys_notes_as_ours_and_keeps_an_outside_authors_own_answer_rule():
    said = note(11, "2026-12-01T09:00:00Z", "3.4 is false for p = 2: please fix it.", OUTSIDER)
    housekeeping = note(12, "2026-12-01T10:00:00Z", "Housekeeping at `2222222`: the error in the title is fixed.", APP)
    assert intake.errors_hold(cfg(), OWNER, events(housekeeping)) == ""
    assert intake.errors_hold(cfg(listed=()), OWNER, events(housekeeping)).startswith(
        "a review that points out errors waits for an answer: comment-12 by review-app[bot]")
    # An author outside the pool answers in their own words: the identity among the answerers changes nothing.
    answer = note(13, "2026-12-01T11:00:00Z", ":robot: AI-assisted reply. 3.4 now assumes p odd.", "carol")
    assert intake.errors_hold(cfg(), "carol", events(said, answer)) == ""
    assert intake.errors_hold(cfg(), "carol", events(said)).startswith("a review that points out errors")


def test_a_chore_review_under_the_identity_accepts_the_head_and_an_unlisted_apps_does_not():
    body = "Chore review of the pin bump: accepted.\n" + replies.chore_marker(H1, "accepted", "claude fable")
    for user, accepted in ((APP, True), (MEMBER, True), (STRANGER, False)):
        ctx = SimpleNamespace(cfg=cfg(), gh=None)
        got = intake.chore_accepted(ctx, REPO, PR, H1, "a chore", ctx.cfg.prreview,
                                    {PR: [note(11, "t", body, user)]}, 15)
        assert got[0] is accepted, user
    ctx = SimpleNamespace(cfg=cfg(listed=()), gh=None)
    assert intake.chore_accepted(ctx, REPO, PR, H1, "a chore", ctx.cfg.prreview, {PR: [note(11, "t", body, APP)]},
                                 15)[0] is False


def test_layout_and_aggregate_records_under_the_identity_count():
    record = intake.layout_note(H1, H2, ["Foo"], kind="overview")
    aggregate = intake.aggregate_note(H2, {"Foo": "oid-foo"})
    for listed, counts in (((APP,), True), ((), False)):
        c = cfg(listed=listed)
        ctx = SimpleNamespace(cfg=c, gh=None)
        assert intake.overview_recorded(ctx, REPO, PR, H2, {PR: [note(11, "t", record, APP)]}, 15) is counts
        assert overview.done_before([note(11, "t", record, APP)], intake.layout_trusted(c)) is counts
        assert bool(intake.aggregate_recorded(events(note(12, "t", aggregate, APP)), intake.layout_trusted(c))) is counts
    assert intake.overview_recorded(SimpleNamespace(cfg=cfg(), gh=None), REPO, PR, H2,
                                    {PR: [note(11, "t", record, STRANGER)]}, 15) is False


def test_the_review_lane_finds_its_review_under_the_identity():
    """Its own earlier attempt's review: under the operator's login, or under the identity's when the marker names
    this worker; another host's review of the job under the identity is not the one its repair answers."""
    head, job = H1, review_job(41, 1, PR, H1, "claimed")
    ws = SimpleNamespace(extra={"pr": PR, "head": head})
    for user, worker, found in ((APP, "bob-review", True), (APP, "alice-review", False), (MEMBER, "alice-review", True),
                                (STRANGER, "bob-review", False)):
        body = review_body(job, head, "needs_changes", worker)
        gh = ContentGH(comments={PR: [note(11, "t", body, user)]})
        ctx = SimpleNamespace(cfg=cfg(), gh=gh, operator=MEMBER, worker_id="bob-review")
        assert bool(PRReviewLane().posted_review(job, ctx, ws)) is found, (user, worker)


def test_reformat_rebuilds_the_identitys_reviews_through_the_identity():
    comments = threads()
    comments[13] = [posted(4, fixture("full-p2-p3"), login=APP)]
    for listed in ((APP,), ()):
        gh, app = pulls_gh(comments), Rec()
        c = cfg(listed=listed, pool=("carol", "dave"))
        ctx = SimpleNamespace(cfg=c, gh=gh, board=FakeBoard(), operator="carol", dry_run=False,
                              review_identity=Identity(gh, app))
        lines = reformat.run(ctx, write=True, report=lambda line: None, sleep=lambda s: None)
        edited = [int(p.rsplit("/", 1)[1]) for _m, p, _x in app.writes]
        assert gh.writes == []
        if listed:
            assert edited == [2, 4, 5]
        else:
            assert edited == [2, 5] and any(f"is not ours ({APP})" in line for line in lines)


# --- a thread that mixes both ----------------------------------------------------------------------------

def test_a_mixed_thread_reads_the_same_whichever_login_wrote_each_of_the_workers_comments():
    """A review under a pool member's login answered under the identity, then the identity's review answered
    under a pool member's login, on a pool pull request; then a person's review that waits."""
    c = cfg()
    first = ai_review(11, "2026-12-01T09:00:00Z", MEMBER)
    answer = gate_reply(12, "2026-12-01T10:00:00Z", APP, [first])
    second = ai_review(13, "2026-12-02T09:00:00Z", APP, head=H2)
    back = gate_reply(14, "2026-12-02T10:00:00Z", MEMBER, [second], head="3" * 40)
    assert unanswered(c, OWNER, events(first)) == ["comment-11"]
    assert unanswered(c, OWNER, events(first, answer)) == []
    assert unanswered(c, OWNER, events(first, answer, second)) == ["comment-13"]
    assert unanswered(c, OWNER, events(first, answer, second, back)) == []
    assert intake.errors_hold(c, OWNER, events(first, answer, second, back)) == ""
    person = note(15, "2026-12-03T09:00:00Z", "3.4 is still false for p = 3.", OUTSIDER)
    assert unanswered(c, OWNER, events(first, answer, second, back, person)) == ["comment-15"]
    assert "comment-15 by reviewer1" in intake.errors_hold(c, OWNER, events(first, answer, second, back, person))
    # The identity not listed (today's reading): its reply answers nothing and is itself a review to answer.
    assert unanswered(cfg(listed=()), OWNER, events(first, answer)) == ["comment-11", "comment-12"]


def test_board_sync_on_a_mixed_thread_answered_under_the_identity(live):  # noqa: F811
    """`board sync`'s two steps on a pool pull request: a pool member's review asks for changes, the
    identity's reply answers it; then the identity's review asks again and the pool member's reply answers."""
    gh, board, run = live()
    run.ctx.cfg.roadmap.pool, run.ctx.cfg.roadmap.review_bot_logins = [OWNER, MEMBER], [APP]
    first = ai_review(11, "2026-12-01T09:00:00Z", MEMBER)
    gh.comments[PR].append(first)
    out, writes = run()
    assert ("POST", "['awaiting-author']") in writes and f"#{PR}: ai-found-no-errors removed (" in "\n".join(out)
    for job in board.jobs:
        job.state = "done" if job.kind == "gate" else job.state
    gh.comments[PR].append(gate_reply(12, "2026-12-01T10:00:00Z", APP, [first], head=H1))
    out, writes = run()
    assert writes[:2] == [("POST", "['awaiting-review']"), ("DELETE", "/awaiting-author")]
    assert ("POST", "['ai-found-no-errors']") in writes
    second = ai_review(13, "2026-12-02T09:00:00Z", APP)
    gh.comments[PR].append(second)
    out, writes = run()
    assert ("POST", "['awaiting-author']") in writes
    for job in board.jobs:
        job.state = "done" if job.kind == "gate" else job.state
    gh.comments[PR].append(gate_reply(14, "2026-12-02T10:00:00Z", MEMBER, [second], head=H1))
    out, writes = run()
    assert writes[:2] == [("POST", "['awaiting-review']"), ("DELETE", "/awaiting-author")]
    assert [j.id for j in board.jobs if j.kind == "gate"] == ["GATE-Foo~1", "GATE-Foo~2"]


# --- the login the token writes as -----------------------------------------------------------------------

@pytest.mark.parametrize("login", ["host-b-app[bot]", "review-app", ""])
def test_a_token_that_writes_as_a_login_the_project_does_not_list_never_writes(login):
    """Another host's App, a machine user named like the App's slug, or a login GitHub did not tell: the identity
    writes nothing and the operator writes everything, so no reply goes out under a login no host recognises
    (each would read as a review to answer, round after round); it is said once, with both logins."""
    own, app, said = Rec(), App(login), []
    made = Identity(own, app, logins={APP}, say=said.append, name="review identity")
    for n in (1, 2):
        made.write("POST", f"repos/{REPO}/issues/{PR}/comments", {"body": f"reply {n}"})
    made.cli_write("pr", "ready", str(PR), "--undo", "-R", REPO)
    assert app.writes == [] and len(own.writes) == 3
    assert len(said) == 1 and said[0].startswith("review identity: ") and APP in said[0]
    assert (login in said[0]) if login else ("could not be told" in said[0])
    # Its login listed (in any case): the identity writes, and nothing is said.
    own, app, said = Rec(), App("Review-App[bot]"), []
    made = Identity(own, app, logins={APP}, say=said.append)
    made.write("POST", f"repos/{REPO}/issues/{PR}/comments", {"body": "reply"})
    assert len(app.writes) == 1 and own.writes == [] and said == [] and made.refused == 0


def test_a_reply_of_a_host_whose_app_is_not_listed_goes_out_as_the_operator_and_answers_the_review():
    review = ai_review(11, "2026-12-01T09:00:00Z", MEMBER)
    own, app = ContentGH(comments={PR: [review]}), App("host-b-app[bot]")
    ctx = SimpleNamespace(cfg=cfg(), gh=own, operator=MEMBER, worker_id="bob-gate",
                          review_identity=Identity(own, app, logins={APP}, say=lambda line: None))
    reply = gate_reply(12, "2026-12-01T10:00:00Z", MEMBER, [review])
    Lane().comment_once(ctx, REPO, PR, reply["body"], lambda text: text == reply["body"], review=True)
    assert app.writes == [] and own.writes == [("POST", f"repos/{REPO}/issues/{PR}/comments", {"body": reply["body"]})]
    assert unanswered(ctx.cfg, OWNER, events(review, reply)) == []      # no round is filed for the reply


def test_the_login_a_token_writes_as_is_asked_once_per_token_and_named_as_rest_names_it(monkeypatch):
    now, tokens, probes = [1000.0], iter(["tok-1", "tok-2", "tok-3", "tok-4"]), []
    viewer = [{"__typename": "Bot", "login": "review-app"}]

    def run(argv, **kw):
        if argv[0] != "gh":                                             # the token command
            return SimpleNamespace(returncode=0, stdout=next(tokens) + "\n", stderr="")
        probes.append(kw["env"]["GH_TOKEN"])
        if viewer[0] is None:
            return SimpleNamespace(returncode=1, stdout="", stderr="HTTP 403: Resource not accessible by integration")
        return SimpleNamespace(returncode=0, stdout=json.dumps({"data": {"viewer": viewer[0]}}), stderr="")
    monkeypatch.setattr(ghmod.subprocess, "run", run)
    g = GH(token_command="print-app-token")
    g.clock = lambda: now[0]
    assert g.viewer() == APP and g.viewer() == APP and probes == ["tok-1"]      # GraphQL's Bot: REST's `[bot]`
    assert "tok-1" not in repr(g)                                                # the token is never shown
    now[0] += ghmod.TOKEN_SECONDS + 1
    viewer[0] = {"__typename": "User", "login": "review-app"}                   # an account named like the slug
    assert g.viewer() == "review-app" and probes == ["tok-1", "tok-2"]
    now[0] += ghmod.TOKEN_SECONDS + 1
    viewer[0] = None                                                             # the probe fails: not verified
    assert g.viewer() == "" and g.viewer() == "" and probes == ["tok-1", "tok-2", "tok-3"]
    now[0] += ghmod.TOKEN_SECONDS + 1
    viewer[0] = {"__typename": "Bot", "login": "review-app"}                    # the next token asks again
    assert g.viewer() == APP and probes[-1] == "tok-4"


def test_doctor_names_the_login_the_review_token_writes_as(tmp_path, monkeypatch):
    monkeypatch.setattr(config.Config, "state_dir", lambda self: tmp_path)
    found, read = {"login": "host-b-app[bot]", "refuse": False}, []

    def api(self, path, **kw):
        read.append((self.token_command, path))
        if found["refuse"]:
            raise GHError(f"GET {path}: HTTP 404: Not Found")
        return {}
    monkeypatch.setattr(GH, "viewer", lambda self: found["login"])
    monkeypatch.setattr(GH, "api", api)
    c = cfg(review_token_command="print-app-token")
    status, item, detail = cli.review_identity_row(c, GH())
    assert (status, item) == (cli.WARN, "review identity") and "host-b-app[bot]" in detail and APP in detail
    found["login"] = APP
    assert cli.review_identity_row(c, GH()) == (cli.OK, "review identity", f"writes as {APP} on {REPO}")
    assert read == [("print-app-token", f"repos/{REPO}")]                       # read with the App's token
    found["refuse"] = True                                                       # not installed there
    status, _item, detail = cli.review_identity_row(c, GH())
    assert status == cli.WARN and f"cannot read {REPO}" in detail
    assert cli.review_identity_row(cfg(), GH()) is None                          # no command, no row


# --- one App behind both commands, and the fallback ------------------------------------------------------

def test_one_command_for_both_identities_shares_one_writer_and_one_bucket(tmp_path, monkeypatch):
    monkeypatch.setattr(config.Config, "state_dir", lambda self: tmp_path)
    own = GH()
    c = cfg(review_token_command="print-app-token", board_token_command="print-app-token")
    b = cli._board(c, own)
    made = cli._review_identity(c, own, b)
    assert made.writer is b.writer and made.writer.throttle.path == tmp_path / "gh-writes-board.json"
    c.worker.board_token_command = "print-board-token"
    b = cli._board(c, own)
    made = cli._review_identity(c, own, b)
    assert made.writer is not b.writer and made.writer.throttle.path == tmp_path / "gh-writes-review.json"


def test_a_halted_or_paused_identity_is_not_asked_and_its_first_refusal_is_said_once():
    own, app, said = Rec(), Rec(), []
    app.halted, app.paused_until, app.clock = "gh api: HTTP 401: Bad credentials", 0.0, lambda: 1000.0
    made = Identity(own, app, say=said.append, name="review identity")
    made.write("POST", f"repos/{REPO}/issues/{PR}/comments", {"body": "one"})
    app.halted, app.paused_until = "", 2000.0
    made.cli_write("pr", "ready", str(PR), "--undo", "-R", REPO)
    assert app.writes == [] and len(own.writes) == 2 and made.refused == 2 and len(said) == 1
    app.paused_until = 0.0
    made.write("POST", f"repos/{REPO}/issues/{PR}/comments", {"body": "two"})
    assert len(app.writes) == 1
    own, app, said = Rec(), Rec(fail=GHError("gh api: HTTP 403: Resource not accessible by integration")), []
    made = Identity(own, app, say=said.append, name="review identity")
    for n in (1, 2):
        made.write("POST", f"repos/{REPO}/issues/{PR}/comments", {"body": str(n)})
    assert made.refused == 2 and len(said) == 1 and "Resource not accessible by integration" in said[0]


def test_a_token_command_that_failed_is_not_run_again_for_a_while(monkeypatch):
    runs, now = [], [1000.0]
    monkeypatch.setattr(ghmod.subprocess, "run",
                        lambda argv, **kw: runs.append(argv) or SimpleNamespace(returncode=1, stdout="", stderr=""))
    g = GH(token_command="print-app-token")
    g.clock = lambda: now[0]
    for _ in range(3):
        with pytest.raises(GHError, match="token command"):
            g._env()
    assert len(runs) == 1
    now[0] += ghmod.TOKEN_RETRY + 1
    with pytest.raises(GHError, match="token command: exit 1"):
        g._env()
    assert len(runs) == 2


# --- the hold file ---------------------------------------------------------------------------------------

class TwoPulls(ContentGH):
    """Open pull requests #905 (with the acceptance label) and #906, neither a draft; `gh` subcommands recorded."""

    def __init__(self, comments=None):
        super().__init__([node(905, H1, author=OWNER, labels=["ai-found-no-errors", "awaiting-review"]),
                          node(906, H1, author=OWNER, labels=["awaiting-review"])], comments=comments or {})

    def cli_write(self, *args):
        self.writes.append(("gh", *args))
        return ""


def held_sync(tmp_path, monkeypatch, hold, comments=None):
    """(the pull requests `board sync` converts back to draft, its log) with `hold-draft.txt` holding `hold`."""
    gh, c = TwoPulls(comments), cfg()
    c.prreview.enabled = True
    monkeypatch.setattr(intake, "open_roadmap_prs", lambda ctx: [
        {"pr": n, "name": name, "head": H1, "branch": f"roadmap/{name}", "owner": OWNER}
        for n, name in ((905, "Foo"), (906, "Bar"))])
    if hold is not None:
        (tmp_path / "hold-draft.txt").write_text(hold)
    ctx = SimpleNamespace(cfg=c, gh=gh, board=FakeBoard(), operator="board-bot", dry_run=False, state=tmp_path)
    out = intake.sync_pull_requests(ctx)
    return sorted(int(w[3]) for w in gh.writes if w[:3] == ("gh", "pr", "ready")), out


@pytest.mark.parametrize("hold, converted", [
    ("906\n", [906]),                       # the second pull request of the listing is held too
    ("905\n906\n", [905, 906]),
    ("  12 906\n", [906]),
    ("", []),
    (None, []),                             # no hold file
    ("9061\n90\n", []),                     # a number that holds another's digits holds nothing else
])
def test_each_pull_request_the_hold_file_names_goes_back_to_draft_and_no_other(tmp_path, monkeypatch, hold,
                                                                                 converted):
    assert held_sync(tmp_path, monkeypatch, hold)[0] == converted


def test_a_number_inside_another_pull_requests_error_text_holds_nothing(tmp_path, monkeypatch):
    error = note(2906113377, "2026-12-01T09:00:00Z", "3.4 is false for p = 2.", OUTSIDER)
    converted, out = held_sync(tmp_path, monkeypatch, "", comments={905: [error]})
    assert converted == [] and any(line.startswith("#905: ai-found-no-errors removed (") and "comment-2906113377"
                                   in line for line in out)


# --- an outside author's own answers ---------------------------------------------------------------------

def test_an_identitys_record_leaves_an_outside_authors_own_answers_acknowledging():
    """carol's pull request, adopted while carol was in the pool: bob's AI review and the gate round's reply with its
    record; carol has left the pool; reviewer1 comments; carol answers in her own words. The reply under a pool
    member's login is no reply on her pull request, and her answer acknowledges everything older; under the
    identity, where the reply is one, her answer must still acknowledge what came after it."""
    review = ai_review(11, "2026-12-01T09:00:00Z", MEMBER)
    later = note(13, "2026-12-02T09:00:00Z", "2.1 needs the ring to be noetherian.", OUTSIDER)
    answer = note(14, "2026-12-02T10:00:00Z", "Thanks: 2.1 now assumes the ring is noetherian (pushed).", "carol")
    for replier in (OWNER, APP):
        reply = gate_reply(12, "2026-12-01T10:00:00Z", replier, [review])
        assert unanswered(cfg(), "carol", events(review, reply, later, answer)) == [], replier
    reply = gate_reply(12, "2026-12-01T10:00:00Z", APP, [review])
    assert unanswered(cfg(), "carol", events(review, reply, later)) == ["comment-13"]   # the record answers the review
    # On a pool member's pull request the record ends answers by time, whichever login wrote it, as before.
    own_words = answer | {"user": {"login": OWNER}}
    for replier in (MEMBER, APP):
        reply = gate_reply(12, "2026-12-01T10:00:00Z", replier, [review])
        assert unanswered(cfg(), OWNER, events(review, reply, later, own_words)) == ["comment-13"], replier


# --- earlier tries across hosts --------------------------------------------------------------------------

def test_another_hosts_review_under_the_identity_does_not_stand_in_for_this_ones():
    """Host A (alice) posted the review of PRREVIEW-Foo~2 under the App and stopped; host B (bob) took the job and
    its agent accepts: B posts its own review. B's own earlier try (its worker and its verdict in the marker) is
    found under either login, whichever B writes under now, and so is a comment with the very text B posts."""
    job, head = review_job(41, 2, PR, H1, "claimed"), H1
    mine = review_body(job, head, "accepted", "bob-review", "Accepted.\n")

    def posts(thread, worker="bob-review", refused=False):
        own = ContentGH(comments={PR: thread})
        app = Rec(fail=GHError("HTTP 403: Resource not accessible by integration") if refused else None)
        ctx = SimpleNamespace(cfg=cfg(), gh=own, operator=MEMBER, worker_id=worker, review_identity=Identity(own, app))
        PRReviewLane().comment_once(ctx, REPO, PR, mine, lambda text: same_review(text, job.id, head), review=True)
        return len(app.writes) + len(own.writes)
    alices = note(11, "t", review_body(job, head, "needs_changes", "alice-review"), APP)
    assert posts([alices]) == 1
    assert posts([note(11, "t", review_body(job, head, "accepted", "alice-review", "Accepted too.\n"), APP)]) == 1
    assert posts([note(11, "t", review_body(job, head, "needs_changes", "alice-review"), OWNER)]) == 1
    earlier = review_body(job, head, "accepted", "bob-review", "Accepted; an earlier attempt's checks sentence.\n")
    for login in (APP, MEMBER):                     # B's earlier try, under the App or (refused) under bob
        for refused in (False, True):               # and B writing now under the App, or refused it
            assert posts([alices, note(12, "t", earlier, login)], refused=refused) == 0, (login, refused)
    assert posts([note(12, "t", review_body(job, head, "needs_changes", "bob-review"), APP)]) == 1   # another verdict
    assert posts([note(12, "t", mine, APP)], worker="carol-review") == 0      # the very text: nothing to add


# --- title and description edits, GraphQL-shaped authors, an edit of a mixed thread ----------------------

class PullText(Rec):
    """The roadmap repository's pull request #905 with its title and description."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.text = {"title": "Foo: first layers", "body": "Adds layers 1 and 2. " * 8 + "\n"}

    def api(self, path, paginate=False):
        assert path == f"repos/{REPO}/pulls/{PR}", path
        return dict(self.text)


REFUSED = GHError("gh api -X PATCH: HTTP 403: Resource not accessible by integration")


@pytest.mark.parametrize("refused", [False, True])
def test_a_repairs_title_and_description_are_written_under_the_identity(tmp_path, refused):
    own, app = PullText(), Rec(fail=REFUSED if refused else None)
    ctx = SimpleNamespace(cfg=cfg(), gh=own, wdir=tmp_path, review_identity=Identity(own, app))
    ws = SimpleNamespace(job_dir=tmp_path / "job", extra={"pr": PR})
    ws.job_dir.mkdir()
    (ws.job_dir / REPAIR_DESCRIPTION).write_text(json.dumps({"title": "Foo: layers 1 to 3",
                                                             "body": "Adds layers 1 to 3. " * 8 + "\n"}))
    job = new_job("PRREVIEW-Foo~2", inputs={"pr": PR, "head": H1, "owner": OWNER, "name": "Foo"})
    assert PRReviewLane().deliver_text(job, ctx, ws) == "title and description rewritten"
    [(method, path, payload)] = (own if refused else app).writes
    assert (method, path, payload["title"]) == ("PATCH", f"repos/{REPO}/pulls/{PR}", "Foo: layers 1 to 3")
    assert (app if refused else own).writes == []


@pytest.mark.parametrize("refused", [False, True])
def test_the_summary_block_is_written_under_the_identity(tmp_path, refused):
    hub = revision_hub(BODY)
    hub.dry_run, hub.fence = False, None
    app = Rec(fail=REFUSED if refused else None)
    ctx = context(hub, tmp_path)
    ctx.review_identity = Identity(hub, app)
    summary.refresh(ctx, [7], agent="claude", model="m", missing=True, launch=agent_writing(REV_TEXT))
    assert [(m, p) for m, p, _x in (hub if refused else app).writes] == [("PATCH", "repos/org/content/pulls/7")]
    assert (app if refused else hub).writes == []


def test_the_merge_order_paragraph_is_written_under_the_identity(tmp_path, monkeypatch):
    para = mergeorder.plan([{"pr": PR, "name": "Foo"}], {"Foo": ""}, ["Foo"], set(), {}, {str(PR): {}}, set())[PR]
    monkeypatch.setattr(lane_base, "open_roadmap_prs", lambda ctx: [{"pr": PR, "name": "Foo"}])
    monkeypatch.setattr(lane_base, "sibling_checkouts", lambda ctx, prs: [])
    monkeypatch.setattr(lane_base, "sibling_readmes", lambda state, active, prs: {"Foo": ""})
    monkeypatch.setattr(mergeorder, "paragraphs", lambda ctx, prs, readmes, order: {PR: para})
    monkeypatch.setattr(mergeorder, "_order", lambda ctx: ["Foo"])
    own, app = PullText(), Rec()
    ctx = SimpleNamespace(cfg=cfg(), gh=own, state=tmp_path, review_identity=Identity(own, app))
    assert mergeorder.refresh(ctx) == [f"#{PR} Foo: merge order updated"]
    # the port lane's paragraph of a pull request it has just opened
    assert PortLane().write_merge_order(ctx, PR, "Foo", own.text["body"], SimpleNamespace(paragraph=lambda n: para),
                                        ["Foo"]) == ""
    assert [(m, p) for m, p, _x in app.writes] == [("PATCH", f"repos/{REPO}/pulls/{PR}")] * 2 and own.writes == []
    assert all(x["body"].endswith(para + "\n") for _m, _p, x in app.writes)


@pytest.mark.parametrize("typename, listed", [("Bot", True), ("User", False)])
def test_graphql_shaped_authors_are_named_as_rest_names_them(live, monkeypatch, typename, listed):  # noqa: F811
    """`board sync` reads threads by GraphQL (`prbatch.PullReader`), which names an App's comment `{"__typename":
    "Bot", "login": "review-app"}`: it is the App's reply and answers the review. An account of a person named like
    the App's slug is not the App: its comment is another party's review."""
    shaped_from = test_prreview.pull_node

    def shaped(listed_, reviews, comments, inline):
        found = shaped_from(listed_, reviews, comments, inline)
        for c in found["comments"]["nodes"]:
            if c["author"]["login"].endswith("[bot]"):
                c["author"] = {"__typename": typename, "login": c["author"]["login"].removesuffix("[bot]")}
        return found
    monkeypatch.setattr(test_prreview, "pull_node", shaped)
    gh, _board, run = live()
    run.ctx.cfg.roadmap.pool, run.ctx.cfg.roadmap.review_bot_logins = [OWNER, MEMBER], [APP]
    first = ai_review(11, "2026-12-01T09:00:00Z", MEMBER)
    gh.comments[PR] += [first, gate_reply(12, "2026-12-01T10:00:00Z", APP, [first], head=H1)]
    out, writes = run()
    assert (("POST", "['awaiting-author']") in writes) is not listed, (out, writes)


def test_reformat_edits_a_mixed_thread_and_the_operator_edits_its_own_comments_the_app_is_refused():
    class Picky(Rec):
        """The App, refused (403) on the comments a person wrote, as GitHub may refuse an installation."""

        def write(self, method, path, payload=None):
            if method == "PATCH" and int(path.rsplit("/", 1)[1]) in (2, 5):
                raise GHError(f"gh api -X PATCH {path}: HTTP 403: Resource not accessible by integration")
            return super().write(method, path, payload)
    comments = threads()
    comments[13] = [posted(4, fixture("full-p2-p3"), login=APP)]      # #12 and #14: the operator's (carol) reviews
    gh, app = pulls_gh(comments), Picky()
    made = Identity(gh, app)
    ctx = SimpleNamespace(cfg=cfg(pool=("carol", "dave")), gh=gh, board=FakeBoard(), operator="carol",
                          dry_run=False, review_identity=made)
    reformat.run(ctx, write=True, report=lambda line: None, sleep=lambda s: None)
    assert [int(p.rsplit("/", 1)[1]) for _m, p, _x in app.writes] == [4]
    assert [int(p.rsplit("/", 1)[1]) for _m, p, _x in gh.writes] == [2, 5] and made.refused == 2


def test_the_latest_chore_record_of_the_head_decides_whichever_of_the_workers_logins_wrote_it():
    accepted = "Chore review of the pin bump: accepted.\n" + replies.chore_marker(H1, "accepted", "claude fable")
    refused = "Chore review of the pin bump: changes needed.\n" + replies.chore_marker(H1, "needs_changes", "claude")
    ctx = SimpleNamespace(cfg=cfg(), gh=None)
    for first, second in ((MEMBER, APP), (APP, MEMBER)):
        for older, newer, accepts in ((refused, accepted, True), (accepted, refused, False)):
            thread = [note(11, "2026-12-01T09:00:00Z", older, first), note(12, "2026-12-01T10:00:00Z", newer, second)]
            assert intake.chore_accepted(ctx, REPO, PR, H1, "a chore", ctx.cfg.prreview, {PR: thread},
                                         15)[0] is accepts, (first, second, accepts)


# --- reformat on a host without the identity; held logins ------------------------------------------------

def test_reformat_leaves_the_identitys_reviews_alone_on_a_host_that_does_not_write_under_it():
    comments = threads()
    comments[13] = [posted(4, fixture("full-p2-p3"), login=APP)]
    gh = pulls_gh(comments)
    ctx = SimpleNamespace(cfg=cfg(pool=("carol", "dave")), gh=gh, board=FakeBoard(), operator="carol", dry_run=False)
    lines = reformat.run(ctx, write=True, report=lambda line: None, sleep=lambda s: None)
    assert [int(p.rsplit("/", 1)[1]) for _m, p, _x in gh.writes] == [2, 5]
    assert any(f"is not ours ({APP})" in line for line in lines)


def test_after_a_reply_a_held_logins_comment_does_not_set_awaiting_author():
    class LabelsGH(Rec):
        def api(self, path, paginate=False):
            return [{"name": "awaiting-review"}]
    c = cfg()
    c.worker.held_logins = ["dave"]                     # answered by hand on this host
    ctx = SimpleNamespace(cfg=c, gh=LabelsGH())
    review = ai_review(11, "2026-12-01T09:00:00Z", MEMBER)
    held = note(13, "2026-12-01T11:00:00Z", "3.4 is still false for p = 3.", "dave")
    evts = events(review, gate_reply(12, "2026-12-01T10:00:00Z", APP, [review]), held)
    assert flip_labels(ctx, PR, evts, H2, OWNER, pr_answerers(c, OWNER)) == "awaiting-review"
    assert ctx.gh.writes == []
