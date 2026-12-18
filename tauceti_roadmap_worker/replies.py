"""Reviews and replies on the content repository's pull requests (the `gate` lane), as pure functions.

Ported from the maintainer's label-sync.sh, review-batch.sh and mk-reply.py:

* `classify` sorts a pull request's timeline (reviews and issue comments) into reviews and our
  replies. A comment counts as a review when it comes from someone else, or when it is ours but
  names an AI review tool in its first 60 characters (a review we posted on a reviewer's behalf).
  One of ours that opens with an attribution line (`*🤖 Written by Claude*`) or a speaker prefix
  (`:robot: Claude says:`) is read from the text after it (`judged_text`). Approvals and "findings
  addressed" notes are not reviews that need an answer.
* `is_maintainer_review`: the maintainer may act as the same login as the workers, so a worker's
  pull request can carry the maintainer's own review under the owner's login. A review or comment
  by a configured maintainer login that opens with the maintainer-review prefix is read as another
  reviewer's comment; every other comment of the owner stays ours.
* `wanted_label` is the label state machine: an approval by a configured approver at the current
  head clears both labels; an unanswered review means `awaiting-author`; otherwise
  `awaiting-review`.
* `unanswered` returns EVERY review and comment no reply acknowledges. review-batch.sh took only
  the newest one, so a second reviewer's comments posted in between were never answered. A gate
  reply records the exact version of every review, comment and inline comment its agent read
  (`answered_marker`), and acknowledges those only: feedback that arrives or is edited while the
  agent works stays unanswered. A reply without the record (posted before it existed) acknowledges
  everything older than itself, as every reply used to; once a pull request has a recorded reply,
  later replies without one acknowledge nothing, except in reply form (everything older) or where
  they address a login as `@login` (that login's older reviews and comments: `addressed`).
* `open_feedback`: a request a gate round could not carry out is left to the operator: the reply's
  record names it under `operator`, never under `answered`. No gate round answers it again, and it keeps
  the pull request awaiting its author until the author's side speaks after the reply.
* `unanswered_errors` is the part of `unanswered` that points out errors (a review in state
  CHANGES_REQUESTED, an inline comment its thread has not answered, or words that state an error or
  ask for a correction: `states_errors`). While one stands, the AI review's acceptance label is off
  the pull request (`intake.errors_hold`), whoever wrote the review (the owner's rule of 2026-11-21).
* The project's review identities (`[roadmap] review_bot_logins`, the Apps the workers write under) are among
  the answerers of every pull request (`lanes.base.pr_answerers`) and never its author: their comments are
  read as a pool member's on another member's pull request, and never as a word of the author's side
  (`author_spoke`, `identities`).
* `guard_reply` keeps the first 40 characters of our reply free of review-tool names: otherwise
  `classify` would read our reply as a review and flip the pull request back to awaiting-author.
* `build_reply` turns a fix report into one bullet per finding. The closing validation sentence
  is computed from the actual gate result: mk-reply.py printed "0 missing identifiers and 0
  problems" unconditionally.
"""

from __future__ import annotations

import functools
import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass

from . import prreviews

CHANGES = re.compile(
    r"CHANGES NEEDED|[Cc]hanges needed|correction is needed|needed before approval|substantive (?:change|addition|correction)|"
    r"changes are needed|would not approve|[Rr]equest changes|"
    # a reviewer who moves the pull request to the author, or makes the settled state conditional on
    # repairs ("once these are addressed"), is asking for changes however the sentence ends
    r"[Mm]oving this to `?awaiting-author|switch it back to `?awaiting-review|(?:once|until|after|when) (?:these|this|they|it) (?:are|is) addressed|"
    # a referee's report that lists what it asks for under its own heading or verdict, whatever its state
    # on GitHub (2026-11-19: a COMMENTED review with "Verdict: minor changes" and seven numbered items
    # under "Requested changes" was never answered)
    r"(?m:^[#*_\s]*[Rr]equested (?:changes|corrections|revisions)[*_:.\s]*$)|"
    r"[Vv]erdict\W{0,6}(?:minor|major|some|small|substantial) (?:changes|revisions?|corrections)")
# One character of a clause, which runs to the end of its sentence: a dot inside a locator ("§2.10",
# "Lemma 2.1") or after a locator's abbreviation ("Thm. 3", "p. 12") ends no sentence.
CLAUSE = r"(?:\b(?:thm|lem|prop|cor|defn?|rem|sec|eqn?|ex|fig|ch|pp?|cf|resp|e\.g|i\.e)\.|\.(?=\w)|[^.;:!?\n])"
CONJUNCTION = r"\b(?:once|until|after|when|if|provided(?: that)?|as soon as|assuming)\b"
DONE = (r"\b(?:(?:are|is|has been|have been|gets?|being) (?:fully )?(?:addressed|resolved|fixed|repaired|done|made|applied)"
        r"|comments? (?:addressed|resolved))")
PROMISE = r"\b(?:would|will|can) approve\b"
# A settled phrase inside a condition ("the boundary is clean once item 3 is addressed", "I would approve
# when these are resolved") says what is still asked for, not that it was done: it settles nothing. The
# condition runs on through each repair coordinated with the first in its sentence ("once §2.10 is
# addressed and the comments on Lemma 3.2 are resolved"). The run of repairs is atomic: once it has taken
# all it can, it is not split again, or a long run with no promise after it backtracks exponentially.
CONDITION = (CONJUNCTION + CLAUSE + r"{0,80}?" + DONE
             + r"(?>(?:" + CLAUSE + r"{0,40}?\b(?:and|or|nor)\b" + CLAUSE + r"{0,80}?" + DONE + r")*)")
CONDITIONAL = re.compile(CONDITION, re.IGNORECASE)
# An approval promised on a condition is not an approval, whichever comes first in the sentence. When the
# promise comes first ("I would approve once …") only the promise is matched: the conjunction stays for
# `CONDITIONAL`, which removes the condition after it. When the condition comes first ("If the second
# bullet is fixed, I would approve") the clause is matched from its conjunction to the promise, through
# the whole condition however long its coordinated repairs make it.
CONDITIONAL_APPROVAL = re.compile(
    PROMISE + r"(?=" + CLAUSE + r"{0,40}?" + CONJUNCTION + r")"
    r"|" + CONJUNCTION + CLAUSE + r"{0,80}?" + PROMISE
    + r"|" + CONDITION + CLAUSE + r"{0,40}?" + PROMISE,
    re.IGNORECASE)
SETTLED = re.compile(
    r"[Nn]o further change|ready for manual approval|recommend(?:ing)? manual (?:content )?approval|accepted all|"
    r"would not request another revision|found no issues|[Nn]o remaining blocking|no blocking issue|previous findings closed|"
    r"requested changes are resolved|findings are resolved|nothing further|[Nn]o further repairs|recommend approval|"
    r"(?:I )?would approve|Verdict: APPROVE|comments resolved|found no reason|finding resolved|are resolved|finding addressed|"
    r"comments addressed|are addressed|is addressed|fully addressed|— addressed|- addressed")
APPROVE_VERDICT = re.compile(r"Verdict[^\n]{0,30}APPROVE")
# The verdict line of one of the board's AI reviews that stopped at the scope check (`prreviews.render_scope_check`):
# it asks the author for nothing, since a maintainer decides whether the roadmap belongs in the project.
SCOPE_CHECK_VERDICT = re.compile(r"Verdict[^\n]{0,30}NOT REVIEWED")
AI_REVIEW = re.compile(r"AI review \(")       # the board's pull-request review comments, after `undecorated`
# A package review whose findings were carried to the pull request (the round finished after the port):
# it read the package, not a head, so no review of a head settles it.
CARRIED_REVIEW = re.compile(r"AI review \([^)\n]*carried to the pull request\)")
# The forms a reply takes when it is written for the author by someone else (a pool member, the
# worker, the operator's scripts): a comment by another answerer in any other words is their own
# review of the pull request, not an answer on the author's behalf.
REPLY_FORM = re.compile(r"\(reply to the review|^Fixed in `|^Reply to |tauceti-roadmap-answered", re.M)
THANKS = re.compile(r"^(?:Thank you|Thanks)")
# An attribution line: a first line that only says who or what wrote the comment (`*🤖 Written by Claude
# (Opus 5.5)*`, `🤖 Written with a model.`, `_Drafted with Codex_`, `Posted for <login> by ...`), read after
# its emphasis marks, emoji and shortcodes; at most `ATTRIBUTION_MAX` characters and naming no review
# (`NAMES_REVIEW`). An attribution that closes a comment (`🤖 Generated with ...` as its last line) is none.
ATTRIBUTION = re.compile(r"(?:(?:written|drafted|generated)\s+(?:by|with)|posted\s+by|posted\s+for\s+\S.*?\s+by)\s+\S",
                         re.IGNORECASE)
