"""Supplier additions and supplier gaps (`[roadmap] supplier_gaps`).

A roadmap C that needs a statement its supplier S (another roadmap of the repository) does not state
either declares a supplier gap (the "contract" mode: a `gap:<slug>` token where it is used, a line
`What <S> must provide (gap:<slug>): ...`) or, in the "add" mode, adds the statement to S in the same
pull request: a **supplier addition**.

**The structure of a README** (`outline`, read without section tags and outside code fences). Its
items are its headings and its bold labels (a line opening with `**` that opens a block, after a blank
line, a heading or a rule, not a line of a paragraph; or a list item opening with `**`: a bulleted
label). An item's id is the first token of its text (after an optional `§`): letters,
digits and `. : / - –`, holding a digit, ending in a digit with at most one letter and a prime after
it, at most six letters before its first digit (`1.3`, `A1.3a`, `10D`, `E5:abstract.6`, `AS-B11`,
`R07.3.20`, `7.T.10`); `0.1–0.7` is a range. An id is taken when a heading or a label opens with it,
or with a range of one numbering that covers it (`Outline.taken`); a mention elsewhere (a locator
`Theorem 3.7` on a label line) takes nothing, nor does a label inside an apparatus section (an LMFDB
label `**1.3**` in `## Worked examples`). The layers are the headings of level 2 or 3 that open
with `Layer`, `Lane`, `Part`, `Stage` or `Milestone` and an identifier (those of the smallest such
level, outside a section such as `## Worked examples`), else the level-2 headings that open with a
short label (`B4.`, `C5a:`, `M0.3:`, `1.`); a README with neither is one layer, its top level. A
layer's units, in the order they stand:

* its headings that carry an id and hold no other such heading;
* its labels that carry an id, outside a section such as `### Examples` or `### References`, and
  outside those headings unless the label goes on with the heading's numbering (`**5.7**` inside
  `### 5.5` is a unit of its own; `**5.5.1**` there is part of 5.5);
* when it has neither, its outermost headings (`### Examples` and the like aside), titled only;
* when it has none of these either, its labels at the left margin whose title names a statement of
  its own (not `**Checks.**`, `**Proof.**` and the like), titled only.

A heading that carries an id and holds such headings is a **group** of the layer (`### AL.0.3` holding
`#### AL.0.3.1`, ...): its units are those inside it. In a layer with no such group whose units are
headings of one level with ids `X.g.n` of one `X` (`### F.0.1`, `### F.0.2`, `### F.1.1`, ...), each run
of units sharing `X.g` is a **flat group**, when there are two runs or more (a heading of a run's
apparatus numbered by the run, `#### F.1 Examples` inside `### F.1.10`, is no unit). A unit runs to the
next unit, or to the next heading of its level or above (a heading); to the next unit or heading (a
label at the layer's level), or to the end of the heading's section it stands in (a label that goes on
with a heading's numbering); a bulleted label runs to the next line at the left margin; a rule (`---`
after a blank line) ends a unit too. A layer's form is that of its last unit by position; a layer with
no unit takes a heading one level below its own.

**What an addition is** (`supplier_addition`): the change to `TauCetiRoadmap/S/` is purely additive.

* `README.md`, read without its section tags (a tag added changes no line; a tag of the old README stays on
  its line: removed or moved, it is a change; a tag occurs once, so an old tag copied onto a new unit is
  one too): the old text is kept line for line and in order (deleting the added lines gives the old file
  back), except an old line inside the supplier's own lists, other than a heading, that grows at its end
  (neighbouring lines may each grow, with lines added between them, and an old line that is the exact start
  of the next may grow with it); a final newline gone or come is no change. Every other added line lies
  inside a new unit, or inside one of those lists. Every old line is read as it was (`_reading_problems`):
  outside code and raw HTML (`_hidden`, as CommonMark reads them) when it was, inside when it was; what it
  was (`_reading`: a line of a paragraph, a list item's first line, a thematic break, a table row, a heading
  or its underline), at the depth of list items it was; every old heading and bold label is read again as
  it stands, and no line becomes one; no added line of `=` or `-` signs stands under an old line, at the
  margin or past it; every `<details>` an added run of lines opens, it closes.
  - **New units.** A new unit stands at the END of an existing layer, or of a group of one: right after
    its last unit (or after its opening text when it has none), before whatever closes it (`### Examples`,
    `### Dependencies`, the next group, the next layer); only blank lines of the old text stand between
    the last unit and the new one, and the new unit ends where the old text resumes. It has the form of
    the last unit there (the heading level, a label, a bulleted label, the `§` before the id) and holds a
    deeper heading only at a level the supplier's units hold one. After a group whose units end its
    layer (`### D7.7` holding `#### D7.7.1` … `#### D7.7.6`), a heading at the group's level is a unit of
    the layer, numbered after the group (`### D7.8`; `_closing_box`), alone or after units added to the
    group in the same change. Its id continues the numbering of the last unit there in the supplier's
    style (`candidates`: the last unit's id with its last number, or its capital letter, raised to the
    first one no heading or label of the README opens with, prefix, separators and zero padding kept),
    or skips past free ids the old README mentions (`Mentions`: as a token of its own, outside code
    fences, or inside a range after a section sign, `2.9` in `§§2.8–2.10`; nothing the change adds makes
    an id mentioned); a lettered id (`2.11a`) only when the plain id after the last unit is taken. In a
    layer with no unit, of a README that numbers the units of each other layer by its identifier, the
    first id of that numbering (`first_id`: `3.1` in `Layer 3`), or no id. In a layer whose units carry
    no id it carries none, and has a title no heading or label of the README has. It has a title, a
    statement (the rest of a label line counts) and its needs line: `*Needs:*`, or the label its
    layer's units write for what they rest on (`_prerequisite_labels`: `*Prerequisites:*`, `*Source and
    prerequisites.*`, compared without case, a plural `s` or the closing punctuation); no other labelled
    line is demanded (a record line such as `*In Tau Ceti:*` or `*Lean:*` never is; its sources are the
    review's matter).
  - **The supplier's own lists** (`_list_blocks`): the sections under a heading that opens a list of its
    suppliers, its consumers, its references or its Dependencies, as the READMEs on main write them
    (`LIST_HEADS` with `LIST_TAILS`, from a census of the headings outside the layers: `## Exact supplier
    contracts`, `## Results taken from other roadmaps`, `## 3. Downstream consumers and boundaries`,
    `## References and source versions`, `## Ordering`, `#### F.1 Dependencies`, `### Not owned here`, ...),
    with their subsections whatever their headings; the paragraph a `**Dependencies:**` label opens; and the
    block of entries a label of `LIST_LABELS` opens (`**Owned elsewhere and consumed here.**`, `**Owned
    elsewhere.**`, `**Owned elsewhere and applying this roadmap.**`, `**Dependency order.**`), up to the first
    blank line before a heading or another bold label, whatever the form of their entries. A subsection
    that holds no list (`CLOSED_SUBSECTIONS`) is closed, and so is one that holds a unit of the supplier
    (`_holds_unit`: a needs line, a Checks label, a heading or label with an id of its numbering; under a
    heading that names a roadmap, `### From Gears`, only such a heading of its own), whatever its title. No
    other heading opens one (`## Scope and ownership`, `## Sources and proof requirements`). Inside one, any
    line may be added anywhere (a paragraph, a list item, a table row, a line under an old one, a heading
    below the list's own heading and not above its own subsections), and an old line may grow at its
    end. Added lines that run on from a list into a heading it does not hold, or into a label after the block a
    label opens, are lines of the list up to there, and from there on a new unit when they open one (a line
    under the last line of `#### F.1 Dependencies`, then `### F.1.11`), each part judged by its own rule.
    Nothing about an entry is checked: its form, the roadmap it names, whether a new unit needs or
    cites it, where it stands. What the entries say is the review's matter: `Addition.lines` gives the
    review each line the change adds there, each growth and each contents line, with its number.
  - A line of a contents section that comes before the first layer, one per new unit.
  - **Never**, in any text the change adds (a new unit, a line of a list, an old line's growth; a line of a
    code fence aside): a gap (`ADDED_GAP`: `gap:<slug>` in any letter case, with or without a space after
    the colon, and the words of `ADDED_GAP_WORDS` in any letter case, read over the line ends of the added
    text, after the old text of a line it grows and after the old line above an added line that opens no
    entry of its own, block quote markers and emphasis read as spaces; a blank line, a list item, a table row
    or a heading opens new text), an HTML comment, or text that extends an old entry that states a contract
    (`_contract_lines`: an entry that holds a word of `CONTRACT_WORDS`, "must provide"; its line growing, or a
    line going on directly under it). A list
    item, a table row, a heading or a paragraph after a blank line is an entry of its own, and an old
    line that names a `gap:<slug>` among other needs, stating no contract, grows like any line of a list.
    Under a heading of the list of suppliers that states a contract or lists gaps (`_contract_sections`:
    one holding a word of `CONTRACT_WORDS` or `CONTRACT_HEADING_WORDS`, whatever stands around it, `### What
    Gears must provide`, `### 2. Supplier gaps`; or the list's own heading, `## Exact supplier contracts and
    gaps`), and under a subsection of a list that holds no list or a unit, nothing is added: no line grows,
    and no line, paragraph, list item, table row or deeper heading goes in; the entry goes before it, or in a
    subsection after it, which is one of its own, at a level from its own up to that of the list's highest
    subsections, below the list's own heading (the refusal names those levels).
  A blank line added anywhere else is a change of the old text, and so is an old line that grows
  anywhere else (a statement, a proof, a check).
* `Suggested.lean`: the old text kept line for line; the added lines are whole declarations at the end
  of the file or of a namespace or section body, and import lines in the header (no `variable`,
  `include`, `open`, `namespace`, `section`, `end`, `axiom`, `set_option`, `attribute`, `macro`,
  `notation`, `notation3`, `syntax`, `run_cmd`, `alias`, `irreducible_def`, `suppress_compilation`,
  `assert_not_exists`, `library_note`, `erase_aux_lemmas` or other command, at the margin or indented,
  after any attribute or modifier; `open ... in` before a declaration aside); the gate's text checks of a
  `Suggested.lean` find nothing new in it (a hit is compared by its text, the line numbers it names
  aside).
* Nothing else in S changes.

**A package's additions** (`read_records`, `apply_addition`, `apply_package`): a board package keeps
each addition as its unit, `additions/<slug>.md` (and its declarations, `additions/<slug>.lean`), with
a record in `additions.json` naming its slug, supplier, the layer it joins (and in a layer of groups
the group it ends), its id and title. Records are matched by slug and title, never by id:
`apply_addition` puts the unit at the end of its layer, or of its group, in the supplier's text as it
is, under the id it carries when the checker takes it there (`accepted_ids`), else under the next free id
past those the supplier on main names in a sentence saying numbers are not used or cites after a bare
section sign that cites no other roadmap and no source (`referenced_ids`: no name, key or author earlier
in its sentence, no page locator after it), and `rewrite_citations`
makes the consumer's citations follow (with a section sign, and an id that opens with a letter cited
with none: `Widgets AL.0.3.8`). A unit never moves to another group. The package's check and the port use
the same function; the package's check also holds the id a unit carries to the one it takes on main,
so that what the review reads is what the port writes.

The module also reads the gaps a README declares (`readme_gaps`, `new_gaps`), the citation table a
review owes when the sections it reviews cite another roadmap (`citation_rows`, `citing_units`), the
ids two open pull requests add to the same roadmap (`added_units`), and the "not actionable" answer a
fix may not give to a gap (`gap_left_unanswered`). It reads text only: callers bring the files.
"""

from __future__ import annotations

import difflib
import json
import re
from bisect import bisect_right
from collections import Counter
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from . import layout, sectiontags

# --- the structure of a README ---------------------------------------------------------------------------

