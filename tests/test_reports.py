"""Roadmap reports (reports.py): the marker and its shared field rules, the quoting of harvested text, the
`board sync` step that files REPORT jobs from the library's merged pull requests, and the safety of a job kind
no lane takes."""

import datetime as dt
import json
import re
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pytest

from tauceti_roadmap_worker import board, cli, config, intake, reports, watch, worker
from tauceti_roadmap_worker.board import Board, new_job
from tauceti_roadmap_worker.gh import GHError
from tauceti_roadmap_worker.lanes import Context

from .fakes import FakeBoard, FakeClaims, FakeIssuesGH, FakeTransport, example_config, job_issue

SHA = "a" * 40
LIBRARY = "https://github.com/TauCetiProject/TauCeti"
README = "TauCetiRoadmap/QuadraticFormInvariants/README.md"
ANCHOR = "Two forms of rank one are equivalent iff their diagonal chains are"


def marker(**over) -> str:
    data = {"roadmap": "QuadraticFormInvariants", "file": "README.md", "roadmap_sha": SHA, "anchor": ANCHOR,
            "kind": "false-statement", "effect": "worked-around",
            "refutes": ["TauCeti.exists_rankOne_equivalent_not_diagonalChain"],
            "replaces": ["TauCeti.diagonalChain_iff_equivalent_of_two_le"]} | over
    return reports.MARKER + json.dumps({k: v for k, v in data.items() if v is not None}) + "-->"


BODY = f"""This PR proves the Witt chain equivalence in rank at least two.

### Roadmap report

The roadmap states the chain equivalence for every rank; it is false in rank one (see
`TauCeti.exists_rankOne_equivalent_not_diagonalChain`). @someone please look. <!-- a comment -->

### Test plan

- lake build

{marker()}
"""


# --- the marker ------------------------------------------------------------------------------------------

def test_a_valid_marker_is_read_and_its_unknown_fields_ignored():
    found, problems = reports.parse("text\n" + marker(future="ignored", anchor="  Two  forms\nof rank one ") + "\nmore")
    assert problems == [] and len(found) == 1
    r = found[0]
    assert (r.roadmap, r.file, r.roadmap_sha, r.kind, r.effect) == ("QuadraticFormInvariants", "README.md", SHA,
                                                                   "false-statement", "worked-around")
    assert r.anchor == "Two forms of rank one" and r.identity[2] == "Two forms of rank one"
    assert r.refutes == ("TauCeti.exists_rankOne_equivalent_not_diagonalChain",)


def test_braces_and_quotes_inside_an_anchor_are_read():
    anchor = "theorem foo {R : Type*} [CommRing R] (x : R) : f {x} = \"}\""
    found, problems = reports.parse(marker(file="Suggested.lean", anchor=anchor))
    assert problems == [] and found[0].anchor == anchor


@pytest.mark.parametrize("over, why", [
    ({"roadmap": None}, "`roadmap` is missing"),
    ({"roadmap": "Quadratic-Forms"}, "`roadmap` is not a roadmap folder"),
    ({"roadmap": "1Forms"}, "`roadmap` is not a roadmap folder"),
    ({"file": "STATUS.md"}, "`file` is not one of"),
    ({"roadmap_sha": "abc123"}, "`roadmap_sha` is not 40 lowercase hex digits"),
    ({"anchor": "x" * 301}, "longer than 300"),
    ({"anchor": "   "}, "`anchor` is missing"),
    ({"kind": "typo"}, "`kind` is not a known kind"),
    ({"effect": "fixed"}, "`effect` is not blocked or worked-around"),
    ({"refutes": "TauCeti.x"}, "`refutes` is not a list"),
    ({"replaces": [f"TauCeti.x{i}" for i in range(11)]}, "more than 10 names"),
    ({"replaces": ["TauCeti.x y"]}, "not a declaration name"),
    ({"refutes": ["`TauCeti.x`"]}, "not a declaration name"),
    ({"refutes": [3]}, "not a declaration name"),
])
def test_a_marker_with_a_missing_or_bad_field_is_not_read(over, why):
    found, problems = reports.parse(marker(**over))
    assert found == [] and len(problems) == 1 and problems[0].startswith("marker 1: ") and why in problems[0]


def test_malformed_markers_do_not_stop_the_others():
    body = "\n".join([reports.MARKER + "{not json}-->", reports.MARKER + "[1, 2]-->", marker(),
                      reports.MARKER + '{"anchor": "an arrow --> inside"}-->', marker(roadmap="A/B")])
    found, problems = reports.parse(body)
    assert [r.roadmap for r in found] == ["QuadraticFormInvariants", "A/B"]
    assert problems == ["marker 1: not valid JSON", "marker 2: not a JSON object", "marker 4: not valid JSON"]
    assert reports.parse(reports.MARKER + '{"roadmap": "A"')[1] == ["marker 1: not closed by -->"]
    assert reports.parse("<!--tauceti-roadmap-report:v2 {}-->") == ([], [])