ATTRIBUTION_MAX = 100
# A speaker prefix: an opening that only names who speaks, `<name> says:` (`:robot: Claude says:`, `**Codex
# says:**`), read after emoji, shortcodes and emphasis marks; the name at most `SPEAKER_WORDS` words, no sentence
# (`SENTENCE_END`: "Fixed. Claude says:" is none) and naming no review (`NAMES_REVIEW`), the colon required. The
# text it introduces follows on its line or after blank lines.
SPEAKER = re.compile(r"([^\n:]{1,80}?)[ \t*_]{1,6}says[*_]*[ \t]*:[*_]*", re.IGNORECASE)
SPEAKER_WORDS = 4
SENTENCE_END = re.compile(r"[.!?;,](?:\s|$)")
NAMES_REVIEW = re.compile(r"review|verdict", re.IGNORECASE)     # "review", "re-review", "verdict"
EMPHASIS = re.compile(r"[*_]+")
BLANK_LINES = re.compile(r"(?:[ \t\r]*\n)*")
MAINTAINER_REVIEW_PREFIX = "Maintainer review"
SHORTCODE = re.compile(r":[a-z0-9_+-]+:")
# Leading characters skipped before the prefix: emoji and other symbols, skin tones, variation
# selectors, keycaps and joiners (besides whitespace).
DECORATION = frozenset({"So", "Sk", "Mn", "Me", "Cf"})


@dataclass(frozen=True)
class Event:
    t: str          # ISO-8601 UTC timestamp; ISO strings compare chronologically
    user: str
    body: str
    approved: bool = False   # a PR review in state APPROVED
    commit: str = ""         # the head a PR review was submitted on
    review_id: int = 0       # the PR review this is (a review) or belongs to (an inline comment)
    ref: str = ""            # the record on GitHub: review-<id>, comment-<id> or inline-<id>
    version: str = ""        # `text_version` of its text as GitHub holds it
    changes_requested: bool = False   # a PR review in state CHANGES_REQUESTED
    reply_to: int = 0        # an inline comment: the inline comment of its thread it answers (in_reply_to_id)


def text_version(body: str) -> str:
    """A short digest of a review's or comment's text: a new version exactly when the text is edited
    (the REST API gives reviews no update time, and an inline comment's line moves with every push).
    An AI review the worker rebuilt in the posted layout without changing what it says
    (`reformat-reviews`) pins the version of the text it replaced (`prreviews.pinned_version`): it keeps
    that version, so a reply that answered the review still does."""
    return prreviews.pinned_version(body) or hashlib.sha256((body or "").encode("utf-8")).hexdigest()[:12]


def _markers_re(markers: list[str]) -> re.Pattern:
    return re.compile("|".join(re.escape(m) for m in markers)) if markers else re.compile(r"(?!)")


def _text_start(body: str, marks: str = "") -> int:
    """Where a comment's text starts: after any leading whitespace, emoji (characters or `:shortcode:`) and
    characters of `marks`."""
    i = 0
    while i < len(body):
        m = SHORTCODE.match(body, i)
        if m:
            i = m.end()
        elif body[i].isspace() or body[i] in marks or unicodedata.category(body[i]) in DECORATION:
            i += 1
        else:
            break
    return i


def undecorated(body: str) -> str:
    """The text after any leading whitespace and emoji (characters or `:shortcode:`)."""
    return body[_text_start(body):]


def board_review(e: Event) -> bool:
    """One of the board's own AI reviews (`AI review (...`), not a person's review or comment."""
    return bool(AI_REVIEW.match(undecorated(e.body or "")))


def is_maintainer_review(e: Event, maintainers: set[str], prefix: str = MAINTAINER_REVIEW_PREFIX) -> bool:
    """A review or comment by a maintainer login whose text opens with `prefix` (case-insensitive,
    after optional emoji and whitespace). Exact at the start: a reply that only mentions the prefix
    later on, or quotes it after other text, is not one. An empty prefix matches nothing."""
    if not prefix or e.user.lower() not in {m.lower() for m in maintainers}:
        return False
    return undecorated(e.body or "")[:len(prefix)].lower() == prefix.lower()


def speaks_for_author(e: Event, ours: set[str], owner: str = "") -> bool:
    """The event is by an answerer speaking for the author: the author (any words), or another
    answerer in reply form. Without an `owner` every answerer speaks for the author."""
    if e.user.lower() not in ours:
        return False
    if not owner or e.user.lower() == owner.lower():
        return True
    return bool(REPLY_FORM.search(e.body or ""))


def _attribution_line(body: str) -> tuple[str, str]:
    """(the comment's attribution line, the text after it with its leading blank lines skipped); ('', body)
    for a comment that does not open with one (`ATTRIBUTION`)."""
    line, _, rest = body.lstrip().partition("\n")
    line = line.strip()
    if len(line) > ATTRIBUTION_MAX or NAMES_REVIEW.search(line) or not ATTRIBUTION.match(
            undecorated(EMPHASIS.sub("", line))):
        return "", body
    return line, rest[BLANK_LINES.match(rest).end():]


def _speaker(body: str) -> tuple[str, str]:
    """(the comment's speaker prefix, the text after it: the rest of its line, else what follows the blank lines
    after it); ('', body) for a comment that does not open with one (`SPEAKER`)."""
    m = SPEAKER.match(body, _text_start(body, "*_"))
    name = EMPHASIS.sub("", m.group(1)).strip() if m else ""
    if not name or len(name.split()) > SPEAKER_WORDS or SENTENCE_END.search(name) or NAMES_REVIEW.search(name):
        return "", body
    rest = body[m.end():].lstrip(" \t")
    return body[:m.end()].strip(), rest[BLANK_LINES.match(rest).end():]


def _attribution(body: str) -> tuple[str, str]:
    """(the attribution a comment opens with, the text after it): its attribution line (`_attribution_line`), else
    its speaker prefix (`_speaker`); ('', body) for a comment that opens with neither."""
    line, rest = _attribution_line(body)
    return (line, rest) if line else _speaker(body)


def opening_attribution(body: str) -> str:
    """The attribution a comment opens with, stripped: its attribution line (`ATTRIBUTION`), or its speaker prefix
    (`SPEAKER`) without the text after it on its line; '' when it opens with neither. `judged_text` reads a comment
    of the author's side from after it."""
    return _attribution(body or "")[0]


def judged_text(e: Event, ours: set[str], owner: str = "", markers: list[str] | tuple[str, ...] = ()) -> str:
    """The text a comment is judged by where its opening is read for a review marker or for thanks (`is_review`,
    `is_reply`): for a comment of an answerer speaking for the author (`speaks_for_author`) that opens with an
    attribution (`opening_attribution`: an attribution line or a speaker prefix), the text after it, on the
    prefix's line or after the blank lines that follow ('' for a comment that is only the attribution); else the
    whole comment. A review marker in the attribution says which tool wrote the comment, not that it is a review;
    one in the text after it (`🤖 AI-assisted review`, the board's `🤖 AI review (`) still makes it one. An
    author's replies under `*🤖 Written by Claude (Opus 5.5)*` that opened with thanks were read as unanswered
    reviews once the author joined the pool, and five accepted pull requests lost the acceptance label; an author
    whose agent opens every answer with `:robot: Claude says:` left eight pull requests awaiting the author's
    answer to the author's own replies. A speaker prefix whose name is one of `markers` (`ChatGPT says:`, after
    the emoji that open it) is a review tool speaking: such a comment relays a review and is judged whole."""
    body = e.body or ""
    if not speaks_for_author(e, ours, owner):
        return body
    line, rest = _attribution_line(body)
    if line:
        return rest
    prefix, rest = _speaker(body)
    if prefix and not _markers_re(list(markers)).search(prefix[_text_start(prefix, "*_"):]):
        return rest
    return body


