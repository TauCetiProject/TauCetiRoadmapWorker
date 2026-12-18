"""The supplier graph between roadmaps, its check against the merge order, and the merge chain.

Ported from the maintainer's decycle/depcheck_units.py, depcheck.py and merge_order.py, as pure
functions over README texts (no /tmp lists, no hard-coded pull requests or bundles):

* `units(text)` yields the README lines and clauses that name suppliers (never a prose sentence of
  the opening, the overview before the first `##` heading, which names consumers too): `*Needs:*` clauses (cut
  at their first sentence end), lines saying "Supplied by", "supplier", "prerequisites are", rows
  of supplier tables, supplier-contract bullets, `### From <Name>` headings and the sentences of a
  `### Dependencies` section, minus anything that describes consumers: a consumers section
  (`## Downstream consumers` and every heading nested in it; any heading that says "consum",
  "export", "outbound" or "downstream" up to the next heading) and, in a prose line, a sentence
  "X consumes ..." of another roadmap X.
* `supplier_edges(readmes, ...)` turns those into edges consumer -> supplier. A roadmap the README
  names as its consumer (`declared_consumers`: listed in a consumers section, "X consumes ...",
  "consumed by X") is a supplier only where an explicit supplier statement names it (a `*Needs:*`
  clause, a `### From` heading, a supplier table or contract bullet, a `### Dependencies`
  sentence), never by a mention in a prose line that happens to say "supplier".
* `check_order(edges, order, ...)` reports UPWARD edges (a supplier later in the merge order),
  CYCLEs and roadmaps missing from the order: every one is a design defect. A roadmap already on the
  content repository's main (`merged`) is a supplier available to every pull request: an edge to it
  is never UPWARD, it is not checked as a consumer, and a cycle among such roadmaps alone is not
  reported. The merge order is the order of the open pull requests; where it lists a roadmap on
  main means nothing.
* `open_cycles(name, readme, texts, ...)` reports the cycles of one roadmap through other open pull
  requests, from the READMEs at their heads: the merge order lists the board's roadmaps and the
  managed pull requests, so a roadmap that exists only in another author's open pull request, and
  cites this one back, is invisible to `check_order`.
* `move_after_suppliers(...)` and `repair_upward(...)` repair an UPWARD edge of a listed roadmap by
  moving it right after its last supplier, unless one of its consumers comes no later than that
  supplier (the move would put a supplier after a consumer).
* `merge_chain(...)` is the transitive closure of a roadmap's downward suppliers among the open
  pull requests, in merge-order rank: what must merge before it. The PR paragraph carries this
  chain only, never a position number, because a position in a moving list goes stale the moment
  another pull request opens or merges.
* `sign_problems(text, own, names)` finds the citations of other roadmaps, in the statements of dependency
  (`*Needs:*` lines, `### Dependencies` subsections), in a form the content repository's goal reader drops
  or misreads: a list after a singular or bare opener (`Name §2.5, and 3.4`, `Name 1.3, 7.1`), whose ids
  the reader reads with no sign of their own it drops when the citing README has a section of that number
  (read by `citereader`, a copy of that reader), and a private shorthand (`base 4.7`, `1.2 there`), whose
  ids it reads as the citing roadmap's own. None of this shows while the cited roadmaps are absent from the
  tree, so no other check sees it.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections import Counter, defaultdict

from . import citereader, sectiontags

EXCL = re.compile(
    r"consumed by|consumer|(?i:downstream)|\bNo\b[^.]{0,80}\binput\b|not an input|not a prerequisite|supplies to|"
    r"exports? to|\b(?:It|it|This|this|this result|which|that|section|layer|roadmap) supplies\b|supplies [A-Z][a-z]+[A-Z]|"
    r"outbound|scope boundary|specializ(?:ation|es) of|is an outbound")
DEPCONS = re.compile(
    r"consum|consumes?\b|used by|asks? for|not a prerequisite|re-?export|export|downstream|outbound|belongs? to|owned by|"
    r"kept as a hypothesis|are [A-Z][A-Za-z0-9]+ [A-Z0-9.–-]+'s", re.I)
NAME = re.compile(r"\b([A-Z][A-Za-z0-9]+(?:PartII|PartIII|PartIV)?)\b")
# The roots of the pinned libraries' file paths and module names: a CamelCase component of
# `TauCeti/Algebra/AlgebraicGroup/FunctorOfPoints.lean` or of `TauCeti.CategoryTheory.Sites.Foo` names a
# file or a namespace, not the roadmap of the same name (2026-11-19: a supplier table that located a
# declaration in `.../FunctorOfPoints.lean` made its pull request wait for the FunctorOfPoints roadmap).
LIBRARY_ROOTS = frozenset({"TauCeti", "Mathlib", "Batteries", "Std", "Lean", "Aesop", "Qq", "Plausible"})
PATH_BEFORE = re.compile(r"[\w./]+$")
HEADING = re.compile(r"(#{1,6})(?:\s|$)")
# A line that says it names suppliers (`_units`).
SUPPLY_LINE = re.compile(r"\*Needs:\*|^\s*Needs:|Supplied by|\| *Supplied|supplies|supplier"
                         r"|prerequisites? (?:are|is|:)")


def _path_before(text: str, end: int) -> str:
    """What `PATH_BEFORE` finds in `text[:end]` ('' when nothing): the word characters, dots and slashes that
    end there (or before a newline that ends it, where `$` also matches), read backwards from `end` rather
    than searched for from the start of the text at every name."""
    if end and text[end - 1] == "\n":
        end -= 1
    start = end
    while start and (text[start - 1].isalnum() or text[start - 1] in "_./"):
        start -= 1
    return text[start:end]


def cited_names(unit: str) -> set[str]:
    """The CamelCase names of a supplier unit that can name a roadmap: every `NAME` match that is not
    a component of a library file path or module name (the path or dotted name it stands in starts
    with one of `LIBRARY_ROOTS`, or the name is that of a `.lean` file). `TauCetiRoadmap/Foo` and
    `TauCetiRoadmap.Foo` do name the roadmap `Foo`."""
    out = set()
    for m in NAME.finditer(unit):
        if unit.startswith(".lean", m.end()):
            continue
        before = _path_before(unit, m.start())
        if before and re.split(r"[./]", before.lstrip("./"), maxsplit=1)[0] in LIBRARY_ROOTS:
            continue
        out.add(m.group(1))
    return out
CONSUMER_HEADING = re.compile(r"consum|export|outbound|downstream", re.I)
# The section that lists a roadmap's consumers (`## Downstream consumers`, by convention), whose
# nested headings belong to it too. Other headings that say "consume" or "export" ("What this roadmap
# consumes", "Layer 7: exports") are skipped, as before, only up to the next heading.
CONSUMERS_SECTION = re.compile(r"^#{1,6}\s+(?:Other\s+)?(?:Downstream(?:\s+consumers|\s+roadmaps|\s+branch\s+roadmaps)?|"
                               r"Consumers)\s*:?\s*$", re.I)
# "X consumes ...", "X R3 consumes ...", "Y and X likewise only consume ...": X names a consumer (unless X
# is the README's own roadmap); so do the names after "consumed by".
ROADMAP = r"(?!(?:It|Its|This|That|These|Those|Which|Each|Every|The|Layers?|Sections?|Stages?|Parts?)\b)[A-Z][A-Za-z0-9]+"
LABEL = r"(?:[:\s]+(?:Layers?\s+|§)?[A-Z]{0,3}\d[\w.–/-]*)?"           # R3, :L5a, G5.5, Layer 6, §3A
CONSUMES = re.compile(rf"\b({ROADMAP}){LABEL}`?\)?,?\s+(?:(?:also|only|likewise|directly|itself|then)\s+)*consumes?\b")
CONSUMED_BY = re.compile(rf"consumed (?:only |directly |also )?by (?:the )?(?:roadmaps? )?`?({ROADMAP}(?:{LABEL}`?(?:,? and |, )`?"
                         rf"{ROADMAP})*)")
LISTED = re.compile(r"^\s*(?:[-*+]|\d+\.)\s+[*_`]{0,3}(?:TauCetiRoadmap\.)?([A-Z][A-Za-z0-9]+)|^\s*\|\s*[*_`]{0,3}"
                    r"(?:TauCetiRoadmap\.)?([A-Z][A-Za-z0-9]+)")


def _sentences(text: str) -> list[str]:
    out, pos = [], 0
    for m in re.finditer(r"\.(\s+|$)", text):
        out.append(text[pos:m.start() + 1])
        pos = m.end()
    if text[pos:].strip():
        out.append(text[pos:])
    return out


def heading_level(line: str) -> int:
    """The level of a Markdown heading; a line that only starts with `#` (`#279 ...`, wrapped text) is
    deeper than any heading."""
    m = HEADING.match(line)
    return len(m.group(1)) if m else 7


def declared_consumers(text: str, name: str = "") -> set[str]:
    """The roadmaps a README names as its consumers: the entries listed in a consumers section (the
    names that open its bullets and table rows, and its nested headings), the subject of "X
    consumes ..." and the names after "consumed by". `name` (the README's own roadmap) is never one."""
    found: set[str] = set()
    level = 0
    for line in text.split("\n"):
        if line.startswith("#"):
            depth = heading_level(line)
            if level and depth > level:
                found.update(NAME.findall(line))
                continue
            level = depth if CONSUMERS_SECTION.match(line) else 0
            continue
        if level:
            m = LISTED.match(line)
            if m:
                found.add(m.group(1) or m.group(2))
        if "consume" in line:                     # what CONSUMES and CONSUMED_BY match has it
            found.update(CONSUMES.findall(line))
            for group in CONSUMED_BY.findall(line):
                found.update(NAME.findall(group))
    return found - {name}


