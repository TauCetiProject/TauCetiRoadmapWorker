"""The board's incremental reads: one full listing a run, then only what changed since."""
from __future__ import annotations

import copy
import re
import time
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from tauceti_roadmap_worker import board, config
from tauceti_roadmap_worker.board import encode_spec, new_job, since_before
from tauceti_roadmap_worker.gh import GH, GHError
from tauceti_roadmap_worker.paths import HERE

LISTING = "issues?labels=roadmap-job&state=all&per_page=100"


def issue(number: int, job_id: str, state: str, at: str, closed: bool = False) -> dict:
    job = new_job(job_id)
    return {"number": number, "title": board.title_for(job), "body": encode_spec(job), "updated_at": at,
            "state": "closed" if closed else "open",
            "labels": [{"name": "roadmap-job"}, {"name": f"kind:{job.kind}"}, {"name": f"state:{state}"}]}


class FakeGH:
    def __init__(self, issues):
        self.issues, self.paths, self.dry_run, self.fence = {i["number"]: i for i in issues}, [], False, None

    def api(self, path, paginate=False):
        self.paths.append(path)
        assert "/issues?" in path, path
        rows = sorted(self.issues.values(), key=lambda i: -i["number"])
        if "&since=" in path:
            since = path.split("&since=", 1)[1]
            rows = [i for i in rows if i["updated_at"] >= since]
        if ",kind:" in path:
            kind = path.split(",kind:", 1)[1].split("&", 1)[0]
            rows = [i for i in rows if {"name": f"kind:{kind}"} in i["labels"]]
        return [dict(i) for i in rows]

    def write(self, method, path, payload=None):
        number = max(self.issues) + 1
        created = {"number": number, "title": payload["title"], "body": payload["body"], "state": "open",
                   "updated_at": "2026-11-11T05:10:00Z", "labels": [{"name": n} for n in payload["labels"]]}
        self.hidden = created             # the listing does not show it yet
        return created


def a_board(issues, incremental=True):
    cfg = config.parse((HERE / "tauceti-roadmap.toml.example").read_text(), "example")
    gh = FakeGH(issues)
    b = board.Board(cfg, gh=gh)
    b.incremental = incremental
    return b, gh


def test_the_since_of_a_listing_is_the_newest_change_less_a_margin():
    assert since_before("2026-11-11T05:00:10Z") == "2026-11-11T04:55:10Z"
    assert since_before("2026-11-11T00:01:00Z", 120) == "2026-11-10T23:59:00Z"
    assert since_before("") == "" and since_before(None) == "" and since_before("yesterday") == ""


def test_a_run_reads_the_whole_board_once_and_then_only_what_changed():
    b, gh = a_board([issue(1, "PKG-Foo", "done", "2026-11-11T01:00:00Z", closed=True),
                     issue(2, "REV-PKG-Foo", "available", "2026-11-11T05:00:00Z")])
    assert [(j.id, j.state) for j in b.all_jobs()] == [("REV-PKG-Foo", "available"), ("PKG-Foo", "done")]
    assert gh.paths == [f"repos/{b.repo}/{LISTING}"]
    # A worker claims the review and the intake's next read sees it, and a job filed meanwhile, without
    # reading the first job again.
    gh.issues[2] = issue(2, "REV-PKG-Foo", "claimed", "2026-11-11T05:03:00Z")
    gh.issues[3] = issue(3, "PKG-Bar", "available", "2026-11-11T05:04:00Z")
    assert [(j.id, j.state) for j in b.all_jobs()] == [("PKG-Bar", "available"), ("REV-PKG-Foo", "claimed"),
                                                        ("PKG-Foo", "done")]
    assert gh.paths[-1] == f"repos/{b.repo}/{LISTING}&since=2026-11-11T04:55:00Z" and len(gh.paths) == 2
    # Nothing changed: the same jobs, as new objects (a caller may have changed the ones it was given).
    first, second = b.all_jobs(), b.all_jobs()
    assert [j.spec() for j in first] == [j.spec() for j in second] and first[0] is not second[0]
    assert gh.paths[-1].endswith("&since=2026-11-11T04:59:00Z")