def is_review(e: Event, ours: set[str], markers: list[str], ignore: set[str] = frozenset(),
              maintainers: set[str] = frozenset(), maintainer_prefix: str = MAINTAINER_REVIEW_PREFIX,
              owner: str = "", housekeeping: list[str] | tuple[str, ...] = ()) -> bool:
    """Whether a review or comment asks the author for an answer (the ignore list, an answerer's housekeeping
    note and carried record aside). A comment speaking for the author (`speaks_for_author`), unless it is a
    maintainer's review, does only when a review marker stands in the first 60 characters of the text it is
    judged by (`judged_text`) and that text does not open with thanks; then, as any other, unless it approves
    or reads as settled with no request for changes. One of the board's AI reviews that stopped at the scope
    check (`SCOPE_CHECK_VERDICT`) asks for nothing: a maintainer decides, and no gate round answers it."""
    if e.user.lower() in {login.lower() for login in ignore}:
        return False
    if e.user.lower() in ours and any((e.body or "").startswith(p) for p in housekeeping):
        return False     # an answerer's housekeeping note (on another pool member's pull request too): no review
    if e.user.lower() in ours and carried_record(e.body or ""):
        return False     # an answerer's housekeeping note carrying an acceptance (small repairs): no review
    verdict = "Verdict: APPROVE " if e.approved else ""
    body = verdict + (e.body or "")
    mine = speaks_for_author(e, ours, owner) and not is_maintainer_review(e, maintainers, maintainer_prefix)
    opening = verdict + judged_text(e, ours, owner, markers)
    if mine and not (_markers_re(markers).search(opening[:60]) and not THANKS.match(opening)):
        return False
    if APPROVE_VERDICT.search(body) or (board_review(e) and SCOPE_CHECK_VERDICT.search(body)):
        return False
    return bool(CHANGES.search(body)) or not settles(body)


def settles(body: str) -> bool:
    """Whether the text says the matter is settled (`SETTLED`), conditions aside: a settled phrase that
    only appears inside a condition (`CONDITIONAL`: "once item 3 is addressed"), or that promises an
    approval on one (`CONDITIONAL_APPROVAL`: "I would approve when these are resolved"), does not count."""
    return bool(SETTLED.search(CONDITIONAL.sub(" ", CONDITIONAL_APPROVAL.sub(" ", body or ""))))


def is_reply(e: Event, ours: set[str], markers: list[str], housekeeping: list[str],
             maintainers: set[str] = frozenset(), maintainer_prefix: str = MAINTAINER_REVIEW_PREFIX,
             owner: str = "") -> bool:
    """Whether a comment is a reply of the author's side: one speaking for the author (`speaks_for_author`), not a
    maintainer's review, with no review marker in the first 40 characters of the text it is judged by
    (`judged_text`), and no housekeeping note."""
    if not speaks_for_author(e, ours, owner) or is_maintainer_review(e, maintainers, maintainer_prefix):
        return False
    if _markers_re(markers).search(judged_text(e, ours, owner, markers)[:40]):
        return False
    return not any((e.body or "").startswith(p) for p in housekeeping)


def classify(events: list[Event], ours: set[str], markers: list[str], housekeeping: list[str],
             ignore: set[str] = frozenset(), maintainers: set[str] = frozenset(),
             maintainer_prefix: str = MAINTAINER_REVIEW_PREFIX, owner: str = "") -> tuple[str, str]:
    """(time of the last review, time of our last reply); '' when there is none."""
    ours = {o.lower() for o in ours}
    ordered = sorted(events, key=lambda e: e.t)
    reviews = [e.t for e in ordered
               if is_review(e, ours, markers, ignore, maintainers, maintainer_prefix, owner, housekeeping)]
    replies = [e.t for e in ordered if is_reply(e, ours, markers, housekeeping, maintainers, maintainer_prefix, owner)]
    return (reviews[-1] if reviews else ""), (replies[-1] if replies else "")


def approved_at_head(events: list[Event], approvers: list[str], head: str) -> bool:
    """The latest review by any approver is an approval of exactly this head."""
    approvers_l = {a.lower() for a in approvers}
    theirs = sorted((e for e in events if e.user.lower() in approvers_l and e.commit), key=lambda e: e.t)
    return bool(theirs) and theirs[-1].approved and theirs[-1].commit == head


def wanted_label(events: list[Event], ours: set[str], head: str, *, markers: list[str], housekeeping: list[str],
                 approvers: list[str], ignore: set[str] = frozenset(),
                 awaiting_author: str = "awaiting-author", awaiting_review: str = "awaiting-review",
                 maintainers: set[str] = frozenset(),
                 maintainer_prefix: str = MAINTAINER_REVIEW_PREFIX, owner: str = "",
                 identities: set[str] = frozenset()) -> tuple[str, list[str]]:
    """(label to add or '', labels to remove). `owner` is the pull request's author when `ours` has
    other answerers (the pool): their comments then count as replies only in reply form. A request a
    reply left to the operator keeps the pull request awaiting its author (`open_feedback`). `identities`:
    the logins of `ours` that are review identities (`author_spoke`)."""
    if approved_at_head(events, approvers, head):
        return "", [awaiting_author, awaiting_review]
    if any(open_feedback(events, ours, markers, housekeeping, ignore, maintainers, maintainer_prefix, owner,
                         identities)):
        return awaiting_author, [awaiting_review]
    return awaiting_review, [awaiting_author]


ANSWERED_MARK = "tauceti-roadmap-answered"
ANSWERED_RE = re.compile(r"<!--\s*" + ANSWERED_MARK + r"\b(.*?)-->", re.DOTALL)


def versions(events: list[Event]) -> dict[str, str]:
    """ref -> version of the events that have a record on GitHub."""
    return {e.ref: e.version for e in events if e.ref}


def answered_marker(job: str, answered: dict[str, str], worker: str = "", head: str = "", text: bool = False,
                    operator: dict[str, str] | None = None) -> str:
    """The record a reply carries of the exact reviews and comments it answers (`versions`), and of the
    worker that wrote it and the head it answers at, when given; `text` when the answer rewrote the pull
    request's title or description; `operator`, the reviews and comments (ref -> version, never also in
    `answered`) holding a request the round left to the operator: they stay open for the pull request's
    author (`open_feedback`)."""
    data = {"job": job, "answered": answered, **({"worker": worker} if worker else {}), **({"head": head} if head else {}),
            **({"text": True} if text else {}), **({"operator": operator} if operator else {})}
    return f"<!-- {ANSWERED_MARK} {json.dumps(data, sort_keys=True)} -->"


CARRIED_MARK = "tauceti-roadmap-carried"
CARRIED_RE = re.compile(r"<!--\s*" + CARRIED_MARK + r"\b(.*?)-->", re.DOTALL)


def carried_marker(from_head: str, head: str, worker: str = "") -> str:
    """The record a reply carries when small repairs were pushed onto an accepted head without a
    re-review: `from`, the head an AI review accepted, `head`, the repaired head, and the worker."""
    data = {"from": from_head, "head": head, **({"worker": worker} if worker else {})}
    return f"<!-- {CARRIED_MARK} {json.dumps(data, sort_keys=True)} -->"


def carried_record(body: str) -> dict | None:
    """A reply's carried record (the last one): {from, head, worker}; {} for one that does not parse,
    None for a reply without one."""
    found = CARRIED_RE.findall(body or "")
    if not found:
        return None
    try:
        record = json.loads(found[-1].strip())
    except ValueError:
        return {}
    return record if isinstance(record, dict) else {}


CHORE_MARK = "tauceti-roadmap-chore-review"
CHORE_RE = re.compile(r"<!--\s*" + CHORE_MARK + r"\b(.*?)-->", re.DOTALL)


def chore_marker(head: str, status: str, reviewer: str = "") -> str:
    """The record a chore review's comment carries: `head`, the head it reviewed, `status`, its
    verdict (`accepted`, `needs_changes`, `rejected`), and the reviewer (agent and model)."""
    data = {"head": head, "status": status, **({"reviewer": reviewer} if reviewer else {})}
    return f"<!-- {CHORE_MARK} {json.dumps(data, sort_keys=True)} -->"


def chore_record(body: str) -> dict | None:
    """A comment's chore-review record (the last one): {head, status, reviewer}; {} for one that does
    not parse, None for a comment without one."""
    found = CHORE_RE.findall(body or "")
    if not found:
        return None
    try:
        record = json.loads(found[-1].strip())
    except ValueError:
        return {}
    return record if isinstance(record, dict) else {}


def answered_record(body: str) -> dict | None:
    """A reply's whole record (the last one: the worker appends it after the agent's text): {job,
    answered, worker, head}; {} for a record that does not parse, None for a reply without one."""
    found = ANSWERED_RE.findall(body or "")
    if not found:
        return None
    try:
        record = json.loads(found[-1].strip())
    except ValueError:
        return {}
    return record if isinstance(record, dict) else {}