FENCE = re.compile(r"^ {0,3}(`{3,}(?=[^`]*$)|~{3,})")        # a backtick fence's info string holds no backtick
HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+(.*?))?(?:[ \t]+#+)?[ \t]*$")
LABEL = re.compile(r"^(?:(?P<marker>[-*+])[ \t]+)?\*\*(?!\*)(?P<text>.+?)\*\*(?P<rest>.*)$")
ID_TOKEN = re.compile(r"[A-Za-z0-9][A-Za-z0-9.:/\-–]*['′]?")
ID_END = re.compile(r"\d[A-Za-z]?['′]?$")
RANGE = re.compile(r"(?P<a>[^–-]*\d[a-z]?)[–-](?P<b>[^–-]*\d[a-z]?)")
NUMBERED = re.compile(r"(?P<head>.*\D|)(?P<num>\d+)(?P<suffix>[a-z]?['′]?)")
# An id that counts in capital letters after its last number (`10A`, `10B`, ...): the letter is its counter.
CAPITAL = re.compile(r"(?P<head>.*\d)(?P<cap>[A-Z])")
MAX_PREFIX_LETTERS = 6
MAX_RANGE = 500                     # a range of one numbering longer than this covers its two ends only
# The words of a layer heading, as the progress tools read them (`gates._LAYER_WORD`), with an identifier.
LAYER_WORD = re.compile(r"(?:Layer|Lane|Part|Stage|Milestone)\s+[A-Z0-9]")
LAYER_LABEL = re.compile(r"[A-Z]{0,4}\d+[a-z]?(?:\.\d+)*[.:—–,](?:\s|$)")
# A heading of a layer's apparatus: one of these words, alone or followed by a parenthesis, a colon or a
# linking word (`Examples (C5.1–C5.2)`, `Examples and quotient-choice Checks`), or one opening with these.
HOUSE = re.compile(r"(?:examples?|dependencies|checks?|summary|sources?|references?|notes?|remarks?|conventions?"
                   r"|notation|acceptance examples|worked examples|contents|table of contents|exact supplier contracts"
                   r"|downstream consumers|acknowledge?ments)(?:\s*[(:,;—–-].*|\s+(?:and|for|of|on|in|to)\s.*)?"
                   r"|(?:worked examples|references|provenance|scope|ownership|how to read|acknowledg|downstream).*")
# Labels that head a part of a statement or of its apparatus, never a statement of their own: a layer whose
# margin labels are only such has no titled label units.
GENERIC = re.compile(r"(?:(?:main |key |the )?(?:definitions?|theorems?|lemmas?|propositions?|corollar(?:y|ies)|proofs?"
                     r"|proof sketch|proof idea|constructions?|statements?|claims?|conjectures?|questions?|warnings?"
                     r"|cautions?|goals?|status|inputs?|outputs?|ideas?|strategy|plan|route|sketch|hypothes[ie]s"
                     r"|assumptions?|setting|setup|data|outline|overview|motivation|deliverables?|milestones?"
                     r"|targets?|consumers?|prerequisites?|needs|uses|scope|non-goals?|signatures?|lean|mathlib"
                     r"|tau ceti|caveats?|comments?|context|background|results?|steps?|step \d+|stage \d+|part \w+"
                     r"|existing (?:work|code)|api|interface|contracts?|tests?|sanity checks?|ownership|owner|why|how"
                     r"|what|where|when|acceptance (?:examples?|criteria|tests?)|at the pins?)(?: \(.*\))?)")
FIELD = re.compile(r"^[ \t]*(?:[-*+][ \t]+)?\*(?P<label>[A-Z][A-Za-z ]{0,40}?)(?::\*|\*:)")
# The `*Needs:*` clause of a unit; `*Prerequisites:*` is read as the same label.
NEEDS_WORD = r"(?:Needs|Prerequisites)"
NEEDS = re.compile(rf"\*{NEEDS_WORD}\b|\*\*{NEEDS_WORD}\b|_{NEEDS_WORD}\b|^[ \t]*(?:[-*+][ \t]+)?{NEEDS_WORD}:")
SAME_LABEL = {"Prerequisites": "Needs"}
CONTENTS = ("contents", "table of contents")
LIST_ITEM = re.compile(r"^\s*(?:[-*+]|\d+\.)\s")
RULE = re.compile(r"^ {0,3}(?:(?:-[ \t]*){3,}|(?:\*[ \t]*){3,}|(?:_[ \t]*){3,})$")    # a thematic break, `---`


@dataclass(frozen=True)
class Item:
    """A heading or a bold label of a README, outside code fences."""
    line: int           # 0-based
    kind: str           # "heading", "label" or "bullet" (a label opening a list item)
    level: int          # a heading's level; 0 for a label
    text: str           # the heading's text, or the label's
    id: str             # '' when it carries none
    deco: str           # "§" when the id is written `§<id>`
    title: str
    marker: str = ""    # a bulleted label's list marker


@dataclass(frozen=True)
class Unit:
    id: str             # '' for a unit identified by its title
    title: str
    layer: str          # the layer's heading text ('' for the top level of a README with no layer)
    start: int          # 0-based line of its heading or label
    end: int            # 0-based line after its last non-blank line
    kind: str           # "h3" (a heading of that level), "label" or "bullet"
    deco: str = ""
    marker: str = ""

    @property
    def name(self) -> str:
        """Its id, or its title when it carries none."""
        return self.id or self.title

    @property
    def form(self) -> str:
        return form_name(self.kind, self.deco, self.marker)


@dataclass(frozen=True)
class Group:
    """A numbered heading of a layer that holds numbered headings (`### AL.0.3` holding `#### AL.0.3.1`, ...),
    or a run of a layer's units at one heading level that share `X.g` in their ids `X.g.n` (`### F.0.1`,
    `### F.0.2`, before `### F.1.1`: a flat group): its units are those inside it, and a new unit may end it
    as one ends a layer."""
    title: str          # its heading's text (a flat group's: its `X.g`)
    id: str
    start: int          # 0-based line of its heading (a flat group's: of its first unit)
    end: int            # 0-based line after its section (a flat group's: the next run's first unit, or the layer's end)
    level: int
    units: tuple[Unit, ...] = ()
    tail: int = 0       # the line after its last unit
    flat: bool = False

    @property
    def form(self) -> tuple[str, str, str]:
        last = self.units[-1]
        return last.kind, last.deco, last.marker

    @property
    def numbered(self) -> bool:
        return bool(self.units and self.units[-1].id)


@dataclass(frozen=True)
class Layer:
    title: str          # its heading's text ('' for the top level)
    start: int          # 0-based line of its heading (-1 for the top level)
    end: int            # 0-based line after it
    level: int          # its heading's level (1 for the top level)
    units: tuple[Unit, ...] = ()
    tail: int = 0       # the line after the last unit (after the opening text when it has none): a new unit goes there
    groups: tuple[Group, ...] = ()      # its numbered groups of numbered units, in order

    @property
    def form(self) -> tuple[str, str, str]:
        """(kind, decoration, marker) of a new unit: those of its last unit, else a heading one level down."""
        if self.units:
            last = self.units[-1]
            return last.kind, last.deco, last.marker
        return f"h{self.level + 1}", "", ""

    @property
    def numbered(self) -> bool:
        return bool(self.units and self.units[-1].id)

    def group_at(self, line: int) -> Group | None:
        """The innermost group an insertion before old line `line` lands in (after its heading, up to its end)."""
        inside = [g for g in self.groups if g.start < line <= g.end]
        return max(inside, key=lambda g: g.start, default=None)


@dataclass
class Outline:
    lines: list[str]
    items: list[Item]
    layers: list[Layer]
    apparatus: frozenset[int] = frozenset()     # lines of the labels inside an apparatus section (`## Worked examples`)

    @property
    def units(self) -> list[Unit]:
        return [u for layer in self.layers for u in layer.units]

    def layer_at(self, line: int) -> Layer | None:
        """The layer an insertion before old line `line` lands in (after its heading, up to its end)."""
        return next((x for x in self.layers if x.start < line <= x.end), None)

    def ids(self) -> set[str]:
        return {u.id for u in self.units if u.id}

    def taken(self) -> set[str]:
        """Every id a heading or a label of the README opens with, and every id a range of one numbering
        that opens one covers (`3.1–3.4`: 3.1, 3.2, 3.3 and 3.4). A label inside an apparatus section
        (`## Worked examples`, `### Examples`, `## References`) is data there, and takes nothing."""
        out = set()
        for x in self.items:
            if x.kind != "heading" and x.line in self.apparatus:
                continue
            m = RANGE.fullmatch(x.id) if x.id else None
            if not m:
                out |= {x.id} if x.id else set()
                continue
            out |= {m.group("a"), m.group("b")}
            a, b = NUMBERED.fullmatch(m.group("a")), NUMBERED.fullmatch(m.group("b"))
            head_b = (b.group("head") or a.group("head")) if a and b else None
            if a and b and a.group("head") == head_b and not a.group("suffix") and not b.group("suffix"):
                lo, hi = int(a.group("num")), int(b.group("num"))
                width = _width(a.group("num"))
                if lo < hi <= lo + MAX_RANGE:
                    out |= {a.group("head") + str(n).zfill(width) for n in range(lo, hi + 1)}
        return out

    def titles(self) -> set[str]:
        return {title_key(x.title) for x in self.items} | {title_key(x.text) for x in self.items}


def form_name(kind: str, deco: str = "", marker: str = "") -> str:
    what = (f"`{'#' * int(kind[1:])}` headings" if kind.startswith("h") else "bold labels" if kind == "label"
            else f"bold labels in `{marker}` list items")
    return what + (" with `§` ids" if deco else "")


def title_key(text: str) -> str:
    """A title as a unit is identified by it: lower case, white space folded, a final `.` or `:` dropped."""
    text = " ".join((text or "").split()).lower()
    return text[:-1].rstrip() if text.endswith((".", ":")) else text


def is_house(title: str) -> bool:
    """A heading such as `### Examples` or `## References`: part of a layer's apparatus, never a unit."""
    return HOUSE.fullmatch(title_key(re.sub(r"[*_`]", "", title or ""))) is not None


def is_generic(title: str) -> bool:
    """A label such as `**Checks.**` or `**Proof.**`: it heads a part of a statement, not a statement."""
    key = title_key(re.sub(r"[*_`]", "", title or ""))
    return is_house(key) or GENERIC.fullmatch(key) is not None


def split_id(text: str) -> tuple[str, str, str]:
    """(decoration, id, title) of a heading's or label's text: `§3.2 Foo.` is ("§", "3.2", "Foo"); a text
    that opens with no id is ("", "", the text)."""
    t = (text or "").strip()
    deco = ""
    if t.startswith("§"):
        deco, t = "§", t[1:].removeprefix(" ")
    m = re.match(r"(\S+)\s*(.*)$", t)
    if m:
        token, rest = m.group(1), m.group(2)
        if len(token) > 2 and token[0] == "`" and token.rstrip(".:)").endswith("`"):
            token = token.rstrip(".:)")[1:-1]
        token = token[:-1] if token[-1:] in (".", ":", ")") else token
        before = re.match(r"\D*", token).group(0)
        if (ID_TOKEN.fullmatch(token) and ID_END.search(token)
                and sum(c.isalpha() for c in before) <= MAX_PREFIX_LETTERS):
            return deco, token, _title(rest)
    return "", "", _title(text)


def _title(text: str) -> str:
    text = (text or "").strip()
    return text[:-1].rstrip() if text.endswith((".", ":")) else text


def _width(num: str) -> int:
    """The zero padding of a number as an id writes it: its length when it opens with a 0, else none."""
    return len(num) if num.startswith("0") and len(num) > 1 else 0


def _items(lines: list[str]) -> list[Item]:
    """The headings and labels of `lines`, outside code and raw HTML (`_hidden`). A label that is no list item opens a
    block (it follows a blank line, a heading, a rule, or a block of code or HTML): a line of a paragraph that happens
    to open with bold text (`**§6.4**, Mathlib ...`) is part of the paragraph, as Markdown reads it."""
    out, hidden, opens = [], _hidden(lines), True
    for n, line in enumerate(lines):
        if n in hidden:
            opens = True
            continue
        block, opens = opens, not line.strip() or bool(HEADING.match(line) or RULE.match(line))
        if h := HEADING.match(line):
            text = (h.group(2) or "").strip()
            deco, uid, title = split_id(text)
            out.append(Item(n, "heading", len(h.group(1)), text, uid, deco, title))
        elif (b := LABEL.match(line)) and (block or b.group("marker")):
            deco, uid, title = split_id(b.group("text"))
            out.append(Item(n, "bullet" if b.group("marker") else "label", 0, b.group("text").strip(), uid, deco,
                            title, b.group("marker") or ""))
    return out


def _section_ends(heads: list[Item], limit: int) -> dict[int, int]:
    """For each heading (by line), the line of the next heading of its level or above, else `limit`."""
    ends, stack = {}, []
    for h in heads:
        while stack and stack[-1].level >= h.level:
            ends[stack.pop().line] = h.line
        stack.append(h)
    for h in stack:
        ends[h.line] = limit
    return ends


def _trim(lines: list[str], start: int, stop: int) -> int:
    """`stop` moved back over the blank lines before it, not before `start`."""
    while stop > start and not lines[stop - 1].strip():
        stop -= 1
    return stop


def outline(text: str) -> Outline:
    """The layers and units of a README (the module docstring), read without its section tags (every
    line keeps its number) and outside code fences."""
    lines = sectiontags.strip_tags(text or "").split("\n")
    items = _items(lines)
    heads = [x for x in items if x.kind == "heading"]
    ends = _section_ends(heads, len(lines))
    house = [(h.line, ends[h.line]) for h in heads if is_house(h.text)]
    words = [h for h in heads if h.level in (2, 3) and LAYER_WORD.match(h.text)
             and not any(a < h.line < b for a, b in house)]
    if words:
        top = min(h.level for h in words)
        chosen = [h for h in words if h.level == top]
    else:
        chosen = [h for h in heads if h.level == 2 and LAYER_LABEL.match(h.text)]
    spans = [(h.text, h.line, ends[h.line], h.level) for h in chosen] or [("", -1, len(lines), 1)]
    apparatus = frozenset(x.line for x in items if x.kind != "heading" and any(a < x.line < b for a, b in house))
    return Outline(lines, items, [_layer(lines, items, *span) for span in spans], apparatus)


def _is_range(uid: str) -> bool:
    return RANGE.fullmatch(uid) is not None


def goes_on(label: str, heading: str) -> bool:
    """Whether a label's id goes on with a heading's numbering (`5.7` after `5.5`: the same prefix, another
    number), so that the label is a unit of its own beside the heading, not a part of it (`5.5a` and
    `5.5.1` inside `### 5.5` are parts of 5.5)."""
    a, b = NUMBERED.fullmatch(label), NUMBERED.fullmatch(heading)
    return bool(a and b) and a.group("head") == b.group("head") and int(a.group("num")) != int(b.group("num"))


def _layer(lines: list[str], items: list[Item], title: str, start: int, end: int, level: int) -> Layer:
    inner = [x for x in items if start < x.line < end and (x.kind != "heading" or x.level > level)]
    heads = [x for x in inner if x.kind == "heading"]
    ends = _section_ends(heads, end)
    house = [(h.line, ends[h.line]) for h in heads if is_house(h.text)]
    # the apparatus of a run of units, numbered by the run inside its last unit (`#### F.1 Examples` in `### F.1.10`)
    house += [(h.line - 1, ends[h.line]) for h in heads if h.id and is_house(h.title) and any(
        g.id.startswith(h.id + ".") and g.line < h.line < ends[g.line] for g in heads if g.id)]
    cands = [h for h in heads if h.id and not _is_range(h.id) and not any(x < h.line < y for x, y in house)]
    groups = {h.line for h in cands if any(h.line < c.line < ends[h.line] for c in cands)}
    units = [h for h in cands if h.line not in groups]
    holders: dict[int, Item] = {}            # a label unit inside a heading unit -> that heading
    for x in inner:
        if x.kind == "heading" or not x.id or _is_range(x.id) or any(a < x.line < b for a, b in house):
            continue
        holder = next((h for h in units if h.kind == "heading" and h.line < x.line < ends[h.line]), None)
        if holder is None or goes_on(x.id, holder.id):
            units.append(x)
            if holder is not None:
                holders[x.line] = holder
    units.sort(key=lambda x: x.line)
    if not units and heads:
        top = min(h.level for h in heads)
        units = [h for h in heads if h.level == top and not is_house(h.text)]
    if not units:
        units = [x for x in inner if x.kind != "heading" and x.title and not is_generic(x.title)
                 and not any(a < x.line < b for a, b in house)]
    opening = sorted(x.line for x in units)
    # a thematic break after a blank line (`---`) closes the unit before it, as a heading would
    rules = [k for k in range(start + 1, end) if RULE.match(lines[k]) and not lines[k - 1].strip()]
    out = []
    for x in units:
        after = min(next((k for k in opening if k > x.line), end), next((k for k in rules if k > x.line), end))
        if x.kind == "heading":
            stop = min(ends[x.line], after)
        elif x.line in holders:
            stop = min(ends[holders[x.line].line], after)
        elif x.kind == "label":
            stop = min(next((y.line for y in inner if y.line > x.line and (y.kind == "heading" or y.line in opening)),
                            end), after)
        else:
            stop = next((k for k in range(x.line + 1, end) if lines[k].strip() and lines[k][:1] not in (" ", "\t")),
                        end)
            stop = min(stop, after)
        kind = f"h{x.level}" if x.kind == "heading" else x.kind
        out.append(Unit(x.id, x.title, title, x.line, _trim(lines, x.line + 1, stop), kind, x.deco, x.marker))
    if out:
        tail = out[-1].end
    else:
        tail = _trim(lines, start + 1, min(next((h.line for h in heads), end), next(iter(rules), end)))
    found = []
    for h in sorted((h for h in cands if h.line in groups), key=lambda h: h.line):
        inside = tuple(u for u in out if h.line < u.start < ends[h.line])
        if inside:
            found.append(Group(h.text, h.id, h.line, min(ends[h.line], end), h.level, inside, inside[-1].end))
    return Layer(title, start, end, level, tuple(out), tail, tuple(found or _flat_groups(out, end)))


# The id of a unit of a flat group: `X.g.n`, its run `X.g` (`F.0` of `F.0.3`, `R07.3` of `R07.3.20`).
FLAT = re.compile(r"(?P<run>(?P<x>.+[.:\-])\d+)\.\d+")


def _flat_groups(units: list[Unit], end: int) -> list[Group]:
    """The flat groups of a layer whose units are headings of one level with ids `X.g.n` of one `X`, in two
    runs of one `X.g` or more, each run standing together (`### F.0.1`, `### F.0.2`, `### F.1.1`): each run,
    from its first unit to the next run's first unit (the last run, to the layer's end)."""
    ids = [FLAT.fullmatch(u.id) for u in units]
    if not units or not all(ids) or len({u.kind for u in units}) != 1 or not units[0].kind.startswith("h") \
            or len({m.group("x") for m in ids}) != 1:
        return []
    runs: list[list[Unit]] = []
    for u, m in zip(units, ids):
        if runs and FLAT.fullmatch(runs[-1][-1].id).group("run") == m.group("run"):
            runs[-1].append(u)
        else:
            runs.append([u])
    keys = [FLAT.fullmatch(r[0].id).group("run") for r in runs]
    if len(runs) < 2 or len(set(keys)) != len(keys):
        return []
    stops = [r[0].start for r in runs[1:]] + [end]
    return [Group(key, key, run[0].start, stop, int(run[0].kind[1:]), tuple(run), run[-1].end, True)
            for key, run, stop in zip(keys, runs, stops)]


def _closing_box(layer: Layer, i: int, level: int) -> Group | None:
    """For a unit with a heading of `level` inserted before old line `i`: when the layer's last units are those
    of a group (`### D7.7` holding `#### D7.7.1` … `#### D7.7.6`) whose heading is of that level, and the
    insertion ends it, the layer's own numbering at that level, whose last unit is the group's heading: the
    unit there takes the id after the group's (`### D7.8`). None otherwise."""
    g = next((g for g in layer.groups if not g.flat and g.level == level and g.start < i <= g.end
              and g.tail == layer.tail and g.id), None)
    if g is None:
        return None
    deco, uid, title = split_id(g.title)
    head = Unit(uid, title, layer.title, g.start, g.tail, f"h{g.level}", deco)
    return Group(layer.title, "", g.start, layer.end, layer.level, (head,), layer.tail)


def next_free(after: str, taken: Collection[str]) -> str:
    """The first id after `after` in its style that is not `taken`: its last number raised by one, then
    past every taken id, prefix, separators and zero padding kept (`1.9` -> `1.10`, `A1.3a` -> `A1.4`,
    `R07.3.19` -> `R07.3.20`, `AS-A09` -> `AS-A10`); an id that counts in capital letters takes the next
    letter (`10C` -> `10D`)."""
    if c := CAPITAL.fullmatch(after):
        letters = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
        later = [c.group("head") + x for x in letters[letters.index(c.group("cap")) + 1:]]
        return next((x for x in later if x not in taken), c.group("head") + "Z")
    m = NUMBERED.fullmatch(after)
    head, num = m.group("head"), m.group("num")
    n = int(num) + 1
    while (candidate := head + str(n).zfill(_width(num))) in taken:
        n += 1
    return candidate


LETTERS = "abcdefghijklmnopqrstuvwxyz"


def lettered(after: str, taken: Collection[str]) -> str:
    """The lettered id a unit may take after `after` when the plain id after it is taken (the numbering
    goes on in a later layer): `2.11` -> `2.11a`, `2.11a` -> `2.11b`; '' when the plain id is free."""
    m = NUMBERED.fullmatch(after)
    if not m:
        return ""
    head, num, suffix = m.group("head"), m.group("num"), m.group("suffix")
    if head + str(int(num) + 1).zfill(_width(num)) not in taken or suffix not in ("", *LETTERS[:-1]):
        return ""
    start = LETTERS.index(suffix) + 1 if suffix else 0
    return next((head + num + c for c in LETTERS[start:] if head + num + c not in taken), "")


def _letter(uid: str) -> bool:
    """Whether an id ends in a letter after its last number (`2.11a`)."""
    m = NUMBERED.fullmatch(uid or "")
    return bool(m and m.group("suffix")[:1].isalpha())


def layer_code(title: str) -> str:
    """The identifier a layer's heading opens with, as the heading writes it (`3` of `Layer 3: ...`, `B4` of
    `## B4. ...`, `AL.2` of `Layer AL.2: ...`); '' when it has none."""
    m = LAYER_IDENT.match(" ".join(re.sub(r"[*_`]", "", sectiontags.strip_tags(title or "")).split()))
    if not m:
        return ""
    return (m.group("id") if m.group("word") else m.group("label")).rstrip(".:,—–")


def first_id(o: Outline, layer: Layer) -> str:
    """The id the first unit of a layer with no unit takes when the README numbers the units of each of its
    other layers by that layer's identifier (`2.1`, `2.2`, ... in `Layer 2`): the layer's identifier, a dot,
    and the number those layers start at (`3.1` in `Layer 3`); '' when they do not, or the layer has units."""
    code = layer_code(layer.title) if not layer.units else ""
    if not code:
        return ""
    starts: dict[str, int] = {}
    for x in o.layers:
        if x is layer or not x.units:
            continue
        m = NUMBERED.fullmatch(x.units[0].id or "")
        own = layer_code(x.title)
        if not own or not all(u.id for u in x.units) or not m or m.group("suffix") or m.group("head") != own + ".":
            return ""
        starts[m.group("num")] = starts.get(m.group("num"), 0) + 1
    if not starts:
        return ""
    start = max(starts, key=lambda n: (starts[n], -int(n)))
    return f"{code}.{start}"


def _readable(text: str) -> str:
    """A README's text without its section tags, the lines of its code fences blanked (line numbers kept)."""
    lines = sectiontags.strip_tags(text or "").split("\n")
    code = _code_lines(lines)
    return "\n".join("" if k in code else line for k, line in enumerate(lines))


# A section sign before an id (`§2.9`, `§§2.8–2.10`), and a citation of ids it opens, ending a text.
SECTION_SIGN = re.compile(r"§§?[ \t]*[`*_]*(?=[A-Za-z0-9])")
SIGNED = re.compile(r"§§?[ \t]*[`*_]*[A-Za-z0-9][\w.:/\-′]*"
                    r"(?:[ \t]*(?:,|–|-|and|or)[ \t]*§{0,2}[A-Za-z0-9][\w.:/\-′]*)*[`*_)]*$")
# Capitalised words before a section sign that name no roadmap and no source (`See §2.9`, `In §§2.8–2.10`).
PLAIN_WORDS = frozenset({"see", "in", "by", "cf", "compare", "also", "and", "or", "of", "with", "under", "from", "as",
                         "at", "for", "per", "via", "using", "use", "after", "before", "following", "unlike", "like",
                         "then", "this", "these", "the", "its", "to", "on", "into", "both", "each", "every", "all",
                         "here", "which", "where", "while", "until", "since", "only", "except", "but", "not", "is",
                         "are", "follows", "uses", "used", "e.g", "i.e"})
# A sentence that says numbers are not used (`the section numbers 2.30 and 2.52 are not used`): a word of each.
# A sentence ends at its full stop, at a blank line and at the end of its list item.
NUMBER_WORDS = re.compile(r"\b(?:numbers?|numbering|ids?|identifiers?)\b", re.IGNORECASE)
NOT_USED = re.compile(r"\b(?:not used|unused|not assigned|skipped|reserved)\b", re.IGNORECASE)
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z§`*(\[])|\n[ \t]*\n|\n(?=[ \t]*(?:[-*+]|\d+\.)[ \t])")
STANDALONE = re.compile(r"(?<![A-Za-z0-9.:/'′])(?<![A-Za-z]-)[A-Za-z0-9][A-Za-z0-9.:/\-]*\d[A-Za-z]?['′]?"
                        r"(?![A-Za-z0-9:/'′])(?!\.[A-Za-z0-9])(?!-[A-Za-z])")


def _interior(a: str, b: str) -> set[str]:
    """The ids strictly between `a` and `b`, a short range of one numbering (`2.8`–`2.10`: 2.9); none otherwise."""
    x, y = NUMBERED.fullmatch(a), NUMBERED.fullmatch(b)
    if not (x and y) or x.group("suffix") or y.group("suffix") or x.group("head") != (y.group("head")
                                                                                       or x.group("head")):
        return set()
    lo, hi, head = int(x.group("num")), int(y.group("num")), x.group("head")
    return {head + str(n).zfill(_width(x.group("num"))) for n in range(lo + 1, hi)} if lo < hi <= lo + MAX_RANGE \
        else set()


def _list_ids(body: str, pos: int, sign: bool) -> tuple[set[str], set[str], int]:
    """(the ids of the list of ids at `pos`: `2.9`, `2.8–2.10`, `4.8 and 4.9`, `§2.1, §2.3`, up to a page locator
    (`PAGE`: `§4.4, pp.51–53` lists 4.4); the ids inside its ranges, when the list follows a section sign; where the
    list ends)."""
    ids, inner, prev, dash = set(), set(), "", False
    while (tok := NEXT_ID.match(body, pos)) and re.search(r"\d", tok.group("id")):
        r = RANGE.fullmatch(tok.group("id"))
        ends = [r.group("a"), r.group("b")] if r else [tok.group("id")]
        ids |= set(ends)
        if sign:
            inner |= _interior(*ends) if r else set()
            inner |= _interior(prev, ends[0]) if dash and prev else set()
        prev, pos = ends[-1], tok.end()
        if PAGE.match(body, pos):                   # a page locator ends the list (`§4.4, pp.51–53`)
            break
        gap = LIST_GAP.match(body, pos)
        if not gap or not (more := NEXT_ID.match(body, gap.end())) or not re.search(r"\d", more.group("id")):
            break
        dash, pos = bool(re.search("[–-]", gap.group(0))), gap.end()
    return ids, inner, pos


def _bare_sign(body: str, at: int) -> bool:
    """Whether the section sign at `at` stands bare, so that its ids would read as this README's sections: no
    roadmap's name or source's key stands before it (a capitalised word other than one of `PLAIN_WORDS`, a key
    in brackets, a number), on its line or, when it opens a line, at the end of the line before, and it
    continues no citation that one opens (`Widgets §2.1 and §2.3`)."""
    while True:
        start = body.rfind("\n", 0, at) + 1
        before = body[start:at]
        if not before.strip(" \t>*+-") and start:
            before = body[body.rfind("\n", 0, start - 1) + 1:start - 1] if body[start - 1:start] == "\n" else ""
            start = start - 1 - len(before)
        before = re.sub(r"(?:[\s,;]+(?:and|or|to|through))?[\s,;:(—–*_`-]*$", "", before)
        if not before:
            return True
        if m := SIGNED.search(before):
            at = start + m.start()
            continue
        word = re.sub(r"['’]s$", "", re.search(r"[^\s(\[]*\]?$", before).group(0).strip("`*_’'\""))
        if word.endswith("]") or re.search(r"\d", word):
            return False
        return not (word[:1].isupper() and word.lower().rstrip(".") not in PLAIN_WORDS)


# What shows that a section sign no name stands right before cites another roadmap or a source all the same
# (`_cited_elsewhere`): earlier in its sentence, list item or paragraph, a roadmap's name (a capitalised compound
# word: `GearTrains`, `XYZSprings`, `TauCetiRoadmap.Gears`), a source's key (`[Quill]`, `[Quill](#quill)`,
# `Quill94`) or a link out of the README's folder; a link out of the folder whose text it stands in; a heading
# above it in the list of suppliers that names a roadmap (`### From TauCetiRoadmap.Gears`, `### From Gears`,
# `### GearTrains`).
COMPOUND = r"(?<!\w)(?=[A-Z]\w*[a-z])[A-Z][A-Za-z0-9]*[A-Z][A-Za-z0-9]*(?!\w)"
OUT_OF_FOLDER = re.compile(r"\.\./|/|[A-Za-z][\w+.-]*:")
NAMED = re.compile(rf"{COMPOUND}|\[(?![ xX]\])[^\]\n]+\](?![(\[:])|\[[A-Z][\w.+-]*\]\(#"
                   rf"|(?<!\w)[A-Z][A-Za-z]+\d{{2,4}}[a-z]?(?!\w)|\]\((?:{OUT_OF_FOLDER.pattern})")
