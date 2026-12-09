- `__PACKAGE__/design/plan.json`, its top-level `gaps` list only (nothing else in it changes): when
  the package needs from another roadmap something that roadmap does not yet state, declare it as a
  supplier gap there (`slug`, `needs` in one sentence, `supplier` = the roadmap, `section`) and state
  it in the README under `## Exact supplier contracts`, in that supplier's subsection, as
  `What <Supplier> must provide (gap:<slug>): <needs>`. The intake announces it on the supplier's job
  when the package is accepted;