def units(text: str, name: str = ""):
    """Yield (line_no, text) units of a README that name its suppliers (see the module docstring).
    `name` is the README's own roadmap, when known ("<name> consumes X" names a supplier)."""
    for line_no, unit, _prose in _units(text, name):
        yield line_no, unit


def _units(text: str, name: str = ""):
    """`units` as (line_no, text, prose): `prose` marks a line taken only because it says "supplier"
    (or "supplies", "Supplied by", "prerequisites are"), the one kind of unit that also mentions
    roadmaps in other roles."""
    lines = text.split("\n")
    sec_supplier = sec_consumer = sec_deplist = False
    consumer_level = 0            # the level of the consumers heading whose section this is (0: none)
    # The opening (everything before the first `##` heading) is an overview in prose. It names the
    # roadmap's neighbours of both kinds in one breath ("A supplies X, and B uses Y"), so a sentence
    # there never declares a supplier: the supplier contracts, the `*Needs:*` lines and the
    # Dependencies sections do.
    opening = any(heading_level(x) == 2 for x in lines if x.startswith("#"))    # (a text with no `##` heading has none)
    buf: list[tuple[int, str]] = []
    for i, line in enumerate(lines):
        if line.startswith("#"):
            level = heading_level(line)
            if 2 <= level <= 6:
                opening = False
            if consumer_level and level > consumer_level:
                continue          # a heading nested in a consumers section: still consumers
            sec_consumer = bool(CONSUMER_HEADING.search(line))
            consumer_level = level if CONSUMERS_SECTION.match(line) else 0
            sec_supplier = bool(re.search(r"suppl|depend|input|needs|prerequisit|contract|builds? on|^#+\s*From\b",
                                          line, re.I)) and not sec_consumer
            sec_deplist = bool(re.match(r"#+\s*Dependencies\b", line)) and not sec_consumer
            if sec_supplier and re.match(r"#+\s*From\b", line):
                yield i + 1, line, False
            buf = []
            continue
        if sec_consumer:
            continue
        if sec_deplist:
            if line.strip():
                buf.append((i + 1, line.strip()))
            nxt = lines[i + 1] if i + 1 < len(lines) else ""
            if buf and (not nxt.strip() or nxt.startswith("#")):
                joined, start = " ".join(t for _, t in buf), buf[0][0]
                for sent in _sentences(joined):
                    if sent.strip() and not DEPCONS.search(sent):
                        yield start, sent, False
                buf = []
            continue
        # (every alternative of SUPPLY_LINE has one of these words, which most lines lack)
        if ("suppl" in line or "Supplied" in line or "Needs:" in line or "prerequisite" in line) \
                and SUPPLY_LINE.search(line) and "*Needs:*" not in line and not opening:
            if re.match(r"\s*\|", line) or EXCL.search(line):
                yield i + 1, line, True       # a table row, or a line EXCL refuses: judged whole
            else:
                # A sentence "X consumes ..." of another roadmap X names a consumer, not a supplier.
                keep = [s for s in _sentences(line) if s.strip() and not (set(CONSUMES.findall(s)) - {name})]
                if keep:
                    yield i + 1, " ".join(keep), True
        m = re.search(r"\*Needs:\*", line) if "*Needs:*" in line else None
        if m:
            clause, j = line[m.end():], i + 1
            while (j < len(lines) and lines[j].strip() and not re.match(r"\s*(#|\*\*|- |\* |\d+\. |\|)", lines[j])
                   and not re.search(r"\.(\s|$)", clause)):
                clause += " " + lines[j].strip()
                j += 1
            cut = re.search(r"\.(\s|$)", clause)
            yield i + 1, "*Needs:*" + (clause[:cut.start()] if cut else clause), False
            continue
        if sec_supplier and re.match(r"\s*\|", line) and not re.match(r"\s*\|\s*-{2,}", line):
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            if cells and not re.match(r"(?i)(supplier|roadmap|source|from)\b", cells[0]) and not DEPCONS.search(line):
                yield i + 1, line, False
            continue
        if sec_supplier and re.match(r"\s*- \*{1,2}(?:TauCetiRoadmap\.)?[A-Z][A-Za-z0-9]+", line):
            bullet, j = line, i + 1
            while j < len(lines) and lines[j].strip() and re.match(r"\s{2,}\S", lines[j]) and not re.match(r"\s*- ", lines[j]):
                bullet += " " + lines[j].strip()
                j += 1
            keep = [s for s in _sentences(bullet) if s.strip() and not DEPCONS.search(s)]
            if keep:
                yield i + 1, " ".join(keep), False


def supplier_edges(readmes: dict[str, str], known: set[str] | None = None,
                   main_extended: set[str] | frozenset = frozenset()) -> dict[str, dict[str, set[int]]]:
    """Edges consumer -> supplier -> README line numbers, among the roadmaps in `readmes` (and
    `known`, if given). Roadmaps already on main that are being extended (`main_extended`) are
    suppliers for everyone and never consumers. A roadmap the README declares as its consumer is
    not taken from a prose line (see the module docstring). Each README is read without its section
    tags (`sectiontags.strip_tags`): the same edges, at the same line numbers, as its untagged twin."""
    ours = set(readmes) - set(main_extended)
    names = ours | set(known or ())
    graph: dict[str, dict[str, set[int]]] = defaultdict(lambda: defaultdict(set))
    for consumer, text in readmes.items():
        if consumer in main_extended:
            continue
        text = sectiontags.strip_tags(text or "")
        declared = declared_consumers(text, consumer)
        for line_no, unit, prose in _units(text, consumer):
            if EXCL.search(unit):
                continue
            for supplier in cited_names(unit):
                if supplier in names and supplier != consumer and not (prose and supplier in declared):
                    graph[consumer][supplier].add(line_no)
    return graph