LINK = re.compile(r"\[([^\]\n]*)\]\(([^)\s]*)")
# The headings under which a README keeps one of its own lists, as the READMEs on main write them: a census of every
# heading outside the layers (of level 2, and those directly under a level-2 section that is no layer), each read by
# what its section holds, gave these heads of each kind and the tails main writes after them. A list heading is a head,
# with nothing after it or one of the tails of its kind, and a number before it (`## 3. References`), or an id before
# a heading of Dependencies (`#### F.1 Dependencies`); compared by `layout.title_key` (lower case, emphasis aside).
# `<name>` is a roadmap's name, `<id>` an id and `<words>` any words. A heading the census found over a section of another kind (`## Scope and ownership`,
# `## Sources and proof requirements`, `## Coordination`) is none, and so is a head with another tail.
LIST_HEADS = {
    "suppliers": ("exact supplier contracts", "from other roadmaps", "from roadmaps", "from roadmaps on main",
                  "results taken from other roadmaps", "what the library already provides",
                  "what mathlib already has (consume)", "what mathlib supplies", "what tau ceti supplies",
                  "already in mathlib or tau ceti", "prerequisites", "consumed, not redefined", "imported interfaces",
                  "imported log <words>",
                  "arithmetic and geometric boundaries", "additional <name> ownership", "existing interfaces",
                  "design evidence and existing interfaces", "existing distribution and frobenius implementation",
                  "library boundary", "library vocabulary", "owned elsewhere", "shared objects and their owners",
                  "the canonical carrier", "supplier abbreviations", "cross-roadmap dependencies",
                  "native floor and design direction", "carriers, conventions and suppliers",
                  "scope, carriers and suppliers", "dependencies and single ownership",
                  "<id> trace-formula imports and compatibility", "not owned here"),
    "consumers": ("downstream consumers", "consumers", "downstream reuse contracts", "continuations in other roadmaps",
                  "neighbouring roadmaps on main", "portfolio export contract", "supplied to later roadmaps",
                  "supplied to other roadmaps", "the exported interface"),
    "references": ("references", "bibliography", "mathematical sources", "sources", "design references",
                   "classical sources of <words>"),
    "dependencies": ("dependencies", "dependency order", "ordering", "build order", "construction routes",
                     "internal dependencies", "internal ordering", "milestone graph", "milestone names and dependency order",
                     "how they depend on one another", "prerequisite abbreviations"),
}
LIST_TAILS = {
    "suppliers": ("and boundaries",),
    "consumers": ("and boundaries", "and comparison boundaries"),
    "references": ("and numbering", "and source versions", "and locators"),
    "dependencies": ("and order", "and acceptance examples", "and completion", "and references", "and parallelism",
                     "and claim size", "— the dependency graph"),
}
# The bold labels that open a block of entries of a list where the census of main found one under them (in a section of
# scope and ownership): `**Owned elsewhere and consumed here.**` and `**Owned elsewhere.**` over the
# roadmaps and declarations it takes from others, `**Owned elsewhere and applying this roadmap.**` over those that use
# it, `**Dependency order.**` over its Dependencies; compared by `layout.title_key`.
LIST_LABELS = {"suppliers": ("owned elsewhere and consumed here", "owned elsewhere"),
               "consumers": ("owned elsewhere and applying this roadmap",), "dependencies": ("dependency order",)}
LIST_NUMBER, LIST_ID = r"(?:\d+[.)]?\s+)?", r"(?:\S*\d\S*\s+)?"


def _vocabulary(words: Iterable[str]) -> str:
    return "|".join(re.escape(w).replace("<name>", r"[a-z][a-z0-9]*").replace("<id>", r"\S*\d\S*")
                    .replace("<words>", r"\S.*") for w in words)


LIST_KINDS = {kind: re.compile(rf"{LIST_ID if kind == 'dependencies' else LIST_NUMBER}(?:{_vocabulary(heads)})"
                               rf"(?:\s+(?:{_vocabulary(LIST_TAILS[kind])}))?") for kind, heads in LIST_HEADS.items()}
SUPPLIERS_HEADING = LIST_KINDS["suppliers"]
SUPPLIERS_OPENING = re.compile(rf"{LIST_NUMBER}(?:{_vocabulary(LIST_HEADS['suppliers'])})\b")
ROADMAP_HEADING = re.compile(rf"From\s+(?![Oo]ther\b)\[?[A-Z].*|\[?(?:TauCetiRoadmap[.\s]+\w+|{COMPOUND})(?:\]\(.*\))?")


def _cited_elsewhere(body: str, at: int, line: str, start: int, opens: int, named: bool) -> bool:
    """Whether the section sign at `at`, on `line` (which opens at `start`) of a paragraph or list item that
    opens at `opens`, cites another roadmap or a source though no name stands right before it: it stands
    under a heading of the list of suppliers that names a roadmap (`named`), in the text of a link out of the
    folder (`[§5.5](../Gears/README.md)`), or after a roadmap's name, a source's key or a link out of the
    folder earlier in its paragraph or list item (`NAMED`: `GearTrains Layer 2 (§2.4 a cog, §2.6 a train)`,
    `GearTrains gives a cog, and its §2.6 a train`)."""
    return named or any(x.start(1) <= at - start < x.end(1) and OUT_OF_FOLDER.match(x.group(2))
                        for x in LINK.finditer(line)) or NAMED.search(body, opens, at) is not None


# What shows that a section sign cites a source all the same (`_sourced`): earlier in its sentence, an author (a
# name, `Quill` or `Quill–Pen`, that does not open the sentence, is none of `PLAIN_WORDS` or `LOCATOR_WORDS` and
# goes on as a citation does, with a comma, a year or `et al.`: `(Quill, §5)`, `Quill (<year>), §7.4`; a name followed
# by a word, `Nibson inputs` or `Penlow transforms`, is none), or a source's key in lower case right before it after a
# bracket (`(quill, §2.3`); a page locator right after its ids (`§2.3, p. 45`, `§2.3 (pp. 4–5)`). A sentence ends
# at `.`, `!`, `?` or `:` before a capital.
AUTHOR = re.compile(r"(?<![\w.'’-])[A-Z][a-zà-ÿ]+(?:[-–][A-Z][A-Za-zà-ÿ]+)*(?=,|\s*\(?\d{4}|\s+et al\b)")
LOCATOR_WORDS = frozenset({"theorem", "lemma", "proposition", "corollary", "definition", "section", "sections",
                           "chapter", "example", "examples", "remark", "exercise", "appendix", "part", "layer",
                           "layers", "stage", "stages", "step", "lane", "milestone", "table", "figure", "equation",
                           "note", "notes", "proof", "claim", "conjecture", "mathlib", "lean", "tau", "ceti", "needs",
                           "prerequisites"})
LOWER_KEY = re.compile(r"[(\[;]\s*[a-z][a-z-]*\d*[a-z]?\s*,\s*$")
PAGE = re.compile(r"[\s,;:(]*(?:pp?\.|pages?\b)\s*\d")
SENTENCE_BREAK = re.compile(r"[.!?:]\s+(?=[A-Z§(\[])")


def _sourced(body: str, at: int, end: int, opens: int) -> bool:
    """Whether the section sign at `at` (its ids ending at `end`), in a paragraph or list item that opens at `opens`,
    cites a source though no name or key stands right before it: an author earlier in its sentence, a key in lower
    case right before it, or a page locator right after its ids."""
    if LOWER_KEY.search(body, opens, at) or PAGE.match(body, end):
        return True
    text = re.sub(r"[*_`]", "", body[opens:at])
    sentence = text[max((m.end() for m in SENTENCE_BREAK.finditer(text)), default=0):]
    first = re.search(r"[A-Za-z]", sentence)
    return any(m.start() != first.start() and m.group(0).lower() not in PLAIN_WORDS | LOCATOR_WORDS
               for m in AUTHOR.finditer(sentence)) if first else False


def _references(body: str) -> tuple[set[str], set[str]]:
    """(the ids the worker skips in `body` (`referenced_ids`): those after a bare section sign (`_bare_sign`)
    that cites no other roadmap and no source (`_cited_elsewhere`, `_sourced`), with the ids inside its ranges,
    and those of a sentence that says numbers are not used; the ids after every section sign, with those inside
    its ranges, `6.8` in `Widgets §6.8's` and `2.9` in `Widgets §§2.8–2.10` too)."""
    found, inner = set(), set()
    lines, starts, opens, named, stack, block, at = body.split("\n"), [], [], [], [], 0, 0
    for k, line in enumerate(lines):           # each line's paragraph or list item, and the headings above it
        h = HEADING.match(line)
        if h:
            title = re.sub(r"[`*_]", "", h.group(2) or "").strip()
            stack = [x for x in stack if x[0] < len(h.group(1))] + [
                (len(h.group(1)), SUPPLIERS_HEADING.fullmatch(layout.title_key(title)) is not None,
                 ROADMAP_HEADING.fullmatch(title) is not None)]
        if h or not line.strip() or LIST_ITEM.match(line) or line.lstrip().startswith("|"):
            block = at
        sup = next((n for n, x in enumerate(stack) if x[1]), None)
        starts.append(at)
        opens.append(block)
        named.append(sup is not None and any(x[2] for x in stack[sup + 1:]))
        at += len(line) + 1
        if h:
            block = at
    for m in SECTION_SIGN.finditer(body):
        ids, more, end = _list_ids(body, m.end(), True)
        inner |= ids | more
        k = bisect_right(starts, m.start()) - 1
        if _bare_sign(body, m.start()) and not _cited_elsewhere(body, m.start(), lines[k], starts[k], opens[k],
                                                                named[k]) \
                and not _sourced(body, m.start(), end, opens[k]):
            found |= ids | more
    for sentence in SENTENCE_END.split(body):
        if NOT_USED.search(sentence) and NUMBER_WORDS.search(sentence):
            found |= {m.group(0) for m in STANDALONE.finditer(sentence)}
    return found, inner


class Mentions:
    """The ids a README mentions, as the checker reads them: `uid in Mentions(text)` when `uid` stands in
    `text` outside code fences as a token of its own, not inside a longer id or number (`4.16` is mentioned
    by `§4.16`, `Lemma 4.16`, `| 4.16 |` or "4.16 is not used", and not by `(2.4.16)`, `14.16`, `4.16.2` or
    `4.16a`), stands after a section sign or inside a range after one (`6.8` in `§6.8's`, `2.9` in
    `§§2.8–2.10`), or is one the worker skips (`referenced_ids`), so that every id the worker gives is one the
    checker takes."""

    def __init__(self, text: str):
        self.body = _readable(text)
        found, inner = _references(self.body)
        self.inner = found | inner
        self.seen: dict[str, bool] = {}

    def __contains__(self, uid: object) -> bool:
        if not isinstance(uid, str) or not uid:
            return False
        if uid not in self.seen:
            self.seen[uid] = uid in self.inner or re.search(
                rf"(?<![A-Za-z0-9.:/'′])(?<![A-Za-z]-){re.escape(uid)}"
                r"(?![A-Za-z0-9:/'′])(?!\.[A-Za-z0-9])(?!-[A-Za-z])", self.body) is not None
        return self.seen[uid]


def referenced_ids(text: str) -> set[str]:
    """The ids the worker skips when it numbers a unit (`next_ids`): those a README names in a sentence that
    says numbers are not used (`NUMBER_WORDS` with `NOT_USED`; a sentence ends at its full stop, at a blank
    line and at the end of its list item), and those it cites after a bare section sign (`_bare_sign`:
    `see §2.9`, `§§2.8–2.10` with 2.9), which would read as citations of the new unit. A locator noun
    (`Lemma 2.32`), a roadmap's name or a source's key before the sign (`Widgets §2.9`, `[Quill], §2.6`)
    or earlier in its sentence, list item or paragraph (`GearTrains gives a cog, and its §2.6 a train`), a
    link out of the folder (`[§2.6](../Gears/README.md)`), a heading of the list of suppliers that names
    a roadmap above it (`_cited_elsewhere`), an author earlier in its sentence (`(Quill, §5)`), a key in
    lower case right before it (`(quill, §2.3`), a page locator right after it (`§2.3, p. 45`: `_sourced`),
    a bare decimal (`1.5 times`) and a sentence that says something else is not used ("Neighbouring
    roadmaps, not used here") are no reason to skip."""
    return _references(_readable(text))[0]


def candidates(last: str, taken: Collection[str], mentioned: Collection[str], first: str = "") -> list[str]:
    """The ids a unit added after the unit `last` may carry: the next free id in its style (`next_free`;
    for a layer with no unit, `first` or the next free id after it), and each later free id while every
    free id before it is one `mentioned` holds (the checker's: `Mentions`). The last of them is the first
    free id `mentioned` does not hold (with `referenced_ids`, the worker's id: `next_ids`)."""
    uid = next_free(last, taken) if last else (first if first not in taken else next_free(first, taken))
    out = [uid]
    while uid in mentioned and len(out) <= MAX_RANGE:
        uid = next_free(uid, taken)
        out.append(uid)
    return out


def next_ids(o: Outline, layer: Layer | Group, count: int = 1, mentioned: Collection[str] = ()) -> list[str]:
    """The ids `count` new units take at the end of `layer` (a layer, or a group of one): from its last unit
    on, each the next free id in its style past the ids `mentioned` holds (`candidates`: free of every id
    the README's headings and labels open with; the worker passes `referenced_ids`); for a layer with no
    unit, from the first id of its numbering (`first_id`); [] when its units carry no id (a new one is
    titled)."""
    first = first_id(o, layer) if isinstance(layer, Layer) and not layer.units else ""
    if not layer.numbered and not first:
        return []
    taken, out = o.taken(), []
    last = layer.units[-1].id if layer.numbered else ""
    for _ in range(count):
        last = candidates(last, taken, mentioned, first)[-1]
        taken.add(last)
        out.append(last)
    return out


# --- what changed --------------------------------------------------------------------------------------

def _clip(text: str, limit: int = 80) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def insertions(old: list[str], new: list[str], where: str, starts=None, extends=None,
               explain=None) -> tuple[list[tuple[int, int, int]], list[str], list[tuple[int, int]]]:
    """The blocks `new` inserts into `old`, as (old index, new start, new end), the problems: each line
    of `old` that `new` changes or removes, by its line number (`<where> line 12 changed: ...`, with
    `explain(old index)` after it), and the old lines `new` extends, as (old index, new index): an old
    line for which `extends(old index)` holds that `new` keeps as its start, with text appended. A common
    head and tail are set aside first, so a single insertion in a long file costs nothing.

    An inserted block may slide over the equal lines around it (a block that ends as the text before it
    ends, or starts as the text after it starts, can be read one line up or down) without changing what
    is inserted; each block is put at the first of those places where its first non-blank line satisfies
    `starts` (a heading, a declaration), when there is one."""
    head = 0
    while head < len(old) and head < len(new) and old[head] == new[head]:
        head += 1
    tail = 0
    while tail < len(old) - head and tail < len(new) - head and old[-1 - tail] == new[-1 - tail]:
        tail += 1
    a, b = old[head:len(old) - tail], new[head:len(new) - tail]
    blocks, problems, extended = [], [], []

    def grows(i: int, j: int) -> bool:
        return bool(extends) and a[i].strip() != "" and len(b[j]) > len(a[i]) and b[j].startswith(a[i]) \
            and extends(head + i)
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        if tag == "insert":
            blocks.append((head + i1, head + j1, head + j2))
            continue
        n = i2 - i1
        if tag == "replace" and j2 - j1 >= n:
            # each old line kept as the start of a new one, in order, with lines inserted before, between and after
            # them: each at the first new line that grows it, leaving a line for each old line after it
            at, j = [], j1
            for k in range(n):
                j = next((x for x in range(j, j2 - n + k + 1) if grows(i1 + k, x)), None)
                if j is None:
                    break
                at.append(j)
                j += 1
            if len(at) == n:
                extended += [(head + i1 + k, head + x) for k, x in enumerate(at)]
                blocks += [(head + i1 + k, head + start, head + x)
                           for k, (start, x) in enumerate(zip([j1] + [y + 1 for y in at], at)) if start < x]
                if at[-1] + 1 < j2:
                    blocks.append((head + i2, head + at[-1] + 1, head + j2))
                continue
        verb = "changed" if tag == "replace" else "removed"
        problems += [f"{where} line {head + i + 1} {verb}: `{_clip(a[i])}`" + (explain(head + i) if explain else "")
                     for i in range(i1, i2)]
    if problems and extends:
        # the alignment of the lines may match an old line with the growth of another (old `foo` and `foo bar` each
        # growing, `foo` into `foo bar`): every old line kept in order, equal or grown, is an addition all the same
        at = _embedding(len(a), len(b), lambda i, j: a[i] == b[j] or grows(i, j))
        if at is not None:
            problems, extended = [], [(head + i, head + j) for i, j in enumerate(at) if a[i] != b[j]]
            last = at[-1] + 1 if at else 0
            blocks = [(head + i, head + start, head + j) for i, (start, j) in enumerate(zip([0] + [x + 1 for x in at], at))
                      if start < j] + ([(head + len(a), head + last, head + len(b))] if last < len(b) else [])
    if len(problems) > 8:
        problems = problems[:8] + [f"{where}: and {len(problems) - 8} more lines changed or removed"]
    blocks.sort(key=lambda x: x[1])
    if starts is not None and not problems:
        blocks = [_slide(new, block, starts, blocks[k - 1][2] if k else 0, blocks[k + 1][1] if k + 1 < len(blocks)
                         else len(new)) for k, block in enumerate(blocks)]
    return blocks, problems, extended


def _embedding(n: int, m: int, same) -> list[int] | None:
    """The first lines of `m` new lines, in order, that keep the `n` old ones (`same(i, j)`: new line j keeps old line
    i), each taken as early as it can be; None when the old lines are not all kept."""
    out, j = [], 0
    for i in range(n):
        j = next((x for x in range(j, m) if same(i, x)), None)
        if j is None:
            return None
        out.append(j)
        j += 1
    return out


def _slide(new: list[str], block: tuple[int, int, int], starts, low: int, high: int) -> tuple[int, int, int]:
    """`block` (old index, new start, new end) moved to the first equivalent place, between the new lines
    `low` and `high`, whose first non-blank line satisfies `starts`; unchanged when there is none."""
    i, j1, j2 = block
    while j1 > low and new[j1 - 1] == new[j2 - 1]:
        i, j1, j2 = i - 1, j1 - 1, j2 - 1
    places = [(i, j1, j2)]
    while j2 < high and new[j1] == new[j2]:
        i, j1, j2 = i + 1, j1 + 1, j2 + 1
        places.append((i, j1, j2))
    for place in places:
        s, e = _content(new, place[1], place[2])
        if s < e and starts(new[s]):
            return place
    return block


def _content(lines: list[str], start: int, end: int) -> tuple[int, int]:
    """`[start, end)` without the blank lines at either end."""
    while start < end and not lines[start].strip():
        start += 1
    while end > start and not lines[end - 1].strip():
        end -= 1
    return start, end


def _resume(lines: list[str], at: int) -> int:
    """The first non-blank line at or after `at` (len(lines) when there is none)."""
    while at < len(lines) and not lines[at].strip():
        at += 1
    return at


NEEDS_LABEL = re.compile(rf"(?:\*\*?|_)?(?P<word>{NEEDS_WORD})\b")
# A labelled line, or a label inside a line: `*Needs:*`, `**Prerequisites.**`, `*Source and prerequisites.*`,
# `_Rests on_:`.
LABELLED = re.compile(r"(?:\*\*?|_)(?P<label>[A-Za-z][A-Za-z ,&/-]{0,60}?)[ \t]*"
                      r"(?:[:.][ \t]*(?:\*\*?|_)|(?:\*\*?|_)[ \t]*[:.])")
# The words of a label that says what a unit rests on (`Needs`, `Prerequisites`, `Rests on`, `Requires`).
PREREQUISITE = re.compile(r"\b(?:need|prerequisite|rest on|require|requirement|depend|dependencie)\b")


def _label_key(label: str) -> str:
    """A label as labels are compared: lower case, its punctuation and the plural `s` of each word aside
    (`Sources and prerequisites.` and `Source and prerequisites:` are one label)."""
    return " ".join(w[:-1] if w.endswith("s") and len(w) > 3 else w for w in re.findall(r"[a-z]+", label.lower()))


def _labels(lines: Iterable[str]) -> dict[str, str]:
    """The labels of `lines` (`LABELLED`, and a needs line written `Needs:`), key (`_label_key`) -> the label."""
    out = {}
    for line in lines:
        for m in LABELLED.finditer(line):
            out.setdefault(_label_key(m.group("label")), m.group(0).strip())
        m = NEEDS.search(line)
        if m and (w := NEEDS_LABEL.match(line, m.start()) or NEEDS_LABEL.search(line, m.start())):
            out.setdefault(_label_key(w.group("word")), f"*{w.group('word')}:*")
    return out


def _prerequisite_labels(lines: list[str], units) -> dict[str, str]:
    """The labels the `units` write for what they rest on (`PREREQUISITE`: `*Prerequisites:*`, `*Source and
    prerequisites.*`, `*Rests on:*`), `*Needs:*` aside, key -> the label as the first of them writes it."""
    found = {}
    for u in units:
        for key, label in _labels(lines[u.start:u.end]).items():
            if key != "need" and PREREQUISITE.search(key):
                found.setdefault(key, label)
    return found


def _opens_item(line: str) -> bool:
    """Whether a README line is a heading or a bold label (read without a section tag)."""
    line = sectiontags.strip_tags(line)
    return bool(HEADING.match(line) or LABEL.match(line))


@dataclass
class Addition:
    folder: str
    units: list[Unit] = field(default_factory=list)        # the new units of the supplier's README
    problems: list[str] = field(default_factory=list)
    lean: bool = False                                     # its Suggested.lean gained declarations
    contents: int = 0                                      # lines added to its contents section
    listed: int = 0                                        # lines added to its own lists, and old lines grown there
    # (line of the new README, 1-based; "" for a line added to a list, "grown" for an old line of a list grown at its
    # end, "contents" for a line of its contents; the line as it stands; the number of characters added at its end,
    # its length for an added line; the list it stands in, named by its first line) of every line no rule of the check
    # reads
    lines: list[tuple[int, str, str, int, str]] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems

    @property
    def ids(self) -> list[str]:
        """The new units' ids (a titled unit's title)."""
        return [u.name for u in self.units]


def _spans(o: Outline, wanted) -> list[tuple[int, int]]:
    """(heading line, end) of every heading of `o` whose text `wanted` accepts, with the headings nested in it."""
    heads = [x for x in o.items if x.kind == "heading"]
    ends = _section_ends(heads, len(o.lines))
    return [(h.line, ends[h.line]) for h in heads if wanted(h)]


