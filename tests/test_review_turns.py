"""A pull request whose head moved, or whose last rounds ended, gets its review rounds early: a pass of
`board sync` takes the pull requests whose rounds are due first, the most recently pushed first, in slices
it finishes one after another, under a reviews lock it holds from its first read to its last write; a run
for one pull request (`board sync --reviews-only --pr N`) does the step for that pull request alone, or,
when a full pass holds the lock, asks that pass to do it."""

import copy
import errno
import json
import re
import subprocess
import threading
import time
from types import SimpleNamespace

import pytest

from tauceti_roadmap_worker import board as boardmod
from tauceti_roadmap_worker import boardpr, claims, cli, intake, layoutask, openroadmaps, prbatch, worker
from tauceti_roadmap_worker.gh import GHError, GHHalt, GHRateLimited, check_fence

from .fakes import FakeBoard, FakeGH, FakeIssuesGH, bot_context, example_config
from .test_attempt_fencing import local_claims
from .test_checkout import needs_git
from .test_intake_concurrency import board_args, run_context
from .test_prreview import (H1, H2, H3, REPO, SAME_TREES, ContentGH, aggregate_nodes, node, review_job, text_pr,
                            verdict_file, verdict_read)

LABEL = "ai-found-no-errors"
PROJECT = example_config().project.name
LOCK = intake.reviews_key(PROJECT)


def pushed(listed: dict, stamp: str) -> dict:
    """A listed pull request (`node`) whose head commit carries the date `stamp` (any text that sorts)."""
    return {**listed, "commits": {"nodes": [{"commit": {"oid": listed["headRefOid"], "committedDate": stamp}}]}}


def folder(name: str) -> tuple[str, ...]:
    return (f"TauCetiRoadmap/{name}/README.md",)


def context(gh, board=None, batch=None, state=None, **over):
    cfg = example_config()
    cfg.prreview.enabled = True
    cfg.prreview.text_per_run = 0
    if batch is not None:
        cfg.board.graphql_batch = batch
    for key, value in over.items():
        setattr(cfg.prreview, key, value)
    return SimpleNamespace(cfg=cfg, gh=gh, board=board if board is not None else FakeBoard(), operator="board-bot",
                           dry_run=False, **({"state": state} if state is not None else {}))


def run(gh, board=None, only=0, lock=None, batch=None, last_filed=None, **over):
    """One pass of the step (`only`: for that pull request alone; `lock`: the lock a full pass holds)."""
    ctx = context(gh, board, batch, **over)
    return intake.sync_pr_reviews(ctx, only=only, lock=lock, last_filed=last_filed), ctx.board


def created(board) -> list[tuple[str, int]]:
    return [(job.id, job.inputs["pr"]) for job, _state, _pre in board.created]


def lease(owner: str, ttl: int = 3600) -> dict:
    at = int(time.time())
    return {"owner": owner, "acquired_at": at, "expires_at": at + ttl}


def wait_until(seen) -> None:
    """Waits (at most five seconds of real time) until `seen()` holds: what a heartbeat thread does meanwhile."""
    deadline = time.monotonic() + 5
    while not seen() and time.monotonic() < deadline:
        time.sleep(0.01)


def fenced(gh) -> bool:
    """Whether `gh`'s fence refuses the next write."""
    try:
        check_fence(gh)
    except claims.LeaseLost:
        return True
    return False


class Leases:
    """The lease refs of the board repository by key, as `claims.Claims` reads and writes them, for the run
    `owner`. `log` records every acquisition, renewal and release; `unreadable` listings fail; a deletion
    of a key in `refused` is refused, and a key in `unwritable` cannot be written. `on_list` is called
    at each listing, ahead of it (what the other runs do meanwhile). Each lease written (by this fake or
    by a test, into `leases`) has an oid of its own (`oid`). `now`: the clock leases expire by. A release
    with a record leaves an expired lease that carries it, and an acquisition keeps the lease it replaced
    (`replaced`), as `claims.Claims` does."""

    def __init__(self, owner: str, leases: dict | None = None, log: list | None = None, now=time.time):
        self.owner, self.leases, self.log = owner, dict(leases or {}), log if log is not None else []
        self.unreadable, self.refused, self.unwritable, self.on_list, self.listings = 0, set(), set(), None, 0
        self.now, self.seen, self.written, self.replaced = now, {}, 0, {}

    def oid(self, key):
        held = self.leases[key]
        if key not in self.seen or self.seen[key][0] is not held:
            self.written += 1
            self.seen[key] = (held, f"oid-{self.written}")
        return self.seen[key][1]

    def refs(self, prefix):
        self.listings += 1
        if self.on_list:
            self.on_list(self.listings)
        if self.unreadable:
            self.unreadable -= 1
            raise subprocess.CalledProcessError(128, "git ls-remote")
        return {k: self.oid(k) for k in sorted(self.leases) if k.startswith(prefix)}

    def live_keys(self, prefix):
        return list(self.refs(prefix))

    def read(self, key):
        return self.leases.get(key)

    def acquire(self, key, ttl=claims.JOB_TTL, extra=None, longest=0):
        if key in self.unwritable:
            return claims.ERROR
        held = self.leases.get(key)
        if claims.held_by_other(held, self.owner, int(self.now())):
            return claims.HELD
        at = int(self.now())
        self.leases[key] = {"owner": self.owner, "acquired_at": at, "expires_at": at + ttl, **(extra or {})}
        self.replaced[key] = held
        self.log.append(("acquire", key, ttl))
        return claims.ACQUIRED

    def renew(self, key, ttl=claims.JOB_TTL):
        self.log.append(("renew", key, ttl))
        return claims.ACQUIRED if (self.leases.get(key) or {}).get("owner") == self.owner else claims.HELD

    def release(self, key, force=False, expect=None, record=None):
        self.log.append(("release", key))
        held = self.leases.get(key)
        if expect is not None and (held is None or self.oid(key) != expect):
            return False
        if held and (force or held["owner"] == self.owner) and key not in self.refused:
            if record is None:
                del self.leases[key]
            else:
                self.leases[key] = {**held, "expires_at": 0, "handed_over": record}
            return True
        return False


class Logged(FakeBoard):
    """A board whose creations go to a shared log (`("file", pull request, job id)`); `fail_at`: the creation
    that fails, counted from 1."""

    def __init__(self, log: list, jobs=(), fail_at: int = 0):
        super().__init__(jobs=list(jobs))
        self.log, self.fail_at = log, fail_at

    def create(self, job, state="available", preamble=""):
        if len(self.created) + 1 == self.fail_at:
            raise GHError("POST issues: HTTP 502")
        self.log.append(("file", job.inputs["pr"], job.id))
        return super().create(job, state, preamble)


class Watched(ContentGH):
    """The content repository, with a log of the batch reads of pull requests (`("read", numbers)`), of the
    listings (`("listing",)`) and of the reads by number (`("by number", numbers)`); `fail_numbers`: a read by number that fails; `on_number`:
    called at each read by number, and `on_read` at each batch read (what happens meanwhile)."""

    def __init__(self, nodes, log: list, **kw):
        super().__init__(nodes, **kw)
        self.log, self.fail_numbers, self.on_number, self.on_read = log, False, None, None

    def graphql(self, query, **variables):
        numbers = sorted(int(n) for n in re.findall(r"p(\d+): pullRequest", query))
        if "fragment PullFields" in query:
            self.log.append(("read", numbers))
            if self.on_read:
                self.on_read()
        elif "pullRequests(states: OPEN" in query:
            self.log.append(("listing",))
        elif "{ state " in query:
            self.log.append(("by number", numbers))
            if self.on_number:
                self.on_number()
            if self.fail_numbers:
                raise GHError("graphql: 502")
        return super().graphql(query, **variables)


# --- the order of a pass ---------------------------------------------------------------------------------

def test_the_listing_gives_the_date_of_the_head_commit():
    elsewhere = {**node(8, H3), "commits": {"nodes": [{"commit": {"oid": H1, "committedDate": "stamp-9"}}]}}
    gh = ContentGH([pushed(node(4, H1), "stamp-2"), node(6, H2), elsewhere])
    found = {e["pr"]: e["pushed"] for e in openroadmaps.inventory(gh, REPO, ("TauCetiRoadmap",))}
    assert found == {4: "stamp-2", 6: "", 8: ""}         # none given, or given for another commit than the head
    assert "commits(last: 1)" in openroadmaps.QUERY


def test_a_pull_request_is_read_by_its_number_with_what_the_listing_gives():
    gh = ContentGH([pushed(node(4, H1), "stamp-2"), node(6, H2)],
                   pulls={8: {"number": 8, "state": "closed", "head": {"sha": H1}}})
    found = openroadmaps.inventory(gh, REPO, ("TauCetiRoadmap",), numbers=[8, 4, 10])
    assert [(e["pr"], e["head"], e["pushed"], e["roadmaps"]) for e in found] == [(4, H1, "stamp-2", ["Foo"])]
    assert gh.number_queries == 1 and gh.listings == 0          # one query, and not the listing of them all
    assert "commits(last: 1)" in openroadmaps.by_number([4]) and "state" in openroadmaps.by_number([4])


def test_the_pull_requests_whose_rounds_are_due_come_first_the_most_recently_pushed_first():
    ctx = context(ContentGH())

    def entry(number, head, stamp=""):
        return {"pr": number, "head": head, "pushed": stamp, "author": "carol"}
    listed = [entry(3, H1, "stamp-5"), entry(5, H2, "stamp-1"), entry(7, H1, "stamp-9"), entry(9, H2, "stamp-3"),
              entry(11, H2), entry(13, H1, "stamp-8"), entry(15, H2, "stamp-2"), entry(17, H2, "stamp-7"),
              entry(19, H1, "stamp-1")]
    filed = {e["pr"]: {"Foo": "modified"} for e in listed}
    filed[13] = filed[15] = filed[17] = {}               # a chore, and two approved heads: no round filed
    jobs = [review_job(40, 1, 3, H1, "done"),             # #3: its head is reviewed, and accepted
            review_job(41, 1, 7, H1, "claimed"),          # #7: the round of its head is under way
            review_job(42, 1, 9, H1, "done"),             # #9: the head moved since its last round
            review_job(43, 1, 11, H1, "claimed"),         # #11: a round of an earlier head is still under way
            review_job(44, 1, 15, H1, "available"),       # #15: an untaken round of an earlier head, to close
            review_job(45, 1, 17, H1, "done")]            # #17: nothing to close
    texts = verdict_file(jobs[0], "accepted", H1)
    # #5 and #19: no round yet, pushed at the same time (the older pull request first)
    order = [e["pr"] for e in intake.pass_order(ctx, listed, filed, jobs, texts)]
    assert order == [9, 15, 5, 19, 3, 7, 11, 13, 17]


def test_a_round_is_due_on_every_condition_that_files_one():
    ctx = context(ContentGH())
    entry, folders = {"pr": 5, "head": H1}, {"Foo": "modified"}

    def due(jobs, texts=None, settled=False, filed=folders):
        return intake.rounds_due(ctx, entry, filed, jobs, texts or {}, settled)
    first = review_job(40, 1, 5, H1, "done")
    assert due([]) and due([review_job(40, 1, 5, H2, "done")])                  # no round of the head yet
    assert not due([first], verdict_file(first, "accepted", H1))                # reviewed and accepted
    assert not due([review_job(40, 1, 5, H2, "claimed")])                       # a round under way: left to finish
    # A pass before the final review that asked for nothing: the final review reads the same head, whatever
    # its verdict says (here, none is on the board).
    passed = review_job(40, 1, 5, H1, "done")
    passed.inputs["pre"] = True
    assert due([passed], dict.fromkeys(verdict_file(passed, "accepted", H1)))
    assert not due([first], dict.fromkeys(verdict_file(first, "accepted", H1)))     # (a review with no verdict)
    # A review that does not accept it: a dispute may follow, unless the label is on.
    assert due([first], verdict_file(first, "needs_changes", H1))
    assert not due([first], verdict_file(first, "needs_changes", H1), settled=True)
    assert due([first])                                                         # its verdict is not read yet
    # A round for a rewritten text: another one while its verdict records the text it read, up to TEXT_ROUNDS.
    rewrite = review_job(41, 2, 5, H1, "done")
    rewrite.inputs["text_rereview"] = True
    assert due([first, rewrite], verdict_read(rewrite, "needs_changes", H1, "text-1"))
    assert not due([first, rewrite], verdict_file(rewrite, "needs_changes", H1))
    more = [review_job(41 + n, 2 + n, 5, H1, "done") for n in range(intake.TEXT_ROUNDS)]
    for job in more:
        job.inputs["text_rereview"] = True
    assert not due([first, *more], verdict_read(more[-1], "needs_changes", H1, "text-1"))
    # An untaken round of another head is closed, whatever is filed for the pull request.
    assert due([review_job(40, 1, 5, H2, "available")], filed={})
    assert not due([], filed={})


def test_per_run_goes_to_a_final_review_due_at_an_unchanged_head_before_older_pushes():
    passed = review_job(40, 1, 5, H1, "done")             # #5: a pass that asked for nothing, at its head
    passed.inputs["pre"] = True
    moved = review_job(41, 1, 9, H1, "done", name="Bar")   # #9: its head moved since its round
    reviewed = review_job(42, 1, 3, H1, "done", name="Baz")   # #3: reviewed and accepted, pushed last
    nodes = [pushed(node(3, H1, paths=folder("Baz")), "stamp-9"), pushed(node(5, H1), "stamp-5"),
             pushed(node(9, H2, paths=folder("Bar")), "stamp-3")]
    files = {**verdict_file(moved, "accepted", H1), **verdict_file(reviewed, "accepted", H1)}    # (#5's pass: none)
    out, board = run(ContentGH(nodes, files=files), FakeBoard(jobs=[passed, moved, reviewed]), per_run=1)
    assert created(board) == [("PRREVIEW-Foo~2", 5)]
    assert "1 review job(s) wait ([prreview] per_run = 1)" in out


def test_a_pass_finishes_each_slice_before_it_reads_the_next():
    log: list = []
    nodes = [pushed(node(n, H2, paths=folder(f"R{n}")), stamp) for n, stamp in ((5, "s1"), (7, "s3"), (9, "s2"))]
    run(Watched(nodes, log), Logged(log), batch=1)
    assert [e for e in log if e[0] in ("read", "file")] == [("read", [7]), ("file", 7, "PRREVIEW-R7~1"), ("read", [9]), ("file", 9, "PRREVIEW-R9~1"),
                   ("read", [5]), ("file", 5, "PRREVIEW-R5~1")]


# --- a push during a pass --------------------------------------------------------------------------------

class PushedGH(ContentGH):
    """The pull requests change right after the listing: `after` holds them as they are then (`closed`:
    those closed then)."""

    def __init__(self, nodes, after, closed=(), **kw):
        super().__init__(nodes, **kw)
        self.after, self.closed = after, set(closed)

    def graphql(self, query, **variables):
        answer = super().graphql(query, **variables)
        if "pullRequests(states: OPEN" in query:
            self.nodes = [self.after.get(n["number"], n) for n in self.nodes]
        if "fragment PullFields" in query:
            for n in self.closed:
                if f"p{n}" in answer["repository"]:
                    answer["repository"][f"p{n}"]["state"] = "CLOSED"
        return answer


def test_a_pull_request_that_moves_during_a_pass_is_left_to_the_next_run():
    # #21 is listed at H2, labelled, with an untaken round of H1; it is pushed to H3 right after the listing.
    jobs = [review_job(40, 1, 21, H1, "available"), review_job(41, 1, 22, H1, "done", name="Bar")]
    nodes = [node(21, H2, labels=[LABEL]), node(22, H2, paths=folder("Bar"))]
    gh = PushedGH(nodes, {21: node(21, H3, labels=[LABEL])})
    out, board = run(gh, FakeBoard(jobs=jobs))
    assert out == [f"#21: left to the next run (its head moved to {H3[:7]} since this run listed it)",
                   "#22: PRREVIEW-Bar~2 created"]
    # no round closed as "at H2", no label taken off for the listing's head, no round filed for it
    assert board.states == [] and jobs[0].state == "available" and gh.writes == []
    assert created(board) == [("PRREVIEW-Bar~2", 22)]
    # Its label taken off, or the pull request closed, since the listing: the same.
    gh = PushedGH([node(21, H1, labels=[LABEL])], {21: node(21, H1)})
    out, board = run(gh, FakeBoard(jobs=[review_job(40, 1, 21, H1, "done")]))
    assert out == [f"#21: left to the next run ({LABEL} was taken off since this run listed it)"]
    gh = PushedGH([node(21, H2)], {}, closed=[21])
    out, board = run(gh, FakeBoard(jobs=[review_job(40, 1, 21, H1, "available")]))
    assert out == ["#21: left to the next run (it was closed since this run listed it)"] and board.states == []


def test_an_aggregate_that_moves_or_whose_member_moves_during_a_pass_is_not_labelled():
    foo, bar = review_job(41, 1, 12, H1, "done"), review_job(42, 1, 13, H2, "done", name="Bar")
    files = {**verdict_file(foo, "accepted", H1), **verdict_file(bar, "accepted", H2)}
    moved_member = {13: node(13, H3, paths=[("TauCetiRoadmap/Bar/README.md", "ADDED")], labels=[LABEL])}
    gh = PushedGH(aggregate_nodes(), moved_member, files=files, trees=SAME_TREES)
    out, _board = run(gh, FakeBoard(jobs=[foo, bar]), aggregate_prs=[99])
    assert not [w for w in gh.writes if "/issues/99/" in w[1]]
    assert "#99: ai-found-no-errors not checked (aggregate: 1 of 2 roadmap folders could not be compared with their " \
           "members)" in out
    gh = PushedGH(aggregate_nodes(), {99: node(99, H1, paths=[("TauCetiRoadmap/Foo/README.md", "ADDED")])},
                  files=files, trees=SAME_TREES)
    out, _board = run(gh, FakeBoard(jobs=[foo, bar]), aggregate_prs=[99])
    assert f"#99: left to the next run (its head moved to {H1[:7]} since this run listed it)" in out
    assert not [w for w in gh.writes if "/issues/99/" in w[1]]


# --- the step for one pull request ---------------------------------------------------------------------------

def test_a_run_for_one_pull_request_does_the_step_for_it_alone():
    other = review_job(41, 1, 7, H1, "available", name="Bar")
    board = FakeBoard(jobs=[review_job(40, 1, 5, H1, "done"), other])
    log: list = []
    gh = Watched([node(5, H2, labels=[LABEL]), node(7, H2, paths=folder("Bar"))], log)
    out, board = run(gh, board, only=5)
    assert out == [f"#5: {LABEL} removed (head moved)", "#5: PRREVIEW-Foo~2 created"]
    assert created(board) == [("PRREVIEW-Foo~2", 5)] and board.created[0][0].inputs["head"] == H2
    assert [(verb, path) for verb, path, _ in gh.writes] == [("DELETE", f"repos/{REPO}/issues/5/labels/{LABEL}")]
    assert board.states == [] and other.state == "available"          # #7 is a full pass's
    assert ("by number", [5]) in log and ("listing",) not in log        # read by its number, not listed
    # A pull request the listing does not show: its untaken rounds are closed, nobody else's.
    gone, kept = review_job(42, 1, 9, H1, "available", name="Baz"), review_job(43, 1, 11, H1, "available", name="Qux")
    gh = ContentGH([node(5, H2)], pulls={9: {"number": 9, "state": "closed", "head": {"sha": H1}},
                                         11: {"number": 11, "state": "closed", "head": {"sha": H1}}})
    out, board = run(gh, FakeBoard(jobs=[gone, kept]), only=9)
    assert out == ["#9: not among the open roadmap pull requests", "#9: PRREVIEW-Baz~1 superseded"]
    assert board.states == [("PRREVIEW-Baz~1", "done")] and board.created == []
    # An aggregate is a full pass's: its label follows its members.
    out, board = run(ContentGH(aggregate_nodes()), only=99, aggregate_prs=[99])
    assert out == ["#99: not handled alone (an aggregate: its label follows its members, which a full pass reads)"]
    assert board.created == []


def test_a_run_for_one_pull_request_reads_its_own_layout_request_alone(tmp_path):
    asked = {"needs": {"Foo": ["order"]}}
    layoutask.save(tmp_path, {"5": {"head": H1, **asked}, "7": {"head": H1, **asked}})
    gh = ContentGH([node(5, H1)], blobs="unread")
    ctx = context(gh, FakeBoard(jobs=[review_job(40, 1, 5, H1, "done")]), state=tmp_path)
    intake.sync_pr_reviews(ctx, only=5)
    assert set(layoutask.load(tmp_path)) == {"5", "7"}         # #7 (not open) is not this run's to drop
    out = intake.sync_pr_reviews(ctx)
    assert "#7: layout request dropped (the pull request is no longer open)" in out
    assert set(layoutask.load(tmp_path)) == {"5"}