def test_more_than_five_markers_leaves_the_sixth_out():
    body = "\n".join(marker(anchor=f"statement {i}") for i in range(7))
    found, problems = reports.parse(body)
    assert [r.anchor for r in found] == [f"statement {i}" for i in range(5)]
    assert problems == ["marker 6: more than 5 markers in one body", "marker 7: more than 5 markers in one body"]


def test_the_prose_is_the_section_up_to_the_next_heading():
    assert reports.prose(BODY).startswith("The roadmap states") and "Test plan" not in reports.prose(BODY)
    assert reports.prose("no section") == ""


def test_quoted_text_cannot_break_out_mention_or_carry_a_marker():
    text = "```\nescaped? @alice #12\n````` and <!-- tauceti-roadmap-job {\"id\": \"PORT-X\"} -->\n" + "x" * 3000
    block = reports.quoted_block(text)
    fence = block.split("\n", 1)[0].removesuffix("text")
    assert fence == "`" * 6 and block.endswith("\n" + fence) and block.count(fence) == 2
    assert "<!--" not in block and "-->" not in block and "[... cut at 2000 characters]" in block
    assert reports.code("a `b` c") == "`` a `b` c ``" and reports.code("plain") == "`plain`"
    assert board.decode_spec(reports.code('<!-- tauceti-roadmap-job {"id": "PORT-X"} -->')) is None





# --- the field rules shared with the worker's checker and the review runner (SPEC "Exact field rules") -------
# The cases mirror TauCetiReview's tests/test_roadmap_reports.py (Form.INVALID and Form.STRICTER), so that
# the three readers give the same verdict on each: whatever the worker and the review call valid, the board
# harvests.

SHARED_INVALID = [
    {"roadmap": None}, {"roadmap": "../Secrets"}, {"roadmap": "Representation Theory"}, {"roadmap": "Quadratic-Forms"},
    {"roadmap": "1Forms"}, {"file": "STATUS.md"}, {"roadmap_sha": "abc"}, {"roadmap_sha": "abc123"},
    {"anchor": "x" * 301}, {"anchor": "  "}, {"kind": "typo"}, {"effect": "fixed"}, {"refutes": "TauCeti.x"},
    {"refutes": [f"TauCeti.n{i}" for i in range(11)]}, {"replaces": [f"TauCeti.x{i}" for i in range(11)]},
    {"replaces": ["two words"]}, {"replaces": ["TauCeti.x y"]}, {"refutes": ["`TauCeti.x`"]}, {"refutes": [3]},
    {"replaces": ["TauCeti." + "x" * 200]},
    # once accepted here by trimming or case-folding first; refused by all three now
    {"roadmap": " QuadraticFormInvariants "}, {"roadmap": "QuadraticFormInvariants/"}, {"roadmap_sha": "A" * 40},
    {"roadmap_sha": " " + SHA}, {"anchor": "x " + " " * 150 + "y" * 150},
    {"refutes": ["TauCeti..x"]}, {"refutes": ["TauCeti.x."]}, {"refutes": ["TauCeti.<x>"]},
    {"replaces": ["@TauCeti.x"]},
]
SHARED_VALID = [{}, {"refutes": None, "replaces": None, "future": 1}, {"roadmap": "RepresentationTheory/CompactGroups"},
                {"file": "Suggested.lean", "anchor": "theorem foo {R} : \"}\""}]


@pytest.mark.parametrize("fields", SHARED_INVALID, ids=lambda f: json.dumps(f)[:40])
def test_the_shared_rules_refuse(fields):
    found, problems = reports.parse(marker(**fields) + "\n" + marker(anchor="another"))
    assert [r.anchor for r in found] == ["another"] and len(problems) == 1 and problems[0].startswith("marker 1: ")


@pytest.mark.parametrize("fields", SHARED_VALID, ids=lambda f: json.dumps(f)[:40])
def test_the_shared_rules_accept(fields):
    assert len(reports.parse(marker(**fields))[0]) == 1



def test_a_deeply_nested_marker_is_invalid_not_a_crash():
    nested = reports.MARKER + "[" * 100000 + "]" * 100000 + "-->"
    found, problems = reports.parse(nested + "\n" + marker())
    assert len(found) == 1 and problems == ["marker 1: not valid JSON"]


# --- the step ------------------------------------------------------------------------------------------------

FORGEJO = "https://git.taucetiproject.org/TauCetiProject/TauCeti"
TRAILERS = {"github": "Source-PR: TauCetiProject/TauCeti#{n}", "forgejo": f"Source-PR: forgejo:{FORGEJO}@1#{{n}}",
            None: ""}


def item(number: int, body: str = BODY, forge: str | None = "github") -> dict:
    """A commit of the library's main as the commit search answers it: the merged pull request's title, its
    description and the merge's trailers."""
    sha = f"{number:040x}"
    message = (f"feat: rank two (#{number})\n\n{body}\n\n{TRAILERS[forge].format(n=number)}\n"
               f"Accepted-Head: {'b' * 40}\n")
    return {"sha": sha, "html_url": f"{LIBRARY}/commit/{sha}", "commit": {"message": message}}


