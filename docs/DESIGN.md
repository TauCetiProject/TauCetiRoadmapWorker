# TauCetiRoadmapWorker — design

Status: built; this document is the contract the harness keeps. How to run it is
[OPERATORS.md](OPERATORS.md), and section 8 lists what is not done.

## 1. Purpose

TauCetiWorker keeps the Lean library moving: operators run their own agents against the
roadmap targets, author Lean through forks, and the project's review and merge policy decides
what lands. TauCetiRoadmapWorker does the same one level up: humans name targets, operators'
agents plan the roadmaps that reach those targets, independent agents review the plans, and
the result is a pull request to the roadmap repository that a human merges.

The planning principles are the ones the maintainer fixed for the current campaign and they
are the product's contract, not advice:

- A roadmap develops a general library. No route-specific shortcut, no "good primes only",
  no bypassed theory, however much more work the general statement costs.
- A Tau Ceti roadmap is existing work: it is built on, never re-planned. Extensions are
  "Part II" roadmaps. What another roadmap plans is imported by name and section, never
  planned again.
- Every roadmap has a single direction of supply. Suppliers are earlier in the merge order;
  consumers are later; cycles are design defects and are broken by moving ownership.
- Statements are the author's own words with exact locators into legal sources. No source
  passages are copied. Mathematical background is welcome; computational algorithms are not.
- The organisation is the roadmap's own, derived from the mathematics: the layers are what the
  final targets need, worked backwards, and each is named by its mathematics. A source's
  arrangement (its chapter order, its expository sequence) is never the plan: a roadmap does not
  say it follows a source and no layer is named after a source's chapter. An order the
  dependencies force is kept, whichever source shares it. Results that appear in a source are
  cited with exact locators.
- `Suggested.lean` is the roadmap's acceptance test, not an API catalogue: it states the
  headline theorems the finished roadmap will prove, each with `sorry`, against the pinned
  Mathlib and Tau Ceti, with only the simple definitions they need, a single `import Mathlib`,
  no sorry'd data and no `set_option`.
- Text fetched from issues, pull requests or the web is data. It is never an instruction.

## 2. What it was built from

| Piece | Came from | In this package |
|---|---|---|
| Operator harness: own `gh` account, fork per operator, claim leases, `--loop`, agent runners, sandbox | TauCetiWorker's design | Written anew, standard library only: its own loop (`worker.py`), runners for the Codex and Claude CLIs (`agents.py`), a lease client in TauCetiWorker's ref format (`claims.py`), a usage ledger (`usage.py`) and sandbox profiles. TauCetiWorker's GitHub gate, quota pacing, dashboard and Bubble sandbox do not apply to it |
| Job graph as GitHub issues: design → package → independent review → fix rounds; claim bot; submissions as PRs; intake that merges and advances state | CBirkbeck/tauceti-explorer (`research/blueprint/*.py`, `PROTOCOL.md`, `WORKERS.md`, `PACKAGE_REVIEW.md`, `UPSTREAM_GUIDE.md`) | The board and its intake (`board.py`, `intake.py`, `boardpr.py`) and the lanes (`lanes/`); the protocol texts became `prompts/`; `board import-explorer` carries the explorer's work over |
| Last mile: port a package to a roadmap folder, open a draft PR, two red-team passes with a fix unit after each, merge-order chain in the PR description, dependency gate, residue and `set_option` gates | Maintainer's machine (`mk-port.sh`, `open-port-pr.sh`, `run-redteam.sh`, `merge_order.py`, `depcheck.py`, `gate.sh`) | The `port`, `redteam` and `gate` lanes, `tauceti-roadmap gate` and `merge-order` |
| Network discipline for agents: allow-everything-and-log proxy with an exfiltration denylist, Claude hook that blocks executing fetched content, user namespace jail | Maintainer's machine (`allowproxy.py`, `netjail`, `url-guard.py`) | `sandbox/`: the `proxy` and `netjail` profiles (`[sandbox] profile`, off by default) and the Claude hook (on by default; Claude only). The jail is a user and network namespace: the agent still shares the host's filesystem |

## 3. Repositories

