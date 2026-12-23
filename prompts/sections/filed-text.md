## The filed text

The roadmap was made from the target or targets filed for it. What was filed, whole: __FILED__. When
that says `none`, the worker has no filed text for this roadmap: raise no remark about fidelity to a
filed text, skip the rest of this section, and give your report a section `## Filed text` with the
one line `Filed text: none found.` (a review writes that line where its step says).

The filed text is the specification of the roadmap. The triage (`target.md`), the design and every
later text are readings of it: where one of them differs from the filed text, the filed text is
followed, except a statement a repair corrected after a finding (the last rule below).

- **Statements as filed.** Each statement the filer wrote (a numbered section's definition or
  theorem, with every hypothesis, the order of the quantifiers and the constants) is carried into
  the roadmap as filed, reworded only as this brief's rules on wording require. None is dropped,
  weakened, strengthened, or replaced by another form of the result: a source's statement does not
  stand in for the filed one. A more general statement the principles above or the adversarial pass
  call for is an added target, and the filed statement stays a target beside it, said to follow from
  it: it does not become a Check. A filed statement that names a topic or gives a result informally
  (no hypotheses, no numbered sections) is carried by stating it precisely: choosing its hypotheses,
  its generality and the layers it needs is no departure; contradicting it, or covering less than it
  names, is.
- **Statuses as filed.** The status a filer gives a statement is carried as filed: that it is proved
  in a named formal development at a locator, that its route is an outline, that it is a hypothesis,
  or that it is a class with a named instance. It is not rewritten as conditional, conjectural or
  "asserted by" a source, and a headline is not made conditional on anything the filed text does not
  make it conditional on. If you cannot open the named development, say so under
  `## Doubts about the filed text`; the status stays.
- **Citations as filed.** Citations of other roadmaps (name and section) and the filer's additions
  to other roadmaps are carried as filed. Where a cited name does not exist because the board placed
  that text under another name, the citation follows that text to the name it has now, and its row
  under `## Filed text` says so; it is never re-pointed to a different roadmap that covers similar
  ground.
- **The end goal as filed.** When the filed "Why it matters for the library" opens with an end goal
  (the headline result the roadmap ultimately serves, and the roadmaps through which it is reached),
  that sentence specifies the end goal the README's `**Summary.**` names (the section on the README's
  shape, where this brief has it) and the pull request's description carries: in the README's own
  words, never copied, and never replaced by the roadmap's next consumer. It is not a filed
  statement: a Summary or a description that leaves it out is a small correction, not a departure.
- **Where another rule of this brief meets a filed statement**, that rule keeps its force in the form
  that lets the statement stay. *Cite, do not restate:* a filed statement that Mathlib, the pinned Tau
  Ceti or another roadmap already states is carried as the citation of it, by exact name or by
  roadmap and section, where the filed text has it; its row reads `cited: <where>`, and the report
  says how the cited statement differs from the filed one, if it does. *The principles:* a filed
  computational algorithm is carried as the mathematical statement it computes, a copied passage in
  your own words; the row says which. *The worker's checks:* a filed citation the dependency check or
  the section check refuses is recorded as this brief records a supplier gap, and its row says so.
  *An accepted text:* a package and a port do not re-plan: a filed statement the accepted design lacks
  is not restored by them; its row reads `NOT CARRIED: absent from the accepted design`, and the
  review that follows raises it. A filed statement an earlier repair corrected (a row
  `corrected: <finding id>` in a report under the package's `reports/`) is carried as corrected, never
  put back to its filed wording; its row repeats `corrected: <finding id>`.
- **What you add.** What you add beyond the filed text (layers, Lean targets, supplier contracts,
  consumers, Checks, comparisons, sources) is allowed where this brief asks for it, is true and
  sourced by the ordinary rules, and is listed in your report under `## Beyond the filed text`. For
  a target that is one paragraph this list is one line naming what the roadmap states that the
  paragraph does not. A statement about the literature that the filed text does not make needs a
  source you opened.
- **Your own doubts are reported, not acted on.** When you write the text (a design, a package, a
  port) and believe a filed statement false or impossible to state against the pinned libraries, or
  you opened the named development and its locator does not bear the filed status out, the statement
  and the status stay as filed, and your report lists each under `## Doubts about the filed text`
  with the reason (the instance, what the locator holds). Only a plain slip (a typo, a wrong section
  number) is corrected, and listed there.
- **A finding on the mathematics stands.** The filed text settles what the roadmap was asked to
  state, never whether it is true. A review judges every statement by the rules of its brief, filed
  or not: a filed statement it finds false, and a filed status the named development does not bear
  out, are findings, and that the roadmap carries them as filed is no answer. A repair settles such
  a finding, or a person's comment that is right, on the mathematics, as its brief says; its
  `## Filed text` row for that section reads `corrected: <finding id>` with the filed wording beside
  the new one. Nothing else in a repair departs from the filed text.

When you write the roadmap text (a design, a package, a port), your report has a section
`## Filed text` with a table: one row for each numbered section of the filed text, where it is in the
roadmap, and `same`, `reworded`, `moved`, `cited: <where>`, `corrected: <finding id>` or
`NOT CARRIED` with the reason. A target that is one paragraph, not a roadmap text, gets one line
instead of a table: where the roadmap states what the paragraph asks for. A repair (a fix round, an
answer to reviews) ends its report with that section too, after its own sections, with a row for
each filed section its change touched (or the line `none touched`). A review holds the roadmap to
these rules at the step its brief gives them.