def read_order(text: str) -> list[str]:
    seen, out = set(), []
    for line in text.splitlines():
        name = line.split("#", 1)[0].strip()
        if name and name not in seen:
            seen.add(name)
            out.append(name)
    return out


def strongly_connected(adj: dict[str, set[str]]) -> list[list[str]]:
    """Tarjan's algorithm, iteratively (deep supplier chains must not hit the recursion limit).
    Returns the components with more than one member."""
    index, low, onstack, stack, comps, counter = {}, {}, set(), [], [], [0]
    for root in list(adj):
        if root in index:
            continue
        work = [(root, iter(adj.get(root, ())))]
        index[root] = low[root] = counter[0]
        counter[0] += 1
        stack.append(root)
        onstack.add(root)
        while work:
            v, it = work[-1]
            advanced = False
            for w in it:
                if w not in index:
                    index[w] = low[w] = counter[0]
                    counter[0] += 1
                    stack.append(w)
                    onstack.add(w)
                    work.append((w, iter(adj.get(w, ()))))
                    advanced = True
                    break
                if w in onstack:
                    low[v] = min(low[v], index[w])
            if advanced:
                continue
            work.pop()
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[v])
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    onstack.discard(w)
                    comp.append(w)
                    if w == v:
                        break
                if len(comp) > 1:
                    comps.append(sorted(comp))
    return comps


def check_order(edges: dict[str, dict[str, set[int]]], order: list[str], only: set[str] | None = None,
                merged: set[str] | frozenset = frozenset()) -> list[str]:
    """Problems with the supplier graph: NOT IN ORDER, UPWARD and CYCLE lines (empty = clean).
    `only` restricts the per-roadmap lines, and the cycles reported, to those involving those roadmaps.
    `merged`: the roadmaps on the content repository's main, never an UPWARD supplier, not checked as
    consumers (an open revision of one is checked only as the roadmap under check, where an open
    supplier is UPWARD of main), and a cycle among them alone, or through another pull request's
    revision of one, not reported."""
    pos = {name: i for i, name in enumerate(order)}
    problems = []
    # A roadmap on main appears as a consumer only through an open revision of it (the readmes are
    # the open pull requests'); that revision is checked when it is the roadmap under check (`only`),
    # where a supplier still open is upward of main itself, and is nobody else's defect otherwise.
    revised = {c for c in edges if c in merged and only and c in only}
    for consumer in sorted(edges, key=lambda n: pos.get(n, len(pos))):
        if (only and consumer not in only) or (consumer in merged and consumer not in revised):
            continue
        if consumer in revised:
            for supplier, lines in sorted(edges[consumer].items()):
                if supplier in pos and supplier not in merged:
                    problems.append(f"UPWARD: {consumer} (on main) -> {supplier} (#{pos[supplier] + 1}) "
                                    f"at README lines {sorted(lines)[:6]}")
            continue
        if consumer not in pos:
            problems.append(f"NOT IN ORDER: {consumer} (insert it after its last supplier)")
            continue
        for supplier, lines in sorted(edges[consumer].items()):
            if supplier in pos and supplier not in merged and pos[supplier] > pos[consumer]:
                problems.append(f"UPWARD: {consumer} (#{pos[consumer] + 1}) -> {supplier} (#{pos[supplier] + 1}) "
                                f"at README lines {sorted(lines)[:6]}")
    # Edges out of another pull request's revision of a roadmap on main make no cycle here (2026-10-29:
    # a revision of a merged supplier citing the roadmap under check failed its gate with a two-node
    # cycle that main does not have).
    adj = {a: set(b) for a, b in edges.items() if a not in merged or a in revised}
    for comp in strongly_connected(adj):
        # With `only`, a cycle elsewhere in the graph is another roadmap's defect (2026-10-27: one
        # author's cycles failed every other roadmap's gate once their pull requests were managed).
        if (only and not (set(comp) & only)) or set(comp) <= set(merged):
            continue
        problems.append("CYCLE among: " + ", ".join(comp))
    return problems


OPEN_CYCLE = "CYCLE through open pull requests"


def open_cycles(name: str, readme: str, texts, merged: set[str] | frozenset = frozenset(), pull_request: int = 0,
                main_extended: set[str] | frozenset = frozenset(), limit: int = 3) -> list[str]:
    """CYCLE lines for the supplier cycles of `name` that run through other open pull requests (empty =
    none). The merge order and the snapshots of the managed pull requests cannot show them: a roadmap
    that exists only in somebody else's open pull request is in neither (2026-11-09: four accepted
    pull requests each cited a roadmap of another author's open pull request that cited them back,
    directly or through two more pull requests).

    `texts`: `(where, roadmap, README)` for every roadmap on main (`where` = "main") and every roadmap
    folder an open pull request carries at its head (`where` = "#123"), as `overlaps.readmes` gives
    them. `readme` is the candidate text of `name` and replaces every copy of it. `merged`: the
    roadmaps on main. `pull_request`: the one that carries `name` (0: the only open one that carries
    it, if there is exactly one; else the roadmap stands alone).

    A pull request waits for another when one of its READMEs cites a roadmap that is not on main and
    that the other adds; a citation of a roadmap on main constrains nothing. The folders of one pull
    request merge together, so the cycles are those between pull requests, found from the citations
    `readme` makes. Of several pull requests that carry the same new roadmap (a branch stacked on
    another against main carries its parent's folders), the oldest is the one that adds it."""
    carried: dict[int, dict[str, str]] = defaultdict(dict)
    for where, roadmap, text in texts:
        if where.startswith("#") and where[1:].isdigit() and roadmap != name:
            carried[int(where[1:])].setdefault(roadmap, text)
    holders = sorted(int(w[1:]) for w, roadmap, _t in texts if roadmap == name and w.startswith("#") and w[1:].isdigit())
    own = pull_request or (holders[0] if len(holders) == 1 else 0)
    carried[own] = {**carried.get(own, {}), name: readme}
    merged = set(merged) | {roadmap for where, roadmap, _t in texts if where == "main"}
    adder: dict[str, int] = {}
    for number in sorted(carried, key=lambda n: (n != own, n)):      # the candidate's pull request first, then oldest first
        for roadmap in carried[number]:
            if roadmap not in merged:
                adder.setdefault(roadmap, number)
    new = set(adder)
    waits: dict[int, dict[int, tuple[str, str]]] = {}

    def suppliers(roadmap: str, text: str) -> list[str]:
        return sorted(s for s in supplier_edges({roadmap: text}, new | {roadmap}, main_extended).get(roadmap, {})
                      if s in new and s != roadmap)

    def waits_for(number: int) -> dict[int, tuple[str, str]]:
        """The pull requests `number` waits for, each with one citation (consumer, supplier) that says so."""
        if number not in waits:
            found: dict[int, tuple[str, str]] = {}
            for roadmap, text in sorted(carried.get(number, {}).items()):
                for s in suppliers(roadmap, text):
                    if adder[s] != number:
                        found.setdefault(adder[s], (roadmap, s))
            waits[number] = found
        return waits[number]

    def hop(number: int, cite: tuple[str, str]) -> str:
        return f"{cite[0]} (#{number}) cites {cite[1]}" if number else f"{cite[0]} cites {cite[1]}"

    lines = []
    for first in suppliers(name, readme):
        start = adder[first]
        if start == own:
            continue
        # breadth first from the supplier's pull request back to the candidate's: the shortest circle
        back: dict[int, tuple[int, tuple[str, str]] | None] = {start: None}
        queue, closing = [start], None
        while queue and closing is None:
            at = queue.pop(0)
            for nxt, cite in sorted(waits_for(at).items()):
                if nxt == own:
                    closing = (at, cite)
                    break
                if nxt not in back:
                    back[nxt] = (at, cite)
                    queue.append(nxt)
        if closing is None:
            continue
        path = [hop(*closing)]
        at = closing[0]
        while back[at] is not None:
            prev, cite = back[at]
            path.append(hop(prev, cite))
            at = prev
        path.append(hop(own, (name, first)))
        lines.append(f"{OPEN_CYCLE}: " + "; ".join(reversed(path)) + " (no merge order exists while all of these stand)")
        if len(lines) >= limit:
            break
    return lines


