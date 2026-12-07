from tauceti_roadmap_worker import prreviews
from tauceti_roadmap_worker.gates import GateResult
from tauceti_roadmap_worker.replies import (REPLY_PREFIX, Event, answered_marker, build_reply, classify, guard_reply,
                                            is_maintainer_review, parse_findings, reply_is_safe, text_version,
                                            unanswered, validation_sentence, wanted_label)

MARKERS = ["ChatGPT", "GPT-", "Astra", "\U0001f916", ":robot:", "AI-assisted", "Deep re-review", "Deep review"]
HOUSE = ["Red-team repairs at", "Housekeeping at"]
US = {"author"}
HEAD = "abc1234def"


def label(events, approvers=(), head=HEAD):
    return wanted_label(events, US, head, markers=MARKERS, housekeeping=HOUSE, approvers=list(approvers),
                        ignore={"github-actions[bot]"})


# --- the label state machine ----------------------------------------------------------------------

def test_review_newer_than_reply_is_awaiting_author():
    events = [Event("2026-10-20T09:00:00Z", "author", "Fixed in `abc1234`: R01 applied."),
              Event("2026-10-20T10:00:00Z", "reviewer", "Changes needed: the hypothesis on p is missing.")]
    assert label(events) == ("awaiting-author", ["awaiting-review"])


def test_reply_newer_than_review_is_awaiting_review():
    events = [Event("2026-10-20T10:00:00Z", "reviewer", "Changes needed: Check 3 is false."),
              Event("2026-10-20T11:00:00Z", "author", "Fixed in `abc1234` (reply to the review): Check 3 replaced.")]
    assert label(events) == ("awaiting-review", ["awaiting-author"])


def test_no_events_is_awaiting_review():
    assert label([]) == ("awaiting-review", ["awaiting-author"])


def test_settled_notes_and_bots_do_not_count_as_reviews():
    events = [Event("2026-10-20T10:00:00Z", "author", "Fixed in `abc1234`."),
              Event("2026-10-20T11:00:00Z", "reviewer", "Thanks, all comments addressed; I would approve."),
              Event("2026-10-20T12:00:00Z", "github-actions[bot]", "Build report: something failed")]
    assert label(events)[0] == "awaiting-review"


def test_our_ai_review_counts_as_review_but_housekeeping_is_not_a_reply():
    events = [Event("2026-10-20T10:00:00Z", "author", "Fixed in `abc1234`."),
              Event("2026-10-20T11:00:00Z", "author", "\U0001f916 AI-assisted review: the sign in 2.3 is reversed."),
              Event("2026-10-20T12:00:00Z", "author", "Housekeeping at abc1234: rebased.")]
    assert label(events)[0] == "awaiting-author"


def test_approval_at_head_clears_both_labels():
    events = [Event("2026-10-20T10:00:00Z", "reviewer", "Changes needed."),
              Event("2026-10-20T11:00:00Z", "maintainer", "", approved=True, commit=HEAD)]
    assert label(events, approvers=["maintainer"]) == ("", ["awaiting-author", "awaiting-review"])
    # an approval of an older head does not clear them
    stale = [events[0], Event("2026-10-20T11:00:00Z", "maintainer", "", approved=True, commit="old")]
    assert label(stale, approvers=["maintainer"])[0] == "awaiting-author"


def test_unguarded_reply_naming_the_tool_is_read_as_a_review():
    reply = "ChatGPT's findings are fixed in `abc1234`."
    events = [Event("2026-10-20T10:00:00Z", "reviewer", "Changes needed."),
              Event("2026-10-20T11:00:00Z", "author", reply)]
    assert label(events)[0] == "awaiting-author"          # the bug the guard exists for
    guarded = [events[0], Event("2026-10-20T11:00:00Z", "author", guard_reply(reply, MARKERS))]
    assert label(guarded)[0] == "awaiting-review"


# --- reviews since the last reply ----------------------------------------------------------------

def test_every_review_since_the_last_reply_is_ingested():
    events = [Event("2026-10-19T10:00:00Z", "r1", "Changes needed: old."),
              Event("2026-10-19T12:00:00Z", "author", "Fixed in `0000000`."),
              Event("2026-10-20T09:00:00Z", "r1", "Changes needed: first new review."),
              Event("2026-10-20T10:00:00Z", "r2", "Request changes: second new review."),
              Event("2026-10-20T10:30:00Z", "r2", "Thanks, the other finding is addressed.")]
    got = unanswered(events, US, MARKERS, HOUSE)
    assert [e.body.split(":")[0] for e in got] == ["Changes needed", "Request changes"]
    assert classify(events, US, MARKERS, HOUSE)[1] == "2026-10-19T12:00:00Z"


# --- a maintainer's review under the owner's login ------------------------------------------------

MAINTAINER = {"author"}      # the maintainer acts as the same login as the workers (CBirkbeck)
M_REVIEW = "Maintainer review of `Suggested.lean`: H1 the hypothesis on p is missing."


