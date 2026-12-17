"""The scope of a roadmap in the AI reviews: every report's `Scope:` line says whether the roadmap is mainstream
mathematics; a flagged one opens the comment with a warning under its verdict, marks its marker, is owed by
every round briefed for it, puts `[prreview] scope_label` on the pull request (never taken off, never put
back once someone took it off), and keeps the approval label off."""

import json
from types import SimpleNamespace

import pytest

from tauceti_roadmap_worker import config, deplabels, prompts, prreviews, replies
from tauceti_roadmap_worker.board import new_job
from tauceti_roadmap_worker.gh import GHError
from tauceti_roadmap_worker.lanes import lane_for
from tauceti_roadmap_worker.lanes import base as lane_base
from tauceti_roadmap_worker.lanes import prreview as lane_prreview

from .test_overlaps import DEPS, MAIN, READY, build, named_writes
from .test_prreview import ADVERSARIAL, FINDING, H1, REPO, REPORT, LabelGH, finished_ws, lane_ctx
from .test_prreview import review_env  # noqa: F401 (fixture)

SCOPE_LABEL = "possibly-out-of-scope"
FLAGGED = ("Scope: POSSIBLY OUT OF SCOPE — the headline targets 2.1 and 3.4 are a model of planetary orbits in "
           "physical units; the one source of both, `Notes2024`, is a deposit with no refereed venue.")
MAINSTREAM = ("Scope: mainstream mathematics — 2.1 is Theorem 4.2 of an invented monograph (Example Press, 2001), "
              "read at the publisher's page.")
REASON = ("the headline targets 2.1 and 3.4 are a model of planetary orbits in physical units; the one source of "
          "both, `Notes2024`, is a deposit with no refereed venue.")
SHOWN = "T" + REASON[1:]                    # as the warning shows it, a sentence
NOTE = ("A maintainer decides whether this roadmap belongs in the project. This is not a finding and does not change "
        "the verdict.")


def report_with(line: str, status: str = "accepted") -> str:
    """A pull-request review's report whose verified-sound section closes with `line`."""
    text = REPORT.format(h7=H1[:7], v=status, findings="" if status == "accepted" else FINDING)
    return text.replace("\n## Not verifiable", f"\n{line}\n\n## Not verifiable")


# --- reading the line ------------------------------------------------------------------------------------

def test_the_line_is_read_in_both_forms_with_its_decorations_and_continuation():
    assert prreviews.scope_statement(f"# Review\n\n{MAINSTREAM}\n") == (False, MAINSTREAM.split(": ", 1)[1])
    assert prreviews.scope_statement(f"# Review\n\n{FLAGGED}\n") == (True, FLAGGED.split(": ", 1)[1])
    assert prreviews.scope_form(MAINSTREAM.split(": ", 1)[1])[0] == "mainstream"
    assert prreviews.scope_form(FLAGGED.split(": ", 1)[1]) == ("flagged", REASON)
    # The decorations a provenance line may carry, and emphasis on the form, in any case.
    for line in ("**Scope:** **POSSIBLY OUT OF SCOPE** — physics.", "- Scope: possibly out of scope: physics.",
                 "> *Scope*: _Possibly Out Of Scope_ – physics.", "__Scope:__ Possibly out of scope -- physics."):
        flagged, text = prreviews.scope_statement(f"# Review\n\n{line}\n")
        assert flagged and prreviews.scope_form(text) == ("flagged", "physics."), line
    # A statement runs on to a blank line, a list item, a heading or another statement.
    report = ("Research link: none found\nScope: POSSIBLY OUT OF SCOPE — the headline\ntargets are physics.\n"
              "Source independence: 3 passages compared with 1 source, none shared\n")
    assert prreviews.scope_statement(report) == (True, "POSSIBLY OUT OF SCOPE — the headline targets are physics.")
    assert prreviews.provenance_lines(report) == [
        "**Source independence:** 3 passages compared with 1 source, none shared", "**Research link:** none found",
        "**Scope:** POSSIBLY OUT OF SCOPE — the headline targets are physics."]


