3. **Proof plans and dependencies**: every input of a proof plan is a target of this roadmap, a
   target of a named roadmap at its current version (check that the section and the declaration
   name exist there with the same hypotheses), a supplier addition the package makes (below), or a
   pinned declaration (grep it). A supplier gap (`gap:<slug>`, a "must provide" line) is a finding
   (below). Flag unowned prerequisites, forward references and cycles; run the dependency check
   below.