class ReportsGH:
    """GitHub for the step: the commit search of the library, the content branch's ref and the roadmap's files
    by GraphQL blobs."""

    def __init__(self, search=(), files=None, incomplete=False, comments=(), issues=None):
        self.search, self.incomplete = list(search), incomplete
        # The comments of each collecting issue (None: its read fails), and the issues carrying the label
        # ("fail": the listing fails).
        self.threads = comments if isinstance(comments, dict) else {ISSUE: comments}
        self.labelled = issues if issues is not None else [{"number": ISSUE, "state": "open"}]
        self.files = dict(files if files is not None else {README: "intro\n- Two forms of rank one are equivalent\n"
                                                           "  iff their diagonal   chains are equal.\n"})
        self.calls: list[str] = []

    def api(self, path, paginate=False):
        self.calls.append(path)
        if path.startswith("search/commits?"):
            page = int(parse_qs(urlsplit(path).query)["page"][0])
            return {"total_count": len(self.search), "incomplete_results": self.incomplete,
                    "items": self.search[(page - 1) * 100:page * 100]}
        if path.startswith("repos/TauCetiProject/TauCeti/issues?"):
            if self.labelled == "fail":
                raise GHError(f"GET {path}: HTTP 502")
            return self.labelled
        m = re.match(r"repos/TauCetiProject/TauCeti/issues/(\d+)/comments\?", path)
        if m:
            thread = self.threads.get(int(m.group(1)), [])
            if thread is None:
                raise GHError(f"GET {path}: HTTP 502")
            page = int(parse_qs(urlsplit(path).query)["page"][0])
            return list(thread)[(page - 1) * 100:page * 100]
        if path.endswith("/git/ref/heads/main"):
            return {"object": {"sha": "c" * 40, "type": "commit"}}
        raise GHError(f"GET {path}: not faked")

    def graphql(self, query, **variables):
        out = {}
        for alias, expr in re.findall(r'(b\d+): object\(expression: ("(?:[^"\\]|\\.)*")\)', query):
            _ref, _, path = json.loads(expr).partition(":")
            text = self.files.get(path)
            out[alias] = None if text is None else {"text": text, "isTruncated": False}
        return {"repository": out}


ISSUE, LABEL = 77, "roadmap-reports"


def comment(cid: int, body: str = BODY, assoc: str = "MEMBER", login: str = "tauceti-ai-for-science",
            issue: int = ISSUE) -> dict:
    """A comment on a collecting issue of the library, as GitHub lists it."""
    return {"id": cid, "html_url": f"{LIBRARY}/issues/{issue}#issuecomment-{cid}", "body": body,
            "user": {"login": login}, "author_association": assoc}


def context(gh, jobs=(), dry_run=False, transport=None, **over):
    cfg = example_config()
    cfg.reports.enabled = True
    for key, value in over.items():
        setattr(cfg.reports, key, value)
    return SimpleNamespace(cfg=cfg, gh=gh, board=FakeBoard(jobs=list(jobs)), dry_run=dry_run, transport=transport)


NOW = dt.datetime(2026, 11, 24, 12, 0, tzinfo=dt.UTC)


def filed_job(ctx):
    """The board as it is after a run: the jobs it filed listed by `kind_jobs`."""
    for job, state, _preamble in ctx.board.created:
        job.number, job.state = 500 + len(ctx.board.jobs), state
        ctx.board.jobs.append(job)
    ctx.board.created = []


def test_a_merged_report_is_filed_once():
    gh = ReportsGH([item(1)])
    ctx = context(gh)
    out = reports.sync_reports(ctx, now=NOW)
    [(job, state, preamble)] = ctx.board.created
    assert job.id == "REPORT-QuadraticFormInvariants~1" and state == "available"
    assert job.inputs["sources"] == [f"{LIBRARY}/pull/1"] and job.inputs["anchor"] == ANCHOR
    assert f"`{README}`" in preamble and "@someone" in preamble and "<!--" not in preamble
    assert "Correct the roadmap" in preamble
    assert out == [f"reports: {LIBRARY}/pull/1: filed REPORT-QuadraticFormInvariants~1 (#501) "
                   "(QuadraticFormInvariants README.md, false-statement)"]
    q = parse_qs(urlsplit(gh.calls[0]).query)["q"][0]
    assert q == 'repo:TauCetiProject/TauCeti "tauceti-roadmap-report:v1" committer-date:>=2026-11-21'
    assert f"- Reported in {LIBRARY}/pull/1, merged as {LIBRARY}/commit/{1:040x}." in preamble
    # The next run finds it on the board and does nothing, not even a read of the content branch.
    filed_job(ctx)
    gh.calls = []
    assert reports.sync_reports(ctx, now=NOW) == ["reports: nothing new"]
    assert ctx.board.created == [] and ctx.board.posted == [] and len(gh.calls) == 1