def test_a_fenced_absent_empty_or_malformed_line_and_a_bullet_for_the_humans():
    assert prreviews.scope_statement("# Review\n\n```\n" + FLAGGED + "\n```\n") is None         # in a fence
    assert prreviews.scope_statement("# Review\n\n## Verified sound\n\n- 3 locators\n") is None  # absent
    assert prreviews.scope_statement("# Review\n\nScope:\n\n## Verified sound\n") is None        # nothing stated
    assert prreviews.scope_statement("# Review\n\nScope: fine\n") == (False, "fine")
    assert prreviews.scope_form("fine") is None and prreviews.scope_form("mainstream mathematics") is None
    assert prreviews.scope_statement("Scope: POSSIBLY OUT OF SCOPE\n") == (True, "POSSIBLY OUT OF SCOPE")
    assert prreviews.scope_form("POSSIBLY OUT OF SCOPE") is None                                 # no reason given
    # A bullet of the section for the human reviewers is that section's, not the statement.
    humans = "## For the human reviewers\n\n- Scope: the headline of 3.1 rests on one example of a 2026 article.\n"
    assert prreviews.scope_statement(humans) is None
    assert prreviews.scope_statement(f"{MAINSTREAM}\n\n{humans}") == (False, MAINSTREAM.split(": ", 1)[1])


# --- the comment -------------------------------------------------------------------------------------------

def pr_comment(report: str, label: str = "", others: int = 0, **marker) -> str:
    return prreviews.render_pr_review(prreviews.pr_review_head("codex", "gpt-x", H1), "accepted", report,
                                      {"job": "PRREVIEW-Foo~1", "head": H1, **marker}, H1, roadmap="Foo",
                                      others=others, folder="TauCetiRoadmap/Foo", scope_label=label)


def test_a_flagged_review_opens_with_the_warning_directly_under_its_verdict():
    body = pr_comment(report_with(FLAGGED), SCOPE_LABEL)
    lines = body.split("\n")
    assert lines[2:9] == ["Verdict: APPROVE (roadmap `Foo`)", "", "> [!WARNING]",
                          f"> **Possibly out of scope.** {SHOWN}", ">",
                          f"> {NOTE} The label `{SCOPE_LABEL}` marks the pull request until then.", ""]
    assert lines[9] == f"Reviewed head: {H1}"
    assert prreviews.prreview_marker(body) == {"job": "PRREVIEW-Foo~1", "head": H1, "scope": "flagged"}
    assert "It leaves the scope of the roadmap for a maintainer to decide." in body      # a summary composed for it
    # Without the setting, no label sentence; with another folder, under the sentence that says so.
    plain = pr_comment(report_with(FLAGGED))
    assert f"> {NOTE}\n\nReviewed head:" in plain and "marks the pull request" not in plain
    two = pr_comment(report_with(FLAGGED), others=1).split("\n")
    assert two[3].startswith(prreviews.PR_COVERS_LEAD) and two[4:6] == ["", "> [!WARNING]"]
    # The posted layout reads the warning back: a rebuild keeps it, and losing it changes what is read.
    p = prreviews.read_posted(body)
    assert p.scope.startswith("> [!WARNING]") and prreviews.render_posted(p) == body
    assert prreviews.reformat_posted(body, "0" * 12) == body
    assert prreviews.posted_identity(body) != prreviews.posted_identity(body.replace(p.scope + "\n\n", ""))
    # An acceptance with the warning is still an acceptance to every reader of the timeline.
    markers = config.Config().replies.review_markers
    assert replies.APPROVE_VERDICT.search(body)
    assert not replies.is_review(replies.Event("2026-12-01T10:00:00Z", "reviewer", body), {"carol"}, markers,
                                 owner="carol")


def test_a_mainstream_line_stays_in_the_report_of_a_pull_request_review_and_carries_no_marker_key():
    body = pr_comment(report_with(MAINSTREAM), SCOPE_LABEL)
    assert "[!WARNING]" not in body and "Scope:" not in body and "mainstream mathematics" not in body
    assert "scope" not in prreviews.prreview_marker(body)