# --- a full pass does the step for the runs that wait ---------------------------------------------------------

def ask(number: int, host: str) -> str:
    """The request of the run for #number on `host`."""
    return intake.turn_key(PROJECT, number, f"intake:{host} for #{number}")


def asking(leases, at: int, key: str, owner: str = "intake:host-1 for #12"):
    """`on_list` for `leases`: the request `key` appears ahead of the listing `at`."""
    def hook(listing):
        if listing == at:
            leases.leases[key] = lease(owner, 600)
    return hook


@pytest.fixture
def every_look(monkeypatch):
    """A pass looks for the runs that wait ahead of every slice."""
    monkeypatch.setattr(intake, "TURN_CHECK", 0.0)
    monkeypatch.setattr(intake.time, "sleep", lambda s: pytest.fail("the pass waited"))


def test_a_full_pass_does_the_step_for_a_run_that_asks_and_only_then_deletes_its_request(every_look):
    log: list = []
    key = ask(12, "host-1")
    nodes = [pushed(node(12, H2), "s9"), pushed(node(7, H2), "s5"), pushed(node(5, H2, paths=folder("Baz")), "s1")]
    gh = Watched(nodes, log)
    leases = Leases("intake:run-3", log=log)

    def push_and_ask(listing):
        if listing == 3:            # after the first slice: #12 is pushed again, and its run asks
            gh.nodes[0] = pushed(node(12, H3), "s10")
            leases.leases[key] = lease("intake:host-1 for #12", 600)
    leases.on_list = push_and_ask
    jobs = [review_job(40, 1, 12, H1, "done"), review_job(41, 2, 7, H1, "done")]
    out, board = run(gh, Logged(log, jobs), lock=leases, batch=1)
    # #12 at H2 in the first slice; then, for its run, at H3: its untaken round of H2 closed (the step done for
    # the run counts the rounds this pass filed) and one filed; then #7, numbered past it, and #5.
    assert created(board) == [("PRREVIEW-Foo~3", 12), ("PRREVIEW-Foo~4", 12), ("PRREVIEW-Foo~5", 7),
                              ("PRREVIEW-Baz~1", 5)]
    assert board.states == [("PRREVIEW-Foo~3", "done")] and "#12: done for the run that asked for it" in out
    # The request is deleted after the step done for it, which read #12 after the request was listed.
    events = [e for e in log if e[0] in ("by number", "file", "release")]
    assert events == [("file", 12, "PRREVIEW-Foo~3"), ("by number", [12]), ("file", 12, "PRREVIEW-Foo~4"),
                      ("release", key), ("file", 7, "PRREVIEW-Foo~5"), ("file", 5, "PRREVIEW-Baz~1")]
    assert key not in leases.leases
    # The pass never gave up the lock: it neither took nor released it.
    assert [e for e in log if LOCK in e] == []
    assert [e[1] for e in log if e[0] == "read"] == [[12], [12], [7], [5]]


def test_a_request_written_while_the_step_is_done_gets_a_step_of_its_own(every_look):
    log: list = []
    first, second = ask(12, "host-1"), ask(12, "host-2")
    gh = Watched([node(12, H2)], log)
    leases = Leases("intake:run-3", {first: lease("intake:host-1 for #12")}, log=log)
    gh.on_number = lambda: leases.leases.setdefault(second, lease("intake:host-2 for #12"))
    out, _board = run(gh, FakeBoard(jobs=[review_job(40, 1, 12, H1, "done")]), lock=leases)
    events = [e for e in log if e[0] in ("by number", "release")]
    assert events == [("by number", [12]), ("release", first), ("by number", [12]), ("release", second)]
    assert out.count("#12: done for the run that asked for it") == 2 and leases.leases == {}


def test_a_request_whose_step_fails_stays_for_its_run_and_is_not_tried_again_in_that_pass(every_look):
    log: list = []
    key = ask(12, "host-1")
    gh = Watched([node(12, H2), node(7, H2, paths=folder("Bar"))], log)
    gh.fail_numbers = True
    leases = Leases("intake:run-3", {key: lease("intake:host-1 for #12")}, log=log)
    out, board = run(gh, FakeBoard(), lock=leases, batch=1)
    assert out[0] == "#12: not done for the run that asked for it (GitHub did not answer: graphql: 502); left to that run"
    assert key in leases.leases and ("release", key) not in log
    assert [e for e in log if e[0] == "by number"] == [("by number", [12])] and leases.listings == 4
    # the pass itself goes on: #12 and #7 from its own listing
    assert sorted(created(board)) == [("PRREVIEW-Bar~1", 7), ("PRREVIEW-Foo~1", 12)]


def test_a_request_whose_deletion_is_refused_is_answered_once(every_look):
    log: list = []
    key = ask(12, "host-1")
    gh = Watched([node(12, H2), node(7, H2, paths=folder("Bar"))], log)
    leases = Leases("intake:run-3", {key: lease("intake:host-1 for #12")}, log=log)
    leases.refused.add(key)
    out, _board = run(gh, FakeBoard(), lock=leases, batch=1)
    assert [e for e in log if e[0] == "by number"] == [("by number", [12])]
    assert out.count("#12: done for the run that asked for it") == 1
    assert log.count(("release", key)) == leases.listings == 4       # tried again at every look


def test_a_look_that_fails_is_no_answer(every_look):
    log: list = []
    key = ask(12, "host-1")
    gh = Watched([node(7, H2, paths=folder("Bar")), node(12, H2)], log)
    leases = Leases("intake:run-3", {key: lease("intake:host-1 for #12")}, log=log)
    leases.unreadable = 1
    out, _board = run(gh, FakeBoard(), lock=leases, batch=1)
    assert out[0] == ("pull-request reviews: the requests for a turn not read (Command 'git ls-remote' returned "
                      "non-zero exit status 128.); looked for again later")
    assert "#12: done for the run that asked for it" in out and key not in leases.leases


def test_the_request_of_a_run_that_is_gone_is_answered_once_and_nobody_waits(every_look):
    log: list = []
    key = ask(12, "host-1")
    gh = Watched([node(12, H2)], log)
    leases = Leases("intake:run-3", {key: lease("intake:host-1 for #12", ttl=-60)}, log=log)    # expired
    out, board = run(gh, FakeBoard(), lock=leases)
    assert "#12: done for the run that asked for it" in out and leases.leases == {}
    assert [e for e in log if e[0] == "by number"] == [("by number", [12])] and created(board) == [("PRREVIEW-Foo~1", 12)]


def test_a_pull_request_done_for_its_run_counts_for_nothing_else_in_the_pass(every_look):
    # #12 is accepted and its text changed since its review: the pass's first slice puts it among the checks of
    # the text; then its run asks, and the step done for it files that check. The pass files no second one.
    done = review_job(40, 1, 12, H1, "done")
    pulls = text_pr(12, body="It builds Foo and Bar.\n")
    files = verdict_read(done, "accepted", H1, "an-older-text")
    key = ask(12, "host-1")
    leases = Leases("intake:run-3")
    leases.on_list = asking(leases, 4, key)        # at the look that follows the last slice
    nodes = [node(12, H1, labels=[LABEL]), node(7, H2, paths=folder("Bar"))]
    out, board = run(ContentGH(nodes, pulls=pulls, files=files), FakeBoard(jobs=[done]), lock=leases, batch=1,
                     text_per_run=10)
    assert "#12: done for the run that asked for it" in out
    checks = [job for job, _s, _p in board.created if job.inputs.get("text_check")]
    assert [(job.id, job.inputs["pr"]) for job in checks] == [("PRREVIEW-Foo~2", 12)]
    # An aggregate whose member had its step done for its run is left as it is for this pass.
    foo, bar = review_job(41, 1, 12, H1, "done"), review_job(42, 1, 13, H2, "done", name="Bar")
    files = {**verdict_file(foo, "accepted", H1), **verdict_file(bar, "accepted", H2)}
    gh = ContentGH(aggregate_nodes(labels=[LABEL]), files=files, trees=SAME_TREES)
    leases = Leases("intake:run-3", {ask(13, "host-1"): lease("intake:host-1 for #13")})
    out, _board = run(gh, FakeBoard(jobs=[foo, bar]), lock=leases, aggregate_prs=[99])
    assert "#13: done for the run that asked for it" in out and not [w for w in gh.writes if "/issues/99/" in w[1]]
    # A pull request done for its run at the start is not read again by the pass, and the round filed for it
    # counts for the numbering of the pass's own, though the board's listing does not show it yet.
    log: list = []
    gh = Watched([node(12, H2), node(7, H2)], log)
    leases = Leases("intake:run-3", {ask(12, "host-1"): lease("intake:host-1 for #12")})
    _out, board = run(gh, FakeBoard(), lock=leases, batch=1)
    assert [e for e in log if e[0] == "read"] == [("read", [12]), ("read", [7])]      # the step's own, then #7's
    assert created(board) == [("PRREVIEW-Foo~1", 12), ("PRREVIEW-Foo~2", 7)]


# --- the lock -------------------------------------------------------------------------------------------------

def test_the_namespace_listing_that_fails_raises():
    lock = claims.Claims(repo="o/board", gitdir=SimpleNamespace(), owner="intake:run-3", operator="", project="P")
    lock.ensure_repo = lambda: None
    lock._git = lambda *args, stdin=None: subprocess.CompletedProcess(args, 128, "", "fatal: unable to access")
    with pytest.raises(subprocess.CalledProcessError):
        lock.live_keys("roadmap/P/board/reviews-turn/")
    assert intake.request_standing(lock, ask(12, "host-1")) is None
    lock._git = lambda *args, stdin=None: subprocess.CompletedProcess(args, 0, "", "")
    assert lock.live_keys("roadmap/P/board/reviews-turn/") == [] and intake.request_standing(lock, "k") is False


def test_a_full_pass_waits_for_a_run_for_one_pull_request_that_holds_the_lock(monkeypatch):
    cfg = example_config()
    leases = Leases("intake:run-3", {LOCK: lease("intake:host-1 for #12", intake.SINGLE_TTL)})
    clock, slept, ran = [0.0], [], []

    def sleep(seconds):
        slept.append(seconds)
        clock[0] += seconds
        if len(slept) == 2:
            del leases.leases[LOCK]             # that run is done

    def step(ctx, only=0, lock=None, out=None, settle=0.0, last_filed=None):
        ran.append((lock.leases[LOCK]["owner"], lock is leases, settle))      # (the lock, for the runs that ask)
        out.append("#7: ai-found-no-errors added")
        return out
    monkeypatch.setattr(intake, "sync_pr_reviews", step)
    ctx = run_context(cfg)
    assert intake.locked_pr_reviews(ctx, leases, clock=lambda: clock[0], sleep=sleep) == ["#7: ai-found-no-errors added"]
    # (taken from another run: the board is read once that run's last rounds have had `SETTLE` to show)
    assert slept == [intake.TURN_POLL] * 2 and ran == [("intake:run-3", True, intake.SETTLE)]
    assert [e[:2] for e in leases.log if e[0] != "renew"] == [("acquire", LOCK), ("release", LOCK)]
    # Still held after SINGLE_HOLD seconds (a lease that does not run out meanwhile): left to that run.
    leases = Leases("intake:run-3", {LOCK: lease("intake:host-1 for #12")})
    clock[0], slept[:] = 0.0, []

    def bounded(seconds):
        slept.append(seconds)
        clock[0] += seconds
        if clock[0] > 2 * intake.SINGLE_HOLD:
            pytest.fail("the pass waited past SINGLE_HOLD")
    [line] = intake.locked_pr_reviews(ctx, leases, clock=lambda: clock[0], sleep=bounded)
    assert line.startswith("pull-request reviews already running (intake:host-1 for #12, since ") and len(ran) == 1
    assert sum(slept) == intake.SINGLE_HOLD and leases.log == []
    # A run for one pull request that died: its lease runs out after SINGLE_TTL, and the pass takes the lock at
    # once, reading the board with no wait.
    leases = Leases("intake:run-3", {LOCK: lease("intake:host-1 for #12", -1)})
    assert intake.locked_pr_reviews(ctx, leases, sleep=lambda s: pytest.fail("waited")) == ["#7: ai-found-no-errors added"]
    assert ran[-1] == ("intake:run-3", True, 0.0)
    # A full pass that holds it: left to that pass at once.
    leases = Leases("intake:run-3", {LOCK: lease("intake:run-9")})
    [line] = intake.locked_pr_reviews(ctx, leases, sleep=lambda s: pytest.fail("waited"))
    assert line.endswith("; left to that run")