# The supplier's own lists, inside which a supplier addition may add any line and grow an old line at its end: those
# under a list heading (`LIST_KINDS`: its suppliers, its consumers, its references, its Dependencies, each with its
# subsections whatever their headings), and the paragraph that a `**Dependencies:**` label opens. Inside a list, a
# subsection the census found over a section that holds no list (this roadmap's own targets, hypotheses it carries,
# notes and corrections on its sources) is closed, as a subsection of contracts or gaps is: nothing goes in.
CLOSED_SUBSECTIONS = frozenset((
    "foundations owned here", "scheme and site contracts owned here", "trace contracts in this roadmap",
    "short-character conjecture owned in layer 5", "analytic and trace contracts of part iii", "local adapter targets",
    "local affine inputs", "classification prerequisite targets", "definitions for the headline statements",
    "headline acceptance signatures", "representative lean signatures", "layers 6–7 ownership index",
    "completed geometric stalks for divisor approximation", "continuous cochain contracts (p9.0 and p9.5)",
    "continuous nonabelian prerequisite boundary", "family quotients by sub-p-divisible groups",
    "inputs taken as hypotheses", "conditional inputs", "conditional arithmetic hypotheses",
    "named hypotheses carried by the targets", "input hypotheses of layer 7", "explicit application inputs",
    "finite-character hypothesis for the coefficient-prime application", "additional contracts used by the proof routes",
    "arithmetic hypotheses for the geometric and rubin–stark applications",
    "proof inputs that remain explicit construction targets",
    "banach and analytic conventions for the supporting foundation §0.1", "analytic and integral dependencies",
    "analytic boundary", "external implementation designs", "full odd-characteristic descent and its proof requirement",
    "hilbert-module contract checks", "mathlib pull requests followed", "mathlib results followed",
    "relations with other tau ceti areas", "scalar geometric input", "existing formalizations", "notes on the sources",
    "corrections to the sources", "corrections to the printed sources", "source issues and conventions",
    "source conventions and corrections"))
# The words by which an old entry states a contract (in any letter case), which no supplier addition extends.
CONTRACT_WORDS = ("must provide",)
# What no text a supplier addition adds holds: a gap, `gap:<slug>` in any letter case and with or without a space
# after the colon, or one of these words, in any letter case ("to be provided" with "by" after it too); and an
# HTML comment. A line of a code fence is not read.
ADDED_GAP_WORDS = CONTRACT_WORDS + ("to be provided", "is requested from", "requested of")


def _wording(words: Iterable[str]) -> str:
    return r"\b(?:" + "|".join(r"\s+".join(map(re.escape, w.split())) for w in words) + r")\b"


ADDED_GAP = re.compile(r"\bgap:[ \t]*[A-Za-z0-9]|" + _wording(ADDED_GAP_WORDS), re.IGNORECASE)
CONTRACT = re.compile(_wording(CONTRACT_WORDS), re.IGNORECASE)
# The words by which a heading inside the list of suppliers opens a subsection of contracts or of gaps (in any
# letter case, with those of `CONTRACT_WORDS`: `### What Gears must provide`, `### Supplier gaps`), to which no
# supplier addition adds anything.
CONTRACT_HEADING_WORDS = ("gap", "gaps", "to be provided")
CONTRACT_HEADING = re.compile(_wording(CONTRACT_WORDS + CONTRACT_HEADING_WORDS), re.IGNORECASE)
HTML_COMMENT = "<!--"
ADDITION_RULE = ("in a supplier's README a change may add units at the ends of layers and lines inside its own lists "
                 "(its suppliers, a layer's Dependencies, its downstream consumers, its references) or its contents, "
                 "and an old line grows only at its end inside those lists")


def list_kind(text: str) -> str:
    """The kind of list a heading's text opens (`LIST_KINDS`: "suppliers", "consumers", "references" or
    "dependencies"), '' for a heading that opens none."""
    key = layout.title_key(text)
    return next((kind for kind, x in LIST_KINDS.items() if x.fullmatch(key)), "")


def _list_heading(text: str, line: str = "") -> bool:
    """Whether a heading (its text) opens one of the supplier's own lists."""
    return bool(list_kind(text))


def label_kind(text: str) -> str:
    """The kind of list a bold label's text opens (`LIST_LABELS`), '' for a label that opens none."""
    key = layout.title_key(text)
    return next((kind for kind, words in LIST_LABELS.items() if key in words), "")


def _list_blocks(o: Outline) -> list[tuple[int, int, int, int, bool]]:
    """(first line, end, level, the level of its highest subsection, 0 when it has none; whether its first line is
    one of its lines) of each of the supplier's own lists, outermost only: a heading that opens one
    (`_list_heading`) with its section, the heading itself no line of the list; a paragraph that a
    `**Dependencies:**` label opens, up to a blank line or a heading, its label's line one of its lines and no
    heading inside it (a paragraph added after its blank line is one of its own: `supplier_addition` reads it one
    line up); and the block of entries a label of `LIST_LABELS` opens (`**Owned elsewhere.**`), its label's line one
    of its lines, up to the first blank line after which a heading or another bold label opens a block (or the end),
    or to a heading, with no heading inside it."""
    heads = [x for x in o.items if x.kind == "heading"]
    ends = _section_ends(heads, len(o.lines))
    found = [(h.line, ends[h.line], h.level, min((x.level for x in heads if h.line < x.line < ends[h.line]), default=0),
              False) for h in heads if _list_heading(h.text, o.lines[h.line])]
    found += [(x.line, next((k for k in range(x.line + 1, len(o.lines)) if not o.lines[k].strip()
                             or HEADING.match(o.lines[k])), len(o.lines)), 6, 0, True)
              for x in o.items if x.kind == "label" and layout.title_key(x.text) == "dependencies"]
    starts, heading = {x.line for x in o.items if x.kind in ("heading", "label")}, {h.line for h in heads}
    found += [(x.line, next((k for k in range(x.line + 1, len(o.lines)) if k in heading or not o.lines[k].strip() and (
        _resume(o.lines, k) in starts or _resume(o.lines, k) == len(o.lines))), len(o.lines)), 6, 0, True)
        for x in o.items if x.kind == "label" and label_kind(x.text)]
    return sorted(x for x in found if not any(y[0] < x[0] < y[1] for y in found))


def _contract_sections(o: Outline) -> list[tuple[int, int, int, str, str]]:
    """(heading line, end, level, text, why: "contracts", "no list" or "unit") of each closed subsection of a list,
    with the headings nested in it: a subsection of the list of suppliers whose heading states a contract or lists
    gaps (`CONTRACT_HEADING`, whatever stands before or after the words: `### What Gears must provide`, `### 2.
    Supplier gaps`), or a heading that opens as one of the list of suppliers does and says so (`## Exact supplier
    contracts and gaps`); a subsection of any list that holds no list (`CLOSED_SUBSECTIONS`, its number aside); and a
    subsection of any list that holds a unit of this roadmap (`_holds_unit`), whatever its title, a heading of the
    lists' own vocabulary aside (`### From other roadmaps` is a list). A subsection of contracts whose heading says
    no such word is not closed; its contract entries are (`_contract_lines`)."""
    heads = [x for x in o.items if x.kind == "heading"]
    ends = _section_ends(heads, len(o.lines))
    kinds = {h.line: list_kind(h.text) for h in heads}
    shapes = {_shape(u.id) for u in o.units if u.id}
    hidden = _hidden(o.lines)

    def under(h: Item, kind: str = "") -> bool:
        return any(g.line < h.line < ends[g.line] and g.level < h.level and kinds[g.line] and kind in ("", kinds[g.line])
                   for g in heads)
    out = []
    for h in heads:
        if CONTRACT_HEADING.search(h.text) and (under(h, "suppliers") or SUPPLIERS_OPENING.match(layout.title_key(h.text))):
            out.append((h.line, ends[h.line], h.level, h.text, "contracts"))
        elif re.sub(r"^\S*\d\S*\s+", "", layout.title_key(h.text)) in CLOSED_SUBSECTIONS and under(h):
            out.append((h.line, ends[h.line], h.level, h.text, "no list"))
        elif under(h) and not kinds[h.line] and _holds_unit(
                o, h, min([x.line for x in heads if h.line < x.line < ends[h.line]] + [ends[h.line]]), shapes, hidden):
            out.append((h.line, ends[h.line], h.level, h.text, "unit"))
    return out


# What shows a unit of the roadmap in a subsection of one of its lists (`_holds_unit`): a needs line (a line opening
# with the needs label), a Checks label, and an id of the roadmap's numbering (`_shape`).
NEEDS_LINE = re.compile(rf"[ \t]*(?:[-*+][ \t]+)?(?:(?:\*\*?|_){NEEDS_WORD}[:.]?(?:\*\*?|_)|{NEEDS_WORD}:)")
CHECKS_LABEL = re.compile(r"[ \t]*(?:[-*+][ \t]+)?\*\*Checks?\b")


def _shape(uid: str) -> str:
    """An id's numbering, its numbers aside: `8.1` and `2.14` are of one numbering, `AL.0.3` and `MS1` of others."""
    return re.sub(r"\d+", "0", uid)


def _holds_unit(o: Outline, h: Item, end: int, shapes: set[str], hidden) -> bool:
    """Whether the subsection `h` of a list holds a unit of the roadmap in its own text (up to its first subsection,
    `end`, code and raw HTML aside): its heading opening with an id of the roadmap's numbering (`### 8.1 ...`, the shape
    of its units' ids; not one after `§`), or, when its heading does not open with a roadmap's name (`### From Gears`,
    `### GearTrains: pawls` hold that roadmap's contracts, their needs lines, Checks and ids its own), a needs line, a
    `**Checks.**` label or a label opening with such an id."""
    if h.id and h.deco != "§" and _shape(h.id) in shapes:
        return True
    if ROADMAP_HEADING.match(re.sub(r"[`*_]", "", h.text).strip()):
        return False
    lines = [k for k in range(h.line + 1, end) if k not in hidden]
    return any(NEEDS_LINE.match(o.lines[k]) or CHECKS_LABEL.match(o.lines[k]) for k in lines) or any(
        x.kind != "heading" and h.line < x.line < end and x.id and x.deco != "§" and _shape(x.id) in shapes
        for x in o.items)


def _contract_lines(lines: list[str]) -> set[int]:
    """The lines (0-based) of every entry of `lines` that states a contract (`CONTRACT`, read across the
    entry's lines): an entry is a list item, a table row, or a paragraph, with the lines that go on under it,
    up to a blank line, a heading, the next list item or row; a line of a code fence is not read. An entry
    that names a `gap:<slug>` among other needs, and states no contract, is none of them."""
    code, out, entry = _code_lines(lines), set(), []

    def close():
        if CONTRACT.search(" ".join(lines[k] for k in entry if k not in code)):
            out.update(entry)
    for k, line in enumerate(lines + [""]):
        if not line.strip() or HEADING.match(line) or LIST_ITEM.match(line) or line.lstrip().startswith("|"):
            close()
            entry = [k] if line.strip() and not HEADING.match(line) else []
        else:
            entry.append(k)
    return out


def _unmarked(line: str) -> str:
    """A line with its block quote markers and its emphasis (`*`, `_` at a word's edge) read as spaces, each character
    where it stands: `> provide` and `**provide**` hold the word."""
    line = re.sub(r"^[ \t]*(?:>[ \t]?)+", lambda m: " " * len(m.group(0)), line)
    return re.sub(r"\*+|(?<![^\W_])_+|_+(?![^\W_])", lambda m: " " * len(m.group(0)), line)


def _added_text_problems(where: str, b: list[str], added: list[tuple[int, str]]) -> list[str]:
    """What the text a supplier addition adds may not hold (`added`: (new line, its added text, the end of that
    line)): a gap in the words of `ADDED_GAP`, read with the line ends of the added text as spaces (`must` ending
    one added line and `provide` opening the next), after the old text of a line it grows, and after the old line
    right above an added line that opens no entry of its own (old `Gears must`, added `provide a pawl`), its block
    quote markers and emphasis read as spaces (`> provide`, `**provide**`, `_provide_`: `_unmarked`); a blank line, a
    list item, a table row or a heading opens new text (`must`, a blank line, `provide` is no wording); an HTML
    comment. A line of a code fence is not read."""
    code, out = _code_lines(b), []
    start = {j: len(b[j]) - len(text) for j, text in added if j not in code and text.strip()}   # where it starts

    def entry(line: str) -> bool:                # a line that opens an entry of its own
        return bool(HEADING.match(line) or LIST_ITEM.match(line) or line.lstrip().startswith("|"))
    runs: list[list[int]] = []                  # added text that runs on over line ends: a grown line opens a run
    for j in sorted(start):
        if runs and j == runs[-1][-1] + 1 and not start[j] and not entry(b[j]):
            runs[-1].append(j)
        else:
            runs.append([j])
    found = set()
    for run in runs:
        j0 = run[0]
        lead = b[j0 - 1] if (j0 and not start[j0] and j0 - 1 not in start and j0 - 1 not in code and b[j0 - 1].strip()
                             and not entry(b[j0]) and not HEADING.match(b[j0 - 1])) else ""
        skip = len(lead) + 1 if lead else start[j0]          # the old text the added text goes on from
        at = [len(lead) + 1 if lead else 0]
        for j in run[:-1]:
            at.append(at[-1] + len(b[j]) + 1)
        text = (lead + " " if lead else "") + " ".join(b[j] for j in run)
        for m in ADDED_GAP.finditer(_unmarked(lead + " " if lead else "") + " ".join(_unmarked(b[j]) for j in run)):
            if m.end() <= skip:
                continue                        # the old text of a grown line, or of the line above
            j = run[max(bisect_right(at, max(m.start(), skip)) - 1, 0)]
            if j not in found:
                found.add(j)
                out.append(f"{where} line {j + 1}: the added text holds a gap (`{_clip(text[m.start():], 50)}`): a "
                           "supplier addition states what it adds and leaves no gap (state what it needs, here or in "
                           "its own supplier, and cite it)")
    for j, text in added:
        if j not in code and HTML_COMMENT in text:
            out.append(f"{where} line {j + 1}: the added text holds an HTML comment: a supplier addition adds text a "
                       "reader sees")
    return out


def _tag_problems(where: str, old_raw: list[str], new_raw: list[str], blocks, extended) -> list[str]:
    """The section tags of the old README that are not on the same old line in the new one (`blocks` and
    `extended`, as `insertions` gives them for a change that changes no old line): a tag removed, or moved
    to another line, is a change; a tag added is none."""
    inserted = {j for _i, j1, j2 in blocks for j in range(j1, j2)}
    kept = [j for j in range(len(new_raw)) if j not in inserted]
    where_now = {t: j for j, line in enumerate(new_raw) for t in sectiontags.tags(line)}
    out = []
    for i, line in enumerate(old_raw):
        for t in sectiontags.tags(line):
            if i < len(kept) and t in sectiontags.tags(new_raw[kept[i]]):
                continue
            moved = t in where_now
            out.append(f"{where} line {i + 1}: the section tag `{t}` " + (f"moved to line {where_now[t] + 1}"
                                                                          if moved else "removed")
                       + " (a tag stays on the line of its unit)")
    before = Counter(t for line in old_raw for t in sectiontags.tags(line))
    now: dict[str, list[int]] = {}
    for j, line in enumerate(new_raw):
        for t in sectiontags.tags(line):
            now.setdefault(t, []).append(j + 1)
    return out + [f"{where} lines {', '.join(map(str, js))}: the section tag `{t}` stands {len(js)} times (a tag "
                  "occurs once: a new unit takes no tag of an old one)" for t, js in now.items()
                  if len(js) > max(1, before[t])]


# The raw HTML blocks of Markdown (CommonMark's kinds 1 to 6), by the line that opens one, and the text that ends one
# on the line that holds it (None: a blank line ends it); a line that is one tag alone opens one too (kind 7), though
# not inside a paragraph: a lone closing tag of the raw kinds (`</pre>`) too, as markdown-it reads it.
HTML_BLOCK_TAGS = ("address|article|aside|base|basefont|blockquote|body|caption|center|col|colgroup|dd|details"
                   "|dialog|dir|div|dl|dt|fieldset|figcaption|figure|footer|form|frame|frameset|h[1-6]|head|header|hr"
                   "|html|iframe|legend|li|link|main|menu|menuitem|nav|noframes|ol|optgroup|option|p|param|search"
                   "|section|summary|table|tbody|td|tfoot|th|thead|title|tr|track|ul")
HTML_BLOCKS = ((re.compile(r" {0,3}<(?:script|pre|style|textarea)(?=[\s>]|$)", re.IGNORECASE),
                re.compile(r"</(?:script|pre|style|textarea)>", re.IGNORECASE)),
               (re.compile(r" {0,3}<!--"), re.compile(r"-->")), (re.compile(r" {0,3}<\?"), re.compile(r"\?>")),
               (re.compile(r" {0,3}<!\[CDATA\["), re.compile(r"\]\]>")),
               (re.compile(r" {0,3}<![A-Za-z]"), re.compile(">")),
               (re.compile(rf" {{0,3}}</?(?:{HTML_BLOCK_TAGS})(?=[\s>]|/>|$)", re.IGNORECASE), None))
HTML_TAG_LINE = re.compile(r" {0,3}(?:<[A-Za-z][A-Za-z0-9-]*(?:\s+[A-Za-z_:][\w.:-]*(?:\s*=\s*(?:[^\s\"'=<>`]+|'[^']*'"
                           r"|\"[^\"]*\"))?)*\s*/?>|</[A-Za-z][A-Za-z0-9-]*\s*>)\s*$")
# A setext underline (`===` or `---` under a paragraph line makes it a heading), a list item's marker, and a tag whose
# content a reader does not see until he opens it (`<details>`), which an addition closes in the lines it adds with it.
SETEXT = re.compile(r" {0,3}(?:=+|-+)[ \t]*$")
LIST_MARKER = re.compile(r"( {0,3})([-*+]|\d{1,9}[.)])(?:([ \t]+)\S|[ \t]*$)")
# A link reference definition (`[Quill]: https://...`), which shows no text, after no paragraph line.
LINK_DEFINITION = re.compile(r" {0,3}\[(?:[^\]\\\n]|\\.)+\]:[ \t]*(?:<[^>\n]*>|\S+)"
                             r"(?:[ \t]+(?:\"[^\"]*\"|'[^']*'|\([^)]*\)))?[ \t]*$")
FOLDED = re.compile(r"<(/?)(details|dialog)\b", re.IGNORECASE)


def _indent(line: str) -> int:
    """The columns of a line's leading white space (a tab to the next multiple of four)."""
    n = 0
    for c in line:
        if c not in " \t":
            break
        n += 1 if c == " " else 4 - n % 4
    return n


def _hidden(lines: list[str]) -> dict[int, tuple[str, int]]:
    """The lines (0-based) Markdown reads as code or as raw HTML, each with ("code", "indented" or "HTML", the line
    that opens its block), as CommonMark reads them (`_reading`)."""
    return _reading(lines)[0]