def test_a_board_comment_shows_the_warning_or_the_line_beside_the_other_provenance_lines():
    marker = {"job": "REV-PKG-Foo", "worker": "w1", "agent": "claude", "model": "m", "head": "abcdef0"}
    sources = "Source independence: 9 passages compared with 4 sources, none shared"
    research = "Research link: Layer 3 is the input of a lifting theorem of (Authors, 2001); README motivation."
    report = (f"# Review of Foo\n**Verdict:** accepted\n\n## Verified sound\n\n{ADVERSARIAL}\n{sources}\n\n"
              f"{research}\n\n" "{scope}\n\n## For the human reviewers\n\n- none\n")
    plain = prreviews.render("Review (claude) of abcdef0", "accepted", report.format(scope=MAINSTREAM), marker)
    order = [plain.index(x) for x in ("**Source independence:**", "**Research link:**", "**Scope:** mainstream")]
    assert order == sorted(order) and plain.index("**Scope:** mainstream") < plain.index("## Verified sound")
    assert "[!WARNING]" not in plain and prreviews.worker_marker(plain) == marker
    flagged = prreviews.render("Review (claude) of abcdef0", "accepted", report.format(scope=FLAGGED), marker)
    assert flagged.startswith("Review (claude) of abcdef0\n\nVerdict: accepted\n\n> [!WARNING]\n"
                              f"> **Possibly out of scope.** {SHOWN}\n>\n> {NOTE}\n\n**Source independence:**")
    assert "**Scope:**" not in flagged                       # the warning says it, under the verdict
    # Every reader of the marker takes the new key.
    parsed = prreviews.parse(flagged)
    assert parsed.verdict == "accepted" and parsed.worker == {**marker, "scope": "flagged"}
    assert lane_base.same_job_and_head(flagged, marker)
    mine = {"worker": "alice-1", "verdict": "accepted"}
    assert lane_base.written_here(pr_comment(report_with(FLAGGED), **mine), pr_comment(report_with(MAINSTREAM), **mine),
                                  "alice-1")
    assert prreviews.review_folder(pr_comment(report_with(FLAGGED))) == "Foo"


# --- the refusal ---------------------------------------------------------------------------------------------

@pytest.mark.parametrize("lane", ["review", "review-web", "redteam", "prreview"])
def test_the_reviewing_briefs_ask_for_the_line_in_its_two_forms(lane):
    text = " ".join(prompts.render(lane, {k: f"<{k}>" for k in prompts.placeholders(lane)}).split())
    for phrase in ("`Scope:`", "Scope: mainstream mathematics —", "Scope: POSSIBLY OUT OF SCOPE —",
                   "`Possibly out of scope: <the reason in at most 25 words>.`", "a missed flag costs more",
                   "is not an established preprint archive", "the test is which source carries the headline"):
        assert phrase in text, f"{lane}: {phrase}"


def test_a_round_briefed_for_the_line_owes_it_in_one_of_its_two_forms(tmp_path):
    lane, ws = lane_for(new_job("PRREVIEW-Foo~1")), SimpleNamespace(job_dir=tmp_path)
    report = "# Review of Foo\n\n**Verdict:** needs_changes\n\n## For the human reviewers\n\n- none\n"
    (tmp_path / "brief.md").write_text("Close with the line `Source independence:` and the line `Research link:` ...")
    assert lane.provenance_problems(ws, report, line=False) == []          # briefed before the line existed
    (tmp_path / "brief.md").write_text("Close with the line `Source independence:`, ... and the line `Scope:` ...")
    for line in (False, True):                                             # whatever the verdict
        owed = [p for p in lane.provenance_problems(ws, report, line=line) if "Scope" in p]
        assert len(owed) == 1 and owed[0].startswith("report: no `Scope:` line: every report states")
        assert "`Scope: mainstream mathematics — " in owed[0] and "`Scope: POSSIBLY OUT OF SCOPE — " in owed[0]
    [malformed] = lane.provenance_problems(ws, report.replace("## For", "Scope: probably fine\n\n## For"), line=False)
    assert malformed.startswith("report: the `Scope:` line is in neither of its two forms")
    for stated in (MAINSTREAM, FLAGGED):
        assert lane.provenance_problems(ws, report.replace("## For", f"{stated}\n\n## For"), line=False) == []
    # A bullet for the human reviewers is not the line.
    bullet = report.replace("- none", "- " + FLAGGED)
    assert lane.provenance_problems(ws, bullet, line=False)[0].startswith("report: no `Scope:` line")