def test_a_reviews_only_pass_waits_for_a_run_for_one_pull_request_that_holds_the_lock(monkeypatch, capsys):
    cfg = example_config()
    cfg.prreview.enabled = True
    leases, ran, slept = Leases("intake:run-3", {LOCK: lease("intake:host-1 for #12", intake.SINGLE_TTL)}), [], []
    monkeypatch.setattr(intake, "board_lock", lambda cfg, ctx, pr=0: leases)

    def step(ctx, only=0, lock=None, out=None, settle=0.0, last_filed=None):
        ran.append((lock, settle))
        out.append("#7: ai-found-no-errors added")
        return out
    monkeypatch.setattr(intake, "sync_pr_reviews", step)
    monkeypatch.setattr(cli.time, "sleep", lambda s: (slept.append(s), leases.leases.pop(LOCK)))
    assert cli.board_run(board_args("sync", "--reviews-only", "--yes"), cfg, run_context(cfg)) == 0
    first, label = capsys.readouterr().out.splitlines()
    assert first.startswith("pull-request reviews already running (intake:host-1 for #12, since ")
    assert first.endswith(f"; waiting up to {intake.SINGLE_HOLD} s for it") and label == "#7: ai-found-no-errors added"
    assert slept == [cli.REVIEWS_LOCK_POLL] and ran == [(leases, intake.SETTLE)]
    # A lock found free at the first try, which no run handed over: the board is read at once.
    del leases.leases[LOCK]
    assert cli.board_run(board_args("sync", "--reviews-only", "--yes"), cfg, run_context(cfg)) == 0
    assert ran[-1] == (leases, 0.0)
    # Held by a run for one pull request past SINGLE_HOLD (a lease that does not run out meanwhile): left to it.
    leases.leases[LOCK] = lease("intake:host-1 for #12")
    clock = [0.0]

    def bounded(seconds):
        slept.append(seconds)
        clock[0] += seconds
        if clock[0] > 2 * intake.SINGLE_HOLD:
            pytest.fail("the pass waited past SINGLE_HOLD")
    monkeypatch.setattr(cli.time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(cli.time, "sleep", bounded)
    capsys.readouterr()
    assert cli.board_run(board_args("sync", "--reviews-only", "--yes"), cfg, run_context(cfg)) == 0
    assert clock[0] == intake.SINGLE_HOLD and len(ran) == 2
    assert capsys.readouterr().out.splitlines()[-1].endswith("; left to that run")


def test_a_full_pass_renews_the_reviews_lock_and_writes_nothing_once_either_lock_is_lost(monkeypatch):
    monkeypatch.setattr(intake, "LOCK_RENEW", 0.01)
    cfg = example_config()
    board_lost: list = []

    def board_fence():
        if board_lost:
            raise claims.LeaseLost("the board lock was lost")
    gh = FakeGH()
    gh.fence = board_fence
    ctx = bot_context(cfg, gh=gh)
    leases = Leases("intake:run-3")

    def until(seen) -> None:
        deadline = time.monotonic() + 5
        while not seen() and time.monotonic() < deadline:
            time.sleep(0.01)

    def fenced() -> bool:
        try:
            check_fence(gh)
        except claims.LeaseLost:
            return True
        return False

    def step(ctx, only=0, lock=None, out=None, settle=0.0, last_filed=None):
        out.append("#7: PRREVIEW-Foo~2 created")
        until(lambda: ("renew", LOCK, intake.LOCK_TTL) in leases.log)      # renewed while the pass lasts
        gh.write("POST", "repos/o/r/issues/7/labels", {"labels": [LABEL]})
        leases.leases[LOCK] = lease("intake:run-9")                        # another run took it over
        until(fenced)                                                      # (its next renewal finds it so)
        gh.write("POST", "repos/o/r/issues/8/labels", {"labels": [LABEL]})
        return out
    monkeypatch.setattr(intake, "sync_pr_reviews", step)
    out = intake.locked_pr_reviews(ctx, leases)
    assert out[0] == "#7: PRREVIEW-Foo~2 created"
    assert out[1].startswith(f"sync pull-request reviews: stopped: the lease {LOCK} was lost: ")
    assert [path for _verb, path, _ in gh.writes] == ["repos/o/r/issues/7/labels"] and gh.fence is board_fence
    # The board lock's loss stops every write too, and the whole run: the lines of the pass are printed first.
    printed: list = []
    monkeypatch.setattr(intake, "print", printed.append, raising=False)
    board_lost.append(True)
    leases = Leases("intake:run-3")
    with pytest.raises(claims.LeaseLost, match="board lock"):
        intake.locked_pr_reviews(ctx, leases)
    assert printed == ["#7: PRREVIEW-Foo~2 created"] and ("release", LOCK) in leases.log


def test_the_lines_of_the_slices_done_are_kept_when_a_later_one_raises(monkeypatch, capsys):
    cfg = example_config()
    cfg.prreview.enabled, cfg.prreview.text_per_run, cfg.board.graphql_batch = True, 0, 1
    nodes = [pushed(node(5, H2, paths=folder("R5")), "s2"), pushed(node(7, H2, paths=folder("R7")), "s1")]
    ctx = run_context(cfg)
    ctx.gh, ctx.board = ContentGH(nodes), Logged([], fail_at=2)
    leases = Leases("intake:run-3")
    monkeypatch.setattr(intake, "board_lock", lambda cfg, ctx, pr=0: leases)
    assert cli.board_run(board_args("sync", "--reviews-only", "--yes"), cfg, ctx) == 1
    assert capsys.readouterr().out.splitlines() == [
        "#5: PRREVIEW-R5~1 created", "sync pull-request reviews: skipped: GitHub did not answer (POST issues: HTTP 502)"]
    assert leases.log[-1] == ("release", LOCK)
    # In a full sync the step's lines are printed ahead of the step's failure.
    ctx.board = Logged([], fail_at=2)
    with pytest.raises(GHError):
        intake.locked_pr_reviews(ctx, Leases("intake:run-3"))
    assert capsys.readouterr().out.splitlines() == ["#5: PRREVIEW-R5~1 created"]


# --- a run for one pull request ---------------------------------------------------------------------------------

@pytest.fixture
def one_pr(monkeypatch):
    """`board sync --reviews-only --pr 12 --yes` with a fake lock (`.leases`), a stand-in step (`.ran`; the
    `settle` it was given in `.settled`) and a clock that the run's waits move (`.slept`; `.on_sleep` is called
    at each wait)."""
    cfg = example_config()
    cfg.prreview.enabled = True
    env = SimpleNamespace(cfg=cfg, ran=[], settled=[], slept=[], on_sleep=None, clock=[0.0], fail=None, fenced=[])
    env.leases = Leases(intake.lock_owner(12))
    monkeypatch.setattr(intake, "board_lock", lambda cfg, ctx, pr=0: env.leases)

    def step(ctx, only=0, lock=None, out=None, settle=0.0, last_filed=None):
        env.ran.append((only, env.leases.leases.get(LOCK, {}).get("owner")))
        env.settled.append(settle)
        env.fenced.append(fenced(ctx.gh))                  # (the fence the step's writes would meet)
        out.append(f"#{only}: PRREVIEW-Foo~2 created")
        if env.fail:
            raise env.fail
        return out
    monkeypatch.setattr(intake, "sync_pr_reviews", step)

    def sleep(seconds):
        env.slept.append(seconds)
        env.clock[0] += seconds
        if env.on_sleep:
            env.on_sleep(len(env.slept))
    monkeypatch.setattr(cli.time, "sleep", sleep)
    monkeypatch.setattr(cli.time, "monotonic", lambda: env.clock[0])
    env.main = lambda *extra: cli.board_run(board_args("sync", "--reviews-only", "--pr", "12", "--yes", *extra), cfg,
                                            run_context(cfg))
    env.ask = intake.turn_key(PROJECT, 12, env.leases.owner)
    return env


def test_a_run_for_one_pull_request_that_finds_the_lock_free_does_the_step_itself(one_pr, capsys):
    assert one_pr.leases.owner.endswith(" for #12") and one_pr.main() == 0
    assert capsys.readouterr().out.splitlines() == ["#12: PRREVIEW-Foo~2 created"]
    assert one_pr.ran == [(12, one_pr.leases.owner)] and one_pr.slept == [] and one_pr.settled == [0.0]
    assert [e for e in one_pr.leases.log if e[0] != "renew"] == [("acquire", LOCK, intake.SINGLE_TTL), ("release", LOCK)]
    assert one_pr.fenced == [False]          # the lock just taken: its fence is open, as in production


def test_a_run_for_one_pull_request_is_done_once_a_full_pass_deleted_its_request(one_pr, capsys):
    held = lease("intake:run-3")
    one_pr.leases.leases[LOCK] = held

    def pass_does_it(n):
        if n == 2:
            del one_pr.leases.leases[one_pr.ask]
    one_pr.on_sleep = pass_does_it
    assert one_pr.main() == 0
    first, done = capsys.readouterr().out.splitlines()
    assert first.startswith("pull-request reviews already running (intake:run-3, since ")
    assert first.endswith(f"; asked for a turn for #12; waiting up to {intake.SINGLE_WAIT} s for it")
    assert done == "pull-request reviews: #12 done by the run that holds the lock"
    assert one_pr.ran == [] and one_pr.slept == [intake.TURN_POLL] * 2 and one_pr.leases.leases == {LOCK: held}
    assert [e[:2] for e in one_pr.leases.log] == [("acquire", one_pr.ask)]


def test_a_run_for_one_pull_request_never_takes_a_look_that_failed_for_done(one_pr, capsys):
    one_pr.leases.leases[LOCK] = lease("intake:run-3")

    def look_fails_then_lock_free(n):
        if n == 1:
            one_pr.leases.unreadable = 1            # the look that follows fails
        if n == 2:
            del one_pr.leases.leases[LOCK]
    one_pr.on_sleep = look_fails_then_lock_free
    assert one_pr.main() == 0
    assert capsys.readouterr().out.splitlines()[-1] == "#12: PRREVIEW-Foo~2 created"
    assert one_pr.ran == [(12, one_pr.leases.owner)]


def test_a_run_for_one_pull_request_whose_request_could_not_be_written_waits_for_the_lock(one_pr, capsys):
    one_pr.leases.leases[LOCK] = lease("intake:run-3")
    one_pr.leases.unwritable.add(one_pr.ask)
    one_pr.on_sleep = lambda n: n == 3 and one_pr.leases.leases.pop(LOCK)
    assert one_pr.main() == 0
    first, created_line = capsys.readouterr().out.splitlines()
    assert first.endswith("; a turn for #12 could not be asked for (the request could not be written); waiting up to "
                          f"{intake.SINGLE_WAIT} s for it")
    assert created_line == "#12: PRREVIEW-Foo~2 created" and one_pr.ran == [(12, one_pr.leases.owner)]
    assert len(one_pr.slept) == 3                   # never "done": its request is not there because it never was


def test_a_run_for_one_pull_request_that_gets_the_lock_deletes_its_request_first(one_pr, capsys):
    one_pr.leases.leases[LOCK] = lease("intake:host-2 for #14")       # another run for one pull request
    one_pr.on_sleep = lambda n: one_pr.leases.leases.pop(LOCK)
    one_pr.fail = GHError("graphql: 502")
    assert one_pr.main() == 1
    assert capsys.readouterr().out.splitlines()[-2:] == [
        "#12: PRREVIEW-Foo~2 created", "sync pull-request reviews: skipped: GitHub did not answer (graphql: 502)"]
    events = [e[:2] for e in one_pr.leases.log if e[0] != "renew"]
    assert events == [("acquire", one_pr.ask), ("acquire", LOCK), ("release", one_pr.ask), ("release", LOCK)]
    # The lock is free, given up with the record of what the run filed (here nothing it could see)
    assert list(one_pr.leases.leases) == [LOCK] and one_pr.leases.leases[LOCK]["expires_at"] == 0
    # (taken from another run: the board is read once that run's last rounds have had `SETTLE` to show)
    assert one_pr.settled == [intake.SETTLE]


def test_a_run_for_one_pull_request_whose_time_is_up_deletes_its_request(one_pr, capsys):
    one_pr.leases.leases[LOCK] = lease("intake:run-3")
    assert one_pr.main("--wait-lock", "12") == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[0].endswith("; asked for a turn for #12; waiting up to 12 s for it")
    assert lines[1].startswith("pull-request reviews already running (intake:run-3, since ")
    assert lines[1].endswith("; #12 left to the next run") and one_pr.slept == [5.0, 5.0, 2.0]
    assert one_pr.ran == [] and set(one_pr.leases.leases) == {LOCK}


def test_two_runs_for_the_same_pull_request_ask_each_for_itself():
    owners = ["intake:host-1 for #12", "intake:host-2 for #12"]
    keys = [intake.turn_key(PROJECT, 12, owner) for owner in owners]
    assert keys[0] != keys[1] and all(k.startswith(intake.turn_prefix(PROJECT) + "12/") for k in keys)
    leases = Leases(owners[0])
    assert leases.acquire(keys[0]) == claims.ACQUIRED
    leases.owner = owners[1]
    assert leases.acquire(keys[1]) == claims.ACQUIRED                 # a second run is never left to the first
    assert intake.turn_requests(leases, PROJECT) == {12: {keys[0]: "oid-1", keys[1]: "oid-2"}}


def test_board_sync_with_a_pull_request_and_without_reviews_only_is_a_full_sync(monkeypatch):
    cfg = example_config()
    cfg.prreview.enabled = True
    leases, ran = Leases("intake:run-3"), []
    monkeypatch.setattr(intake, "board_lock", lambda cfg, ctx, pr=0: leases)
    monkeypatch.setattr(cli, "_board_steps", lambda args, cfg, ctx, intake, write, lock=None: ran.append(lock) or 0)
    assert cli.board_run(board_args("sync", "--pr", "12", "--yes"), cfg, run_context(cfg)) == 0
    assert ran == [leases] and leases.log[0] == ("acquire", intake.lock_key(PROJECT), intake.LOCK_TTL)
    # the option is taken there, as by the intake
    monkeypatch.setattr(cli, "_load", lambda args: cfg)
    monkeypatch.setattr(cli, "_bot_context", lambda args, cfg, dry: SimpleNamespace(board=SimpleNamespace(), gh=None))
    monkeypatch.setattr(cli, "board_run", lambda args, cfg, ctx: ran.append((args.action, args.pr)) or 0)
    monkeypatch.setattr(cli, "api_budget", lambda gh, repo: [])
    monkeypatch.setattr(prbatch, "use_cache", lambda path: None)
    assert cli.board_cmd(board_args("sync", "--pr", "12")) == 0 and ran[-1] == ("sync", 12)


def test_a_dry_run_for_one_pull_request_takes_no_lock(monkeypatch):
    cfg = example_config()
    ran = []
    monkeypatch.setattr(intake, "board_lock", lambda cfg, ctx, pr=0: pytest.fail("a dry run took a lock"))
    monkeypatch.setattr(intake, "sync_pr_reviews", lambda ctx, **kw: ran.append(kw) or [])
    assert cli.board_run(board_args("sync", "--reviews-only", "--pr", "12"), cfg, run_context(cfg)) == 0
    assert ran == [{"only": 12}]


# --- no pull request is decided on the head the listing gave ---------------------------------------------------

class MovedGH(PushedGH):
    """`PushedGH` whose slice reads give less than everything: `paged`, the pull requests whose batch node has
    more than a page of issue comments (the node is incomplete; its head, state and labels are not); `failing`,
    every batch query of a slice fails. A listed pull request is read alone by REST too (`pulls/N`), as it is
    then; `rest` logs those reads."""

    def __init__(self, nodes, after, paged=(), failing=False, **kw):
        super().__init__(nodes, after, rest_pulls=True, **kw)
        self.paged, self.failing, self.rest = set(paged), failing, []

    def graphql(self, query, **variables):
        if "fragment PullFields" in query and self.failing:
            raise GHError("graphql: 502")
        answer = super().graphql(query, **variables)
        for n in self.paged if "fragment PullFields" in query else ():
            if answer["repository"].get(f"p{n}"):
                answer["repository"][f"p{n}"]["comments"]["pageInfo"]["hasNextPage"] = True
        return answer

    def api(self, path, paginate=False):
        if re.fullmatch(r"repos/[^/]+/[^/]+/pulls/\d+", path):
            self.rest.append(path)
        return super().api(path, paginate)


def pushed_during_the_pass(batch=None, push=True, **how):
    """A pass over #21, listed at H1, whose review accepts it there (the pass would label it), and #22, listed
    at H2 with an untaken round of H1 (the pass would close it as superseded at H2 and file one for H2), both
    pushed (`push`) right after the listing: #21 to H2, #22 to H3. Returns (lines, board, content repository,
    the untaken round)."""
    accepted = review_job(40, 1, 21, H1, "done")
    untaken = review_job(41, 1, 22, H1, "available", name="Bar")
    nodes = [node(21, H1), node(22, H2, paths=folder("Bar"))]
    after = {21: node(21, H2), 22: node(22, H3, paths=folder("Bar"))} if push else {}
    gh = MovedGH(nodes, after, files=verdict_file(accepted, "accepted", H1), **how)
    out, board = run(gh, FakeBoard(jobs=[accepted, untaken]), batch=batch)
    return out, board, gh, untaken


LEFT = [f"#21: left to the next run (its head moved to {H2[:7]} since this run listed it)",
        f"#22: left to the next run (its head moved to {H3[:7]} since this run listed it)"]


def nothing_decided(out, board, gh, untaken) -> None:
    assert sorted(out) == LEFT
    assert gh.writes == [] and board.states == [] and board.created == [] and untaken.state == "available"


def test_a_pull_request_with_more_than_a_page_of_comments_pushed_during_a_pass_is_left_to_the_next_run():
    out, board, gh, untaken = pushed_during_the_pass(paged=(21, 22))
    nothing_decided(out, board, gh, untaken)
    assert gh.rest == []                    # the heads come from the batch's incomplete nodes: no read more
    # Not pushed: decided as ever, its reviews and comments read by REST.
    out, board, gh, untaken = pushed_during_the_pass(paged=(21, 22), push=False)
    assert f"#21: {LABEL} added (the AI review of {H1[:7]} accepts it)" in out
    assert "#22: PRREVIEW-Bar~1 superseded" in out and created(board) == [("PRREVIEW-Bar~2", 22)]


def test_a_pull_request_pushed_during_a_pass_whose_batch_size_is_0_is_left_to_the_next_run():
    out, board, gh, untaken = pushed_during_the_pass(batch=0)
    nothing_decided(out, board, gh, untaken)
    assert sorted(gh.rest) == [f"repos/{REPO}/pulls/21", f"repos/{REPO}/pulls/22"]      # one read by number each
    # Not pushed: decided as ever, and that read serves the REST read of its reviews and comments.
    out, board, gh, untaken = pushed_during_the_pass(batch=0, push=False)
    assert f"#21: {LABEL} added (the AI review of {H1[:7]} accepts it)" in out
    assert created(board) == [("PRREVIEW-Bar~2", 22)] and gh.rest.count(f"repos/{REPO}/pulls/21") == 1


def test_a_pull_request_pushed_during_a_pass_whose_slice_query_fails_is_left_to_the_next_run():
    out, board, gh, untaken = pushed_during_the_pass(failing=True)
    nothing_decided(out, board, gh, untaken)
    assert sorted(gh.rest) == [f"repos/{REPO}/pulls/21", f"repos/{REPO}/pulls/22"]
    # One that cannot be read again either is left to the next run too.
    accepted = review_job(40, 1, 21, H1, "done")
    gh = MovedGH([node(21, H1)], {}, failing=True, files=verdict_file(accepted, "accepted", H1))
    gh.rest_pulls = False                   # (`pulls/21` answers 404)
    out, board = run(gh, FakeBoard(jobs=[accepted]))
    assert out == [f"#21: left to the next run (it could not be read again: GET repos/{REPO}/pulls/21: 404)"]
    assert gh.writes == [] and board.created == []


# --- a step done for a run whose label write is refused --------------------------------------------------------

def test_a_step_for_a_run_whose_label_write_is_refused_keeps_the_request_for_that_run(every_look):
    # #12 is labelled and was pushed; its run asks. The pass's token cannot label the content repository (403).
    log: list = []
    key = ask(12, "host-1")
    gh = Watched([node(12, H2, labels=[LABEL]), node(7, H2, paths=folder("Bar"))], log, refuse=True)
    leases = Leases("intake:run-3", {key: lease("intake:host-1 for #12")}, log=log)
    out, board = run(gh, FakeBoard(jobs=[review_job(40, 1, 12, H1, "done")]), lock=leases, batch=1)
    refused = (f"gh api -X DELETE repos/{REPO}/issues/12/labels/{LABEL}: HTTP 403: Resource not accessible by "
               "integration")
    assert out[:3] == [f"#12: {LABEL} on {REPO} not removed ({refused})", "#12: PRREVIEW-Foo~2 created",
                       (f"#12: not done for the run that asked for it (its label could not be written: {refused}); "
                        "left to that run")]
    assert "#12: done for the run that asked for it" not in out
    # The request stands, so its run is not told the step was done: it does the step once the lock is free.
    assert key in leases.leases and ("release", key) not in log and intake.request_standing(leases, key) is True
    # The rest of the step counts: its round is filed once, and the pass leaves #12 alone (no slice of its own,
    # no second try at its label).
    assert created(board) == [("PRREVIEW-Foo~2", 12), ("PRREVIEW-Bar~1", 7)]
    assert [e for e in log if e[0] == "by number"] == [("by number", [12])]
    assert [e for e in log if e[0] == "read"] == [("read", [12]), ("read", [7])]
    assert [line for line in out if "not removed" in line] == [out[0]]


# --- a run that takes the lock from another run ------------------------------------------------------------------

class LaggingBoard(FakeBoard):
    """A board whose listing shows an issue `lag` seconds (by `clock`) after it was made, as GitHub's listing
    may; `made` lists every job id filed, in order (an id twice is a round filed twice)."""

    def __init__(self, clock, lag: float, jobs=()):
        super().__init__(jobs=list(jobs))
        self.clock, self.lag, self.made, self.at = clock, lag, [], {}

    def kind_jobs(self, kind: str, issue_state: str = "all"):
        return [j for j in super().kind_jobs(kind, issue_state)
                if j.id not in self.at or self.clock() - self.at[j.id] >= self.lag]

    def create(self, job, state: str = "available", preamble: str = "") -> int:
        self.made.append(job.id)
        job.number, job.state = 600 + len(self.made), state
        self.jobs.append(job)
        self.at[job.id] = self.clock()
        return job.number


def test_a_run_that_takes_the_lock_from_another_run_files_none_of_its_last_rounds_again(monkeypatch, capsys):
    # A full pass holds the lock; #12's run asks and waits. The pass files #12's round of H2 and ends without
    # answering the request (and without handing the lock over: no record); the run takes the lock 5 s later.
    # The board's listing shows the round 29 s after it was filed: within the 30 s the settle covers.
    clock = [5000.0]
    cfg = example_config()
    cfg.prreview.enabled, cfg.prreview.text_per_run = True, 0
    board = LaggingBoard(lambda: clock[0], 29, jobs=[review_job(40, 1, 12, H1, "done")])
    ctx = run_context(cfg)
    ctx.gh, ctx.board = ContentGH([node(12, H2)]), board
    leases = Leases(intake.lock_owner(12), {LOCK: lease("intake:run-3")})
    monkeypatch.setattr(intake, "board_lock", lambda cfg, ctx, pr=0: leases)
    slept: list = []

    def sleep(seconds):
        slept.append(seconds)
        if len(slept) == 1:                 # meanwhile the pass files #12's round and ends
            board.create(review_job(0, 2, 12, H2, "available"))
            del leases.leases[LOCK]
        clock[0] += seconds
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", sleep)
    assert cli.board_run(board_args("sync", "--reviews-only", "--pr", "12", "--yes"), cfg, ctx) == 0
    assert board.made == ["PRREVIEW-Foo~2"] and "created" not in capsys.readouterr().out
    assert slept == [intake.TURN_POLL, intake.SETTLE]     # the board read once the round's listing could show it


# --- the lock and its fence --------------------------------------------------------------------------------------

@pytest.mark.parametrize("extra", [(), ("--pr", "12")], ids=["reviews-only pass", "run for one pull request"])
def test_a_reviews_only_run_renews_its_lock_and_writes_nothing_once_it_is_lost(monkeypatch, capsys, extra):
    monkeypatch.setattr(intake, "LOCK_RENEW", 0.01)
    monkeypatch.setattr(intake, "SINGLE_RENEW", 0.01)
    cfg = example_config()
    cfg.prreview.enabled = True
    ctx = run_context(cfg)
    gh = ctx.gh = FakeGH()
    leases = Leases(intake.lock_owner(12 if extra else 0))
    monkeypatch.setattr(intake, "board_lock", lambda cfg, ctx, pr=0: leases)
    ttl = intake.SINGLE_TTL if extra else intake.LOCK_TTL

    def step(ctx, only=0, lock=None, out=None, settle=0.0, last_filed=None):
        out.append("#12: PRREVIEW-Foo~2 created")
        wait_until(lambda: ("renew", LOCK, ttl) in leases.log)          # renewed while the step lasts
        gh.write("POST", "repos/o/r/issues/12/labels", {"labels": [LABEL]})
        leases.leases[LOCK] = lease("intake:run-9")                     # another run took it over
        wait_until(lambda: fenced(gh))                                  # (its next renewal finds it so)
        gh.write("POST", "repos/o/r/issues/13/labels", {"labels": [LABEL]})
        return out
    monkeypatch.setattr(intake, "sync_pr_reviews", step)
    assert cli.board_run(board_args("sync", "--reviews-only", *extra, "--yes"), cfg, ctx) == 1
    assert capsys.readouterr().out.splitlines()[-2:] == [
        "#12: PRREVIEW-Foo~2 created",
        f"stopped: the lease {LOCK} was lost: it is gone or another owner holds it; the next run carries on"]
    assert [path for _verb, path, _ in gh.writes] == ["repos/o/r/issues/12/labels"]


def test_a_run_for_one_pull_request_that_cannot_write_the_lock_does_nothing(one_pr, capsys):
    one_pr.leases.unwritable.add(LOCK)
    assert one_pr.main() == 1
    assert capsys.readouterr().out.splitlines() == ["pull-request reviews: not read (the reviews lock could not be written)"]
    assert one_pr.ran == [] and one_pr.leases.log == []


def test_a_full_sync_that_cannot_write_the_reviews_lock_reads_nothing(monkeypatch):
    monkeypatch.setattr(intake, "sync_pr_reviews", lambda ctx, **kw: pytest.fail("the step ran without the lock"))
    leases = Leases("intake:run-3")
    leases.unwritable.add(LOCK)
    assert intake.locked_pr_reviews(run_context(example_config()), leases) == [
        "pull-request reviews: not read (the reviews lock could not be written)"]
    assert leases.log == []


@pytest.mark.parametrize("caller", ["full sync", "reviews-only pass", "run for one pull request"])
def test_the_fence_counts_the_lock_from_before_the_push_that_took_it(monkeypatch, caller):
    # A clock that moves at every read: `since` must be read ahead of the push, or the fence would outlive the lease.
    ticks = iter(range(10_000, 20_000))
    monkeypatch.setattr(time, "time", lambda: float(next(ticks)))
    cfg = example_config()
    cfg.prreview.enabled = True
    leases = Leases(intake.lock_owner(12 if caller.startswith("run") else 0), now=lambda: time.time())
    monkeypatch.setattr(intake, "board_lock", lambda cfg, ctx, pr=0: leases)
    monkeypatch.setattr(intake, "sync_pr_reviews", lambda ctx, **kw: kw.get("out") or [])
    given: list = []
    real = intake.holding

    def holding(lock, key, ttl, every, **kw):
        given.append((kw.get("since"), leases.leases[LOCK]["acquired_at"]))
        return real(lock, key, ttl, every, **{**kw, "since": None})     # (the heartbeat on the real clock)
    monkeypatch.setattr(intake, "holding", holding)
    if caller == "full sync":
        intake.locked_pr_reviews(run_context(cfg), leases)
    else:
        extra = ("--pr", "12") if caller.startswith("run") else ()
        assert cli.board_run(board_args("sync", "--reviews-only", *extra, "--yes"), cfg, run_context(cfg)) == 0
    [(since, taken)] = given
    assert since is not None and since < taken


def test_a_heartbeat_counts_the_lease_from_when_it_was_taken():
    now = [100.0]
    beat = claims.Heartbeat(Leases("intake:run-3"), LOCK, 10, 60, clock=lambda: now[0], since=95)
    now[0] = 104.0
    beat.check()                                            # (taken at 95, made at 100: it lives until 105)
    now[0] = 105.5
    with pytest.raises(claims.LeaseLost, match="no renewal succeeded before it expired"):
        beat.check()


def test_a_full_pass_looks_for_the_runs_that_wait_at_most_once_a_minute(monkeypatch):
    clock = [0.0]
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])
    monkeypatch.setattr(time, "sleep", lambda s: pytest.fail("the pass waited"))
    nodes = [node(n, H2, paths=folder(f"R{n}")) for n in (3, 5, 7, 9, 11)]
    gh = Watched(nodes, [])
    gh.on_read = lambda: clock.__setitem__(0, clock[0] + 25)          # a slice takes 25 s
    leases = Leases("intake:run-3")
    run(gh, FakeBoard(), lock=leases, batch=1)
    # at its start (0 s), ahead of the fourth slice (75 s) and ahead of its last steps (125 s)
    assert leases.listings == 3


