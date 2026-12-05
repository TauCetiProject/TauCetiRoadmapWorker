"""A listing read whole is one `gh api --paginate` process however many pages it follows: it has a time
limit of its own. The board's listing of every job once passed the limit of a single request, and every
step of a board run that begins with that listing was skipped, run after run."""

import json
import subprocess

from tauceti_roadmap_worker import gh as ghmod
from tauceti_roadmap_worker.gh import GH


def recording(monkeypatch, stdout: str):
    limits = []

    def run(argv, **kw):
        limits.append((argv[1:], kw["timeout"]))
        return subprocess.CompletedProcess(argv, 0, stdout, "")
    monkeypatch.setattr(ghmod.subprocess, "run", run)
    return limits


def test_a_whole_listing_has_its_own_time_limit_and_a_single_request_keeps_its_own(monkeypatch):
    limits, gh = recording(monkeypatch, json.dumps([{"number": 1}])), GH()
    assert gh.listing_timeout > gh.timeout
    assert gh.api("repos/o/r/issues?state=all&per_page=100", paginate=True) == [{"number": 1}]
    assert gh.api("repos/o/r/issues?state=all&per_page=100") == [{"number": 1}]
    assert limits == [(["api", "--paginate", "repos/o/r/issues?state=all&per_page=100"], gh.listing_timeout),
                      (["api", "repos/o/r/issues?state=all&per_page=100"], gh.timeout)]


def test_a_write_keeps_the_limit_of_a_single_request(monkeypatch):
    limits, gh = recording(monkeypatch, "{}"), GH()
    gh.write("POST", "repos/o/r/issues/1/comments", {"body": "x"})
    assert [limit for _args, limit in limits] == [gh.timeout]