def answered_by(body: str) -> dict[str, str] | None:
    """ref -> version from a reply's record (`answered_record`), {} for a record that does not parse,
    None for a reply without one."""
    record = answered_record(body)
    if record is None:
        return None
    answered = record.get("answered")
    return {str(k): str(v) for k, v in answered.items()} if isinstance(answered, dict) else {}


def operator_by(body: str) -> dict[str, str]:
    """ref -> version of the reviews and comments a reply's record left to the operator (its `operator`
    field); {} for a reply without one."""
    left = (answered_record(body) or {}).get("operator")
    return {str(k): str(v) for k, v in left.items()} if isinstance(left, dict) else {}


# An `@login` mention: an `@` that does not stand inside a word or an e-mail address, then a login (letters, digits
# and single hyphens); an app account's `[bot]` or punctuation after it ends it.
MENTION = re.compile(r"(?<![\w.+-])@([A-Za-z0-9](?:-?[A-Za-z0-9])*)(?:\[bot\])?(?![\w-])")


def login_key(login: str) -> str:
    """A login as a mention names it: in lower case, without an app account's `[bot]`."""
    return login.lower().removesuffix("[bot]")


def addressed(body: str) -> set[str]:
    """The logins a comment addresses (`login_key`): each `@login` (`MENTION`) in its `prose`, never one in a code
    span, a fenced block, a quoted line or an HTML comment."""
    return {login_key(m) for m in MENTION.findall(prose(body or ""))}


def acknowledged(events: list[Event], ours: set[str], markers: list[str], housekeeping: list[str],
                 maintainers: set[str] = frozenset(), maintainer_prefix: str = MAINTAINER_REVIEW_PREFIX,
                 owner: str = "",
                 identities: set[str] = frozenset()) -> tuple[set[tuple[str, str]], str, dict[str, str]]:
    """What our replies acknowledge: the (ref, version) pairs their records name; the time up to
    which the replies without a record acknowledge everything older; and, login (`login_key`) by
    login, the time up to which they acknowledge that login's reviews and comments. Once a recorded
    reply exists, an unrecorded one counts so only in reply form (a reply written by hand or by the
    operator's scripts): the author's other notes answer nothing, except that one which addresses a
    login as `@login` in its prose (`addressed`) acknowledges that login's reviews and comments,
    inline comments included, older than itself, and nothing of anyone else's nor any of the board's own
    AI reviews posted under that login (`_open`) (a contributor's
    review that the author's agent answered with `@<login>, all three findings are fixed` after a gate
    round's recorded reply kept the pull request awaiting its author). Such a reply acknowledges by
    time alone, as the other replies without a record do: a review or comment of that login posted
    after it waits; one edited after it does not. An inline comment is never a reply.

    Where the author is the only answerer besides the review identities (`identities`: an author outside the
    pool), a record under an identity's login acknowledges what it names and no more: the author's own
    replies go on acknowledging by time, as they did when a pool member's record was no reply there (such an
    author answers in their own words: `unanswered_errors`)."""
    ours = {o.lower() for o in ours}
    bots = {x.lower() for x in identities}
    alone = bool(owner) and ours - bots == {owner.lower()}
    seen: set[tuple[str, str]] = set()
    before, recorded = "", False
    to: dict[str, str] = {}
    for e in sorted(events, key=lambda e: e.t):
        if e.ref.startswith("inline-") or not is_reply(e, ours, markers, housekeeping, maintainers, maintainer_prefix,
                                                        owner):
            continue
        answered = answered_by(e.body)
        if answered is not None:
            recorded = recorded or not (alone and e.user.lower() in bots)
            seen |= set(answered.items())
        elif not recorded or REPLY_FORM.search(e.body or ""):
            before = max(before, e.t)
        else:
            for login in addressed(e.body):
                to[login] = max(to.get(login, ""), e.t)
    return seen, before, to


def feedback(events: list[Event], ours: set[str], markers: list[str], housekeeping: list[str],
             ignore: set[str] = frozenset(), maintainers: set[str] = frozenset(),
             maintainer_prefix: str = MAINTAINER_REVIEW_PREFIX, owner: str = "") -> list[Event]:
    """Every review and comment that asks the author for an answer, answered or not, oldest first: a
    review (`is_review`), and an inline comment that is one on its own terms or belongs to one."""
    ours_l = {o.lower() for o in ours}

    def review(e: Event) -> bool:
        return is_review(e, ours_l, markers, ignore, maintainers, maintainer_prefix, owner, housekeeping)
    reviewing = {e.review_id for e in events if e.ref.startswith("review-") and review(e)}
    return [e for e in sorted(events, key=lambda e: e.t)
            if review(e) or (e.ref.startswith("inline-") and e.review_id in reviewing)]


def left_to_operator(events: list[Event], ours: set[str], markers: list[str], housekeeping: list[str],
                     maintainers: set[str] = frozenset(), maintainer_prefix: str = MAINTAINER_REVIEW_PREFIX,
                     owner: str = "") -> dict[tuple[str, str], str]:
    """(ref, version) -> the time of the latest of our recorded replies (read as `acknowledged` reads
    them) that left that review or comment to the operator (`operator_by`)."""
    ours = {o.lower() for o in ours}
    out: dict[tuple[str, str], str] = {}
    for e in sorted(events, key=lambda e: e.t):
        if e.ref.startswith("inline-") or not is_reply(e, ours, markers, housekeeping, maintainers, maintainer_prefix,
                                                        owner):
            continue
        for pair in operator_by(e.body).items():
            out[pair] = e.t
    return out


def author_spoke(events: list[Event], ours: set[str], housekeeping: list[str], maintainers: set[str] = frozenset(),
                 maintainer_prefix: str = MAINTAINER_REVIEW_PREFIX, owner: str = "",
                 identities: set[str] = frozenset()) -> str:
    """The time of the last word of the author's side (`speaks_for_author`: the author in any words, an
    inline comment or a review included) on the pull request, '' when there is none. The workers' own notes
    are not a word of the author's, whatever login posts them: a reply with a record (answered, carried,
    chore review), a housekeeping note, one of the board's AI reviews, and a maintainer's review; nor is
    anything posted under a review identity (`identities`, `[roadmap] review_bot_logins`), which only the
    workers write under."""
    ours = {o.lower() for o in ours}
    bots = {x.lower() for x in identities}

    def word(e: Event) -> bool:
        body = e.body or ""
        return (e.user.lower() not in bots and speaks_for_author(e, ours, owner)
                and answered_record(body) is None and carried_record(body) is None and chore_record(body) is None
                and not any(body.startswith(p) for p in housekeeping)
                and not is_maintainer_review(e, maintainers, maintainer_prefix)
                and not AI_REVIEW.match(undecorated(body)))
    return max((e.t for e in events if word(e)), default="")


def open_feedback(events: list[Event], ours: set[str], markers: list[str], housekeeping: list[str],
                  ignore: set[str] = frozenset(), maintainers: set[str] = frozenset(),
                  maintainer_prefix: str = MAINTAINER_REVIEW_PREFIX,
                  owner: str = "", identities: set[str] = frozenset()) -> tuple[list[Event], list[Event]]:
    """(`unanswered`, left to the operator), each oldest first. A review or comment a reply left to the
    operator (`left_to_operator`) is never unanswered: no gate round answers it again. It waits for the
    pull request's author until a later word of the author's side (`author_spoke`, never one under a review
    identity of `identities`), a later record that answers it, or a later reply without a record in reply
    form; an edit makes it a new version, unanswered."""
    ours_l = {o.lower() for o in ours}
    left = left_to_operator(events, ours_l, markers, housekeeping, maintainers, maintainer_prefix, owner)
    spoke = author_spoke(events, ours_l, housekeeping, maintainers, maintainer_prefix, owner,
                         identities) if left else ""
    asked = _open(events, ours_l, markers, housekeeping, ignore, maintainers, maintainer_prefix, owner, identities)
    return ([e for e in asked if (e.ref, e.version) not in left],
            [e for e in asked if (e.ref, e.version) in left and spoke <= left[(e.ref, e.version)]])


