"""How the content repository's goal reader reads a roadmap's citations of other roadmaps: a copy.

The roadmap repository builds its supplier graph and goal lists with `.github/scripts/gen_umbrella.py`.
That reader takes the edges from the statements of dependency of a README (the `*Needs:*` and
`*Prerequisites:*` labels to the end of their paragraphs, and the subsections headed `Dependencies`),
and reads every citation of another roadmap there by the form it is written in: the roadmap's name and
a first id (`Widgets §1.2`, `Widgets §§1.2`, `Widgets Layer 3`, `Widgets A1.2`, or a bare id after the
name, `Widgets 1.4`), then what continues it (a list, a range, an aside in brackets, a line break). An
id after the first that carries no sign of its own is read "implicitly", under the sign the citation
opened with; when that opener is singular or bare (`§`, `Layer`, none) and the citing README defines a
section of the same id itself, the reader drops it: it may be the citer's own (`drop_ambiguous`).

This module copies the parts of that reader which decide those readings, so that the worker can tell an
agent which citations the reader drops before a README leaves the worker (`depgraph.sign_problems`).
The syntax and the functions between the two markers below are the reader's, as they are there (the
docstrings and comments are this module's). Around them stand two small classes holding what those
functions read of the reader's `Readme` and `Roadmap`, and the module's own entry points (`reading`,
`statement_spans`, `own_ids`, `droppable`, `defines_section`). Two inputs of the reader are the
caller's: the roadmaps a citation can name, and whether a cited roadmap defines an id (`known`, asked of
a section id written with a hyphen or a minus, `§C-1.1`, `C−1.1`); the reader also reads, inside
statements, a CamelCase name before a sign that no roadmap has, which this copy does not.

Keep the copy equal to the reader: a change there that this copy misses makes the worker refuse what
the reader reads, or pass what it drops. `tests/test_citereader.py` compares the two when
`TAUCETI_ROADMAP_READER` names the reader's file (OPERATORS.md, "Citations of other roadmaps on supplier
lines").
"""

from __future__ import annotations

import bisect
import re

# --- the reader's syntax and functions: keep equal to `gen_umbrella.py` -----------------------------------------
COLON_PART = r":[a-z]+(?:-[a-z]+)*(?:\.[0-9A-Za-z](?:[\w.]*[0-9A-Za-z])?)?"
COLON = r"(?:" + COLON_PART + r")*"
LETTERED_ID = r"[A-Z]+(?:\.[A-Z]+)*" + COLON + r"(?![\w]|[.\-]\w)"
LETTERED_ID_RE = re.compile(LETTERED_ID)
CITE_TAIL = (r",?\s+(?:§§?\s?(?P<sec>[0-9A-Za-z](?:[\w.]*[0-9A-Za-z])?" + COLON + r")|Layers?\s+(?P<layer>\d+|"
             + LETTERED_ID + r")|(?P<pre>[A-Z]{1,3}\d+(?:\.[0-9A-Za-z]+)+" + COLON + r"))")
TOK = r"[0-9A-Za-z](?:[0-9A-Za-z.]*[0-9A-Za-z])?" + COLON
HYPH = r"[A-Z]{1,4}-[A-Z]{0,2}\d+[a-z]?(?:\.\d+[a-z]?)*(?![\w-]|\.\w)"
SIGNED_TOK = r"[0-9A-Za-z](?:[\w.]*[0-9A-Za-z])?" + COLON
GAP = r"[ \t]*(?:\n[ \t>]*)?"
CLAUSE = re.compile(r"[ \t]?\((?:[a-z]|[ivx]{1,5}|\d{1,2}|[a-z]?\d?′{1,2}|[a-z]\d)\)")
ASIDE = re.compile(r"[ \t]?\((?:[^()\n]|\n(?![ \t]*\n))*\)")
LIST_SEP = re.compile(r"(?:," + GAP + r"(?:(?:and|or)" + GAP + r")?|(?:[ \t]+|[ \t]*\n[ \t]*)(?:and|or)" + GAP
                      + r"|[ \t]*&[ \t]*)")
