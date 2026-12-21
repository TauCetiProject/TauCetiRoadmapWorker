"""`gh.transient` and `gh.not_found` judge a failed call by what GitHub answered, never by the command
that was sent: a path in the command can hold the letters of any word."""
import subprocess
from types import SimpleNamespace

import pytest

from tauceti_roadmap_worker import gh as ghmod
from tauceti_roadmap_worker.gh import GH, GHError, not_found, transient

REPORT = "repos/o/board/contents/packages/FineStructureOfL/reports/PRREVIEW-FineStructureOfL~1.json"


def _client(monkeypatch, answers):
    """A GH whose `gh` process is scripted: each answer is (exit code, stdout, stderr) or an exception."""
    client = GH(); client.read_delays = (0, 0); client.sleep = lambda seconds: None
    client._env = lambda: {}
    ran = []

    def run(cmd, **kwargs):
        ran.append(cmd)
        answer = answers.pop(0)
        if isinstance(answer, BaseException):
            raise answer
        code, out, err = answer
        return SimpleNamespace(returncode=code, stdout=out, stderr=err)
    monkeypatch.setattr(ghmod.subprocess, "run", run)
    return client, ran


def test_a_404_on_a_path_that_holds_the_letters_of_eof_is_not_transient(monkeypatch):
    client, ran = _client(monkeypatch, [(1, "", "gh: Not Found (HTTP 404)")])
    with pytest.raises(GHError) as caught:
        client._read(["api", REPORT, "-H", "Accept: application/vnd.github.raw"])
    assert len(ran) == 1                                  # a read that is not transient is not tried again
    assert "FineStructureOfL" in str(caught.value) and caught.value.detail == "gh: Not Found (HTTP 404)"
    assert not transient(caught.value) and not_found(caught.value)


def test_a_5xx_on_the_same_path_is_transient_and_tried_again(monkeypatch):
    client, ran = _client(monkeypatch, [(1, "", "gh: Bad Gateway (HTTP 502)"), (1, "", "gh: Server Error (HTTP 500)"),
                                        (0, "the file", "")])
    assert client._read(["api", REPORT]) == "the file" and len(ran) == 3


def test_a_number_in_the_path_is_not_a_status(monkeypatch):
    client, ran = _client(monkeypatch, [(1, "", "gh: Not Found (HTTP 404)")])
    with pytest.raises(GHError) as caught:
        client._read(["api", "repos/o/r/issues/502/comments"])
    assert len(ran) == 1 and not transient(caught.value)
    client, ran = _client(monkeypatch, [(1, "", "gh: Server Error (HTTP 500)")] * 3)
    with pytest.raises(GHError) as caught:
        client._read(["api", "repos/o/r/pulls/4041/files"])
    assert len(ran) == 3 and transient(caught.value) and not not_found(caught.value)


def test_a_timeout_is_transient_whatever_the_command_says(monkeypatch):
    slow = subprocess.TimeoutExpired(["gh", "api", REPORT], 60)
    client, ran = _client(monkeypatch, [slow, slow, slow])
    with pytest.raises(GHError) as caught:
        client._read(["api", REPORT])
    assert len(ran) == 3 and caught.value.detail == "timed out" and transient(caught.value)


def test_an_answer_that_quotes_the_url_is_read_word_by_word():
    url = "https://api.github.com/" + REPORT
    assert not transient(GHError("gh api x: y", f'Get "{url}": no such host'))
    assert not transient(GHError("gh api x: y", 'Get "https://api.github.com/repos/o/r/issues/503": x509: bad certificate'))
    assert transient(GHError("gh api x: y", f'Get "{url}": unexpected EOF'))
    assert transient(GHError("gh api x: y", f'Get "{url}": EOF'))
    assert transient(GHError("gh api x: y", f'Get "{url}": dial tcp: i/o timeout'))
    assert transient(GHError("gh api x: y", "net/http: request canceled (Client.Timeout exceeded while awaiting headers)"))
    assert not transient(GHError("gh api x: y", 'Get "https://api.github.com/repos/o/r/contents/TimeoutAutomata": denied'))
    assert transient(GHError("gh api x: y", "gh: connection reset by peer"))
    assert transient(GHError("gh api x: y", "HTTP 503: Service Unavailable"))
    assert transient(GHError("gh api x: y", "502 Bad Gateway"))


def test_an_error_without_an_answer_is_judged_by_its_message():
    assert transient(GHError("gh api repos/o/r: unexpected EOF"))
    assert transient(GHError("GET repos/o/r: HTTP 502"))
    assert not transient(GHError("the commit was not made")) and not transient(ValueError("HTTP 502"))
    assert not_found(GHError("gh api repos/o/r/x: gh: Not Found (HTTP 404)"))
    assert not not_found(GHError("gh api repos/o/r/pulls/404: gh: Server Error (HTTP 500)"))
    assert not not_found(GHError("m", "gh: Server Error (HTTP 500)")) and not not_found(KeyError("HTTP 404"))


def test_an_api_error_object_in_a_cached_read_carries_its_body_as_the_answer(tmp_path):
    client = GH(); client.cache_dir = tmp_path / "cache"; client.read_delays = ()
    body = '{"message": "Not Found", "documentation_url": "https://docs.github.com/rest", "status": "404"}'
    client._run = lambda args, stdin=None: f"HTTP/2.0 200 OK\r\n\r\n{body}"
    with pytest.raises(GHError) as caught:
        client.api("repos/o/r/contents/SpaceOfCurves")
    assert caught.value.detail == body and not transient(caught.value)