def unanswered(events: list[Event], ours: set[str], markers: list[str], housekeeping: list[str],
               ignore: set[str] = frozenset(), maintainers: set[str] = frozenset(),
               maintainer_prefix: str = MAINTAINER_REVIEW_PREFIX, owner: str = "",
               identities: set[str] = frozenset()) -> list[Event]:
    """Every review and comment no reply acknowledges, oldest first (not only the latest), a
    maintainer's review under the owner's login included. An inline comment counts when the review
    it belongs to does, or on its own terms (`feedback`). A review edited since the record that
    acknowledged it is unanswered again, unless a reply without a record acknowledges it by time
    (`acknowledged`). One a reply left to the operator is not (`open_feedback`)."""
    return open_feedback(events, ours, markers, housekeeping, ignore, maintainers, maintainer_prefix, owner,
                         identities)[0]


def _open(events: list[Event], ours: set[str], markers: list[str], housekeeping: list[str],
          ignore: set[str] = frozenset(), maintainers: set[str] = frozenset(),
          maintainer_prefix: str = MAINTAINER_REVIEW_PREFIX, owner: str = "",
          identities: set[str] = frozenset()) -> list[Event]:
    """The reviews and comments no reply acknowledges (`unanswered` before the operator's are set apart)."""
    ours_l = {o.lower() for o in ours}
    seen, before, to = acknowledged(events, ours_l, markers, housekeeping, maintainers, maintainer_prefix, owner,
                                    identities)
    # The board's own AI reviews supersede one another, roadmap folder by roadmap folder: only the
    # latest review of each folder (whatever its verdict) can still wait for an answer; an earlier one
    # of that folder, of an older head or of a disputed head reviewed again, is settled by the review
    # that followed it (2026-11-04: five accepted pull requests sat awaiting-author over a review of a
    # head long gone). A review of one folder settles nothing of another's (2026-12-07: the acceptance
    # of one folder of three hid the two other folders' reviews that asked for changes, and the pull
    # request stayed awaiting-review). A review whose folder cannot be read is of every folder.
    # A package review carried to the pull request is another matter: a review of a head does not
    # examine its findings, so only a later carried review supersedes it (2026-11-13: a P1 carried to
    # an open pull request was dropped when a review of the head arrived twenty minutes later).
    ai = sorted((e for e in events if AI_REVIEW.match(undecorated(e.body or ""))), key=lambda e: e.t)
    carried = [e for e in ai if CARRIED_REVIEW.match(undecorated(e.body or ""))]
    of_heads = [e for e in ai if not CARRIED_REVIEW.match(undecorated(e.body or ""))]
    superseded = superseded_reviews(of_heads) | {e.ref for e in carried[:-1]}
    return [e for e in feedback(events, ours_l, markers, housekeeping, ignore, maintainers, maintainer_prefix, owner)
            if (e.ref, e.version) not in seen and e.t > before and e.ref not in superseded
            # a reply that addresses a login answers that person, never one of the board's own AI reviews posted
            # under the login: those wait for a record, a reply in reply form or the review that supersedes them
            and (e.t > to.get(login_key(e.user), "") or board_review(e))]


def superseded_reviews(reviews: list[Event]) -> set[str]:
    """The refs of the board's AI reviews of heads among `reviews` (oldest first) that a later one of the
    same roadmap folder follows (`prreviews.review_folder`). A review whose folder cannot be read (no
    marker) follows, and is followed by, every other, as when the latest review counted for the whole
    pull request."""
    folders = [prreviews.review_folder(e.body or "") for e in reviews]
    return {e.ref for k, e in enumerate(reviews)
            if any(not folders[k] or not later or later == folders[k] for later in folders[k + 1:])}


# --- reviews that point out errors (the owner's rule of 2026-11-21) ------------------------------------
#
# "If a pull request that says the AI found no error gets a new review pointing out errors, it loses the
# label until fixed, whoever wrote the review." `unanswered_errors` is that review; `intake.errors_hold`
# turns it into the label's state.

# The prose of a review: HTML comments (records, markers), fenced code blocks, code spans and quoted
# lines are someone else's words or code, not the reviewer's claims.
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_FENCE = re.compile(r"^[ \t]*(`{3,}|~{3,})[^\n]*\n.*?^[ \t]*\1[ \t]*$", re.DOTALL | re.MULTILINE)
_CODE_SPAN = re.compile(r"``.+?``|`[^`\n]+`", re.DOTALL)
_QUOTED = re.compile(r"^[ \t]*>.*$", re.MULTILINE)
# Removed before the cues are looked for: the negated forms of an error claim ("no errors", "found no
# error", "did not find any errors", "did not see anything wrong", "no issues", "without error", "nothing
# wrong", "error-free", "is not wrong", "Errors: none") and the mathematical terms that only sound like
# one ("error term", "error bound", "error estimate", "error function").
_ERROR_NOUN = r"(?:errors?|mistakes?|issues?|problems?|typos?|counterexamples?)"
NEGATED = re.compile(
    r"\bno\s+(?:[\w-]+\s+){0,2}?" + _ERROR_NOUN + r"\b"
    r"|\b(?:did|do|does|could|can|ca|have|has|had)(?:\s+not|n[’']t|not)\s+(?:[\w-]+\s+){0,2}?"
    r"(?:find|found|see|seen|spot|spotted|notice|noticed)\s+"
    r"(?:(?:[\w-]+\s+){0,4}?" + _ERROR_NOUN + r"|anything\s+(?:[\w-]+\s+)?(?:wrong|incorrect|false))\b"
    r"|\bwithout\s+(?:any\s+)?" + _ERROR_NOUN + r"\b"
    r"|\b(?:error|mistake|typo)[- ]free\b"
    r"|\bnothing\s+(?:[\w-]+\s+)?(?:wrong|incorrect|false)\b"
    r"|\b(?:is|are|was|were)(?:\s+not|n[’']t)\s+(?:[\w-]+\s+)?(?:wrong|incorrect|false)\b"
    r"|\b" + _ERROR_NOUN + r"(?:\s+found)?\s*:\s*(?:none|no)\b"
    r"|\berror[- ](?:terms?|bounds?|estimates?|functions?)\b",
    re.IGNORECASE)


def prose(text: str) -> str:
    """A review's text in the reviewer's own words: without HTML comments, fenced code blocks, code spans
    and quoted lines (`> ...`)."""
    for pattern in (_HTML_COMMENT, _FENCE, _CODE_SPAN, _QUOTED):
        text = pattern.sub(" ", text)
    return text


@functools.lru_cache(maxsize=16)
def _cues_re(cues: tuple[str, ...]) -> re.Pattern:
    phrases = [r"\s+".join(re.escape(word) for word in cue.split()) for cue in cues if cue.split()]
    if not phrases:
        return re.compile(r"(?!)")
    return re.compile(r"\b(?:" + "|".join(phrases) + r")(?:s|es|ly)?\b", re.IGNORECASE)


def states_errors(text: str, cues: list[str] | tuple[str, ...]) -> bool:
    """Whether a review's own words state an error or ask for a correction: one of `cues` (`[replies]
    error_cues`) in its `prose`, once the negated forms are removed (`NEGATED`). A cue matches as whole
    words, in any case, with any spacing inside a phrase, and with a plural or `-ly` ending (`error`
    matches `errors`, `incorrect` matches `incorrectly`). Conservative: a review that says it found no
    errors and asks a question does not match, nor one that lists gaps against its source and asks
    whether an assumption can go; a gap is not an error of the text."""
    return bool(_cues_re(tuple(cues)).search(NEGATED.sub(" ", prose(text or ""))))


def _inline_id(e: Event) -> int:
    try:
        return int(e.ref.split("-", 1)[1]) if e.ref.startswith("inline-") else 0
    except ValueError:
        return 0


def answered_in_thread(c: Event, events: list[Event], ours: set[str], owner: str = "") -> bool:
    """Whether the thread of an inline comment answers it: a later inline comment of the same thread
    (GitHub's `in_reply_to_id` leads a reply to the comment it answers) by someone who speaks for the
    author (`speaks_for_author`: the author, or another answerer in reply form)."""
    by_id = {_inline_id(e): e for e in events if _inline_id(e)}
    ours_l = {o.lower() for o in ours}

    def root(e: Event) -> int:
        seen = {_inline_id(e)}
        while e.reply_to and e.reply_to not in seen:
            seen.add(e.reply_to)
            if e.reply_to not in by_id:
                return e.reply_to
            e = by_id[e.reply_to]
        return _inline_id(e)
    thread = root(c)
    return any(e.t > c.t and root(e) == thread and speaks_for_author(e, ours_l, owner)
               for e in by_id.values())