def m_label(events, maintainers=MAINTAINER):
    return wanted_label(events, US, HEAD, markers=MARKERS, housekeeping=HOUSE, approvers=[],
                        ignore={"github-actions[bot]"}, maintainers=maintainers)


def test_maintainer_review_from_the_owner_login_is_awaiting_author():
    events = [Event("2026-10-22T09:00:00Z", "author", "Fixed in `abc1234` (reply to the review): R01 applied."),
              Event("2026-10-22T12:58:00Z", "author", M_REVIEW)]
    assert m_label(events) == ("awaiting-author", ["awaiting-review"])
    assert [e.body for e in unanswered(events, US, MARKERS, HOUSE, maintainers=MAINTAINER)] == [M_REVIEW]
    # Without the login configured it stays the author's own reply, as before.
    assert m_label(events, maintainers=set())[0] == "awaiting-review"


def test_the_gate_lanes_reply_from_the_same_login_is_not_a_maintainer_review():
    report = "## H01 (author) — applied\nMaintainer review asked for the hypothesis on p; it is added to `foo`.\n"
    reply = build_reply("def5678", report, "At `def5678`: gate passed.", markers=MARKERS)
    events = [Event("2026-10-22T12:58:00Z", "author", M_REVIEW), Event("2026-10-22T14:00:00Z", "author", reply)]
    assert not is_maintainer_review(events[1], MAINTAINER)
    assert m_label(events) == ("awaiting-review", ["awaiting-author"])
    assert unanswered(events, US, MARKERS, HOUSE, maintainers=MAINTAINER) == []


def test_an_owner_comment_without_the_prefix_stays_a_reply():
    events = [Event("2026-10-22T10:00:00Z", "reviewer", "Changes needed: Check 3 is false."),
              Event("2026-10-22T11:00:00Z", "author", "Answered below; see the Maintainer review of yesterday.")]
    assert m_label(events)[0] == "awaiting-review"


def test_the_maintainer_prefix_is_case_insensitive_after_emoji_and_exact_at_the_start():
    def review(body, user="author"):
        return is_maintainer_review(Event("2026-10-22T12:58:00Z", user, body), {"Author"})
    assert review("maintainer REVIEW of `Suggested.lean`")
    assert review("\U0001f50d\ufe0f  Maintainer review: two points")
    assert review(":mag: Maintainer review: two points")
    assert not review("Fixed in `abc1234`: Maintainer review points applied.")
    assert not review("> Maintainer review of `Suggested.lean`")
    assert not review("Maintainer review of `Suggested.lean`", user="someone-else")
    assert not is_maintainer_review(Event("t", "author", "anything"), {"author"}, prefix="")


# --- the reply guard -----------------------------------------------------------------------------

def test_reply_must_not_name_the_review_tool_in_its_first_40_characters():
    assert not reply_is_safe("Fixed in `abc1234` (reply to ChatGPT review): ...", MARKERS)
    assert reply_is_safe("Fixed in `abc1234` (reply to the review): the ChatGPT finding R01 ...", MARKERS)
    for unsafe in ("\U0001f916 reply", "Deep review findings are fixed", "x" * 36 + "GPT-6 later"):
        out = guard_reply(unsafe, MARKERS)
        assert reply_is_safe(out, MARKERS) and out.startswith(REPLY_PREFIX)
    assert len(REPLY_PREFIX) > 40
    safe = "Fixed in `abc1234` (reply to the review)."
    assert guard_reply(safe, MARKERS) == safe


# --- building the reply --------------------------------------------------------------------------

REPORT = """# Repairs

## R01 (P1) — applied
The hypothesis `[IsNoetherianRing A]` is added to `foo_bar`. See [the source](http://example.org). Third sentence.

## R02 (P3) — disputed
The locator is right: Thm 3.2 on p. 41 states it.
"""


def test_build_reply_has_one_bullet_per_finding_and_a_computed_validation():
    gate = GateResult("Toy", counts={"build": 0, "readme-ids-missing": 0, "depcheck": 0})
    text = build_reply("abc1234", REPORT, validation_sentence("abc1234", gate), markers=MARKERS)
    assert text.startswith("Fixed in `abc1234` (reply to the review):")
    assert "- **R01** (applied) — The hypothesis `[IsNoetherianRing A]` is added to `foo_bar`. See the source." in text
    assert "- **R02** (disputed)" in text and "every automatic check passed" in text
    bad = GateResult("Toy", counts={"build": 2, "readme-ids-missing": 1, "depcheck": 0})
    assert validation_sentence("abc1234", bad).endswith("2 automatic checks flagged something.")
    assert "readme-ids" not in validation_sentence("abc1234", bad)      # plain words, no check label


def test_parse_findings_other_styles():
    assert parse_findings("1. **R03 — applied.** Done.\n") == [("R03", "applied", "Done.")]
    assert parse_findings("- **S01 — applied differently.** Reason.\n")[0][:2] == ("S01", "applied differently")
    assert parse_findings("no findings here") == []


# --- the board's AI reviews: the latest review of each roadmap folder counts ------------------------------

