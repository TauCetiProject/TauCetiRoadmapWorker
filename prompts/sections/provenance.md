## Copyright, licences and scope

A theorem, a definition and the idea of a proof belong to nobody: a roadmap may state them. Their
expression does not: a source's sentences, its tables and figures, its exercises, and its selection
and arrangement of the material (its table of contents) are its author's or its publisher's, whatever
the copy you read cost. A roadmap is published under the project's own licence, so none of it may be
a source's expression. Check this in three parts, then write the three lines and the section below.

1. **Wording.** For every source locator you verify, and for at least five further passages of
   prose taken from different sections (the wording of a definition, a remark, a proof plan, a
   docstring of `Suggested.lean`), put the roadmap's text beside the source's at its locator. A
   sentence, a displayed list or a proof plan that reproduces the source's wording, or that follows
   it clause by clause with words exchanged, or that translates it, is a finding (P2). The witness is
   the locator (`<source id> line N`) and the number of consecutive words shared: never quote the
   source's passage beyond the 40 words of a witness. The repair is the passage written again in the
   roadmap's own words: write it. What the mathematics forces is not copying: a formula, a standard
   name, a list of hypotheses that can be written in one way only, a statement of a dozen words.
2. **Arrangement.** Count the README's source locators by source and name the source with the
   largest share. Open its table of contents (its text is in the sources cache, or its contents page
   is public) and set the roadmap's layers and sections beside its chapters and sections. A roadmap
   whose layers or sections map one to one, in the same order and with the same scope each, onto a
   run of one source's chapters or sections follows that source's table of contents: P2, also when
   the headings were renamed. The witness is the list of pairs, by number only (`Layer 2 ↔ Ch. III`).
   The repair is the reorganisation: which layers to merge, split or reorder so that each is what the
   final targets need, and at least two further sources, which you name with locators, for the main
   results. An order that the dependency lines force is no finding; the scope of each layer must
   still be the roadmap's own, and you say which dependency lines force the order. A roadmap of one
   research article's main theorem cites that article most: the share is no finding, the mapping of
   its sections is.
3. **Reuse.** Material taken over from a source as it stands (a table, a figure, a list of examples
   or of exercises, numerical data), even with a citation, is a finding (P2) with the repair "state
   the facts the roadmap needs in its own form, with the locator". A declaration of `Suggested.lean`
   whose name, binder names and statement agree with a public formalisation other than the pinned
   libraries is reported to the human reviewers (below), with the repository and the file: a licence
   is theirs to read.

Close the check with one line, `Source independence:`, giving the number of passages you compared
and with how many sources, the source with the largest share of the locators and that share, and
the result of the comparison of contents: for example `Source independence: 14 passages compared
with 5 sources, none shared; largest share <source id>, 41 of 96 locators; contents compared with
<source id>: independent`. When a text or its table of contents could not be read, say which, here
and to the human reviewers. An acceptance carries the line.

Then write one more line, `Research link:`, which says in at most 60 words how the roadmap connects
to research mathematics: the published results or lines of current research that its headline
targets are stated in, are prerequisites of, or are used by, each named with its authors and year
as the README's own sources or a text you read give them. For example `Research link: Layers 4 and
5 are the comparison theorems that <authors, year> use for <result>; README motivation and <source
id> §2`. State only what the README or a source you read supports, and say which of the two the
line rests on. When you find no such connection, write `Research link: none found` and flag the
scope to the human reviewers. An acceptance carries this line as well: the humans who approve read
these lines first.

Last, write the line `Scope:`, which every report carries, whatever its verdict, in one of exactly
two forms:

    Scope: mainstream mathematics — <at most 50 words: the refereed sources, each with its journal or publisher and year, that state the headline targets; which venues you verified and how>
    Scope: POSSIBLY OUT OF SCOPE — <at most 90 words: which test fails and why, with the evidence: the field the headline targets belong to; each headline source with its venue, or "no refereed source found" with what you searched>

It gives the result of the four tests of the Scope bullet below, the field, published mathematics,
personal mathematics, and importance and fit, which you make carefully and with evidence. Name every source that carries a headline target with
its venue as you verified it: the journal with its volume and year, or the publisher and year. The
line is a statement of fact for the maintainers: it changes neither the verdict nor the count of
findings, and a review still reports every error it finds. When in doubt, write the second form: it
says "possibly", a maintainer decides, and a missed flag costs more than a needless one. Whenever you
flag the scope to the human reviewers, the line takes the second form, and the report opens its
`**Summary.**` with the sentence `Possibly out of scope: <the reason in at most 25 words>.` Write the
line beside the two above, never as a bullet of `## For the human reviewers`.