RANGE_SEP = re.compile(r"(?:[ \t]*–" + GAP + r"|-)")
SIGN = re.compile(r"§§?[ \t]?")
LAYER_WORD = re.compile(r"[Ll]ayers?[ \t]+")
OWN_AFTER = re.compile(r"[ \t]+(?:(?:of|in)[ \t]+(?:this|the[ \t]+present)\b|here\b|below\b|above\b)")
LETTERS = re.compile(r"^[A-Za-z]*")
LAYER_ID = r"(?:[A-Z]{1,4}\.?)?\d+(?:\.\d+)*[A-Za-z]{0,2}(?![\w])" + COLON
LAYER_ANY = r"(?:" + LAYER_ID + "|" + LETTERED_ID + ")"
LAYER_SUFFIX = re.compile(r"(?:(?:\.\d+)*[A-Za-z]{1,2}(?![\w])|(?:\.\d+)+(?![\w]))" + COLON
                          + r"|(?:" + COLON_PART + r")+")
SIGNED_TOK_RE = re.compile(SIGNED_TOK)
TOK_RE = re.compile(TOK)
LAYER_ID_RE = re.compile(LAYER_ID)
LAYER_ANY_RE = re.compile(LAYER_ANY)
HYPH_OR_TOK_RE = re.compile(HYPH + "|" + TOK)
DASHES = "‐‑‒−"
DASHED_RE = re.compile(r"[A-Z]{1,4}[-" + DASHES + r"][A-Z]{0,2}\d+[a-z]?(?:\.\d+[a-z]?)*" + COLON + r"(?![\w"
                       + DASHES + r"-]|\.\w|" + COLON_PART + r")")
AS_HYPHEN = str.maketrans(DASHES, "-" * len(DASHES))
WORDS = re.compile(r"[A-Za-z0-9]+")
OF_NAME_LEAD = r"(?:(?:[ \t]*–[ \t]*|-)(?:§§?[ \t]?)?" + TOK + r")?"
QUOTE_END = re.compile(r'(?:[^"\n]|\n(?![ \t]*\n))*"')
# the reader's `ASIDE_CUES["consumer verb"]`, the one entry of that table the copied syntax reads
CONSUMER_VERBS = ("consumes?", "uses?", "needs?", "requires?", r"depends?\s+on", r"rel(?:y|ies)\s+on",
                  r"builds?\s+on", "imports?", "appl(?:y|ies)", "calls?", "invokes?", "speciali[sz]es?",
                  "extends?", "refines?")
LETTERED_IN_PROSE = re.compile(r"[ \t]+(?!(?:and|or|of|is|are|was|were|for|in|to|as|"
                               + "|".join(CONSUMER_VERBS) + r")\b)[a-z]")
CODE_NAME = re.compile(r"`(?:TauCetiRoadmap\.)?([A-Za-z0-9]+)`")
PREFIXED_NAME = re.compile(r"\bTauCetiRoadmap\.([A-Za-z0-9]+)\b(?!\.\w)")
WORD_SIGN = re.compile(r"§|\b(?:Sections?|Layers?)\b")
FENCE_OPEN = re.compile(r" {0,3}(`{3,}|~{3,})(.*)$")
FENCE_CLOSE = re.compile(r" {0,3}(`{3,}|~{3,})[ \t]*\r?$")
HEADING = re.compile(r"^(#{1,6})\s+(.*?)\s*(?:(?<=[ \t])#+)?\s*$")
BOLD = re.compile(r"^\s*(?:[-*+]\s+|\d+\.\s+)?\*\*(.+?)\*\*(.*)$")
KEYWORD = r"(?:(?:Layer|Section|Part|Step|Stage|Target|Theorem|Appendix)\s+)"
END_OF_ID = r"(?=$|[\s,;)—–]|:(?![a-z])|\.(?:\s|$)|\*)"
ORDERED_ID = re.compile(r"\s*(?:§\s?)?(?:" + KEYWORD + r")?§?\[?(" + HYPH + "|" + TOK + r")\]?" + END_OF_ID)
LABEL_NOTE = r"(?:[ \t]+\((?:[^()\n]|\n(?![ \t]*\n))+\))?"
NEEDS_LABEL = re.compile(r"(?:\*(?:Needs|Prerequisites)" + LABEL_NOTE + r":\*|\*\*(?:Needs|Prerequisites)" + LABEL_NOTE
                         + r":\*\*)(?=\s|$)")