def test_a_second_source_is_noted_once_on_the_job_open_or_closed():
    gh = ReportsGH([item(1)])
    ctx = context(gh)
    reports.sync_reports(ctx, now=NOW)
    filed_job(ctx)
    ctx.board.jobs[0].closed = True
    gh.search.append(item(2, body=marker(anchor=ANCHOR.replace(" ", "\n  "))))
    gh.search.append(item(3, body=marker(anchor=ANCHOR.lower())))     # case kept: another
    out = reports.sync_reports(ctx, now=NOW)
    job = ctx.board.jobs[0]
    assert ctx.board.posted == [(job.number, f"Reported again in {LIBRARY}/pull/2.")]
    assert job.inputs["sources"] == [f"{LIBRARY}/pull/1", f"{LIBRARY}/pull/2"] and ctx.board.specs[0][0] == job.id
    assert f"reports: {LIBRARY}/pull/2: QuadraticFormInvariants README.md: already {job.id}; source noted" in out
    assert ctx.board.created == []         # #3 is another report (case kept), whose anchor main does not hold
    # A spec write that failed is mended by the next run without a second note.
    job.inputs["sources"] = [f"{LIBRARY}/pull/1"]
    reports.sync_reports(ctx, now=NOW)
    assert len(ctx.board.posted) == 1 and job.inputs["sources"][-1] == f"{LIBRARY}/pull/2"


def test_the_source_is_the_pull_request_the_trailer_names_on_either_forge():
    gh = ReportsGH([item(1), item(2, body=marker(anchor="diagonal chains"), forge="forgejo"),
                    item(3, body=marker(anchor="rank one are equivalent"), forge=None)])
    ctx = context(gh)
    reports.sync_reports(ctx, now=NOW)
    assert [j.inputs["sources"] for j, _s, _p in ctx.board.created] == [
        [f"{LIBRARY}/pull/1"], [f"{FORGEJO}/pulls/2"], [f"{LIBRARY}/commit/{3:040x}"]]
    assert all(not c.startswith("repos/TauCetiProject/TauCeti/") for c in gh.calls)      # no merge check


def test_the_account_ends_before_the_markers_signature_and_trailers():
    body = f"Proves it.\n\n### Roadmap report\n\nRank one fails.\n{marker()}\n\n🤖 Prepared with Claude Code"
    message = item(1, body=body, forge="forgejo")["commit"]["message"]
    assert reports.prose(message) == "Rank one fails."
    tail = "\n\nConflict resolution: the queue kept main's version."
    assert reports.prose("### Roadmap report\n\nRank one fails.\n\nSource-PR: o/n#1" + tail) == "Rank one fails."


def test_a_report_whose_anchor_is_not_on_main_is_not_filed():
    gh = ReportsGH([item(1, body=marker(anchor="a statement main never had")),
                    item(2, body=marker(roadmap="Elsewhere"))])
    gh.files["TauCetiRoadmap/completed/Elsewhere/README.md"] = "x"
    out = reports.sync_reports(ctx := context(gh), now=NOW)
    assert ctx.board.created == []
    assert (f"reports: {LIBRARY}/pull/1: QuadraticFormInvariants README.md: the anchor is not in the file on main "
            "(or main could not be read); not filed") in out
    assert (f"reports: {LIBRARY}/pull/2: Elsewhere README.md: the anchor is not in the file on main (or main could "
            "not be read); not filed") in out


def test_a_report_on_a_completed_roadmap_is_filed():
    gh = ReportsGH([item(1)], files={README.replace("TauCetiRoadmap/", "TauCetiRoadmap/completed/"):
                                     "Two forms of rank one are equivalent iff their diagonal chains are equal."})
    ctx = context(gh)
    ctx.cfg.roadmap.completed_dir = "TauCetiRoadmap/completed"
    reports.sync_reports(ctx, now=NOW)
    [(_job, _s, preamble)] = ctx.board.created
    assert "`TauCetiRoadmap/completed/QuadraticFormInvariants/README.md`" in preamble


def test_the_cap_leaves_the_rest_for_a_later_run_and_rounds_count_on():
    text = "\n".join(f"statement {i} holds." for i in range(4))
    gh = ReportsGH([item(i, body=marker(anchor=f"statement {i}")) for i in range(4)], files={README: text})
    ctx = context(gh, per_run=3)
    out = reports.sync_reports(ctx, now=NOW)
    assert [j.id for j, _s, _p in ctx.board.created] == [f"REPORT-QuadraticFormInvariants~{k}" for k in (1, 2, 3)]
    assert out[-1] == (f"reports: {LIBRARY}/pull/3: QuadraticFormInvariants README.md: left for a later run "
                       "([reports] per_run)")
    filed_job(ctx)
    reports.sync_reports(ctx, now=NOW)
    assert [j.id for j, _s, _p in ctx.board.created] == ["REPORT-QuadraticFormInvariants~4"]