def _reading(lines: list[str]) -> tuple[dict[int, tuple[str, int]], list[tuple[str, int]]]:
    """How Markdown reads each line, as CommonMark reads it inside the list items it stands in: (the lines it reads as
    code or raw HTML, with how and the line that opens their block; for each line, what it is and the depth of the list
    items it stands in). What a line is: '' (blank), "code", "indented", "HTML", "heading", "setext" (a line of the text
    of a heading that an underline ends), "underline", "rule", "quote", "definition" (of a link reference), "table" (a
    row, `_table`) or "paragraph", after "item " for each list item it opens.

    A code fence (a line of three backticks with no backtick after them, or of three tildes) runs to its closing fence,
    a fence of its character, as long, with nothing after it, at most three columns past the content of the list item
    it stands in (a "closer" four columns in or after a tab closes nothing); an indented code block is four columns
    past that content, after no paragraph line; a raw HTML block (`HTML_BLOCKS`) runs to the line that holds its end,
    else to a blank line (a tag alone on its line, kind 7, after no paragraph line; a lone closing tag of the raw kinds,
    `</pre>`, is one, as markdown-it reads it). A block opened inside a list item ends where the item does, at a line
    indented less than its content. The rest of a list marker's line is the first line of its item: a fence, a raw
    HTML block, a heading or another marker opens there. An underline (`===`, `---`) at most three columns past the
    content of the list item of a paragraph makes the paragraph a heading, a lazy line (a line of a paragraph indented
    less than its item) never. A list item interrupts a paragraph of its own list item only when it is not empty and,
    numbered, numbered 1: `2. x` under a paragraph line is a line of the paragraph. A line under a paragraph of a block
    quote that opens no block of its own is a lazy line of the quote, a table's header row too."""
    hidden: dict[int, tuple[str, int]] = {}
    kinds: list[tuple[str, int]] = [("", 0)] * len(lines)
    items, para, pbase, quote, k = [], [], 0, False, 0   # the open items' content columns; the open paragraph's lines
    while k < len(lines):
        line = lines[k]
        if not line.strip():
            para, k = [], k + 1
            continue
        ind = _indent(line)
        if para and items and ind < items[-1] and not _block_start(line, ind - max(c for c in [0, *items] if c <= ind)):
            kinds[k], k = ("quote" if quote else "paragraph", len(items)), k + 1       # a lazy line of the paragraph
            para.append(k - 1)
            continue
        while items and ind < items[-1]:
            items.pop()
        base = items[-1] if items else 0
        if base != pbase:
            para = []
        col, text, prefix, start = ind, line.lstrip(" \t"), "", k
        while True:                                      # the blocks the line opens, a list item's marker first
            depth, rel = len(items), col - base
            body = " " * rel + text
            if rel >= 4 and para:
                kinds[k], k = (prefix + ("quote" if quote else "paragraph"), depth), k + 1
                para.append(k - 1)
                break
            if rel >= 4:                                 # an indented code block
                while k < len(lines) and (k == start or not lines[k].strip() or _indent(lines[k]) >= base + 4):
                    if lines[k].strip():
                        hidden[k], kinds[k] = ("indented", start), ((prefix if k == start else "") + "indented", depth)
                    k += 1
                break
            if not (para and quote) and (rows := _table(lines, k, base, body)):    # under a quote: its lazy line
                for n in range(k, rows):
                    kinds[n] = ((prefix if n == start else "") + "table", depth)
                para, k = [], rows
                break
            if m := FENCE.match(body):
                hidden[k], kinds[k], k = ("code", start), (prefix + "code", depth), k + 1
                while k < len(lines) and (not base or not lines[k].strip() or _indent(lines[k]) >= base):
                    hidden[k], kinds[k] = ("code", start), ("code", depth)
                    f = FENCE.match(" " * max(_indent(lines[k]) - base, 0) + lines[k].lstrip(" \t"))
                    k += 1
                    if f and f.group(1)[0] == m.group(1)[0] and len(f.group(1)) >= len(m.group(1)) \
                            and not lines[k - 1].strip()[len(f.group(1)):].strip():
                        break
                para = []
                break
            block = next(((o, e) for o, e in HTML_BLOCKS if o.match(body)), None)
            if block is None and not para and HTML_TAG_LINE.match(body):
                block = (None, None)
            if block is not None:
                opener, end = block
                pos = opener.match(body).end() if opener else 0
                while k < len(lines) and (k == start or not base or _indent(lines[k]) >= base or not lines[k].strip()) \
                        and (lines[k].strip() if end is None else not end.search(lines[k] if k > start else body,
                                                                                 pos if k == start else 0)):
                    hidden[k], kinds[k], k = ("HTML", start), ((prefix if k == start else "") + "HTML", depth), k + 1
                if end is not None and k < len(lines) and (k == start or not base or _indent(lines[k]) >= base):
                    hidden[k], kinds[k], k = ("HTML", start), ((prefix if k == start else "") + "HTML", depth), k + 1
                para = []
                break
            if para and not quote and SETEXT.match(body):
                for p in para:
                    kinds[p] = (kinds[p][0][:-len("paragraph")] + "setext", kinds[p][1])
                kinds[k], para, k = (prefix + "underline", depth), [], k + 1
                break
            what = "rule" if RULE.match(body) else "heading" if HEADING.match(body) else ""
            if what:
                kinds[k], para, k = (prefix + what, depth), [], k + 1
                break
            m = LIST_MARKER.match(body)
            if m and not (para and (not m.group(3) or m.group(2)[:-1].isdigit() and int(m.group(2)[:-1]) != 1)):
                after, i = base + len(m.group(1)) + len(m.group(2)), len(m.group(1)) + len(m.group(2))
                col = after
                while i < len(body) and body[i] in " \t":
                    col, i = col + (1 if body[i] == " " else 4 - col % 4), i + 1
                items.append(after + (col - after if i < len(body) and col - after <= 4 else 1))
                base, prefix, para, text = items[-1], prefix + "item ", [], body[i:]
                if not text:
                    kinds[k], k = (prefix.strip(), len(items)), k + 1
                    break
                continue
            if not para and (LINK_DEFINITION.match(body) or k + 1 < len(lines) and LINK_DEFINITION.match(
                    body.rstrip() + " " + lines[k + 1].strip()) and body.rstrip().endswith(":")):
                # no text of the page (its destination may stand on the next line): a paragraph line, under another
                kinds[k], k = (prefix + "definition", depth), k + 1
                if not LINK_DEFINITION.match(body):
                    kinds[k], k = ("definition", depth), k + 1
                break
            if body.lstrip().startswith(">"):            # a block quote, read as a whole
                pbase, quote, para = base, True, []
            elif not para:
                pbase, quote = base, False
            kinds[k], k = (prefix + ("quote" if quote else "paragraph"), depth), k + 1
            para.append(k - 1)
            break
    return hidden, kinds


def _table(lines: list[str], k: int, base: int, body: str) -> int:
    """The line after the table whose header row is line `k` (its text `body`, in a list item of content column `base`),
    as markdown-it reads a table: a row holding `|` over a row of `---` cells, one for each of its cells, then the rows
    up to a blank line, a line indented less than the item or four columns past it, or a line that opens another block
    (a fence, a block quote, a rule, a list item, a raw HTML block, a heading); 0 when no table opens there."""
    if "|" not in body or k + 1 >= len(lines) or not base <= _indent(lines[k + 1]) < base + 4:
        return 0
    row = lines[k + 1].lstrip(" \t")
    if len(row) < 2 or row[0] not in "|-:" or row[1] not in "|-: \t" or row[0] == "-" and row[1] in " \t" \
            or set(row) - set("|-: \t"):
        return 0
    cells = row.split("|")
    aligns = [c.strip() for i, c in enumerate(cells) if c.strip() or 0 < i < len(cells) - 1]
    heads = re.split(r"(?<!\\)\|", body.strip())
    heads = heads[heads[:1] == [""]:len(heads) - (len(heads) > 1 and heads[-1] == "")]
    if not aligns or not all(re.fullmatch(r":?-+:?", c) for c in aligns) or len(heads) != len(aligns):
        return 0
    end = k + 2
    while end < len(lines) and lines[end].strip() and base <= _indent(lines[end]) < base + 4 \
            and not _block_start(lines[end]):
        end += 1
    return end


def _block_start(line: str, rel: int = 0) -> bool:
    """Whether a line, `rel` columns past the content of the list item it stands in, opens a block of its own (no lazy
    line of a paragraph): a list item, a heading, a rule, a fence, a block quote, a raw HTML block."""
    body = line.lstrip(" \t")
    return rel < 4 and bool(LIST_MARKER.match(body) or HEADING.match(body) or RULE.match(body) or FENCE.match(body)
                            or body.startswith(">") or any(o.match(body) for o, _e in HTML_BLOCKS))


def _reads(reading: tuple[str, int]) -> str:
    """What a line is (`_reading`), in words."""
    kind, depth = reading
    parts = kind.split()
    what, n = READINGS.get(parts[-1] if parts and parts[-1] != "item" else "", "a line"), parts.count("item")
    return (f"the first line of {'a list item' if n == 1 else f'{n} list items'}, " if n else "") + what + (
        ", in a list item" if depth == 1 else f", {depth} list items deep" if depth else "")


READINGS = {"": "an empty list item", "code": "code", "indented": "indented code", "HTML": "raw HTML",
            "heading": "a heading", "setext": "the text of a heading an underline ends", "underline": "a heading's "
            "underline", "rule": "a thematic break", "quote": "a block quote", "definition": "a link reference "
            "definition", "table": "a table row", "paragraph": "a line of a paragraph"}


def _visible(text: str) -> str:
    """A line with its code spans and its escaped characters blanked: a tag there is text, no tag."""
    text = re.sub(r"(?<!`)(`+)(?!`).*?(?<!`)\1(?!`)", lambda m: " " * len(m.group(0)), text)
    return re.sub(r"\\.", "  ", text)


def _reading_problems(where: str, old: Outline, new: Outline, blocks, grown: dict[int, str]) -> list[str]:
    """Every old line read as it was (`blocks`, as `insertions` gives them for a change that changes no old line): an
    old line outside code and raw HTML stays outside them, one inside stays inside (`_hidden`); every old line is what
    it was, at the depth of list items it was (`_reading`: a paragraph line stays one, a list item's first line one, a
    thematic break one, and none becomes a heading's text or underline); every old heading and bold label is read again
    as it stands, and no line reads as one that did not (`_items`); no added line of `=` or `-` signs stands directly
    under an old line, at the margin or past it; and every `<details>` an added run of lines, or an old line's growth
    (`grown`: its new line -> the text it appends), opens, it closes (a `<details>` in a code span, or escaped, is text;
    a blank line reads the same everywhere). A refusal names the added line and the first old line whose reading it
    changes."""
    inserted = {j for _i, j1, j2 in blocks for j in range(j1, j2)}
    kept = [j for j in range(len(new.lines)) if j not in inserted]
    (was, rold), (now, rnew) = _reading(old.lines), _reading(new.lines)
    olds = {x.line: (x.kind, x.level, x.text) for x in old.items if x.line not in was}
    news = {x.line: (x.kind, x.level, x.text) for x in new.items if x.line not in now}
    rule = "(an addition closes every code fence and raw HTML block it opens, and leaves every old line read as it was)"

    def added_above(j: int) -> int:
        return max((k for k in inserted if k < j), default=j)

    def nearest(j: int) -> int:                 # new line j when it grows, else the added line nearest it, above first
        return j if j in grown else min(inserted, key=lambda k: (abs(k - j), k > j), default=j)
    out = []
    for i, j in enumerate(kept[:len(old.lines)]):
        if not old.lines[i].strip() or ((i in was) == (j in now) and (i in was or olds.get(i) == news.get(j))
                                        and rold[i] == rnew[j]):
            continue                                # read as it was (a blank line reads the same inside code or out)
        text = f"`{_clip(old.lines[i], 60)}`"
        if (i in was) != (j in now):
            how, opens = now[j] if j in now else was[i]
            into = "a raw HTML block" if how == "HTML" else "code"
            if j in now:
                k = opens if opens in inserted else added_above(j)
                out.append(f"{where} line {k + 1}: an added line turns old text into {into}: old line {i + 1}, {text}, "
                           f"lies in the {'raw HTML block' if how == 'HTML' else 'code'} that line {opens + 1} opens {rule}")
            else:
                out.append(f"{where} line {added_above(j) + 1}: an added line takes old text out of {into}: old line "
                           f"{i + 1}, {text}, no longer lies in it {rule}")
        elif i not in was and olds.get(i) != news.get(j):
            out.append(f"{where} line {added_above(j) + 1}: old line {i + 1}, {text}, is "
                       + ("no longer a heading or a label of its own: an added line runs into it" if i in olds
                          else "read as a heading or a label it was not")
                       + " (an addition leaves every old heading and label as it is read)")
        elif rold[i] != rnew[j]:
            out.append(f"{where} line {nearest(j) + 1}: an added line changes how old line {i + 1}, {text}, reads: it "
                       f"was {_reads(rold[i])}, and is now {_reads(rnew[j])} (an addition leaves every old line read as "
                       "it was)")
        if out:
            break
    for _i, j1, _j2 in blocks:
        if j1 and j1 - 1 not in inserted and SETEXT.match(new.lines[j1]) and new.lines[j1 - 1].strip():
            i = kept.index(j1 - 1)
            out.append(f"{where} line {j1 + 1}: an added line of `=` or `-` signs stands directly under old line {i + 1}, "
                       f"`{_clip(old.lines[i], 60)}`, and makes it a heading (an addition leaves every old line read as "
                       "it was)")
    runs = [(j2, [(j, new.lines[j]) for j in range(j1, j2) if now.get(j, ("",))[0] not in ("code", "indented")])
            for _i, j1, j2 in blocks]
    for j, text in sorted(grown.items()):
        runs.append((j + 1, [(j, text)]))
    for end, run in runs:
        opened = []
        for j, text in run:
            for m in FOLDED.finditer(_visible(text)):
                if m.group(1):
                    opened = opened[:-1]
                else:
                    opened.append(j)
        if opened:
            opened, after = opened[0], next((kept.index(j) for j in range(end, len(new.lines))
                                             if j not in inserted and new.lines[j].strip()), None)
            out.append(f"{where} line {opened + 1}: an added `<details>` is not closed by the lines added with it"
                       + (f": old line {after + 1}, `{_clip(old.lines[after], 60)}`, and the text after it are folded "
                          "away in it" if after is not None else "")
                       + " (an addition closes every `<details>` it opens, in the lines it adds with it)")
    return out


def tags_only_change(old: str, new: str) -> bool:
    """Whether `new` differs from `old` in section tags added and nothing else: a tags-only change
    (`sectiontags.tags_only`) in which every tag of `old` stays on its line."""
    return sectiontags.tags_only(old, new) and all(
        set(sectiontags.tags(a)) <= set(sectiontags.tags(b)) for a, b in zip(old.split("\n"), new.split("\n")))


def supplier_addition(consumer: str, old_readme: str | None, new_readme: str, old_lean: str | None = None,
                      new_lean: str | None = None, others: Iterable[str] = (), folder: str = "") -> Addition:
    """Whether the change of the supplier's folder `folder` from (`old_readme`, `old_lean`) to
    (`new_readme`, `new_lean`) is a supplier addition (the module docstring) for the roadmap `consumer` (''
    when not known; it is named in no rule); `others` are the folder's other changed files. A `None` Lean
    text is a folder without the file. The READMEs are compared without their section tags
    (`sectiontags.strip_tags`); a tag the old README has stays on its line. The problems name the line
    changed or removed, the lines outside a new unit and the supplier's own lists, the unit misplaced,
    misnumbered or of another form, what it lacks, and a gap or an HTML comment the change adds."""
    out = Addition(folder)
    where = f"{folder}/README.md" if folder else "README.md"
    out.problems += [f"{folder + '/' if folder else ''}{p}: changed (a supplier addition changes only README.md and "
                     "Suggested.lean)" for p in sorted(others)]
    if old_readme is None:
        out.problems.append(f"{where}: not on the base (a supplier addition adds to a roadmap that is there)")
        return out
    ends = [len(x) - len(x.rstrip("\n")) for x in (old_readme, new_readme)]
    if abs(ends[0] - ends[1]) == 1:                                     # a final newline gone, or come, is no change
        old_readme, new_readme = (old_readme, new_readme + "\n") if ends[0] > ends[1] \
            else (old_readme + "\n", new_readme)
    old, new = outline(old_readme), outline(new_readme)
    a, b = old.lines, new.lines
    first_layer = min((x.start for x in old.layers if x.start >= 0), default=len(a))
    contents = _spans(old, lambda h: h.line < first_layer and layout.title_key(h.text) in CONTENTS)
    lists = _list_blocks(old)
    contracts, closed = _contract_lines(a), _contract_sections(old)

    def contract(i: int):                         # the closed subsection old line i stands in
        return next((c for c in closed if c[0] <= i < c[1]), None)

    def shut(c) -> str:                           # why nothing goes into the closed subsection c, and where it goes
        x = listed(c[0])                          # the list it stands in, and the levels a heading after it takes there
        levels = [f"`{'#' * n}`" for n in range(max(x[2] + 1, x[3]), c[2] + 1)] if x else []
        return ({"contracts": f"the contracts of `{_clip(c[3], 50)}` are not extended",
                 "no list": f"`{_clip(c[3], 50)}` holds no list of the supplier, and nothing is added to it",
                 "unit": f"`{_clip(c[3], 50)}` holds a statement of the supplier (a needs line, Checks or an id of its "
                         "numbering), and nothing is added to it"}[c[4]]
                + f"; add the entry before `{_clip(c[3], 50)}`, at the end of the list's lines above it"
                + (f", or in a new subsection after its section, a {', '.join(levels[:-1])}{' or ' if levels[1:] else ''}"
                   f"{levels[-1]} heading" if levels else ""))

    def listed(i: int, level: int = 7):           # the list an insertion before old line i lands in; a heading in it
        return next((x for x in lists if x[0] < i <= x[1] and x[2] < level and (not x[3] or level >= x[3])), None)

    def named(x) -> str:                          # a list, as the review is told it: its first line, where it stands now
        return f"`{_clip(a[x[0]], 60)}` (line {now[x[0]] + 1})" if x and x[0] < len(now) else ""

    def holds(i: int) -> bool:                    # old line i is a line of one of the lists, and no heading
        return not HEADING.match(a[i]) and any(h < i < end or (own and i == h) for h, end, _l, _s, own in lists)

    def explain(i: int) -> str:
        return " (an old heading stays as it is: it does not grow, in a list or out of one)" if HEADING.match(a[i]) \
            else f" ({ADDITION_RULE})"
    blocks, problems, extended = insertions(a, b, where, starts=_opens_item, extends=holds, explain=explain)
    inserted = {j for _i, j1, j2 in blocks for j in range(j1, j2)}
    now = [j for j in range(len(b)) if j not in inserted]        # the new line of each old line
    out.problems += problems
    if not problems:
        out.problems += _tag_problems(where, old_readme.split("\n"), new_readme.split("\n"), blocks, extended)
        out.problems += _reading_problems(where, old, new, blocks, {j: b[j][len(a[i]):] for i, j in extended})
    added: list[tuple[int, str]] = [(j, b[j][len(a[i]):]) for i, j in extended]
    out.lines += [(j + 1, "grown", b[j], len(b[j]) - len(a[i]), named(next((x for x in lists if x[0] < i < x[1] or x[0] == i),
                                                                          None))) for i, j in extended]
    for i, j in extended:
        out.listed += 1
        if c := contract(i):
            out.problems.append(f"{where} line {j + 1}: grows `{_clip(a[i], 50)}` under `{_clip(c[3], 50)}`: {shut(c)}")
        elif i in contracts:
            out.problems.append(f"{where} line {j + 1}: grows an old entry that states a contract "
                                f"(`{_clip(a[i], 50)}`): an old contract entry is not extended")
    units_by_box: dict[tuple, tuple[Layer | Group, list[Unit]]] = {}
    blanks, kept = [], []
    mentioned = Mentions(old_readme)            # only the old README: no added line makes an id mentioned
    for i, j1, j2 in blocks:
        s, e = _content(b, j1, j2)
        if s == e:
            blanks.append((i, j1))
            continue
        kept.append(i)
        # under a heading of contracts or gaps nothing is added; a subsection after it, at its level or above (below the
        # list's heading and not above its highest subsections: `listed`), is one of the list's own
        c = contract(i - 1)
        if c and not ((m := HEADING.match(b[s])) and len(m.group(1)) <= c[2] and not any(a[k].strip()
                                                                                       for k in range(i, c[1]))):
            out.problems.append(f"{where} line {s + 1}: `{_clip(b[s])}` added under `{_clip(c[3], 50)}`: {shut(c)}")
            continue
        # lines that end with a blank line, after the blank line that ends a list (a `**Dependencies:**` paragraph),
        # are the same lines read one line up: a paragraph of the list
        li = i - 1 if listed(i) is None and i and not a[i - 1].strip() and not b[j2 - 1].strip() \
            and listed(i - 1) is not None else i
        # the lines of the list end at a heading it does not hold, or at a label that opens a new unit after the block a
        # label opens; from there on, lines that open a unit of the layer are judged as a new unit
        opening = {u.start for u in new.units} if old.layer_at(i) is not None else set()
        own = listed(li) is not None and listed(li)[4]
        cut = next((k for k in range(s, e) if (h := HEADING.match(b[k])) and not listed(li, len(h.group(1)))
                    or own and k in opening), e)
        if cut > s and listed(li) is not None:
            added += [(k, b[k]) for k in range(s, cut)]
            out.listed += sum(bool(b[k].strip()) for k in range(s, cut))
            out.lines += [(k + 1, "", b[k], len(b[k]), named(listed(li))) for k in range(s, cut) if b[k].strip()]
            if s == j1 and i - 1 in contracts and not (HEADING.match(b[s]) or LIST_ITEM.match(b[s])
                                                       or b[s].lstrip().startswith("|")):
                out.problems.append(f"{where} line {s + 1}: added under an old entry that states a contract "
                                    f"(`{_clip(a[i - 1], 50)}`): an old contract entry is not extended")
            if cut < e and cut not in opening:
                out.problems.append(f"{where} line {cut + 1}: `{_clip(b[cut])}` added after the lines of a list of the "
                                    f"supplier ({ADDITION_RULE}); this line is neither")
            if cut == e or cut not in opening:
                continue
            s = cut                             # the new unit after the list's lines, judged as one
        if e - s == 1 and LIST_ITEM.match(b[s]) and not _opens_item(b[s]) and any(h < i <= end for h, end in contents):
            out.contents += 1
            added.append((s, b[s]))
            out.lines.append((s + 1, "contents", b[s], len(b[s]), "the contents"))
            continue
        added += [(k, b[k]) for k in range(s, e)]
        layer = old.layer_at(i)
        units = [u for u in new.units if s <= u.start < e]
        if layer is None:
            out.problems.append(f"{where} lines {s + 1}–{e}: `{_clip(b[s])}` added outside the layers and the lists of "
                                f"the supplier ({ADDITION_RULE}); this line is neither")
            continue
        group = layer.group_at(i)
        box = group or layer                   # the unit ends the group it stands in, else the layer
        outer = _closing_box(layer, i, group.level) if group is not None and not group.flat else None
        if outer is not None and units and units[0].kind == outer.form[0]:
            box, group = outer, None           # a unit at the level of the group that ends the layer
        if not units or units[0].start != s:
            out.problems.append(_outside_units(where, s, e, b, box, units))
            continue
        problems = _coverage(where, b, s, e, units, old.lines, _resume(a, i))
        if problems:
            out.problems += problems
            continue
        name = box.title or "the README"
        if i < box.tail:
            after = next((x for x in box.units if x.start >= _resume(a, i)), None)
            out.problems.append(f"{where}: the added unit {units[0].name} stands in the middle of `{name}`"
                                + (f" (before {after.name})" if after else " (inside its opening text)")
                                + ": an addition goes at the end of the "
                                + ("group" if group else "layer") + ", right after its last unit")
            continue
        closing = next((k for k in range(box.tail, i) if a[k].strip()), None)
        if closing is not None:
            out.problems.append(f"{where}: the added unit {units[0].name} stands after line {closing + 1} of `{name}` "
                                f"(`{_clip(a[closing])}`), which follows the "
                                + ("group's" if group else "layer's") + " last unit: an addition goes right "
                                "after the last unit, before what closes the " + ("group" if group else "layer"))
            continue
        labels = _prerequisite_labels(old.lines, layer.units)
        for u in units:
            # after the units of a group that ends the layer, a unit at the group's level ends the layer
            ubox = outer if outer is not None and u.kind == outer.form[0] else box
            in_group = isinstance(ubox, Group) and ubox is not outer
            kind, deco, marker = ubox.form
            uname, label = ubox.title or "the README", f"{where}: the added unit {u.name}"
            if (u.kind, u.marker if u.kind == "bullet" else "") != (kind, marker if kind == "bullet" else ""):
                out.problems.append(f"{label} is one of {u.form}, and the units of `{uname}` are "
                                    f"{form_name(kind, deco, marker)}: a new unit takes the form of the "
                                    + ("group's" if in_group else "layer's") + " last unit")
            elif u.deco != deco:
                out.problems.append(f"{label} writes its id {'with' if u.deco else 'without'} `§`, and the units of "
                                    f"`{uname}` {'with' if deco else 'without'} it")
            out.problems += _unit_problems(label, new.lines, u, labels, ubox)
            out.problems += _deeper_headings(label, old, new, u)
            units_by_box.setdefault((layer.start, ubox.start if ubox is not layer else -1, getattr(ubox, "id", "")),
                                    (ubox, []))[1].append(u)
            out.units.append(u)
    out.problems += _blank_lines(where, a, blanks, kept)
    out.problems += _numbering(where, old, units_by_box.values(), mentioned)
    if out.contents > max(1, len(out.units)):
        out.problems.append(f"{where}: {out.contents} lines added to the contents, for {len(out.units)} new units")
    found = _added_text_problems(where, b, added)
    out.problems += found
    out.problems += [f"{where} line {g.line}: the addition introduces a supplier gap in the supplier (`{_clip(g.key, 60)}`): "
                     "a supplier addition states what it adds and leaves no gap (state what it needs, here or in "
                     "its own supplier, and cite it)" for g in new_gaps(old_readme, new_readme)[0]
                     if not any(p.startswith(f"{where} line {g.line}:") for p in out.problems)]
    out.problems += _lean_part(out, folder, old_lean, new_lean)
    out.lines.sort()
    return out


