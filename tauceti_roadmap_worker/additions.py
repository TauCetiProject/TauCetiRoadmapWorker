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

* `README.md`, read without its section tags (a tag added to an old heading changes no line; a tag the
  old README has stays): the old text is kept line for line and in order (deleting the added lines
  gives the old file back), except an old line of the lists below that grows at its end. Every other
  added line lies inside a new unit placed at the END of an existing layer, or of a group of one:
  right after its last unit (or after its opening text when it has none), before whatever closes it
  (`### Examples`, `### Dependencies`, the next group, the next layer); only blank lines of the old
  text stand between the last unit and the new one, and the new unit ends where the old text resumes.
  A new unit has the form of the last unit there (the heading level, a label, a bulleted label, the
  `§` before the id) and holds a deeper heading only at a level the supplier's units hold one. After a
  group whose units end its layer (`### D7.7` holding `#### D7.7.1` … `#### D7.7.6`), a heading at the
  group's level is a unit of the layer, numbered after the group (`### D7.8`; `_closing_box`). Its id
  continues the numbering of the last unit there in the supplier's style (`candidates`: the last
  unit's id with its last number, or its capital letter, raised to the first one no heading or label
  of the README opens with, prefix, separators and zero padding kept), or skips past free ids the old
  README mentions (`Mentions`: as a token of its own, outside code fences; nothing the change adds
  makes an id mentioned; the inside of a range after a section sign, `2.9` in `§§2.8–2.10`, is mentioned
  too); a lettered id (`2.11a`) only when the plain id after the last unit is taken.
  In a layer with no unit, of a README that numbers the units of each other layer by its identifier,
  the first id of that numbering (`first_id`: `3.1` in `Layer 3`), or no id. In a layer whose units
  carry no id it carries none, and has a title no heading or label of the README has. It has a title,
  a statement (the rest of a label line counts) and its needs line: `*Needs:*`, or the label its
  layer's units write for what they rest on (`_prerequisite_labels`: `*Prerequisites:*`, `*Source and
  prerequisites.*`, compared without case, a plural `s` or the closing punctuation); no other labelled
  line is demanded (a record line such as `*In Tau Ceti:*` or `*Lean:*` never is; its sources are the
  review's matter). It introduces no supplier gap. The other lines it may add, and the old lines that
  may grow at their end:
  - in S's downstream consumers, one entry or sentence for each consumer roadmap it names (a list item
    or paragraph, which may wrap over lines, or a sentence appended at the end of an existing line,
    which then changes by that suffix only);
  - in a references list of S, one entry for each source a new unit cites (by its key, a `cited as
    <KEY>` clause whose key the unit uses, or an author's surname both carry) and the list lacks, a
    reference in the form of its neighbours (an author list, with a title where they have one; a
    `### Reference: <key>` heading where the list is made of them; a statement written as a list item
    is none);
  - in S's own list of suppliers (`_Lists`: `## Exact supplier contracts`, a `From other roadmaps`
    subsection, a layer's `### Dependencies`), entries for the roadmaps the new units' needs lines name,
    each naming the sections used, in the list's own form: a `From <Roadmap>` subsection at the level of
    the list's own for a roadmap that has none there (where a subsection ends); a paragraph, list item,
    bold-labelled paragraph or table row after the last line of that roadmap's subsection; elsewhere a
    list item in a list, a paragraph among paragraphs, a bold-labelled paragraph among such, a table
    row in a table, a link definition among such; and a sentence appended at the end of an entry or
    paragraph, its last line growing or a line added under it (`TauCetiRoadmap.<Name>` names a roadmap
    where the README writes names so; an old line changes only by growing at its end);
  - a line of a contents section that comes before the first layer.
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
past those the supplier on main mentions as references (`referenced_ids`: after `§` or a locator noun such
as `Lemma`, or in a sentence saying numbers are not used), and `rewrite_citations`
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
from collections import Counter
from collections.abc import Collection, Iterable
from dataclasses import dataclass, field
from pathlib import Path

from . import depgraph, layout, sectiontags

# --- the structure of a README ---------------------------------------------------------------------------

FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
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
REFERENCES = re.compile(r"(?:(?:primary|secondary|main|further|other|selected)\s+)?(?:references?|sources?|bibliography"
                        r"|literature|works cited)(?:\s+and\s+(?:references?|sources?|further reading|links|notes))?")
LINK_DEFINITION = re.compile(r"^ {0,3}\[(?P<key>[^\]]+)\]:\s")
ENTRY_KEY = re.compile(r"^(?:[-*+][ \t]+)?(?:\*\*(?P<bold>[^*]+?)\*\*|\[(?P<bracket>[^\]]+)\]|`(?P<code>[^`]+)`)")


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
    """The headings and labels of `lines`, outside code fences. A label that is no list item opens a block
    (it follows a blank line, a heading, a fence or a rule): a line of a paragraph that happens to open
    with bold text (`**§6.4**, Mathlib ...`) is part of the paragraph, as Markdown reads it."""
    out, fence, opens = [], "", True
    for n, line in enumerate(lines):
        m = FENCE.match(line)
        if fence:
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) \
                    and not line.strip()[len(m.group(1)):].strip():
                fence, opens = "", True
            continue
        if m:
            fence = m.group(1)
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


CAMEL = re.compile(r"[A-Z][a-z0-9]+(?:[A-Z][A-Za-z0-9]*)+")


def _readable(text: str) -> str:
    """A README's text without its section tags, the lines of its code fences blanked (line numbers kept)."""
    lines = sectiontags.strip_tags(text or "").split("\n")
    code = _code_lines(lines)
    return "\n".join("" if k in code else line for k, line in enumerate(lines))


# What reads as a reference to a numbered section or item before an id: a section sign (`§2.9`, `§§2.8–2.10`), or
# one of these nouns, their plurals and usual abbreviations (`Lemma 2.32`, `Thm. 4.1`, `Equation (3.2)`).
SECTION_SIGN = re.compile(r"§§?[ \t]*[`*_]*(?=[A-Za-z0-9])")
LOCATOR_NOUN = re.compile(r"(?<![\w.])(?:sections?|chapters?|theorems?|propositions?|lemmata|lemmas?|corollar(?:y|ies)"
                          r"|remarks?|definitions?|examples?|exercises?|equations?|thms?\.|props?\.|lem\.|cors?\.|rem\."
                          r"|defs?\.|secs?\.|eqs?\.)[ \t]*\(?[ \t]*[`*_]*(?=[A-Za-z0-9])", re.IGNORECASE)
