"""Two ways the author's side answers a review without the worker's reply forms.

A speaker prefix: an answerer speaking for the author whose comment opens with `<name> says:` (`:robot: Claude
says:`, a prefix that only names who speaks) is judged by the text after it, on the same line or after blank lines
(`replies.judged_text`). An author's agent opened every answer so; `:robot:` is a review marker, and eight pull
requests sat awaiting the author's answer to the author's own replies.

A reply that addresses a reviewer: a reply of the author's side without a record and in no reply form that names a
login as `@login` acknowledges that login's older reviews and comments, even once a recorded reply exists
(`replies.acknowledged`). A contributor's comment and change request, answered in one such comment after a gate
round's recorded reply, kept a pull request awaiting its author with the reviewer to move."""

import pytest

from tauceti_roadmap_worker import replies

from .test_attributed_replies import MEMBER, OUTSIDER, POOL, SAID, event, last, pending, reply, review
from .test_errors_reviews import (
    APPROVAL,
    AUTHOR,
    HOUSE,
    LABEL,
    LISTING,
    MARKERS,
    PR,
    REVIEWER,
    comment,
    events,
    inline,
    live,  # noqa: F401 (fixture)
)
from .test_errors_reviews import review as submitted
from .test_prreview import H1

PREFIX = ":robot: Claude says:"
# The openings an author's agent used (shortened; hashes and quotations invented).
OPENINGS = [
    PREFIX + "\n\n**F01.** Fixed in 0a1b2c3. Rechecked independently: the sign in (3) was reversed, as the comment said.",
    PREFIX + ' N01 applied in 4d5e6f708: §5.2 now reads "for every prime p".',
    PREFIX + " all findings addressed in 1a2b3c4d.\n\n- **F01** Fixed. The sign in (3) is corrected.",
    PREFIX + ' correction to my reply on N01: the README\'s "import individual modules" refers to the library.',
    PREFIX + f" @{REVIEWER}, all three findings are fixed in 5e6f7a8. I checked each one against the source.",
]


def unanswered(evts, ours=POOL):
    return [e.ref for e in replies.unanswered(evts, set(ours), MARKERS, HOUSE, owner=AUTHOR)]


def label(evts, ours=POOL):
    return replies.wanted_label(evts, set(ours), H1, markers=MARKERS, housekeeping=HOUSE, approvers=[], owner=AUTHOR)[0]


# --- the speaker prefix -------------------------------------------------------------------------------------

@pytest.mark.parametrize("body", OPENINGS)
def test_each_opening_of_the_authors_agent_is_a_reply(body):
    answer = event(body)
    assert replies.opening_attribution(body) == PREFIX
    assert replies.judged_text(answer, POOL, AUTHOR) == body[len(PREFIX):].lstrip(" \n")
    assert not review(answer) and reply(answer)
    for ours in (POOL, {AUTHOR}):          # in the pool and out of it
        assert pending([SAID, answer], ours) == [] and unanswered([SAID, answer], ours) == []
        assert label([SAID, answer], ours) == "awaiting-review"
    assert last([SAID, answer]) == (SAID.t, answer.t)


@pytest.mark.parametrize("body, prefix, rest", [
    ("**Claude says:** Fixed in 0a1b2c3.", "**Claude says:**", "Fixed in 0a1b2c3."),
    ("*Claude Code* says: Fixed.", "*Claude Code* says:", "Fixed."),
    ("🤖 _Codex says_: Fixed.", "🤖 _Codex says_:", "Fixed."),
    ("Claude (Opus 5.5) says:\r\n\r\nFixed.", "Claude (Opus 5.5) says:", "Fixed."),
    ("  :robot: CLAUDE SAYS:   Fixed.", ":robot: CLAUDE SAYS:", "Fixed."),
    (PREFIX, PREFIX, ""), (PREFIX + "\n\n", PREFIX, ""), ("**🤖 Claude says:**", "**🤖 Claude says:**", "")])