def test_a_change_inside_the_margin_that_a_lagging_listing_showed_late_is_still_read():
    b, gh = a_board([issue(1, "PKG-Foo", "available", "2026-11-11T05:00:00Z")])
    b.all_jobs()
    gh.issues[2] = issue(2, "PKG-Bar", "available", "2026-11-11T05:02:00Z")
    b.all_jobs()                                # the listing showed #2 but not yet #1's change of 05:01
    gh.issues[1] = issue(1, "PKG-Foo", "claimed", "2026-11-11T05:01:00Z")
    assert {j.id: j.state for j in b.all_jobs()} == {"PKG-Foo": "claimed", "PKG-Bar": "available"}


def test_without_the_flag_every_read_is_the_whole_listing():
    b, gh = a_board([issue(1, "PKG-Foo", "available", "2026-11-11T05:00:00Z")], incremental=False)
    b.all_jobs(), b.all_jobs()
    b.kind_jobs("package")
    assert gh.paths == [f"repos/{b.repo}/{LISTING}"] * 2 + [
        f"repos/{b.repo}/issues?labels=roadmap-job,kind:package&state=all&per_page=100"]
    assert b._seen is None


def test_issues_without_a_timestamp_are_read_in_full_every_time():
    rows = [issue(1, "PKG-Foo", "available", "")]
    b, gh = a_board(rows)
    b.all_jobs(), b.all_jobs()
    assert gh.paths == [f"repos/{b.repo}/{LISTING}"] * 2


def test_the_listing_by_kind_comes_from_the_issues_held_once_the_board_was_read():
    b, gh = a_board([issue(1, "PKG-Foo", "done", "2026-11-11T01:00:00Z", closed=True),
                     issue(2, "REV-PKG-Foo", "available", "2026-11-11T05:00:00Z")])
    assert [j.id for j in b.kind_jobs("review")] == ["REV-PKG-Foo"]      # not read yet: one listing by label
    assert ",kind:review" in gh.paths[-1] and b._seen is None
    b.all_jobs()
    assert [j.id for j in b.kind_jobs("review")] == ["REV-PKG-Foo"] and [j.id for j in b.kind_jobs("package")] == ["PKG-Foo"]
    assert all(",kind:" not in p for p in gh.paths[1:]) and all("&since=" in p for p in gh.paths[2:])
    assert ",kind:review&state=open" in (b.kind_jobs("review", "open"), gh.paths[-1])[1]   # open only: a listing


def test_a_job_the_run_created_is_held_before_the_listing_shows_it():
    b, gh = a_board([issue(1, "PKG-Foo", "done", "2026-11-11T05:00:00Z", closed=True)])
    b.all_jobs()
    review = new_job("REV-PKG-Foo")
    number = b.create(review)
    assert number == 2 and review.number == 2
    assert {j.id: j.state for j in b.all_jobs()} == {"PKG-Foo": "done", "REV-PKG-Foo": "available"}
    assert b.create(new_job("REV-PKG-Foo")) == 2 and b.reused == {"REV-PKG-Foo": 2}     # and is not created twice


def test_an_existing_job_is_found_among_the_issues_held():
    b, gh = a_board([issue(1, "REV-PKG-Foo", "done", "2026-11-11T05:00:00Z", closed=True)])
    b.all_jobs()
    assert b.existing(new_job("REV-PKG-Foo")) == 1 and b.existing(new_job("REV-PKG-Bar")) == 0
    assert all(",kind:" not in p for p in gh.paths)


def test_a_moving_since_never_goes_through_the_etag_cache(tmp_path: Path):
    asked = []

    class Plain(GH):
        def _read(self, args):
            asked.append(args)
            return "[]"

        def _cached_pages(self, path):
            raise AssertionError(f"cached: {path}")
    gh = Plain(cache_dir=tmp_path)
    assert gh.api("repos/o/r/issues?labels=roadmap-job&state=all&per_page=100&since=2026-11-11T04:55:00Z",
                  paginate=True) == []
    assert asked[0][:2] == ["api", "--paginate"] and not list(tmp_path.iterdir())
    try:
        gh.api("repos/o/r/issues/7/comments?per_page=100&since=2026-11-11T04:55:00Z", paginate=True)
    except AssertionError as exc:               # a thread read `since` a fixed moment keeps its cache entry
        assert "cached" in str(exc)
    else:
        raise AssertionError("the comments thread did not go through the cache")