# A sentence that says numbers are not used (`the section numbers 2.30 and 2.52 are not used`).
NOT_USED = re.compile(r"\b(?:not used|unused|not assigned)\b", re.IGNORECASE)
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z§`*(\[])|\n[ \t]*\n")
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


def _list_ids(body: str, pos: int, sign: bool) -> tuple[set[str], set[str]]:
    """(the ids of the list of ids at `pos`: `2.9`, `2.8–2.10`, `4.8 and 4.9`, `§2.1, §2.3`; the ids inside its
    ranges, when the list follows a section sign)."""
    ids, inner, prev, dash = set(), set(), "", False
    while (tok := NEXT_ID.match(body, pos)) and re.search(r"\d", tok.group("id")):
        r = RANGE.fullmatch(tok.group("id"))
        ends = [r.group("a"), r.group("b")] if r else [tok.group("id")]
        ids |= set(ends)
        if sign:
            inner |= _interior(*ends) if r else set()
            inner |= _interior(prev, ends[0]) if dash and prev else set()
        prev, pos = ends[-1], tok.end()
        gap = LIST_GAP.match(body, pos)
        if not gap or not (more := NEXT_ID.match(body, gap.end())) or not re.search(r"\d", more.group("id")):
            break
        dash, pos = bool(re.search("[–-]", gap.group(0))), gap.end()
    return ids, inner


def _references(body: str) -> tuple[set[str], set[str]]:
    """(the ids `body` mentions as references to a numbered section or item: after a section sign, after a
    locator noun (`LOCATOR_NOUN`), and in a sentence that says numbers are not used; the ids inside the ranges
    after a section sign, `2.9` in `§§2.8–2.10`)."""
    found, inner = set(), set()
    for pattern, sign in ((SECTION_SIGN, True), (LOCATOR_NOUN, False)):
        for m in pattern.finditer(body):
            ids, more = _list_ids(body, m.end(), sign)
            found |= ids
            inner |= more
    for sentence in SENTENCE_END.split(body):
        if NOT_USED.search(sentence):
            found |= {m.group(0) for m in STANDALONE.finditer(sentence)}
    return found | inner, inner


class Mentions:
    """The ids a README mentions, as the checker reads them: `uid in Mentions(text)` when `uid` stands in
    `text` outside code fences as a token of its own, not inside a longer id or number (`4.16` is mentioned
    by `§4.16`, `Lemma 4.16`, `| 4.16 |` or "4.16 is not used", and not by `(2.4.16)`, `14.16`, `4.16.2` or
    `4.16a`), or lies inside a range after a section sign (`2.9` in `§§2.8–2.10`): every id the worker skips
    (`referenced_ids`) is one."""

    def __init__(self, text: str):
        self.body = _readable(text)
        self.inner = _references(self.body)[1]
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
    """The ids a README mentions as references to a numbered section or item (`_references`): after a section
    sign (`§2.9`; `§§2.8–2.10` with 2.9), after a locator noun (`Lemma 2.32`, `Thm. 4.1`), or in a sentence
    that says numbers are not used. The worker skips them when it numbers a unit (`next_ids`); a bare decimal
    elsewhere (`1.5 times`) is no reason to."""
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
            # an old line kept as the start of a new one, with lines inserted after (or before) it
            if all(grows(i1 + k, j1 + k) for k in range(n)):
                extended += [(head + i1 + k, head + j1 + k) for k in range(n)]
                if j1 + n < j2:
                    blocks.append((head + i2, head + j1 + n, head + j2))
                continue
            if all(grows(i1 + k, j2 - n + k) for k in range(n)):
                extended += [(head + i1 + k, head + j2 - n + k) for k in range(n)]
                blocks.append((head + i1, head + j1, head + j2 - n))
                continue
        verb = "changed" if tag == "replace" else "removed"
        problems += [f"{where} line {head + i + 1} {verb}: `{_clip(a[i])}`" + (explain(head + i) if explain else "")
                     for i in range(i1, i2)]
    if len(problems) > 8:
        problems = problems[:8] + [f"{where}: and {len(problems) - 8} more lines changed or removed"]
    blocks.sort(key=lambda x: x[1])
    if starts is not None and not problems:
        blocks = [_slide(new, block, starts, blocks[k - 1][2] if k else 0, blocks[k + 1][1] if k + 1 < len(blocks)
                         else len(new)) for k, block in enumerate(blocks)]
    return blocks, problems, extended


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
    consumers: int = 0                                     # entries or sentences added to its downstream consumers
    contents: int = 0                                      # lines added to its contents section
    references: int = 0                                    # entries added to its references
    contracts: int = 0                                     # entries added to its own list of suppliers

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


# The supplier's own list of the roadmaps it uses: `## Exact supplier contracts` (its subsections included), a
# `From other roadmaps` subsection, and a layer's `### Dependencies`.
SUPPLIERS_LIST = re.compile(r"exact supplier contracts|from (?:other )?roadmaps|dependencies")
# A subsection of that list for one roadmap, or a few: `### From Widgets`, `#### From TauCetiRoadmap.Widgets,
# §§1.2–1.4`.
FROM_HEADING = re.compile(r"from\s+(?P<rest>\S.*)", re.IGNORECASE)
# A reference list made of headings, one per source: `### Reference: <key>`.
REFERENCE_HEADING = re.compile(r"reference:?\s+(?P<key>\S+)\s*", re.IGNORECASE)
CONSUMERS_RULE = ("in the downstream consumers an addition adds one entry or sentence for each consumer roadmap it "
                  "names: a new list item or paragraph, or a sentence appended at the end of an existing line, "
                  "which then changes by that suffix only; nothing else there changes")
ENTRY_KINDS = {"item": "list item", "para": "paragraph", "bold": "bold-labelled paragraph", "row": "table row",
               "link": "link definition"}


def _entry_kind(line: str) -> str:
    """The kind of entry a non-blank line of a list opens or continues: a table row, a link definition, a list
    item, a bold-labelled paragraph or a paragraph."""
    s = line.strip()
    if s.startswith("|"):
        return "row"
    if LINK_DEFINITION.match(line):
        return "link"
    if LIST_ITEM.match(line):
        return "item"
    return "bold" if s.startswith("**") else "para"


def _ends_entry(lines: list[str], k: int) -> bool:
    """Whether line `k` is the last line of its paragraph or entry: the line after it is blank, a heading, or
    opens a list item, a table row or a link definition, or there is none."""
    nxt = lines[k + 1] if k + 1 < len(lines) else ""
    return not nxt.strip() or bool(HEADING.match(nxt)) or _entry_kind(nxt) in ("row", "link", "item")