def _numbering(where: str, old: Outline, added, mentioned: Collection[str] = ()) -> list[str]:
    """The ids of the units added to each layer or group: from its last unit on, each the next free id
    (`next_free`) or a later free one when every free id it skips is one the old README mentions
    (`candidates`, `Mentions`), or the lettered one when the plain id after the last unit is taken
    (`lettered`); in a layer with no unit, the first id of the README's numbering (`first_id`) or none; in
    a layer of titled units, no id and a title the README does not have."""
    problems, titles = [], old.titles()
    for box, units in added:
        name = box.title or "the README"
        first = first_id(old, box) if isinstance(box, Layer) and not box.units else ""
        if not box.numbered and not (first and any(u.id for u in units)):
            for u in units:
                if u.id:
                    problems.append(f"{where}: the added unit {u.id} carries an id, and the units of `{name}` carry "
                                    "none: a new unit there is identified by its title")
                elif title_key(u.title) in titles:
                    problems.append(f"{where}: the added unit `{u.title}` has a title the README has already: a unit "
                                    "with no id is identified by its title")
                titles.add(title_key(u.title))
            continue
        taken, last, want, wrong, letters = old.taken(), (box.units[-1].id if box.numbered else ""), [], False, []
        for u in units:
            ids = candidates(last, taken, mentioned, first)
            letter = lettered(last, taken) if last else ""
            good = bool(u.id) and (u.id in ids or u.id == letter)
            if not good and _letter(u.id) and not letter:
                letters.append(f"{where}: the added unit {u.id} of `{name}` carries a lettered id, and {ids[0]}, the "
                               f"next plain id there, is free: number it {ids[0]}")
            shown = ids if len(ids) <= 3 else [f"{ids[0]} to {ids[-1]}"]
            want.append(" or ".join(dict.fromkeys(x for x in (*shown, letter) if x)))
            wrong = wrong or not good
            last = u.id if good else ids[-1]
            taken.add(last)
        if letters:
            problems += letters
        elif wrong:
            problems.append(f"{where}: the units added to `{name}` are numbered "
                            f"{', '.join(u.id or '(none)' for u in units)}, not {', '.join(want)} (the next free ids "
                            "there in the README's numbering; a free id is skipped only when the README mentions it)")
    return problems


def _blank_lines(where: str, a: list[str], blanks: list[tuple[int, int]], kept: list[int]) -> list[str]:
    """The blank lines added on their own (`blanks`: (old index, new line)): each is part of an addition
    only when it stands beside another added block (only blank old lines between); elsewhere it changes
    the old text."""
    problems = []
    for i, j in blanks:
        lo, hi = i, i
        while lo > 0 and not a[lo - 1].strip():
            lo -= 1
        while hi < len(a) and not a[hi].strip():
            hi += 1
        if not any(lo <= k <= hi for k in kept):
            problems.append(f"{where} line {j + 1}: a blank line added between lines {lo} and {hi + 1} of the "
                            "supplier (an addition adds whole new units; a blank line elsewhere changes the old text)")
    return problems


def _deeper_headings(label: str, old: Outline, new: Outline, u: Unit) -> list[str]:
    """The headings inside a new unit: each of a level that a unit of the supplier holds one at."""
    def inside(o: Outline, unit: Unit) -> list[Item]:
        return [x for x in o.items if x.kind == "heading" and unit.start < x.line < unit.end]
    levels = {x.level for unit in old.units if unit.kind == u.kind for x in inside(old, unit)}
    return [f"{label} holds a `{'#' * x.level}` heading (`{_clip(x.text, 40)}`), and no unit of the supplier holds "
            "one: a new unit is one statement in the supplier's form" for x in inside(new, u) if x.level not in levels]


def _outside_units(where: str, s: int, e: int, b: list[str], layer: Layer | Group, units: list[Unit]) -> str:
    """Why the added lines `[s, e)` are no new unit of `layer` (a layer, or a group of one)."""
    kind, deco, marker = layer.form
    name = layer.title or "the README"
    first = sectiontags.strip_tags(b[s])
    why = ""
    if h := HEADING.match(first):
        level, (_d, uid, _t) = len(h.group(1)), split_id(h.group(2) or "")
        if f"h{level}" != kind:
            why = f"a `{'#' * level}` heading, and the units of `{name}` are {form_name(kind, deco, marker)}"
        elif not uid and layer.numbered:
            why = f"a heading with no id, and the units of `{name}` carry ids"
    elif lm := LABEL.match(first):
        got = "bullet" if lm.group("marker") else "label"
        if got != kind:
            why = f"one of {form_name(got, '', lm.group('marker') or '')}, and the units of `{name}` are " \
                  f"{form_name(kind, deco, marker)}"
        elif not split_id(lm.group("text"))[1] and layer.numbered:
            why = f"a label with no id, and the units of `{name}` carry ids"
    if not why and units:
        why = f"they come before the new unit {units[0].name}"
    return (f"{where} lines {s + 1}–{e}: added lines outside a new unit" + (f" ({why})" if why else "")
            + f": `{_clip(b[s])}`; {ADDITION_RULE}; this line is neither")


def _coverage(where: str, b: list[str], s: int, e: int, units: list[Unit], old: list[str], resume: int) -> list[str]:
    """Every non-blank line of `[s, e)` inside one of the new `units`, and the last one ending where the old
    text resumes (old line `resume`), not running into it."""
    for x, y in zip(units, units[1:]):
        stray = [k for k in range(x.end, y.start) if b[k].strip()]
        if stray:
            return [f"{where} lines {stray[0] + 1}–{y.start}: added between the new units {x.name} and {y.name}, "
                    f"outside both: `{_clip(b[stray[0]])}`"]
    last = units[-1]
    if last.end > e:
        text = old[resume] if resume < len(old) else ""
        return [f"{where}: the added unit {last.name} runs into line {resume + 1} of the supplier (`{_clip(text)}`): "
                "a new unit ends where the old text resumes, at a heading, the next unit or the end of the layer"]
    if last.end < e:
        return [f"{where} lines {last.end + 1}–{e}: added after the new unit {last.name} and outside it: "
                f"`{_clip(b[_content(b, last.end, e)[0]])}`"]
    return []


def _unit_problems(label: str, lines: list[str], u: Unit, labels: dict[str, str], layer: Layer | Group) -> list[str]:
    """What a new unit lacks: a title, a statement, and its needs line: `*Needs:*`, or a label its layer's units
    write for what they rest on (`labels`: `_prerequisite_labels`, compared by `_label_key`). No other
    labelled line is demanded: a record line (`*In Tau Ceti:*`, `*Lean:*`, `*Origin:*`) is never one a new
    unit owes, and its sources are the review's matter."""
    out = []
    body = lines[u.start + 1:u.end]
    rest = ""
    if u.kind in ("label", "bullet") and (m := LABEL.match(sectiontags.strip_tags(lines[u.start]))):
        rest = m.group("rest")
    if not u.title and (not layer.units or layer.units[-1].title or not u.id):
        out.append(f"{label} has no title")
    said = re.split(rf"\*{NEEDS_WORD}\b|\*\*{NEEDS_WORD}\b|_{NEEDS_WORD}\b", rest)[0].strip(" .") if rest else ""
    if not said and not any(line.strip() and not FIELD.match(line) and not NEEDS.search(line)
                            and not set(_labels([line])) & set(labels) for line in body):
        out.append(f"{label} states nothing (a unit states its statement)")
    if not {"need", *labels} & set(_labels([rest, *body])):
        out.append(f"{label} has no `*Needs:*` line" + "".join(
            f" (nor `{x}`, the line its layer's units write for what they rest on)" for x in list(labels.values())[:1]))
    return out


# --- the supplier's Lean file ----------------------------------------------------------------------------

LEAN_DECLARATION = re.compile(r"(?:@\[[^\]]*\][ \t]*)*"
                              r"(?:(?:private|protected|noncomputable|nonrec|partial|unsafe|public)[ \t]+)*"
                              r"(?:theorem|lemma|def|abbrev|structure|class|instance|inductive|opaque|example)\b")
LEAN_ATTRIBUTES = re.compile(r"(?:@\[[^\]]*\][ \t]*)+$")
LEAN_INSIDE = re.compile(r"(?:\||deriving\b|where\b|termination_by\b|decreasing_by\b|with\b)")
LEAN_REFUSED = re.compile(r"(?P<word>variable|include|omit|open|namespace|section|end|axiom|set_option|attribute"
                          r"|macro_rules|macro|notation3|notation|infixl|infixr|infix|prefix|postfix|syntax|elab_rules"
                          r"|elab|irreducible_def|suppress_compilation|assert_not_exists|library_note|erase_aux_lemmas"
                          r"|universe|local|scoped|export|mutual|initialize|builtin_initialize"
                          r"|noncomputable[ \t]+section|run_cmd|run_elab|run_meta|run_tac|declare_\w+|register_\w+"
                          r"|deriving[ \t]+instance|unseal|seal|alias|add_decl_doc|compile_inductive|simproc|dsimproc"
                          r"|#\w+)\b")
# What may stand before a command's keyword: attributes and modifiers (`@[simp] private axiom` is an `axiom`).
LEAN_MODIFIERS = re.compile(r"(?:@\[[^\]]*\][ \t]*|(?:private|protected|noncomputable|nonrec|partial|unsafe|public)[ \t]+)*")
LEAN_RULE = ("an addition to Suggested.lean adds whole declarations at the end of the file or of a namespace or "
             "section body, and imports in the header (no variable, include, open, namespace or section, end, axiom, "
             "set_option, attribute, macro, notation, syntax or elaborator, alias, `run_cmd` or other command, at the "
             "margin or indented, after any attribute or modifier)")
# `open Foo in` scopes a namespace to the one declaration or term after it: no command of its own.
LEAN_OPEN_IN = re.compile(r"open\b.*\bin\b")


def _command(line: str) -> str:
    """A Lean line from its command's keyword on: its indentation, attributes and modifiers set aside."""
    line = line.strip()
    return line[LEAN_MODIFIERS.match(line).end():]


def _opens_declaration(line: str) -> bool:
    from .gates import IMPORT_LINE
    return bool(LEAN_DECLARATION.match(line) or LEAN_ATTRIBUTES.match(line.strip()) or line.startswith("/--")
                or IMPORT_LINE.match(line))


def lean_addition_problems(old: str, new: str, where: str = "Suggested.lean") -> list[str]:
    """Why `new` is not `old` with whole declarations added at the end of the file or of a namespace or
    section body, and import lines in its header: a line changed or removed, an import added after the
    header, added lines in the middle of the file, or lines that are no declaration (`LEAN_REFUSED`)."""
    from .gates import IMPORT_LINE, lean_header_end, strip_lean_comments
    a, b = old.split("\n"), new.split("\n")
    blocks, problems, _extended = insertions(a, b, where, starts=_opens_declaration)
    code_old, code_new = strip_lean_comments(old).split("\n"), strip_lean_comments(new).split("\n")
    end = lean_header_end("\n".join(code_old))
    header = (end - 1) if end is not None else len(a)          # 0-based line of the first command after it
    for i, j1, j2 in blocks:
        s, e = _content(b, j1, j2)
        if s == e:
            continue
        if i <= header and all(IMPORT_LINE.match(line) or not line.strip() for line in code_new[s:e]):
            continue
        if any(IMPORT_LINE.match(line) for line in code_new[s:e]):
            problems.append(f"{where} line {s + 1}: an import added outside the header")
            continue
        k = _resume(code_old, i)
        if k < len(a) and not re.match(r"end\b", code_old[k]):
            problems.append(f"{where} lines {s + 1}–{e}: added in the middle of the file, before line {k + 1} "
                            f"(`{_clip(a[k])}`): {LEAN_RULE}")
            continue
        # Lean reads a command wherever it starts, at the margin or indented after a declaration's body.
        refused = next(((k, m) for k in range(s, e) if (m := LEAN_REFUSED.match(_command(code_new[k])))
                        and not LEAN_OPEN_IN.match(_command(code_new[k]))), None)
        if refused:
            k, m = refused
            problems.append(f"{where} line {k + 1}: `{m.group('word')}` added: {LEAN_RULE}")
            continue
        top = [line for line in code_new[s:e] if line.strip() and line[:1] not in (" ", "\t")]
        for n, line in enumerate(top):
            if not (LEAN_DECLARATION.match(line) or LEAN_ATTRIBUTES.match(line.strip())
                    or (n and LEAN_INSIDE.match(line))):
                problems.append(f"{where} lines {s + 1}–{e}: `{_clip(line)}` starts no declaration: {LEAN_RULE}")
                break
        else:
            if not top or not LEAN_DECLARATION.match(top[0]) and not LEAN_ATTRIBUTES.match(top[0].strip()):
                problems.append(f"{where} lines {s + 1}–{e}: added lines that are no whole declaration: {LEAN_RULE}")
    return problems


def lean_gate_problems(old: str, new: str, where: str = "Suggested.lean") -> list[str]:
    """What the gate's text checks of a `Suggested.lean` (`gates.lean_text_hits`) find in `new` and not in
    `old`: the supplier's file is held to them as the roadmap's own is."""
    from . import gates
    before = Counter((k, _hit_key(h.text)) for k, hits in gates.lean_text_hits(old).items() for h in hits)
    out = []
    for k, hits in gates.lean_text_hits(new).items():
        for h in hits:
            if before[(k, _hit_key(h.text))] > 0:
                before[(k, _hit_key(h.text))] -= 1
            else:
                out.append(f"{where} line {h.line}: {k}: `{_clip(h.text)}` ({gates.GATE_RULES.get(k, k)})")
    return out


def _hit_key(text: str) -> str:
    """A hit's text with the line numbers it names set aside: a hit the old file had stays the same hit when
    an added import moves the lines it names."""
    return re.sub(r"\blines? \d+(?:[–-]\d+)?", "line", text)


def _lean_part(out: Addition, folder: str, old_lean: str | None, new_lean: str | None) -> list[str]:
    lean_where = f"{folder}/Suggested.lean" if folder else "Suggested.lean"
    if new_lean is not None and new_lean != (old_lean or ""):
        if old_lean is None:
            return [f"{lean_where}: new in the supplier (an addition adds a signature only where the supplier's "
                    "sections carry them)"]
        out.lean = True
        problems = lean_addition_problems(old_lean, new_lean, lean_where)
        problems += [] if problems else lean_gate_problems(old_lean, new_lean, lean_where)
        if not out.units:
            problems.append(f"{lean_where}: declarations added with no new unit in README.md")
        return problems
    if new_lean is None and old_lean is not None:
        return [f"{folder + '/' if folder else ''}Suggested.lean: removed"]
    return []


# --- supplier gaps -------------------------------------------------------------------------------------

GAP_TOKEN = re.compile(r"\bgap:([A-Za-z0-9](?:[\w.-]*[A-Za-z0-9_])?)")
MUST_PROVIDE = re.compile(r"\bWhat\s+[`*_]*(?P<supplier>[A-Z][\w/]*)[`*_]*\s+must\s+provide\b")
SUPPLIER_SECTION = re.compile(r"^##[ \t]+Exact supplier contracts\b", re.IGNORECASE)
GAP_HEADING = re.compile(r"\bgaps?\b|must provide|to be provided", re.IGNORECASE)


# An entry with no slug whose words match an entry of the base this much (`difflib` ratio) is that entry,
# reworded or re-wrapped; below it, another entry, a new gap.
GAP_SIMILAR = 0.5


@dataclass(frozen=True)
class Gap:
    key: str            # `gap:<slug>`; else `What <S> must provide #<k>` or `<subsection> #<k>`, by order
    line: int           # 1-based
    text: str
    words: tuple[str, ...] = ()     # an entry with no slug: the words of what it asks for

    @property
    def group(self) -> str:
        """The supplier or the subsection an entry with no slug stands under (its key without its rank)."""
        return self.key.rsplit(" #", 1)[0]


def _code_lines(lines: list[str]) -> set[int]:
    """The lines (0-based) of a README's code fences, the fences included, as CommonMark reads them (`_hidden`: a
    fence opened in a list item ends with the item; a line that opens with a code span is none)."""
    return {k for k, (how, _start) in _hidden(lines).items() if how == "code"}


def readme_gaps(text: str) -> list[Gap]:
    """The supplier gaps a README declares, each once: every `gap:<slug>` token, every `What <Supplier>
    must provide` line with no slug, and every list item with no slug of a subsection of `## Exact supplier
    contracts` whose heading names gaps or what a supplier must provide. Read without section tags and
    outside code fences. An entry with no slug is keyed by its supplier (or subsection) and its rank there,
    and carries the words of what it asks for (the entry with its continuation lines, after `must provide
    (...):`), by which `new_gaps` tells a reworded entry from another one."""
    found: dict[str, Gap] = {}
    ranks: dict[str, int] = {}
    lines = sectiontags.strip_tags(text or "").split("\n")
    code = _code_lines(lines)
    in_suppliers, gaps_heading = False, ""
    for k, line in enumerate(lines):
        if k in code:
            continue
        n = k + 1
        h = HEADING.match(line)
        if h and len(h.group(1)) <= 2:
            in_suppliers, gaps_heading = bool(SUPPLIER_SECTION.match(line)), ""
        elif h and in_suppliers:
            gaps_heading = " ".join((h.group(2) or "").split()) if GAP_HEADING.search(h.group(2) or "") else ""
        slugs = [s.rstrip(".") for s in GAP_TOKEN.findall(line)]
        for slug in slugs:
            found.setdefault(f"gap:{slug}", Gap(f"gap:{slug}", n, _clip(line)))
        if h or slugs or not line.strip():
            continue
        if m := MUST_PROVIDE.search(line):
            group = f"What {m.group('supplier')} must provide"
        elif gaps_heading and LIST_ITEM.match(line):
            group = gaps_heading
        else:
            continue
        ranks[group] = ranks.get(group, 0) + 1
        key = f"{group} #{ranks[group]}"
        entry = [line]
        for more in lines[k + 1:]:
            if not more.strip() or HEADING.match(more) or LIST_ITEM.match(more) or MUST_PROVIDE.search(more):
                break
            entry.append(more)
        asked = " ".join(entry)
        if m:
            asked = re.sub(r"^[^:]*?:", "", asked[m.end():], count=1)
        found.setdefault(key, Gap(key, n, _clip(line), tuple(re.findall(r"[^\W_]+", asked.lower()))))
    return sorted(found.values(), key=lambda g: g.line)


def new_gaps(base: str | None, head: str) -> tuple[list[Gap], list[Gap]]:
    """(the gaps `head` declares that `base` does not, the gaps both declare): what a change introduces
    and what it inherits. A base of None (no README there) declares nothing. A gap with a slug is the same
    gap by its slug; an entry with no slug is the entry of the base under the same supplier (or
    subsection) whose words it matches best, when they match by `GAP_SIMILAR` at least (a reworded or
    re-wrapped entry), each entry of the base matched once: an entry swapped for another counts."""
    old = readme_gaps(base or "")
    slugs = {g.key for g in old if g.key.startswith("gap:")}
    pool: dict[str, list[Gap]] = {}
    for g in old:
        if not g.key.startswith("gap:"):
            pool.setdefault(g.group, []).append(g)
    introduced, inherited = [], []
    for g in readme_gaps(head):
        if g.key.startswith("gap:"):
            (inherited if g.key in slugs else introduced).append(g)
            continue
        candidates = pool.get(g.group, [])
        best = max(candidates, key=lambda x: _similar(x.words, g.words), default=None)
        if best is not None and _similar(best.words, g.words) >= GAP_SIMILAR:
            candidates.remove(best)
            inherited.append(g)
        else:
            introduced.append(g)
    return introduced, inherited


def _similar(a: tuple[str, ...], b: tuple[str, ...]) -> float:
    return difflib.SequenceMatcher(None, a, b, autojunk=False).ratio() if a or b else 1.0