def test_the_lane_refuses_a_review_without_the_line(review_env, monkeypatch):  # noqa: F811
    monkeypatch.setattr(lane_prreview.gitops, "git",
                        lambda cwd, *args, **kw: H1 + "\n" if args[0] == "rev-parse" else "")
    ctx = lane_ctx(review_env, gh=LabelGH())
    job = new_job("PRREVIEW-Foo~1", inputs={"pr": 905, "head": H1, "owner": "carol", "name": "Foo"})
    lane, ws = finished_ws(review_env, ctx, job, "needs_changes")
    ws.job_dir.mkdir(parents=True, exist_ok=True)
    brief = prompts.render("prreview", {k: f"<{k}>" for k in prompts.placeholders("prreview")})
    (ws.job_dir / "brief.md").write_text(brief)
    assert any(p.startswith("report: no `Scope:` line") for p in lane.check(job, ctx, ws))
    ws.report.write_text(report_with(FLAGGED, "needs_changes"))
    assert not [p for p in lane.check(job, ctx, ws) if "Scope" in p]


# --- the label ---------------------------------------------------------------------------------------------

class ScopeGH(LabelGH):
    """#905's comments and labels, and its timeline (`events`); a write of `refused` labels fails."""

    def __init__(self, labels=(), events=(), refused=()):
        super().__init__(labels=labels)
        self.events, self.refused, self.timeline_reads = list(events), set(refused), 0

    def api(self, path, paginate=False):
        if path == f"repos/{REPO}/issues/905/timeline?per_page=100":
            self.timeline_reads += 1
            return [dict(e) for e in self.events]
        return super().api(path, paginate)

    def write(self, method, path, payload=None):
        if path.endswith("/issues/905/labels") and set((payload or {}).get("labels", [])) & self.refused:
            self.writes.append((method, path, payload or {}))
            raise GHError(f"gh api -X POST {path}: HTTP 403: Resource not accessible by integration")
        return super().write(method, path, payload)


def flagged_round(env, gh, label=SCOPE_LABEL, status="accepted", line=FLAGGED, round_=1):
    ctx = lane_ctx(env, gh=gh)
    ctx.cfg.prreview.label_waits_for_checks = False
    ctx.cfg.prreview.scope_label = label
    job = new_job(f"PRREVIEW-Foo~{round_}", inputs={"pr": 905, "head": H1, "owner": "carol", "name": "Foo"})
    lane, ws = finished_ws(env, ctx, job, status)
    ws.report.write_text(report_with(line, status))
    return lane.finish(job, ctx, ws)


def scope_posts(gh):
    return [w for w in gh.writes if w[0] == "POST" and w[2].get("labels") == [SCOPE_LABEL]]


def test_a_flagged_review_puts_the_scope_label_on_through_the_writer_of_the_label(review_env):  # noqa: F811
    gh = ScopeGH(labels=["awaiting-review"])
    summary = flagged_round(review_env, gh)
    [comment] = gh.comments
    assert f"The label `{SCOPE_LABEL}` marks the pull request until then." in comment["body"]
    assert json.loads(comment["body"].rsplit("tauceti-roadmap-prreview", 1)[1].split("-->")[0])["scope"] == "flagged"
    assert scope_posts(gh) == [("POST", f"repos/{REPO}/issues/905/labels", {"labels": [SCOPE_LABEL]})]
    # (an acceptance puts no acceptance label on while the scope label is on: a maintainer decides first)
    assert gh.labels == ["awaiting-review", SCOPE_LABEL]
    assert f"labelled {SCOPE_LABEL}" in summary
    assert summary.endswith(f"not labelled ai-found-no-errors: #905 carries {SCOPE_LABEL}")
    # A later attempt finds it on (its labelled event) and writes nothing.
    gh.events = [{"event": "labeled", "label": {"name": SCOPE_LABEL}}]
    gh.writes.clear()
    assert f"{SCOPE_LABEL} kept" in flagged_round(review_env, gh) and scope_posts(gh) == []