def remove_from_order(text: str, names: set[str]) -> str:
    """The merge-order file without the lines that list `names`; comments and the other lines kept in
    their order."""
    lines = [line for line in text.splitlines() if line.split("#", 1)[0].strip() not in names]
    return "\n".join(lines) + "\n"


def merge_chain(name: str, edges: dict[str, dict[str, set[int]]], order: list[str], open_names: set[str]) -> list[str]:
    """The roadmaps (with open pull requests) that must merge before `name`: the transitive closure of
    its downward suppliers, sorted by merge-order rank. Upward edges are defects reported by
    check_order and never enter the chain."""
    pos = {n: i for i, n in enumerate(order)}
    if name not in pos:
        return []
    seen: set[str] = set()
    todo = [name]
    while todo:
        m = todo.pop()
        for s in edges.get(m, {}):
            if s in pos and pos[s] < pos[m] and s in open_names and s != name and s not in seen:
                seen.add(s)
                todo.append(s)
    return sorted(seen, key=lambda n: pos[n])


MARK_OPEN, MARK_CLOSE = "<!-- merge-order -->", "<!-- /merge-order -->"


def _cited(prs: list[tuple]) -> str:
    """`#248 (LFunctions, roed-math), #934 (QuaternionicModularForms)`: (pr, roadmap[, author])."""
    return ", ".join(f"#{p[0]} ({p[1]}, {p[2]})" if len(p) > 2 and p[2] else f"#{p[0]} ({p[1]})" for p in prs)


def merge_order_paragraph(pr: int, chain: list[tuple[int, str]], external: list[tuple] | None = None,
                          mutual: list[tuple] | None = None, revisions: list[tuple] | None = None) -> str:
    """The idempotent 'Merge order' paragraph of a pull request description, in the wording of the
    maintainer's merge_order.py: the chain only, no position number. `chain` holds (pr, roadmap)
    pairs in merge order; `external` and `mutual` hold (pr, roadmap, author) for other authors' pull
    requests that add roadmaps this one cites (those that cite it back are `mutual`). `external` is
    None when the other authors' pull requests were not read: then the paragraph says nothing about
    them, rather than that there are none. `revisions` holds (pr, roadmap, author) for open pull
    requests that revise a roadmap on main and define ids this one cites, which must merge first."""
    if chain:
        head = " → ".join(f"#{p} ({n})" for p, n in chain) + f" → **this pull request** (#{pr})."
    else:
        head = (f"No open pull request of ours must merge before this one; **this pull request** (#{pr}) can merge "
                "as soon as it is approved.")
    ext = ""
    if external:
        ext = (" It also depends on other authors' pull requests that add roadmaps it cites, which must merge first: "
               + _cited(external) + ".")
    elif external is not None:
        ext = " It depends on no other author's open pull request."
    if mutual:
        ext += (" It also cites " + _cited(mutual) + ", which in turn consume this one (directly or through one "
                "another); these specifications have no whole-pull-request order among themselves, and the "
                "stage-level graph between them is acyclic.")
    if revisions:
        ext += (" It cites roadmaps on main by the numbering of open pull requests that revise them, which must "
                "merge first: " + _cited(revisions) + ".")
    return f"{MARK_OPEN}\n**Merge order.** {head}{ext} Roadmaps already on main are not listed.\n{MARK_CLOSE}"


def apply_paragraph(body: str, para: str, footer: str = "\U0001f916 Generated with") -> str | None:
    """The description with the paragraph inserted or replaced, or None when the body read looks
    like an API error or is empty (never overwrite a description with an error)."""
    text = body or ""
    stripped = text.lstrip()
    if not stripped or len(stripped) < 40 or (stripped.startswith("{") and "documentation_url" in stripped[:400]):
        return None
    if MARK_OPEN in text and MARK_CLOSE in text:
        return re.sub(re.escape(MARK_OPEN) + r".*?" + re.escape(MARK_CLOSE), lambda _: para, text, flags=re.S)
    i = text.rfind(footer)
    if i >= 0:
        return text[:i].rstrip() + "\n\n" + para + "\n\n" + text[i:]
    return text.rstrip() + "\n\n" + para + "\n"


def dependency_paragraph() -> str:
    """The 'Dependencies' paragraph of a port pull request. It names no pull request: which suppliers are
    still open changes with every merge, and the 'Merge order' paragraph below it, which `merge-order`
    rewrites, states them (the chain of ours, other authors' pull requests, the open revisions whose
    numbering the README cites). A list written here once was never rewritten: it went on naming merged
    pull requests as open, and a description's prose is what a review of the text reads."""
    return ("Dependencies (the roadmaps the README cites by name and section, and what they in turn need; the "
            "Lean imports none of them). The open pull requests that must merge first are in the merge order "
            "below. Roadmaps on main are cited by name; everything else named in the README is a consumer, not a "
            "prerequisite.")


class OrderCycle(ValueError):
    """Placing a roadmap would put one of its suppliers after one of its consumers."""


LEAN_SUPPLIER = re.compile(r"\bTauCetiRoadmap\.([A-Z][A-Za-z0-9]*)\b")


def package_suppliers(name: str, readme: str, lean: str, known: set[str]) -> set[str]:
    """The roadmaps a package consumes: those its README names as suppliers (as the dependency
    check reads them) and every `TauCetiRoadmap.<X>` its Lean names, among `known`."""
    edges = supplier_edges({name: readme}, known)
    return (set(edges.get(name, {})) | set(LEAN_SUPPLIER.findall(lean or ""))) - {name}


def place_in_order(text: str, name: str, suppliers: set[str], consumers: set[str] = frozenset()) -> tuple[str, list[str]]:
    """The merge-order file with `name` placed right after its last listed supplier (at the end
    when none is listed), and notes (suppliers missing from the order). Raises OrderCycle when a
    listed consumer of `name` comes before one of its listed suppliers. A listed name stays."""
    order = read_order(text)
    if name in order:
        return text, []
    pos = {n: i for i, n in enumerate(order)}
    listed = sorted((s for s in suppliers if s in pos), key=pos.get)
    notes = [f"supplier {s} of {name} is not in the merge order; it must be inserted before {name}"
             for s in sorted(suppliers - set(pos))]
    early = [c for c in consumers if c in pos and listed and pos[c] <= pos[listed[-1]]]
    if early:
        c = min(early, key=pos.get)
        raise OrderCycle(f"{name} consumes {listed[-1]} (#{pos[listed[-1]] + 1}) and is consumed by {c} "
                         f"(#{pos[c] + 1}), which comes first: a supplier after a consumer, a cycle through {name}")
    return insert_into_order(text, name, set(listed)), notes