__SCOPE_DECISIONS__

### What a human decides

Some questions are not yours to settle. They are not findings: they change neither the verdict nor
the count of findings, and you ask the author for nothing. Write them for the humans who approve,
in the report's last section, `## For the human reviewers`: one bullet each, at most 40 words, with
the fact you observed and where (a file and line, a source id). Write `- none` when there is
nothing: every report has the section. State facts and never a judgement of importance
or of taste: the human decides. Flag:

- **Scope.** The project plans mainstream research mathematics: subjects with a body of published,
  refereed literature that current research builds on. Make four tests, each with its evidence, and
  flag the roadmap when any fails:
  - *The field.* Is the subject mathematics, or is it physics, cosmology, chemistry, engineering,
    computing practice, finance or another field? A roadmap whose headline targets are statements of
    another field (a model of a physical system, physical constants and units, a physical
    interpretation of a computation) is possibly out of scope even when every step is a correct
    computation. Mathematics that another field uses stays in scope when its headline targets are
    theorems that the mathematical literature states and proves: mathematical physics with theorems,
    probability, statistics, numerical analysis, optimisation, theoretical computer science,
    information theory.
  - *Published mathematics.* Are the headline targets and the central notions stated in a
    peer-reviewed journal article, or in a textbook or monograph of an established academic
    publisher? Check the venue of every source that carries a headline target or defines a central
    notion, from the source itself or its publisher's page where you can read them, never from the
    README's description of it, and state each as verified: the journal with its volume and year, or
    the publisher and year. A self-deposit or self-published outlet does not count: a deposit
    repository (for example Zenodo, OSF, figshare, viXra, ResearchGate), a site that hosts
    manuscripts without refereeing and is not an established preprint archive, a personal web page,
    a code or formalisation repository, a self-published or non-refereed imprint or magazine. A
    headline target whose only source is such a deposit or manuscript is flagged even when the README
    also cites refereed sources for background: the test is which source carries the headline, not
    whether some refereed source appears in the list. A preprint that is not yet published counts
    only together with refereed literature that states the notions the roadmap uses, and the
    `Scope:` line says so. A notion or constant that is the author's own, defined in no refereed
    source, is flagged.
  - *Personal mathematics.* Are statements, notions or constants the pull request author's own, or
    taken from the author's own manuscripts, repositories or notes, with no refereed source stating
    them? Compare the names of the authors and owners of the manuscripts and repositories the roadmap
    cites with the pull request's author as the brief names them, and say what you found: the names
    that match and the items that rest on them, or that none match. State facts and pass no judgement
    on a person. Such a statement, notion or constant is flagged however correct it is.
  - *Importance and fit.* Which standard theory or current line of research uses the headline
    targets? Name it, with the refereed source that shows it. A lemma that serves nothing one can name
    is flagged. Does the roadmap make contact with what Mathlib or the project's library has: is its
    lowest rung not far above what is formalised? Say how far it is.

  Flag as well a roadmap of which one of these holds: its main sources are unpublished, private,
  rediscovered or posthumous notes, or manuscripts of one author that the published literature does
  not take up; its subject is recreational, school or competition mathematics, or a set of exercises;
  its headline theorems serve no later theory that you can name and no refereed source states them;
  it is not mathematics (software, numerical experiments, a history of a subject). Give the
  evidence: the sources by id and venue, what you searched for and did not find. A flagged scope is
  this bullet and the second form of the `Scope:` line.__SCOPE_DECISIONS_BULLET__
- **Licence.** A source or a reuse whose status you could not settle: a copy whose host you could
  not classify, a source that is not published, reused material with no stated licence, a
  formalisation the Lean seems adapted from.
- **Not tested.** The source with the largest share of the locators, when its text or its table of
  contents could not be read: parts 1 and 2 were not checked against it.