def _list_entries(lines: list[str], start: int, stop: int, blank: bool = True) -> list[list]:
    """The entries the lines `[start, stop)` of a list open, up to its first heading, each [line, kind, marker,
    text]: a table row or a link definition each; a list item at the indentation of the list's first item (a
    deeper one, and the lines indented under an item, are part of it); a paragraph or a bold-labelled
    paragraph after a blank line. A first line that follows a line of text (`blank` False) continues it:
    kind `cont`."""
    out: list[list] = []
    indent = None
    for k in range(start, stop):
        line = lines[k]
        if not line.strip():
            blank = True
            continue
        if HEADING.match(line):
            break
        kind, at = _entry_kind(line), len(line) - len(line.lstrip())
        if kind == "item":
            indent = at if indent is None else indent
        opens = kind in ("row", "link") or (kind == "item" and at <= indent) or (
            blank and not at and kind in ("para", "bold") and not (out and out[-1][1] == "item" and at))
        if not out and not opens:
            out.append([k, "cont", "", line.strip()])
        elif opens:
            marker = line.lstrip()[:1] if kind == "item" else ""
            out.append([k, kind, "1." if marker.isdigit() else marker, line.strip()])
        else:
            out[-1][3] += " " + line.strip()
        blank = False
    return out


class _Lists:
    """The supplier's own list of suppliers in its README (`SUPPLIERS_LIST`: `## Exact supplier contracts` with
    its subsections, a `From other roadmaps` subsection, a layer's `### Dependencies`): where an addition may
    add an entry there, in which form, and which old line may grow."""

    def __init__(self, o: Outline, roadmaps: Collection[str] | None, dotted: bool):
        self.lines, self.roadmaps, self.dotted = o.lines, roadmaps, dotted
        self.heads = [x for x in o.items if x.kind == "heading"]
        self.ends = _section_ends(self.heads, len(o.lines))
        top = [h for h in self.heads if SUPPLIERS_LIST.fullmatch(layout.title_key(h.text))]
        self.spans = [h for h in top if not any(g.line < h.line < self.ends[g.line] for g in top)]

    def span(self, i: int, level: int = 7) -> Item | None:
        """The list an insertion before old line `i` lands in (for a heading of `level`, a list whose heading
        stands above that level)."""
        return next((h for h in self.spans if h.line < i <= self.ends[h.line] and h.level < level), None)

    def container(self, i: int, level: int = 7) -> Item:
        """The innermost heading of the list whose section an insertion before old line `i` lands in (for a
        heading of `level`, the innermost above that level)."""
        span = self.span(i, level)
        return max((h for h in self.heads if span.line <= h.line < i <= self.ends[h.line] and h.level < level),
                   key=lambda h: h.line)

    def holds(self, i: int) -> bool:
        """Whether old line `i` is a line of the list (below its heading)."""
        span = self.span(i)
        return span is not None and i < self.ends[span.line]

    def names(self, h: Item) -> list[str]:
        """The roadmaps a `From …` heading names ([] for another heading, and for `From Mathlib`)."""
        m = FROM_HEADING.match(re.sub(r"[*_`]", "", h.text).strip())
        return _roadmaps_named(m.group("rest"), self.roadmaps, self.dotted) if m else []

    def subsections(self, c: Item, level: int = 0) -> list[Item]:
        """The `From …` subsections right below the heading `c` (of `level` when given)."""
        inner = [x for x in self.heads if c.line < x.line < self.ends[c.line]]
        direct = [x for x in inner if not any(y.line < x.line < self.ends[y.line] and y.level < x.level for y in inner)]
        return [x for x in direct if (not level or x.level == level)
                and FROM_HEADING.match(re.sub(r"[*_`]", "", x.text).strip())]

    def own(self, c: Item) -> list[list]:
        """The old entries of the heading `c`'s own text (before its first subsection)."""
        stop = next((x.line for x in self.heads if c.line < x.line < self.ends[c.line]), self.ends[c.line])
        return _list_entries(self.lines, c.line + 1, stop)

    def forms(self, c: Item) -> str:
        """What `c` takes, in words: every message refusing an entry there names it."""
        said = []
        if self.names(c):
            said.append("an entry after its last line (a paragraph, list item, bold-labelled paragraph or table row)")
        elif kinds := [ENTRY_KINDS[k] for k in ENTRY_KINDS if k in {x[1] for x in self.own(c)}]:
            said.append("a new " + " or ".join(kinds) + " among its own")
        subs = self.subsections(c)
        if subs:
            said.append(f"a `{'#' * subs[0].level}` subsection `From <Roadmap>` for a roadmap that has none there")
        said.append("a sentence appended at the end of one of its paragraphs or entries (its last line growing, or "
                    "a line added under it)")
        return f"`{_clip(c.text, 60)}` takes " + "; ".join(said) + "; nothing else there changes"

    def grows(self, i: int) -> bool:
        """Whether old line `i` may grow at its end: a line of the list, no heading, the last of its entry."""
        return self.holds(i) and bool(self.lines[i].strip()) and not HEADING.match(self.lines[i]) \
            and _ends_entry(self.lines, i)

    def rule(self, i: int) -> str:
        """Why old line `i` of the list may not change so: what changes there."""
        return (" (in the supplier's own list of suppliers an old line changes only by growing at its end, the last "
                f"line of its entry or paragraph; {self.forms(self.container(i + 1))})")

    def block(self, where: str, a: list[str], b: list[str], i: int, s: int, e: int):
        """The entries the added lines `b[s:e]`, inserted before old line `i`, make in the list, each (line, the
        roadmaps it is for, its text, the heading it stands under), and why they are none; None when they are
        no part of the list (a heading at the level of a layer's `### Dependencies` or above, as of a unit)."""
        cuts = [k for k in range(s, e) if HEADING.match(b[k])]
        entries, problems = [], []
        if not cuts or cuts[0] > s:
            entries, problems = self._entries(where, a, b, i, s, cuts[0] if cuts else e)
        while cuts:
            x, level = cuts[0], len(HEADING.match(b[cuts[0]]).group(1))
            stop = next((k for k in cuts[1:] if len(HEADING.match(b[k]).group(1)) <= level), e)
            deeper, cuts = [k for k in cuts[1:] if k < stop], [k for k in cuts if k >= stop]
            text = (HEADING.match(b[x]).group(2) or "").strip()
            from_ = FROM_HEADING.match(re.sub(r"[*_`]", "", text))
            span = self.span(i, level)
            if span is None or (not from_ and layout.title_key(span.text) == "dependencies"):
                if x == s:
                    return None
                problems.append(f"{where} line {x + 1}: a heading added after the entries of the list: `{_clip(b[x])}`")
                break
            parent = self.container(i, level)
            subs = self.subsections(parent, level)
            names = self.names(Item(x, "heading", level, text, "", "", ""))
            label = f"{where} line {x + 1}: the subsection `{_clip(text, 50)}` added to `{_clip(parent.text, 50)}`"
            nxt = _resume(a, i)
            if not from_ or not subs:
                problems.append(f"{label} is not an entry in its form ({self.forms(parent)})")
            elif not names:
                problems.append(f"{label} names no roadmap ({self.forms(parent)})")
            elif all(n in {m for sub in subs for m in self.names(sub)} for n in names):
                problems.append(f"{label}: {names[0]} has a subsection there already, and an entry for it goes after "
                                f"its last line ({self.forms(parent)})")
            elif nxt < len(a) and not ((g := HEADING.match(a[nxt])) and len(g.group(1)) <= level):
                problems.append(f"{label} stands inside the subsection before it, before line {nxt + 1} "
                                f"(`{_clip(a[nxt])}`): a subsection is added where one ends ({self.forms(parent)})")
            elif deeper:
                problems.append(f"{label} holds a heading (`{_clip(b[deeper[0]], 40)}`): a subsection of the list is "
                                "text under its one heading")
            else:
                entries.append((x, names, " ".join(t.strip() for t in b[x:stop] if t.strip()), parent))
        return entries, problems

    def _entries(self, where: str, a: list[str], b: list[str], i: int, s: int, e: int):
        """The entries of lines `b[s:e]` that hold no heading, inserted before old line `i`, and why they are no
        entries of the heading `c` they land under (`block`)."""
        c = self.container(i)
        names = self.names(c)
        cont = s > 0 and bool(b[s - 1].strip()) and not HEADING.match(b[s - 1])
        new = _list_entries(b, s, e, blank=not cont)
        own = self.own(c)
        kinds = {x[1] for x in own}
        before = next((x for x in reversed(own) if x[0] < i), None)
        after = next((x for x in own if x[0] >= i), None)
        entries, problems = [], []
        for k, kind, marker, text in new:
            label = f"{where} line {k + 1}: added to `{_clip(c.text, 50)}`"
            table = any(0 <= x < len(b) and b[x].lstrip().startswith("|") for x in (k - 1, k + 1))
            if kind == "cont":
                ok = i - 1 > c.line and _ends_entry(a, i - 1)
            elif names:
                ok = _resume(a, i) >= self.ends[c.line] and (kind in ("para", "bold", "item")
                                                             or kind == "row" and table)
            elif kind == "item":
                ok = any(x[1] == "item" and x[2] == marker for x in own) and any(
                    x is not None and x[1] == "item" for x in (before, after))
            elif kind in ("para", "bold") and layout.title_key(c.text) == "dependencies":
                ok = bool(kinds & {"para", "bold"})          # a paragraph of its own after the layer's paragraphs
            else:
                ok = kind in kinds and (kind != "row" or table)
            if not ok:
                problems.append(f"{label}, and it is not an entry in its form: `{_clip(b[k])}` ({self.forms(c)})")
                continue
            found = [n for n in names if re.search(rf"(?<![\w/]){re.escape(n)}\b", text)] or names or \
                _roadmaps_named(text, self.roadmaps, self.dotted)[:1] or (
                    _roadmaps_named(a[i - 1], self.roadmaps, self.dotted)[:1] if kind == "cont" else [])
            entries.append((k, found, text, c))
        if e < len(b) and b[e].strip() and _entry_kind(b[e]) in ("para", "bold") and not HEADING.match(b[e]):
            problems.append(f"{where} line {e}: added to `{_clip(c.text, 50)}` before old line {_resume(a, i) + 1} "
                            f"with no blank line between, which joins it to the old paragraph ({self.forms(c)})")
        return entries, problems