def test_a_dry_run_writes_nothing():
    gh = ReportsGH([item(1)])
    ctx = context(gh, dry_run=True)
    out = reports.sync_reports(ctx, now=NOW)
    assert out == [f"reports: {LIBRARY}/pull/1: would file REPORT-QuadraticFormInvariants~1 (QuadraticFormInvariants "
                   "README.md, false-statement) (dry run)"]
    assert ctx.board.created == [] and ctx.board.posted == [] and ctx.board.specs == []


@pytest.mark.parametrize("incomplete, count", [(True, 1), (False, 301)])
def test_a_search_that_is_not_whole_does_nothing(incomplete, count):
    gh = ReportsGH([item(i, body=marker(anchor="diagonal chains")) for i in range(count)], incomplete=incomplete)
    ctx = context(gh)
    line, nothing = reports.sync_reports(ctx, now=NOW)
    assert line.startswith("reports: ") and line.endswith("; nothing done for the commits this run")
    assert nothing == "reports: nothing new"
    assert ctx.board.created == [] and all(c.startswith("search/") for c in gh.calls)


@pytest.mark.parametrize("count", [299, 300, 301])
def test_three_full_pages_are_a_whole_search_only_when_nothing_is_left(count):
    gh = ReportsGH([item(i, body="no marker") for i in range(count)])
    out = reports.sync_reports(context(gh), now=NOW)
    assert out == (["reports: more than 300 commits in 3 days; nothing done for the commits this run"] * (count > 300)
                   + ["reports: nothing new"])
    assert len(gh.calls) == 3


def test_the_step_is_off_by_default_and_its_configuration_is_checked():
    gh = ReportsGH([item(1)])
    ctx = context(gh)
    ctx.cfg.reports = config.Reports()
    assert reports.sync_reports(ctx, now=NOW) == [] and gh.calls == []
    text = (config.paths.HERE / "tauceti-roadmap.toml.example").read_text(encoding="utf-8")
    assert config.parse(text).reports.enabled is False
    for old, new, why in (('library = ""', 'library = "TauCeti"', "reports.library"),
                          ("lookback_days = 3", "lookback_days = 0", "reports.lookback_days"),
                          ('collecting_associations = ["OWNER"', 'collecting_associations = ["FRIEND"',
                           "reports.collecting_associations: unknown association 'FRIEND'")):
        assert text.count(old) == 1
        with pytest.raises(config.ConfigError, match=why):
            config.parse(text.replace(old, new))


# --- a kind no lane takes ----------------------------------------------------------------------------------

def test_report_job_ids_titles_and_issue_text():
    job = new_job("REPORT-QuadraticFormInvariants~1", inputs={"roadmap": "QuadraticFormInvariants"})
    assert job.kind == "report" and board.make_id("report", "Foo") == "REPORT-Foo~1"
    assert board.title_for(job) == "[Report] QuadraticFormInvariants (round 1)"
    assert board.stage_of(job.id) == "REPORT" and "report" in board.NO_LANE
    body = board.issue_body(job, "o/board", "packages", preamble="text")
    assert "No worker lane takes `report` jobs yet" in body and "work --only" not in body
    assert board.decode_spec(body).id == job.id
    assert reports.job_name("RepresentationTheory/compactGroups") == "CompactGroups"


def test_a_worker_never_takes_a_report_job(tmp_path, monkeypatch):
    monkeypatch.setenv("TAUCETI_PROJECT_STATE", str(tmp_path / "state"))
    cfg = example_config()
    gh = FakeIssuesGH([job_issue(1, "REPORT-Foo~1", "available", inputs={"roadmap": "Foo"})])
    ns = FakeClaims()
    ctx = Context(cfg=cfg, gh=gh, board=Board(cfg, gh), claims=ns, worker_id="w1", operator="alice", agent="codex",
                  model="m")
    monkeypatch.setattr(worker, "lane_for", lambda job: pytest.fail(f"a lane was asked for {job.id}"))
    assert worker.work_once(ctx, None, log=lambda line: None).status == "idle"
    assert worker.work_once(ctx, None, job_id="REPORT-Foo~1", log=lambda line: None).status == "idle"
    assert ns.acquired == [] and gh.writes == [] and gh.states(1) == ["available"]


def test_work_only_and_overflow_refuse_the_report_kind(monkeypatch):
    monkeypatch.setattr(cli.GH, "login", lambda self: "alice")
    with pytest.raises(SystemExit, match="no lane takes report jobs"):
        cli.main(["--conf", str(cli.paths.HERE / "tauceti-roadmap.toml.example"), "--dry-run", "work", "--worker-id",
                  "w", "--only", "report"])
    with pytest.raises(SystemExit, match="unknown kind 'report'"):
        cli._overflow("report=30")


def test_status_lists_report_jobs_and_resume_ignores_them():
    cfg = example_config()
    gh = FakeIssuesGH([job_issue(1, "REPORT-Foo~1", "available"), job_issue(2, "PKG-Foo", "done")])
    issues = gh.api("repos/o/board/issues?labels=roadmap-job&state=open")
    text = watch.status(Board(cfg, gh), [i | {"updated_at": "2026-11-24T10:00:00+00:00"} for i in issues], {}, "P",
                        at=NOW)
    assert "available (1)" in text and "REPORT-Foo~1" in text
    jobs = Board(cfg, gh).all_jobs()
    # A REPORT job of the roadmap neither holds its resumption nor is taken for its last job.
    ctx = SimpleNamespace(cfg=cfg, gh=gh, board=Board(cfg, gh))
    assert "REPORT" not in intake.resume_roadmap(ctx, "Foo", jobs, yes=False)