def insert_into_order(text: str, name: str, suppliers: set[str]) -> str:
    """The merge-order file with `name` inserted right after its last supplier (appended when none of
    its suppliers is listed). Comments and other lines are kept; an already listed name is left alone."""
    lines = text.splitlines()
    names = [line.split("#", 1)[0].strip() for line in lines]
    if name in names:
        return text
    last = max((i for i, n in enumerate(names) if n and n in suppliers), default=None)
    if last is None:
        lines.append(name)
    else:
        lines.insert(last + 1, name)
    return "\n".join(lines) + "\n"


def closure(adj: dict[str, set[str]]) -> dict[str, set[str]]:
    """Transitive closure of `adj` (name -> names reachable through it, the name itself excluded
    unless it lies on a cycle)."""
    out: dict[str, set[str]] = {}
    for n, direct in adj.items():
        seen: set[str] = set()
        stack = list(direct)
        while stack:
            x = stack.pop()
            if x in seen:
                continue
            seen.add(x)
            stack.extend(adj.get(x, ()))
        out[n] = seen
    return out


def move_after_suppliers(text: str, name: str, suppliers: set[str],
                         consumers: set[str] = frozenset(), *,
                         consumer_closure: dict[str, set[str]] | None = None,
                         supplier_closure: dict[str, set[str]] | None = None,
                         movable: set[str] | frozenset = frozenset()) -> tuple[str, str]:
    """The repair of an UPWARD edge of `name`: the merge-order file with `name`, listed above one of
    its listed `suppliers`, moved to right after the last of them (its line and comment kept, a
    duplicate line of it dropped), and a note saying so. Unchanged with no note when `name` is not
    listed or no listed supplier comes after it.

    A listed consumer of `name` that comes no later than that last supplier would end up before its
    supplier. Without the closures the move is refused (OrderCycle). With them (`consumer_closure`:
    name -> its transitive consumers, `supplier_closure`: name -> its transitive suppliers, `movable`:
    the roadmaps whose README the caller read, the only ones it may move) every such consumer of
    `name`, direct or transitive, rides along: the block keeps its relative order and lands right after
    the last supplier. The move is still refused when a block member is a transitive supplier of that
    last supplier (a real cycle) or when a rider is not movable (a roadmap whose README was not read)."""
    order = read_order(text)
    if name not in order:
        return text, ""
    pos = {n: i for i, n in enumerate(order)}
    below = [s for s in suppliers if s in pos and s != name and pos[s] > pos[name]]
    if not below:
        return text, ""
    last = max(below, key=pos.get)
    early = [c for c in consumers if c in pos and c != name and pos[c] <= pos[last]]
    block = [name]
    if early:
        c = min(early, key=pos.get)
        if consumer_closure is None or supplier_closure is None:
            raise OrderCycle(f"{name} consumes {last} (#{pos[last] + 1}) and is consumed by {c} (#{pos[c] + 1}), "
                             f"which comes first: moving {name} after {last} would put a supplier after a consumer, "
                             f"a cycle through {name}")
        loop = sorted((supplier_closure.get(name, set()) & consumer_closure.get(name, set())) - {name}, key=pos.get)
        if loop:
            raise OrderCycle(f"{name} consumes {last} (#{pos[last] + 1}) and is consumed by {c} (#{pos[c] + 1}), which "
                             f"comes first; {name} lies on a dependency cycle with {', '.join(loop)}, so no move "
                             f"repairs the order: a cycle through {name}")
        riders = sorted({r for r in consumer_closure.get(name, set()) if r in pos and r != name and pos[r] <= pos[last]},
                        key=pos.get)
        on_cycle = [r for r in [name] + riders if r in supplier_closure.get(last, set())]
        if on_cycle:
            raise OrderCycle(f"{name} consumes {last} (#{pos[last] + 1}), which consumes {on_cycle[0]} "
                             f"(#{pos[on_cycle[0]] + 1}), which consumes {name}: a cycle through {name}")
        stuck = [r for r in riders if r not in movable]
        if stuck:
            raise OrderCycle(f"{name} consumes {last} (#{pos[last] + 1}) and is consumed by {stuck[0]} "
                             f"(#{pos[stuck[0]] + 1}), which comes first and whose README was not read, so it "
                             f"cannot be moved along: a cycle through {name} unless {stuck[0]} moves too")
        block = [name] + riders
    lines = text.splitlines()
    names = [line.split("#", 1)[0].strip() for line in lines]
    first_line = {}
    for i, n in enumerate(names):
        if n in block and n not in first_line:
            first_line[n] = lines[i]
    kept = [(ln, n) for ln, n in zip(lines, names, strict=True) if n not in block]
    at = next(i for i, (_ln, n) in enumerate(kept) if n == last)
    for k, n in enumerate(block):
        kept.insert(at + 1 + k, (first_line[n], n))
    others = sorted(set(below) - {last}, key=pos.get)
    riders = block[1:]
    note = (f"{name} moved in the merge order from #{pos[name] + 1} to #{pos[last] + 1}, right after its last supplier "
            f"{last}" + (f" ({', '.join(others)} also came after it)" if others else "")
            + (f"; its consumer{'s' if len(riders) > 1 else ''} {', '.join(riders)} moved with it" if riders else ""))
    return "\n".join(ln for ln, _n in kept) + "\n", note


def pull_suppliers_up(text: str, name: str, suppliers: set[str], edges: dict[str, dict[str, set[int]]],
                      merged: set[str] | frozenset = frozenset()) -> tuple[str, str]:
    """The other repair of an UPWARD edge: every listed supplier of `name` that comes after it, with the
    open roadmaps it (transitively) consumes that come after `name` too, moved as one block to right
    before `name` (relative order kept). Unchanged with no note when no supplier comes after `name`;
    OrderCycle when `name` itself is among what a supplier consumes (a real cycle). A roadmap on main
    (`merged`) is never moved or consumed through. (2026-10-29: roadmaps adopted into the order were
    placed at its end, so a consumer early in the order faced a move past 200 roadmaps when moving
    the supplier up by one block would do.)"""
    order = read_order(text)
    if name not in order:
        return text, ""
    pos = {n: i for i, n in enumerate(order)}
    below = sorted((s for s in suppliers if s in pos and s != name and s not in merged and pos[s] > pos[name]), key=pos.get)
    if not below:
        return text, ""
    open_edges = {c: {s for s in sups if s not in merged} for c, sups in edges.items() if c not in merged}
    sc = closure(open_edges)
    block: set[str] = set()
    for s in below:
        chain = sc.get(s, set()) | {s}
        if name in chain:
            raise OrderCycle(f"{name} consumes {s} (#{pos[s] + 1}), which consumes {name}: a cycle through {name}")
        block |= {x for x in chain if x in pos and pos[x] > pos[name]}
    moving = sorted(block, key=pos.get)
    lines = text.splitlines()
    names = [line.split("#", 1)[0].strip() for line in lines]
    first_line = {}
    for i, n in enumerate(names):
        if n in block and n not in first_line:
            first_line[n] = lines[i]
    kept = [(ln, n) for ln, n in zip(lines, names, strict=True) if n not in block]
    at = next(i for i, (_ln, n) in enumerate(kept) if n == name)
    for k, n in enumerate(moving):
        kept.insert(at + k, (first_line[n], n))
    chain_only = [n for n in moving if n not in below]
    note = (f"{', '.join(n for n in moving if n in below)} moved in the merge order up before {name}"
            f" (supplier{'s' if len(below) > 1 else ''} of it listed after it)"
            + (f"; {', '.join(chain_only)} moved with {'them' if len(below) > 1 else 'it'}" if chain_only else ""))
    return "\n".join(ln for ln, _n in kept) + "\n", note