def _listed_problems(where: str, lists: _Lists, entries: list, needs: str) -> list[str]:
    """What the entries added to the supplier's own list of suppliers lack (`entries`: (line, roadmaps, text,
    heading)): each is for a roadmap that a new unit's needs line names (`needs`), and names the sections used."""
    problems = []
    for line, names, text, c in entries:
        label = f"{where} line {line + 1}: the entry `{_clip(text, 50)}` added to `{_clip(c.text, 50)}`"
        if not names:
            problems.append(f"{label} names no roadmap ({lists.forms(c)})")
        elif not re.search(r"§|\bLayers?\s+\w|\d", text):
            problems.append(f"{label} names no section of {names[0]}: an entry names the sections the new units use "
                            f"({lists.forms(c)})")
        elif not any(re.search(rf"(?<![\w/]){re.escape(n)}\b", needs) for n in names):
            problems.append(f"{label}: no new unit needs {names[0]} (an entry there is for a roadmap a new unit's "
                            f"needs line names; {lists.forms(c)})")
    return problems


def supplier_addition(consumer: str, old_readme: str | None, new_readme: str, old_lean: str | None = None,
                      new_lean: str | None = None, others: Iterable[str] = (), folder: str = "",
                      roadmaps: Collection[str] | None = None) -> Addition:
    """Whether the change of the supplier's folder `folder` from (`old_readme`, `old_lean`) to
    (`new_readme`, `new_lean`) is a supplier addition for the roadmap `consumer` ('' when not known: an
    entry of the downstream consumers then names any roadmap) (the module docstring); `others` are the
    folder's other changed files; `roadmaps`, when known, the names of the repository's roadmaps (what
    tells a roadmap's name from a source's). A `None` Lean text is a folder without the file. The READMEs
    are compared without their section tags (`sectiontags.strip_tags`); a tag the old README has stays. The
    problems name the line changed or removed, the lines outside a new unit, the unit misplaced,
    misnumbered or of another form, what it lacks, and a gap it introduces."""
    out = Addition(folder)
    where = f"{folder}/README.md" if folder else "README.md"
    out.problems += [f"{folder + '/' if folder else ''}{p}: changed (a supplier addition changes only README.md and "
                     "Suggested.lean)" for p in sorted(others)]
    if old_readme is None:
        out.problems.append(f"{where}: not on the base (a supplier addition adds to a roadmap that is there)")
        return out
    out.problems += [f"{where}: the section tag `{t}` removed (a tag stays with its unit)"
                     for t in sorted(set(sectiontags.tags(old_readme)) - set(sectiontags.tags(new_readme)))]
    old, new = outline(old_readme), outline(new_readme)
    a, b = old.lines, new.lines
    first_layer = min((x.start for x in old.layers if x.start >= 0), default=len(a))
    consumers = _spans(old, lambda h: depgraph.CONSUMERS_SECTION.match(old.lines[h.line]))
    references = _spans(old, lambda h: REFERENCES.fullmatch(layout.title_key(h.text)) is not None)
    contents = _spans(old, lambda h: h.line < first_layer and layout.title_key(h.text) in CONTENTS)
    dotted = re.search(r"(?<![\w/.])TauCetiRoadmap\.[A-Z]", "\n".join(a)) is not None
    lists = _Lists(old, roadmaps, dotted)

    def inside(spans, i: int) -> bool:           # old line i of the body of one of `spans`
        return any(h < i < end for h, end in spans)

    def explain(i: int) -> str:
        return f" ({CONSUMERS_RULE})" if inside(consumers, i) else lists.rule(i) if lists.holds(i) else ""
    blocks, problems, extended = insertions(a, b, where, starts=_opens_item, explain=explain,
                                            extends=lambda i: inside(consumers, i) or lists.grows(i))
    out.problems += problems
    named: list[tuple[int, str]] = []         # (new line, consumer) of each entry of the downstream consumers
    listed: list = []                         # (line, roadmaps, text, heading) of each entry of the list of suppliers
    for i, j in extended:
        if not inside(consumers, i):
            c = lists.container(i + 1)
            text = b[j][len(a[i]):]
            found = [n for n in lists.names(c) if re.search(rf"(?<![\w/]){re.escape(n)}\b", text)] or lists.names(c) \
                or _roadmaps_named(text, roadmaps, dotted)[:1] or _roadmaps_named(a[i], roadmaps, dotted)[:1]
            listed.append((j, found, text.strip(), c))
            continue
        names, why = _consumer_named(b[j][len(a[i]):], consumer, roadmaps, dotted)
        if why:
            out.problems.append(f"{where} line {j + 1}: a sentence appended to the downstream consumers {why}")
        named += [(j, names)]
    added: dict[tuple, tuple[Layer | Group, list[Unit]]] = {}
    blanks, kept, cited, written = [], [], [], []
    mentioned = Mentions(old_readme)            # only the old README: no added line makes an id mentioned
    for i, j1, j2 in blocks:
        s, e = _content(b, j1, j2)
        if s == e:
            blanks.append((i, j1))
            continue
        kept.append(i)
        if any(h < i <= end for h, end in consumers):
            entries, problems = _consumers_entries(where, b, s, e, consumer, roadmaps, dotted)
            out.problems += problems
            named += entries
            continue
        if any(h < i <= end for h, end in references):
            entries, problems = _reference_block(where, old, references, a, b, i, s, e)
            out.problems += problems
            cited += [(i, entry) for entry in entries]
            continue
        if lists.span(i) is not None:
            found = lists.block(where, a, b, i, s, e)
            if found is not None:
                out.problems += found[1]
                listed += found[0]
                continue
        if e - s == 1 and LIST_ITEM.match(b[s]) and not _opens_item(b[s]) and any(h < i <= end for h, end in contents):
            out.contents += 1
            continue
        layer = old.layer_at(i)
        units = [u for u in new.units if s <= u.start < e]
        written += units
        if layer is None:
            out.problems.append(f"{where} lines {s + 1}–{e}: added outside the layers of the supplier (an addition is "
                                f"a new unit at the end of a layer): `{_clip(b[s])}`")
            continue
        group = layer.group_at(i)
        box = group or layer                   # the unit ends the group it stands in, else the layer
        outer = _closing_box(layer, i, int(units[0].kind[1:])) if units and units[0].kind[:1] == "h" else None
        if outer is not None:                  # a unit at the level of the group that ends the layer
            box, group = outer, None
        if not units or units[0].start != s:
            out.problems.append(_outside_units(where, s, e, b, box, units, consumer))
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
        kind, deco, marker = box.form
        labels = _prerequisite_labels(old.lines, layer.units)
        for u in units:
            label = f"{where}: the added unit {u.name}"
            if (u.kind, u.marker if u.kind == "bullet" else "") != (kind, marker if kind == "bullet" else ""):
                out.problems.append(f"{label} is one of {u.form}, and the units of `{name}` are "
                                    f"{form_name(kind, deco, marker)}: a new unit takes the form of the "
                                    + ("group's" if group else "layer's") + " last unit")
            elif u.deco != deco:
                out.problems.append(f"{label} writes its id {'with' if u.deco else 'without'} `§`, and the units of "
                                    f"`{name}` {'with' if deco else 'without'} it")
            out.problems += _unit_problems(label, new.lines, u, labels, box)
            out.problems += _deeper_headings(label, old, new, u)
            added.setdefault((layer.start, box.start if box is not layer else -1, getattr(box, "id", "")),
                              (box, []))[1].append(u)
            out.units.append(u)
    out.problems += _blank_lines(where, a, blanks, kept)
    out.problems += _numbering(where, old, added.values(), mentioned)
    text = "\n".join("\n".join(new.lines[u.start:u.end]) for u in written)
    out.problems += _references_cited(where, old, references, cited, text)
    out.references = len(cited)
    labels = _prerequisite_labels(old.lines, old.units)
    out.problems += _listed_problems(where, lists, listed, "\n".join(
        needs_clauses(new.lines, u.start, u.end, labels) for u in written))
    out.contracts = len(listed)
    out.consumers = len(named)
    by_consumer: dict[str, list[int]] = {}
    for j, who in named:
        if who:
            by_consumer.setdefault(who, []).append(j)
    for who, at in by_consumer.items():
        if len(at) > 1:
            out.problems.append(f"{where}: {len(at)} entries or sentences added to the downstream consumers for {who} "
                                f"(lines {', '.join(str(j + 1) for j in at)}): one for each consumer roadmap")
    if out.contents > max(1, len(out.units)):
        out.problems.append(f"{where}: {out.contents} lines added to the contents, for {len(out.units)} new units")
    out.problems += [f"{where} line {g.line}: the addition introduces a supplier gap in the supplier (`{_clip(g.key, 60)}`): "
                     "a supplier addition states what it adds and leaves no gap (state what it needs, here or in "
                     "its own supplier, and cite it)" for g in new_gaps(old_readme, new_readme)[0]]
    out.problems += _lean_part(out, folder, old_lean, new_lean)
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