NEXT_LABEL = re.compile(r"\s\*{1,2}[A-Z][\w ’'-]{0,40}\s*:\*{1,2}")
BLOCK_START = re.compile(r"\s*(?:#|[-*+]\s|\d+\.\s|```|~~~|>|\|)")
ITALIC_LABEL = r"\*[A-Z][\w ’'-]{0,40}(?:[ \t]+\([^()\n]*\))?:\*|\*(?:Needs|Prerequisites)[ \t]+\([^()\n]*$"
LINE_LABEL = re.compile(r"\s*(?:[-*+]\s+|\d+\.\s+)?(?:\*\*[^\s*]|" + ITALIC_LABEL + ")")


def has_digit(t: str) -> bool:
    return any(c.isdigit() for c in t)


def prefix(t: str) -> str:
    return LETTERS.match(t).group(0)


def name_alternation(names) -> str:
    """The names as an alternation, the longest first."""
    return "|".join(map(re.escape, sorted(set(names), key=lambda n: (-len(n), n))))


def cite_pattern(names) -> re.Pattern | None:
    """The base pattern of the citations of the roadmaps `names` (a name and its first id); None for no name."""
    return re.compile(r"\b(" + name_alternation(names) + r")\b" + CITE_TAIL) if names else None


def cited_id(m: re.Match) -> tuple[str, bool]:
    """(the id, whether it is a layer) of a match of `cite_pattern`."""
    return (m.group("layer") or m.group("sec") or m.group("pre")).rstrip("."), bool(m.group("layer"))


class Cite:
    """One id a README cites: `line`, where the id is written; `pos`, where the citation begins; `form`, how
    it was read (`base`, `bare`, `list/implicit/§`, ...); `at`, the offset of the id itself."""

    __slots__ = ("citer", "line", "pos", "cited", "kind", "id", "form", "range_of", "at", "end")

    def __init__(self, citer, line, pos, cited, kind, ident, form, range_of=None, at=None, end=None):
        self.citer, self.line, self.pos, self.cited = citer, line, pos, cited
        self.kind, self.id, self.form, self.range_of = kind, ident, form, range_of
        self.at = at
        self.end = end


def _line_of(starts: list[int], pos: int) -> int:
    return bisect.bisect_right(starts, pos)


def _accept(tok: str, prev: str, kind: str, signed: bool) -> bool:
    """Whether a token after a list separator goes on with the list (and is not prose)."""
    if not has_digit(tok):
        return False
    if kind == "layer":
        return bool(LAYER_ID_RE.fullmatch(tok)) or (prefix(prev) != "" and prefix(tok) == prefix(prev))
    if tok[0].isdigit():
        return signed or "." in tok or tok[-1].isalpha()
    return prefix(tok) == prefix(prev) or (signed and "." in tok)


def of_name(alt: str) -> str:
    """`of Name` after a reference: what makes the reference that roadmap's (the reverse form)."""
    return r"[ \t]+of[ \t]+(?:the[ \t]+roadmap[ \t]+)?(?:\*\*)?(" + alt + r")\b(?:\*\*)?"


