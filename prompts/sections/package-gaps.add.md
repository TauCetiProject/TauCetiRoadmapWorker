- `__PACKAGE__/design/plan.json` stays as the accepted design has it, but for the one change named
  at the end of this point. Its `gaps` entries are the statements the design found missing from
  suppliers, and this package realises every one of them as the section on supplier additions below
  says: a new section of the supplier, written as the unit alone under
  `__PACKAGE__/additions/<slug>.md` (with its declarations in `<slug>.lean`), or a section of this
  roadmap when the statement is special to it, or when its supplier is a completed roadmap or one
  still in a pull request (with a sentence saying where it belongs). A statement found missing at
  the package stage is written the same way, with no new `gaps` entry. The README names no
  `gap:<slug>` and no `What <Supplier> must provide` line. The one change (the plan is otherwise an
  input, read and not edited): an entry of `gaps` whose statement turns out to be stated already (by
  its supplier, another roadmap of the repository, Mathlib or Tau Ceti) gets no unit: the README
  cites what states it, the entry is removed from `gaps` together with the `gap:<slug>`
  prerequisites that name it, and the report names the entry and what states it;
- `__PACKAGE__/additions.json`, one record for each addition and for each planned statement stated in
  this roadmap (`{"additions": []}` when there is none), and the units under `__PACKAGE__/additions/`;