def test_the_intake_takes_no_submission_for_a_report_job(monkeypatch):
    cfg = example_config()
    gh = FakeIssuesGH([job_issue(1, "REPORT-Foo~1", "available")])
    ctx = SimpleNamespace(cfg=cfg, gh=gh, board=Board(cfg, gh))
    for name, value in (("admission_problems", lambda *a, **k: []), ("submission_files", lambda *a, **k: ([], [])),
                        ("deliverable_problems", lambda *a, **k: []), ("_checks", lambda *a, **k: ([], False))):
        monkeypatch.setattr(intake, name, value)
    pr = {"number": 5, "state": "open", "draft": False, "labels": [], "user": {"login": "alice"},
          "head": {"sha": "b" * 40, "repo": {"full_name": "alice/board"}},
          "body": "Refs #1\n\n" + board.encode_submission("REPORT-Foo~1", "w1", "alice", "codex")}
    out = intake.intake(ctx, 5, yes=True, pr=pr)
    assert out == "#5: not merged: REPORT-Foo~1 is a report job, which no lane takes and no submission answers"


def test_the_origin_upkeep_leaves_report_jobs_alone():
    target = new_job("TARGET-Foo", inputs={"origin": "target:3"})
    target.number, target.state = 3, "done"
    report = new_job("REPORT-Foo~1", inputs={"roadmap": "Foo"})
    report.number, report.state = 9, "available"
    design = new_job("DESIGN-Foo")
    design.number, design.state = 4, "available"
    fb = FakeBoard(jobs=[target, report, design])
    assert intake.sync_origins(SimpleNamespace(cfg=example_config(), board=fb)) == ["DESIGN-Foo: origin target:3"]
    assert [jid for jid, _spec in fb.specs] == ["DESIGN-Foo"]




# --- the collecting issue ------------------------------------------------------------------------------------

def test_a_comment_on_the_collecting_issue_files_a_job_marked_unreviewed():
    gh = ReportsGH([], comments=[comment(1), comment(2, body=marker(anchor="diagonal chains"), assoc="NONE",
                                                              login="passer-by")])
    ctx = context(gh, collecting_label=LABEL)
    out = reports.sync_reports(ctx, now=NOW)
    [(job, _state, preamble)] = ctx.board.created
    url = f"{LIBRARY}/issues/{ISSUE}#issuecomment-1"
    assert job.inputs["sources"] == [url] and job.inputs["via"] == "collecting-issue"
    assert f"- Reported in {url}. {reports.UNREVIEWED}" in preamble and "@someone" in preamble
    assert (f"reports: {LIBRARY}/issues/{ISSUE}#issuecomment-2: passer-by (NONE) is not an accepted author; "
            "not read") in out
    q = parse_qs(urlsplit(next(c for c in gh.calls if "/comments?" in c)).query)
    assert q["since"] == ["2026-11-21T00:00:00Z"]
    q = parse_qs(urlsplit(next(c for c in gh.calls if "/issues?" in c)).query)
    assert (q["labels"], q["state"], q["since"]) == ([LABEL], ["all"], ["2026-11-21T00:00:00Z"])
    # An edited comment is listed again (the `since` filter is by update time): nothing more happens.
    filed_job(ctx)
    assert reports.sync_reports(ctx, now=NOW) == [out[0], "reports: nothing new"]
    assert ctx.board.created == [] and ctx.board.posted == []


@pytest.mark.parametrize("assoc, counts", [("OWNER", True), ("COLLABORATOR", True), ("CONTRIBUTOR", True),
                                           ("FIRST_TIME_CONTRIBUTOR", False), ("NONE", False)])
def test_only_the_accepted_associations_count(assoc, counts):
    ctx = context(ReportsGH([], comments=[comment(1, assoc=assoc)]), collecting_label=LABEL)
    reports.sync_reports(ctx, now=NOW)
    assert len(ctx.board.created) == counts


def test_a_report_filed_from_a_commit_and_repeated_on_the_issue_is_one_job_with_two_sources():
    gh = ReportsGH([item(1)], comments=[])
    ctx = context(gh, collecting_label=LABEL)
    reports.sync_reports(ctx, now=NOW)
    filed_job(ctx)
    gh.threads[ISSUE] = [comment(5, body="Again.\n" + marker() + "\n" + reports.MARKER + "{bad}-->")]
    out = reports.sync_reports(ctx, now=NOW)
    url = f"{LIBRARY}/issues/{ISSUE}#issuecomment-5"
    job = ctx.board.jobs[0]
    assert ctx.board.posted == [(job.number, f"Reported again in {url}.")] and ctx.board.created == []
    assert job.inputs["sources"] == [f"{LIBRARY}/pull/1", url] and job.inputs["via"] == "commit"
    assert f"reports: {url}: marker 2: not valid JSON; not read" in out


