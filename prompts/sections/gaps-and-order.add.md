## Supplier additions, the merge order, and settled findings

A roadmap leaves no supplier gap. When it needs a statement that belongs in another roadmap of the
repository (its supplier) and the supplier does not state it, the same pull request adds it to the
supplier, as a new section, and the roadmap cites that section like any other supplier section. A
statement that is special to this roadmap (a text on the supplier's subject would not state it that
way) is stated in this roadmap itself. Nothing is left "to be provided": no `gap:<slug>`, no line
`What <Supplier> must provide`, no list of gaps under `## Exact supplier contracts` (which lists, as
always, what the roadmap uses from each supplier, the new sections included). Wherever another part
of this brief speaks of declared supplier gaps or of an acceptance conditional on them, this section
decides. The statements the design planned for suppliers: __GAPS__

**At the design stage** none of this is written yet: a design plans. Its `design/plan.json` names
each such statement as a `gaps` entry (the list above) and as the prerequisite `gap:<slug>` of the
targets that use it; its README lists the statement under its supplier in `## Exact supplier
contracts` as a section the package adds (a statement planned in this roadmap stands in a section
of its own), and may cite that section by the id it expects it to take in the supplier, or by its
layer and a description (an expectation: the package gives the unit its id and makes every citation
follow it). The package stage writes the unit. A design and the repair of a design write no addition
and change no supplier. At this stage, and at no other, a planned addition is not a gap the roadmap
leaves: from the package on, a statement of the list above that is not written (as a unit, or as a
section of this roadmap) is a gap, whatever the text calls it; the one exception is a statement that
turned out to be stated already, which is cited and whose entry leaves the plan (step 7 below). The
review of a design reviews each planned addition as a statement (under Reviewing, below).

**Writing an addition** (the package, the fix of a package or of a pull request, the repair of a
pull-request review):