ROADMAP_WORD = re.compile(r"(?<![\w/.])[`*_\[]*(?P<qual>TauCetiRoadmap\.)?"
                          r"(?P<name>[A-Z][A-Za-z0-9]*(?:/[A-Z][A-Za-z0-9]*)*)[`*_\]]*")


def _roadmaps_named(text: str, roadmaps: Collection[str] | None, dotted: bool = False) -> list[str]:
    """The roadmaps `text` names, in order: those of `roadmaps` when given, else its compound names
    (`SprocketTheory`) and the capitalised names it sets in bold or code (`**Widgets**`); with `dotted` (a
    README that writes roadmaps so), a name written `TauCetiRoadmap.<Name>` too."""
    out = []
    for m in ROADMAP_WORD.finditer(text or ""):
        if m.group("qual") and not dotted:
            continue
        name = m.group("name").rsplit("/", 1)[-1]
        marked = m.group(0) != m.group("name")
        if (roadmaps is not None and name in roadmaps) or (roadmaps is None and (CAMEL.fullmatch(name) or (
                marked and name not in NOT_ROADMAPS))):
            out.append(name)
    return list(dict.fromkeys(out))


def _consumer_named(text: str, consumer: str, roadmaps: Collection[str] | None,
                    dotted: bool = False) -> tuple[str, str]:
    """(the consumer roadmap an entry of the downstream consumers names, why it names none): `consumer` when
    given, else the first roadmap it names (`_roadmaps_named`; when the roadmaps are not known, the first
    capitalised word it opens with will do: `- Sundials uses §1.3.`)."""
    if consumer:
        leaf = consumer.rsplit("/", 1)[-1]
        if re.search(rf"(?<![\w/]){re.escape(leaf)}\b", text):
            return leaf, ""
        return "", f"does not name {consumer}"
    found = _roadmaps_named(text, roadmaps, dotted)
    if not found and roadmaps is None:
        m = re.match(r"\s*(?:[-*+]\s+)?[`*_\[]*([A-Z][A-Za-z0-9]+)\b", text)
        found = [m.group(1)] if m and m.group(1) not in NOT_ROADMAPS else []
    return (found[0], "") if found else ("", "names no consumer roadmap")