def _open_graph(edges: dict[str, dict[str, set[int]]], merged) -> dict[str, set[str]]:
    return {c: {s for s in sups if s not in merged} for c, sups in edges.items() if c not in merged}


def pull_block(order: list[str], name: str, suppliers: set[str], edges: dict[str, dict[str, set[int]]],
               merged: set[str] | frozenset = frozenset()) -> set[str]:
    """What `pull_suppliers_up` moves: the listed suppliers of `name` after it and the open roadmaps
    they consume that are listed after `name` (empty when nothing is to pull)."""
    pos = {n: i for i, n in enumerate(order)}
    if name not in pos:
        return set()
    below = [s for s in suppliers if s in pos and s != name and s not in merged and pos[s] > pos[name]]
    sc = closure(_open_graph(edges, merged))
    return {x for s in below for x in (sc.get(s, set()) | {s}) if x in pos and pos[x] > pos[name]}


def ride_block(order: list[str], name: str, suppliers: set[str], edges: dict[str, dict[str, set[int]]],
               merged: set[str] | frozenset = frozenset()) -> set[str]:
    """What `move_with_riders` moves: `name` and the open roadmaps that consume it (transitively) and
    are listed no later than its last supplier (empty when nothing is to move)."""
    pos = {n: i for i, n in enumerate(order)}
    below = [s for s in suppliers if s in pos and s != name and s not in merged and pos[s] > pos[name]]
    if name not in pos or not below:
        return set()
    last = max(pos[s] for s in below)
    consumers: dict[str, set[str]] = defaultdict(set)
    for c, sups in _open_graph(edges, merged).items():
        for sup in sups:
            consumers[sup].add(c)
    riders = {r for r in closure(dict(consumers)).get(name, set()) if r in pos and pos[r] <= last}
    return riders | {name}


def repair_edge(text: str, name: str, suppliers: set[str], edges: dict[str, dict[str, set[int]]],
                merged: set[str] | frozenset = frozenset()) -> tuple[str, str]:
    """The repair of `name`'s UPWARD edges that moves the smaller block: its suppliers pulled up before
    it (`pull_suppliers_up`) or it moved down after them with its consumers (`move_with_riders`); the
    ride wins a tie. OrderCycle when neither is possible (the ride's, which names the cycle)."""
    order = read_order(text)
    pull = len(pull_block(order, name, suppliers, edges, merged))
    ride = len(ride_block(order, name, suppliers, edges, merged))
    movers = [pull_suppliers_up, move_with_riders] if pull < ride else [move_with_riders, pull_suppliers_up]
    errors = []
    for mover in movers:
        try:
            return mover(text, name, suppliers, edges, merged)
        except OrderCycle as exc:
            errors.append(exc)
    raise next((e for e in errors if "lies on a dependency cycle" in str(e)), errors[0])


def move_with_riders(text: str, name: str, suppliers: set[str], edges: dict[str, dict[str, set[int]]],
                     merged: set[str] | frozenset = frozenset()) -> tuple[str, str]:
    """`move_after_suppliers` for one roadmap with the consumers that must ride along: the closures
    come from `edges` (every roadmap whose README was read; those on main, `merged`, dropped as
    consumers and as suppliers), so a consumer listed before the last supplier moves with `name`
    instead of refusing the move (2026-10-29: the agents' check and the submit-time move refused every
    move a consumer stood in the way of, while the intake's repair made it)."""
    edges = {c: {s: lines for s, lines in sups.items() if s not in merged}
             for c, sups in edges.items() if c not in merged}
    consumers: dict[str, set[str]] = defaultdict(set)
    for c, sups in edges.items():
        for sup in sups:
            consumers[sup].add(c)
    return move_after_suppliers(text, name, set(suppliers) - set(merged), consumers.get(name, set()),
                                consumer_closure=closure(dict(consumers)),
                                supplier_closure=closure({c: set(sups) for c, sups in edges.items()}),
                                movable=set(edges))


def repair_upward(text: str, readmes: dict[str, str], main_extended: set[str] | frozenset = frozenset(),
                  only: set[str] | None = None, merged: set[str] | frozenset = frozenset()) -> tuple[str, dict[str, str]]:
    """The merge-order file with every UPWARD edge of the roadmaps of `readmes` (or of `only`) repaired
    (`repair_edge`: the supplier pulled up before the consumer, or the consumer moved down after it
    with its consumers, whichever disturbs fewer roadmaps), until no such move is left; and name ->
    what happened to it (moved, or why not: a cycle). A roadmap on the content repository's
    main (`merged`) is neither moved nor a supplier anything moves after. Idempotent: a clean order is
    returned as it is, with no notes."""
    order = read_order(text)
    edges = supplier_edges(readmes, set(order) | set(readmes), main_extended)
    edges = {c: {s: lines for s, lines in sups.items() if s not in merged}
             for c, sups in edges.items() if c not in merged}
    notes: dict[str, str] = {}
    for _ in range(len(order) + 1):
        moved = False
        for name in [n for n in read_order(text) if n in edges and (only is None or n in only)]:
            try:
                new, note = repair_edge(text, name, set(edges[name]), edges)
            except OrderCycle as exc:
                notes[name] = f"{name} not moved in the merge order: {exc}"
                continue
            if note:
                text, notes[name], moved = new, note, True
                break                   # positions changed: start again from the top
        if not moved:
            break
    return text, notes


# --- the form of a citation of another roadmap on a supplier line ------------------------------------------

# The rule, in the words a refusal and the operator's command quote (the briefs state it in
# `prompts/sections/readme-shape.md`).
SIGNS_RULE = ("on a `*Needs:*` line and in a Dependencies paragraph, a section of another roadmap is written with "
              "that roadmap's full name and a sign: `§` for one section and `§§` for a list or a range (`Name §§1.3, "
              "7.1 and 8.1`), `Layer` for one layer and `Layers` for several (`Name Layers 2 and 3`), and the name "
              "again before each kind in a list that mixes them (`Name Layer 1 and Name §§3.1, 3.3`); an id of this "
              "roadmap's own is written without a roadmap's name, and no shorthand stands for another roadmap there "
              "(`base 4.7`, `1.2 there`). The content repository's reader drops an id listed with no sign of its own "
              "after a singular or bare opener whenever this roadmap has, or later gains, a section of that number")
OPENERS = {"§": "the singular opener §", "Layer": "the singular opener Layer", "bare": "a bare opener (no sign)"}
SHORTHAND_NOTE = "name the roadmap in full if this is another roadmap's section"
# A shorthand for another roadmap: `base` (`the base's`) before a signed id, an id that opens with a digit, or
# `Layer(s)`; and a list of ids followed by `there` that no verb follows (`in 2.3 there is` is prose).
SHORTHAND_BASE = re.compile(r"(?<![\w.§])[Bb]ase(?:['’]s)?[ \t]+(?=§|[Ll]ayers?[ \t]|\d)")
SHORTHAND_ID = re.compile(r"(?<![\w.§])(?:(?P<sign>§§?)[ \t]?(?P<sec>" + citereader.SIGNED_TOK + r")|"
                          r"(?P<word>[Ll]ayers?)[ \t]+(?P<layer>" + citereader.LAYER_ANY + r")|(?P<tok>"
                          + citereader.TOK + r"))")
THERE = re.compile(r"[ \t]*\n?[ \t]*there\b(?![ \t]*\n?[ \t]*(?:is|are|was|were|exists?|remains?|holds?|lies|lie|"
                   r"comes?|appears?|will|would|can|may|must|should|might)\b)")