def inherited_note(inherited: list[Gap], listed: int = 12) -> str:
    """`3 supplier gaps inherited from main: gap:a, gap:b, ...` ('' when there are none)."""
    if not inherited:
        return ""
    names = [g.key if g.key.startswith("gap:") else f"line {g.line}" for g in inherited]
    more = f", and {len(names) - listed} more" if len(names) > listed else ""
    return (f"{len(inherited)} supplier gap{'s' if len(inherited) != 1 else ''} inherited from main: "
            + ", ".join(names[:listed]) + more)


# --- citations of a supplier's sections ------------------------------------------------------------------

# What stands between a roadmap's name and the section sign of a citation of it: emphasis, a closing bracket
# (`[Widgets] §2.1`), a possessive, a layer (`Widgets Layer 2 §2.1`, `Widgets CL2, §2.1`), and a space, a line
# end, a table's cell boundary, `(`, `—`, `–`, `:` or `,`; emphasis may open before the section sign.
CITE_GLUE = (r"[`*_\]]*(?:['’]s)?(?:[ \t]+(?:Layers?[ \t]+[A-Za-z0-9][\w.\-–]*?|[A-Z]{1,4}\d[\w.]*?)[.,:]?(?=\s))?"
             r"(?:[ \t]*[—–:(,|][ \t]*(?:\n[ \t]*)?|[ \t]*\n[ \t]*(?:[-*+>][ \t]+)?|[ \t]+)")
CITED_ID = re.compile(r"[`*_]*§{1,2}[ \t]?(?P<id>[A-Za-z0-9](?:[A-Za-z0-9.:/\-′]*[A-Za-z0-9′])?)")
LIST_GAP = re.compile(r"(?:\s*,\s*(?:and\s+)?|\s+and\s+|\s*–\s*|\s*;\s*)(?=§|[A-Za-z0-9])")
NEXT_ID = re.compile(r"§{0,2}[ \t]?(?P<id>[A-Za-z0-9](?:[A-Za-z0-9.:/\-′]*[A-Za-z0-9′])?)")