def test_a_prefix_is_read_after_emoji_shortcodes_and_emphasis_and_the_text_after_it_is_judged(body, prefix, rest):
    assert replies.opening_attribution(body) == prefix
    assert replies.judged_text(event(body), POOL, AUTHOR) == rest


def test_a_comment_that_is_only_the_prefix_is_a_reply_as_one_that_is_only_an_attribution_line_is():
    for body in (PREFIX, "*🤖 Written by Claude*"):
        alone = event(body)
        assert replies.judged_text(alone, POOL, AUTHOR) == ""
        assert not review(alone) and reply(alone) and pending([SAID, alone]) == []


@pytest.mark.parametrize("body", [
    ":robot: Claude's review says: 3.4 is false for p = 2.",                  # names a review (`NAMES_REVIEW`)
    ":robot: Claude, writing for the author of this pull request, says: the sign in (3) is reversed.",  # too long
    ":robot: Claude says the sign in (3) is reversed.",                         # no colon
    ":robot: Reversed sign; Claude says: fixed, the sign in (3) was reversed.",   # a sentence before the name
    "🤖 AI-assisted note. Claude says: the sign in (3) is reversed."])
def test_a_prefix_naming_a_review_a_long_name_or_says_without_a_colon_is_none(body):
    own = event(body)
    assert replies.opening_attribution(body) == "" and replies.judged_text(own, POOL, AUTHOR) == body
    assert review(own) and not reply(own)                    # judged whole: the marker makes it a review
    assert pending([own]) == [("comment-902", "its words state an error")]


def test_the_prefix_in_the_middle_of_a_comment_is_none():
    body = "Corrected in 0a1b2c3.\n\n" + PREFIX + " the rest follows."
    own = event(body)
    assert replies.opening_attribution(body) == "" and replies.judged_text(own, POOL, AUTHOR) == body
    assert review(own) and not reply(own)                    # `:robot:` within its first 60 characters


def test_a_review_marker_after_the_prefix_still_makes_it_a_review():
    for body in (PREFIX + " 🤖 AI-assisted review of 0a1b2c3: 3.4 is false for p = 2.",
                 PREFIX + "\n\nDeep re-review of `0a1b2c3`: 3.4 is false for p = 2."):
        own = event(body)
        assert review(own) and not reply(own)
        assert pending([own]) == [("comment-902", "its words state an error")] and last([own]) == (own.t, "")


def test_a_review_tool_named_as_the_speaker_is_that_tool_reviewing():
    """`ChatGPT says:` relays a review: the speaker is one of the configured review markers, so the comment is judged
    whole, as it was before the prefix was read. The emoji that open a prefix are not its speaker."""
    for body in ("🤖 ChatGPT says: 3.4 is false for p = 2.", "Astra says:\n\n3.4 is false for p = 2.",
                 ":robot: **GPT-6 says:** 3.4 is false for p = 2."):
        own = event(body)
        assert replies.opening_attribution(body) != "" and replies.judged_text(own, POOL, AUTHOR, MARKERS) == body
        assert review(own) and not reply(own)
    own = event("🤖 Claude says: 3.4 holds for p = 2, see the new Check.")       # no review tool: the author's reply
    assert replies.judged_text(own, POOL, AUTHOR, MARKERS) == "3.4 holds for p = 2, see the new Check."
    assert not review(own) and reply(own)


def test_another_pool_members_or_an_outsiders_comment_under_the_prefix_is_judged_whole():
    """A pool member's comment in their own words is their review of the pull request, prefix or not; in reply
    form it speaks for the author and is judged by the text after the prefix."""
    for user in (MEMBER, OUTSIDER):
        theirs = event(OPENINGS[0], user=user)
        assert replies.judged_text(theirs, POOL, AUTHOR) == theirs.body
        assert review(theirs) and not reply(theirs)
        assert unanswered([SAID, theirs]) == ["comment-901", "comment-902"] and label([SAID, theirs]) == "awaiting-author"
    for_them = event(PREFIX + "\n\nFixed in `0a1b2c3` (reply to the review):\n\n- **F01** (applied) — the sign in (3) "
                     "is corrected.\n", user=MEMBER)
    assert not review(for_them) and reply(for_them) and unanswered([SAID, for_them]) == []


