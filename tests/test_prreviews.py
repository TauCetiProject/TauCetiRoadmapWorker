"""The review comment shape: parsing what a browser model or a worker posts, and rendering a
worker's report into it."""

import re

from tauceti_roadmap_worker import prreviews

REVIEW = """Review (chatgpt) of abc1234

Verdict: needs_changes

1. **F01** (P1) The comparison map is stated without its hypothesis
   Location: README.md line 40. Claim: ... Witness: ... Repair: add the hypothesis.
2. **F02** (P3) A locator names the wrong section

## Verified sound
- 15 locators of the sample.
"""


def test_a_review_comment():
    p = prreviews.parse(REVIEW)
    assert (p.kind, p.agent, p.sha, p.verdict) == ("review", "chatgpt", "abc1234", "needs_changes")
    assert p.findings == [("F01", "P1"), ("F02", "P3")] and p.blocking == 1 and p.worker == {}


def test_shapes_that_are_not_reviews():
    assert prreviews.parse("Review (chatgpt) of abc1234\n\nLooks fine to me.") is None          # no verdict
    assert prreviews.parse("Review (chatgpt) of abc1234\n\nVerdict: needs_changes\n\nfix it") is None   # no finding
    assert prreviews.parse("Great work!\n\nVerdict: accepted") is None
    assert prreviews.parse("") is None
    accepted = prreviews.parse("**Review (fable) of ABCDEF0123**\n\n**Verdict:** accepted\n")
    assert (accepted.verdict, accepted.sha, accepted.findings) == ("accepted", "abcdef0123", [])


def test_red_team_passes_and_claims():
    rt = prreviews.parse("Red team round 2 pass b (chatgpt) of 0123456\n\nVerdict: accepted\n")
    assert (rt.kind, rt.round, rt.pass_, rt.agent) == ("redteam", 2, "b", "chatgpt")
    assert prreviews.parse("reviewing").kind == "claim"
    assert prreviews.parse("Reviewing (chatgpt)").agent == "chatgpt"
    assert prreviews.parse("reviewing this now, and here is a long paragraph\nline\nline\nline") is None


def test_a_worker_report_is_rendered_into_the_shape():
    report = ("# Review of Foo (package, round 1)\n**Verdict:** needs changes\n\n"
              "## R01 (P1) — A false statement\nLocation: README.md line 3.\n\n```lean\ntheorem x : False\n```\n"
              "## R02 (P2) — An overclaim\nbody\n\n## Verified sound\n- the sample\n\n## Not verifiable\n- none\n")
    marker = {"job": "REV-PKG-Foo", "worker": "w1", "agent": "claude", "model": "fable"}
    text = prreviews.render(prreviews.review_head("claude", "abcdef0123456"), "needs_changes", report, marker)
    assert text.startswith("Review (claude) of abcdef0\n\nVerdict: needs_changes\n\n1. **F01** (P1) A false statement\n")
    assert "2. **F02** (P2) An overclaim" in text and "   theorem x : False" in text and "## Verified sound" in text
    p = prreviews.parse(text)
    assert p.findings == [("F01", "P1"), ("F02", "P2")] and p.worker == marker and p.blocking == 2
    assert prreviews.redteam_head(1, "a", "codex", "0123456789") == "Red team round 1 pass a (codex) of 0123456"