def test_an_unreadable_listing_or_issue_leaves_the_rest_working_and_off_reads_nothing():
    gh = ReportsGH([item(1)], issues="fail")
    ctx = context(gh, collecting_label=LABEL)
    out = reports.sync_reports(ctx, now=NOW)
    assert [j.inputs["sources"] for j, _s, _p in ctx.board.created] == [[f"{LIBRARY}/pull/1"]]
    assert out[0].startswith("reports: the collecting issues could not be listed (GET ")
    assert out[0].endswith("; nothing done for the collecting issues this run")
    gh = ReportsGH([], comments={ISSUE: None, 80: [comment(1, issue=80)]},
                   issues=[{"number": ISSUE, "state": "open"}, {"number": 80, "state": "open"}])
    ctx = context(gh, collecting_label=LABEL)
    out = reports.sync_reports(ctx, now=NOW)
    assert [j.inputs["sources"] for j, _s, _p in ctx.board.created] == [[f"{LIBRARY}/issues/80#issuecomment-1"]]
    assert out[0].startswith(f"reports: collecting issue #{ISSUE} could not be read (GET ")
    gh = ReportsGH([], comments=[comment(1)])
    reports.sync_reports(context(gh), now=NOW)
    assert not any("/issues" in c for c in gh.calls)


def test_during_a_rotation_both_labelled_issues_count_and_a_labelled_pull_request_does_not():
    gh = ReportsGH([], comments={ISSUE: [comment(1)], 90: [comment(2, body=marker(anchor="diagonal chains"),
                                                                    issue=90)]},
                   issues=[{"number": 90, "state": "open"}, {"number": ISSUE, "state": "closed"},
                           {"number": 91, "state": "open", "pull_request": {"url": "x"}}])
    ctx = context(gh, collecting_label=LABEL)
    reports.sync_reports(ctx, now=NOW)
    assert sorted(j.inputs["sources"][0] for j, _s, _p in ctx.board.created) == [
        f"{LIBRARY}/issues/77#issuecomment-1", f"{LIBRARY}/issues/90#issuecomment-2"]
    assert not any("/issues/91/" in c for c in gh.calls)


def test_no_labelled_issue_is_quiet_and_too_many_do_nothing():
    gh = ReportsGH([], issues=[])
    assert reports.sync_reports(context(gh, collecting_label=LABEL), now=NOW) == ["reports: nothing new"]
    gh = ReportsGH([], issues=[{"number": n, "state": "open"} for n in range(6)])
    out = reports.sync_reports(context(gh, collecting_label=LABEL), now=NOW)
    assert out == ["reports: more than 5 issues carry the collecting label; nothing done for the collecting issues "
                   "this run", "reports: nothing new"]
    assert not any("/comments" in c for c in gh.calls)


# --- collecting issues on Forgejo ------------------------------------------------------------------------------

FORGEJO_BASE = "https://git.taucetiproject.org"
FORGEJO_API = f"{FORGEJO_BASE}/api/v1/repos/TauCetiProject/TauCeti"


def forgejo(issues=(), threads=None) -> FakeTransport:
    """The Forgejo instance: its labelled issues (`issues`: numbers, or dicts; None: the listing fails) and
    each one's comments (`threads`: number -> comments)."""
    t = FakeTransport()
    listing = (f"{FORGEJO_API}/issues?type=issues&state=all&since=2026-11-21T00%3A00%3A00Z&labels={LABEL}"
               "&limit=6")
    if issues is not None:
        t.add(listing, json.dumps([i if isinstance(i, dict) else {"number": i} for i in issues]).encode())
    for number, comments in (threads or {}).items():
        t.add(f"{FORGEJO_API}/issues/{number}/comments?since=2026-11-21T00%3A00%3A00Z", json.dumps(comments).encode())
    return t


def fcomment(cid: int, number: int, body: str = BODY, login: str = "frederic-mahe-bot") -> dict:
    return {"id": cid, "html_url": f"{FORGEJO}/issues/{number}#issuecomment-{cid}", "body": body,
            "user": {"login": login, "restricted": False}}


def test_a_comment_on_a_forgejo_collecting_issue_files_a_job_marked_unreviewed():
    t = forgejo([5], {5: [fcomment(1, 5)]})
    ctx = context(ReportsGH([], issues=[]), transport=t, collecting_label=LABEL, forgejo=FORGEJO_BASE)
    reports.sync_reports(ctx, now=NOW)
    [(job, _s, preamble)] = ctx.board.created
    assert job.inputs["sources"] == [f"{FORGEJO}/issues/5#issuecomment-1"] and job.inputs["via"] == "collecting-issue"
    assert reports.UNREVIEWED in preamble