# --- a reply that addresses a reviewer ------------------------------------------------------------------------

AI_REVIEW = f"🤖 AI review (claude, fable) of {H1}\n\nVerdict: CHANGES NEEDED\n\n1. **F01** (P1) The sign in (3) is wrong."
RECORDED = ("Fixed in `1111111` (reply to the review):\n\n- **F01** (applied) — the sign is corrected.\n\n"
            + replies.answered_marker("GATE-Foo~1", {"comment-700": replies.text_version(AI_REVIEW)}))
COMPARED = "🤖 AI-assisted source comparison prepared with a model. " + LISTING
CHANGES = submitted(71, "2026-12-05T10:00:00Z", "See my earlier comment.", state="CHANGES_REQUESTED")
THREAD = inline(501, 71, "2026-12-05T10:00:00Z", "Counterexample: p = 2, the quotient is not a field.")
ADDRESSED = PREFIX + f" @{REVIEWER}, all three findings are fixed in 5e6f7a8. I checked each one against the source."


def case(answer=ADDRESSED, recorded=True, user=REVIEWER, extra=(), threads=(THREAD,), changes=CHANGES):
    """A contributor's comment and change request (with an inline comment) after a gate round's recorded reply to
    the board's AI review, then the author's answer at 11:00."""
    said = [comment(700, "2026-12-05T07:00:00Z", AI_REVIEW, user=MEMBER),
            *([comment(800, "2026-12-05T08:00:00Z", RECORDED)] if recorded else []),
            comment(901, "2026-12-05T09:00:00Z", COMPARED, user=user)]
    return events([dict(changes, user={"login": user})], [*said, comment(904, "2026-12-05T11:00:00Z", answer), *extra],
                  [dict(t, user={"login": user}) for t in threads])


def test_a_reply_that_addresses_a_reviewer_acknowledges_their_older_review_comment_and_inline_comment():
    unaddressed = case(answer="All three findings are fixed in 5e6f7a8.")
    assert unanswered(unaddressed) == ["comment-901", "review-71", "inline-501"]          # as before
    assert pending(unaddressed) == [("comment-901", "its words state an error"), ("review-71", "changes requested"),
                                    ("inline-501", "an inline comment its thread has not answered")]
    timeline = case()
    assert not review(timeline[-1]) and reply(timeline[-1])
    assert unanswered(timeline) == [] and label(timeline) == "awaiting-review"
    # the paths that withhold the acceptance label and file gate rounds read the same answers
    assert replies.open_feedback(timeline, POOL, MARKERS, HOUSE, owner=AUTHOR) == ([], [])
    assert pending(timeline) == []
    # in the author's own words too, without the prefix
    assert unanswered(case(answer=f"@{REVIEWER}: fixed in 5e6f7a8, see the new §2.")) == []


def test_it_acknowledges_nothing_of_anyone_else_nor_anything_newer():
    third = comment(903, "2026-12-05T10:30:00Z", LISTING, user=OUTSIDER)
    newer = comment(905, "2026-12-05T12:00:00Z", "The new §2 still misses p = 2.", user=REVIEWER)
    assert unanswered(case(extra=[third, newer])) == ["comment-903", "comment-905"]
    assert label(case(extra=[third])) == "awaiting-author"
    # an edit after the reply leaves its time as it was: time alone decides, as for a reply without a record
    edited = case()
    edited[next(k for k, e in enumerate(edited) if e.ref == "review-71")] = replies.Event(
        CHANGES["submitted_at"], REVIEWER, "See my earlier comment. Also 5.1 is false.", commit=H1, review_id=71,
        ref="review-71", version=replies.text_version("edited"), changes_requested=True)
    assert unanswered(edited) == []