# --- a listing of one kind held by an incremental run ------------------------------------------------------------

class Clocked:
    """The board's issues on a server with a clock of its own (`at`, seconds): a change by another writer
    (`put`) or a creation by this run (`write`) stamps the issue with it (`updated_at`). A listing filters by
    labels, state and `since` as GitHub's does, newest issue first; an issue in `hidden` is not listed yet, but
    is read by its number. `on_write`, when set, is called ahead of a creation (a write that waits for a slot,
    while others write)."""

    def __init__(self):
        self.issues, self.paths, self.at, self.hidden, self.hide_new = {}, [], 0, set(), False
        self.dry_run, self.fence, self.on_write = False, None, None

    def stamp(self) -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(1_000_000_000 + self.at))

    def put(self, number: int, job_id: str, state: str = "available", closed: bool = False, **spec) -> None:
        job = new_job(job_id, **spec)
        self.issues[number] = {"number": number, "title": board.title_for(job), "body": encode_spec(job),
                               "updated_at": self.stamp(), "state": "closed" if closed else "open",
                               "labels": [{"name": "roadmap-job"}, {"name": f"kind:{job.kind}"},
                                          {"name": f"state:{state}"}]}

    def api(self, path, paginate=False):
        self.paths.append(path)
        one = re.fullmatch(r"repos/[^/]+/[^/]+/issues/(\d+)", path)
        if one:
            if int(one.group(1)) not in self.issues:
                raise GHError(f"GET {path}: HTTP 404")
            return copy.deepcopy(self.issues[int(one.group(1))])
        query = parse_qs(urlsplit(path).query)
        labels, state = set(query["labels"][0].split(",")), query.get("state", ["open"])[0]
        since = query.get("since", [""])[0]
        return [copy.deepcopy(i) for n, i in sorted(self.issues.items(), reverse=True)
                if n not in self.hidden and labels <= {x["name"] for x in i["labels"]}
                and state in ("all", i["state"]) and i["updated_at"] >= since]

    def write(self, method, path, payload=None):
        if self.on_write:
            self.on_write()
        number = max(self.issues, default=0) + 1
        self.issues[number] = {"number": number, "title": payload["title"], "body": payload["body"], "state": "open",
                               "updated_at": self.stamp(), "labels": [{"name": n} for n in payload["labels"]]}
        if self.hide_new:
            self.hidden.add(number)
        return copy.deepcopy(self.issues[number])


def clocked_board():
    gh = Clocked()
    gh.put(1, "GATE-Alpha~1")
    gh.put(2, "GATE-Beta~1")
    b = board.Board(config.parse((HERE / "tauceti-roadmap.toml.example").read_text(), "example"), gh=gh)
    b.incremental = True
    return b, gh


def open_gates(b) -> dict[str, str]:
    return {j.id: j.state for j in b.kind_jobs("gate", "open")}


def test_an_issue_this_run_creates_never_hides_a_change_from_a_listing_of_open_issues_of_its_kind():
    b, gh = clocked_board()
    assert open_gates(b) == {"GATE-Alpha~1": "available", "GATE-Beta~1": "available"}
    gh.at += 20
    gh.put(1, "GATE-Alpha~1", "needs-references")      # another writer parks a gate round
    gh.at += 301
    b.create(new_job("GATE-Gamma~1"))                   # this run files one, 301 s later
    assert open_gates(b) == {"GATE-Alpha~1": "needs-references", "GATE-Beta~1": "available",
                             "GATE-Gamma~1": "available"}


def test_an_issue_of_another_kind_this_run_creates_changes_nothing_in_a_listing_of_open_issues():
    b, gh = clocked_board()
    open_gates(b)
    gh.at += 20
    gh.put(2, "GATE-Beta~1", "claimed")
    gh.at += 301
    b.create(new_job("PRREVIEW-Foo~1"))
    assert open_gates(b) == {"GATE-Alpha~1": "available", "GATE-Beta~1": "claimed"}
    assert [i["number"] for i in b._kind_issues("gate", "open")] == [2, 1]