def test_a_closed_pull_request_read_by_its_number_is_not_open():
    class NumberGH(ContentGH):
        def graphql(self, query, **variables):
            answer = super().graphql(query, **variables)
            for n, state in ((8, "CLOSED"), (9, "MERGED")):
                if f"p{n}: pullRequest(number: {n}) {{ state " in query:
                    answer["repository"][f"p{n}"] = {**node(n, H1), "state": state}    # (it touches a roadmap folder)
            return answer
    gh = NumberGH([node(4, H1)])
    assert [e["pr"] for e in openroadmaps.inventory(gh, REPO, ("TauCetiRoadmap",), numbers=[4, 8, 9])] == [4]
    gone = review_job(40, 1, 8, H1, "available")
    out, board = run(NumberGH([], pulls={8: {"number": 8, "state": "closed", "head": {"sha": H1}}}),
                     FakeBoard(jobs=[gone]), only=8)
    assert out == ["#8: not among the open roadmap pull requests", "#8: PRREVIEW-Foo~1 superseded"]
    assert board.created == []


# --- the requests a pass answers ----------------------------------------------------------------------------------

def test_a_step_done_for_a_run_counts_its_rounds_for_that_run_and_not_for_the_pass(every_look):
    leases = Leases("intake:run-3", {ask(12, "host-1"): lease("intake:host-1 for #12")})
    nodes = [node(12, H2), node(7, H2, paths=folder("Bar")), node(9, H2, paths=folder("Baz"))]
    out, board = run(ContentGH(nodes), FakeBoard(), lock=leases, batch=1, per_run=1)
    assert created(board) == [("PRREVIEW-Foo~1", 12), ("PRREVIEW-Bar~1", 7)]
    assert "1 review job(s) wait ([prreview] per_run = 1)" in out


def test_a_step_for_a_run_that_fails_with_any_error_stays_for_its_run_and_the_pass_goes_on(every_look):
    log: list = []
    key = ask(12, "host-1")
    gh = Watched([node(12, H2), node(7, H2, paths=folder("Bar"))], log)

    def broken():
        raise ValueError("an answer of an unknown shape")
    gh.on_number = broken
    leases = Leases("intake:run-3", {key: lease("intake:host-1 for #12")}, log=log)
    out, board = run(gh, FakeBoard(), lock=leases, batch=1)
    assert out[0] == ("#12: not done for the run that asked for it (ValueError: an answer of an unknown shape); "
                      "left to that run")
    assert key in leases.leases and [e for e in log if e[0] == "by number"] == [("by number", [12])]
    assert sorted(created(board)) == [("PRREVIEW-Bar~1", 7), ("PRREVIEW-Foo~1", 12)]


def test_the_failing_request_of_a_run_that_has_stopped_waiting_is_deleted(every_look):
    log: list = []
    key = ask(12, "host-1")
    gh = Watched([node(12, H2)], log)
    gh.fail_numbers = True
    leases = Leases("intake:run-3", {key: lease("intake:host-1 for #12", ttl=-60)}, log=log)     # expired
    out, _board = run(gh, FakeBoard(), lock=leases)
    assert out[:2] == [("#12: not done for the run that asked for it (GitHub did not answer: graphql: 502); left to "
                        "that run"), "#12: the request of a run that has stopped waiting deleted (it expired)"]
    assert leases.leases == {} and [e for e in log if e[0] == "by number"] == [("by number", [12])]


def test_a_request_numbered_0_is_no_request(every_look):
    log: list = []
    stray = intake.turn_prefix(PROJECT) + "0/intake-host-1"
    leases = Leases("intake:run-3", {stray: lease("intake:host-1")}, log=log)
    out, board = run(Watched([node(7, H2)], log), FakeBoard(), lock=leases)
    assert [e for e in log if e[0] in ("listing", "by number")] == [("listing",)]      # no pass inside the pass
    assert out == ["#7: PRREVIEW-Foo~1 created"] and created(board) == [("PRREVIEW-Foo~1", 7)]
    assert intake.turn_requests(leases, PROJECT) == {}


def test_a_request_written_again_during_its_step_is_deleted_only_after_a_step_of_its_own(every_look):
    log: list = []
    key = ask(12, "host-1")
    gh = Watched([node(12, H2)], log)
    leases = Leases("intake:run-3", {key: lease("intake:host-1 for #12")}, log=log)

    def again():                                    # the first time only: the run writes its request again
        if log.count(("by number", [12])) == 1:
            leases.leases[key] = lease("intake:host-1 for #12")
    gh.on_number = again
    out, _board = run(gh, FakeBoard(), lock=leases)
    assert [e for e in log if e[0] in ("by number", "release")] == [
        ("by number", [12]), ("release", key), ("by number", [12]), ("release", key)]
    assert out.count("#12: done for the run that asked for it") == 2 and leases.leases == {}


def test_a_request_for_an_aggregate_is_answered_with_one_line(every_look, monkeypatch, capsys):
    foo, bar = review_job(41, 1, 12, H1, "done"), review_job(42, 1, 13, H2, "done", name="Bar")
    files = {**verdict_file(foo, "accepted", H1), **verdict_file(bar, "accepted", H2)}
    key = ask(99, "host-1")
    leases = Leases("intake:run-3", {key: lease("intake:host-1 for #99")})
    gh = ContentGH(aggregate_nodes(), files=files, trees=SAME_TREES)
    out, _board = run(gh, FakeBoard(jobs=[foo, bar]), lock=leases, aggregate_prs=[99])
    assert out[0] == ("#99: not handled alone (an aggregate: its label follows its members, which this pass reads); "
                      "the request answered")
    assert not [line for line in out if line.startswith("#99: done") or "which a full pass reads" in line]
    # (the pass labels the aggregate after its members, as ever)
    assert key not in leases.leases and out[-1].startswith(f"#99: {LABEL} added (aggregate: ")
    # A run for an aggregate is answered at once, with no lock taken and no request written.
    cfg = example_config()
    cfg.prreview.enabled, cfg.prreview.aggregate_prs = True, [99]
    leases = Leases(intake.lock_owner(99))
    monkeypatch.setattr(intake, "board_lock", lambda cfg, ctx, pr=0: leases)
    monkeypatch.setattr(intake, "sync_pr_reviews", lambda ctx, **kw: pytest.fail("the step ran"))
    assert cli.board_run(board_args("sync", "--reviews-only", "--pr", "99", "--yes"), cfg, run_context(cfg)) == 0
    assert capsys.readouterr().out.splitlines() == [
        "#99: not handled alone (an aggregate: its label follows its members, which a full pass reads)"]
    assert leases.log == []


def test_a_run_for_one_pull_request_outwaits_the_lease_of_a_full_pass_that_died(one_pr, capsys):
    one_pr.leases.now = lambda: 50_000 + one_pr.clock[0]           # the leases expire by the run's clock
    one_pr.leases.leases[LOCK] = {"owner": "intake:run-3", "acquired_at": 50_000,
                                  "expires_at": 50_000 + intake.LOCK_TTL}
    assert one_pr.main() == 0                                      # (no --wait-lock)
    assert one_pr.ran == [(12, one_pr.leases.owner)] and intake.LOCK_TTL <= one_pr.clock[0] < intake.SINGLE_WAIT
    assert capsys.readouterr().out.splitlines()[-1] == "#12: PRREVIEW-Foo~2 created"


def test_an_untaken_round_of_the_head_a_carry_rule_may_close_is_due():
    entry, jobs = {"pr": 5, "head": H2}, [review_job(40, 1, 5, H1, "done"), review_job(41, 2, 5, H2, "available")]
    # (no folder to file for: closing is not filing)
    assert intake.rounds_due(context(ContentGH(), carry_unchanged=False, carry_unchanged_folders=True), entry, {},
                             jobs, {})
    assert intake.rounds_due(context(ContentGH(), carry_unchanged=True, carry_unchanged_folders=False), entry, {},
                             jobs, {})
    off = context(ContentGH(), carry_unchanged=False, carry_unchanged_folders=False)
    assert not intake.rounds_due(off, entry, {}, jobs, {})
    assert not intake.rounds_due(context(ContentGH()), entry, {}, jobs[1:], {})        # no review finished: nothing to carry
    # The pass closes it: the folder holds at H2 the files its accepted review of H1 read.
    texts = verdict_file(jobs[0], "accepted", H1)
    gh = ContentGH([node(5, H2)], files=texts, trees={(H1, "TauCetiRoadmap/Foo"): "foo", (H2, "TauCetiRoadmap/Foo"): "foo"})
    out, board = run(gh, FakeBoard(jobs=jobs))
    assert "#5: PRREVIEW-Foo~2 superseded" in out and board.states == [("PRREVIEW-Foo~2", "done")]


def test_the_namespace_deletes_a_request_only_while_its_ref_holds_the_oid_listed():
    pushed: list = []
    lock = claims.Claims(repo="o/board", gitdir=SimpleNamespace(), owner="intake:run-3", operator="", project="P")
    lock.ensure_repo = lambda: None
    ref = f"{claims.NS}/roadmap/P/board/reviews-turn/12/intake-host-1-for-12"

    def git(*args, stdin=None):
        if args[0] == "ls-remote":
            return subprocess.CompletedProcess(args, 0, f"oid-2\t{ref}\n", "")
        pushed.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")
    lock._git = git
    lock.lease_at = lambda oid, ref: {"owner": "intake:host-1 for #12"}
    assert lock.refs("roadmap/P/board/reviews-turn/") == {"roadmap/P/board/reviews-turn/12/intake-host-1-for-12": "oid-2"}
    key = "roadmap/P/board/reviews-turn/12/intake-host-1-for-12"
    lock.release(key, force=True, expect="oid-1")          # written again since it was listed: it stays
    assert pushed == []
    lock.release(key, force=True, expect="oid-2")
    assert pushed == [("push", f"--force-with-lease={ref}:oid-2", "origin", f":{ref}")]


# --- a lease that cannot be read is held ---------------------------------------------------------------------------

def bare(tmp_path):
    """A local bare repository standing in for the board repository's lease refs."""
    remote = tmp_path / "board.git"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
    return remote


def without_fetch(lock):
    """`lock`, whose fetches fail while its other git commands (`ls-remote`, `push`) work."""
    real = lock._git

    def git(*args, stdin=None):
        if args[0] == "fetch":
            return subprocess.CompletedProcess(args, 128, "", "fatal: the remote end hung up unexpectedly")
        return real(*args, stdin=stdin)
    lock._git = git
    return lock


def clocked(lock, now: list, boot: str = "boot-1"):
    """`lock`, on a host whose wall clock and steady clock both read `now[0]` (nobody sets its clock), in the
    boot `boot`."""
    lock.clock = lock.steady = lambda: now[0]
    lock.boot = lambda: boot
    return lock


@needs_git
def test_a_lock_whose_lease_cannot_be_read_is_held_until_that_oid_outlives_the_longest_lease(tmp_path, monkeypatch):
    remote = bare(tmp_path)
    holder = local_claims(tmp_path, remote, "intake:run-3")
    taker = without_fetch(local_claims(tmp_path, remote, "intake:host-1 for #12"))
    now = [10_000.0]
    clocked(taker, now)
    ref = f"{claims.NS}/{LOCK}"
    assert holder.acquire(LOCK, intake.LOCK_TTL) == claims.ACQUIRED
    first = holder.remote_oid(ref)

    def take():
        return intake.take_reviews_lock(taker, PROJECT, ttl=intake.SINGLE_TTL)
    # A full pass holds the lock, and this run cannot fetch its lease: held, not free.
    assert take() == (claims.HELD,
                      "pull-request reviews already running (its lease could not be read); left to that run")
    now[0] += intake.LOCK_TTL               # (as long as a full pass's lease lives: it may live still)
    assert take()[0] == claims.HELD and holder.remote_oid(ref) == first
    # The holder renews: another oid, and the wait starts again.
    taken = holder.read(LOCK)["acquired_at"]
    monkeypatch.setattr(claims.time, "time", lambda: float(taken + intake.LOCK_RENEW))
    assert holder.renew(LOCK, intake.LOCK_TTL) == claims.ACQUIRED
    monkeypatch.undo()
    assert holder.remote_oid(ref) != first
    now[0] += 1
    assert take()[0] == claims.HELD
    now[0] += intake.LOCK_TTL
    assert take()[0] == claims.HELD
    # That oid seen unreadable for longer than a lease of the lock lives, by this run's own clock: taken.
    now[0] += 1
    assert take()[0] == claims.ACQUIRED and holder.read(LOCK)["owner"] == taker.owner
    assert intake.handed_over(taker, PROJECT) is None           # (and nothing read from it: the full settle)


@needs_git
def test_a_run_whose_push_another_run_beat_finds_the_lock_held_when_it_cannot_read_that_run_s_lease(tmp_path):
    remote = bare(tmp_path)
    taker = local_claims(tmp_path, remote, "intake:host-1 for #12")
    other = local_claims(tmp_path, remote, "intake:host-2 for #14")
    assert taker.acquire(LOCK, intake.SINGLE_TTL) == claims.ACQUIRED
    intake.give_up(taker, PROJECT, None, {}, time.monotonic())     # (its own lease, run out: read without a fetch)
    without_fetch(taker)
    real, beaten = taker._git, []

    def git(*args, stdin=None):
        if args[0] == "push" and not beaten:      # the other run takes the free lock between this run's read and push
            beaten.append(other.acquire(LOCK, intake.SINGLE_TTL))
        return real(*args, stdin=stdin)
    taker._git = git
    assert taker.acquire(LOCK, intake.SINGLE_TTL) == claims.HELD and beaten == [claims.ACQUIRED]
    assert other.read(LOCK)["owner"] == other.owner and taker.held_unread         # (a lease it could not read)


# --- the fence after a renewal ----------------------------------------------------------------------------------------

@needs_git
def test_a_renewal_begun_late_in_a_second_closes_the_fence_when_the_lease_it_wrote_runs_out(tmp_path, monkeypatch):
    # Renewed at 1180.9: the lease written runs to 2080 (whole seconds). At 2080.5 another run may take the lock,
    # and this run writes nothing more.
    now = [1000.2]
    monkeypatch.setattr(claims.time, "time", lambda: now[0])
    run_ = local_claims(tmp_path, bare(tmp_path), "intake:run-3")
    assert run_.acquire(LOCK, 900) == claims.ACQUIRED
    beat = claims.Heartbeat(run_, LOCK, 900, 180, clock=lambda: now[0], since=1000)
    now[0] = 1180.9
    beat.beat()
    assert run_.read(LOCK)["expires_at"] == 2080 and not beat.lost
    now[0] = 2079.9
    beat.check()
    now[0] = 2080.5
    assert not claims.lease_live(run_.read(LOCK), int(now[0]))         # free for another run
    with pytest.raises(claims.LeaseLost, match="no renewal succeeded before it expired"):
        beat.check()


def test_holding_counts_the_lease_from_the_time_given():
    gh = FakeGH()
    with intake.holding(Leases("intake:run-3", {LOCK: lease("intake:run-3")}), LOCK, 10, 60, gh=gh,
                        since=int(time.time()) - 11):
        assert fenced(gh)                   # taken 11 s ago for 10 s: run out, whenever the heartbeat began


# --- what is left of the settle ---------------------------------------------------------------------------------------

def test_the_settle_left_follows_the_record_the_last_holder_handed_over():
    assert intake.settle_for(None, waited=True) == intake.SETTLE and intake.settle_for(None, waited=False) == 0.0
    assert intake.settle_for({"Foo": 10.0, "Bar": 40.0}, waited=False) == {"Foo": 20.0}
    assert intake.settle_for({}, waited=True) == 0.0                   # a record of nothing filed lately
    # The record a run leaves: its own rounds (one whose creation did not answer counts as made at the hand-over),
    # those of the record it took over older by its tenure, and '' (any name) when it took none over.
    assert intake.hand_over({"Foo": 10.0, "Bar": 27.0}, {"Baz": 100.0, "Qux": None}, 4.0, 103.0) == {
        "Baz": 3.0, "Foo": 14.0, "Qux": 0.0}
    assert intake.hand_over({"Foo": 10.0}, {"Foo": 102.0}, 4.0, 103.0) == {"Foo": 1.0}
    assert intake.hand_over(None, {}, 2.5, 103.0) == {"": 2.5} and intake.hand_over(None, {}, 31.0, 103.0) == {}


@needs_git
def test_the_reviews_lock_is_given_up_with_its_record_which_the_next_holder_reads(tmp_path):
    remote = bare(tmp_path)
    first = local_claims(tmp_path, remote, "intake:host-1 for #12")
    second = local_claims(tmp_path, remote, "intake:host-2 for #14")
    assert intake.take_reviews_lock(first, PROJECT, ttl=intake.SINGLE_TTL)[0] == claims.ACQUIRED
    assert intake.handed_over(first, PROJECT) is None                 # (nobody gave it up before)
    now = time.monotonic()
    intake.give_up(first, PROJECT, None, {"Foo": now - 5}, now - 8)
    left = first.read(LOCK)
    assert left["owner"] == first.owner and not claims.lease_live(left, int(time.time()))      # free
    assert intake.take_reviews_lock(second, PROJECT, ttl=intake.SINGLE_TTL)[0] == claims.ACQUIRED
    record = intake.handed_over(second, PROJECT)
    assert set(record) == {"", "Foo"} and 8 <= record[""] < 10 and 5 <= record["Foo"] < 7
    # Only a run's own lease is replaced by its record.
    intake.give_up(first, PROJECT, None, {}, time.monotonic())
    assert second.read(LOCK)["owner"] == second.owner and claims.lease_live(second.read(LOCK), int(time.time()))


def stepping(monkeypatch, log: list) -> list:
    """A clock that the step's waits move; each wait is logged as ("sleep", seconds)."""
    clock = [1000.0]
    monkeypatch.setattr(intake.time, "monotonic", lambda: clock[0])

    def sleep(seconds):
        log.append(("sleep", round(seconds, 3)))
        clock[0] += seconds
    monkeypatch.setattr(intake.time, "sleep", sleep)
    return clock


def test_a_run_for_one_pull_request_waits_only_for_the_names_of_its_own_folders(monkeypatch):
    log: list = []
    stepping(monkeypatch, log)
    gh = Watched([node(12, H2), node(7, H2, paths=folder("Bar"))], log)
    ctx = context(gh, FakeBoard(jobs=[review_job(40, 1, 12, H1, "done")]))
    intake.sync_pr_reviews(ctx, only=12, settle={"Bar": 20.0})        # rounds of Bar filed lately: none of #12's
    assert [e for e in log if e[0] in ("by number", "sleep", "read")] == [("by number", [12]), ("read", [12])]
    log.clear()
    ctx.board = FakeBoard(jobs=[review_job(40, 1, 12, H1, "done")])
    out = intake.sync_pr_reviews(ctx, only=12, settle={"Foo": 20.0, "Bar": 25.0})
    # #12's folder is Foo: the run waits what is left for Foo, and reads #12 again after the wait.
    assert [e for e in log if e[0] in ("by number", "sleep", "read")] == [
        ("by number", [12]), ("sleep", 20.0), ("by number", [12]), ("read", [12])]
    assert out == ["#12: PRREVIEW-Foo~2 created"]


@pytest.mark.parametrize("settle", [intake.SETTLE, {"Foo": 20.0}], ids=["no record", "a record"])
def test_a_run_that_waits_decides_on_a_read_made_after_the_wait(monkeypatch, settle):
    # #12 is pushed to H3 while the run waits: it is decided at H3, not left to the next run.
    log: list = []
    stepping(monkeypatch, log)
    gh = Watched([node(12, H2)], log)
    waiting = intake.time.sleep

    def wait_and_push(seconds):
        waiting(seconds)
        gh.nodes[0] = node(12, H3)
    monkeypatch.setattr(intake.time, "sleep", wait_and_push)
    ctx = context(gh, FakeBoard(jobs=[review_job(40, 1, 12, H1, "done")]))
    out = intake.sync_pr_reviews(ctx, only=12, settle=settle)
    assert out == ["#12: PRREVIEW-Foo~2 created"] and ctx.board.created[0][0].inputs["head"] == H3
    assert [e[0] for e in log if e[0] in ("by number", "sleep")][-1] == "by number"


