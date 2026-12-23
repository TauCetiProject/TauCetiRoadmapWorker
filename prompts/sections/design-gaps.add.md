  every target has a locator or a gap entry. When a prerequisite is a statement that another roadmap
  of the repository should state and does not, say so with `gap:<slug>` and a `gaps` entry with that
  `slug`, `needs`, `supplier` and `section`. This is planning, not a contract: the package leaves no
  gap, and writes each entry as a supplier addition (a new section at the end of one of the supplier's
  layers, which this roadmap then cites) or, when the statement is special to this roadmap, as a
  section of its own. So each entry must be general (stated with the hypotheses a text on the
  supplier's subject would use, not this roadmap's special case), must belong to the supplier, and
  its `section` names the layer of the supplier where it goes (`Layer 3: ...`). A supplier must be a
  roadmap on main under the active directory; a statement whose owner is a completed roadmap, or a
  roadmap still in a pull request, is planned in this roadmap (`supplier` this roadmap's name), in a
  section of its own that says where it belongs. No entry has the supplier `"none"`. In the README,
  list each planned addition under its supplier in "Exact supplier contracts" as a section the
  package adds. Never invent another prerequisite kind: the plan is refused.