def _continue(text: str, pos: int, first: str, kind: str, signed: bool, before_of: re.Pattern | None = None,
              hyphenated=None):
    """The ids that go on with a citation whose first id ends at `pos`: [(kind, id, start, range_of, how)],
    `how` being `range`, `explicit` (with a sign or `Layer` of its own) or `implicit`. An aside in brackets
    after an id is read past; an id followed by `of Name` is left to that form; a section id where
    `hyphenated` finds a hyphenated one is that id."""
    def widened(t, k, signed):
        h = hyphenated(t.start(), signed) if hyphenated and k == "section" and t else None
        return (h[0], t.start(), h[1]) if h else (t.group(0), t.start(), t.end()) if t else None

    out, prev = [], first
    while True:
        p = pos
        m = CLAUSE.match(text, p)
        if m:
            p = m.end()
        r = RANGE_SEP.match(text, p)
        if r:
            q = r.end()
            s = SIGN.match(text, q)
            lettered = LETTERED_ID_RE.match(text, q) if kind == "layer" and not s and r.group(0).strip() == \
                r.group(0) else None
            t = widened(lettered or (SIGNED_TOK_RE if s else TOK_RE).match(text, s.end() if s else q), kind,
                        signed or bool(s))
            if t and (lettered or _accept(t[0], prev, kind, signed or bool(s))) \
                    and not OWN_AFTER.match(text, t[2]) and not (before_of and before_of.match(text, t[2])):
                out.append((kind, t[0].rstrip("."), t[1], prev, "range"))
                prev, pos = t[0], t[2]
                continue
        for skip in (None, ASIDE):
            q = p
            if skip is not None:
                a = skip.match(text, p)
                if not a:
                    continue
                q = a.end()
            sep = LIST_SEP.match(text, q)
            if not sep:
                continue
            q = sep.end()
            new_kind, new_signed = kind, signed
            s = SIGN.match(text, q)
            lw = LAYER_WORD.match(text, q)
            lettered = None
            if s:
                q, new_kind, new_signed = s.end(), "section", True
                t = SIGNED_TOK_RE.match(text, q)
            elif lw:
                q, new_kind = lw.end(), "layer"
                t = LAYER_ANY_RE.match(text, q)
            else:
                lettered = LETTERED_ID_RE.match(text, q) if kind == "layer" else None
                lettered = None if lettered and sep.group(0).strip() == "," and \
                    LETTERED_IN_PROSE.match(text, lettered.end()) else lettered
                t = lettered or HYPH_OR_TOK_RE.match(text, q)
            t = widened(t, new_kind, new_signed)
            if not t or OWN_AFTER.match(text, t[2]) or before_of and before_of.match(text, t[2]):
                continue
            tok = t[0].rstrip(".")
            if s and has_digit(tok) or lw or lettered or _accept(tok, prev, kind, signed):
                out.append((new_kind, tok, t[1], None, "explicit" if (s or lw) else "implicit"))
                kind, signed, prev, pos = new_kind, new_signed, tok, t[2]
                break
        else:
            return out


def extra_patterns(names) -> list[tuple[str, re.Pattern]]:
    """The forms of a citation besides the base pattern: lower-case `layer`, prefixed layers, bare ids, in
    brackets, in bold or code font, after `Conventions`, a quoted heading, and `§3.4 of Name`."""
    alt = name_alternation(names)
    return [
        ("lowlayer", re.compile(r"\b(" + alt + r")\b,?[ \t]+layers?[ \t]+(?P<layer>" + LAYER_ANY + ")")),
        ("prefixlayer", re.compile(r"\b(" + alt + r")\b,?[ \t]+Layers?[ \t]+(?P<layer>[A-Z]{1,4}\.?\d+(?:\.\d+)*"
                                   r"[A-Za-z]{0,2}(?![\w])" + COLON + r")")),
        ("bare", re.compile(r"\b(" + alt + r")\b(?:,[ \t]+(?=[A-Z]{1,4}\.?\d)|[ \t]+)(?P<tok>" + HYPH + "|" + TOK + r")(?![\w])")),
        ("paren", re.compile(r"\b(" + alt + r")\b[ \t]+\((?:§§?[ \t]?(?P<sec>" + SIGNED_TOK + r")|Layers?[ \t]+"
                             r"(?P<layer>" + LAYER_ANY + "))")),
        ("marked", re.compile(r"(?:\*\*|`)(?:[A-Za-z]+/)?(" + alt + r")(?:\*\*|`),?[ \t]+\(?(?:§§?[ \t]?(?P<sec>"
                              + SIGNED_TOK + r")|Layers?[ \t]+(?P<layer>" + LAYER_ANY + "))")),
        ("conventions", re.compile(r"\b(" + alt + r")\b,?[ \t]+\(?(?:its[ \t]+)?Conventions,?[ \t]+and[ \t]+"
                                   r"(?:§§?[ \t]?(?P<sec>" + SIGNED_TOK + r")|Layers?[ \t]+(?P<layer>"
                                   + LAYER_ANY + "))")),
        ("quoted", re.compile(r"\b(" + alt + r")\b,?[ \t]+\"(?:§§?[ \t]?(?P<sec>" + SIGNED_TOK + r")|Layers?[ \t]+"
                              r"(?P<layer>" + LAYER_ANY + "))")),
        ("reverse", re.compile(r"(?:§[ \t]?(?P<sec>" + SIGNED_TOK + r")|\bLayer[ \t]+(?P<layer>" + LAYER_ANY
                               + r"))" + of_name(alt))),
    ]