def test_a_step_done_for_a_run_at_the_start_of_a_pass_that_waited_waits_too(monkeypatch):
    monkeypatch.setattr(intake, "TURN_CHECK", 0.0)
    log: list = []
    stepping(monkeypatch, log)
    gh = Watched([node(12, H2), node(7, H2, paths=folder("Bar"))], log)
    leases = Leases("intake:run-3", {ask(12, "host-1"): lease("intake:host-1 for #12")})
    out = intake.sync_pr_reviews(context(gh, FakeBoard()), lock=leases, settle=intake.SETTLE)
    assert "#12: done for the run that asked for it" in out
    assert [e for e in log if e[0] in ("sleep", "by number", "listing")] == [
        ("sleep", intake.SETTLE), ("by number", [12]), ("listing",)]


def test_a_run_gives_the_lock_up_with_the_names_it_filed_and_only_a_run_for_one_of_them_waits(monkeypatch):
    clock, slept, log = [5000.0], [], []
    monkeypatch.setattr(time, "monotonic", lambda: clock[0])

    def sleep(seconds):
        slept.append(seconds)
        clock[0] += seconds
    monkeypatch.setattr(time, "sleep", sleep)
    cfg = example_config()
    cfg.prreview.enabled, cfg.prreview.text_per_run = True, 0
    # The lock as the run before these left it: free, with the record of nothing filed lately.
    leases = Leases("", {LOCK: {"owner": "intake:host-9 for #9", "acquired_at": 0, "expires_at": 0, "handed_over": {}}})
    monkeypatch.setattr(intake, "board_lock", lambda cfg, ctx, pr=0: leases)

    def one(pr):
        leases.owner = f"intake:host-{pr} for #{pr}"
        ctx = run_context(cfg)
        ctx.gh = Watched([node(12, H2), node(13, H2, paths=folder("Bar"))], log)
        ctx.gh.on_read = lambda: clock.__setitem__(0, clock[0] + 4)          # a read of a slice takes 4 s
        ctx.board = FakeBoard(jobs=[review_job(40, 1, 12, H1, "done")])
        assert cli.board_run(board_args("sync", "--reviews-only", "--pr", str(pr), "--yes"), cfg, ctx) == 0
        return created(ctx.board)
    assert one(12) == [("PRREVIEW-Foo~2", 12)] and slept == []
    assert leases.leases[LOCK]["handed_over"] == {"Foo": 0.0}          # (filed as it gave the lock up)
    clock[0] += 10
    assert one(13) == [("PRREVIEW-Bar~1", 13)] and slept == []          # another name: no wait
    # Foo's age grows by the 4 s that run held the lock (not by the 10 s before it took it: never older than it is).
    assert leases.leases[LOCK]["handed_over"] == {"Bar": 0.0, "Foo": 4.0}
    clock[0] += 5
    log.clear()
    one(12)                                     # Foo again: what is left of the settle, and #12 read again after it
    assert slept == [intake.SETTLE - 4] and [e[0] for e in log if e[0] in ("by number", "read")] == [
        "by number", "by number", "read"]


@needs_git
def test_a_queue_of_runs_for_different_pull_requests_drains_without_each_waiting_the_settle(tmp_path, monkeypatch):
    # Real leases, times scaled down: five runs for five pull requests start together. The run that takes the lock
    # from the first (which took it at its first try, and cannot tell what was filed before it) waits; the others
    # wait for nothing, no round of their folders' names having been filed lately. With each run that waited
    # waiting the whole settle, the last would end after more than four settles.
    for name, value in (("SETTLE", 4.0), ("TURN_POLL", 0.25), ("SINGLE_TTL", 20), ("SINGLE_RENEW", 5),
                        ("SINGLE_WAIT", 120), ("LOCK_TTL", 60)):
        monkeypatch.setattr(intake, name, value)
    cfg = example_config()
    cfg.prreview.enabled, cfg.prreview.text_per_run = True, 0
    remote, board, numbers = bare(tmp_path), FakeBoard(), [21, 22, 23, 24, 25]
    locks = {n: local_claims(tmp_path, remote, f"intake:host-{n} for #{n}") for n in numbers}
    monkeypatch.setattr(intake, "board_lock", lambda cfg, ctx, pr=0: locks[pr])
    given, ended, real = {}, {}, intake.sync_pr_reviews

    def step(ctx, only=0, **kw):
        given[only] = kw.get("settle")
        return real(ctx, only=only, **kw)
    monkeypatch.setattr(intake, "sync_pr_reviews", step)
    start = time.monotonic()

    def one(n):
        ctx = SimpleNamespace(cfg=cfg, gh=ContentGH([node(n, H1, paths=folder(f"R{n}"))]), board=board,
                              operator="board-bot", dry_run=False)
        if cli.board_run(board_args("sync", "--reviews-only", "--pr", str(n), "--yes"), cfg, ctx) == 0:
            ended[n] = time.monotonic() - start
    runs = [threading.Thread(target=one, args=(n,)) for n in numbers]
    for t in runs:
        t.start()
    for t in runs:
        t.join()
    assert set(ended) == set(numbers)
    assert sorted(job.id for job, _s, _p in board.created) == [f"PRREVIEW-R{n}~1" for n in numbers]
    waited = [n for n, s in given.items() if s == intake.SETTLE or isinstance(s, dict) and "" in s]
    assert len(waited) == 1 and given[waited[0]] != intake.SETTLE      # what was left, not the whole settle
    assert not [n for n, s in given.items() if isinstance(s, dict) and f"R{n}" in s]
    assert max(ended.values()) < (len(numbers) - 1) * intake.SETTLE


# --- the listings of a pass that answers requests ----------------------------------------------------------------