# A roadmap that extends another (`<Name>PartII`), whose base is presumably `<Name>`.
PART = re.compile(r"(.+?)Part(?:II|III|IV|V|VI|VII|VIII|IX|X)")
# A heading or bold label of the README that opens with `Base`: then `base <id>` may be an id of its own.
OWN_BASE = re.compile(r"(?m)^(?:#{1,6}[ \t]+|[ \t]*(?:[-*+][ \t]+)?\*\*)(?:§[ \t]?)?Base\b")
# The word before an id that makes it a source's locator, not a shorthand (`Lemma 1.2 there`).
LOCATOR_WORDS = frozenset({
    "theorem", "thm", "lemma", "lem", "proposition", "prop", "corollary", "cor", "definition", "def", "defn",
    "example", "ex", "exercise", "remark", "rem", "section", "sec", "sections", "chapter", "chap", "ch", "equation",
    "eq", "eqn", "page", "pages", "p", "pp", "item", "items", "step", "part", "case", "note", "figure", "fig",
    "table", "appendix", "paragraph", "para", "line", "lines", "claim", "fact", "conjecture", "construction",
    "notation"})
SENTENCE_END = re.compile(r"[.!?](?=\s)|\n(?=[ \t]*(?:[-*+]|\d+\.)[ \t])|\n[ \t]*\n")
SIGN_BEFORE = re.compile(r"(?:§§?[ \t]?|[Ll]ayers?[ \t]+)$")
QUOTE_LIMIT = 160


def sign_problems(text: str, own: str, names, before: str | None = None, defines=None) -> list[str]:
    """One problem for each citation of another roadmap in the README `text` that the content repository's
    reader drops, or will drop once this README has a section of the same number, in its statements of
    dependency (the `*Needs:*` and `*Prerequisites:*` labels to the end of their paragraphs, and the subsections
    headed `Dependencies`, as the reader takes them; code fences aside), in line order: `line <n>: "<the
    citation>": <why>. Write "<the corrected form>"`. `own`: the README's roadmap; `names`: the roadmaps a
    citation can name (no other name is read).

    A citation is reported when the reader (`citereader`, a copy of its reading) reads one of its ids after the
    first as a section with no sign of its own, after a singular or bare opener (`Name §2.5, and 3.4`, `Name
    1.3, 7.1`, `Name Layer 1 and §§3.1, 3.3`): the reader drops such an id whenever this README has a section of
    that number. An aside in brackets hides no list; a range's end is read with its start, an id with a sign of
    its own as it is written, an id after `Layer` as a layer: none of these is dropped. It is reported whether
    or not the README has such a section now (it may gain one), and the problem says when it has.

    `before`, the README before a change (None: the README is new), limits the report to what the change
    answers for: a citation the reader drops now and did not drop before (a section the change adds may make
    the reader drop an id of an untouched line), and a citation in a sentence of a statement of dependency that
    the README before did not hold as often (whitespace aside). A line kept as it was, moved, or whose
    neighbours changed is not the change's. `defines(name, id)`, when given, says whether the roadmap `name`
    defines the section `id`: the reader asks it of a section id written with a hyphen or a minus (`C−1.1`),
    which without it is not read as one id. A shorthand for another roadmap is no problem here: `sign_notes`."""
    found = _list_findings(text or "", own, names, defines)
    if before is None:
        return [f["problem"] for f in found]
    old = _list_findings(before, own, names, defines)
    norm_old, norm_new = _normal(before), _normal(text or "")
    drops_old = Counter((f["cited"], i, f["unit"]) for f in old for i in f["dropped"])
    drops_new = Counter((f["cited"], i, f["unit"]) for f in found for i in f["dropped"])
    return [f["problem"] for f in found
            if norm_new.count(f["unit"]) > norm_old.count(f["unit"])
            or any(drops_new[(f["cited"], i, f["unit"])] > drops_old[(f["cited"], i, f["unit"])] for i in f["dropped"])]


def sign_notes(text: str, own: str, names) -> list[str]:
    """Notes, never refusals: each place in a statement of dependency of the README `text` where a shorthand may
    stand for another roadmap (`base 4.7`, `1.2 there`), which the reader would read as this roadmap's own ids.
    A note names no roadmap and gives no form: only the author knows which roadmap is meant, if any. Reported:
    `base` before a signed id, an id that opens with a digit or `Layer(s)` (unless the README's own ids open
    with `Base`, or an id of the list is said to be this roadmap's own), and a list of ids followed by `there`
    that no verb follows and no locator word (`Lemma`) precedes; outside every citation the reader reads, and
    only where the sentence names another roadmap, or, for `base` in a `<Name>PartII` README, always."""
    text = text or ""
    names = {n for n in names if n}
    if not names - {own}:
        return []
    read = citereader.reading(text, names, own)
    spans = citereader.statement_spans(text)

    def stated(pos: int) -> bool:
        return any(a <= pos < b for a, b in spans)
    citations: dict[int, list] = {}
    for c in citereader.read_citations(read, names, own):
        citations.setdefault(c.pos, []).append(c)
    covered = [(pos, max(c.at + len(c.id) for c in group)) for pos, group in citations.items()]
    others = re.compile(r"(?<![\w./])(" + citereader.name_alternation(names - {own}) + r")(?!\w)")
    part = PART.fullmatch(own)
    starts = _line_starts(read)
    out = []
    for start, end, items in _shorthands(read, text, names, covered, stated):
        is_base = read[start:start + 4].lower() == "base"
        if not (is_base and part and part.group(1) in names) and not others.search(_sentence(read, start, end)):
            continue                    # the sentence names no other roadmap: no shorthand for one
        ids = [ident for _kind, ident, _at in items]
        out.append(f'line {bisect_right(starts, start)}: "{_tidy(text[start:end])}": a shorthand the reader reads as '
                   f"this roadmap's own {'id' if len(ids) == 1 else 'ids'} ({_and(ids)}): {SHORTHAND_NOTE}")
    return out


def sign_refusal(problems: list[str], where: str = "README.md") -> list[str]:
    """The lines a lane refuses a README with for `sign_problems`: the rule first, then each citation with its
    line and its corrected form ([] when there is none)."""
    if not problems:
        return []
    many = len(problems) != 1
    rule = (f"{where}: {len(problems)} citation{'s' if many else ''} of other roadmaps on its supplier lines "
            f"{'are' if many else 'is'} written in a form the content repository's reader drops or will drop. The "
            f"rule: {SIGNS_RULE}. Each is listed with the form to write")
    return [rule] + [f"{where} {p}" for p in problems]