def _consumers_entries(where: str, b: list[str], s: int, e: int, consumer: str, roadmaps: Collection[str] | None,
                       dotted: bool = False) -> tuple[list[tuple[int, str]], list[str]]:
    """((line, consumer) of each entry the added lines `[s, e)` make in the downstream consumers, why they are
    not entries naming a consumer roadmap): a list item and its continuation lines, or a paragraph."""
    block, problems, entries = b[s:e], [], []
    indent = len(block[0]) - len(block[0].lstrip())
    start, parts = None, []

    def close():
        if start is not None:
            who, why = _consumer_named(" ".join(parts), consumer, roadmaps, dotted)
            if why:
                problems.append(f"{where} line {start + 1}: added to the downstream consumers, and it {why}: "
                                f"`{_clip(b[start])}`")
            entries.append((start, who))
    for k in range(s, e):
        line = b[k]
        if HEADING.match(line):
            problems.append(f"{where} line {k + 1}: a heading added to the downstream consumers ({CONSUMERS_RULE})")
            return entries, problems
        if not line.strip():
            close()
            start, parts = None, []
            continue
        if start is None or (LIST_ITEM.match(line) and len(line) - len(line.lstrip()) <= indent):
            close()
            start, parts = k, [line]
        else:
            parts.append(line)
    close()
    return entries, problems


def _entry_key(line: str) -> str:
    """The key a reference entry opens with (`- **Abc90**:`, `- [Abc90]`, `` - `Abc90` ``, `[Abc90]: url`), ''
    when it opens with none."""
    m = LINK_DEFINITION.match(line) or ENTRY_KEY.match(line.strip())
    if not m:
        return ""
    key = next((v for v in m.groupdict().values() if v), "")
    return key.strip().rstrip(".:,;").strip()


def _opens_entry(line: str, indent: int) -> bool:
    return bool(LINK_DEFINITION.match(line) or (LIST_ITEM.match(line) and len(line) - len(line.lstrip()) <= indent)
                or (LABEL.match(line) and not line[:1].isspace()))


def _reference_entries(where: str, b: list[str], s: int, e: int,
                       what: str = "the references") -> tuple[list[tuple[int, str, str, bool]], list[str]]:
    """The entries the added lines `[s, e)` make in a list of references, as (line, key, text, False), and why
    they are not whole entries (a line added inside an existing entry, a paragraph that is no entry)."""
    indent = len(b[s]) - len(b[s].lstrip())
    entries, problems = [], []
    for k in range(s, e):
        line = b[k]
        if not line.strip():
            continue
        if _opens_entry(line, indent):
            entries.append([k, _entry_key(line), line, False])
        elif entries and (b[k - 1].strip() or line[:1].isspace()):
            entries[-1][2] += " " + line.strip()
        else:
            problems.append(f"{where} line {k + 1}: added to {what}, and it is no new entry (a list item, "
                            f"a labelled entry or a link definition): `{_clip(line)}`")
            break
    return [tuple(x) for x in entries], problems


def _reference_heads(o: Outline, h: int, end: int) -> list[Item]:
    """The headings `Reference: <key>` of the references section `(h, end)` (one per source)."""
    return [x for x in o.items if x.kind == "heading" and h < x.line < end
            and REFERENCE_HEADING.fullmatch(re.sub(r"[*_`]", "", x.text).strip())]