def ai_review(n: int, t: str, folder: str, status: str, marker: bool = True, others: int = 2) -> Event:
    """The board's review comment `comment-<n>` of the roadmap folder `folder`, as the lane renders it, on a
    pull request with `others` more roadmap folders; `marker=False`: a comment without the marker."""
    head = f"{n:x}" * 40
    report = (f"# Review of {folder}\n\n**Verdict:** {status}\n\n"
              + ("" if status == "accepted" else "## R01 (P1) — the hypothesis on p is missing\n\nWitness: p = 2.\n\n")
              + "## Verified sound\n\n| Statement | Instances tried | Values | Result | Change |\n"
              "|---|---|---|---|---|\n"
              "| 1.1 | Z/6 | 6 = 6 | true | none |\n")
    body = prreviews.render_pr_review(prreviews.pr_review_head("claude", "fable", head), status, report,
                                      {"job": f"PRREVIEW-{folder}~{n}", "head": head, "verdict": status},
                                      head, folder=f"TauCetiRoadmap/{folder}", others=others, roadmap=folder)
    if not marker:
        body = body.split("<!-- tauceti-roadmap-prreview")[0]
    return Event(t, "reviewer", body, ref=f"comment-{n}", version=text_version(body))


def refs(events) -> list[str]:
    return [e.ref for e in unanswered(events, US, MARKERS, HOUSE, ignore={"github-actions[bot]"})]


A1 = ai_review(1, "2026-12-01T10:00:00Z", "Alpha", "needs_changes")
B1 = ai_review(2, "2026-12-01T10:10:00Z", "Beta", "needs_changes")
C1 = ai_review(3, "2026-12-01T10:20:00Z", "Gamma", "accepted")
REPLY = Event("2026-12-01T11:00:00Z", "author",
              "Fixed in `bbbbbbb` (reply to the review):\n\n- **F01** (applied) — done.")


def test_an_acceptance_of_one_folder_does_not_settle_the_reviews_of_the_others():
    """The rule "only the latest AI review can wait" holds per roadmap folder: the acceptance of a third
    folder left the two other folders' reviews that asked for changes waiting."""
    assert refs([A1, B1, C1]) == ["comment-1", "comment-2"]
    assert label([A1, B1, C1])[0] == "awaiting-author"
    # The author's reply answers every review before it.
    assert refs([A1, B1, C1, REPLY]) == [] and label([A1, B1, C1, REPLY])[0] == "awaiting-review"
    # A re-review that accepts one folder asks nothing; one that asks for changes again waits.
    a2 = ai_review(4, "2026-12-01T12:00:00Z", "Alpha", "accepted")
    assert refs([A1, B1, C1, REPLY, a2]) == [] and label([A1, B1, C1, REPLY, a2])[0] == "awaiting-review"
    b2 = ai_review(5, "2026-12-01T13:00:00Z", "Beta", "needs_changes")
    assert refs([A1, B1, C1, REPLY, a2, b2]) == ["comment-5"]
    assert label([A1, B1, C1, REPLY, a2, b2])[0] == "awaiting-author"


def test_a_later_review_of_the_same_folder_supersedes_the_earlier_one():
    a2 = ai_review(4, "2026-12-01T12:00:00Z", "Alpha", "needs_changes")
    assert refs([A1, B1, C1, a2]) == ["comment-2", "comment-4"]
    a3 = ai_review(6, "2026-12-01T14:00:00Z", "Alpha", "accepted")
    assert refs([A1, B1, C1, a2, a3]) == ["comment-2"] and label([A1, B1, C1, a2, a3])[0] == "awaiting-author"


def test_a_recorded_reply_answers_the_reviews_it_names_only():
    recorded = Event("2026-12-01T11:00:00Z", "author", "Fixed in `bbbbbbb` (reply to the review):\n\n"
                     + answered_marker("GATE-Alpha~1", {"comment-1": A1.version}))
    assert refs([A1, B1, C1, recorded]) == ["comment-2"] and label([A1, B1, C1, recorded])[0] == "awaiting-author"


def test_reviews_whose_folder_cannot_be_read_count_for_the_whole_pull_request_as_before():
    old = [ai_review(n, t, f, s, marker=False) for n, t, f, s in ((1, A1.t, "Alpha", "needs_changes"),
                                                                    (2, B1.t, "Beta", "needs_changes"),
                                                                    (3, C1.t, "Gamma", "accepted"))]
    assert refs(old) == [] and label(old)[0] == "awaiting-review"
    # One such review is of every folder: it settles, and is settled by, every other.
    assert refs([A1, B1, old[2]]) == [] and refs([old[0], B1]) == ["comment-2"]


def test_one_folder_reads_as_before():
    one = [ai_review(1, A1.t, "Alpha", "needs_changes", others=0),
           ai_review(2, B1.t, "Alpha", "accepted", others=0)]
    assert refs(one[:1]) == ["comment-1"] and refs(one) == [] and label(one)[0] == "awaiting-review"