def _list_findings(text: str, own: str, names, defines=None) -> list[dict]:
    """The citations `sign_problems` reports in the whole README, in line order, each as a dict: `line`, `start`
    and `end` (offsets of the quoted citation), `problem`, `form` (the corrected citation), `cited`, `loose`
    (its ids the reader reads implicitly), `dropped` (those the reader drops today), `unit` (the sentence of the
    statement that holds it, whitespace normalised)."""
    names = {n for n in names if n}
    if not names - {own}:
        return []
    read = citereader.reading(text, names, own)
    spans = citereader.statement_spans(text)
    starts = _line_starts(read)

    def span_of(pos: int) -> tuple[int, int] | None:
        return next(((a, b) for a, b in spans if a <= pos < b), None)
    citations: dict[int, list] = {}
    for c in citereader.read_citations(read, names, own, defines):
        citations.setdefault(c.pos, []).append(c)
    own_ids = citereader.own_ids(text)
    found = []
    for pos, group in sorted(citations.items()):
        loose = [c for c in group if citereader.droppable(c) and span_of(c.at)]
        if not loose:
            continue
        name, op = group[0].cited, loose[0].form.rsplit("/", 1)[1]
        items = sorted(group, key=lambda c: c.at)
        also = [c.id for c in loose if c.id in own_ids]
        one = len(also) == 1
        why = (f"a list after {OPENERS[op]}; the reader is not sure that an id after the first with no sign of its "
               f"own ({_and([c.id for c in loose])}) is {name}'s, and drops it whenever this roadmap has a section of "
               "that number")
        if also:
            why += (f"; {_and(also)} {'is also a section' if one else 'are also sections'} of this roadmap: the reader "
                    f"drops {'it' if one else 'them'}")
        start, end = _name_start(text, read, pos), items[-1].at + len(items[-1].id)
        form = _signed_form(name, text, start, end, items)
        write = f'Write "{form}"'
        if also:
            write += (f" (or, if {_and(also)} {'is' if one else 'are'} meant as this roadmap's own, list "
                      f"{'it' if one else 'them'} before any other roadmap's name on the line)")
        a, b = span_of(loose[0].at)
        line = bisect_right(starts, start)
        found.append({"line": line, "start": start, "end": end, "form": form, "cited": name,
                      "loose": [c.id for c in loose], "dropped": also,
                      "unit": _normal(text[_sentence_start(text, a, start):_sentence_end(text, b, end)]),
                      "problem": f'line {line}: "{_tidy(text[start:end])}": {why}. {write}'})
    return found


def _line_starts(text: str) -> list[int]:
    starts = [0]
    for line in text.split("\n")[:-1]:
        starts.append(starts[-1] + len(line) + 1)
    return starts


def _normal(text: str) -> str:
    return " ".join(text.split())


def _sentence_start(text: str, floor: int, pos: int) -> int:
    """Where the sentence holding `pos` starts, not before `floor` (the start of its statement)."""
    return max((m.end() for m in SENTENCE_END.finditer(text, floor, pos)), default=floor)


def _sentence_end(text: str, ceiling: int, pos: int) -> int:
    """Where the sentence holding `pos` ends, not after `ceiling` (the end of its statement)."""
    stop = SENTENCE_END.search(text, pos, ceiling)
    return stop.end() if stop else ceiling


def _shorthands(read: str, raw: str, names: set[str], covered: list[tuple[int, int]], stated):
    """(start, end, ids) of each possible shorthand for another roadmap in a statement of `read` (`sign_notes`):
    `base` before a list of ids, and a list of ids followed by `there`, the list read as the reader reads one
    (`citereader._continue`), none inside a citation the reader reads (`covered`)."""
    out, done = [], 0
    if "Base" not in names and not OWN_BASE.search(raw):
        for m in SHORTHAND_BASE.finditer(read):
            first = SHORTHAND_ID.match(read, m.end())
            items = _shorthand_list(read, first) if first and stated(m.start()) else None
            if items and not any(a <= first.start() < b for a, b in covered):
                out.append((m.start(), items[-1][2] + len(items[-1][1]), items))
    for m in SHORTHAND_ID.finditer(read):
        if m.start() < done or not stated(m.start()) or any(a <= m.start() < b for a, b in covered) \
                or any(s <= m.start() < e for s, e, _i in out):
            continue
        items = _shorthand_list(read, m)
        if not items:
            continue
        end = items[-1][2] + len(items[-1][1])
        done = end
        word = re.search(r"([A-Za-z]+)\.?[ \t\n(]*$", read[max(0, m.start() - 40):m.start()])
        there = THERE.match(read, end)
        if there and not (word and word.group(1).lower() in LOCATOR_WORDS):
            out.append((m.start(), there.end(), items))
    return out


def _shorthand_list(read: str, m: re.Match | None) -> list[tuple[str, str, int]] | None:
    """The ids of the list whose first id `m` matched (`SHORTHAND_ID`), as (kind, id, offset), read on as the
    reader reads a citation's list; None when the first is no section or layer id (a bare one as the reader's
    bare form takes it), or when an id of the list is said to be this roadmap's own (`of this roadmap`)."""
    if m is None:
        return None
    if m.group("sec") is not None:
        kind, first, at, signed = "section", m.group("sec").rstrip("."), m.start("sec"), True
    elif m.group("layer") is not None:
        kind, first, at, signed = "layer", m.group("layer"), m.start("layer"), False
    else:
        kind, first, at, signed = "section", m.group("tok").rstrip("."), m.start("tok"), False
        if not citereader._bare_ok(first):
            return None
    if citereader.OWN_AFTER.match(read, at + len(first)):
        return None
    items = [(kind, first, at)]
    for k, ident, p, _rng, _how in citereader._continue(read, at + len(first), first, kind, signed):
        items.append((k, ident, p))
    if citereader.OWN_AFTER.match(read, items[-1][2] + len(items[-1][1])):
        return None
    return items


def _name_start(raw: str, read: str, pos: int) -> int:
    """Where the roadmap's name of a citation starts in the README itself: before the code font, the package
    prefix or the words the reader rewrote into the name at `pos`. The reader writes such a name over spaces
    (`citereader.plain_names`, `citereader.named_in_words`): the rewritten text is what the README holds under
    the spaces before `pos`, from its first character that is no space."""
    j = pos
    while j > 0 and read[j - 1] in " \n":
        j -= 1
    under = raw[j:pos]
    return pos - len(under.lstrip(" \n")) if under.strip() else pos


def _signed_form(name: str, raw: str, start: int, end: int, items: list) -> str:
    """The citation `raw[start:end]` written as the rule says, edited in place: the sign of each run of ids of one
    kind becomes that of its number (`§` or `§§`, `Layer` or `Layers`; added before a bare first id), the signs of
    the run's later ids go, and a run after the first opens with the roadmap's name again. What else the
    citation holds (brackets, asides, separators, the name as written) is kept."""
    runs: list[list] = []
    for item in items:
        if runs and runs[-1][-1].kind == item.kind:
            runs[-1].append(item)
        else:
            runs.append([item])
    edits = []                          # (start, end, replacement), in order
    for k, run in enumerate(runs):
        many = len(run) > 1
        lead = ("§§" if many else "§") if run[0].kind == "section" else ("Layers " if many else "Layer ")
        head = SIGN_BEFORE.search(raw, max(start, run[0].at - 8), run[0].at)
        at = head.start() if head else run[0].at
        edits.append((at, run[0].at, ("" if k == 0 else f"{name} ") + lead))
        for item in run[1:]:
            sign = SIGN_BEFORE.search(raw, max(start, item.at - 8), item.at)
            if sign and "range" not in item.form:
                edits.append((sign.start(), item.at, ""))
    text, done = "", start
    for a, b, new in sorted(edits):
        text, done = text + raw[done:a] + new, b
    return _tidy(text + raw[done:end], 0)


def _sentence(text: str, start: int, end: int) -> str:
    """The sentence of `text` that holds `text[start:end]` (a list item and a blank line end one too; a
    semicolon does not)."""
    first = max((m.end() for m in SENTENCE_END.finditer(text, 0, start)), default=0)
    stop = SENTENCE_END.search(text, end)
    return text[first:stop.start() if stop else len(text)]


def _tidy(text: str, limit: int = QUOTE_LIMIT) -> str:
    """`text` on one line, cut at `limit` characters (0: never)."""
    text = _normal(text)
    return text if not limit or len(text) <= limit else text[:limit - 1] + "…"


def _and(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]