def _reference_block(where: str, old: Outline, spans: list[tuple[int, int]], a: list[str], b: list[str], i: int,
                     s: int, e: int) -> tuple[list[tuple[int, str, str, bool]], list[str]]:
    """The entries the added lines `b[s:e]`, inserted before old line `i`, make in a references list, as (line,
    key, text, whether it is a heading `Reference: <key>`), and why they are none. A list made of such
    headings takes a new one, after the entry of the one before it (its link definitions stay last); any
    other list takes list items, labelled entries and link definitions (`_reference_entries`)."""
    h, end = next((h, end) for h, end in spans if h < i <= end)
    heads = _reference_heads(old, h, end)
    if not heads:
        return _reference_entries(where, b, s, e)
    level = heads[0].level
    if not HEADING.match(b[s]):
        if all(LINK_DEFINITION.match(x) or not x.strip() for x in b[s:e]):
            return _reference_entries(where, b, s, e)
        return [], [f"{where} line {s + 1}: added to the references, whose sources are `{'#' * level} Reference: "
                    f"<key>` headings, and it is none: `{_clip(b[s])}` (a source there is a heading of its own with "
                    "its entry under it)"]
    nxt = _resume(a, i)
    if nxt < len(a) and nxt < end and not LINK_DEFINITION.match(a[nxt]) and not (
            (g := HEADING.match(a[nxt])) and len(g.group(1)) <= level):
        return [], [f"{where} line {s + 1}: a reference heading added inside the entry before it, before line "
                    f"{nxt + 1} (`{_clip(a[nxt])}`): a source is added where the entry before it ends"]
    entries, problems = [], []
    cuts = [k for k in range(s, e) if HEADING.match(b[k])] + [e]
    for x, y in zip(cuts, cuts[1:]):
        g = HEADING.match(b[x])
        m = REFERENCE_HEADING.fullmatch(re.sub(r"[*_`]", "", g.group(2) or "").strip())
        if len(g.group(1)) != level or not m:
            problems.append(f"{where} line {x + 1}: added to the references, whose sources are `{'#' * level} "
                            f"Reference: <key>` headings, and it is none: `{_clip(b[x])}`")
            continue
        entries.append((x, m.group("key"), " ".join(t.strip() for t in b[x + 1:y] if t.strip()), True))
    return entries, problems


CITED_AS = re.compile(r"\bcited as\s+[`*_\[]*(?P<key>[\w.\-–/]*\w)", re.IGNORECASE)
TITLE_MARK = re.compile(r"\*[^*\s][^*]*\*|(?<!\w)_[^_\s][^_]*_|\[[^\]]+\]\([^)]*\)|“[^”]+”|\"[^\"]+\"")
PARTICLES = frozenset({"and", "&", "et", "al", "al.", "van", "von", "de", "der", "den", "du", "la", "le", "di", "da",
                       "dos", "del", "ter", "ten", "zu", "y"})


def _authors(entry: str) -> list[str]:
    """The surnames of the authors a reference entry opens with: its text up to its title (in italics, in quotes
    or as a link), a parenthesis, a digit or a colon, read by comma-separated parts while each part is a list
    of names (initials, capitalised words, particles such as `van` or `and`); [] when its first part is none
    (`Every widget has a cog.`)."""
    text = re.sub(r"^\s*(?:[-*+]|\d+\.)\s+", "", entry)
    m = re.search(r"[*_\[“\"(:;]|\d|\s[—–]\s", text)
    out = []
    for part in (text[:m.start()] if m else text).split(","):
        words = part.split()
        if not words:
            continue
        if not all(w.lower() in PARTICLES or w.lstrip("-")[:1].isupper() for w in words):
            break
        out += [w.strip(".") for w in words if w[:1].isupper() and not re.fullmatch(r"(?:[^\W\d_]\.-?)+", w)
                and len(w.strip(".")) > 1]
    return out


def _reference_form(entry: str) -> tuple[bool, bool, bool]:
    """The form of a reference entry, as its neighbours are compared: (it opens with a key, its text after the
    key opens with an author list (`_authors`), it has a title in italics, in quotes or as a link)."""
    text = re.sub(r"^\s*(?:[-*+]|\d+\.)\s+", "", entry)
    key = ENTRY_KEY.match(text)
    rest = re.sub(r"^[\s:.,;—–-]+", "", text[key.end():]) if key else text
    return bool(key), bool(_authors(rest)), TITLE_MARK.search(text) is not None


def _old_references(o: Outline, h: int, end: int) -> list[str]:
    """The texts of the entries of the references section `(h, end)` of the old README (the entry under each
    `Reference: <key>` heading too)."""
    out, cut = [], [h, *(x.line for x in o.items if x.kind == "heading" and h < x.line < end), end]
    for x, y in zip(cut, cut[1:]):
        out += [t for _k, kind, _m, t in _list_entries(o.lines, x + 1, y) if kind in ("item", "link", "bold")]
    return out


def _references_cited(where: str, old: Outline, spans: list[tuple[int, int]], cited: list, text: str) -> list[str]:
    """The reference entries added (`cited`: (old index, (line, key, text, heading))): each names a source a new
    unit cites, by its key, by a `cited as <KEY>` clause whose key the new units use, or by an author's
    surname both carry (`text`: every unit the change adds, refused or not); each is a reference in the form
    of its neighbours (`_reference_form`: its text after its key an author list, or a key alone where the
    keyed neighbours carry no author list, with a title where most of its neighbours have one; a statement
    written as a list item is none), and its list lacks it."""
    problems, seen = [], set()
    for i, (line, key, entry, heading) in cited:
        h, end = next((h, end) for h, end in spans if h < i <= end)
        section = old.lines[h + 1:end]
        indent = min((len(x) - len(x.lstrip()) for x in section if LIST_ITEM.match(x)), default=0)
        keys = {_entry_key(x) for x in section if _opens_entry(x, indent)} - {""}
        keys |= {REFERENCE_HEADING.fullmatch(re.sub(r"[*_`]", "", x.text).strip()).group("key")
                 for x in _reference_heads(old, h, end)}
        firsts = {" ".join(x.split()) for x in section if _opens_entry(x, indent)}
        label = f"{where} line {line + 1}: the reference entry " + (f"`{key}`" if key else f"`{_clip(entry, 40)}`")
        alias = CITED_AS.search(entry)
        names = [key] if key else [alias.group("key")] if alias else _authors(entry)
        if not text.strip():
            problems.append(f"{label} is added with no new unit (an entry is added for a source a new unit cites)")
        elif not any(re.search(rf"(?<![\w]){re.escape(n)}(?![\w])", text) for n in names):
            problems.append(f"{label} names a source no new unit cites (an entry is tied to a new unit by its key, by "
                            "a `cited as <KEY>` clause whose key the unit uses, or by an author's surname both carry)")
        olds = [_reference_form(x) for x in _old_references(old, h, end) if not LINK_DEFINITION.match(x)]
        keyed, authored, titled = _reference_form(entry)
        bare = any(k for k, _a, _t in olds) and not any(a for k, a, _t in olds if k)    # keys with no author list
        title = sum(t for _k, _a, t in olds) * 2 > len(olds)
        if not LINK_DEFINITION.match(entry) and (not (authored or keyed and (bare or not olds))
                                                 or (title and not titled)):
            problems.append(f"{label} is not a reference in the form of its neighbours (an author list"
                            + (" and a title" if title else "") + (", or a key, as theirs" if bare else "") + ")")
        if (key and key in keys) or (not key and " ".join(entry.split()) in firsts):
            problems.append(f"{label} is in the list already")
        if (key or entry) in seen:
            problems.append(f"{label} is added twice")
        seen.add(key or entry)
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