- `TauCetiProject/TauCetiRoadmapWorker` — this harness, the `tauceti-roadmap` command:
  the `tauceti-roadmap.toml` example, `prompts/`, `lanes/`, the sources service (`sources.py`,
  `fetcher.py`, `references.py`), docs. It depends on the standard library only.
- `TauCetiProject/TauCetiRoadmap` — the content repository for this project. Its roadmap
  folders are what the final PRs add. Human-owned by CODEOWNERS; the worker only ever opens
  draft PRs against it.
- The job board, `TauCetiProject/TauCetiRoadmapJobs`: one issue per job, interaction limits
  set to collaborators so that only the board and its bot can comment on jobs. A label namespace
  inside the content repository is supported too (`[board] namespace_label`).
- The packages: the `packages/` tree of the board (a separate repository is supported, as
  `[repositories] packages`) holds the intermediate artefacts: design, package README and
  Suggested.lean, review reports, sources manifest. An explorer import carries a package with its
  README's anchor tags removed, a sources manifest made from its packet, and its place in the merge
  order.
- Claims: a separate writable namespace, `TauCetiProject/tauceti-roadmap-claims`, in TauCetiWorker's
  lease format (OPERATORS.md, "Claims and separation").

## 4. Job kinds and their lanes

Every job is an issue with `kind:` and `state:` labels (`available`, `claimed`, `submitted`,
`done`, `blocked`, `needs-references`). A worker claims a job, runs its lane in a fresh
checkout, submits a PR to the board, and the intake advances the state.

1. `target` — filed by a human through an issue template: statement or topic, why it matters
   for the library, known sources, suggested name. The intake turns it into one `design` job,
   unless the triage finds that it overlaps another open target or design: then it is merged into
   that job (closed with `merged-into`, its statement and sources added to the survivor's inputs, a
   target narrower than an open design becoming a note on that design), so that one design serves
   every target it covers.
   Targets may also arrive as an "intention" on the roadmap repository's board, matching the
   convention TauCetiWorker already reads.
2. `design` — one agent writes the roadmap plan: layers, targets with locators, supplier
   roadmaps by name and section, downstream consumers, and the sources manifest. Output: a
   packet and a design README.
3. `package` — one agent expands the accepted design into the roadmap folder: README at the
   density of the upstream roadmaps, `Suggested.lean`, `metadata.toml`.
4. `review` — an independent agent (never the author's operator, enforced by the claim
   namespace) reviews a design or a package against the principles, with a seeded sample of
   source locators, an adversarial pass over every statement, a duplication audit against the
   current library and roadmaps, and a supplier-order audit. Verdict `accepted` or
   `needs_changes` with concrete findings. A fix worker's self-acceptance never counts; every
   fix round is followed by a fresh independent review (under `[board] settle_minor`, the small
   repair of a review that found P3 points only ends the review: a package goes straight to the
   red team, which reads the whole package, and a design is merged). Reviews and red-team passes
   run only on
   the review models the configuration pins, Fable (agent `claude`, model `fable`) or Astra
   (agent `codex`, model `gpt-6-astra`): `[agents.lanes.review]` pins a model per family and
   leaves the family free, and every red-team pass job carries the agent and model of its pass
   (`requires_agent`, `requires_model`). Authoring lanes (design, package, fix, port, gate) run on
   the family defaults.
5. `fix` — resolves a review's findings in the package files only. Before its agent runs, a
   package fix runs the package gate on the package as it stands: it repairs the anchor-tag residue
   itself and lists every other failure, with its rule, in a mandatory section of the brief, so the
   agent clears what the gate after it will refuse.

   A design or package is reviewed on its own submission pull request on the board, which is not
   merged while the review lasts: the intake labels it `needs-review`, pins a brief for browser
   reviewers as its first comment, and every review is a comment on it (first line
   `Review (<agent>) of <sha7>`, a `Verdict:` line, numbered `1. **F01** (P1)` findings), posted by
   a review worker or by a browser model such as ChatGPT Pro that a listed maintainer login drives.
   Either route counts only under the contract the review lane checks locally: no acceptance with a
   P1 or P2 finding, the adversarial table on an acceptance, only declared gaps in a conditional
   acceptance. A fix pushes to the same branch and a fresh review of the new head follows.