class StampedIssues(FakeIssuesGH):
    """The board's issues (`FakeIssuesGH`), each with the moment it last changed (`updated_at`), the listings
    asked for (`paths`), and a listing with `since` that gives the issues changed since then."""

    def __init__(self, issues):
        super().__init__(issues)
        self.paths, self.moment = [], 0
        for issue in self.issues.values():
            self.touch(issue)

    def touch(self, issue):
        self.moment += 60
        issue["updated_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(1_000_000_000 + self.moment))

    def api(self, path, paginate=False):
        self.paths.append(path)
        rows = super().api(path, paginate)
        since = re.search(r"&since=([^&]+)", path)
        return [i for i in rows if i.get("updated_at", "") >= since.group(1)] if since else rows

    def write(self, method, path, payload=None):
        answer = super().write(method, path, payload)
        parts = path.split("/")
        number = int(parts[4]) if len(parts) > 4 else max(self.issues)
        self.touch(self.issues[number])
        return copy.deepcopy(self.issues[number]) if len(parts) == 4 else answer


@pytest.mark.parametrize("asked", [0, 3])
def test_a_pass_outside_a_full_sync_reads_the_rounds_whole_once_however_many_runs_it_answers(every_look, asked):
    from .fakes import job_issue
    issues = StampedIssues([job_issue(1, "PRREVIEW-Old~1", "done", inputs={"pr": 5, "head": H1, "name": "Old"}),
                            job_issue(2, "GATE-Gone~1", "available", inputs={"pr": 99})])
    numbers = [21, 22, 23]
    nodes = [node(n, H2, paths=folder(f"R{n}")) for n in numbers] + [node(7, H2, paths=folder("Bar"))]
    leases = Leases("intake:run-3", {ask(n, "host-1"): lease(f"intake:host-1 for #{n}") for n in numbers[:asked]})
    ctx = context(ContentGH(nodes), per_run=10)
    ctx.board = boardmod.Board(ctx.cfg, gh=issues)
    ctx.board.incremental = True                     # (as every `board` command sets it)
    out = intake.sync_pr_reviews(ctx, lock=leases)
    assert out.count("#21: done for the run that asked for it") == (1 if asked else 0)
    assert sorted(j.id for j in ctx.board.kind_jobs("prreview") if j.state == "available") == [
        "PRREVIEW-Bar~1", "PRREVIEW-R21~1", "PRREVIEW-R22~1", "PRREVIEW-R23~1"]
    whole = [p for p in issues.paths if ",kind:prreview&" in p and "&since=" not in p]
    gates = [p for p in issues.paths if ",kind:gate&state=open" in p and "&since=" not in p]
    assert len(whole) == 1 and len(gates) == 1


# --- requests: done means done -------------------------------------------------------------------------------------

def test_a_request_whose_step_left_its_pull_request_to_the_next_run_stays_for_its_run(every_look):
    log: list = []
    key = ask(12, "host-1")
    gh = Watched([node(12, H2), node(7, H2, paths=folder("Bar"))], log)
    pushes = [lambda: gh.nodes.__setitem__(0, node(12, H3))]       # once: between its read by number and its slice
    gh.on_read = lambda: pushes and pushes.pop()()
    leases = Leases("intake:run-3", {key: lease("intake:host-1 for #12")}, log=log)
    out, board = run(gh, FakeBoard(jobs=[review_job(40, 1, 12, H1, "done")]), lock=leases, batch=1)
    assert out[:2] == [f"#12: left to the next run (its head moved to {H3[:7]} since this run listed it)",
                       ("#12: not done for the run that asked for it (the step left it to the next run); "
                        "left to that run")]
    assert "#12: done for the run that asked for it" not in out
    assert key in leases.leases and ("release", key) not in log and intake.request_standing(leases, key) is True
    # The pass leaves #12 alone, and goes on with #7.
    assert created(board) == [("PRREVIEW-Bar~1", 7)] and [e for e in log if e[0] == "read"] == [("read", [12]),
                                                                                                ("read", [7])]


def test_a_run_for_one_pull_request_asks_with_a_request_that_lives_as_long_as_it_waits(one_pr, capsys):
    one_pr.leases.now = lambda: 50_000 + one_pr.clock[0]
    one_pr.leases.leases[LOCK] = {"owner": "intake:run-3", "acquired_at": 50_000, "expires_at": 60_000}
    live: list = []
    one_pr.on_sleep = lambda n: live.append(claims.lease_live(one_pr.leases.leases.get(one_pr.ask),
                                                              int(one_pr.leases.now())))
    assert one_pr.main() == 0
    assert capsys.readouterr().out.splitlines()[-1].endswith("; #12 left to the next run")
    assert len(live) == intake.SINGLE_WAIT / intake.TURN_POLL and all(live)     # live at every look, to the last


@pytest.mark.parametrize("stop", [claims.LeaseLost(f"the lease {LOCK} was lost: another owner holds it"),
                                  GHHalt("HTTP 401: Bad credentials"), GHRateLimited("API rate limit exceeded", 0.0)],
                         ids=["lease lost", "halt", "rate limited"])
def test_a_step_done_for_a_run_stops_the_pass_when_the_lock_is_lost_or_github_refuses_the_account(every_look, stop):
    gh = Watched([node(12, H2), node(7, H2, paths=folder("Bar"))], [])

    def stopped():
        raise stop
    gh.on_number = stopped
    leases = Leases("intake:run-3", {ask(12, "host-1"): lease("intake:host-1 for #12")})
    with pytest.raises(type(stop)):
        run(gh, FakeBoard(), lock=leases, batch=1)


def test_a_step_for_a_run_whose_label_removal_for_a_layout_request_is_refused_keeps_the_request(every_look, tmp_path):
    layoutask.save(tmp_path, {"12": {"head": H2, "needs": {"Foo": ["order"]}}})
    key = ask(12, "host-1")
    leases = Leases("intake:run-3", {key: lease("intake:host-1 for #12")})
    accepted = review_job(40, 1, 12, H2, "done")
    gh = ContentGH([node(12, H2, labels=[LABEL])], refuse=True, blobs="unread",
                   files=verdict_file(accepted, "accepted", H2))
    out = intake.sync_pr_reviews(context(gh, FakeBoard(jobs=[accepted]), state=tmp_path), lock=leases)
    assert out[0].startswith(f"#12: {LABEL} on {REPO} not removed (gh api -X DELETE ")
    assert out[1].startswith("#12: not done for the run that asked for it (its label could not be written: ")
    assert key in leases.leases


def test_an_expired_request_written_again_before_its_deletion_stays(every_look):
    key = ask(12, "host-1")

    class AskedAgain(Leases):
        def read(self, key_):
            found = super().read(key_)
            if key_ == key and found and not claims.lease_live(found, int(time.time())):
                self.leases[key] = lease("intake:host-1 for #12")      # its run asks again, right after this read
            return found
    leases = AskedAgain("intake:run-3", {key: lease("intake:host-1 for #12", ttl=-60)})
    gh = Watched([node(12, H2)], [])
    gh.fail_numbers = True
    run(gh, FakeBoard(), lock=leases)
    assert claims.lease_live(leases.leases.get(key), int(time.time()))


def test_a_pull_request_that_rest_gives_nothing_for_is_left_to_the_next_run():
    accepted = review_job(40, 1, 21, H1, "done")
    gh = MovedGH([node(21, H1)], {}, failing=True, files=verdict_file(accepted, "accepted", H1), pulls={21: {}})
    out, board = run(gh, FakeBoard(jobs=[accepted]))
    assert out == ["#21: left to the next run (it could not be read again: GitHub gave nothing)"]
    assert gh.writes == [] and board.created == []


# --- the closing of rounds, the checks of the text, labels -----------------------------------------------------------

def test_a_pass_cut_off_in_its_first_slice_has_closed_the_rounds_of_closed_pull_requests():
    gone = review_job(42, 1, 13, H1, "available", name="Bar")
    gh = ContentGH([node(12, H2)], pulls={13: {"number": 13, "state": "closed", "head": {"sha": H1}}})
    board = Logged([], jobs=[gone], fail_at=1)
    with pytest.raises(GHError):
        run(gh, board)
    assert board.states == [("PRREVIEW-Bar~1", "done")]


@pytest.mark.parametrize("push", [False, True], ids=["unmoved", "pushed after its slice"])
def test_a_pull_request_pushed_after_its_slice_gets_no_check_of_its_text_for_the_head_it_left(push):
    done = review_job(40, 1, 12, H1, "done")
    log: list = []
    gh = Watched([node(12, H1, labels=[LABEL]), node(7, H2, paths=folder("Bar"))], log,
                 pulls=text_pr(12, body="It builds Foo and Bar.\n"), files=verdict_read(done, "accepted", H1, "older"))

    def third_read():                           # after the slices of #7 and #12: the read ahead of the checks
        if push and len([e for e in log if e[0] == "read"]) == 3:
            gh.nodes[0] = node(12, H2, labels=[LABEL])
    gh.on_read = third_read
    out, board = run(gh, FakeBoard(jobs=[done]), batch=1, text_per_run=10)
    assert [e[1] for e in log if e[0] == "read"] == [[7], [12], [12]]
    checks = [(job.id, job.inputs["head"]) for job, _s, _p in board.created if job.inputs.get("text_check")]
    if push:
        assert checks == [] and f"#12: text not checked (its head moved to {H2[:7]} since its slice was read)" in out
    else:
        assert checks == [("PRREVIEW-Foo~2", H1)]


class ManyLabels(ContentGH):
    """`ContentGH` whose pull requests carry every label of their node (`node`): the listing gives the first 50 of
    them and says there are more, the batch read the first `prbatch.LABELS` likewise, and REST all of them
    (`issues/N/labels`, `pulls/N`)."""

    def __init__(self, nodes, **kw):
        super().__init__(nodes, rest_pulls=True, **kw)
        self.label_reads, self.fail_labels = 0, False

    def graphql(self, query, **variables):
        answer = copy.deepcopy(super().graphql(query, **variables))
        if "pullRequest" not in query:
            return answer
        size = prbatch.LABELS if "fragment PullFields" in query else 50
        repo = answer.get("repository") or {}
        for n in (repo.get("pullRequests") or {}).get("nodes") or [v for v in repo.values() if isinstance(v, dict)]:
            if isinstance(n.get("labels"), dict):
                names = n["labels"].get("nodes") or []
                n["labels"] = {"pageInfo": {"hasNextPage": len(names) > size}, "nodes": names[:size]}
        return answer

    def api(self, path, paginate=False):
        m = re.fullmatch(r"repos/[^/]+/[^/]+/issues/(\d+)/labels\?per_page=100", path)
        if m:
            self.label_reads += 1
            if self.fail_labels:
                raise GHError(f"GET {path}: HTTP 502")
            every = next(n for n in self.nodes if n["number"] == int(m.group(1)))["labels"]["nodes"]
            return [dict(x) for x in (every if paginate else every[:100])]       # (one page unless paginated)
        return super().api(path, paginate)


def test_a_pull_request_with_more_than_a_page_of_labels_is_decided_on_all_of_them():
    # #21 carries 120 labels, the review label last: the listing reads them all (its first page, then REST), and its
    # own read under the lock is by REST, the batch giving a page of them. The label is on in both: #21 is decided.
    gh = ManyLabels([node(21, H2, labels=[f"topic-{n}" for n in range(119)] + [LABEL])])
    out, _board = run(gh, FakeBoard(jobs=[review_job(40, 1, 21, H1, "done")]))
    assert out == [f"#21: {LABEL} removed (head moved)", "#21: PRREVIEW-Foo~2 created"]
    assert gh.label_reads == 1 and [path for _verb, path, _ in gh.writes] == [f"repos/{REPO}/issues/21/labels/{LABEL}"]


# --- requests: an oid of their own, deleted whatever they hold -----------------------------------------------------

@needs_git
def test_a_request_written_again_within_one_second_has_an_oid_of_its_own(tmp_path, monkeypatch):
    for name in ("GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE"):
        monkeypatch.setenv(name, "1000000000 +0000")
    monkeypatch.setattr(claims.time, "time", lambda: 1_000_000_000.5)
    lock = local_claims(tmp_path, bare(tmp_path), "intake:host-1 for #12")
    key = intake.turn_key(PROJECT, 12, lock.owner)
    ref = f"{claims.NS}/{key}"
    assert intake.ask_for_turn(lock, key, 60) == claims.ACQUIRED
    first = lock.remote_oid(ref)
    lock.release(key, force=True, expect=first)                 # a pass answered it
    assert lock.remote_oid(ref) == ""
    assert intake.ask_for_turn(lock, key, 60) == claims.ACQUIRED
    assert lock.remote_oid(ref) not in ("", first)


@needs_git
def test_a_request_answered_is_deleted_by_its_oid_whatever_its_commit_holds(tmp_path):
    lock = local_claims(tmp_path, bare(tmp_path), "intake:run-3")
    lock.ensure_repo()
    ref = f"{claims.NS}/{intake.turn_key(PROJECT, 12, 'intake:host-1 for #12')}"
    tree = lock._git("hash-object", "-t", "tree", "-w", "--stdin", stdin="").stdout.strip()
    made = lock._git("commit-tree", tree, stdin="a request written by hand\n").stdout.strip()
    assert lock._git("push", "origin", f"{made}:{ref}").returncode == 0
    [(key, oid)] = intake.turn_requests(lock, PROJECT)[12].items()
    lock.release(key, force=True, expect="0" * 40)              # (another oid than the listing's: it stays)
    assert lock.remote_oid(ref) == made
    lock.release(key, force=True, expect=oid)
    assert lock.remote_oid(ref) == ""


# --- lease commits that cannot be written, leases that cannot be read ------------------------------------------------

def failing(lock, command: str):
    """`lock`, whose git `command` fails (as on a full disk) while its other git commands work."""
    real = lock._git

    def git(*args, stdin=None):
        if args[0] == command:
            return subprocess.CompletedProcess(args, 128, "", "fatal: unable to write: No space left on device")
        return real(*args, stdin=stdin)
    lock._git = git
    return lock


@needs_git
@pytest.mark.parametrize("command", ["commit-tree", "hash-object"])
def test_a_lease_that_cannot_be_written_is_an_error_and_leaves_the_ref_as_it_was(tmp_path, command):
    remote = bare(tmp_path)
    ref = f"{claims.NS}/{LOCK}"
    holder = local_claims(tmp_path, remote, "intake:run-3")
    assert holder.acquire(LOCK, intake.SINGLE_TTL) == claims.ACQUIRED
    intake.give_up(holder, PROJECT, None, {}, time.monotonic())        # free: a lease that has run out
    free = holder.remote_oid(ref)
    taker = failing(local_claims(tmp_path, remote, "intake:host-1 for #12"), command)
    assert taker.acquire(LOCK, intake.SINGLE_TTL) == claims.ERROR and holder.remote_oid(ref) == free
    # A renewal, and a release with a record, that cannot write their lease: the ref keeps the lease it held.
    assert holder.acquire(LOCK, intake.SINGLE_TTL) == claims.ACQUIRED
    held = holder.remote_oid(ref)
    failing(holder, command)
    assert holder.renew(LOCK, intake.SINGLE_TTL) == claims.ERROR and holder.remote_oid(ref) == held
    intake.give_up(holder, PROJECT, None, {}, time.monotonic())
    assert holder.remote_oid(ref) == held


@needs_git
def test_a_job_lease_a_comment_holds_for_hours_is_not_taken_after_a_worker_s_lifetime_when_it_cannot_be_read(tmp_path):
    remote = bare(tmp_path)
    key = claims.job_key(PROJECT, "PRREVIEW-Foo~1")
    commenter = local_claims(tmp_path, remote, "reviewer-one/comment")
    assert commenter.acquire(key, boardpr.COMMENT_CLAIM_TTL) == claims.ACQUIRED
    taker = without_fetch(local_claims(tmp_path, remote, "operator-one/w1"))
    now = [10_000.0]
    clocked(taker, now)
    ttl = example_config().claims.job_ttl_seconds
    assert worker.take_job_lease(taker, key, ttl) == claims.HELD
    now[0] = 10_000.0 + ttl + 1                         # a worker's lease would have run out by now: this one need not
    assert worker.take_job_lease(taker, key, ttl) == claims.HELD
    now[0] = 10_000.0 + boardpr.COMMENT_CLAIM_TTL
    assert worker.take_job_lease(taker, key, ttl) == claims.HELD
    now[0] = 10_000.0 + boardpr.COMMENT_CLAIM_TTL + 1
    assert worker.take_job_lease(taker, key, ttl) == claims.ACQUIRED


def test_the_fence_closes_on_the_steady_clock_when_the_wall_clock_is_set_back():
    # Taken at 1000.4 by the wall clock (the lease runs to 1900), 4999.6 + 0.4 by the steady one; the wall clock is
    # then set back 60 s.
    wall, steady = [1000.4], [5000.0]
    beat = claims.Heartbeat(Leases("intake:run-3", {LOCK: lease("intake:run-3")}), LOCK, 900, 180,
                            clock=lambda: wall[0], steady=lambda: steady[0], since=1000, steady_since=4999.6)
    steady[0], wall[0] = 5899.5, 1839.5
    beat.check()
    steady[0], wall[0] = 5899.7, 1839.7                 # 900 s after the push began, by the steady clock
    with pytest.raises(claims.LeaseLost):
        beat.check()
    # A renewal begun at 1180.9 (5180.9): its lease runs to 2080, and the fence closes 900 s after 1180 by the
    # steady clock, wherever the wall clock is.
    wall, steady = [1000.4], [5000.0]
    beat = claims.Heartbeat(Leases("intake:run-3", {LOCK: lease("intake:run-3")}), LOCK, 900, 180,
                            clock=lambda: wall[0], steady=lambda: steady[0], since=1000, steady_since=4999.6)
    wall[0], steady[0] = 1180.9, 5180.9
    beat.beat()
    steady[0], wall[0] = 6079.9, 2019.9
    beat.check()
    steady[0], wall[0] = 6080.1, 2020.1
    with pytest.raises(claims.LeaseLost):
        beat.check()


@needs_git
def test_a_refused_push_after_which_the_namespace_cannot_be_read_is_an_error(tmp_path):
    remote = bare(tmp_path)
    holder = local_claims(tmp_path, remote, "intake:run-3")
    assert holder.acquire(LOCK, intake.SINGLE_TTL) == claims.ACQUIRED
    intake.give_up(holder, PROJECT, None, {}, time.monotonic())
    taker = local_claims(tmp_path, remote, "intake:host-1 for #12")
    real, pushed = taker._git, []

    def git(*args, stdin=None):
        if args[0] == "push":
            pushed.append(args)
            return subprocess.CompletedProcess(args, 1, "", "error: failed to push some refs")
        if args[0] == "ls-remote" and pushed:
            return subprocess.CompletedProcess(args, 128, "", "fatal: unable to access")
        return real(*args, stdin=stdin)
    taker._git = git
    assert taker.acquire(LOCK, intake.SINGLE_TTL) == claims.ERROR and len(pushed) == 1


@needs_git
@pytest.mark.parametrize("message", ["[]", '"held"', "5"])
def test_a_lease_ref_whose_commit_holds_json_but_no_lease_is_held(tmp_path, message):
    remote = bare(tmp_path)
    writer = local_claims(tmp_path, remote, "intake:run-3")
    writer.ensure_repo()
    tree = writer._git("hash-object", "-t", "tree", "-w", "--stdin", stdin="").stdout.strip()
    made = writer._git("commit-tree", tree, stdin=message + "\n").stdout.strip()
    assert writer._git("push", "origin", f"{made}:{claims.NS}/{LOCK}").returncode == 0
    taker = local_claims(tmp_path, remote, "intake:host-1 for #12")
    assert taker.acquire(LOCK, intake.SINGLE_TTL) == claims.HELD and taker.remote_oid(f"{claims.NS}/{LOCK}") == made


@needs_git
def test_a_dry_run_deletes_no_request(tmp_path):
    remote = bare(tmp_path)
    run_ = local_claims(tmp_path, remote, "intake:host-1 for #12")
    key = intake.turn_key(PROJECT, 12, run_.owner)
    assert intake.ask_for_turn(run_, key, 60) == claims.ACQUIRED
    oid = run_.remote_oid(f"{claims.NS}/{key}")
    dry = local_claims(tmp_path, remote, "intake:run-3")
    dry.dry_run = True
    assert not dry.release(key, force=True, expect=oid) and run_.remote_oid(f"{claims.NS}/{key}") == oid


# --- closing the rounds of closed pull requests, and the requests that expired ---------------------------------------

class RefusingBoard(FakeBoard):
    """A board whose state write fails for the jobs `refused` names."""

    def __init__(self, refused, jobs=()):
        super().__init__(jobs=list(jobs))
        self.refused = set(refused)

    def set_state(self, job, state: str, comment: str = "", expect: str = "", labels=()) -> bool:
        if job.id in self.refused:
            raise GHError(f"POST issues/{job.number}/labels: HTTP 502")
        return super().set_state(job, state, comment, expect, labels)


def test_a_round_of_a_closed_pull_request_that_cannot_be_closed_stops_nothing_else():
    gone, other = review_job(42, 1, 13, H1, "available", name="Bar"), review_job(43, 1, 14, H1, "available", name="Baz")
    gh = ContentGH([node(12, H2)], pulls={13: {"number": 13, "state": "closed", "head": {"sha": H1}},
                                          14: {"number": 14, "state": "closed", "head": {"sha": H1}}})
    out, board = run(gh, RefusingBoard({"PRREVIEW-Bar~1"}, jobs=[gone, other]))
    assert out == ["#13: PRREVIEW-Bar~1 not checked (POST issues/42/labels: HTTP 502)",
                   "#14: PRREVIEW-Baz~1 superseded", "#12: PRREVIEW-Foo~1 created"]
    assert board.states == [("PRREVIEW-Baz~1", "done")] and created(board) == [("PRREVIEW-Foo~1", 12)]


def test_an_expired_request_is_said_deleted_only_when_it_was(every_look):
    key = ask(12, "host-1")
    leases = Leases("intake:run-3", {key: lease("intake:host-1 for #12", ttl=-60)})
    leases.refused.add(key)
    gh = Watched([node(12, H2)], [])
    gh.fail_numbers = True
    out, _board = run(gh, FakeBoard(), lock=leases)
    assert key in leases.leases and not [line for line in out if "stopped waiting deleted" in line]


# --- the record of the settle: who reads it, who leaves it -----------------------------------------------------------

@pytest.mark.parametrize("caller", ["full sync", "reviews-only pass"])
def test_a_pass_reads_the_record_handed_over_and_gives_the_lock_up_with_its_own(monkeypatch, caller):
    cfg = example_config()
    cfg.prreview.enabled = True
    leases = Leases("intake:run-3", {LOCK: {"owner": "intake:host-9 for #9", "acquired_at": 0, "expires_at": 0,
                                            "handed_over": {"Foo": 10.0}}})
    monkeypatch.setattr(intake, "board_lock", lambda cfg, ctx, pr=0: leases)
    given: list = []

    def step(ctx, only=0, lock=None, out=None, settle=0.0, last_filed=None):
        given.append(settle)
        last_filed["Bar"] = time.monotonic()           # (the pass files a round of Bar)
        return out
    monkeypatch.setattr(intake, "sync_pr_reviews", step)
    if caller == "full sync":
        intake.locked_pr_reviews(run_context(cfg), leases)
    else:
        assert cli.board_run(board_args("sync", "--reviews-only", "--yes"), cfg, run_context(cfg)) == 0
    assert given == [{"Foo": intake.SETTLE - 10}]
    left = leases.leases[LOCK]
    assert left["expires_at"] == 0 and set(left["handed_over"]) == {"Bar", "Foo"}
    assert left["handed_over"]["Bar"] < 1 and 10 <= left["handed_over"]["Foo"] < 11


def test_the_rounds_of_a_step_done_for_a_run_enter_the_record(every_look):
    leases = Leases("intake:run-3", {ask(12, "host-1"): lease("intake:host-1 for #12")})
    filed: dict = {}
    _out, board = run(ContentGH([node(12, H2)]), FakeBoard(), lock=leases, last_filed=filed)
    assert created(board) == [("PRREVIEW-Foo~1", 12)] and list(filed) == ["Foo"] and filed["Foo"] is not None


def test_a_round_is_recorded_when_its_creation_answers_and_as_filed_at_the_hand_over_when_it_does_not(monkeypatch):
    log: list = []
    clock = stepping(monkeypatch, log)
    filed: dict = {}
    intake.sync_pr_reviews(context(ContentGH([node(12, H2)])), only=12, last_filed=filed)
    assert filed == {"Foo": clock[0]}
    filed.clear()
    with pytest.raises(GHError):
        intake.sync_pr_reviews(context(ContentGH([node(12, H2)]), Logged([], fail_at=1)), only=12, last_filed=filed)
    assert filed == {"Foo": None}


@pytest.mark.parametrize("age", [-5.0, float("inf"), float("nan"), "soon", None])
def test_a_record_with_an_age_out_of_range_is_no_record(age):
    leases = Leases("intake:run-3")
    leases.replaced[LOCK] = {"owner": "intake:host-9 for #9", "expires_at": 0, "handed_over": {"Foo": age, "Bar": 4}}
    assert intake.handed_over(leases, PROJECT) is None
    leases.replaced[LOCK]["handed_over"]["Foo"] = 5
    assert intake.handed_over(leases, PROJECT) == {"Foo": 5.0, "Bar": 4.0}


def test_a_pass_waits_for_every_name_of_the_record_before_its_listing(monkeypatch):
    log: list = []
    clock = stepping(monkeypatch, log)
    board = LaggingBoard(lambda: clock[0], 15, jobs=[review_job(40, 1, 12, H1, "done")])
    board.create(review_job(0, 2, 12, H2, "available"))       # the round the last holder filed as it gave the lock up
    intake.sync_pr_reviews(context(Watched([node(12, H2)], log), board), settle={"Foo": 20.0})
    assert board.made == ["PRREVIEW-Foo~2"] and log[:2] == [("sleep", 20.0), ("listing",)]


def test_a_run_whose_pull_request_gains_a_folder_while_it_waits_waits_for_that_name_too(monkeypatch):
    log: list = []
    stepping(monkeypatch, log)
    gh = Watched([node(12, H2)], log)
    waiting = intake.time.sleep

    def wait_and_push(seconds):
        waiting(seconds)
        gh.nodes[0] = node(12, H3, paths=(*folder("Foo"), *folder("Bar")))
    monkeypatch.setattr(intake.time, "sleep", wait_and_push)
    out = intake.sync_pr_reviews(context(gh, FakeBoard()), only=12, settle={"Foo": 20.0, "Bar": 25.0})
    assert [e for e in log if e[0] in ("by number", "sleep")] == [
        ("by number", [12]), ("sleep", 20.0), ("by number", [12]), ("sleep", 5.0), ("by number", [12])]
    assert sorted(out) == ["#12: PRREVIEW-Bar~1 created", "#12: PRREVIEW-Foo~1 created"]


# --- what a pass reads, and what it leaves alone -------------------------------------------------------------------

def test_a_closed_pull_request_done_for_its_run_is_not_checked_again_by_the_pass(every_look):
    gone = review_job(42, 1, 9, H1, "available", name="Baz")
    leases = Leases("intake:run-3", {ask(9, "host-1"): lease("intake:host-1 for #9")})
    out, _board = run(ContentGH([node(7, H2, paths=folder("Bar"))]), FakeBoard(jobs=[gone]), lock=leases)
    assert "#9: done for the run that asked for it" in out
    assert [line for line in out if "PRREVIEW-Baz~1" in line] == [
        f"#9: PRREVIEW-Baz~1 not checked (GET repos/{REPO}/pulls/9: 404)"]


class ClosedLater(Watched):
    """`Watched` whose batch reads give #12 as closed once `closing` is set."""
    closing = False

    def graphql(self, query, **variables):
        answer = super().graphql(query, **variables)
        if self.closing and "fragment PullFields" in query and answer["repository"].get("p12"):
            answer["repository"]["p12"]["state"] = "CLOSED"
        return answer


def text_due(gh, log, **over):
    """A pass in which #12 is due a check of its text (accepted, its text changed since) and #7 a round."""
    done = review_job(40, 1, 12, H1, "done")
    out, board = run(gh, FakeBoard(jobs=[done]), batch=1, text_per_run=10, **over)
    return out, [(job.id, job.inputs["head"]) for job, _s, _p in board.created if job.inputs.get("text_check")]


def due_nodes():
    return [node(12, H1, labels=[LABEL]), node(7, H2, paths=folder("Bar"))]


def due_files():
    return {"pulls": text_pr(12, body="It builds Foo and Bar.\n"),
            "files": verdict_read(review_job(40, 1, 12, H1, "done"), "accepted", H1, "older")}


def test_a_pull_request_closed_after_its_slice_gets_no_check_of_its_text():
    log: list = []
    gh = ClosedLater(due_nodes(), log, **due_files())
    gh.on_read = lambda: setattr(gh, "closing", len([e for e in log if e[0] == "read"]) == 3)
    out, checks = text_due(gh, log)
    assert checks == [] and "#12: text not checked (it was closed since its slice was read)" in out


def test_a_pass_with_no_room_for_a_check_of_the_text_reads_nothing_for_it():
    log: list = []
    _out, checks = text_due(Watched(due_nodes(), log, **due_files()), log, per_run=1, label_waits_for_checks=False)
    assert checks == [] and [e[1] for e in log if e[0] == "read"] == [[7], [12]]
    # With `label_waits_for_checks` the label of #12 waits for that check: it has a room of its own, one a run, and
    # #12 is read again before it is filed.
    log.clear()
    _out, checks = text_due(Watched(due_nodes(), log, **due_files()), log, per_run=1)
    assert checks == [("PRREVIEW-Foo~2", H1)] and [e[1] for e in log if e[0] == "read"] == [[7], [12], [12]]


def test_a_pull_request_whose_labels_past_the_first_page_cannot_be_read_is_left_to_the_next_run():
    gh = ManyLabels([node(21, H2, labels=[f"topic-{n}" for n in range(119)] + [LABEL])])
    gh.fail_labels = True
    out, board = run(gh, FakeBoard(jobs=[review_job(40, 1, 21, H1, "done")]))
    assert out == [f"#21: left to the next run ({LABEL} was added since this run listed it)"]
    assert gh.writes == [] and board.created == []


# --- a full sync whose creation waits for a write slot ---------------------------------------------------------------

def test_a_full_sync_whose_creation_waits_for_a_write_slot_files_no_round_twice():
    from .test_board_incremental import Clocked, titled
    gh = Clocked()
    gh.put(1, "GATE-Alpha~1")
    ctx = context(ContentGH([node(12, H2)]))
    ctx.board = boardmod.Board(ctx.cfg, gh=gh)
    ctx.board.incremental = True
    ctx.board.all_jobs()                                # the full sync's whole read

    def slot():                                         # this run's gate round waits 400 s for a write slot; 50 s
        gh.at += 50                                     # in, another run files #12's round
        gh.put(9, "PRREVIEW-Foo~1", inputs={"pr": 12, "head": H2, "owner": "carol", "name": "Foo", "folder": "Foo"})
        gh.at += 350
    gh.on_write = slot
    ctx.board.create(boardmod.new_job("GATE-Gamma~1"))
    gh.on_write = None
    out = intake.sync_pr_reviews(ctx)                   # the review step
    assert titled(gh, "PRREVIEW-Foo~1") == [9] and not [line for line in out if "created" in line]



# --- a round set done whose closing failed; the step that closes such rounds ------------------------------------------

class Unclosing(FakeBoard):
    """A board whose closing of an issue fails while `fails` is set."""
    fails = True

    def close(self, job, comment: str, label: str) -> None:
        if self.fails:
            raise GHError(f"PATCH issues/{job.number}: HTTP 502")
        super().close(job, comment, label)


def closed_pr(number: int) -> dict:
    return {number: {"number": number, "state": "closed", "head": {"sha": H1}}}


def test_a_round_set_done_whose_closing_failed_is_closed_by_a_later_pass():
    gone = review_job(42, 1, 13, H1, "available", name="Bar")
    gh = ContentGH([node(12, H2)], pulls=closed_pr(13))
    board = Unclosing(jobs=[gone])
    out, _board = run(gh, board)
    assert out[0] == "#13: PRREVIEW-Bar~1 set done, not closed (PATCH issues/42: HTTP 502)"
    assert gone.state == "done" and boardmod.SUPERSEDED_LABEL in gone.labels and not gone.closed
    board.fails = False
    out, _board = run(gh, board)
    assert out[0] == "#13: PRREVIEW-Bar~1 closed (set done as superseded by an earlier run)" and gone.closed
    out, _board = run(gh, board)
    assert not [line for line in out if "PRREVIEW-Bar~1" in line]


@pytest.mark.parametrize("stop", [claims.LeaseLost(f"the lease {LOCK} was lost: another owner holds it"),
                                  GHHalt("HTTP 401: Bad credentials")], ids=["lease lost", "halt"])
def test_a_lost_lock_or_a_halt_while_closing_a_closed_pull_request_s_round_stops_the_pass(stop):
    class Stopping(FakeBoard):
        def set_state(self, job, state, comment="", expect="", labels=()):
            raise stop
    with pytest.raises(type(stop)):
        run(ContentGH([node(12, H2)], pulls=closed_pr(13)), Stopping(jobs=[review_job(42, 1, 13, H1, "available",
                                                                                     name="Bar")]))


# --- releases, and the start of a lease --------------------------------------------------------------------------

@needs_git
def test_a_release_answers_whether_it_wrote(tmp_path):
    remote = bare(tmp_path)
    ref = f"{claims.NS}/{LOCK}"
    mine = local_claims(tmp_path, remote, "intake:run-3")
    other = local_claims(tmp_path, remote, "intake:host-1 for #12")
    assert not mine.release(LOCK)                                           # no ref
    assert other.acquire(LOCK, intake.SINGLE_TTL) == claims.ACQUIRED
    held = other.remote_oid(ref)
    assert not mine.release(LOCK) and not mine.release(LOCK, record={})      # another owner's lease
    assert not other.release(LOCK, expect="0" * 40)                         # the ref holds another oid
    assert not mine.release(LOCK, force=True, expect="0" * 40)
    real = other._git
    other._git = lambda *args, stdin=None: (subprocess.CompletedProcess(args, 1, "", "error: failed to push some refs")
                                            if args[0] == "push" else real(*args, stdin=stdin))
    assert not other.release(LOCK) and not other.release(LOCK, record={})    # its push refused
    assert not other.release(LOCK, force=True, expect=held) and other.remote_oid(ref) == held
    other._git = real
    assert other.release(LOCK, record={"Foo": 1.0}) and not claims.lease_live(other.read(LOCK), int(time.time()))
    assert other.release(LOCK) and other.remote_oid(ref) == ""              # its own lease, run out: deleted


def test_the_start_of_a_lease_is_a_whole_second_on_both_clocks(monkeypatch):
    monkeypatch.setattr(claims.time, "time", lambda: 1000.9)
    monkeypatch.setattr(claims.time, "monotonic", lambda: 5000.9)
    since, steady = claims.lease_start()
    assert since == 1000 and isinstance(since, int) and steady == pytest.approx(5000.0)


# --- leases that cannot be read: the host counts from its first sight -----------------------------------------------

@needs_git
def test_the_host_waits_for_an_unreadable_lease_from_its_first_sight_across_restarts(tmp_path, monkeypatch):
    remote = bare(tmp_path)
    key = claims.job_key(PROJECT, "REV-PKG-Foo")
    holder = local_claims(tmp_path, remote, "reviewer-one/comment")
    assert holder.acquire(key, boardpr.COMMENT_CLAIM_TTL) == claims.ACQUIRED
    bound = boardpr.COMMENT_CLAIM_TTL

    def restarted(at: float):
        """The worker of this host started again: a new `Claims`, its clocks at `at`."""
        return clocked(without_fetch(local_claims(tmp_path, remote, "operator-one/w1")), [at])
    assert worker.take_job_lease(restarted(10_000.0), key, 3600) == claims.HELD     # the first sight
    assert worker.take_job_lease(restarted(10_000.0 + bound), key, 3600) == claims.HELD
    # The holder renews: another oid, whose wait starts at its own first sight.
    monkeypatch.setattr(claims.time, "time", lambda: float(holder.read(key)["acquired_at"] + 600))
    assert holder.renew(key, boardpr.COMMENT_CLAIM_TTL) == claims.ACQUIRED
    monkeypatch.undo()
    assert worker.take_job_lease(restarted(10_000.0 + bound + 1), key, 3600) == claims.HELD
    assert worker.take_job_lease(restarted(10_000.0 + 2 * bound + 1), key, 3600) == claims.HELD
    lock = restarted(10_000.0 + 2 * bound + 2)
    assert worker.take_job_lease(lock, key, 3600) == claims.ACQUIRED and not lock.held_unread


@needs_git
def test_a_clock_set_back_does_not_shorten_the_wait_for_an_unreadable_lease(tmp_path):
    remote = bare(tmp_path)
    key = claims.job_key(PROJECT, "REV-PKG-Foo")
    assert local_claims(tmp_path, remote, "reviewer-one/comment").acquire(key, 3600) == claims.ACQUIRED
    lock = without_fetch(local_claims(tmp_path, remote, "operator-one/w1"))
    real, offset = [0.0], [50_000.0]        # seconds since the first sight; the wall clock reads `real` + `offset`
    lock.clock, lock.steady, lock.boot = lambda: real[0] + offset[0], lambda: 7_000.0 + real[0], lambda: "boot-1"
    assert lock.acquire(key, 3600) == claims.HELD and lock.held_unread
    real[0], offset[0] = 3601.0, 49_000.0   # the clock set back 1,000 s: 2,601 s on it, 3,601 s in fact
    assert lock.acquire(key, 3600) == claims.HELD
    real[0], offset[0] = 3700.0, 40_000.0   # set back past the first sight: it is in the future, and kept
    assert lock.acquire(key, 3600) == claims.HELD
    real[0] = 3700.0 + 3601                 # 3,601 s since then on both clocks, still before the first sight's time
    assert lock.acquire(key, 3600) == claims.HELD
    real[0] = 13_601.0                      # 3,601 s past the first sight on the wall clock
    assert lock.acquire(key, 3600) == claims.ACQUIRED


@needs_git
def test_a_reviewing_comment_claims_a_job_whose_lease_cannot_be_read_once_the_bound_has_passed(tmp_path, monkeypatch):
    remote = bare(tmp_path)
    key = claims.job_key(PROJECT, "REV-PKG-Foo")
    assert local_claims(tmp_path, remote, "operator-two/w9").acquire(key, 3600) == claims.ACQUIRED     # a dead worker's
    real = claims.Claims._git

    def git(self, *args, stdin=None):                   # the board host cannot fetch that lease's commit
        if args[0] == "fetch":
            return subprocess.CompletedProcess(args, 128, "", "fatal: the remote end hung up unexpectedly")
        return real(self, *args, stdin=stdin)

    def ensure_repo(self):                              # (a local namespace, as `local_claims` sets up)
        if not self.gitdir.is_dir():
            subprocess.run(["git", "init", "-q", "--bare", str(self.gitdir)], check=True)
        real(self, "remote", "remove", "origin")
        real(self, "remote", "add", "origin", self.repo)
    monkeypatch.setattr(claims.Claims, "_git", git)
    monkeypatch.setattr(claims.Claims, "ensure_repo", ensure_repo)
    now = [100_000.0]
    monkeypatch.setattr(claims.time, "time", lambda: now[0])
    shared = clocked(claims.Claims(repo=str(remote), gitdir=tmp_path / "board-host.git", owner="board-bot/board",
                                   operator="board-bot", project=PROJECT), now)
    cfg = example_config()
    cfg.review.comment_reviewers = ["reviewer-one"]
    job = boardmod.new_job("REV-PKG-Foo")
    job.number, job.state, job.inputs = 7, "available", {"board_pr": 12}
    ctx = SimpleNamespace(cfg=cfg, board=FakeBoard(jobs=[job]))
    comments = [{"id": 5, "user": {"login": "reviewer-one"}, "body": "reviewing (chatgpt)"}]

    def scan() -> list[str]:
        out: list[str] = []
        boardpr.reviews_for(ctx, job, comments, "a" * 40, [job], shared, 12, out)
        return out
    waits = ["REV-PKG-Foo: claim by reviewer-one waits (its lease could not be read); tried again"]
    assert scan() == waits and "handled" not in job.inputs
    now[0] += max(boardpr.COMMENT_CLAIM_TTL, cfg.claims.job_ttl_seconds)
    assert scan() == waits
    now[0] += 1
    assert scan() == ["REV-PKG-Foo claimed by reviewer-one"] and job.inputs["handled"] == [5]


@needs_git
def test_a_worker_skips_a_job_whose_lease_it_cannot_read_and_takes_it_after_the_bound_even_restarted(
        tmp_path, monkeypatch):
    from tauceti_roadmap_worker.lanes import Context, LaneResult

    from .fakes import job_issue
    monkeypatch.setenv("TAUCETI_PROJECT_STATE", str(tmp_path / "state"))
    remote = bare(tmp_path)
    key = claims.job_key(PROJECT, "REV-PKG-Foo")
    commenter = local_claims(tmp_path, remote, "reviewer-one/comment")
    assert commenter.acquire(key, boardpr.COMMENT_CLAIM_TTL) == claims.ACQUIRED

    class Fails:
        agent_started = True

        def eligible(self, job, ctx_):
            return ""

        def run(self, job, ctx_):
            return LaneResult(job.id, "failed", "the checks failed")
    monkeypatch.setattr(worker, "lane_for", lambda job: Fails())
    cfg = example_config()

    def round_at(at: float) -> list[str]:
        """One round of the worker of this host, started again, its clocks at `at`."""
        lock = clocked(without_fetch(local_claims(tmp_path, remote, "operator-one/w1")), [at])
        gh = FakeIssuesGH([job_issue(1, "REV-PKG-Foo", "available")])
        ctx = Context(cfg=cfg, gh=gh, board=boardmod.Board(cfg, gh), claims=lock, worker_id="w1",
                      operator="operator-one", agent="codex", model="m")
        lines: list[str] = []
        worker.work_once(ctx, None, log=lines.append)
        return lines
    skipped = "skip REV-PKG-Foo: its lease could not be read"
    assert skipped in round_at(10_000.0)
    assert skipped in round_at(10_000.0 + cfg.claims.job_ttl_seconds + 1)     # a worker's lease would have run out
    assert skipped in round_at(10_000.0 + boardpr.COMMENT_CLAIM_TTL)
    started = round_at(10_000.0 + boardpr.COMMENT_CLAIM_TTL + 1)               # from the first sight, not the restart
    assert skipped not in started and any(line.startswith("start REV-PKG-Foo") for line in started)


# --- an unclaimed run's heartbeat over a lease it cannot read ---------------------------------------------------------

def times_out_once(lock):
    """`lock`, whose next `ls-remote` times out (`subprocess.run` raises), as a namespace that hangs does."""
    real, done = lock._git, []

    def git(*args, stdin=None):
        if args[0] == "ls-remote" and not done:
            done.append(args)
            raise subprocess.TimeoutExpired(["git", *args], 120)
        return real(*args, stdin=stdin)
    lock._git = git
    return lock


@needs_git
@pytest.mark.parametrize("restart", [False, True], ids=["one process", "restarted"])
def test_an_unclaimed_run_s_heartbeat_waits_for_a_lease_it_cannot_read_as_long_as_the_worker(
        tmp_path, monkeypatch, restart):
    from tauceti_roadmap_worker.lanes import Context, LaneResult

    from .fakes import job_issue
    monkeypatch.setenv("TAUCETI_PROJECT_STATE", str(tmp_path / "state"))
    remote = bare(tmp_path)
    key = claims.job_key(PROJECT, "REV-PKG-Foo")
    ref = f"{claims.NS}/{key}"
    commenter = local_claims(tmp_path, remote, "reviewer-one/comment")
    assert commenter.acquire(key, boardpr.COMMENT_CLAIM_TTL) == claims.ACQUIRED
    held = commenter.remote_oid(ref)
    cfg = example_config()
    cfg.claims.renew_seconds = 0.01

    class Waits:
        """A lane that runs until the heartbeat's first beat has taken the lease or lost it."""
        agent_started = True

        def eligible(self, job, ctx_):
            return ""

        def run(self, job, ctx_):
            wait_until(lambda: fenced(ctx_.gh) or commenter.remote_oid(ref) != held)
            return LaneResult(job.id, "failed", "the checks failed")
    monkeypatch.setattr(worker, "lane_for", lambda job: Waits())
    now = [10_000.0]
    lock = clocked(without_fetch(local_claims(tmp_path, remote, "operator-one/w1")), now)

    def round_() -> list[str]:
        gh = FakeIssuesGH([job_issue(1, "REV-PKG-Foo", "available")])
        ctx = Context(cfg=cfg, gh=gh, board=boardmod.Board(cfg, gh), claims=lock, worker_id="w1",
                      operator="operator-one", agent="codex", model="m")
        lines: list[str] = []
        worker.work_once(ctx, None, log=lines.append)
        return lines
    assert "skip REV-PKG-Foo: its lease could not be read" in round_()      # the first sight
    now[0] += 3601                                       # a worker's lease would have run out by now
    if restart:
        lock = clocked(without_fetch(local_claims(tmp_path, remote, "operator-one/w1")), now)
    times_out_once(lock)                                 # the acquisition answers ERROR: the round goes on unclaimed
    lines = round_()
    assert "REV-PKG-Foo: the lease could not be registered; proceeding unclaimed (fail-open)" in lines
    assert f"lease {key} lost: another owner holds it; nothing more is written for it" in lines
    assert commenter.remote_oid(ref) == held and commenter.read(key)["owner"] == "reviewer-one/comment"


# --- first sights on two clocks ---------------------------------------------------------------------------------------

@needs_git
def test_a_wall_clock_set_forward_takes_no_live_lease_that_cannot_be_read(tmp_path):
    remote = bare(tmp_path)
    holder = local_claims(tmp_path, remote, "intake:run-3")
    assert holder.acquire(LOCK, intake.LOCK_TTL) == claims.ACQUIRED      # a full pass's lock: 900 s to live
    taker = without_fetch(local_claims(tmp_path, remote, "intake:host-1 for #12"))
    real, ahead = [0.0], [0.0]
    taker.clock, taker.steady, taker.boot = lambda: 80_000.0 + real[0] + ahead[0], lambda: 300.0 + real[0], lambda: "b1"

    def take():
        return intake.take_reviews_lock(taker, PROJECT, ttl=intake.SINGLE_TTL)[0]
    assert take() == claims.HELD                         # the first sight
    real[0] = 5.0
    assert take() == claims.HELD
    real[0], ahead[0] = 6.0, 1000.0                      # the wall clock stepped forward 1,000 s
    assert take() == claims.HELD
    assert holder.renew(LOCK, intake.LOCK_TTL) == claims.ACQUIRED and holder.read(LOCK)["owner"] == "intake:run-3"


@needs_git
@pytest.mark.parametrize("boots", [("b1", "b2"), ("", "")], ids=["another boot id", "a steady clock behind"])
def test_after_a_restart_of_the_host_the_wait_counts_on_the_wall_clock_alone(tmp_path, boots):
    remote = bare(tmp_path)
    key = claims.job_key(PROJECT, "REV-PKG-Foo")
    assert local_claims(tmp_path, remote, "reviewer-one/comment").acquire(key, 3600) == claims.ACQUIRED

    def lock(wall: float, steady: float, boot: str):
        made = without_fetch(local_claims(tmp_path, remote, "operator-one/w1"))
        made.clock, made.steady, made.boot = lambda: wall, lambda: steady, lambda: boot
        return made
    assert lock(50_000.0, 9_000.0, boots[0]).acquire(key, 3600) == claims.HELD
    assert lock(50_000.0 + 3600, 60.0, boots[1]).acquire(key, 3600) == claims.HELD     # the host restarted
    assert lock(50_000.0 + 3601, 61.0, boots[1]).acquire(key, 3600) == claims.ACQUIRED


# --- the file of first sights -----------------------------------------------------------------------------------------

def unread_lease(tmp_path, key: str, ttl: int = 3600):
    """A live lease at `key` of another holder (returned first), and a `Claims` of this host that cannot fetch its
    commit, on the clocks `now` (returned last)."""
    remote = bare(tmp_path)
    holder = local_claims(tmp_path, remote, "reviewer-one/comment")
    assert holder.acquire(key, ttl) == claims.ACQUIRED
    now = [10_000.0]
    return holder, clocked(without_fetch(local_claims(tmp_path, remote, "operator-one/w1")), now), now


def sights(lock) -> dict:
    return json.loads(lock._sights_file().read_text(encoding="utf-8") or "{}")


@needs_git
@pytest.mark.parametrize("failing", ["_write_sights", "_read_sights"], ids=["write", "read"])
def test_a_first_sights_file_that_cannot_be_written_or_read_keeps_the_sight_in_memory(tmp_path, monkeypatch, failing):
    key = claims.job_key(PROJECT, "REV-PKG-Foo")
    _holder, lock, now = unread_lease(tmp_path, key)
    lock._sights_file().write_text("{}", encoding="utf-8")

    def fails(*args):
        raise OSError(errno.ENOSPC if failing == "_write_sights" else errno.EIO, "the disk said no")
    monkeypatch.setattr(claims, failing, fails)
    assert lock.acquire(key, 3600) == claims.HELD and lock.held_unread
    now[0] += 3600
    assert lock.acquire(key, 3600) == claims.HELD
    assert sights(lock) == {} and set(lock.unread) == {f"{claims.NS}/{key}"}
    now[0] += 1
    assert lock.acquire(key, 3600) == claims.ACQUIRED and lock.unread == {}
    # The reviews lock likewise: held, not an error.
    run_ = local_claims(tmp_path, tmp_path / "board.git", "intake:run-3")
    assert run_.acquire(LOCK, intake.LOCK_TTL) == claims.ACQUIRED
    taker = clocked(without_fetch(local_claims(tmp_path, tmp_path / "board.git", "intake:host-1 for #12")), now)
    assert intake.take_reviews_lock(taker, PROJECT, ttl=intake.SINGLE_TTL) == (
        claims.HELD, "pull-request reviews already running (its lease could not be read); left to that run")


@needs_git
def test_a_first_sight_kept_in_memory_goes_into_the_file_s_next_write(tmp_path, monkeypatch):
    key = claims.job_key(PROJECT, "REV-PKG-Foo")
    _holder, lock, now = unread_lease(tmp_path, key)
    real = claims._write_sights

    def full(fd, text):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(claims, "_write_sights", full)
    assert lock.acquire(key, 3600) == claims.HELD and not lock._sights_file().read_text(encoding="utf-8")
    monkeypatch.setattr(claims, "_write_sights", real)
    now[0] += 60
    assert lock.acquire(key, 3600) == claims.HELD and lock.unread == {}
    assert sights(lock)[f"{claims.NS}/{key}"]["at"] == 10_000.0                   # the sight of the first look
    restarted = clocked(without_fetch(local_claims(tmp_path, tmp_path / "board.git", "operator-one/w1")),
                        [10_000.0 + 3601])
    assert restarted.acquire(key, 3600) == claims.ACQUIRED


@needs_git
def test_entries_of_the_first_sights_file_older_than_a_day_past_their_bound_go_at_the_next_write(tmp_path):
    key = claims.job_key(PROJECT, "REV-PKG-Foo")
    _holder, lock, now = unread_lease(tmp_path, key)
    now[0] = 200_000.0

    def entry(at: float, bound: int = 3600) -> dict:
        return {"oid": "1" * 40, "at": at, "steady": 50.0, "boot": "boot-1", "bound": bound}
    old, kept, long = (f"{claims.NS}/roadmap/{PROJECT}/job/{name}" for name in ("Old", "Kept", "Long"))
    lock._sights_file().write_text(json.dumps({old: entry(now[0] - 3600 - claims.SIGHT_KEEP - 1),
                                               kept: entry(now[0] - 3600 - claims.SIGHT_KEEP),
                                               long: entry(now[0] - 3600 - claims.SIGHT_KEEP - 1, 7200)}),
                                   encoding="utf-8")
    assert lock.sighted(f"roadmap/{PROJECT}/job/Old") and old in sights(lock)      # (nothing changed: not written)
    assert lock.acquire(key, 3600) == claims.HELD                       # a first sight: written
    assert set(sights(lock)) == {kept, long, f"{claims.NS}/{key}"}


@needs_git
def test_a_first_sights_file_whose_lock_another_process_holds_too_long_keeps_the_sight_in_memory(
        tmp_path, monkeypatch):
    import fcntl
    import os
    key = claims.job_key(PROJECT, "REV-PKG-Foo")
    _holder, lock, now = unread_lease(tmp_path, key)
    monkeypatch.setattr(claims, "SIGHT_PAUSE", 0.01)
    other = os.open(lock._sights_file(), os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(other, fcntl.LOCK_EX)                   # another process holds the lock, and keeps it
    try:
        answers: list = []
        thread = threading.Thread(target=lambda: answers.append(lock.acquire(key, 3600)), daemon=True)
        thread.start()
        thread.join(5)
        assert answers == [claims.HELD] and set(lock.unread) == {f"{claims.NS}/{key}"}
        now[0] += 3601
        assert lock.acquire(key, 3600) == claims.ACQUIRED
    finally:
        os.close(other)


@needs_git
@pytest.mark.parametrize("at", [0, True, False, -5.0, float("nan"), float("inf"), "10000", None],
                         ids=["0", "true", "false", "negative", "NaN", "Infinity", "text", "null"])
def test_a_time_in_the_first_sights_file_that_is_not_a_finite_positive_number_is_no_entry(tmp_path, at):
    key = claims.job_key(PROJECT, "REV-PKG-Foo")
    holder, lock, now = unread_lease(tmp_path, key)
    ref = f"{claims.NS}/{key}"
    for field_ in ("at", "steady", "bound"):
        entry = {"oid": holder.remote_oid(ref), "at": 1.0, "steady": 1.0, "boot": "boot-1", "bound": 3600, field_: at}
        lock._sights_file().write_text(json.dumps({ref: entry}), encoding="utf-8")
        assert lock.acquire(key, 3600) == claims.HELD, field_           # a first sight, not one long past
        assert sights(lock)[ref]["at"] == now[0]
    now[0] += 3601
    assert lock.acquire(key, 3600) == claims.ACQUIRED                   # counted from that first sight


@needs_git
def test_a_first_sights_file_that_cannot_be_opened_or_holds_no_object_counts_from_memory_or_afresh(tmp_path):
    key = claims.job_key(PROJECT, "REV-PKG-Foo")
    _holder, lock, now = unread_lease(tmp_path, key)
    ref = f"{claims.NS}/{key}"
    for text in ("[1, 2]", "{\"", "\xff"):              # a list, a cut-off object, not UTF-8
        lock._sights_file().write_bytes(text.encode("latin-1"))
        assert lock.acquire(key, 3600) == claims.HELD and set(sights(lock)) == {ref}
        now[0] += 3601
        assert lock.acquire(key, 3600) == claims.ACQUIRED and sights(lock) == {}
        assert lock.release(key)
        _holder.acquire(key, 3600)
    lock._sights_file().unlink()
    lock._sights_file().mkdir()                         # a directory where the file should be: memory
    assert lock.acquire(key, 3600) == claims.HELD and set(lock.unread) == {ref}
    now[0] += 3601
    assert lock.acquire(key, 3600) == claims.ACQUIRED and lock.unread == {}


@needs_git
def test_a_first_sight_is_forgotten_once_the_lease_reads_again_and_the_file_stays_whole(tmp_path):
    key = claims.job_key(PROJECT, "REV-PKG-Foo")
    holder, lock, now = unread_lease(tmp_path, key)
    ref = f"{claims.NS}/{key}"
    other = f"{claims.NS}/roadmap/{PROJECT}/job/Other"
    lock._sights_file().write_text(json.dumps({other: {"oid": "2" * 40, "at": now[0], "steady": now[0],
                                                       "boot": "boot-1", "bound": 3600}}), encoding="utf-8")
    assert lock.acquire(key, 3600) == claims.HELD and set(sights(lock)) == {ref, other}
    holder.release(key)                                 # the lease is gone: the ref reads as free
    assert lock.acquire(key, 3600) == claims.ACQUIRED and set(sights(lock)) == {other}


@needs_git
def test_first_sights_written_at_once_by_two_processes_are_both_kept(tmp_path, monkeypatch):
    key, second = claims.job_key(PROJECT, "REV-PKG-Foo"), claims.job_key(PROJECT, "REV-PKG-Bar")
    holder, lock, now = unread_lease(tmp_path, key)
    assert holder.acquire(second, 3600) == claims.ACQUIRED
    other = clocked(without_fetch(local_claims(tmp_path, tmp_path / "board.git", "operator-one/w1")), now)
    real, started = claims._write_sights, []

    def write(fd, text):                                # while one writes, the other records its own first sight
        if not started:
            started.append(threading.Thread(target=lambda: other.acquire(second, 3600), daemon=True))
            started[0].start()
            started[0].join(0.5)
        real(fd, text)
    monkeypatch.setattr(claims, "_write_sights", write)
    assert lock.acquire(key, 3600) == claims.HELD
    started[0].join(5)
    assert set(sights(lock)) == {f"{claims.NS}/{key}", f"{claims.NS}/{second}"}


# --- who said the lease could not be read -----------------------------------------------------------------------------

def fetching(lock, allowed: list):
    """`lock`, whose fetches fail unless `allowed[0]`."""
    real = lock._git

    def git(*args, stdin=None):
        if args[0] == "fetch" and not allowed[0]:
            return subprocess.CompletedProcess(args, 128, "", "fatal: the remote end hung up unexpectedly")
        return real(*args, stdin=stdin)
    lock._git = git
    return lock


@needs_git
def test_held_unread_says_whether_the_last_acquisition_could_not_read_the_lease(tmp_path):
    remote = bare(tmp_path)
    unread, readable = claims.job_key(PROJECT, "REV-PKG-Foo"), claims.job_key(PROJECT, "REV-PKG-Bar")
    assert local_claims(tmp_path, remote, "reviewer-one/comment").acquire(unread, 3600) == claims.ACQUIRED
    assert local_claims(tmp_path, remote, "operator-two/w2").acquire(readable, 3600) == claims.ACQUIRED
    allowed = [False]
    lock = clocked(fetching(local_claims(tmp_path, remote, "operator-one/w1"), allowed), [10_000.0])
    assert lock.acquire(unread, 3600) == claims.HELD and lock.held_unread
    allowed[0] = True
    assert lock.acquire(readable, 3600) == claims.HELD and not lock.held_unread       # a live lease it reads


@needs_git
def test_a_worker_says_another_worker_holds_a_job_whose_lease_it_reads(tmp_path, monkeypatch):
    from tauceti_roadmap_worker.lanes import Context

    from .fakes import job_issue
    monkeypatch.setenv("TAUCETI_PROJECT_STATE", str(tmp_path / "state"))
    remote = bare(tmp_path)
    key = claims.job_key(PROJECT, "REV-PKG-Foo")
    assert local_claims(tmp_path, remote, "operator-two/w2").acquire(key, 3600) == claims.ACQUIRED
    lock = clocked(local_claims(tmp_path, remote, "operator-one/w1"), [10_000.0])
    lock.held_unread = True                             # (what an earlier acquisition left)
    cfg = example_config()
    gh = FakeIssuesGH([job_issue(1, "REV-PKG-Foo", "available")])
    ctx = Context(cfg=cfg, gh=gh, board=boardmod.Board(cfg, gh), claims=lock, worker_id="w1", operator="operator-one",
                  agent="codex", model="m")
    lines: list[str] = []
    monkeypatch.setattr(worker, "lane_for", lambda job: SimpleNamespace(eligible=lambda job_, ctx_: ""))
    worker.work_once(ctx, None, log=lines.append)
    assert "skip REV-PKG-Foo: another worker holds it" in lines


# --- a `reviewing` comment over a lease -------------------------------------------------------------------------------

def comment_scan(tmp_path, monkeypatch, now: list, allowed: list, ttl: int = 0):
    """(the job `REV-PKG-Foo` of a board, scan(comments) -> lines, the board host's `Claims`), on a board host whose
    fetches of lease commits fail unless `allowed[0]`, on the clocks `now`; `ttl`: a worker's lease lifetime."""
    real = claims.Claims._git

    def git(self, *args, stdin=None):
        if args[0] == "fetch" and not allowed[0]:
            return subprocess.CompletedProcess(args, 128, "", "fatal: the remote end hung up unexpectedly")
        return real(self, *args, stdin=stdin)

    def ensure_repo(self):
        if not self.gitdir.is_dir():
            subprocess.run(["git", "init", "-q", "--bare", str(self.gitdir)], check=True)
        real(self, "remote", "remove", "origin")
        real(self, "remote", "add", "origin", self.repo)
    monkeypatch.setattr(claims.Claims, "_git", git)
    monkeypatch.setattr(claims.Claims, "ensure_repo", ensure_repo)
    monkeypatch.setattr(boardpr, "now", lambda: boardpr.dt.datetime.fromtimestamp(now[0], boardpr.dt.UTC))
    shared = clocked(claims.Claims(repo=str(tmp_path / "board.git"), gitdir=tmp_path / "board-host.git",
                                   owner="board-bot/board", operator="board-bot", project=PROJECT), now)
    cfg = example_config()
    cfg.review.comment_reviewers = ["reviewer-one"]
    if ttl:
        cfg.claims.job_ttl_seconds = ttl
    job = boardmod.new_job("REV-PKG-Foo")
    job.number, job.state, job.inputs = 7, "available", {"board_pr": 12}
    ctx = SimpleNamespace(cfg=cfg, board=FakeBoard(jobs=[job]))

    def scan(comments) -> list[str]:
        out: list[str] = []
        boardpr.reviews_for(ctx, job, comments, "a" * 40, [job], shared, 12, out)
        return out
    return job, scan, shared


def stamp(at: float) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(at))


def reviewing(at: float | None = None) -> list[dict]:
    """The `reviewing` comment of a listed login, written at `at` (not said when None)."""
    return [{"id": 5, "user": {"login": "reviewer-one"}, "body": "reviewing (chatgpt)",
             **({"created_at": stamp(at)} if at is not None else {})}]


REAL_TIME = time.time


def dead_lease(tmp_path, monkeypatch, ttl: int = 3600):
    """A lease of `REV-PKG-Foo` a worker took two hours ago and left, `ttl` seconds long (its owner's `Claims`)."""
    dead = local_claims(tmp_path, bare(tmp_path), "operator-two/w9")
    with monkeypatch.context() as m:
        m.setattr(claims.time, "time", lambda: REAL_TIME() - 7200)
        assert dead.acquire(claims.job_key(PROJECT, "REV-PKG-Foo"), ttl) == claims.ACQUIRED
    return dead


WAITS = "REV-PKG-Foo: claim by reviewer-one waits (its lease could not be read); tried again"
LATE = ("REV-PKG-Foo: claim by reviewer-one not taken: it waited for a lease that could not be read longer than a "
        "comment's claim lives (4 h)")


@needs_git
@pytest.mark.parametrize("frees", ["outwaited", "read again"])
def test_a_reviewing_comment_that_waited_longer_than_its_claim_lives_claims_nothing(tmp_path, monkeypatch, frees):
    dead = dead_lease(tmp_path, monkeypatch)
    now, allowed = [1_800_000_000.0], [False]
    job, scan, _shared = comment_scan(tmp_path, monkeypatch, now, allowed)
    comments = reviewing(now[0])
    assert scan(comments) == [WAITS]
    now[0] += 12_000
    assert scan(comments) == [WAITS] and "handled" not in job.inputs
    now[0] += 3600                                      # the comment is 15,600 s old: the bound has passed
    allowed[0] = frees == "read again"                  # (or the board host reads the lease again: run out)
    assert scan(comments) == [LATE] and job.inputs["handled"] == [5] and job.state == "available"
    assert dead.read(claims.job_key(PROJECT, "REV-PKG-Foo"))["owner"] == "operator-two/w9"     # no lease taken
    assert scan(comments) == []


@needs_git
def test_a_reviewing_comment_already_older_than_its_claim_when_it_meets_a_lease_it_cannot_read_claims_nothing(
        tmp_path, monkeypatch):
    dead = dead_lease(tmp_path, monkeypatch)
    now, allowed = [1_800_000_000.0], [False]
    job, scan, _shared = comment_scan(tmp_path, monkeypatch, now, allowed)
    assert scan(reviewing(now[0] - 5 * 3600)) == [LATE] and job.inputs["handled"] == [5]    # written five hours ago
    assert dead.read(claims.job_key(PROJECT, "REV-PKG-Foo"))["owner"] == "operator-two/w9"


@needs_git
def test_a_reviewing_comment_waits_out_a_first_sight_the_board_host_keeps_in_memory(tmp_path, monkeypatch):
    dead_lease(tmp_path, monkeypatch)
    now, allowed = [1_800_000_000.0], [False]
    job, scan, shared = comment_scan(tmp_path, monkeypatch, now, allowed)

    def full(fd, text):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(claims, "_write_sights", full)
    key = claims.job_key(PROJECT, "REV-PKG-Foo")
    assert shared.acquire(key, 3600, longest=boardpr.COMMENT_CLAIM_TTL) == claims.HELD     # seen first, in memory
    now[0] += 3 * 3600
    comments = reviewing(now[0])
    assert scan(comments) == [WAITS]
    now[0] += 3600 + 1
    assert scan(comments) == ["REV-PKG-Foo claimed by reviewer-one"] and job.state == "claimed"


@needs_git
def test_a_reviewing_comment_younger_than_its_claim_claims_once_the_lease_it_waited_for_frees(tmp_path, monkeypatch):
    dead_lease(tmp_path, monkeypatch)
    now, allowed = [1_800_000_000.0], [False]
    job, scan, shared = comment_scan(tmp_path, monkeypatch, now, allowed)
    key = claims.job_key(PROJECT, "REV-PKG-Foo")
    assert shared.acquire(key, 3600, longest=boardpr.COMMENT_CLAIM_TTL) == claims.HELD     # seen first by a worker
    now[0] += 3 * 3600
    comments = reviewing(now[0])
    assert scan(comments) == [WAITS]
    now[0] += 3600 + 1
    assert scan(comments) == ["REV-PKG-Foo claimed by reviewer-one"] and job.state == "claimed"


@needs_git
def test_a_reviewing_comment_over_a_live_lease_it_reads_is_handled_at_once(tmp_path, monkeypatch):
    remote = bare(tmp_path)
    assert local_claims(tmp_path, remote, "operator-two/w9").acquire(claims.job_key(PROJECT, "REV-PKG-Foo"),
                                                                       3600) == claims.ACQUIRED
    now, allowed = [REAL_TIME()], [True]
    job, scan, _shared = comment_scan(tmp_path, monkeypatch, now, allowed)
    assert scan(reviewing(now[0])) == [] and job.inputs["handled"] == [5] and job.state == "available"


@needs_git
def test_a_reviewing_comment_waits_for_a_lease_it_cannot_read_as_long_as_a_worker_s_longer_lease_lives(
        tmp_path, monkeypatch):
    dead_lease(tmp_path, monkeypatch, ttl=6 * 3600)
    now, allowed = [1_800_000_000.0], [False]
    job, scan, shared = comment_scan(tmp_path, monkeypatch, now, allowed, ttl=6 * 3600)
    key = claims.job_key(PROJECT, "REV-PKG-Foo")
    assert worker.take_job_lease(shared, key, 6 * 3600) == claims.HELD       # seen first by a worker
    now[0] += 5 * 3600
    comments = reviewing(now[0])
    assert scan(comments) == [WAITS]                    # four hours have passed, a worker's six have not
    now[0] += 3600 + 1
    assert scan(comments) == ["REV-PKG-Foo claimed by reviewer-one"] and job.state == "claimed"


# --- the state write on the board itself: the labels given, nothing else ----------------------------------------------

class Writes(FakeIssuesGH):
    """The board's job issues; a write of `failing` ((method, end of its path)) fails while listed, and the labels
    `taken_off` leave an issue just after each read of its labels (another writer, between a read and a write)."""

    def __init__(self, issues, failing=(), taken_off=()):
        super().__init__(issues)
        self.failing, self.taken_off = set(failing), set(taken_off)

    def api(self, path, paginate=False):
        found = super().api(path, paginate)
        if path.endswith("/labels") and self.taken_off:
            issue = self.issues[int(path.split("/")[4])]
            issue["labels"] = [label for label in issue["labels"] if label["name"] not in self.taken_off]
        return found

    def write(self, method, path, payload=None):
        if any(method == verb and path.endswith(end) for verb, end in self.failing):
            raise GHError(f"{method} {path}: HTTP 502")
        return super().write(method, path, payload)


def label_posts(gh) -> list[list[str]]:
    return [payload["labels"] for verb, path, payload in gh.writes if verb == "POST" and path.endswith("/labels")]


BAR = {"pr": 13, "head": H1, "owner": "carol", "name": "Bar"}


def test_supersede_writes_the_state_and_superseded_alone():
    from .fakes import job_issue
    gh = Writes([job_issue(42, "PRREVIEW-Bar~1", "available", inputs=BAR)])
    b = boardmod.Board(example_config(), gh)
    [job] = b.kind_jobs("prreview")
    assert intake.supersede(SimpleNamespace(board=b), job, "Closed: #13 is closed")
    assert label_posts(gh)[0] == ["state:done", boardmod.SUPERSEDED_LABEL] and gh.issues[42]["state"] == "closed"


def test_a_worker_s_claim_and_release_write_the_state_alone_and_a_label_taken_off_meanwhile_stays_off(
        tmp_path, monkeypatch):
    from tauceti_roadmap_worker.lanes import Context, LaneResult

    from .fakes import FakeClaims, job_issue
    monkeypatch.setenv("TAUCETI_PROJECT_STATE", str(tmp_path / "state"))
    issue = job_issue(1, "REV-PKG-Foo", "available")
    issue["labels"].append({"name": "priority:high"})
    gh = Writes([issue], taken_off={"priority:high"})
    monkeypatch.setattr(worker, "lane_for", lambda job: SimpleNamespace(
        agent_started=True, eligible=lambda job_, ctx_: "", run=lambda job_, ctx_: LaneResult(job_.id, "failed", "no")))
    cfg = example_config()
    ctx = Context(cfg=cfg, gh=gh, board=boardmod.Board(cfg, gh), claims=FakeClaims(owner="operator-one/w1"),
                  worker_id="w1", operator="operator-one", agent="codex", model="m")
    worker.work_once(ctx, None, log=lambda line: None)
    assert label_posts(gh) == [["state:claimed"], ["state:available"]]
    assert gh.labels(1) == ["roadmap-job", "kind:review", "state:available"]


@pytest.mark.parametrize("failing", [("POST", "/issues/42/comments"), ("PATCH", "/issues/42")],
                         ids=["the closing comment", "the patch"])
def test_a_round_set_done_whose_closing_failed_is_closed_by_a_later_pass_on_the_board(failing):
    from .fakes import job_issue
    gh = Writes([job_issue(42, "PRREVIEW-Bar~1", "available", inputs=BAR)], failing={failing})
    content = ContentGH([node(12, H2)], pulls=closed_pr(13))
    b = boardmod.Board(example_config(), gh)

    def bar(out) -> list[str]:
        return [line for line in out if "PRREVIEW-Bar~1" in line]
    [line] = bar(run(content, b)[0])
    assert line.startswith("#13: PRREVIEW-Bar~1 set done, not closed (") and gh.issues[42]["state"] == "open"
    assert gh.states(42) == ["done"] and boardmod.SUPERSEDED_LABEL in gh.labels(42)
    gh.failing.clear()
    assert bar(run(content, b)[0]) == ["#13: PRREVIEW-Bar~1 closed (set done as superseded by an earlier run)"]
    assert gh.issues[42]["state"] == "closed" and bar(run(content, b)[0]) == []


# --- the later pass over rounds set done ------------------------------------------------------------------------------

class ReadBoard(FakeBoard):
    """A board whose issues read by number are those of `issues` where given (a listing that lags them), each read
    logged in `reads`."""

    def __init__(self, jobs, issues=None):
        super().__init__(jobs=list(jobs))
        self.issues, self.reads = dict(issues or {}), []

    def issue(self, number):
        self.reads.append(number)
        return copy.deepcopy(self.issues[number]) if number in self.issues else super().issue(number)


def set_done(number: int, pr: int, name: str = "Bar", state: str = "done"):
    """A round of #pr whose issue carries `superseded`, in `state` (open)."""
    job = review_job(number, 1, pr, H1, state, name=name)
    job.labels.append(boardmod.SUPERSEDED_LABEL)
    return job


def issue_as(number: int, state: str, *labels: str) -> dict:
    return {"number": number, "state": state,
            "labels": [{"name": label} for label in ("roadmap-job", "kind:prreview", *labels)]}


def test_the_later_pass_closes_a_round_set_done_only_while_its_issue_reads_open_done_and_superseded():
    closed, reopened, done = set_done(42, 13), set_done(43, 14, name="Baz"), set_done(44, 15, name="Qux")
    board = ReadBoard([closed, reopened, done], issues={
        42: issue_as(42, "closed", "state:done", boardmod.SUPERSEDED_LABEL),      # closed a moment ago
        43: issue_as(43, "open", "state:available")})                             # put back since
    out, _board = run(ContentGH([node(12, H2)], pulls=closed_pr(13)), board)
    assert board.reads == [42, 43, 44] and board.closed == ["PRREVIEW-Qux~1"]
    assert [line for line in out if "~1 closed" in line] == [
        "#15: PRREVIEW-Qux~1 closed (set done as superseded by an earlier run)"]
    assert [number for number, _body in board.posted] == [44] and closed.closed and not reopened.closed


def test_the_later_pass_reads_no_round_the_listing_shows_untaken_taken_or_done_without_the_label():
    untaken, taken = set_done(42, 12, name="Foo", state="available"), set_done(43, 7, state="claimed")
    plain = review_job(44, 1, 13, H1, "done", name="Baz")
    board = ReadBoard([untaken, taken, plain])
    out, _board = run(ContentGH([node(12, H1), node(7, H1, paths=folder("Bar"))], pulls=closed_pr(13)), board)
    assert board.reads == [] and board.posted == [] and not getattr(board, "closed", [])
    assert not [line for line in out if "~1 closed" in line or "not closed" in line]


def test_a_run_for_one_pull_request_closes_no_other_pull_request_s_round_set_done():
    board = ReadBoard([set_done(42, 13)])
    out, _board = run(ContentGH([node(12, H2)], pulls=closed_pr(13)), board, only=12)
    assert board.reads == [] and not [line for line in out if "PRREVIEW-Bar~1" in line]
    out, _board = run(ContentGH([node(12, H2)], pulls=closed_pr(13)), board, only=13)
    assert [line for line in out if "PRREVIEW-Bar~1" in line] == [
        "#13: PRREVIEW-Bar~1 closed (set done as superseded by an earlier run)"]


def test_a_later_pass_that_cannot_read_or_close_a_round_says_so_once():
    class Unread(ReadBoard):
        def issue(self, number):
            raise GHError(f"GET issues/{number}: HTTP 502")
    for board, why in ((Unclosing(jobs=[set_done(42, 13)]), "PATCH issues/42: HTTP 502"),
                       (Unread([set_done(42, 13)]), "GET issues/42: HTTP 502")):
        out, _board = run(ContentGH([node(12, H2)], pulls=closed_pr(13)), board)
        assert [line for line in out if "PRREVIEW-Bar~1" in line] == [
            f"#13: PRREVIEW-Bar~1 set done, not closed ({why})"]


@pytest.mark.parametrize("stop", [claims.LeaseLost(f"the lease {LOCK} was lost: another owner holds it"),
                                  GHHalt("HTTP 401: Bad credentials")], ids=["lease lost", "halt"])
@pytest.mark.parametrize("where", ["read", "close"])
def test_a_lost_lock_or_a_halt_in_the_later_pass_stops_the_pass(stop, where):
    class Stopping(ReadBoard):
        def issue(self, number):
            if where == "read":
                raise stop
            return super().issue(number)

        def close(self, job, comment, label):
            raise stop
    with pytest.raises(type(stop)):
        run(ContentGH([node(12, H2)], pulls=closed_pr(13)), Stopping([set_done(42, 13)]))


def test_a_round_set_done_of_a_pull_request_done_for_its_run_is_not_tried_again_in_the_pass(every_look):
    board = Unclosing(jobs=[set_done(42, 13)])
    leases = Leases("intake:run-3", {ask(13, "host-1"): lease("intake:host-1 for #13")})
    out, _board = run(ContentGH([node(12, H2)], pulls=closed_pr(13)), board, lock=leases)
    assert "#13: done for the run that asked for it" in out
    assert [line for line in out if "PRREVIEW-Bar~1" in line] == [
        "#13: PRREVIEW-Bar~1 set done, not closed (PATCH issues/42: HTTP 502)"]