def opener(match_text: str) -> str:
    """How a citation opens: `§§`, `§`, `Layers`, `Layer` or `bare` (an id with no sign)."""
    if "§§" in match_text:
        return "§§"
    if "§" in match_text:
        return "§"
    m = re.search(r"\b[Ll]ayers?\b", match_text)
    return m.group(0).capitalize() if m else "bare"


def _bare_ok(tok: str) -> bool:
    """Whether a token right after a roadmap's name, with no sign, reads as a section id (`1.4`, `7a`,
    `A1.2`) and not as a year, a count or a word."""
    head, colon, rest = tok.partition(":")
    if colon and not re.fullmatch(COLON, colon + rest):
        return False
    tok = head
    if not has_digit(tok):
        return False
    if re.fullmatch(HYPH, tok):
        return True
    if tok[0].isdigit():
        return "." in tok or tok[-1].isalpha()
    return bool(re.fullmatch(r"[A-Z]{1,4}(?:\.[A-Z]+)*\.?\d+[a-z]?(?:\.\d+[a-z]?)*(?:\.[A-Z]{1,3})?", tok))


def present_names(text: str, names: set[str], citer: str) -> set[str]:
    """The roadmaps among `names`, `citer` aside, whose name occurs in `text`."""
    return (set(WORDS.findall(text)) & names) - {citer}


def read_citations(text: str, names: set[str], citer: str, known=None) -> list[Cite]:
    """Every id the README `text` of `citer` cites among the roadmaps `names`, one `Cite` each, as the
    reader reads it. `known(name, id)`, when given, says whether the roadmap `name` defines the section
    `id`: it decides whether a section id written with a hyphen or a minus is one id."""
    present = present_names(text, names, citer)
    if not present:
        return []

    def hyphenated(name: str):
        def at(pos: int, signed: bool = True):
            m = DASHED_RE.match(text, pos) if known else None
            if not m:
                return None
            ident = m.group(0).translate(AS_HYPHEN)
            head, _, tail = ident.partition("-")
            if m.group(0)[len(head)] == "-" and known(name, head) and known(name, tail) \
                    or not signed and not known(name, ident):
                return None
            return ident, m.end()
        return at

    lines = text.split("\n")
    starts, pos = [], 0
    for line in lines:
        starts.append(pos)
        pos += len(line) + 1
    hit = set()
    for n in present:
        i = text.find(n)
        while i >= 0:
            hit.add(_line_of(starts, i))
            i = text.find(n, i + 1)
    hit = sorted(hit)
    pattern = cite_pattern(present)
    before_of = re.compile(OF_NAME_LEAD + of_name(name_alternation(present)))
    out: list[Cite] = []
    taken: set[int] = set()
    for no in hit:
        line, off = lines[no - 1], starts[no - 1]
        for m in pattern.finditer(line):
            first, layer = cited_id(m)
            kind = "layer" if layer else "section"
            taken.add(off + m.start())
            end, form = m.end(), "base"
            ext = LAYER_SUFFIX.match(line, m.end()) if layer else None
            if ext:
                first, end, form = first + ext.group(0), m.end() + len(ext.group(0)), "base+suffix"
            h = hyphenated(m.group(1))(off + m.start("sec")) if m.group("sec") else None
            if h:
                first, end = h[0], h[1] - off
            if before_of.match(line, end):
                continue
            at = off + m.start()
            first_at = off + m.start("layer" if layer else "sec" if m.group("sec") else "pre")
            out.append(Cite(citer, no, at, m.group(1), kind, first, form, None, first_at))
            op = opener(m.group(0))
            for k, ident, p, rng, how in _continue(text, off + end, first, kind, bool(m.group("sec")), before_of,
                                                   hyphenated(m.group(1))):
                out.append(Cite(citer, _line_of(starts, p), at, m.group(1), k, ident, f"list/{how}/{op}", rng, p))
    flat = text.replace("\n", " ")
    for m in pattern.finditer(flat):
        span = text[m.start():m.end()]
        if span.count("\n") != 1 or m.start() in taken:
            continue
        nxt = text[m.start() + span.index("\n") + 1:]
        if re.match(r"[ \t]*(?:$|\n|#|[-*+|>]\s|\d+\.\s)", nxt):
            continue
        first, layer = cited_id(m)
        kind = "layer" if layer else "section"
        no, ln = _line_of(starts, m.start()), _line_of(starts, m.end() - 1)
        taken.add(m.start())
        end = m.end()
        ext = LAYER_SUFFIX.match(text, m.end()) if layer else None
        if ext:
            first, end = first + ext.group(0), m.end() + len(ext.group(0))
        h = hyphenated(m.group(1))(m.start("sec")) if m.group("sec") else None
        if h:
            first, end = h
        if before_of.match(text, end):
            continue
        first_at = m.start("layer" if layer else "sec" if m.group("sec") else "pre")
        out.append(Cite(citer, ln, m.start(), m.group(1), kind, first, "wrapped", None, first_at))
        op = opener(m.group(0))
        for k, ident, p, rng, how in _continue(text, end, first, kind, bool(m.group("sec")), before_of,
                                               hyphenated(m.group(1))):
            out.append(Cite(citer, _line_of(starts, p), m.start(), m.group(1), k, ident, f"wrapped+list/{how}/{op}",
                            rng, p))
    for form, pat in extra_patterns(present):
        for no in hit:
            line, off = lines[no - 1], starts[no - 1]
            for m in pat.finditer(line):
                name = m.group(1) if form != "reverse" else m.group(m.lastindex)
                npos = off + (m.start(1) if form != "reverse" else m.start())
                if npos in taken or (form == "reverse" and -npos in taken):
                    continue
                if form == "reverse":
                    npos = -npos
                if form == "bare":
                    tok, end = m.group("tok").rstrip("."), m.end("tok")
                    h = hyphenated(name)(off + m.start("tok"), False)
                    if h:
                        tok, end = h[0], h[1] - off
                    if not _bare_ok(tok) or OWN_AFTER.match(line, end):
                        continue
                    kind, first, signed, group = "section", tok, False, "tok"
                elif form in ("lowlayer", "prefixlayer") or m.group("layer"):
                    kind, first, signed, end, group = "layer", m.group("layer"), False, m.end("layer"), "layer"
                else:
                    kind, first, signed, end, group = "section", m.group("sec").rstrip("."), True, m.end("sec"), "sec"
                    h = hyphenated(name)(off + m.start("sec")) if form != "reverse" else None
                    if h:
                        first, end = h[0], h[1] - off
                if form != "reverse" and before_of.match(line, end):
                    continue
                taken.add(npos)
                at = off + m.start()
                close = QUOTE_END.match(text, off + end) if form == "quoted" else None
                stop = off + m.end() if form == "reverse" else close.end() if close else None
                out.append(Cite(citer, no, at, name, kind, first, form, None, off + m.start(group), stop))
                if form == "reverse":
                    continue
                op = opener(m.group(0))
                for k, ident, p, rng, how in _continue(text, off + end, first, kind, signed, before_of,
                                                       hyphenated(name)):
                    out.append(Cite(citer, _line_of(starts, p), at, name, k, ident, f"{form}+list/{how}/{op}", rng, p))
    return out