def test_a_mention_never_acknowledges_one_of_the_boards_own_ai_reviews():
    """The board posts its AI reviews under a pool member's login. A reply that addresses that login answers the
    member's own comments; the board's review waits for a record, a reply in reply form or the review after it."""
    again = comment(902, "2026-12-05T09:30:00Z", AI_REVIEW.replace("F01", "F02"), user=MEMBER)    # after the record
    own = comment(903, "2026-12-05T09:40:00Z", "3.4 also needs p odd; restrict it before this merges.", user=MEMBER)
    answer = f"@{MEMBER}, F02 is fixed in 5e6f7a8 and 3.4 assumes p odd. @{REVIEWER}, yours are fixed too."
    assert unanswered(case(answer=answer, extra=[again, own])) == ["comment-902"]
    assert label(case(answer=answer, extra=[again, own])) == "awaiting-author"
    assert unanswered(case(answer=f"@{REVIEWER}, yours are fixed.", extra=[own])) == ["comment-903"]


@pytest.mark.parametrize("answer, acknowledges", [
    (f"@{REVIEWER.upper()}, fixed in 5e6f7a8.", True),                     # logins compare in any case
    (f"Thanks @{REVIEWER}. Fixed in 5e6f7a8.", True),                      # punctuation after it
    (f"(@{REVIEWER}) fixed in 5e6f7a8.", True),
    (f"`@{REVIEWER}` fixed in 5e6f7a8.", False),                           # a code span
    (f"> @{REVIEWER} wrote that 3.4 is false.\n\nFixed in 5e6f7a8.", False),   # a quoted line
    (f"```\n@{REVIEWER}\n```\nFixed in 5e6f7a8.", False),                  # a fenced block
    (f"<!-- @{REVIEWER} -->Fixed in 5e6f7a8.", False),                      # an HTML comment
    (f"Write to {REVIEWER}@example.org. Fixed in 5e6f7a8.", False),         # an e-mail address
    (f"x@{REVIEWER} fixed in 5e6f7a8.", False),                             # `@` inside a word
    (f"@{REVIEWER}_x fixed in 5e6f7a8.", False),                            # no login
    (f"@{OUTSIDER}, fixed in 5e6f7a8.", False)])                            # someone else
def test_only_an_at_login_in_the_replys_prose_addresses_it(answer, acknowledges):
    assert (unanswered(case(answer=answer)) == []) is acknowledges


def test_an_app_account_is_addressed_with_or_without_its_bot_suffix():
    app = f"{REVIEWER}[bot]"
    for answer in (f"@{REVIEWER}[bot], fixed in 5e6f7a8.", f"@{REVIEWER}: fixed in 5e6f7a8."):
        assert unanswered(case(answer=answer, user=app)) == []
    assert replies.addressed(f"@{REVIEWER}[bot]: done") == {REVIEWER} == {replies.login_key(app)}


def test_without_a_recorded_reply_before_it_the_reply_acknowledges_everything_older_as_before():
    third = comment(903, "2026-12-05T10:30:00Z", LISTING, user=OUTSIDER)
    assert unanswered(case(recorded=False, extra=[third])) == []
    assert unanswered(case(recorded=False, answer="Fixed in 5e6f7a8.", extra=[third])) == []


def test_a_recorded_reply_and_a_reply_in_reply_form_acknowledge_what_they_did():
    third = comment(903, "2026-12-05T10:30:00Z", LISTING, user=OUTSIDER)
    # a record names what it answers: an `@login` in its text adds nothing
    named = RECORDED.replace("the sign is corrected", f"the sign is corrected, as @{REVIEWER} asked")
    assert unanswered(case(answer=named, extra=[third])) == ["comment-901", "review-71", "inline-501", "comment-903"]
    # a reply in reply form acknowledges everything older, whoever it addresses
    form = f"Reply to the review: @{OUTSIDER}, 3.4 assumes p odd."
    assert unanswered(case(answer=form, extra=[third])) == []