def test_no_setting_no_flag_no_label(review_env):  # noqa: F811
    gh = ScopeGH()
    flagged_round(review_env, gh, label="")
    assert scope_posts(gh) == [] and gh.timeline_reads == 0
    [comment] = gh.comments
    assert "> **Possibly out of scope.**" in comment["body"] and "marks the pull request" not in comment["body"]
    gh = ScopeGH()
    flagged_round(review_env, gh, line=MAINSTREAM, round_=2)
    assert scope_posts(gh) == [] and gh.timeline_reads == 0 and "[!WARNING]" not in gh.comments[0]["body"]


def test_a_label_someone_took_off_is_not_put_back_and_the_worker_never_takes_it_off(review_env):  # noqa: F811
    events = [{"event": "labeled", "label": {"name": SCOPE_LABEL}},
              {"event": "unlabeled", "label": {"name": SCOPE_LABEL}, "actor": {"login": "maintainer"}}]
    gh = ScopeGH(events=events)
    summary = flagged_round(review_env, gh)
    assert scope_posts(gh) == [] and SCOPE_LABEL not in gh.labels
    assert f"not labelled {SCOPE_LABEL}: it was taken off #905 before, and a maintainer decides" in summary
    # A review that asks for changes, or one that flags nothing, leaves a label that is on where it is.
    for k, (status, line) in enumerate((("needs_changes", FLAGGED), ("needs_changes", MAINSTREAM),
                                        ("accepted", MAINSTREAM)), 2):
        gh = ScopeGH(labels=[SCOPE_LABEL, "ai-found-no-errors"], events=events[:1])
        flagged_round(review_env, gh, status=status, line=line, round_=k)
        assert SCOPE_LABEL in gh.labels and not [w for w in gh.writes if w[0] == "DELETE" and SCOPE_LABEL in w[1]]


def test_a_label_not_written_does_not_fail_the_review(review_env):  # noqa: F811
    gh = ScopeGH(refused=[SCOPE_LABEL])
    summary = flagged_round(review_env, gh)
    assert f"{SCOPE_LABEL} not written (gh api -X POST repos/{REPO}/issues/905/labels: HTTP 403" in summary
    assert len(gh.comments) == 1 and gh.labels == ["ai-found-no-errors"]


# --- the approval label ---------------------------------------------------------------------------------------

def test_a_pull_request_flagged_as_possibly_out_of_scope_does_not_get_the_approval_label(tmp_path, monkeypatch):
    def new(name):
        return {f"TauCetiRoadmap/{name}/README.md": f"# Roadmap: {name}\n"}
    cfg, _index = build(tmp_path, monkeypatch, [MAIN], [(n, "alice", 0, new(f"Example{n}")) for n in (95, 96, 97, 98)])
    gh, accept = build.gh, cfg.prreview.label
    cfg.prreview.scope_label = SCOPE_LABEL
    cfg.prreview.handed_over_prs = [97]
    for pr in gh.listed:
        pr["labels"]["nodes"] = [{"name": x} for x in {95: [accept, READY, SCOPE_LABEL], 96: [accept, SCOPE_LABEL],
                                                       97: [SCOPE_LABEL], 98: [accept]}[pr["number"]]]
    monkeypatch.setattr(deplabels, "PAUSE", 0)
    out = deplabels.run(SimpleNamespace(cfg=cfg, gh=gh), DEPS, READY)
    assert named_writes(gh, READY) == [("DELETE", 95), ("POST", 98)]          # handed over or not
    assert f"#95: {READY} removed (it carries {SCOPE_LABEL})" in out
    assert not [x for x in gh.writes if SCOPE_LABEL in x[1] or x[2].get("labels") == [SCOPE_LABEL]]
    # With no scope label set, the label on a pull request is just a label.
    gh.writes.clear()
    cfg.prreview.scope_label = ""
    deplabels.run(SimpleNamespace(cfg=cfg, gh=gh), DEPS, READY)
    assert named_writes(gh, READY) == [("POST", 96), ("POST", 97), ("POST", 98)]