def test_an_issue_closed_since_leaves_a_listing_of_open_issues():
    b, gh = clocked_board()
    open_gates(b)
    gh.at += 60
    gh.put(2, "GATE-Beta~1", "done", closed=True)
    assert open_gates(b) == {"GATE-Alpha~1": "available"}
    assert gh.paths[-1].endswith("kind:gate&state=all&per_page=100&since=" + time.strftime(
        "%Y-%m-%dT%H:%M:%SZ", time.gmtime(1_000_000_000 - 300)))           # changes since, open and closed alike
    gh.at += 60
    gh.put(2, "GATE-Beta~1", "available")              # reopened
    assert open_gates(b) == {"GATE-Alpha~1": "available", "GATE-Beta~1": "available"}


def test_an_issue_of_a_kind_the_run_created_is_held_before_the_listing_shows_it():
    b, gh = clocked_board()
    open_gates(b)
    gh.hide_new = True
    gh.at += 5
    b.create(new_job("GATE-Gamma~1"))
    assert open_gates(b) == {"GATE-Alpha~1": "available", "GATE-Beta~1": "available", "GATE-Gamma~1": "available"}


def test_a_change_a_lagging_listing_of_one_kind_shows_late_is_still_read():
    b, gh = clocked_board()
    gh.at += 60
    gh.put(1, "GATE-Alpha~1", "claimed")
    gh.hidden.add(1)                                    # (the listing does not show that change yet)
    gh.at += 60
    gh.put(2, "GATE-Beta~1", "claimed")
    assert open_gates(b) == {"GATE-Beta~1": "claimed"}
    gh.hidden.clear()
    gh.at += 5
    assert open_gates(b) == {"GATE-Alpha~1": "claimed", "GATE-Beta~1": "claimed"}


def test_a_listing_of_one_kind_held_comes_in_the_order_of_a_whole_listing():
    b, gh = clocked_board()
    gh.put(3, "GATE-Gamma~1")
    open_gates(b)
    gh.at += 60
    gh.put(1, "GATE-Alpha~1", "claimed")
    whole = board.Board(b.cfg, gh=gh)
    assert [j.id for j in b.kind_jobs("gate", "open")] == [j.id for j in whole.kind_jobs("gate", "open")] == [
        "GATE-Gamma~1", "GATE-Beta~1", "GATE-Alpha~1"]


def titled(gh, job_id: str) -> list[int]:
    return sorted(n for n, i in gh.issues.items() if i["title"] == board.title_for(new_job(job_id)))


def test_a_creation_that_waits_for_a_write_slot_hides_no_change_from_the_whole_listing():
    b, gh = clocked_board()
    b.all_jobs()                                        # a full sync's whole read

    def slot():                                         # the write waits 400 s; 50 s in, another run files a round
        gh.at += 50
        gh.put(9, "PRREVIEW-Foo~1")
        gh.at += 350
    gh.on_write = slot
    b.create(new_job("GATE-Gamma~1"))
    gh.on_write = None
    assert b.create(new_job("PRREVIEW-Foo~1")) == 9 and titled(gh, "PRREVIEW-Foo~1") == [9]
    assert {j.id for j in b.all_jobs()} == {"GATE-Alpha~1", "GATE-Beta~1", "GATE-Gamma~1", "PRREVIEW-Foo~1"}


def test_a_listing_of_one_kind_empty_when_first_read_holds_an_issue_the_run_creates():
    gh = Clocked()
    gh.put(1, "PRREVIEW-Old~1", "done", closed=True)
    b = board.Board(config.parse((HERE / "tauceti-roadmap.toml.example").read_text(), "example"), gh=gh)
    b.incremental = True
    assert open_gates(b) == {}
    gh.hide_new, gh.at = True, 5
    number = b.create(new_job("GATE-Gamma~1"))          # the listing does not show it yet
    assert open_gates(b) == {"GATE-Gamma~1": "available"}
    gh.at += 5
    gh.put(number, "GATE-Gamma~1", "done", closed=True)  # closed by another writer, still not listed
    assert open_gates(b) == {}
    # The whole namespace likewise, empty at its first read.
    gh = Clocked()
    b = board.Board(b.cfg, gh=gh)
    b.incremental = True
    assert b.all_jobs() == []
    gh.hide_new = True
    b.create(new_job("GATE-Gamma~1"))
    assert [j.id for j in b.all_jobs()] == ["GATE-Gamma~1"]