def test_the_forgejo_logins_narrow_who_counts():
    t = forgejo([5], {5: [fcomment(1, 5, login="Stranger"), fcomment(2, 5, body=marker(anchor="diagonal chains"),
                                                                     login="Bot-1")]})
    ctx = context(ReportsGH([], issues=[]), transport=t, collecting_label=LABEL, forgejo=FORGEJO_BASE,
                  forgejo_logins=["bot-1"])
    out = reports.sync_reports(ctx, now=NOW)
    assert [j.inputs["sources"] for j, _s, _p in ctx.board.created] == [[f"{FORGEJO}/issues/5#issuecomment-2"]]
    assert (f"reports: {FORGEJO}/issues/5#issuecomment-1: Stranger (not in forgejo_logins) is not an accepted "
            "author; not read") in out


def test_a_forgejo_rotation_reads_both_issues_and_never_a_pull_request():
    t = forgejo([7, {"number": 6, "state": "closed"}, {"number": 8, "pull_request": {"merged": False}}],
                {7: [fcomment(1, 7)], 6: [fcomment(2, 6, body=marker(anchor="diagonal chains"))],
                 8: [fcomment(3, 8, body=marker(anchor="rank one are equivalent"))]})
    ctx = context(ReportsGH([], issues=[]), transport=t, collecting_label=LABEL, forgejo=FORGEJO_BASE)
    reports.sync_reports(ctx, now=NOW)
    assert sorted(j.inputs["sources"][0] for j, _s, _p in ctx.board.created) == [
        f"{FORGEJO}/issues/6#issuecomment-2", f"{FORGEJO}/issues/7#issuecomment-1"]
    assert not any("/issues/8/" in u for u in t.requests)


def test_forgejo_failing_leaves_the_other_sources_working_and_no_option_reads_nothing():
    gh = ReportsGH([item(1)], comments=[comment(2, body=marker(anchor="diagonal chains"))])
    t = forgejo(None)
    ctx = context(gh, transport=t, collecting_label=LABEL, forgejo=FORGEJO_BASE)
    out = reports.sync_reports(ctx, now=NOW)
    assert sorted(j.inputs["sources"][0] for j, _s, _p in ctx.board.created) == [
        f"{LIBRARY}/issues/{ISSUE}#issuecomment-2", f"{LIBRARY}/pull/1"]
    assert any(line.startswith(f"reports: Forgejo: {FORGEJO_API}/issues?") and "(HTTP 404)" in line for line in out)
    t = forgejo([5], {5: [fcomment(1, 5)]})
    reports.sync_reports(context(ReportsGH([], issues=[]), transport=t, collecting_label=LABEL), now=NOW)
    reports.sync_reports(context(ReportsGH([], issues=[]), transport=t, forgejo=FORGEJO_BASE), now=NOW)
    assert t.requests == []


def test_a_report_on_both_forges_issues_is_one_job_with_two_sources():
    t = forgejo([5], {5: [fcomment(1, 5)]})
    ctx = context(ReportsGH([], comments=[comment(9)]), transport=t, collecting_label=LABEL, forgejo=FORGEJO_BASE)
    reports.sync_reports(ctx, now=NOW)
    [(job, _s, _p)] = ctx.board.created
    assert job.inputs["sources"] == [f"{LIBRARY}/issues/{ISSUE}#issuecomment-9", f"{FORGEJO}/issues/5#issuecomment-1"]
    assert ctx.board.posted == [(job.number, f"Reported again in {FORGEJO}/issues/5#issuecomment-1.")]


@pytest.mark.parametrize("count", [299, 300, 301])
def test_three_full_pages_of_comments_are_whole_only_when_nothing_is_left(count):
    gh = ReportsGH([], comments=[comment(i, body="no marker") for i in range(count)])
    out = reports.sync_reports(context(gh, collecting_label=LABEL), now=NOW)
    over = [f"reports: more than 300 comments on collecting issue #{ISSUE} in 3 days; nothing done for it this run"]
    assert out == over * (count > 300) + ["reports: nothing new"]


@pytest.mark.parametrize("count", [300, 301])
def test_a_forgejo_issue_of_exactly_300_comments_is_whole(count):
    t = forgejo([5], {5: [fcomment(i, 5, body="no marker") for i in range(count)]})
    ctx = context(ReportsGH([], issues=[]), transport=t, collecting_label=LABEL, forgejo=FORGEJO_BASE)
    out = reports.sync_reports(ctx, now=NOW)
    assert out == ["reports: Forgejo: more than 300 comments on collecting issue #5; nothing done for it this run"] * (
        count > 300) + ["reports: nothing new"]


@pytest.mark.parametrize("count", [5, 6])
def test_five_labelled_issues_are_read_and_six_are_too_many(count):
    gh = ReportsGH([], issues=[{"number": n, "state": "open"} for n in range(count)])
    out = reports.sync_reports(context(gh, collecting_label=LABEL), now=NOW)
    assert ("reports: more than 5 issues carry the collecting label; nothing done for the collecting issues this run"
            in out) is (count > 5)
    assert sum("/comments?" in c for c in gh.calls) == (5 if count == 5 else 0)