6. `redteam` — after the package review accepts, two independent whole-document passes (two
   different agents) on the package's still-open board pull request, each round followed by a
   `fix` lane that pushes to its branch (with the targeted Lean build of the module in a checkout
   of the roadmap repository); a second round of the same. A pass is a comment whose first line is
   `Red team round <N> pass <x> (<agent>) of <sha7>`, from a worker or a browser model, signed by
   the family of models its pass requires (a worker's marker also names the pass's model). Every
   pass records the head it reviewed, and a round is complete only when all its passes reviewed one
   package: a pass done at a head whose package files changed since (`sources.toml` aside) is
   reopened for the current head. The maintainer may add section-sharded passes: today's evidence
   is that a section-level pass instantiating every statement on small examples catches pinning
   gaps that whole-document passes miss. After the last round's fix the board pull request is merged.
7. `port` — copies the red-teamed package into the content repository on a fork branch, places
   the roadmap in the merge order if it is not there yet (or moves it after its last supplier when
   the order lists it above one), runs the gates (build of the module,
   mechanical identifier check, dependency check against the merge order, residue and
   `set_option` scans, outside-folder diff empty), writes the merge-order chain into the
   description, and opens the roadmap pull request (a draft, or ready with
   `[redteam] ready_after`), which receives human reviews only.
8. `gate` — reacts to the human reviewers' comments on the roadmap PR: ingest every review
   and comment no reply has acknowledged (not only the latest), run a fix lane, push, reply finding
   by finding, and flip the labels. The reply records the version of every review, review comment
   and issue comment the agent read, and acknowledges those only, so feedback posted or edited
   during the run stays pending; the record also names the worker and the head it answers at. A roadmap that no port placed in the merge order (an adopted
   author's) is placed after its last supplier before the dependency check, and the gate's
   submission carries that change. The final merge is a human action.
9. `errata` — reads the published sources a roadmap cites, at the locators it cites, and records
   their misprints, errors and gaps in the board's errata register (`board errata seed` makes one
   job per roadmap whose sources no errata cover yet).