def test_a_comment_states_the_sources_and_the_research_link_under_its_verdict():
    # The report states them among its checks, far down; the humans who approve read the top of the comment.
    report = ("# Review of Foo\n**Verdict:** accepted\n\n## Verified sound\n\n- the sample\n"
              "- Gate: every check passed.\n\n"
              "Source independence: 9 passages compared with 4 sources, none shared; largest share\n"
              "`Serre`, 12 of 40 locators; contents compared with `Serre`: independent\n\n"
              "**Research link:** Layer 3 is the input of the modularity lifting of (Authors, 2001); README motivation.\n"
              "- a bullet that does not continue it\n\n"
              "```\nResearch link: inside a fence, not a statement\n```\n\n## For the human reviewers\n\n- none\n")
    sources = ("**Source independence:** 9 passages compared with 4 sources, none shared; largest share `Serre`, "
               "12 of 40 locators; contents compared with `Serre`: independent")
    assert prreviews.provenance_lines(report) == [
        sources, "**Research link:** Layer 3 is the input of the modularity lifting of (Authors, 2001); README motivation."]
    marker = {"job": "REV-PKG-Foo", "worker": "w1", "agent": "claude", "model": "m"}
    text = prreviews.render(prreviews.review_head("claude", "abcdef0123456"), "accepted", report, marker)
    assert text.startswith("Review (claude) of abcdef0\n\nVerdict: accepted\n\n**Source independence:** 9 passages")
    assert text.index("**Research link:** Layer 3") < text.index("## Verified sound")
    assert text.count("Source independence") == 2             # under the verdict, and where the report has it
    assert prreviews.provenance_lines("# Review\n\nResearch link:\n\n## Verified sound\n") == []      # nothing stated
    assert prreviews.provenance_lines("# Review of Foo\n\n- Research link: none found\n") == ["**Research link:** none found"]


# --- the verdict line of a pull-request review names its roadmap --------------------------------------

PR_HEAD = "a" * 40
PR_REPORT = ("# Review of {leaf}\n\n**Verdict:** {v}\n\n{finding}## Verified sound\n\n"
             "| Statement | Instances tried | Values | Result | Change |\n|---|---|---|---|---|\n"
             "| 1.1 | Z/6 | 6 = 6 | true | none |\n")
PR_FINDING = "## R01 (P1) — the hypothesis on p is missing\n\nLocation: README line 4. Witness: p = 2.\n\n"


def pr_comment(status: str, folder: str = "Alpha", others: int = 0, roadmap: bool = True, tags_only=()) -> str:
    """A pull-request review comment of `folder` as the lane renders it (`roadmap=False`: the form before
    the verdict line named its roadmap)."""
    leaf = folder.rsplit("/", 1)[-1]
    report = PR_REPORT.format(leaf=leaf, v=status, finding="" if status == "accepted" else PR_FINDING)
    marker = {"job": f"PRREVIEW-{leaf}~1", "head": PR_HEAD, "verdict": status}
    return prreviews.render_pr_review(prreviews.pr_review_head("claude", "fable", PR_HEAD), status, report, marker,
                                      PR_HEAD, folder=f"TauCetiRoadmap/{folder}", others=others,
                                      roadmap=folder if roadmap else "", tags_only=tags_only)


COVERS_3 = ("This review covers one of the 3 roadmaps this pull request changes; the pull request is accepted when "
            "each of them is.")


def test_the_verdict_line_names_the_roadmap():
    assert pr_comment("accepted").split("\n")[2:4] == ["Verdict: APPROVE (roadmap `Alpha`)", ""]
    assert pr_comment("needs_changes").split("\n")[2:4] == ["Verdict: CHANGES NEEDED (roadmap `Alpha`)", ""]
    nested = pr_comment("accepted", "Family/Beta").split("\n")
    assert nested[2] == "Verdict: APPROVE (roadmap `Family/Beta`)"
    assert "Roadmap folder: `TauCetiRoadmap/Family/Beta/`" in nested
    assert prreviews.pr_verdict_line("rejected", "Alpha") == "Verdict: REJECT (roadmap `Alpha`)"
    assert prreviews.pr_verdict_line("accepted") == "Verdict: APPROVE"          # no folder: the verdict alone


def test_the_sentence_on_several_roadmaps_is_there_exactly_when_the_pull_request_has_several():
    for status in ("accepted", "needs_changes"):
        one = pr_comment(status)
        assert prreviews.PR_COVERS_LEAD not in one
        several = pr_comment(status, others=2)
        assert several.split("\n")[3] == COVERS_3 and several.count(prreviews.PR_COVERS_LEAD) == 1
        p = prreviews.read_posted(several)
        assert p.covers == COVERS_3 and p.verdict == {"accepted": "accepted"}.get(status, "needs_changes")
        # Read back and rebuilt, the comment is unchanged (`reformat-reviews` leaves it as it is).
        assert prreviews.render_posted(p) == several
        assert prreviews.reformat_posted(several, "0" * 12) == several