def _pointing(candidates: list[Event], events: list[Event], ours: set[str], cues,
              owner: str) -> list[tuple[Event, str]]:
    """(event, why) for each of `candidates` (reviews and comments asking for an answer) that points out
    errors. An inline comment of an approving review belongs to the approval and counts for nothing."""
    approvals = {e.review_id for e in events if e.approved and e.ref.startswith("review-") and e.review_id}
    open_inline = {c.ref for c in candidates if c.ref.startswith("inline-")
                   and c.review_id not in approvals and not answered_in_thread(c, events, ours, owner)}
    open_reviews = {c.review_id for c in candidates if c.ref in open_inline and c.review_id}
    out = []
    for e in candidates:
        if e.ref.startswith("inline-") and e.review_id in approvals:
            continue
        why = ("changes requested" if e.changes_requested
               else "an inline comment its thread has not answered"
               if e.ref in open_inline or (e.ref.startswith("review-") and e.review_id in open_reviews)
               else "its words state an error" if states_errors(e.body, cues) else "")
        if why:
            out.append((e, why))
    return out


def unanswered_errors(events: list[Event], ours: set[str], markers: list[str], housekeeping: list[str],
                      cues: list[str] | tuple[str, ...], ignore: set[str] = frozenset(),
                      maintainers: set[str] = frozenset(), maintainer_prefix: str = MAINTAINER_REVIEW_PREFIX,
                      owner: str = "", identities: set[str] = frozenset()) -> list[tuple[Event, str]]:
    """The unanswered reviews that point out errors, oldest first, each with why: of the reviews and
    comments `unanswered` returns (with its filters: a login of the ignore list, an answerer's
    housekeeping note, a reply, an approval and the author's side never count), those that
    (a) are a pull-request review in state CHANGES_REQUESTED ("changes requested"),
    (b) are, or are a review that has, an inline comment no later comment of its thread by the author's
        side answers (`answered_in_thread`; "an inline comment its thread has not answered"), or
    (c) state an error or ask for a correction in their own words (`states_errors` with `cues`, `[replies]
        error_cues`; "its words state an error").
    An inline comment of an approving review counts for nothing. Empty when there is none: the
    predicate holds exactly when the list is not empty. Every review it returns is one `unanswered`
    returns, so on a pull request the workers manage it comes with `awaiting-author` (unless a configured
    approver approved the head, which clears both awaiting labels). A review or inline comment a reply
    acknowledges (`acknowledged`: a record, a reply by time, a reply that addresses its author as
    `@login`) is none of them, a change request and an inline thread with no answer included: otherwise
    it would hold the label with no gate round filed to answer it.

    On a pull request whose author is the only answerer (an author outside the pool), the author's own later
    comment answers a review, whatever its first words (`spoke_since`): such an author writes in their own
    form, never in the reply form the pool uses, and may open every comment with one of the review markers
    (2026-11-21: an accepted pull request was held over a self-review, posted from a second account
    seventeen days earlier, that its author had answered nine minutes later under ":robot: AI-assisted
    reply"). An inline comment still waits for an answer in its thread. A review a reply left to the
    operator (`open_feedback`) still waits, as an unanswered one does. The review identities among `ours`
    (`identities`) are the workers', not answerers of their own: an author whose other answerers are only
    those is still the only answerer."""
    ours_l = {o.lower() for o in ours}
    asked, left = open_feedback(events, ours, markers, housekeeping, ignore, maintainers, maintainer_prefix, owner,
                                identities)
    pending = sorted(asked + left, key=lambda e: e.t)
    if owner and ours_l - {x.lower() for x in identities} == {owner.lower()}:
        last = spoke_since(events, owner, maintainers, maintainer_prefix)
        # Under the author's own login only a maintainer's review asks for anything: the board's reviews of such
        # a pull request are posted by an operator, never by its author, so the author's comment that opens with
        # a review marker is a reply in the author's own form, not a review of the pull request (2026-11-21: an
        # accepted pull request lost its label over its author's ":robot: Response to the AI review ...").
        pending = [e for e in pending if e.ref.startswith("inline-")
                   or (is_maintainer_review(e, maintainers, maintainer_prefix) if e.user.lower() == owner.lower()
                       else e.t >= last)]
    return _pointing(pending, events, ours_l, cues, owner)


def spoke_since(events: list[Event], owner: str, maintainers: set[str] = frozenset(),
                maintainer_prefix: str = MAINTAINER_REVIEW_PREFIX) -> str:
    """The time of the author's last word on the pull request: the latest comment or review under the
    author's login that is not an inline comment, not one of the board's AI reviews and not a maintainer's
    review written under that login; '' when there is none."""
    return max((e.t for e in events if e.user.lower() == owner.lower() and not e.ref.startswith("inline-")
                and not AI_REVIEW.match(undecorated(e.body or ""))
                and not is_maintainer_review(e, maintainers, maintainer_prefix)), default="")


def errors_reviewed(events: list[Event], ours: set[str], markers: list[str], housekeeping: list[str],
                    cues: list[str] | tuple[str, ...], ignore: set[str] = frozenset(),
                    maintainers: set[str] = frozenset(), maintainer_prefix: str = MAINTAINER_REVIEW_PREFIX,
                    owner: str = "") -> bool:
    """Whether a review that points out errors (as `unanswered_errors` reads one) is on the pull request,
    answered or not, the board's own AI reviews aside (their verdicts take the label off and put it back).
    The worker keeps nothing between runs: this is how it tells that such a review may have taken the
    acceptance label off (`intake.sync_pr_reviews`, for `[prreview] carry_accept`)."""
    ours_l = {o.lower() for o in ours}
    asked = [e for e in feedback(events, ours_l, markers, housekeeping, ignore, maintainers, maintainer_prefix, owner)
             if not AI_REVIEW.match(undecorated(e.body or ""))]
    return bool(_pointing(asked, events, ours_l, cues, owner))


REPLY_PREFIX = "Reply to the review comments above, finding by finding:\n\n"


def reply_is_safe(text: str, markers: list[str]) -> bool:
    return not _markers_re(markers).search(text[:40])


def guard_reply(text: str, markers: list[str]) -> str:
    """The reply, with a neutral opening if a review-tool name would otherwise fall in its first
    40 characters (the prefix alone is longer than 40 characters)."""
    return text if reply_is_safe(text, markers) else REPLY_PREFIX + text


def _ids(bare: str) -> str:
    """A section heading's finding ids: one, or several joined by `,` or `and`, each possibly qualified."""
    one = prreviews.QUALIFIER + f"(?:{bare})"
    return rf"({one}(?:(?:[ \t]*,[ \t]*|[ \t]+and[ \t]+){one})*)"


_FINDING_STYLES = (
    re.compile(r"^## " + _ids(r"Finding \d+|F\d+|R\d+|S\d+|[A-Z]?\d+") + r"[^\n]*?— ([^\n]*)\n(.*?)(?=\n## |\Z)",
               re.S | re.M),
    re.compile(r"^\d+\. \*\*" + _ids(r"F\d+|R\d+|S\d+|\d+") + r" — ([^*]*?)\.\*\*\s*(.*?)(?=\n\d+\. \*\*|\n\n|\Z)",
               re.S | re.M),
    re.compile(r"^- \*\*" + _ids(r"[A-Z]\d+") + r"[^*]*?— ([^*]*?)\.\*\*\s*(.*?)(?=\n- \*\*|\n\n|\Z)", re.S | re.M),
    re.compile(r"^\*\*" + _ids(r"[A-Z]\d+") + r" — ([^*]*?)\.\*\*\s*(.*?)(?=\n\*\*|\n\n|\Z)", re.S | re.M),
)
FINDING_REF = re.compile(prreviews.QUALIFIER + r"(?:Finding \d+|[A-Z]?\d+)")


def parse_findings(report: str) -> list[tuple[str, str, str]]:
    """(finding id, disposition, explanation) from a fix report, trying the heading styles the fix
    briefs ask for: `## R01 ... — applied`, `1. **R01 — applied.**`, `- **R01 — applied.**`,
    `**R01 — applied.**`. The id is the heading's, qualified (`RT-Foo~2a/F01`) or naming several
    findings (`RT-Foo~2a/F01, RT-Foo~2b/F03`) as written: `finding_ids` splits it."""
    return [(fid, how, body) for fid, how, body, _heading in sections(report)]


def sections(report: str) -> list[tuple[str, str, str, str]]:
    """`parse_findings`, each section with its heading line as written."""
    for style in _FINDING_STYLES:
        rows = [(m.group(1), m.group(2).strip().rstrip("."), m.group(3).strip(), m.group(0).split("\n", 1)[0])
                for m in style.finditer(report)]
        if rows:
            return rows
    return []