def _outside_units(where: str, s: int, e: int, b: list[str], layer: Layer | Group, units: list[Unit],
                   consumer: str) -> str:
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
            + f": `{_clip(b[s])}`; an addition adds whole new units at the end of a layer (or of a group of one), "
            f"one entry or sentence naming {consumer or 'each consumer'} in the downstream consumers, an entry in the "
            "references for a source a new unit cites, an entry in the supplier's list of suppliers for a roadmap a "
            "new unit needs, and a line of a contents section before the first layer")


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
    """The lines (0-based) of a README's code fences, the fences included."""
    out, fence = set(), ""
    for n, line in enumerate(lines):
        m = FENCE.match(line)
        if fence:
            out.add(n)
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) \
                    and not line.strip()[len(m.group(1)):].strip():
                fence = ""
        elif m:
            out.add(n)
            fence = m.group(1)
    return out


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


# A section id cited with no section sign: one that opens with a letter and holds a `.` or `-` between its
# parts (`AL.0.3.8`, `SR.5.1`, `AS-B11`), as the roadmaps whose ids open with a letter write them.
BARE_ID = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[.:/\-][A-Za-z0-9]+)+['′]?")
BARE_GLUE = r"[`*_\]]*(?:['’]s)?(?:[ \t]*[—–:(,|][ \t]*|[ \t]+)[`*_]*"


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
    names = roadmap_names(active) if any(not own_record(r, name) for r in records) else set()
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
        found = supplier_addition(name, c.old_readme, c.readme, c.old_lean, c.lean, folder=c.folder, roadmaps=names)
        problems += [f"{FOLDER} for {c.supplier}: {p}" for p in found.problems]
        if found.ok and len(found.units) != len(c.units):
            problems.append(f"{FOLDER} for {c.supplier}: {len(found.units)} units added for {len(c.units)} records "
                            "(one record, and one file, for each unit)")
    return carried, problems


def roadmap_names(active: Path) -> set[str]:
    """The names (last path components) of the roadmaps under the active directory `active` of a checkout:
    its folders, at any depth, that hold a README.md."""
    root = Path(active)
    return {p.parent.name for p in root.glob("**/README.md") if p.parent != root} if root.is_dir() else set()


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
                            f"as a new section of its supplier (or here) and record it in {RECORDS}")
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
                      r"|[`*_]*[A-Za-z][A-Za-z0-9]{0,5}(?:[.:/\-][A-Za-z0-9]+)*[.:/\-]\d)")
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


def needs_clauses(lines: list[str], start: int, end: int, labels: Collection[str] = ()) -> str:
    """The `*Needs:*` clauses (`*Prerequisites:*` too, and a clause under a label whose key `labels` holds:
    `_prerequisite_labels`) of the lines `[start, end)`, one per line of the result: each from its label to
    the end of its paragraph (its continuation lines, a list under it included), up to a blank line, a
    heading, a label at the margin or another labelled line."""
    out, k = [], start
    while k < end:
        m = NEEDS.search(lines[k]) or next((x for x in LABELLED.finditer(lines[k]) if labels
                                            and _label_key(x.group("label")) in labels), None)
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


TABLE_MISSING = ("no table of supplier citations: a section this review covers cites another roadmap ({units}); the "
                 "report checks each citation in a table headed `" + TABLE_HEADER + "` (the section on supplier "
                 "additions)")
ROWS_MISSING = ("the table of supplier citations has no row for {pairs} (one row per citation: the section in the "
                "first column, the roadmap and section it cites in the second)")


def _covers(row: list[str], unit: str, roadmap: str) -> bool:
    """Whether a row of the table is about `unit` citing `roadmap`: the unit's id in its first two cells
    (any row, for a unit read whole or identified by its title) and the roadmap's name in the row."""
    text = " ".join(row)
    if not re.search(rf"(?<![\w/]){re.escape(roadmap)}\b", text):
        return False
    if unit == "(whole)" or not re.search(r"\d", unit) or " " in unit:
        return True
    return re.search(rf"(?<![\w.]){re.escape(unit)}(?![\w])", " ".join(row[:2])) is not None


def table_problems(report: str, found: list[tuple[str, list[str]]]) -> list[str]:
    """What the report's table of supplier citations lacks for the citing units `found` (`citing_units`): the
    table itself, or a row for a citation (a unit with an id is matched by its id; a unit identified by its
    title, or a README read whole, only by the roadmap it cites)."""
    if not found:
        return []
    rows = citation_rows(report)
    if not rows:
        listed = ", ".join(f"{uid} cites {', '.join(c)}" for uid, c in found[:6]) + (", …" if len(found) > 6 else "")
        return [TABLE_MISSING.format(units=listed)]
    missing = [(uid, r) for uid, cited in found for r in cited if not any(_covers(row, uid, r) for row in rows)]
    if not missing:
        return []
    return [ROWS_MISSING.format(pairs=", ".join(f"{uid} → {r}" for uid, r in missing[:8])
                                + (", …" if len(missing) > 8 else ""))]


def citation_table_problems(report: str, old: str | None, new: str, own: str,
                            names: Collection[str] | None = None) -> list[str]:
    """The report's missing table of supplier citations, or its missing rows, when a changed unit of `new`
    (against `old`) cites another roadmap (`citing_units`, `table_problems`)."""
    return [f"report: {p}" for p in table_problems(report, citing_units(old, new, own, names))]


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
                        own: str = "") -> list[str]:
    """Under the "add" mode, the findings about a supplier gap that a repair report leaves to another
    roadmap: marked `not actionable in this package`, or `outside this folder` (a repair of a pull-request
    review). A gap is repaired by the supplier addition (or by stating it here), so that answer is refused
    when the finding itself speaks of a gap and names a roadmap on main other than `own` (`roadmaps`; any
    roadmap when None). The finding is read in the review (its title and text) when the section names one
    of its findings; a section of a repair that numbers the points it answers itself (`H01`) is read as
    the finding it restates."""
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