# A section id cited with no section sign: one that opens with a letter and holds a digit (`AL.0.3.8`, `SR.5.1`,
# `AS-B11`, `GS0`), as the roadmaps whose ids open with a letter write them, on the roadmap's line or the next.
BARE_ID = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[.:/\-][A-Za-z0-9]+)*['′]?")
BARE_GLUE = r"[`*_\]]*(?:['’]s)?(?:[ \t]*[—–:(,|][ \t]*|[ \t]*\n[ \t]*(?:[-*+>][ \t]+)?|[ \t]+)[`*_]*"


def _bare(uid: str) -> bool:
    """Whether `uid`, cited with no section sign, is a section id (`BARE_ID`, and an id as `split_id` reads one)."""
    return BARE_ID.fullmatch(uid) is not None and ID_END.search(uid) is not None and re.search(r"\d", uid) is not None \
        and sum(c.isalpha() for c in re.match(r"\D*", uid).group(0)) <= MAX_PREFIX_LETTERS


def cited_ids(text: str, supplier: str) -> list[tuple[int, int, str]]:
    """(start, end, id) of every section id `text` cites of the roadmap `supplier` (its last path
    component, with or without its family's path before it: `Family/Widgets §1.3`): `Widgets §1.3`,
    `` `Widgets` §1.3 ``, `[Widgets] §1.3`, `Widgets **§1.3**`, the name at a line's end and `§1.3` on the
    next, `Widgets Layer 1 §1.3`, `Widgets CL2, §1.3`, `Widgets (§1.3`, `Widgets — §1.3`, `Widgets: §1.3`,
    `| Widgets | §1.3 |` in a table, and each id of a list after one section sign (`Widgets §1.2, §1.3`,
    `Widgets §§1.2 and 1.4`, `Widgets §1.2–1.4`, its two ends); and an id that opens with a letter cited with
    no section sign (`Widgets AL.0.3.8`, `Widgets SR.0–SR.4`, `Widgets ALS.F.1 and ALS.0.1`: `_bare`)."""
    leaf = supplier.rsplit("/", 1)[-1]
    out = []
    for m in re.finditer(rf"(?<!\w){re.escape(leaf)}(?:{CITE_GLUE}(?=[`*_]*§)|{BARE_GLUE}(?=[A-Za-z]))", text or ""):
        first = CITED_ID.match(text, m.end()) or NEXT_ID.match(text, m.end())
        if not first or (not text[m.end():first.start("id")].count("§") and not _bare(first.group("id"))):
            continue
        sign = "§" in text[m.end():first.start("id")]
        out.append((first.start("id"), first.end("id"), first.group("id")))
        pos = first.end()
        while (gap := LIST_GAP.match(text, pos)) and (more := NEXT_ID.match(text, gap.end())):
            if not re.search(r"\d", more.group("id")) or not (sign or "§" in more.group(0) or _bare(more.group("id"))):
                break
            out.append((more.start("id"), more.end("id"), more.group("id")))
            pos = more.end()
    return out


def cites(readme: str, supplier: str, unit_id: str) -> bool:
    """Whether the README cites `<supplier> §<id>` (a list of sections after one `§` counts)."""
    return any(i == unit_id for _s, _e, i in cited_ids(sectiontags.strip_tags(readme or ""), supplier))


def cites_title(readme: str, supplier: str, title: str) -> bool:
    """Whether a line of the README names `supplier` and the title of one of its units (a unit with no id)."""
    leaf, key = supplier.rsplit("/", 1)[-1], title_key(title)
    return any(re.search(rf"(?<![\w/]){re.escape(leaf)}\b", line) and key in title_key(line)
               for line in sectiontags.strip_tags(readme or "").split("\n"))


def rewrite_citations(text: str, supplier: str, ids: dict[str, str]) -> str:
    """`text` with each cited id of `supplier` that `ids` maps replaced by its image, all at once (`1.3` ->
    `1.4` and `1.4` -> `1.5` never chain)."""
    spans = [(s, e, ids[i]) for s, e, i in cited_ids(text, supplier) if ids.get(i, i) != i]
    for s, e, new in reversed(spans):
        text = text[:s] + new + text[e:]
    return text


# --- an addition as a package keeps it, and its application ----------------------------------------------

RECORDS = "additions.json"          # in the package folder: {"additions": [{slug, supplier, layer, group, id, title}]}
FOLDER = "additions"                # <package>/additions/<slug>.md (the unit), <slug>.lean (its declarations)
RECORD_KEYS = ("slug", "supplier", "id", "title")
SLUG = re.compile(r"[A-Za-z0-9][\w.-]*")


def read_records(pkg: Path) -> tuple[list[dict], list[str]]:
    """The package's records of what it added, and why the file cannot be read (none when it is absent).
    A record names `slug`, `supplier`, `id` and `title`, `layer` (the layer of the supplier it joins, '' for
    a supplier with no layer) and, in a layer of numbered groups, `group` (the group it ends: its heading's
    text or its id; '' when the unit's id tells it, or for the end of the layer)."""
    path = Path(pkg) / RECORDS
    if not path.is_file():
        return [], []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        return [], [f"{RECORDS}: {exc}"]
    items = data.get("additions") if isinstance(data, dict) else None
    if not isinstance(items, list):
        return [], [f"{RECORDS}: an object with a list `additions`"]
    good, problems = [], []
    for k, item in enumerate(items, 1):
        if not isinstance(item, dict) or any(not str(item.get(key) or "").strip() for key in RECORD_KEYS):
            problems.append(f"{RECORDS}: entry {k} names each of {', '.join(RECORD_KEYS)}")
        elif not SLUG.fullmatch(str(item["slug"]).strip()):
            problems.append(f"{RECORDS}: entry {k}: the slug `{_clip(str(item['slug']), 40)}` is letters, digits, "
                            "`.`, `_` and `-`")
        else:
            good.append({**{key: str(item[key]).strip() for key in RECORD_KEYS},
                         "layer": str(item.get("layer") or "").strip(), "group": str(item.get("group") or "").strip()})
    return good, problems


def own_record(record: dict, name: str) -> bool:
    """Whether a record names a section of the roadmap itself (its supplier is the roadmap)."""
    return record["supplier"] in (name, name.rsplit("/", 1)[-1])


def supplier_folder(active: Path, name: str) -> str | None:
    """The folder of the roadmap `name` under the active directory `active` of a checkout, relative to it
    (`Name`, or `Family/Name` for a nested one), or None when it has no README there."""
    if (Path(active) / name / "README.md").is_file():
        return name
    leaf = name.rsplit("/", 1)[-1]
    found = sorted(p.parent.relative_to(active).as_posix() for p in Path(active).glob(f"*/**/{leaf}/README.md"))
    return found[0] if found else None


@dataclass
class Applied:
    readme: str                   # the supplier's README with the unit
    lean: str | None              # its Suggested.lean with the declarations
    unit: Unit | None             # the unit as it stands there
    ids: dict[str, str] = field(default_factory=dict)      # the id the unit's text carries -> the id it takes
    inserted: bool = False        # False: the unit was there already
    problems: list[str] = field(default_factory=list)


LAYER_IDENT = re.compile(r"(?P<word>Layer|Lane|Part|Stage|Milestone)\s+(?P<id>[A-Za-z0-9][\w.\-]*?)[.:—–,]?(?=\s|$)"
                         r"|(?P<label>[A-Z]{0,4}\d+[a-z]?(?:\.\d+)*)[.:—–,](?:\s|$)")


def layer_ident(title: str) -> str:
    """The identifier a layer's heading opens with (`Layer 3`, `B4`), lower-cased; '' when it has none."""
    m = LAYER_IDENT.match(" ".join(re.sub(r"[*_`]", "", sectiontags.strip_tags(title or "")).split()))
    if not m:
        return ""
    return f"{m.group('word')} {m.group('id')}".lower() if m.group("word") else m.group("label").lower()


def find_layer(o: Outline, layer: str, uid: str = "") -> tuple[Layer | None, str]:
    """The layer of `o` a record names (its heading's text, as the package wrote it), and why there is none.
    The heading's text first; when main has reworded it, the layer with the same identifier (`Layer 3`,
    `B4.`); when several layers have it, the one whose numbering the unit's id `uid` goes on with."""
    same = [x for x in o.layers if x.title.strip() == layer.strip()] or \
        [x for x in o.layers if layout.title_key(x.title) == layout.title_key(layer)]
    if not same and layer_ident(layer):
        same = [x for x in o.layers if layer_ident(x.title) == layer_ident(layer)]
    if len(same) > 1 and NUMBERED.fullmatch(uid or ""):
        head = NUMBERED.fullmatch(uid).group("head")
        same = [x for x in same if x.numbered and NUMBERED.fullmatch(x.units[-1].id)
                and NUMBERED.fullmatch(x.units[-1].id).group("head") == head] or same
    if not same:
        return None, (f"the supplier has no layer `{_clip(layer, 60)}` (an addition joins a layer of the supplier as "
                      "it is on main)")
    if len(same) > 1:
        return None, (f"the supplier has {len(same)} layers headed `{_clip(layer, 60)}`, and the unit's id tells none "
                      "of them: give the unit the id of that layer's numbering")
    return same[0], ""


def find_group(layer: Layer, group: str, uid: str = "") -> tuple[Group | None, str]:
    """The group of `layer` a record names (`group`: its heading's text, or its id), and why there is none;
    when the record names none, the group whose numbering the unit's id `uid` goes on with and opens with the
    group's own id (`AL.0.3.8`: the group `AL.0.3` whose units are `AL.0.3.1`, ...), else None: the unit ends
    the layer."""
    if group.strip():
        key, gid = layout.title_key(group), split_id(group)[1] or group.strip()
        same = [g for g in layer.groups if g.title.strip() == group.strip() or layout.title_key(g.title) == key
                or g.id == gid]
        if not same:
            return None, (f"`{_clip(layer.title or 'the README', 60)}` has no group `{_clip(group, 60)}` (an addition "
                          "ends a group of the supplier as it is on main)")
        return max(same, key=lambda g: g.start), ""
    m = NUMBERED.fullmatch(uid or "")
    found = [g for g in layer.groups if m and g.numbered and (n := NUMBERED.fullmatch(g.units[-1].id))
             and n.group("head") == m.group("head") and re.match(rf"{re.escape(g.id)}[^\d]", uid)]
    return (max(found, key=lambda g: g.start) if found else None), ""


def accepted_ids(o: Outline, box: Layer | Group, mentioned: Collection[str]) -> list[str]:
    """The ids the checker takes for a unit added at the end of `box` (`_numbering`): `candidates` with the
    old README's `Mentions` (`mentioned`), and the lettered id when the plain id after the last unit is
    taken; [] when the units there carry no id."""
    first = first_id(o, box) if isinstance(box, Layer) and not box.units else ""
    if not box.numbered and not first:
        return []
    taken, last = o.taken(), (box.units[-1].id if box.numbered else "")
    letter = lettered(last, taken) if last else ""
    return candidates(last, taken, mentioned, first) + ([letter] if letter else [])


def _without_id(text: str, uid: str) -> str:
    """A unit's text with the id its first line carries taken out: the unit, whatever id it takes."""
    return text.replace(uid, "", 1) if uid else text


def apply_addition(readme: str, layer: str, text: str, lean: str | None = None, declarations: str = "",
                   where: str = "", group: str = "", base: str | None = None) -> Applied:
    """The supplier's README `readme` with the unit `text` added at the end of its layer `layer` (`find_layer`; ''
    for a README with no layer), or, in a layer of numbered groups (or of flat groups), at the end of the group
    `group` names (`find_group`; its own id tells it when `group` is ''): right after the last unit there (a layer
    with none: after its opening text), and, when its units carry ids, under the id `text` carries when the
    checker takes it there (`accepted_ids`, the supplier on main being `base`, else `readme`), else the
    worker's (`next_ids`: the next free id past those the supplier on main mentions as references, `referenced_ids`;
    for a layer with no unit, from the first id of the README's numbering), rewritten and mapped in `ids`;
    `declarations` appended to `lean` (its import lines into the header). A heading at the level of a group whose
    units end the layer (`### D7.8` after `### D7.7` holding `#### D7.7.6`) ends the layer at that level
    (`_closing_box`). A unit of that layer with the same title and text is the unit already applied: nothing
    changes. Refused, with nothing changed: a missing layer or group, a text that opens with no heading or label, a
    unit of another form than the last unit there, a unit with no id where the units carry ids (or one with an id
    where they carry none), and a text that, once inserted, is not read as a unit of that layer. A unit is never put
    in another group than its own."""
    where = where or "the unit"
    o = outline(readme)
    lines = [line.rstrip() for line in (text or "").strip("\n").split("\n")]
    head = _items(lines[:1])
    if not lines or not head:
        return Applied(readme, lean, None, problems=[f"{where}: does not open with a heading or a bold label (a unit)"])
    first = head[0]
    target, why = find_layer(o, layer, first.id)
    if target is None:
        return Applied(readme, lean, None, problems=[f"{where}: {why}"])
    grp, why = find_group(target, group, first.id)
    if why:
        return Applied(readme, lean, None, problems=[f"{where}: {why}"])
    box = grp or target
    if grp is None and first.kind == "heading":
        box = _closing_box(target, target.tail, first.level) or box
    mine = _without_id("\n".join(lines).strip(), first.id)
    for u in target.units:
        if _without_id("\n".join(o.lines[u.start:u.end]).strip(), u.id) == mine:
            return Applied(readme, lean, u, {first.id: u.id} if first.id and u.id else {})
    kind, deco, marker = box.form
    got = f"h{first.level}" if first.kind == "heading" else first.kind
    name = box.title or "the README"
    numbering = box.numbered or bool(first_id(o, target) if box is target and not target.units else "")
    expected = form_name(kind, deco, marker) + (" carrying an id" if box.numbered else " with a title and no id")
    problems = []
    if (got, first.marker if got == "bullet" else "") != (kind, marker if kind == "bullet" else ""):
        problems.append(f"{where}: the unit is one of {form_name(got, first.deco, first.marker)}, and the units of "
                        f"`{name}` are {form_name(kind, deco, marker)}: write it in that form")
    elif box.numbered and (not first.id or _is_range(first.id)):
        problems.append(f"{where}: the unit carries no id, and the units of `{name}` carry ids: a unit there is one "
                        f"of {expected}")
    elif not numbering and first.id:
        problems.append(f"{where}: the unit carries the id {first.id}, and the units of `{name}` carry none: a unit "
                        "there is identified by its title")
    if problems:
        return Applied(readme, lean, None, problems=problems)
    ids = {}
    known = readme if base is None else base
    if first.id and numbering and first.id not in accepted_ids(o, box, Mentions(known)):
        new_id = next_ids(o, box, 1, referenced_ids(known))[0]
        ids[first.id] = new_id
        lines[0] = lines[0].replace(first.id, new_id, 1)
    raw = readme.split("\n")
    at = box.tail
    raw[at:at] = [""] + lines + ([""] if at < len(raw) and raw[at].strip() else [])
    new_lean = lean
    if declarations.strip():
        if lean is None:
            problems.append(f"{where}: declarations for a supplier with no Suggested.lean")
        else:
            new_lean = _with_declarations(lean, declarations)
    found = next((u for x in outline("\n".join(raw)).layers if x.start == target.start for u in x.units
                  if u.start == at + 1), None)
    if found is None:
        return Applied(readme, lean, None, problems=[f"{where}: inserted at the end of `{name}`, the text is not read "
                                                     f"as a unit of that layer (a unit there is one of {expected})"])
    return Applied("\n".join(raw), new_lean, found, ids, True, problems)


def _with_declarations(lean: str, declarations: str) -> str:
    """`lean` with the import lines of `declarations` added after the last import of its header (those it
    lacks) and the rest appended at its end."""
    from .gates import IMPORT_LINE, header_last_line
    imports = [line.rstrip() for line in declarations.split("\n") if IMPORT_LINE.match(line)]
    rest = "\n".join(line for line in declarations.split("\n") if not IMPORT_LINE.match(line)).strip("\n")
    lines = lean.rstrip("\n").split("\n")
    have = {" ".join(line.split()) for line in lines}
    missing = [line for line in imports if " ".join(line.split()) not in have]
    if missing:
        at = header_last_line(lean)
        lines[at:at] = missing
    return "\n".join(lines) + ("\n\n" + rest if rest else "") + "\n"


@dataclass
class Carried:
    """A supplier the package adds to: its files on main, and with the package's additions."""
    folder: str
    supplier: str
    old_readme: str
    readme: str
    old_lean: str | None
    lean: str | None
    ids: dict[str, str] = field(default_factory=dict)       # the ids the package's units carry -> those they take
    units: dict[str, Unit] = field(default_factory=dict)    # slug -> the unit as it stands
    inserted: bool = False


def _read(path: Path) -> str | None:
    return path.read_text(encoding="utf-8") if path.is_file() else None


def apply_package(pkg: Path, name: str, active: Path,
                  records: list[dict] | None = None) -> tuple[dict[str, Carried], list[str]]:
    """Each supplier the package `pkg` (of the roadmap `name`) adds to, with its additions applied
    (`apply_addition`) to the supplier's files under `active` (main's, or a worktree's), and the problems:
    a supplier that is not a roadmap under `active`, a unit file missing, a layer missing, a record whose
    title is not its unit's, a supplier change that is not a supplier addition (`supplier_addition`)."""
    pkg = Path(pkg)
    if records is None:
        records = read_records(pkg)[0]
    carried: dict[str, Carried] = {}
    problems = []
    for r in records:
        if own_record(r, name):
            continue
        folder = supplier_folder(active, r["supplier"])
        if folder is None:
            problems.append(f"{RECORDS} {r['slug']}: {r['supplier']} is not a roadmap on main under the active "
                            "directory (a completed roadmap, or one still in a pull request, takes no addition): state "
                            "the statement in this roadmap, in a section of its own that says where it belongs")
            continue
        text = _read(pkg / FOLDER / f"{r['slug']}.md")
        if text is None:
            problems.append(f"{RECORDS} {r['slug']}: no {FOLDER}/{r['slug']}.md (the unit it adds)")
            continue
        if folder not in carried:
            old_readme = _read(Path(active) / folder / "README.md") or ""
            old_lean = _read(Path(active) / folder / "Suggested.lean")
            carried[folder] = Carried(folder, r["supplier"], old_readme, old_readme, old_lean, old_lean)
        c = carried[folder]
        res = apply_addition(c.readme, r["layer"], text, c.lean, _read(pkg / FOLDER / f"{r['slug']}.lean") or "",
                             where=f"{RECORDS} {r['slug']}", group=r.get("group", ""), base=c.old_readme)
        problems += res.problems
        if res.unit is None:
            if not res.problems:
                problems.append(f"{RECORDS} {r['slug']}: its unit is not applied to {r['supplier']}")
            continue
        c.readme, c.lean, c.inserted = res.readme, res.lean, c.inserted or res.inserted
        c.ids.update(res.ids)
        c.units[r["slug"]] = res.unit
        named = unit_name(sectiontags.strip_tags(res.readme).split("\n"), res.unit)
        if not _same_title(r["title"], named):
            problems.append(f"{RECORDS} {r['slug']}: its unit is titled `{named}`, not `{r['title']}`")
    for c in carried.values():
        if not c.inserted:
            continue
        found = supplier_addition(name, c.old_readme, c.readme, c.old_lean, c.lean, folder=c.folder)
        problems += [f"{FOLDER} for {c.supplier}: {p}" for p in found.problems]
        if found.ok and len(found.units) != len(c.units):
            problems.append(f"{FOLDER} for {c.supplier}: {len(found.units)} units added for {len(c.units)} records "
                            "(one record, and one file, for each unit)")
    return carried, problems


def unit_name(lines: list[str], u: Unit) -> str:
    """The title a record names a unit by: its title, or for a label that carries its id alone in bold
    (`**11.3** Sundial comparison. ...`) the phrase after the bold, up to its first full stop."""
    if u.title or u.kind not in ("label", "bullet"):
        return u.title
    m = LABEL.match(sectiontags.strip_tags(lines[u.start]))
    rest = (m.group("rest") if m else "").strip()
    return _title(re.split(r"(?<=[^\s.])\.(?:\s|$)", rest, maxsplit=1)[0])


def _same_title(recorded: str, found: str) -> bool:
    """Whether a record's title names the unit's (one contains the other, case and a final dot aside)."""
    a, b = title_key(recorded), title_key(found)
    return bool(a and b) and (a in b or b in a)


def package_problems(pkg: Path, name: str, plan: dict | None, active: Path) -> list[str]:
    """Under the "add" mode, why a package (`pkg`, roadmap `name`) leaves a gap: a gap in its README; a
    `gaps` entry of the accepted plan with no record; a record whose unit does not apply as a supplier
    addition to the supplier on main under `active` (`apply_package`), whose unit carries an id the end of
    its layer (or group) on main does not take (`accepted_ids`: the next id there, or one past ids the
    supplier mentions; another, an id the supplier has already among them, would be renumbered at the
    port, and with it every citation of the supplier's own section), or that the
    README does not cite (`<Supplier> §<the id its unit carries>`, or its title for a unit with no id); a
    record of a section of the roadmap itself that the README does not have (by title); a unit file no
    record names."""
    pkg = Path(pkg)
    readme = _read(pkg / "README.md") or ""
    problems = [f"README.md line {g.line}: a supplier gap (`{_clip(g.key, 60)}`): add the statement to its supplier "
                "as a new section, or state it here, and cite it" for g in readme_gaps(readme)[:12]]
    records, bad = read_records(pkg)
    problems += bad
    if not (pkg / RECORDS).is_file():
        problems.append(f"{RECORDS}: missing: a package records its supplier additions there (`{{\"additions\": []}}` "
                        "when it makes none)")
    slugs = {r["slug"] for r in records}
    for g in (plan or {}).get("gaps", []) if isinstance(plan, dict) else []:
        slug = str(g.get("slug") or g.get("id") or "") if isinstance(g, dict) else ""
        if slug and slug not in slugs:
            problems.append(f"design/plan.json gap {slug}: no supplier addition and no section of its own: write it "
                            f"as a new section of its supplier (or here) and record it in {RECORDS}; or, when it is "
                            f"stated already, cite what states it, remove the entry from `gaps` with the "
                            f"`gap:{slug}` prerequisites that name it, and name the entry and what states it in "
                            "the report")
    own = outline(readme)
    carried, found = apply_package(pkg, name, active, records)
    problems += found
    for r in records:
        if own_record(r, name):
            if not any(_same_title(r["title"], u.title) for u in own.units):
                problems.append(f"{RECORDS} {r['slug']}: README.md has no section titled `{r['title']}`")
            continue
        unit = next((c.units[r["slug"]] for c in carried.values() if r["slug"] in c.units), None)
        if unit is None:
            continue
        given = _read(pkg / FOLDER / f"{r['slug']}.md") or ""
        first = _items(given.strip("\n").split("\n")[:1])
        uid = first[0].id if first else ""
        leaf = r["supplier"].rsplit("/", 1)[-1]
        if uid and unit.id and uid != unit.id:
            where = (f"group `{r['group']}` of " if r.get("group") else "") + f"`{r['layer'] or 'the top level'}`"
            had = uid in outline(next(c.old_readme for c in carried.values() if r["slug"] in c.units)).taken()
            problems.append(f"{RECORDS} {r['slug']}: its unit carries the id {uid}, which the end of {where} in "
                            f"{r['supplier']} on main does not take ("
                            + (f"{uid} is a section {leaf} has already" if had else "it takes the next id there, or "
                               "one past ids the supplier mentions")
                            + f"): number the unit {unit.id}, the id the worker gives it, and cite `{leaf} §{unit.id}`")
        elif uid and not cites(readme, r["supplier"], uid):
            problems.append(f"{RECORDS} {r['slug']}: README.md does not cite `{leaf} §{uid}`")
        elif not uid and not cites_title(readme, r["supplier"], unit.title):
            problems.append(f"{RECORDS} {r['slug']}: README.md does not cite {r['supplier'].rsplit('/', 1)[-1]}'s "
                            f"section `{unit.title}`")
    for path in sorted((pkg / FOLDER).iterdir()) if (pkg / FOLDER).is_dir() else []:
        if path.suffix in (".md", ".lean") and path.stem not in slugs:
            problems.append(f"{FOLDER}/{path.name}: no entry of {RECORDS} names it")
        elif path.suffix not in (".md", ".lean") or path.is_dir():
            problems.append(f"{FOLDER}/{path.name}: not a unit (`<slug>.md`) or its declarations (`<slug>.lean`)")
    return problems


def write_package(pkg: Path, name: str,
                  active: Path) -> tuple[list[str], list[str], dict[str, dict[str, str]], list[str]]:
    """Apply the package's additions (`apply_package`) to the supplier folders under `active` (a worktree's
    active directory): (the files written, relative to `active`; the supplier folders whose Suggested.lean
    changed; supplier -> the ids the package's units carry -> the ids they take there, for
    `rewrite_roadmap`; the problems, when nothing is written). A unit already there is left as it is, and
    maps no id."""
    carried, problems = apply_package(pkg, name, active)
    if problems:
        return [], [], {}, problems
    written, leans, ids = [], [], {}
    for c in carried.values():
        if not c.inserted:
            continue
        (Path(active) / c.folder / "README.md").write_text(c.readme, encoding="utf-8")
        written.append(f"{c.folder}/README.md")
        if c.lean is not None and c.lean != c.old_lean:
            (Path(active) / c.folder / "Suggested.lean").write_text(c.lean, encoding="utf-8")
            written.append(f"{c.folder}/Suggested.lean")
            leans.append(c.folder)
        if c.ids:
            ids[c.supplier] = dict(c.ids)
    return written, leans, ids, []


def rewrite_roadmap(active: Path, name: str, ids: dict[str, dict[str, str]]) -> list[str]:
    """Make the roadmap `name`'s README and Suggested.lean under `active` cite the ids its supplier additions
    took (`write_package`): returns the files rewritten, relative to `active`."""
    written = []
    for f in ("README.md", "Suggested.lean"):
        path = Path(active) / name / f
        text = _read(path)
        if text is None:
            continue
        new = text
        for supplier, mapping in ids.items():
            new = rewrite_citations(new, supplier, mapping)
        if new != text:
            path.write_text(new, encoding="utf-8")
            written.append(f"{name}/{f}")
    return written


def worktree_record_problems(records: list[dict], name: str, readme: str, active: Path) -> list[str]:
    """In a checkout of the roadmap repository (a port's worktree): every record's unit is in its supplier's
    README there (by title, in the layer it names), and the roadmap's README cites the id it has there."""
    problems = []
    for r in records:
        if own_record(r, name):
            continue
        folder = supplier_folder(active, r["supplier"])
        text = _read(Path(active) / folder / "README.md") if folder else None
        o = outline(text or "")
        layer = find_layer(o, r["layer"], r.get("id", ""))[0] if r["layer"] else None
        units = [u for x in o.layers if not r["layer"] or x is layer for u in x.units]
        # its own title first: a unit of the supplier whose title the record's holds (`Comparison` for
        # `Sundial comparison`) is another unit
        unit = next((u for u in units if title_key(unit_name(o.lines, u)) == title_key(r["title"])), None) or next(
            (u for u in units if title_key(r["title"]) in title_key(unit_name(o.lines, u))), None)
        leaf = r["supplier"].rsplit("/", 1)[-1]
        if unit is None:
            problems.append(f"{RECORDS} {r['slug']}: {r['supplier']}'s README in the worktree has no unit titled "
                            f"`{r['title']}` in `{r['layer'] or 'its top level'}` (the package's addition is not "
                            "applied)")
        elif unit.id and not cites(readme, r["supplier"], unit.id):
            problems.append(f"{RECORDS} {r['slug']}: the README does not cite `{leaf} §{unit.id}`, the id the unit has "
                            "there")
        elif not unit.id and not cites_title(readme, r["supplier"], unit.title):
            problems.append(f"{RECORDS} {r['slug']}: the README does not cite {leaf}'s section `{unit.title}`")
    return problems


# --- what reviews owe ----------------------------------------------------------------------------------

CITATION_HEADER = ("section", "cites", "found", "states what is used?", "note")
TABLE_HEADER = "| " + " | ".join(CITATION_HEADER) + " |"
TABLE_RULE = re.compile(r"^\s*\|?\s*:?-+:?\s*(?:\|\s*:?-+:?\s*)+\|?\s*$")
CITATION = re.compile(r"(?<![\w/])[`*_]*(?P<name>[A-Z][A-Za-z0-9]+(?:/[A-Z][A-Za-z0-9]+)*)[`*_]*(?:['’]s)?"
                      r"(?:\s*[—–:(,]\s*|\s+)(?:§|Layers?\s+\w|Stages?\s+\w"
                      r"|[`*_]*[A-Za-z][A-Za-z0-9]{0,5}(?:[.:/\-][A-Za-z0-9]+)*[.:/\-]\d|[`*_]*[A-Z]{1,6}\d+[a-z]?\b)")
NOT_ROADMAPS = frozenset({"Mathlib", "Tau", "TauCeti", "Lean", "Theorem", "Lemma", "Proposition", "Corollary",
                          "Definition", "Section", "Chapter", "Example", "Remark", "Exercise", "Appendix", "Part",
                          "Layer", "Layers", "Stage", "Stages", "Step"})


def _cells(line: str) -> list[str]:
    text = line.strip()
    text = text[1:] if text.startswith("|") else text
    text = text[:-1] if text.endswith("|") else text
    return [c.strip() for c in text.split("|")]


def citation_rows(report: str) -> list[list[str]]:
    """The rows (their cells) of the report's tables of supplier citations: Markdown tables, with or without
    outer pipes, headed `| section | cites | found | states what is used? | note |` (each column found by
    the start of its name, in any order, case and emphasis aside), outside code fences."""
    rows, lines, fenced, i = [], (report or "").split("\n"), False, 0
    while i < len(lines):
        line = lines[i]
        if FENCE.match(line):
            fenced = not fenced
        elif not fenced and "|" in line and i + 1 < len(lines) and TABLE_RULE.match(lines[i + 1]):
            cells = [c.strip("*`_ ").lower() for c in _cells(line)]
            if all(any(c.startswith(h.rstrip("?")) for c in cells) for h in CITATION_HEADER[:4]):
                i += 2
                while i < len(lines) and "|" in lines[i] and lines[i].strip():
                    rows.append(_cells(lines[i]))
                    i += 1
                continue
        i += 1
    return rows


def needs_clauses(lines: list[str], start: int, end: int) -> str:
    """The `*Needs:*` clauses (`*Prerequisites:*` too) of the lines `[start, end)`, one per line of the
    result: each from its label to the end of its paragraph (its continuation lines, a list under it
    included), up to a blank line, a heading, a label at the margin or another labelled line."""
    out, k = [], start
    while k < end:
        m = NEEDS.search(lines[k])
        if not m:
            k += 1
            continue
        parts, k = [lines[k][m.start():]], k + 1
        while k < end and lines[k].strip() and not HEADING.match(lines[k]) and not FIELD.match(lines[k]) \
                and not NEEDS.search(lines[k]) and not (LABEL.match(lines[k]) and not LIST_ITEM.match(lines[k])):
            parts.append(lines[k].strip())
            k += 1
        out.append(" ".join(parts))
    return "\n".join(out)


def citing_units(old: str | None, new: str, own: str,
                 names: Collection[str] | None = None) -> list[tuple[str, list[str]]]:
    """(unit, roadmaps cited) of every unit of `new` that `old` lacks or that changed, whose `*Needs:*` clause
    (`needs_clauses`: with its continuation lines) cites another roadmap (`<Name> §…`, `<Name> (§…`,
    `<Name> — §…`, `<Name> Layer …`); `names`, when given, the roadmaps there are (a name that is none, a
    source's label such as `Stacks`, owes no row). A README with no unit is read as one unit, `(whole)`,
    when it changed."""
    if old is not None and sectiontags.strip_tags(old) == sectiontags.strip_tags(new or ""):
        return []
    o_old, o_new = outline(old or ""), outline(new or "")
    before = {(u.layer, u.name): "\n".join(o_old.lines[u.start:u.end]) for u in o_old.units}
    spans = [(u.layer, u.name, u.start, u.end) for u in o_new.units] or [("", "(whole)", 0, len(o_new.lines))]
    out = []
    leaf = own.rsplit("/", 1)[-1]
    for layer, uid, start, end in spans:
        if before.get((layer, uid)) == "\n".join(o_new.lines[start:end]):
            continue
        cited = sorted({m.group("name").rsplit("/", 1)[-1]
                        for m in CITATION.finditer(needs_clauses(o_new.lines, start, end))} - NOT_ROADMAPS - {leaf})
        if names is not None:
            cited = [c for c in cited if c in names]
        if cited:
            out.append((uid, cited))
    return out


ROW_RULE = ("one row per citation: the section's id in the first column, one id or a list of ids, no range; in the "
            "second the cited roadmap by its name as the README cites it, `Name` or `Folder/Name`, and the section it "
            "cites")
TABLE_MISSING = ("no table of supplier citations: a section this review covers cites another roadmap ({units}); the "
                 "report checks each citation in a table headed `" + TABLE_HEADER + "` (the section on supplier "
                 "additions; " + ROW_RULE + ")")
ROWS_MISSING = "the table of supplier citations has no row for {count}: {pairs} (" + ROW_RULE + ")"
ROWS_NAMED = 40         # the sections or rows a problem names before it gives the count of the rest


def _covers(row: list[str], unit: str, roadmap: str) -> bool:
    """Whether a row of the table is about `unit` citing `roadmap`: the unit's id in its first two cells
    (any row, for a unit read whole or identified by its title) and the roadmap's name in the row: bare or
    after the CamelCase folders it sits under (`Gears/Widgets`, as a README cites a roadmap of a subfolder),
    with `/` or `/README.md` after it or not, and with emphasis marks around the whole. The name as a folder of a
    longer path (`Widgets/Cogs`), after a folder that is not CamelCase (`packages/Widgets`) or inside a
    longer name (`BigWidgets`, `Widgets_v2`) is no match."""
    text = " ".join(row)
    # underscores of emphasis are word characters, so they are taken with the name; stars and backticks are not
    name = rf"(?<![\w/])_*(?:[A-Z][A-Za-z0-9]*/)*{re.escape(roadmap)}(?:/README\.md|/)?_*(?![\w/])"
    if not re.search(name, text):
        return False
    if unit == "(whole)" or not re.search(r"\d", unit) or " " in unit:
        return True
    return re.search(rf"(?<![\w.]){re.escape(unit)}(?![\w])", " ".join(row[:2])) is not None


def _rest(count: int) -> str:
    """What a list cut at `ROWS_NAMED` says of the rest: how many more there are."""
    return f", … and {count - ROWS_NAMED} more" if count > ROWS_NAMED else ""


def table_problems(report: str, found: list[tuple[str, list[str]]], shown: list[str] | None = None) -> list[str]:
    """What the report's table of supplier citations lacks for the citing units `found` (`citing_units`): the
    table itself, or a row for a citation (a unit with an id is matched by its id; a unit identified by its
    title, or a README read whole, only by the roadmap it cites). `shown`, when given, is how the problem
    names each unit of `found` (its id after its roadmap's name, for a unit of another README)."""
    if not found:
        return []
    if shown is None or len(shown) != len(found):
        shown = [uid for uid, _cited in found]
    rows = citation_rows(report)
    if not rows:
        listed = ", ".join(f"{label} cites {', '.join(c)}" for label, (_uid, c) in zip(shown[:ROWS_NAMED], found))
        return [TABLE_MISSING.format(units=listed + _rest(len(found)))]
    missing = list(dict.fromkeys((label, r) for label, (uid, cited) in zip(shown, found) for r in cited
                                 if not any(_covers(row, uid, r) for row in rows)))
    if not missing:
        return []
    count = f"{len(missing)} citation{'' if len(missing) == 1 else 's'}"
    return [ROWS_MISSING.format(count=count, pairs=", ".join(f"{label} → {r}" for label, r in missing[:ROWS_NAMED])
                                + _rest(len(missing)))]


def citation_table_problems(report: str, old: str | None, new: str, own: str,
                            names: Collection[str] | None = None) -> list[str]:
    """The report's missing table of supplier citations, or its missing rows, when a changed unit of `new`
    (against `old`) cites another roadmap (`citing_units`, `table_problems`)."""
    return citation_tables_problems(report, [(old, new, own)], names)


def citation_tables_problems(report: str, readmes: list[tuple[str | None, str, str]],
                             names: Collection[str] | None = None) -> list[str]:
    """`citation_table_problems` for several READMEs at once (each `(old, new, own)`; the first is the roadmap
    under review, the others the suppliers it adds a unit to): one problem, which names the rows owed for
    all of them, a supplier's unit with the supplier's name before its id (`Widgets 1.3`)."""
    found, shown = [], []
    for k, (old, new, own) in enumerate(readmes):
        for uid, cited in citing_units(old, new, own, names):
            found.append((uid, cited))
            shown.append(uid if k == 0 else f"{own.rsplit('/', 1)[-1]} {uid}")
    return [f"report: {p}" for p in table_problems(report, found, shown)]


GAP_WORDS = re.compile(r"\bgap:[\w.-]+|\bsupplier gaps?\b|\bto be provided\b", re.IGNORECASE)
# "What Widgets must provide", and "Widgets must provide" for a roadmap's name (a compound name when the
# roadmaps are not known); "this roadmap must provide" or "the README must provide" speaks of no gap.
GAP_CONTRACT = re.compile(r"\bWhat\s+[`*_]*[A-Z][\w/]*[`*_]*\s+must\s+provide\b")
ROADMAP_MUST = re.compile(r"(?<![\w/])[`*_]*([A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*)+)[`*_]*\s+must\s+provide\b")


def speaks_of_gap(text: str, roadmaps: Collection[str] | None = None) -> bool:
    """Whether a finding's text speaks of a supplier gap: a `gap:<slug>`, "supplier gap", "to be provided",
    `What <Supplier> must provide`, or `<Roadmap> must provide` for one of `roadmaps` (any compound name
    when None)."""
    if GAP_WORDS.search(text) or GAP_CONTRACT.search(text):
        return True
    names = [m.group(1) for m in ROADMAP_MUST.finditer(text)] if roadmaps is None else list(roadmaps)
    return any(re.search(rf"(?<![\w/]){re.escape(r)}[`*_]*\s+must\s+provide\b", text) for r in names if r)


def gap_left_unanswered(reviews: list[tuple[str, str]], report: str, roadmaps: Collection[str] | None = None,
                        own: str = "", design: bool = False) -> list[str]:
    """Under the "add" mode, the findings about a supplier gap that a repair report leaves to another
    roadmap: marked `not actionable in this package`, or `outside this folder` (a repair of a pull-request
    review). A gap is repaired by the supplier addition (or by stating it here), so that answer is refused
    when the finding itself speaks of a gap and names a roadmap on main other than `own` (`roadmaps`; any
    roadmap when None). The finding is read in the review (its title and text) when the section names one
    of its findings; a section of a repair that numbers the points it answers itself (`H01`) is read as
    the finding it restates. `design`: the repair is of a design, which writes no unit, so the refusal
    names what a design can do: add or correct the plan's entry, or dispute a finding that only asks for the
    unit."""
    from . import prreviews, replies
    found = prreviews.review_findings(reviews)
    leaf = own.rsplit("/", 1)[-1]
    others = None if roadmaps is None else [r for r in roadmaps if r and r not in (own, leaf)]
    out = []
    for fid, how, body in replies.parse_findings(report):
        if not (replies.NOT_ACTIONABLE.match(how.strip()) or replies.OUTSIDE.match(how.strip())):
            continue
        ids = replies.finding_ids(fid)
        hits = [(t, b) for f, _s, t, b in found if any(replies.names(one, [f]) for one in ids)]
        if hits:
            text = " ".join(f"{t} {b}" for t, b in hits)
        elif ids and all(re.fullmatch(r"H\d+", one) for one in ids):
            text = f"{how} {body}"
        else:
            continue
        if not speaks_of_gap(text, others):
            continue
        if others is not None and not any(re.search(rf"(?<![\w/]){re.escape(r)}\b", text) for r in others):
            continue
        if design:
            out.append(f"report: {fid} is about a supplier gap and is left to another roadmap: a design plans the "
                       "statement, so add or correct its `gaps` entry in the plan and the README's entry for it "
                       "under the supplier contracts; when the entry is right and the finding only asks for the "
                       "unit, answer it `disputed` (the package writes the unit, not the design)")
            continue
        out.append(f"report: {fid} is about a supplier gap and is left to another roadmap: write the statement as a "
                   "supplier addition (a new section at the end of a layer of the supplier, cited from here) or state "
                   "it in this roadmap, in a section of its own that says where it belongs")
    return out


# --- two open pull requests adding to one roadmap ------------------------------------------------------

def added_units(base: str, head: str) -> list[tuple[str, str]]:
    """(id, text) of each unit `head` defines that `base` did not, in order (units with an id only)."""
    o_base, o_head = outline(base), outline(head)
    known = o_base.ids()
    return [(u.id, "\n".join(o_head.lines[u.start:u.end]).strip()) for u in o_head.units if u.id and u.id not in known]


def added_ids(base: str, head: str) -> list[str]:
    """The unit ids `head` defines that `base` did not, in order."""
    return [uid for uid, _text in added_units(base, head)]