def finding_ids(heading: str) -> list[str]:
    """The finding ids a section's heading names (`parse_findings`)."""
    return FINDING_REF.findall(heading)


def dispositions(report: str) -> list[tuple[str, str]]:
    """(finding id, disposition) for every finding a repair report's sections name; a section that
    settles several findings counts for each."""
    return [(one, how) for fid, how, _body in parse_findings(report) for one in finding_ids(fid)]


def _within(part: list[str], whole: list[str]) -> bool:
    rest = iter(whole)
    return all(p in rest for p in part)


def names(written: str, ids: list[str]) -> list[str]:
    """The ids among `ids` that a written finding id names: the same finding, the qualification of one
    within the other's (`F01` and `RT-Foo~2a/c7/F01` both name `RT-Foo~2a/F01`; `RT-Foo~2b/F01` does not)."""
    w = written.split("/")
    return [i for i in ids if (p := i.split("/"))[-1] == w[-1] and (_within(w[:-1], p[:-1]) or _within(p[:-1], w[:-1]))]


def coverage_problems(reviews: list[tuple[str, str]], report: str) -> list[str]:
    """The findings of the reviews in scope, each review given as (job id, text), that no section of the
    repair report settles: one section per finding, every finding settled (applied, applied differently,
    disputed, or not actionable with the reason). A section that settles several findings names each.
    An id settles the one finding it names, so where several reviews or comments number their findings
    alike (a red-team round's passes, a review of several comments), only the qualified id
    (`prreviews.review_findings`) does: a bare `F01` names none of them."""
    wanted = list(dict.fromkeys(fid for fid, _sev, _title, _body in prreviews.review_findings(reviews)))
    covered, ambiguous = set(), {}
    for written, _how in dispositions(report):
        named = names(written, wanted)
        if len(named) == 1:
            covered.add(named[0])
        elif named:
            ambiguous[written] = named
    missing = [fid for fid in wanted if fid not in covered]
    if not missing:
        return []
    out = [f"report: no section for the review's finding{'s' if len(missing) > 1 else ''} {', '.join(missing)}: "
           "write one section per finding, headed `## <finding id> (<severity>) — <applied | applied differently | "
           "disputed | not actionable in this package: <reason>>`"]
    return out + [f"report: `{written}` names {len(named)} findings ({', '.join(named)}): head the section with the "
                  "qualified id of each finding it settles" for written, named in ambiguous.items()
                  if set(named) & set(missing)]


NOT_ACTIONABLE = re.compile(r"^not[ -]actionable\b", re.IGNORECASE)


def not_actionable(report: str) -> dict[str, tuple[str, str]]:
    """Finding id -> (title, reason) for the findings a repair report marked `not actionable in this
    package`, with the reason after the disposition (else the first line of the section); a section
    naming several findings gives each the same entry."""
    out = {}
    for fid, how, body in parse_findings(report):
        if not NOT_ACTIONABLE.match(how.strip()):
            continue
        reason = re.sub(r"^not[ -]actionable(?: in this package)?\s*[:.—-]*\s*", "", how.strip(), flags=re.IGNORECASE)
        m = re.search(rf"^(?:##\s+|\d+\.\s+\*\*|-\s+\*\*|\*\*){re.escape(fid)}\b\**\s*(?:[(\[]P[123][)\]])?\s*(.*?)\s*—",
                      report, re.MULTILINE)
        for one in finding_ids(fid):
            out[one] = ((m.group(1).strip(" *") if m else ""), (reason or body.split("\n", 1)[0]).strip())
    return out


OUTSIDE = re.compile(r"^outside (?:this|the) folder\b", re.IGNORECASE)


def outside_where(how: str) -> str:
    """Where the change belongs, from the disposition `outside this folder: <where>` ('' when it names
    no place)."""
    return re.sub(r"^outside (?:this|the) folder\s*[:.—–-]*\s*", "", how.strip(), flags=re.IGNORECASE).strip()


# How a gate round settles a point of a review or comment (`prompts/gate.md`): `applied`, `applied differently`,
# `disputed: <reason>`, `answered: question` for a question that asked for information, `already satisfied:
# <where>` for a request the head already meets, and `operator: <what would have to be done>` for a request the
# round may not or cannot carry out (a rename of the roadmap, files outside its folder, the pull request's base
# or branch, settings, the author's decision). A plain `answered` or `disputed`, and any other wording, stand
# only in a round that answers no person's comment.
OPERATOR = re.compile(r"^operator\b", re.IGNORECASE)
QUESTION = re.compile(r"^answered\s*:\s*(?:an?\s+)?question\b", re.IGNORECASE)
SATISFIED = re.compile(r"^already satisfied\s*:\s*\S", re.IGNORECASE)
APPLIED = re.compile(r"^applied\b", re.IGNORECASE)
DISPUTED = re.compile(r"^disputed\b", re.IGNORECASE)
REASONED = re.compile(r"^disputed\s*:\s*\S", re.IGNORECASE)
# The words a disposition opens with when it settles the point: what follows them is the agent's own text
# (a place, a reason, "the operator norm", "left to right") and is never read for a hand-over.
KNOWN = re.compile(r"^(?:applied|disputed|answered|already satisfied)\b", re.IGNORECASE)
# Leaving a point to someone in other words than `operator:`. `HANDED`, in a disposition that opens with none of
# the known forms: any of these phrases. `LEFT_TO`, in the text after a form, which is otherwise the agent's own:
# only a verb of leaving with the role it is left to ("left to the operator", "deferred to the maintainers"),
# never "left to right", "left for Part II" or "the author's convention".
_HANDED = (r"(?:(?:left|leav(?:e|es|ing))\s+(?:(?:it|this|that|open)\s+)?(?:open|to|for|with)\b"
           r"|hand(?:s|ed|ing)?[\s-]*(?:it\s+|this\s+)?(?:over|off)\b"
           r"|(?:to|for|with)\s+(?:the\s+)?(?:pull request's\s+|PR's\s+)?(?:operator|author|owner|maintainers?)\b"
           r"|author(?:'s)?\s+(?:decision|call|choice)\b|defer(?:s|red|ring)?\b|escalat\w*)")
HANDED = re.compile(r"\b" + _HANDED, re.IGNORECASE)
LEFT_TO = re.compile(
    r"\b(?:left|leav(?:e|es|ing)|hand(?:s|ed|ing)?[\s-]*(?:it\s+|this\s+)?(?:over|off)|defer(?:s|red|ring)?"
    r"|escalat\w*)\b(?:\s+[\w-]+){0,3}?\s+(?:to|for|with)\s+the\s+(?:pull request's\s+|PR's\s+)?"
    r"(?:operator|author|owner|maintainers?)\b(?!'s)",
    re.IGNORECASE)
REF = re.compile(r"\b(?:review|comment|inline)-\d+\b")
LEFT_OPEN = "left open for the pull request's author"


def operator_what(how: str) -> str:
    """What would have to be done, from the disposition `operator: <what>` ('' when it says nothing, or
    does not put it after a colon)."""
    m = re.match(r"^operator\s*:\s*(.*)$", how.strip(), re.IGNORECASE)
    return m.group(1).strip().rstrip(".").strip() if m else ""