1. First check that the supplier, another roadmap of the repository, Mathlib or Tau Ceti does not
   already state it (the open roadmaps' search, the pinned sources). If one does, cite that and add
   nothing.
2. Find the supplier and its layer: the layer whose subject the statement is, whose earlier units it
   rests on. An addition is made only to a roadmap on main under `__ACTIVE_DIR__/`. When the supplier
   is a completed roadmap, or a roadmap that is still a pull request, state the statement in this
   roadmap, in a section of its own, with a sentence saying in which roadmap and layer it belongs.
3. Append it at the END of that layer: right after the layer's last unit (before its `### Examples` and
   `### Dependencies`, or before the next layer heading; in a layer with no unit, right after its
   opening text), never between two units, never between a heading and its text, never after the layer's
   closing subsections. Where the layer holds numbered groups of numbered units (`### AL.0.3` holding
   `#### AL.0.3.1`, `#### AL.0.3.2`, ...), append it at the end of the group whose subject it is, right
   after that group's last unit, with the next free id of that group (`AL.0.3.8`); never in another
   group. Where the layer's units stand at one heading level with ids `X.g.n` in runs (`### F.0.1`, `###
   F.0.2`, then `### F.1.1`, ...), each run is such a group: append it at the end of its run (`###
   F.0.3` after `### F.0.2`). Where the layer's last unit holds a group (`### D7.7` holding `####
   D7.7.1` … `#### D7.7.6`), the unit after it is either the group's next (`#### D7.7.7`) or the layer's
   next (`### D7.8`). It takes the form of the LAST unit there as it stands: a heading of the same
   level, or a bold label (`**3.8 Title.** statement`), or a bold label in a list item, with `§` before
   the id when the last unit has one (a layer of `###` headings whose last unit is a bold label that
   goes on with the numbering of the heading it stands in, `**5.7**` inside `### 5.5`, takes a bold
   label; a label of another numbering inside a heading, `**5.5.1**` or `**A.2**` inside `### 5.5`, is
   part of that heading's unit, and the new unit is then a heading). Its id is the next free one in the
   supplier's own numbering: the last unit's id with its last number (or its capital letter, after `###
   10C` comes `### 10D`) raised by one, and raised again while a heading or a bold label of the README
   already opens with that id, keeping the prefix, the separators and the zero padding (after `### 4.7`
   comes `### 4.8`; after `### R07.3.19`, `### R07.3.20`; after `### E5:abstract.5`, `###
   E5:abstract.6`; when the numbering runs on across layers, as `0.1`–`0.15` in one layer and
   `0.16`–`0.39` in the next, a unit added to the first takes `0.40`). When the supplier's README, as it
   is before your change, names that id in a sentence saying the number is not used (one with "number",
   "numbering", "id" or "identifier" and "not used", "unused", "not assigned", "skipped" or "reserved";
   not one that says something else is unused, and a sentence ends at its list item's end too), or
   cites it after a bare section sign that no roadmap's name or source's key precedes (`see §2.6`,
   `(§2.6)`, or inside a range after one, `2.7` in `§§2.6–2.8`), take the next id it does not so name
   (`2.7`, unless that is named too), so that no old citation reads as one of the new section: that is
   the id the worker gives.
   `Gears §2.6`, `[Quill], §2.6`, `Lemma 2.6` and a bare decimal (`2.6 times`) are no reason to skip,
   and neither is a sign that cites another roadmap or a source in other ways: under a heading of the
   list of suppliers that names a roadmap (`### From TauCetiRoadmap.Gears`, `### From Gears`), in the
   text of a link out of the folder (`[§2.6](../Gears/README.md)`), or after a roadmap's name (a
   capitalised compound word, `GearTrains`), a source's key (`[Quill]`, `[Quill](#quill)`, `Quill94`)
   or a link out of the folder earlier in its sentence, list item or paragraph
   (`GearTrains gives a cog, and its §2.6 a train`), after an author earlier in its sentence (a name
   that goes on with a comma, a year or "et al.": `(Quill, the cog lemma; and §2.6)`, `Quill (<year>),
   §2.6`; not a name used as a word, `Penlow transforms (§2.6)`), after a key in lower case right before
   it (`(quill, §2.6`), or before a page locator (`§2.6, p. 45`),
   though the check accepts a skip past any id the README writes as a token of its own (not inside a
   longer id or number: `(2.4.16)` and `14.16` do not mention `4.16`). Never skip past an id that only
   your own new text mentions. Never a lettered id (`2.11a`) while the plain one is free. In a layer
   with no unit, when the README numbers the units of each other layer by that layer's identifier
   (`2.1`, `2.2` in `Layer 2`), the first unit is `### 3.1` in `Layer 3`. In a layer whose units carry
   no id, the new unit has none either: its title, which no heading or label of the README has,
   identifies it. A README with no layer takes a new section at the end of its top level, in the form of
   its last top-level unit. Never renumber, never touch an existing line of the supplier, never add a
   blank line between its old lines: its old text stays line for line, in order, and an old line changes
   only by a sentence appended at its very end, inside the supplier's own lists below (never a heading,
   which stays as it is, and never a section tag copied: a tag occurs once). Every other line you add
   lies inside the new unit, which ends where the old text resumes, or inside those lists. No line you
   add may change how an old line reads: close every code fence where you open it (a closing fence
   stands at most three columns past the margin, or past the text of the list item it is in; one four
   columns in or after a tab closes nothing) and every raw HTML block (`<pre>`, `<div>`, a tag alone on
   its line, a lone `</pre>`) before old text follows it; put no fence or HTML tag on a list marker's
   line in front of an old item's continuation; add no line of `=` or `-` signs under old text, at the
   margin or indented under a list item; add no plain line directly above an old thematic break
   (`---`) or above an old numbered item that is not numbered 1, and no list item directly above an
   old line of a paragraph (the item would take it in); close every `<details>` in the lines you add
   with it. The supplier's own lists are opened by these headings (a number before one, `## 3.
   References`, aside) and labels, and no others:
   - its suppliers: a heading that names what it takes from other roadmaps or the library, the
     supplier contracts, results taken from other roadmaps, what the library provides, interfaces
     it imports or consumes, what it does not own (`## Exact supplier contracts`, `### Not owned
     here`), with "and boundaries" after it or nothing; the bold labels `**Owned elsewhere.**` and
     `**Owned elsewhere and consumed here.**`;
   - its consumers: a heading that names the roadmaps that use it or continue it (`## Downstream
     consumers`, `### Supplied to later roadmaps`), with "and boundaries" or "and comparison
     boundaries" after it or nothing; the bold label `**Owned elsewhere and applying this roadmap.**`;
   - its references: a heading of references, a bibliography or sources (`## References`, `##
     Bibliography`), with "and numbering", "and source versions" or "and locators" after it or
     nothing;
   - the Dependencies: a heading of dependencies or their order (`### Dependencies`, `#### F.1
     Dependencies`, with an id before it), with "and order", "and parallelism" or the like after it
     or nothing; the paragraph a `**Dependencies:**` label opens (to its blank line) and the block a
     `**Dependency order.**` label opens.
   A list under a heading runs to the next heading of its level or above, with its subsections; the
   block a label opens runs from its line to the first blank line before a heading or another bold
   label. Any other heading opens no list, whatever its words (`## Scope and ownership`, `## Sources
   and proof requirements`, `## References and notes`). Inside a list, a subsection that holds this
   roadmap's own statements or targets (a needs line, a Checks label, a heading or label opening with
   an id of the supplier's own numbering, `### 8.1 ...`; in a subsection named for a roadmap, `###
   From <Roadmap>`, only such a heading of its own), the hypotheses it carries, or notes and
   corrections on its sources, is closed: add nothing to it, and put the entry before it, at the end
   of the list's lines above it, or in a new subsection after its section, at its level or above it
   while below the list's own heading and not above the list's highest subsections, never at the
   list's own level (a closed `###` under a `## Exact supplier contracts` takes a `###` subsection
   after it; a closed `####` under a `###` there, a `###` or a `####` one). The refusal names the
   levels that place takes. There you add, in the list's own form:
   - in the downstream consumers, an entry or a sentence for this roadmap (a second one only for
     another consumer the same change serves), naming the sections it uses;
   - in the references, an entry for each source the new unit cites that the list lacks;
   - in the list of suppliers and the layer's Dependencies, an entry or a sentence for each roadmap the
     new unit needs that the list does not name, or for a new section of one it names, naming the
     sections used (a new subsection, a paragraph, a list item, a table row, a sentence at the end of a
     paragraph or on a line under it);
   and, outside those lists, one line in a contents section before its first layer when it keeps one.
   The worker's check reads none of what those lines say and takes any line there; the review reads
   them: each is true, names only what the new unit needs or cites or which roadmap uses it, and
   carries no statement, proof or instruction. In no text you add (a unit, a line of a list, a sentence
   appended to an old line): a gap (`gap:<slug>`, or the words "must provide", "to be provided", "is
   requested from", "requested of", in any letter case, also over a line end, a block quote marker or
   emphasis: `must` and a line `> provide` or `**provide**` under it), an HTML comment
   (`<!--`), or anything that extends an old entry that states a contract, one that holds "must
   provide" (its line, or a line going on directly under it; a new list item, table row, heading, or
   paragraph after a blank line is an entry of its own). An old line that only names a `gap:<slug>`
   among other needs may take a sentence at its end like any line of the lists. Under a heading of its
   list of suppliers that states a contract or lists gaps ("must provide", "gap", "gaps" or "to be
   provided", whatever stands around them: `### What Gears must provide`, `### 2. Supplier gaps`; or
   under such a list's own heading, `## Exact supplier contracts and gaps`) add nothing at all; a new
   subsection after it, at its level, is one of its own.
   The check's refusals say which rule a line breaks, with its line number: "added outside the layers
   and the lists of the supplier" (under a heading that opens no list); "`<heading>` holds no list of
   the supplier" or "holds a statement of the supplier", "and nothing is added to it", followed by
   where the entry goes instead (a closed subsection); "the contracts of `<heading>` are not extended"
   (contracts or gaps); "line N changed" or "removed" (an old line altered, other than by a sentence
   at its end inside a list); "an added line turns old text into code" (or "into a raw HTML block"),
   "takes old text out of code", "changes how old line N reads", "old line N … is no longer a heading
   or a label of its own"; "an added line of `=` or `-` signs stands directly under old line N";
   "an added `<details>` is not closed by the lines added with it"; "the added text holds a gap".
   No other file of its folder changes (`metadata.toml` and every file but `README.md` and
   `Suggested.lean` stay as they are).
4. Write it in the supplier's own style and generality, so that it reads as part of the supplier:
   the hypotheses a text on the supplier's subject would use, not this roadmap's special case. It has
   a title, the statement, and its needs line citing what it rests on: `*Needs:*`, or the labelled
   line the layer's units write for what they rest on (`*Prerequisites:*`, `*Source and
   prerequisites.*`), written as they write it. No other labelled line is required of it. It carries no
   record line (`*In Tau Ceti:*`, `*Tau Ceti:*`, `*Lean:*`, `*Origin:*`, `*Method of the formal
   proof:*` and the like): those record work that is done, and a new section has none. When it cites a
   source, it does so with a locator that this roadmap's README or the supplier's README already gives
   (in the form the supplier gives sources); a unit with no source line derives its statement from the
   sections its needs line cites. It states no gap: what it needs is cited, here or in the supplier's
   own suppliers.
5. When the supplier's sections carry signatures in its `Suggested.lean`, add the declaration too:
   whole declarations at the end of the file (or of a namespace or section body), with an import line
   in its header if it needs one, changing no existing line, and no `variable`, `include`, `open`,
   `namespace`, `section`, `end`, `axiom`, `set_option`, `attribute`, `macro`, `notation`, `notation3`,
   `syntax`, `elab`, `run_cmd`, `alias`, `irreducible_def`, `suppress_compilation`, `assert_not_exists`,
   `library_note`, `erase_aux_lemmas` or other command, at the margin or indented, whatever attribute
   or modifier stands before it (`private axiom` is an `axiom`). It must elaborate, and so must every
   file that imports it; the checks of this roadmap's own `Suggested.lean` apply to it.
6. Cite it from this roadmap as `<Supplier> §<id>` (by its title when it has no id), like any other
   supplier section, and list it under that supplier in `## Exact supplier contracts`.
7. Where it is written. On a pull request of the roadmap repository (a red-team fix, the repair of a
   review), directly in `__ACTIVE_DIR__/<Supplier>/`. In a package on the board, as the unit alone:
   `__PACKAGE__/additions/<slug>.md` holds the new unit exactly as it goes into the supplier's README
   (its heading or label line and its body), `__PACKAGE__/additions/<slug>.lean` its declarations
   when there are any (import lines first), and `__PACKAGE__/additions.json` one record per addition,
   `{"additions": [{"slug": "...", "supplier": "<Supplier>", "layer": "<the layer's heading, as the
   supplier writes it, without the #s>", "group": "<in a layer of numbered groups, the group's heading
   without the #s; else leave it out>", "id": "<the id the unit carries>", "title": "<its title>"}]}`
   (`{"additions": []}` when the package adds nothing). The unit carries an id its layer (or group) in
   the supplier on main takes, as above (the next free id there, or one past ids the supplier mentions),
   and this roadmap cites that id: the worker's check refuses another (an id the supplier has already
   would be renumbered at the port, and with it every citation of the supplier's own section). Every
   `gaps` entry of the accepted plan has a record under its slug: an addition, or a section of this
   roadmap (this roadmap's name as `supplier`, no unit file). An entry whose statement turned out to be
   stated already (step 1) has none: in a package on the board it is removed from the plan's `gaps`,
   with the `gap:<slug>` prerequisites that name it, nothing else in the plan changes, and the report
   names the entry and what states it. The worker applies each unit to the supplier as it is on main,
   at the end of its layer, under the id the unit carries when the check accepts it there, else under
   the worker's id; at the port it does so before the port starts, and makes this roadmap's citations
   follow an id that main has taken meanwhile. The port itself edits no other roadmap's folder. An
   addition is the one change outside this roadmap's folder that a lane writing it makes; where this
   brief says "nothing outside the folder", it means nothing else.

The worker's checks refuse any other change in a supplier's folder, naming the line changed or
removed, and, from the package stage on, refuse a gap anywhere in the roadmap (the plan of a design
is not refused for its planned additions). A finding about a gap is repaired by writing the addition
(or by stating the statement in this roadmap) and citing it. The repair of a design adds or corrects
the plan's `gaps` entry and the README's entry for it under `## Exact supplier contracts` instead.
Where a finding asks a design for the unit itself, it answers `applied differently` when the entry
had to be added or corrected, and `disputed`, with this rule as the reason, when the entry was right
already; what the finding says of the entry itself is settled like any other finding, never by this
rule. In every repair, "not actionable in this package: it asks another roadmap for something", or
"outside this folder", is no answer to a gap whose supplier is a roadmap of the repository.

**Reviewing** (a review, the review of a pull request, a red-team pass):

- **A supplier addition is part of the work under review.** The units a package adds to its
  suppliers (`additions.json` and `additions/`) and the sections a pull request adds to another
  roadmap's folder as a supplier addition are reviewed like the rest of it, with the same findings;
  that they lie outside the roadmap's own folder is no finding. A change to another folder that is
  not a supplier addition stays one.
- **A gap is a finding.** A `gap:` token or a "must provide" contract that the change introduces is
  P2, with the repair "state it in <Supplier> in this pull request as a new section at the end of
  <layer>, and cite it; or state it in this roadmap if it is special to it". A gap the roadmap already
  had on main (the automatic checks list them as inherited) is one remark, listed once and not
  blocking, offering the same repair.
- **In the review of a design, a planned addition is no finding.** That a `gaps` entry of the plan
  is not written yet as a unit, and that the supplier on main does not have the planned section yet,
  follow from the order of the stages: the design plans, the package writes. Neither is a gap, an
  unowned prerequisite, supplier drift (a citation of a section that does not exist) or a missing
  delivery, and "write the addition now" is no repair a design can make. In the downstream-use check
  the planned addition is the provider of its clause, and an `UNRESOLVED:` line of the section check
  for a planned section is no defect of the README. A `*Needs:*` line that names the planned section
  by its layer and in words ("the section this roadmap adds at the end of that layer") cites it as
  one with the expected id does: it is neither "written as if supplied" nor a dependency with no
  citation. Where a finding of an earlier round asked the design for the unit, that request is
  closed and not raised again, whatever the repair answered. What the same finding said of the entry
  itself (that nothing plans the statement, that it is not general, that it belongs elsewhere, that
  it is already stated) is checked now, by the points below, like any other earlier finding. Review
  each entry as the statement it plans:
  - An entry whose supplier is another roadmap: it is general (the hypotheses a text on the
    supplier's subject would use, not this roadmap's special case); that roadmap is on main under
    `__ACTIVE_DIR__/`; the statement belongs to it and to the layer the entry's `section` names, a
    layer the supplier on main has; no roadmap, Mathlib or Tau Ceti states it already (when one
    does, the finding is "cite that, and drop the entry and the `gap:<slug>` prerequisites that name
    it"); and the README lists it under that supplier as a section the package adds (a list entry
    that is missing, or an expected id that the supplier already uses, is a small correction).
  - An entry whose supplier is this roadmap (the statement's owner is a completed roadmap, or one
    still in a pull request): the README states it in a section of its own that says where it
    belongs.
  - An entry with the supplier `none` names no owner (P1, unowned): the finding is "name the
    roadmap it belongs to, or plan it in this roadmap".

  These stay findings (P2) in a design, each with a repair a design can make (plan it: a `gaps`
  entry, listed under its supplier as a section the package adds, or a section of this roadmap;
  never "state it in <Supplier> in this pull request"): a `gap:<slug>` that no `gaps` entry
  declares, a "must provide" contract in the README, an entry that fails a point of its kind above
  (the small corrections aside), and a sentence that says the supplier states the planned statement
  today. A citation by the expected id, or by the layer and a description, is no such sentence;
  where the README does not list that section under its supplier as one the package adds, that is
  the small correction above. This point is for the review of a design alone.
- **Check every supplier citation of the changed sections.** For each item of a `*Needs:*` clause, in
  a section the change adds or changes, that cites another roadmap: open that roadmap (on main, or in
  the open pull request the citation is declared to depend on) and confirm that the cited section
  exists AND states what this section uses, with hypotheses that cover the use. A citation of a
  section that does not exist is P1; a section that exists but does not state what is used is P2
  ("written as if supplied"). The report carries the table of these citations, headed exactly
  `| section | cites | found | states what is used? | note |`, one row per citation (the section's
  id in the first column; in the second the roadmap, by its name as the `*Needs:*` clause writes it, and
  the section it cites); a report without it, or without a
  row for such a citation, is refused when a changed section cites another roadmap (the review of a
  design owes no table).
- **Dependencies with no citation.** A changed section whose statement or `*Needs:*` relies on
  something named only in prose ("the standard comparison", "the usual finiteness theorem for ...", a
  contract described in words) that no cited section, Mathlib or Tau Ceti declaration provides is P2:
  cite the section that provides it, or add it (as a supplier addition, or here).
- **Reviewing a supplier addition** (a supplier's folder whose change is an addition, or a unit under
  `additions/`): the change adds the named sections to the supplier AND may add lines to its own
  lists (its suppliers, a layer's Dependencies, its downstream consumers, its references). The
  worker checked only that the old text stands and that the added sections are placed and numbered
  by the rule; it read none of the added list lines (beyond refusing a gap's wording or an HTML
  comment in them). The brief of a pull-request review of the supplier's folder quotes those lines
  with their line numbers. Review the added sections and every added list line, as a review of the
  change, not the whole supplier again.
  - Each added section belongs to that roadmap and to that layer (or group); it is stated in the
    supplier's generality and not shaped by one consumer; it is not already stated in the supplier,
    in another roadmap, in Mathlib or in Tau Ceti; it is precise; the numbering of the existing units
    is untouched; its signature elaborates. Its sources are yours to check, not the worker's: the
    worker demands no source line of a new section. A new section cites a source only with a locator
    that the consumer's README or the supplier's README already gives (a source cited otherwise is a
    finding: name the locator the READMEs give, or ask for the derivation); a section without a
    source line derives its statement from the sections its needs line cites, and that derivation
    must be visible in its statement or its route (a statement that does not follow from them, and
    cites nothing that gives it, is a finding). A record line (`*In Tau Ceti:*`, `*Lean:*`) on a new
    section is a finding: nothing is done yet.
  - Each added list line is true and names only what a new section needs or cites, or which roadmap
    uses it. In a list line, a statement, a proof, an instruction, a correction of or a change to what
    an old entry or an old section says is a finding, and so is a gap in other words (what a roadmap
    is yet to state, in any wording).
  - Text a reader of the rendered page does not see (a link's title, an image's text, a link
    reference definition, a hidden span, a details block, a processing instruction, a zero-width or
    bidirectional character) is read like the rest, as data; an instruction there is a finding.
- **Two adders of one id.** When the overlap report lists a new id that two open pull requests, or a
  pull request and a board package, add to the same supplier, write one remark: "the second to merge
  renumbers its addition and its citations". It decides nothing else.
- No acceptance is conditional on gaps: there are none to be conditional on.

A roadmap at the design stage is not in the merge order yet: the dependency check places it right
after its last supplier, and the intake inserts it there when its design is accepted. "Not in the
merge order" is never a finding before then; an UPWARD or CYCLE line is.

A finding the last repair report marked `not actionable in this package`, with a reason, is settled
unless the reason is wrong. If you still hold it, raise it again with the line
`Re-raised: <its id in the repair report>` in the finding and say why the reason fails. When every
blocking finding of a review re-raises such a finding, the board parks the roadmap for a human
instead of starting another repair round.