def plain_names(text: str, names: set[str]) -> str:
    """`text` with each roadmap name in code font or after the package prefix written plainly, offsets kept."""
    def plain(m):
        name = m.group(1)
        return " " * (len(m.group(0)) - len(name)) + name if name in names else m.group(0)
    return PREFIXED_NAME.sub(plain, CODE_NAME.sub(plain, text))


def words_table(names) -> dict[str, str]:
    """Each roadmap's name by its lower case; a key two names share names neither."""
    table: dict[str, str | None] = {}
    for n in sorted(names):
        table[n.lower()] = None if n.lower() in table else n
    return {k: n for k, n in table.items() if n is not None}


def named_in_words(text: str, table: dict[str, str], own: str) -> str:
    """`text` with each roadmap named in words right before a sign (`Spectral widgets §2.1`) written as its
    name, and the README's own roadmap so named blanked out; offsets and line breaks are kept."""
    if not table:
        return text
    longest = max(map(len, table))
    pieces, done, floor = [], 0, 0
    for m in WORD_SIGN.finditer(text):
        i, breaks = m.start(), 0
        while i > floor and text[i - 1] in " \t\n":
            i -= 1
            breaks += text[i] == "\n"
        found, key, letters, end = None, "", 0, i
        while breaks <= 1:
            k = i
            while k > floor and text[k - 1].isalnum():
                k -= 1
            if k == i or letters + i - k > longest or not text[k:i].isascii() or (k > 0 and text[k - 1] in "_."):
                break
            key, letters = text[k:i].lower() + key, letters + i - k
            if key in table:
                found = (k, table[key])
            j = k
            while j > floor and text[j - 1] in " \t":
                j -= 1
            if j > floor and text[j - 1] == "\n":
                j -= 1
                breaks += 1
            while j > floor and text[j - 1] in " \t-":
                j -= 1
            if j == k:
                break
            i = j
        floor = m.end()
        if found is None or text[found[0]:end] == found[1]:
            continue
        start, name = found
        run = text[start:end]
        if name == own:
            new = re.sub(r"[^\n]", " ", run)
        else:
            gap = len(run) - len(name)
            line = min(run.find("\n"), gap - 1) if "\n" in run else -1
            new = (" " * gap if line < 0 else " " * line + "\n" + " " * (gap - line - 1)) + name
        pieces += [text[done:start], new]
        done = end
    return "".join(pieces) + text[done:] if pieces else text