def gist(body: str) -> str:
    """A section's explanation as the reply quotes it: links as their text, on one line, two sentences."""
    body = " ".join(re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", body).split())
    return " ".join(re.split(r"(?<=[.!?])\s", body)[:2])


def operator_points(report: str, refs) -> list[tuple[str, list[str], str, str]]:
    """(section id, the refs among `refs` (the round's reviews and comments) its heading names, what would
    have to be done, why the round cannot do it) for each section of a gate report settled `operator`."""
    return [(fid, [r for r in dict.fromkeys(REF.findall(heading)) if r in refs], operator_what(how), gist(body))
            for fid, how, body, heading in sections(report) if OPERATOR.match(how.strip())]


def _names(heading: str, login: str) -> bool:
    """Whether a section's heading names `login` before its disposition (`## H02 (<login>, comment-123) — …`)."""
    return bool(re.search(rf"(?<![\w-]){re.escape(login)}(?![\w-])", heading.split("—", 1)[0], re.IGNORECASE))


# A line that reads as a section heading: after spaces and a `#`, a list marker or bold, a section id (letters
# and digits, followed by a space, bold, a bracket, a colon or a dash: not a list number such as `1.`, nor
# `2-adic`), then within the line a dash, an en dash, a hyphen or a colon
# followed by a form (`applied`, `disputed`, `answered`, `already satisfied`, `operator`) or a phrase of
# `HANDED`. A bold lead-in (`**L2 — norm bound.**`, `**0 errors — build succeeded**`) is not one.
HIDDEN = re.compile(
    r"^[ \t]*(?:#+[ \t]*|(?:[-*+]|\d+[.)])[ \t]+)?(?:\*\*)?[ \t]*"                  # spaces, `#`, a list marker, bold
    r"[A-Z]{0,3}\d+(?=[\s*(:—–]|-\s)"                                                # a section id
    r"[^\n]{0,80}?[—–:-][ \t]*(?:\*\*)?[ \t]*"                                       # a dash or a colon
    r"(?i:(?:applied|disputed|answered|already\s+satisfied|operator)\b|" + _HANDED + ")")  # a form, a phrase


def hidden_headings(report: str) -> list[str]:
    """The lines of a gate report that read as section headings (`HIDDEN`) and are none of its `## ` headings
    (`gate_sections`): each hides a point from the check and from the reply."""
    headings = {heading for _fid, _how, _body, heading in gate_sections(report)}
    return [line for line in report.splitlines() if HIDDEN.match(line) and line not in headings]


def gate_sections(report: str) -> list[tuple[str, str, str, str]]:
    """The sections of a gate report as `sections` gives them, read from `## ` headings only."""
    return [(m.group(1), m.group(2).strip().rstrip("."), m.group(3).strip(), m.group(0).split("\n", 1)[0])
            for m in _FINDING_STYLES[0].finditer(report)]


def settling_problems(report: str, refs, person: bool, moved: bool, authors: dict[str, str] | None = None) -> list[str]:
    """Why a gate round's report cannot be replied with, from what the lane knows rather than from the words
    the agent chose. No line reads as a section heading without being one of the `## ` headings
    (`hidden_headings`: it would hide a point from the check and the reply). An `operator` section says what
    would have to be done (`operator: <what>`), why the round cannot (its explanation) and, in its heading,
    which of the round's reviews and comments `refs` it comes from and that comment's author (`authors`: ref ->
    login, where known). A disposition does not leave its point to anyone in other words: opening with none of
    the known forms (`KNOWN`), with a phrase of `HANDED`; after a form, with a verb of leaving and the role it is
    left to (`LEFT_TO`). In a round that answers a person's comment, the report has `## ` sections. And in a round
    that answers a person's comment (`person`: one that is not the board's own AI review), every section:
    `applied…` only when the round's head moved (`moved`), `disputed: <reason>` with the reason on its heading
    line, and every other one a question answered (`answered: question`), a request the head already meets
    (`already satisfied: <where>`), or a request left to the operator (`operator: <what>`)."""
    authors = authors or {}
    problems, loose = [], []
    for line in hidden_headings(report)[:5]:
        problems.append(f"report: this line reads as a section heading but is not one of the report's `## ` headings: "
                        f"`{line.strip()[:120]}`. Head that section `## <id> (<login>) — <disposition>`, or, if the "
                        "line belongs to an explanation, reword it so that it does not open with a section id "
                        "followed by a dash or a colon and a disposition")
    if person and sections(report) and not gate_sections(report):
        problems.append("report: no section is headed `## H01 (<login>) — <disposition>`: in a round that answers a "
                        "person's comment every section is")
    for fid, how, body, heading in gate_sections(report):
        how = how.strip()
        if OPERATOR.match(how):
            named = [r for r in dict.fromkeys(REF.findall(heading)) if r in refs]
            if not operator_what(how):
                problems.append(f"report: {fid} leaves a point to the operator without saying what would have to be "
                                f"done: head it `## {fid} (<login>, <comment>) — operator: <what would have to be "
                                "done>`")
            if not gist(body):
                problems.append(f"report: {fid} leaves a point to the operator without saying why this round cannot "
                                "do it: say so in the section's first sentence")
            if not named:
                problems.append(f"report: {fid} leaves a point to the operator but names none of the comments this "
                                f"round answers: name the one it comes from in its heading, as `reviews.md` heads it "
                                f"({', '.join(sorted(refs)[:6]) or 'comment-<id>'})")
            for ref in named:
                if authors.get(ref) and not _names(heading, authors[ref]):
                    problems.append(f"report: {fid} names {ref}, which {authors[ref]} wrote, but not its author: head "
                                    f"it `## {fid} ({authors[ref]}, {ref}) — operator: …` with the comment the point "
                                    "comes from")
        elif not KNOWN.match(how) and HANDED.search(how):
            problems.append(f"report: {fid} leaves its point to someone in other words (`{how[:80]}`): a request this "
                            f"round cannot carry out is headed `## {fid} (<login>, <comment>) — operator: <what would "
                            "have to be done>`; a point not left to anyone is reworded with one of `applied`, `applied "
                            "differently`, `disputed: <reason>`, `answered: question`, `already satisfied: <where>`")
        elif KNOWN.match(how) and LEFT_TO.search(how):
            problems.append(f"report: {fid} leaves its point to someone after its form (`{how[:80]}`): a point left to "
                            f"the operator or the author is not settled; head it `## {fid} (<login>, <comment>) — "
                            "operator: <what would have to be done>`, or, if it is settled, reword the disposition "
                            "without leaving it to anyone")
        elif not person:
            continue
        elif APPLIED.match(how):
            if not moved:
                problems.append(f"report: {fid} says `{how[:40]}`, but this round's head did not move, so nothing was "
                                "applied: if the head already does what was asked, write `already satisfied: <where>`; "
                                "if this round cannot do it, `operator: <what would have to be done>`")
        elif DISPUTED.match(how):
            if not REASONED.match(how):
                problems.append(f"report: {fid} disputes the point without a reason on its heading line: head it "
                                f"`## {fid} (<login>) — disputed: <the reason in a few words>`, the explanation below")
        elif not (QUESTION.match(how) or SATISFIED.match(how)):
            loose.append(fid)
    if loose:
        verb = "does" if len(loose) == 1 else "do"
        problems.append(f"report: this round answers a person's comment, so every point it neither applies nor "
                        f"disputes says which it is, and {', '.join(loose)} {verb} not: `answered: question` (it asked "
                        "for information, and the section gives it), `already satisfied: <where at the head>` (the "
                        "request already holds there), or `operator: <what would have to be done>` (a request this "
                        "round cannot carry out). \"It can be done\" does not answer \"can we do it\"")
    return problems


def build_reply(head7: str, report: str, validation: str, intro: str = "reply to the review",
                markers: list[str] | None = None) -> str:
    lines = [f"Fixed in `{head7}` ({intro}):", ""]
    for fid, how, body in parse_findings(report):
        if OPERATOR.match(how.strip()):
            why = gist(body)
            why += "." if why and why[-1] not in ".!?" else ""
            lines.append(f"- **{fid}** ({LEFT_OPEN}) — Requested: {operator_what(how)}. This reply round cannot make "
                         f"that change.{' ' + why if why else ''} The request stays open for the pull request's "
                         "author.")
            continue
        lines.append(f"- **{fid}** ({how}) — {gist(body)}")
    lines += ["", validation]
    return guard_reply("\n".join(lines) + "\n", markers or [])


def validation_sentence(head7: str, gate) -> str:
    """One sentence, in plain words, stating what the worker's automatic checks found at this head."""
    c = gate.counts
    build = ("the build was not run" if "build" not in c else
             "the build succeeded with `sorry` as the only warning" if c["build"] == 0 else
             f"the build reported {c['build']} problem{'s' if c['build'] != 1 else ''}")
    ids = c.get("readme-ids-missing")
    names = ("names in code font: not checked" if ids is None else
             "every name the README gives in code font as this roadmap's own is declared in Suggested.lean" if ids == 0
             else f"{ids} name{'s' if ids != 1 else ''} the README gives in code font as this roadmap's own "
                  f"{'are' if ids != 1 else 'is'} not declared in Suggested.lean")
    dep = c.get("depcheck")
    order = ("the merge order was not checked" if dep is None else
             "every supplier comes earlier in the merge order" if dep == 0 else
             f"the merge-order check reported {dep} problem{'s' if dep != 1 else ''}")
    failing = sum(1 for v in c.values() if v)
    return (f"At `{head7}`: {build}; {names}; {order}; "
            + ("every automatic check passed." if gate.ok else
               f"{failing} automatic check{'s' if failing != 1 else ''} flagged something.") )