def test_a_folder_changed_in_its_section_tags_only_is_named_and_not_counted():
    # One other folder reviewed, one changed in its section tags only: the review covers one of 2 roadmaps, and
    # says the other changed in its tags only. With no other reviewed folder only that sentence is there.
    tagged = ["TauCetiRoadmap/Gamma"]
    several = pr_comment("accepted", others=1, tags_only=tagged)
    covers = ("This review covers one of the 2 roadmaps this pull request changes; the pull request is accepted when "
              "each of them is. The pull request also changes `TauCetiRoadmap/Gamma/` in its section tags only, which "
              "needs no review.")
    assert several.split("\n")[3] == covers and "also adds or changes 1 other roadmap folder," in several
    alone = pr_comment("accepted", tags_only=[*tagged, "TauCetiRoadmap/Delta"])
    assert alone.split("\n")[3] == ("The pull request also changes `TauCetiRoadmap/Gamma/`, `TauCetiRoadmap/Delta/` in "
                                    "their section tags only, which need no review.")
    assert "other roadmap folder" not in alone
    for body in (several, alone):                   # read back and rebuilt, unchanged
        assert prreviews.render_posted(prreviews.read_posted(body)) == body


def test_every_reader_in_the_package_takes_both_forms():
    from tauceti_roadmap_worker import explorer, replies
    for roadmap in (True, False):
        approve = pr_comment("accepted", roadmap=roadmap)
        changes = pr_comment("needs_changes", roadmap=roadmap, others=2)
        a_line, c_line = approve.split("\n")[2], changes.split("\n")[2]
        assert a_line.startswith("Verdict: APPROVE") and c_line.startswith("Verdict: CHANGES NEEDED")
        assert (prreviews.read_posted(approve).verdict, prreviews.read_posted(changes).verdict) == (
            "accepted", "needs_changes")
        assert [prreviews.posted_identity(x)[4] for x in (approve, changes)] == ["accepted", "needs_changes"]
        assert replies.APPROVE_VERDICT.search(approve) and not replies.APPROVE_VERDICT.search(changes)
        assert replies.SETTLED.search(a_line) and replies.CHANGES.search(c_line) and not replies.CHANGES.search(approve)
        assert prreviews.normal_verdict(prreviews.VERDICT.search(c_line).group(1)) == "needs_changes"
        assert explorer.verdict_of(a_line) == explorer.verdict_of(c_line) == ""      # its verdicts are another shape
        markers = ["\U0001f916"]
        assert not replies.is_review(replies.Event("2026-12-01T10:00:00Z", "reviewer", approve), {"author"}, markers)
        assert replies.is_review(replies.Event("2026-12-01T10:00:00Z", "reviewer", changes), {"author"}, markers)


def test_tools_outside_the_package_read_a_verdict_that_starts_with_the_verdict_words():
    captured = (r"Verdict:?\**\s*([A-Za-z ]+)", r"Verdict[^:\n]*:\s*\**\s*([^\n*]+)", r"Verdict:\**\s*([A-Z ]+)")
    for folder in ("Alpha", "Family/Beta"):
        for status, words in (("accepted", "APPROVE"), ("needs_changes", "CHANGES NEEDED")):
            line = pr_comment(status, folder, others=2).split("\n")[2]
            for pattern in captured:
                assert re.search(pattern, line).group(1).startswith(words), (pattern, line)
            assert bool(re.search(r"Verdict[^\n]{0,30}APPROVE", line)) == (words == "APPROVE")


def test_the_folder_of_a_review_comes_from_its_marker_else_its_folder_line():
    assert prreviews.review_folder(pr_comment("accepted", "Family/Beta")) == "Beta"
    marked = pr_comment("needs_changes", "Alpha")
    assert prreviews.review_folder(marked.replace("PRREVIEW-Alpha~1", "PRREVIEW-Gamma_r3")) == "Gamma"
    assert prreviews.review_folder(marked.replace('"job": "PRREVIEW-Alpha~1", ', "")) == "Alpha"   # the folder line
    assert prreviews.review_folder(marked.split("<!-- tauceti-roadmap-prreview")[0]) == ""         # no marker