def drop_ambiguous(cites: list[Cite], own_ids: set[str]) -> list[Cite]:
    """The citations the reader keeps: an id read from a list with no sign of its own after a singular
    or bare opener is dropped when the citing README defines a section of that id (`own_ids`)."""
    return [c for c in cites if not ("/implicit/" in c.form and c.form.rsplit("/", 1)[1] in ("§", "Layer", "bare")
                                     and c.kind == "section" and c.id in own_ids)]


def definitions(readme: str) -> list[tuple[int, str, str, str]]:
    """The README's lines outside code fences, as (line number, `heading` | `bold` | `other`, label, rest)."""
    out = []
    lines = readme.split("\n")
    for no, (line, fenced) in enumerate(zip(lines, fenced_lines(lines)), 1):
        if fenced:
            continue
        h = HEADING.match(line)
        if h:
            out.append((no, "heading", h.group(2), ""))
            continue
        b = BOLD.match(line)
        if b:
            out.append((no, "bold", b.group(1), b.group(2)))
            continue
        out.append((no, "other", line, ""))
    return out


def fenced_lines(lines: list[str]) -> list[bool]:
    """Whether each line belongs to a fenced code block, its fences included."""
    out, fence = [], None
    for line in lines:
        if fence is None:
            m = FENCE_OPEN.match(line)
            if m and not (m.group(1)[0] == "`" and "`" in m.group(2)):
                fence = m.group(1)
            out.append(fence is not None)
        else:
            out.append(True)
            m = FENCE_CLOSE.match(line)
            if m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence):
                fence = None
    return out


def blank_fences(text: str, fenced: list[bool]) -> str:
    """`text` with each line `fenced` flags blanked, line breaks kept."""
    return "\n".join(" " * len(line) if f else line for line, f in zip(text.split("\n"), fenced, strict=True))


def _masked(text: str) -> str:
    """`text` with code spans and asides in brackets blanked out, offsets kept."""
    text = re.sub(r"`[^`\n]*`", lambda m: " " * len(m.group(0)), text)
    prev = None
    while prev != text:
        prev = text
        text = re.sub(r"\([^()]*\)", lambda m: " " * len(m.group(0)), text)
    return text


def needs_spans(rd: Readme) -> list[tuple[int, int, int]]:
    """(line, start, end) of the text of every `*Needs:*` or `*Prerequisites:*` label outside code fences,
    to the end of its paragraph and cut at the next label in it."""
    out = []
    lines, starts, text = rd.lines, rd.starts, rd.text
    for no, _kind, _label, _rest in rd.rows:
        line = lines[no - 1]
        if "*Needs" not in line and "*Prerequisites" not in line:
            continue
        pos, eol = starts[no - 1], starts[no - 1] + len(line)
        reach = starts[no] + len(lines[no]) if no < len(lines) else len(text)
        while (m := NEEDS_LABEL.search(text, pos, reach)) is not None and m.start() < eol:
            pos = m.end()
            j = bisect.bisect_right(starts, m.end() - 1)
            while j < len(lines) and lines[j].strip() and not BLOCK_START.match(lines[j]) \
                    and not LINE_LABEL.match(lines[j]):
                j += 1
            a = m.end()
            b = starts[j - 1] + len(lines[j - 1])
            found = NEXT_LABEL.search(_masked(rd.text[a:b]))
            out.append((no, a, a + found.start() if found else b))
    return out