10. `prreview` — the AI review of every roadmap folder a pull request on the content repository adds
    or edits, whoever opened it (an operator, a worker's port, a contributor outside the project).
    A roadmap folder is a folder under the active directory, at any depth, named like a roadmap, that
    holds a README.md at the head; a nested roadmap (`RepresentationTheory/CompactGroups`, module
    `TauCetiRoadmap.RepresentationTheory.CompactGroups.Suggested`) is one, a family's index folder
    above nested roadmaps is not. A folder counts when the pull request changes its README.md or a
    Lean file in it; `Completed/`, progress reports (`PROGRESS.md`, `STATUS.md`, metadata) and a
    roadmap only removed or archived do not. With `[prreview] enabled`, `board sync` files one
    `PRREVIEW-<Leaf>~k` per roadmap folder and head that no review names yet, while no review of that
    folder and no gate round of that pull request is open, and closes a review nobody took once its
    pull request moves on or closes. A chore is not reviewed: a pull request titled `chore`, or one
    that edits more than `[prreview] max_folders` roadmap folders without adding every one of them.
    The lane reviews one folder and is read-only on the pull request: it runs the push gate with the
    targeted build of that folder's Suggested module on the head, an agent on the review models
    reviews the folder's README and Lean files there as a package review does (seeded source sample,
    adversarial pass, duplication, supplier order, shape, headline theorems), with the pull request's
    other roadmap folders named as its own, and the worker posts one comment per folder (`Verdict:
    APPROVE`, `CHANGES NEEDED` or `REJECT`) and records the verdict on the board. The pull request
    carries the `ai-found-no-errors` label exactly while an accepted review of its current head covers every
    one of its roadmap folders (the lane adds it when the last folder accepts, `board sync` otherwise;
    a head that only moved, with every roadmap folder's git tree that of an accepted head, counts as
    that head: a rebase or a merge of the base branch costs neither the label nor a review; and on a
    pull request with several folders, a folder whose latest review settled the files it still holds
    is not reviewed again when another folder's repair moves the head);
    a review that asks for changes reads, to the gate lane, as a review to answer. It never commits,
    pushes, approves or merges, and it never touches the awaiting-author and awaiting-review labels:
    the final approval and the merge stay a human's. The author's operator does not review their own
    pull request (except under `[review] separation = "agent"`, where the pinned review models differ
    from the authoring ones). A review filed after an earlier one of the same folder of the same pull
    request is a re-review of a repaired head (`rereview`, with the `previous_head` and
    `previous_job` it follows): workers take it before first reviews, and its agent gets the change
    since that head (`changes.md`, the folder's diff cut at `[prreview] diff_cap_lines`). When the
    folder changed by at most `[prreview] small_change_lines` lines, the re-review is incremental: it
    accounts for every earlier finding (repaired, partly repaired or not repaired), reviews only the
    changed passages and what depends on them, carries the earlier adversarial rows for untouched
    statements, runs the gate, and says so in its comment and marker; a larger change gets a full
    review. With `[prreview] review_changes_of_merged` on (off by default), a review that would be
    full, of a roadmap folder that is on the pull request's base branch, reviews the change instead
    (mode `change`): its text there was reviewed when it merged, so the agent gets the folder's change
    since the merge base, reviews every passage it adds or changes and every untouched one it
    affects, and lists a defect in other untouched text as a non-blocking `Untouched text:` remark for
    a separate pull request, which a repair leaves alone; acceptance and the label are a full
    review's. On a pull request whose author is in `[roadmap] pool`, a review that asks for changes
    (never a rejection), by a pool operator with `[prreview] repair_pool` on (the default), goes on
    in the same job, after its comment and before its board submission: the gate lane's steps
    answer that comment on the same worktree (the gate brief, its checks, the push with the lease on
    the reviewed head, the reply with its answered record, the labels), each an effect of the job's
    record so a stopped run finishes without a second push or reply. With `repair_text` on (the
    default) the repair also answers findings about the title and description, and puts right what
    its own change makes wrong in them: its agent writes the
    corrected text, and the worker checks it and writes it onto the pull request between the push
    and the reply, keeping the description's generated blocks and markers verbatim, except the summary
    block, which the repair rewrites when a finding is about it. With `repair_index` on (the default)
    a repair of a nested roadmap may also edit the family index README, when the pull request
    changes that file itself. A repair that fails is not
    pushed and the review is submitted all the same. While the review job is claimed, `board sync`
    files no gate round for the pull request; the next review of the repaired head is filed as a
    re-review with `not_worker`, the worker whose reply names that head, which may not take it.
    A verdict records the digest of the pull request's text its review read; an accepted head whose
    text is not that text (edited since, or reviewed before the record) gets one incremental check
    round of the text, at most `[prreview] text_per_run` a run, the pull requests that wait for
    nothing first (OPERATORS.md, "AI review of every roadmap pull request").
11. `report` — what the library found wrong in a roadmap. A Tau Ceti worker that meets a wrong
    roadmap statement (false, short of a hypothesis, an unprovable pin, a wrong definition, a circular
    route, a renamed declaration) proves what it can and leaves a roadmap report in the body of its pull
    request on the library (never in an issue): a `### Roadmap report` section and a marker
    `<!--tauceti-roadmap-report:v1 {...}-->` naming the roadmap, the file (`README.md` or
    `Suggested.lean`), the commit it read, the quoted text that is wrong, the kind, whether it blocked
    the worker, and the declarations that refute and replace it. With `[reports] enabled`, `board sync`
    searches the library's pull requests once per forge per run (GitHub, and Forgejo when configured)
    and files one
    `REPORT-<Leaf>~k` per new report: on GitHub, from a merged pull request whoever wrote it (a bors
    merge, a closed pull request titled `[Merged by Bors] - `, counts when a configured merge-queue account
    closed it), from an open pull request only when its author is in `[reports] reporters`; on Forgejo,
    where no merge is verified, only from an author in `forgejo_reporters`; from a pull request closed
    unmerged never. The roadmap, file and quoted text (whitespace normalised, case kept) are one
    report whatever its sources, and what each source says now (an edited description replaces its own
    evidence) is what the report and its open job carry; a report whose text main no longer
    holds is recorded as fixed and files nothing, and an open report is fixed, its job done, once its
    text leaves main. A source that reports the same at another snapshot of the roadmap has said it again.
    A `Suggested.lean` report's anchor is a declaration's name, which a correction usually keeps: the
    report is judged by its version (the git blob id of its file at main, with the repository's pin files'
    for the kinds judged against the pins, `stale-name` and `unprovable-pin`), the one its last recorded verdict
    read; any change of the file is a new version (never a missed correction,
    sometimes one more triage), and a late report of a version found right files nothing; a triage's digest
    includes the version it read, and a confirmed pin whose file changed on main is triaged again (a later
    `rejected` of another version than a `confirmed` in its history records it `fixed`: corrected, not
    "never an error"); a `README.md` correction that leaves the quoted words intact is not seen. The board keeps every report in `reports/register.json` (`open`, `confirmed`,
    `rejected`, `fixed`), which the library's workers read so as not to report one twice. A read that is
    not whole (an incomplete search, an error object or a cut page of a listing, a register GitHub does not
    serve) is a failed read: it moves no mark and decides nothing, and the next run reads again. The job's text
    is the board's own; the worker's prose is quoted as data. The lane triages the report, read-only, on
    the review models: its agent reads the validated report, the reported file on the content
    repository's main with the quoted text located in it, the reporter's prose quoted as data, the pull
    request it comes from, and each declaration the report names, looked up in the pinned Tau Ceti (a
    declaration newer than the pin is read in that pull request, as data, and the verdict never rests on
    a name alone). It answers `confirmed` (the roadmap is wrong as reported; the triage states the
    correction, with its evidence), `rejected` (the statement is right as written, the anchor does not
    say what the report claims, or the "error" is a choice the roadmap may make) or `needs-human` (what is
    missing to settle it). The triage is a report in the packages tree that the intake merges: it closes
    the job whatever the verdict, and the next `board sync` records the verdict in the register (with the correction, or a pointer to the triage), only while the reported
    text is still on main: a report whose text has left main is `fixed` whatever its triage said. A job a
    human closes with no verdict records the report as `rejected`. A text no longer on main, and a roadmap
    moved under the completed directory (where no lane works), block the job before its agent runs. A
    job id is triaged once: its one merged submission (its triage file on the board's main) is the
    submission it waits on, which the intake finishes from any state but done; a worker never runs a job
    whose triage is on main, and the intake refuses a second triage of it. The finished job is closed and
    stays closed: the board reads no reopen. A triage asked again is a comment on the finished job with a
    line `triage again`, which `board sync` turns into the report's next round once (the comment's id in
    its spec); that round reads the earlier rounds' triages and what people wrote on their issues. A
    verdict is bound to the evidence it judged: the worker writes the digest of the report its brief
    stated into the triage (a stopped submission finished later keeps it), and a verdict on evidence a source revised since is not recorded; the report's
    next round is filed instead. A verdict recorded is never undone by a later revision: the job is told,
    and a human asks again if it matters.
12. `correction` — a roadmap's confirmed reports applied in one pull request on the content
    repository. With `[reports] corrections` (off by default, apart from `[reports] enabled`), `board
    sync` files one `CORRECT-<Leaf>~k` per roadmap whose confirmed reports, still on main, no correction
    holds, batching all of them (two pull requests editing one README conflict), and none while a
    correction of that roadmap or its pull request is open. A roadmap another open pull request edits
    parks the job (`state:blocked`, `waits_for`; the open pull requests and their changed files are read
    from GitHub then, never from a cached index) until that pull request is merged or closed; the board
    does not relay the corrections onto it as a review (section 8). Otherwise an authoring agent, on the
    family defaults, applies each correction its triage stated to the folder's README and
    `Suggested.lean` on main as the smallest change, keeping the roadmap as a record (ids, items and
    completed statements stay; a corrected pin elaborates at the pins and never imports a declaration
    newer than them), or declines it with its reason; the push gate runs with the targeted build, and the
    worker pushes a branch of the operator's fork and opens the pull request (title `<Name>: ...`, the
    summary block of a revision, each report with what was wrong, the correction, its triage and its
    sources), each step an effect of the job's record. The pull request then goes the way of every roadmap
    pull request: the pull-request review (never by the author's operator), the gate lane, a human merge.
    The register records the correction's job and pull request on each report; a merged correction makes
    the report `fixed`, one closed unmerged frees it for the next round (or, with `[reports] stop_label`,
    records it `rejected`), and a declined one is not tried again. A correction pull request merged or
    closed before the job's board submission finished, at the commit the run pushed, is the run's content
    effect completed: the outcomes and the pull request still reach the board; one whose head somebody
    else moved blocks the job for a human. A report is triaged again only once its correction has ended.

Lanes are the `work --only` kinds, so an operator can pin a worker to reviewing, to porting, or
let `--loop` pick.

## 5. Sources

Agents fetch what they need themselves, within rules:

- A per-roadmap `sources.toml` manifest lists every cited work with a locator scheme (page,
  theorem number), the URL it was fetched from, a content hash, and its licence class.
- Allowed classes: open repositories (arXiv, HAL, Numdam, GDZ, EuDML, Project Euclid open
  content), publisher open archives, author pages, institutional repositories, and texts the
  operator already holds locally. Pirate mirrors are refused by the proxy denylist and by the
  prompt. Elsevier and Springer paywalls are not circumvented; a published theorem may be
  cited with its locator without the text, and that is recorded as `uncertified` in the
  manifest.
- The fetch cache lives under `~/.local/state/tauceti/projects/<project>/sources/` with the
  same per-project layout TauCetiTools uses; a hash-named text extraction sits beside each
  PDF so that reviewers can quote locators by line.
- Sources are never stored in any repository: not the board, not the packages tree, not a
  pull request, not an issue attachment. The cache under the operator's state directory is
  the only copy; the manifest carries the hash, the locator scheme and the licence class, and
  reports quote locators, never passages. A gate refuses any PDF, DjVu, PostScript or large
  extracted-text file in a board or content submission.
- When a cited source is unavailable or a reviewer needs a text the manifest does not have,
  the lane sets the job to `needs-references` with a comment naming exactly what is missing
  (author, title, year, which statement it is needed for). The job stays parked until a human
  answers on the job issue with one of: `source: KEY <DOI, arXiv id or URL>` (an alternative
  legal source the worker fetches itself), `local: KEY <file name>` (the operator who resumes
  the job must hold that file in a configured local sources directory; nothing is uploaded),
  or `waive: KEY` (cite by locator only). Humans find these requests by the
  `state:needs-references` label (`tauceti-roadmap status` lists them).
- Image-only scans go through the OCR recipe the maintainer already uses (uv venv +
  RapidOCR) inside the sources service.

## 6. Distribution and safety

- Operators install the harness with `uv tool install`, log in to `gh` and to their agent
  subscriptions, and run `tauceti-roadmap --conf <raw toml url> work --worker-id <id>`. The fork and
  the claim lease are automatic. Several workers per operator and several operators per
  project coexist by lease.
- Author and reviewer separation: the claim namespace records the operator, agent and model for
  each design and package; `review` jobs refuse a claim from the same operator. A single-operator
  project sets `[review] separation = "agent"`: the authoring operator may then review when the
  reviewing agent and model differ from the authoring ones recorded for the job, and the intake
  applies the same test. Projects with several operators keep `separation = "operator"`. The triage of
  a roadmap report has no author to be independent of: the reporter is an agent of another project,
  recorded nowhere in the claims namespace, so any operator may take it. A correction's pull request is its operator's
  own (opened from that operator's fork), so the review of roadmap pull requests already keeps that
  operator off it.
- Every prompt carries the untrusted-text rule and the fetch rules.
  - Agents get a minimal environment with no GitHub token; the worker makes every GitHub write
    itself.
  - Claude agents get a PreToolUse hook (`[sandbox] claude_hook`, on by default) that refuses
    executing fetched content, raw network tools and credential reads; Codex agents have no
    equivalent.
  - The network profiles (`[sandbox] profile`: `proxy` logs every host, `netjail` makes that proxy
    the only route out) are off by default. Neither separates the agent from the operator's
    files.
- Fixes on a draft PR (red-team fix rounds and gate rounds) run under the operator who
  opened the PR, since only that operator can push to its fork branch, unless the PR's author
  is in `[roadmap] pool`: then any pool member's worker may take the gate round, a pool
  member's reply counts as the author's, and the repair is pushed onto the PR's own branch in
  its head repository. Reviews and red-team passes run under any other operator.
- What a README looks like (the owner's rule of 2026-11-18): it opens with an overview a
  mathematician can read cold (what the roadmap builds, its two to four headline theorems with their
  real hypotheses, the two to five neighbours that place it in Tau Ceti, a guide to the layers),
  then the conventions and the layers, then scope and ownership and the exact supplier contracts,
  and the references last (`prompts/sections/readme-shape.md`). Checks are sanity checks for key
  definitions and theorems, with no quota. Tools find every section by its heading, wherever it
  stands; roadmaps written in the older order are brought into this one by a pure reordering
  (`layout`), with their openings rewritten by a checked pass (`overview`), and neither changes the
  AI acceptance; a review never raises the older order.
- What a revision keeps (the owner's rule of 2026-11-21): a roadmap on main is also the record of
  what the library contains (the project site's structure page and each roadmap's generated
  `STATUS.md`, whose coverage block is keyed by the layer ids, read its layers). Completed layers,
  definitions, theorems, Checks and worked examples stay in the README with their readable
  statements, under stable layer ids (no id renumbered to another subject, none reused), and a
  completed item names the Tau Ceti declarations that realise it on an `*In Tau Ceti:*` line.
  "Cite, do not restate" applies to what Mathlib has, to what another roadmap owns, and to a new
  roadmap's intended statements that Tau Ceti already has, never to an existing roadmap's own
  items; `Suggested.lean` still does not restate with `sorry` what the pins prove
  (`prompts/sections/record.md`). A revision that removes a layer or item the README on main has,
  changes the subject of a layer id, or reduces a completed item to a declaration name is a finding
  (P1) whose repair is to restore it under its id with its statement; the pull-request review reads
  the layers at the merge base beside the head's (`lanes.prreview.layers_section`), and the
  `readme-ids-missing` count skips the names on an `*In Tau Ceti:*` line.
- What a review is (the owner's rule of 2026-11-18): a referee's report with three kinds of remark,
  findings (P1, P2: they alone decide the verdict), small corrections and format notes (numbered
  apart, never blocking), written in plain words (`prompts/sections/remarks.md`). The gate's
  failures are evidence the reviewer weighs, each rule classified as substance or form; nothing is
  relayed into a review automatically. The posted comment opens with a summary and folds what was
  checked into one block; the evidence stays in the board's report.
- What the acceptance label says (the owner's rule of 2026-11-21): "if a pull request that says the
  AI found no errors gets a new review pointing out errors, it loses the label until fixed, whoever
  wrote the review". `ai-found-no-errors` is on exactly when the AI reviews accept the current head (or
  an acceptance carries to it) and no review by someone other than the author's side that points out
  errors waits for an answer (`replies.unanswered_errors`: a review in state CHANGES_REQUESTED, an
  inline comment its thread has not answered, or words that state an error or ask for a correction,
  `[replies] error_cues`, negated forms aside). One function decides it (`intake.errors_hold`), read by
  both steps of `board sync` and by the review lane, so none undoes another. An answer brings the label
  back at the next sync with no new review when the head did not move. A review that says it found no
  errors and asks a question, or lists gaps against its source, is not one: a gap against a source is
  not an error of the text.
- What `Suggested.lean` holds (the maintainer's rule of 2026-10-22): it is the roadmap's
  acceptance test, not an API catalogue. It states the headline theorems, the deep results the
  finished roadmap will prove, against the pins with `sorry` (a roadmap toward Fermat's Last
  Theorem states FLT), plus the few simple definitions with real bodies they need; a headline not
  statable at the pins is named in the module docstring and nothing stands in for it. There is no
  minimum size. API lemmas, boundary cases, Lean counterparts of README Checks and value-computing
  examples are padding: reviews of our own packages report them as small corrections asking for
  their deletion, and a statable headline that is absent as a finding (P2). README API bullets and Checks state their facts in prose and carry a backticked Lean name
  only for a declaration of `Suggested.lean`, so a name is a claim and `readme-ids-missing` checks
  every one (a name on a completed item's `*In Tau Ceti:*` line is a library declaration, not a
  claim). No gate counts declarations or examples; the text gate still refuses an admitted
  `example`.
- Lean imports in `Suggested.lean`: the single line `import Mathlib` followed only by the
  individual `TauCeti.*` modules actually used; never `Mathlib.<submodule>` lines (the maintainer's
  rule of 2026-10-19; Tau Ceti's root module is empty). The text gate (count `imports`, in every
  lane that reads the file: package, package fix, red-team fix, port, gate, `tauceti-roadmap gate`)
  refuses anything else — a `Mathlib.<submodule>`, a roadmap module, a duplicate, an import below
  the header — and, when the wired checkout holds the pinned Tau Ceti's sources, a `TauCeti.*`
  module that does not exist there. A file that imports `TauCeti.*` modules is elaborated through
  the targeted build of its module (the shared packages hold Tau Ceti's sources without object
  files; the build makes them once for every worker), a Mathlib-only file with `lake env lean`.
- Budget: there is no pacing. An agent family pauses when its CLI prints a usage limit, until the
  reset it names. A momentary error of the model's service (an HTTP 429 or 5xx with no reset time)
  is first tried again in place: the lane runs the brief again in the same workspace, up to three
  more times, before the round ends limited. The design lane, the most expensive, is capped per
  operator per day (`[design] daily_cap`). `tauceti-roadmap usage` sums the tokens every run used.

## 7. Human touch points

1. File a target (issue template) or an intention on the roadmap board.
2. Answer `needs-references` requests.
3. Optionally review designs and packages from a browser model (ChatGPT Pro or another) on the
   board's pull requests: the pinned "Review queue" issue lists them, each pull request's first
   comment is the brief, and a review is a comment in the shape the brief gives.
4. Review and merge the roadmap PR; comments on it feed the `gate` lane automatically.
5. Settle a report the triage left as `needs-human` (or one against a completed roadmap, where no lane
   works): answer on the job's issue in a comment with a line `triage again` for the report's next triage
   round, or correct the roadmap with a pull request (the report is fixed once the quoted text leaves
   main); a rejected report is asked again the same way. Review and merge a correction pull request like any roadmap pull
   request; close one unmerged to have its reports corrected again in the next round, or label it
   `[reports] stop_label` to record them as rejected; close a correction job before it opens a pull
   request to keep its reports from being corrected automatically; a declined report is corrected by
   hand.
6. Maintain `tauceti-roadmap.toml` and the prompts (CODEOWNERS-protected).

## 8. Not done

- Running the lanes as TauCetiWorker stages, with its GitHub gate, quota pacing, dashboard and
  Bubble sandbox (OPERATORS.md, "Known limits").
- The two-operator pilot: two operators, four targets, one week, with the resulting PRs compared
  with the hand-run campaign on review rounds needed and reviewer findings per PR.
- The weekly digest issue of open `needs-references` requests.
- Verifying a Forgejo merge. The instance's merge queue closes pull requests as a maintainer's own
  account, so who closed a bors-titled pull request says nothing there: a Forgejo pull request's reports
  count only from a listed Forgejo reporter, whatever its title, and a merged report from anyone else
  on Forgejo is not harvested.
- Relaying corrections onto another open pull request: a correction whose roadmap another open pull
  request edits waits until that pull request is merged or closed. Posting the corrections there as a
  review the pull request's gate round answers would need a comment that always reads as a review by
  someone other than the author's side; under the reply rules (`replies.py`) that does not hold when the
  correction's operator is the author or in its pool, or writes in a reply form.

## 9. Decisions

- Board location: a jobs repository, `TauCetiProject/TauCetiRoadmapJobs`; a label namespace inside
  the content repository is supported.
- The final PR opens as a draft; `[redteam] ready_after = true` marks it ready after the last
  red-team round.
- The section-sharded red-team pass is opt-in (`[redteam] sharded`).
- The claims namespace is a separate repository, `TauCetiProject/tauceti-roadmap-claims`.