def test_an_inline_comment_that_addresses_a_reviewer_is_no_reply():
    """The author answers in a thread, as `@login`: the inline comment acknowledges nothing (the review GitHub
    wraps it in has no text), though it answers its thread (`answered_in_thread`)."""
    timeline = case(answer="", threads=(THREAD,)) + events(
        [submitted(74, "2026-12-05T11:30:00Z", user=AUTHOR)],
        threads=[inline(504, 74, "2026-12-05T11:30:00Z", f"@{REVIEWER}, fixed: 3.4 now assumes p odd.", user=AUTHOR,
                        reply_to=501)])
    timeline = [e for e in timeline if e.ref != "comment-904"]
    assert unanswered(timeline) == ["comment-901", "review-71", "inline-501"]
    assert pending(timeline) == [("comment-901", "its words state an error"), ("review-71", "changes requested"),
                                 ("inline-501", "its words state an error")]       # no longer "not answered"


# --- the labels on timelines shaped like the two incidents ------------------------------------------------------

def test_the_label_of_a_pool_authors_pull_request_answered_under_the_prefix():
    """The board's AI review, answered by the author's agent under the prefix, then a correction of that reply."""
    timeline = events(comments=[comment(700, "2026-12-05T07:00:00Z", AI_REVIEW, user=MEMBER),
                                comment(902, "2026-12-05T08:00:00Z", OPENINGS[2]),
                                comment(903, "2026-12-05T09:00:00Z", OPENINGS[3])])
    assert unanswered(timeline) == [] and label(timeline) == "awaiting-review" and pending(timeline) == []
    # the same replies read whole, as before the prefix was read: reviews of the author's own, and no reply
    marked = [replies.Event(e.t, e.user, e.body.replace(PREFIX, ":robot: Claude notes:"), ref=e.ref, version=e.version)
              for e in timeline]
    assert unanswered(marked) == ["comment-700", "comment-902", "comment-903"] and label(marked) == "awaiting-author"


def test_the_label_of_a_contributors_change_request_answered_as_at_login(live):  # noqa: F811
    """Board sync on an accepted pull request: the gate lane, the awaiting labels and the acceptance label read
    the reply that addresses the contributor alike."""
    gh, board, sync = live()
    sync.ctx.cfg.roadmap.pool = [AUTHOR, MEMBER]
    gh.comments[PR] += [comment(800, "2026-12-05T08:00:00Z", replies.answered_marker("GATE-Foo~1", {})),
                        comment(901, "2026-12-05T09:00:00Z", COMPARED, user=REVIEWER),
                        comment(904, "2026-12-05T11:00:00Z", ADDRESSED)]
    gh.reviews[PR].append(CHANGES)
    gh.inline[PR].append(THREAD)
    assert sync() == (["#905 Foo: awaiting-review"], [])
    assert gh.labels == [LABEL, "awaiting-review", APPROVAL]
    assert [j.id for j in board.jobs] == ["PRREVIEW-Foo~1"]                               # no gate round filed
    # Without the `@login` the change request waits: all three agree the other way.
    gh, board, sync = live()
    sync.ctx.cfg.roadmap.pool = [AUTHOR, MEMBER]
    gh.comments[PR] += [comment(800, "2026-12-05T08:00:00Z", replies.answered_marker("GATE-Foo~1", {})),
                        comment(904, "2026-12-05T11:00:00Z", ADDRESSED.replace(f"@{REVIEWER}", "reviewer"))]
    gh.reviews[PR].append(CHANGES)
    out, writes = sync()
    assert ("DELETE", f"/{LABEL}") in writes and gh.labels == ["awaiting-author"]
    assert f"#905: GATE-Foo~1 created for @{AUTHOR}" in out