class Readme:
    """What the copied functions read of the reader's `Readme`: the text, its lines, the offset of each line,
    and its rows (`definitions`)."""

    def __init__(self, text: str):
        self.text = text
        self.lines = text.split("\n")
        self.starts = [0]
        for line in self.lines[:-1]:
            self.starts.append(self.starts[-1] + len(line) + 1)
        self.rows = definitions(text)
        self._ordered = None

    def ordered_ids(self) -> list[tuple[int, str]]:
        """(line, id) of every heading or bold label that opens with a section id, in order."""
        if self._ordered is None:
            self._ordered = []
            for no, kind, label, _rest in self.rows:
                if kind in ("heading", "bold"):
                    m = ORDERED_ID.match(label)
                    if m and has_digit(m.group(1)):
                        self._ordered.append((no, m.group(1)))
        return self._ordered


class Roadmap:
    """What the copied functions read of the reader's `Roadmap`: its README."""

    def __init__(self, text: str):
        self.readme = Readme(text)
        self._deps = None

    def heading_rows(self) -> list[tuple[int, int]]:
        """(line, level) of every heading outside code fences."""
        lines = self.readme.lines
        return [(no, len(lines[no - 1]) - len(lines[no - 1].lstrip("#")))
                for no, kind, _l, _r in self.readme.rows if kind == "heading"]

    def dependency_subsections(self) -> list[tuple[int, int, int, int]]:
        """(line, level, start, end) of every subsection headed `Dependencies`, to the next heading
        of the same or a higher level."""
        if self._deps is None:
            rd = self.readme
            heads = self.heading_rows()
            self._deps = []
            for i, (no, lvl) in enumerate(heads):
                if HEADING.match(rd.lines[no - 1]).group(2).strip() != "Dependencies":
                    continue
                end = len(rd.lines)
                for nxt, nl in heads[i + 1:]:
                    if nl <= lvl:
                        end = nxt - 1
                        break
                start = rd.starts[no] if no < len(rd.lines) else len(rd.text)
                self._deps.append((no, lvl, start, max(start, rd.starts[end - 1] + len(rd.lines[end - 1]))))
        return self._deps


# --- end of the copy -----------------------------------------------------------------------------------------


def droppable(c: Cite) -> bool:
    """Whether the reader drops `c` when the citing README defines a section of its id (`drop_ambiguous`): an
    id read implicitly, as a section, after a singular or bare opener."""
    return "/implicit/" in c.form and c.form.rsplit("/", 1)[1] in ("§", "Layer", "bare") and c.kind == "section"


def reading(text: str, names: set[str], own: str) -> str:
    """The README `text` as the reader reads its citations: roadmap names in code font or after the package
    prefix, and named in words before a sign, written plainly; code fences blanked. Offsets are kept."""
    read = named_in_words(plain_names(text, names), words_table(names), own)
    return blank_fences(read, fenced_lines(text.split("\n")))


def statement_spans(text: str) -> list[tuple[int, int]]:
    """(start, end) offsets of the README's statements of dependency, as the reader takes them: the text of
    every `*Needs:*` or `*Prerequisites:*` label (`needs_spans`), and every subsection headed `Dependencies`
    (`Roadmap.dependency_subsections`)."""
    rm = Roadmap(text)
    return [(a, b) for _no, a, b in needs_spans(rm.readme)] + [(a, b) for _no, _l, a, b in rm.dependency_subsections()]


def own_ids(text: str) -> set[str]:
    """The ids the README's headings and bold labels open with: those the reader takes for its own."""
    return {i for _no, i in Readme(text).ordered_ids()}


def defines_section(readme: str, ident: str) -> bool:
    """Whether the README `readme` defines the section `ident`, the question the reader asks of the cited
    roadmap before it reads a hyphenated id as one (`read_citations`'s `known`): an id that holds a digit and
    that a heading or a bold label of the README carries (`openroadmaps.defined`). The reader's own answer
    (`find_definition`) has more ways to find a definition; this one agrees with it on every question the
    reader asks of the roadmaps of the content repository today, and never takes the letters before a hyphen
    (`OI` of `OI-B29`) for an id."""
    from .openroadmaps import defined
    return has_digit(ident) and defined(readme, ident)
