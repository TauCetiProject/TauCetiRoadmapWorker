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

**Writing an addition** (the package, a fix, the repair of a review):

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
   is before your change, mentions that id as a reference to a section or numbered item (after a section
   sign, `§2.6`, `[Quill], §2.6`, or inside a range after one, `2.7` in `§§2.6–2.8`; after a locator noun
   such as Section, Theorem, Lemma, Example, Equation, their plurals or `Thm.`, `Lem.`, `Eq.`; or in a
   sentence saying the number is not used), take the next id it does not so mention (`2.7`, unless that
   is mentioned too), so that no old mention reads as a citation of the new section: that is the id the
   worker gives. An id that only stands in the README as a bare decimal (`2.6 times`) is no reason to
   skip, though the check accepts a skip past any id the README writes as a token of its own (not
   inside a longer id or number: `(2.4.16)` and `14.16` do not mention `4.16`). Never skip past an id
   that only your own new text mentions. Never a lettered id (`2.11a`) while
   the plain one is free. In a layer with no unit, when the README numbers the units of each other layer
   by that layer's identifier (`2.1`, `2.2` in `Layer 2`), the first unit is `### 3.1` in `Layer 3`. In
   a layer whose units carry no id, the new unit has none either: its title, which no heading or label
   of the README has, identifies it. A README with no layer takes a new section at the end of its top
   level, in the form of its last top-level unit. Never renumber, never touch an existing line of the
   supplier, never add a blank line between its old lines: its old text stays line for line, in order,
   and an old line changes only by a sentence appended at its very end, in the lists below. Every other
   line you add lies inside the new unit, which ends where the old text resumes. The only other lines
   you may add to the supplier:
   - in its `## Downstream consumers`, one entry or sentence for each consumer roadmap (this roadmap; a
     second one only for another consumer the same change serves): a new list item or paragraph
     naming it, or a sentence naming it appended at the end of an existing line (that line then
     changes by the appended sentence only);
   - in its references list, one entry for each source the new unit cites that the list lacks, in the
     list's own form (a keyed entry, or authors and a title, as its neighbours; a `### Reference: <key>`
     heading with its entry where the list is made of them); the new unit cites it by its key, or the
     entry says "cited as <KEY>" with the key the unit uses, or the unit names an author of it;
   - in its own list of suppliers (`## Exact supplier contracts`, a `### From other roadmaps`
     subsection, or the layer's `### Dependencies`), an entry for each roadmap the new unit's needs line
     names, naming that roadmap and the sections used, in the form that list has: a `### From
     <Roadmap>` subsection (at the level of the list's own) for a roadmap that has none there, added
     where a subsection ends; a paragraph, list item, bold-labelled paragraph or table row after the
     LAST line of the subsection of a roadmap that has one; a list item in a list, a paragraph among
     paragraphs (in the layer's `### Dependencies`, a paragraph of its own after its paragraph), a
     bold-labelled paragraph among such, a table row in a table; or a sentence appended at the very
     end of a paragraph or entry (its last line, or a line added right under it). A new section of a
     roadmap the list names already gets such a new entry or sentence: never insert into an old entry,
     never extend a range or a list of sections in the middle of a line. Write the roadmap's name as
     the list writes names (`TauCetiRoadmap.<Name>` only where it writes them so);
   - one line in a contents section before its first layer when it keeps one.
   Nothing else in its folder changes (`metadata.toml` and every other file stay as they are).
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
   roadmap (this roadmap's name as `supplier`, no unit file). The worker applies each unit to the
   supplier as it is on main, at the end of its layer, under the id the unit carries when the check
   accepts it there, else under the worker's id; at the port it does so before the port starts, and
   makes this roadmap's citations follow an id that main has taken meanwhile. The port itself edits no
   other roadmap's folder. An addition is the one change outside this roadmap's folder that a lane
   writing it makes; where this brief says "nothing outside the folder", it means nothing else.

The worker's checks refuse any other change in a supplier's folder, naming the line changed or
removed, and refuse a gap anywhere in the roadmap. A finding about a gap is repaired by writing the
addition (or by stating the statement in this roadmap) and citing it: "not actionable in this
package: it asks another roadmap for something", or "outside this folder", is no answer to a gap whose
supplier is a roadmap of the repository.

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
- **Check every supplier citation of the changed sections.** For each item of a `*Needs:*` clause, in
  a section the change adds or changes, that cites another roadmap: open that roadmap (on main, or in
  the open pull request the citation is declared to depend on) and confirm that the cited section
  exists AND states what this section uses, with hypotheses that cover the use. A citation of a
  section that does not exist is P1; a section that exists but does not state what is used is P2
  ("written as if supplied"). The report carries the table of these citations, headed exactly
  `| section | cites | found | states what is used? | note |`, one row per citation (the section in the
  first column, the roadmap and section it cites in the second); a report without it, or without a
  row for such a citation, is refused when a changed section cites another roadmap.
- **Dependencies with no citation.** A changed section whose statement or `*Needs:*` relies on
  something named only in prose ("the standard comparison", "the usual finiteness theorem for ...", a
  contract described in words) that no cited section, Mathlib or Tau Ceti declaration provides is P2:
  cite the section that provides it, or add it (as a supplier addition, or here).
- **Reviewing a supplier addition** (a supplier's folder whose change is an addition, or a unit under
  `additions/`): review the added sections only, as a review of the change, not the whole supplier
  again. Each belongs to that roadmap and to that layer (or group); it is stated in the supplier's
  generality and not shaped by one consumer; it is not already stated in the supplier, in another
  roadmap, in Mathlib or in Tau Ceti; it is precise; nothing else in the folder changed; the
  numbering of the existing units is untouched; its signature elaborates. Its sources are yours to
  check, not the worker's: the worker demands no source line of a new section. A new section cites a
  source only with a locator that the consumer's README or the supplier's README already gives (a
  source cited otherwise is a finding: name the locator the READMEs give, or ask for the derivation);
  a section without a source line derives its statement from the sections its needs line cites, and
  that derivation must be visible in its statement or its route (a statement that does not follow from
  them, and cites nothing that gives it, is a finding). A record line (`*In Tau Ceti:*`, `*Lean:*`)
  on a new section is a finding: nothing is done yet.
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
