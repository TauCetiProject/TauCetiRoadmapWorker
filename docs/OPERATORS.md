# Running TauCetiRoadmapWorker

This is the operator's and maintainer's guide. The contract is [DESIGN.md](DESIGN.md); the sources
rules are [SOURCES.md](SOURCES.md).

## Who does what

| Role | Does |
| --- | --- |
| **Humans** | File targets (issue template or an intention on the roadmap board), answer `needs-references` requests, review and merge the final draft pull requests. Nothing merges into the roadmap repository without a human. |
| **Maintainer** | Owns `tauceti-roadmap.toml`, `prompts/` and the merge-order file (CODEOWNERS); runs the board's maintenance (`board sync`, `board intake`, `board stale`), by hand or from a scheduled job with write access to the board. |
| **Operators** | Run workers on their own machines, with their own `gh` account and agent subscriptions. They need push access only to their own forks. |

## Setting up an operator

```bash
gh auth login                      # the account the worker acts as
codex login                        # and/or: claude auth login
uv tool install git+https://github.com/TauCetiProject/TauCetiRoadmapWorker
tauceti-roadmap --conf <toml path or raw https URL> doctor
```

`doctor` exits 1 on any failure and reports: Python, git, gh, the agent CLIs, `lake`, the `gh` login,
access to the content, board, packages and library repositories, whether you can set the board's
state labels, which claims namespace your workers will use (a FAIL when the configured shared one is
not writable), the merge-order file, the state directory, whether every brief renders, the PDF
text extractor, OCR (when enabled) and the sandbox.

**Sources.** The sources service extracts PDF text with `pdftotext` (install poppler-utils) or, more
slowly, with the optional `pdf` extra; OCR of image-only scans (GDZ, most author-page scans) needs
the optional `ocr` extra, installed with headless OpenCV
(`uv tool install --force --excludes https://raw.githubusercontent.com/TauCetiProject/TauCetiRoadmapWorker/main/ocr-excludes.txt 'tauceti-roadmap-worker[pdf,ocr] @ git+https://github.com/TauCetiProject/TauCetiRoadmapWorker'`;
see [SOURCES.md](SOURCES.md#ocr-of-image-only-scans)).
Texts you already hold go in the directories of `[sources] local_dirs` (write them as `~/...` in a
shared configuration); see [SOURCES.md](SOURCES.md).

**Lean.** The package, package-review and package-fix lanes elaborate `Suggested.lean`
(`[gates] elaborate`, default `lake env lean {file}`) in the worker's content checkout, and the
port, red-team fix and gate lanes run the targeted build (`[gates] build`, default
`lake build {module}`, never a bare `lake build`) in a worktree. Elaboration needs `lake` on the
PATH (elan installs the pinned toolchain on first use) and the machine's shared Lake packages for
the checkout's pin, `<state>/lake/<pin>/packages`, which every checkout and worktree links as its
`.lake/packages` and which the first lane to need them fills with `lake exe cache get` once, under
`<state>/lake/<pin>/.lock`, marking `.ready` with the pin; that first fetch does not start below
20 GB free on the state directory's disk (the disk guard), while a ready pin costs nothing. The pin
is the hash of the manifest, toolchain and lakefile, computed again on every setup: a checkout whose
pin moved (main bumped, a pull request branch or a kept commit checked out) is relinked to its new
pin's packages (the old link is unlinked, never followed), and a `.ready` written for another pin
does not count. When elaboration still
cannot run (no `lake`, the fetch failed, the guard tripped) the lane never skips it silently: the
brief's `Elaborate` line says why, the worker's check adds the problem
`Suggested.lean: not elaborated — <reason>`, the package lane's repair pass receives it and the
round fails with it. A `Suggested.lean` imports the Mathlib modules it needs rather than all of
Mathlib, and the individual `TauCeti.*` modules it uses, in any order; the list need not be minimal
(`#min_imports` gives a starting list). Before any elaboration the text gates refuse a file whose
imports break that (count `imports`: a roadmap module, another package, a duplicate, an import below
the header, or a `Mathlib.*` or `TauCeti.*` module missing from the pinned sources when the checkout
holds them, `.lake/packages/mathlib/Mathlib` with its `Init.lean` and
`.lake/packages/TauCeti/TauCeti`), a file with no import (count `no-imports`), or one that carries a
`set_option` (count `set_option`). A bare `import Mathlib` passes: the gate reports it as a note
about form in `GateResult.notes` (`note:` lines of `tauceti-roadmap gate`, `notes` of its JSON, a
"Notes" section of the reviewer's `gate.md`), which no lane counts as a failure (every lane decides
by the counts) and no review raises. An elaboration that fails on a missing object file with an
import that is neither an existing Mathlib module nor an existing `TauCeti.*` module is explained in
its problem line. The shared packages hold Tau Ceti's sources without object files, so a
`Suggested.lean` that imports `TauCeti.*` modules is elaborated through the targeted build of
its module (`[gates] build`, the command the port lane runs): the package's file is synced to
`<active_dir>/<Name>/Suggested.lean` in the content checkout for the build's duration, the build
runs under the pin's lock, the disk guard and a timeout, and the Tau Ceti object files it makes
land in the shared packages for every worker; a Mathlib-only file keeps `[gates] elaborate`
(`lake env lean`). The round log's note says which way was taken (`Elaborate Suggested.lean:
lake env lean …` or `… targeted build … (built N Tau Ceti modules, M s)`). Elaboration problems
are reported whole: every error message up to 1000 characters with its continuation lines,
warnings only when there is no error, at most 40 diagnostics with the first error of every file
always among them. An operator who already holds a built `.lake/packages` may still export it:

```bash
export TAUCETI_ROADMAP_LAKE_PACKAGES=/path/to/TauCetiRoadmap/.lake/packages
```

Workers symlink it into their checkouts and worktrees instead of the shared copy when it was built
for their pin: it must be the `.lake/packages` of a Lake checkout whose manifest, toolchain and
lakefile are the worker checkout's. Otherwise (the operator's checkout is at other pins, or the
directory is not inside a checkout, so its pin cannot be verified) the workers use the shared copy
of their pin, and the round log says why the exported one was not used.

**Host settings: the overlay.** A few keys describe your host or your account, not the project:

- the whole `[sandbox]` table;
- the whole `[worker]` table;
- `[board] dispatch`, which a login that cannot dispatch the board workflow turns off;
- `[sources] local_dirs`;
- `[agents] timeout_minutes`.

Set them in your own TOML file, passed as `--overlay FILE` or `$TAUCETI_ROADMAP_OVERLAY`; with neither,
`~/.config/tauceti/roadmap-overlay.toml` is read when it is there, so that every worker and script of
a host reads one file (`TAUCETI_ROADMAP_OVERLAY=` set and empty reads none). It is merged
over the project file table by table, so the rest of each table stays the project's. Any other key is
refused by name, so an overlay can never change the board's rules (separation, gates, the lanes' models,
repositories).

The `[worker]` table also holds the order and the models of a host's own workers, which are the
operator's to choose: `late_authors` and `late_except` (as `[prreview] late_authors` and `late_except`,
for this host's workers alone: the reviews of those authors' pull requests are taken after every other
job, the pull requests named excepted; both tables' lists count), and `author_models`, login to model: a
review of a pull request by that author, one `late_except` does not name, is taken only by a worker of
the host that runs that model (started with `--model`), and the host's other workers leave it.
`no_review_authors` lists authors whose pull requests the host's workers do not review at all, the pull
requests `no_review_except` names excepted: no worker of the host takes such a review, whatever agent or
model the job names, so the operator decides when one is reviewed.
`no_review_prs` lists pull requests the host's workers do not review, whoever wrote them (the operator
has read them, or their maintainer asked for no automated review): no worker of the host takes a review
of one, and `no_review_except` does not bring it back.
`scope_decided_authors` lists authors whose pull requests a maintainer decided are in scope, whatever a
review's check of scope says (a maintainer's own, for one): a review of one by the host's workers does
not stop at the scope check and does not put `[prreview] scope_label` on it ("The scope gate", below).
`held_logins` lists logins whose reviews and comments the host answers by hand: its `board sync` files
no gate round and moves no label for them, and its gate rounds do not count them among the reviews to
answer, as for the logins of `[replies] ignore_logins`. The
board, its jobs and the project file say nothing of any of these. `doctor` prints what the overlay set. The commands a brief gives agents carry the same
`--overlay`. The saved copy of a URL configuration stays the project's file alone.

```toml
# ~/.config/tauceti/roadmap-overlay.toml
[sandbox]
profile = "netjail"
netjail = "/home/alice/bin/agent-container"
[board]
dispatch = false
```

## Running a fleet

```bash
tauceti-roadmap --conf $CONF work --worker-id alice-review --only review,redteam --loop
tauceti-roadmap --conf $CONF work --worker-id alice-author --only design,package,fix --loop
tauceti-roadmap --conf $CONF work --worker-id alice-port --only port,fix,gate --agent claude --loop
```

* A configuration given as an https URL is read with retries (after 5, 20 and 60 seconds); the last
  good copy is kept in `<state>/config/<sha256 of the URL>.toml` and used, with a warning naming its
  age, when every try fails (a worker fails only when there is no copy at all). The `gh` login at
  startup is retried the same way.
* `--worker-id` names the worker: its directory, its branch prefix and its lease owner
  (`<login>/<worker-id>`). Use distinct ids for concurrent workers. A process holds
  `workers/<id>/worker.lock` for its lifetime, so a second one started with the same id on the same
  machine (a `--dry-run` too, which resets the same checkouts) exits at once with `worker <id> is
  already running here (pid N on <host>; ...)`.
* `--overflow prreview=30,review=45` makes a worker the overflow for those kinds: it takes a job of
  the kind only once the job's issue is that many minutes old, so the workers started without the
  option (the ones on cheaper accounts) get it first. A job named with `--job` is taken at once. When the
  listing of available jobs does not show it yet (GitHub's listing can lag an issue filed seconds ago), the
  worker reads the board again after 15, 30 and 45 seconds before it ends the round idle.
* `--only` pins a worker to some kinds (`target, design, package, review, fix, port, redteam, gate,
  errata, prreview`); without it the worker takes whatever is most useful: first the jobs whose
  roadmap descends from a target a human filed (origin `target:<issue>`), then imported ones
  (`explorer:<job>`; an unknown origin counts as imported), each by stage closest to delivery (GATE,
  PORT, FIX-RT, PRREVIEW, RT, FIX-PKG, REV-PKG, PKG, FIX-DESIGN, REV-DESIGN, DESIGN, TARGET, ERRATA;
  within PRREVIEW, the re-reviews of a repaired head before first reviews), then the oldest issue.
  `[board] human_first`
  and `[board] priority` change that order; `board sync` records the origin on jobs that lack it,
  and `status` prints it. A worker that lists a job whose roadmap none of the listed jobs gives an origin for reads the
  whole board for it, and keeps that reading in `<state>/board-origins.json` for thirty minutes, shared
  by the workers of the host (`worker.board_origins`): on a busy board the reading is over a hundred
  pages, and one a round on every worker spent the host's hourly GitHub quota. One worker of the host
  reads at a time (a lock beside the file; the others rank with the older reading meanwhile), and
  after a reading that failed none tries again for five minutes: when the kept reading ran out, nine
  workers each read a board of 220 pages at once, and with the limit hit every round began another
  reading that failed part-way.
* `--agent` pins the agent family. Without it, each job runs on its lane's configured agent
  (`[agents.lanes.<kind>]`, default `[agents] default`), and a red-team pass on the agent it requires,
  if that agent is installed.
* The model comes from the job and its lane: a red-team pass requires the model of its pass
  (`[redteam] passes`), a review the model `[agents.lanes.review]` pins for the worker's family
  (`codex_model`, `claude_model`: Astra on Codex, Fable on Claude), and the authoring lanes use the
  family's default model. `--model` pins the model as well: such a worker skips every job that needs
  another model, with a line like `skip REV-PKG-X: REV-PKG-X needs gpt-6-astra or fable; this worker is
  pinned to gpt-6.1-sol`. A worker pinned with `--agent` alone lets the lane pick the model. `doctor`
  warns when neither family of the review models is installed on the host.
* `--loop` keeps going: a usage limit pauses only the agent family that hit it, until the reset
  time the agent printed plus five minutes (half an hour when it printed none; each further such
  limit in a row that stopped the agent before any work doubles that, up to four hours, so a worker
  on an account that is out of credits claims and releases a job a few times a day, not every half
  hour), and the worker goes
  on with jobs for its other families; a worker whose every usable family is paused (one pinned with
  `--agent` or `--model`, or with one agent installed) sleeps until the first reset. When nothing is
  eligible it sleeps `[worker] idle_seconds` (default 600). The first poll after a
  failure comes within a minute, and while a job it parked for references waits, it looks every
  minute whether the board answered it and polls at once when it did. Without `--loop` it does one
  round and exits.
* A one-shot round's exit status names its outcome, so a supervisor that starts rounds itself (and
  paces them) needs no log parsing:

  GitHub blocks an account's content creation (comments, issues, pull requests, labels, merges) after
  bursts of about 80 writes a minute or 500 an hour (its secondary rate limit), and every worker, timer
  and script on a host writes as the same operator. `[worker] writes_per_minute` (default 20) and
  `writes_per_hour` (default 400) cap the host's content writes in one shared token bucket
  (`<state>/gh-writes.json`): a write past the cap waits for a slot. Scripts that write with `gh`
  themselves take a slot with `tauceti-roadmap throttle`. 0 for both turns the cap off.

  A busy host reaches that cap on bookkeeping alone: on a host running thirty workers, two thirds of
  the writes were the board's own (state labels, notes on job issues, new job issues), and each
  `board intake` then waited half an hour for slots. `[worker] board_token_command` moves that
  bookkeeping to a second identity: a command that prints a GitHub token, in practice an installation
  token of a GitHub App with **Issues: read and write** on the board repository. The board's writes to
  its job issues then carry that token and are counted in a bucket of their own
  (`<state>/gh-writes-board.json`, the same two rates), while pull requests, merges, reviews and
  replies stay under your login and your bucket. Set it in the overlay, since the command and its key
  are your host's, and list the App's login (`<slug>[bot]`) in `[board] bot_logins`, or the notes it
  writes do not count as the board's. A write the App is refused (a permission it lacks, a token that
  could not be made, its own rate limit) is made under your login instead, so nothing stops; the token
  is kept half an hour and is never printed, a command that fails is run again only after five minutes,
  and while GitHub halts or pauses the App its writes go straight to your login.

  The rest of the host's visible traffic, the worker's own writes on the roadmap repository's pull
  requests, moves to a review identity the same way: `[worker] review_token_command` names a command
  that prints an installation token of a GitHub App installed on the roadmap repository with **Pull
  requests: read and write**, **Issues: read and write**, **Contents: read** and **Metadata: read**. The
  AI review comments, the replies to reviews (`Fixed in …`, `Reply to …`), the housekeeping notes (posted,
  rebuilt by `reformat-reviews`, taken back when a `layout` push is refused), the labels the worker puts
  on pull requests and takes off, its edits of their titles and descriptions (a repair's rewrite of the
  text, the merge-order paragraph, the summary block) and switching a pull request back to draft then
  carry that token, in a bucket of their own (`<state>/gh-writes-review.json`, the same two rates), with
  the same fallback to your login. Opening a pull request, pushing to its branch (the commits of `layout`
  and `overview` included), merging it, changing its base, every write to another repository and every
  write of the board's identity stay as they were; no pull-request review is ever submitted under either
  login. List the App's login (`<slug>[bot]`) in the project file's `[roadmap] review_bot_logins`: every
  host of the project then reads a comment under it as the same comment of a pool member, one of the
  workers' own reviews, replies and notes, never as a review by another party that waits for an answer,
  nor as a word of the pull request's author, on a thread that mixes it with the comments your login
  wrote before. The command is used only while that list names a login (`doctor` warns otherwise): the
  replies of an App no host recognises would read as reviews to answer. For the same reason, before its
  first write in a process (and again with each new token) the worker asks GitHub which login the token
  writes as (GraphQL's `viewer`), and writes under it only when the list names that login; when it does
  not, or GitHub does not answer, your login writes everything, and the worker says so once, with the
  login found and those listed (in its round log; other commands on standard error), as it says the first
  write the App is refused. `doctor` shows the login (row `review identity`) and whether the token
  reads the roadmap repository. The list takes App logins only, never `github-actions[bot]` (the login of
  every workflow) nor one of `[replies] ignore_logins` or `held_logins`, and only an App whose key the
  project's hosts alone hold, that writes nothing anyone else can make it write: every comment under a
  listed login gets a pool member's trust (its chore and aggregate records accept, its replies answer
  reviews). Set the command in the overlay. It may be the same command as `board_token_command` (list
  the App's login in `[board] bot_logins` too): the two identities then share one token, one bucket
  (`gh-writes-board.json`) and one pause when GitHub limits the App; two different commands for one App
  get a bucket each, and may make up to twice the two rates.

  The list needs `schema_version = 2` at the top of the project file: a worker too old to know the
  review identity reads the version as one it does not support and refuses to start, where it would read
  every comment of the App as another party's review, file a gate round for each and take the acceptance
  label off. Roll it out in this order: (1) upgrade the worker on every host of the project and on the
  hosted runner (`board.yml` installs `main` at each run); (2) set `schema_version = 2` and list the login
  in `[roadmap] review_bot_logins` in the project file; (3) only then set `review_token_command` in a
  host's overlay. A looping worker restarts on its own once the installed build changes (step 1); an
  older one still running at step 2 goes on with the configuration it loaded until it stops, and then
  refuses to start.

  | status | outcome |
  |---|---|
  | 0 | submitted, parked (`needs-references`), blocked, or closed as `moot` |
  | 75 | nothing done: idle, or the job was skipped |
  | 76 | an agent's usage limit |
  | 77 | GitHub's primary rate limit |
  | 78 | halted (below) |
  | 1 | failed, or `setup-failed` |
  | 130 | interrupted |

  `--status-file PATH` also writes the outcome as JSON when the round ends: the job and its stage,
  the status and detail, the agent, `retry_at` (for a limit), the seconds worked, the start and end
  times, the exit status, and the token usage of the round's agent runs, summed from `usage.jsonl`.
* `--dry-run` takes no lease, writes the brief to the job folder and prints every GitHub write.
* GitHub's answers about the account stop the worker: a 401 (bad credentials) that stands, or a 403
  naming a suspension, abuse detection or a secondary rate limit.
  - A request answered 401 is sent again after 20 and then 60 seconds; one 401 among good answers is
    not a halt.
  - The worker sends nothing more, writes `<state>/halt.json` and exits with code 78.
  - Every worker of the host stops at its next round boundary, and none starts while the file exists.
  - Look at the account, then delete the file.
  - A 403 about the request itself (a locked issue, a missing permission) is an ordinary failure.

  A spent primary rate limit pauses the worker for 15 minutes; during the pause nothing is sent.

**Watching.** `tauceti-roadmap tail --worker-id <id> [--job <JOB>]` follows a worker's round log
(`workers/<id>/rounds.log`: every line the worker prints, timestamped) and the live output of the
agent on its current job (`jobs/<JOB>/run-N.out`), moving to the next job when the worker starts
one; Ctrl-C stops it. `tauceti-roadmap status [--all]` lists the board's jobs by state with their
age since the issue last changed, for claimed jobs the lease's owner and how long it has held the
job, and under each open blocked job the reason it was blocked with (`reason: …`, at most 300
characters a line): for a gate round that left requests to the operator, the reason its job keeps
(one line per point, no read); for any other, its issue's latest `Blocked by worker …`, `Blocked:`
or `Parked for a human:` note without that opening (one read of the issue's comments). A closed
issue shows no reason and is not read.

**What it costs.** Both agent CLIs stream their events (`claude -p --output-format stream-json
--verbose`, `codex exec --json`); the raw events are kept as `jobs/<JOB>/run-N.jsonl`, and
`run-N.out` gets a readable rendering as they arrive (messages, tools and commands, errors the CLI
reports; never a tool's output), so `tail` shows a Claude run live too. Every run's token usage is
written as a `USAGE` line before its `EXIT` line and recorded, with its job, kind, lane, run, agent,
model, seconds and brief size, in `jobs/<JOB>/usage.jsonl` and `workers/<id>/usage.jsonl`. The
fields are the same for both CLIs: `input_tokens` (read without the cache), `cache_read_tokens`,
`cache_write_tokens`, `output_tokens` (thinking included), `thinking_tokens`, and for Claude its own
`cost_usd` and `turns`. `tauceti-roadmap usage [--worker-id ID] [--by lane|kind|job|agent|model|worker|day|label]
[--since DATE] [--json]` sums them for the host. Input read from the cache dominates long runs
(every turn reads the whole context again); output includes the thinking.

**The tools a brief lists.** Before the agent runs, the worker prepares four things and the brief's
"Tools" section points at them; each is best effort (a failure is a line in the round log and in the
brief, never a failed round):

* the index of open roadmap pull requests: every open pull request of the roadmap repository that
  adds or changes a roadmap folder, listed by one GraphQL query and fetched into a bare mirror shared
  by the host's workers (`<state>/open-roadmaps/`, about 60 MB), rebuilt at most every half hour
  under a lock. `tauceti-roadmap roadmaps list | grep <regex> | show <Name> [--file Suggested.lean]
  [--pr N]` read it with no GitHub token (`grep` searches the folders the open pull requests carry,
  at their heads, then every roadmap on main); `roadmaps refresh` rebuilds it by hand;
* `scratch/citations.md`: `roadmaps resolve` on the roadmap's README. It lists only what is found
  nowhere: a cross-roadmap citation (`Name §1.2`, `Name Layer 3`, `Name A1.2`) whose id the cited
  roadmap does not contain on main or at any open head (an item of a numbered list under its parent
  heading counts), a cited roadmap that exists nowhere, a backticked Lean name whose last component
  occurs nowhere in the pinned Mathlib and Tau Ceti sources (its additive or multiplicative twin
  counts), or a `TauCetiRoadmap.<Name>.x` that roadmap's Suggested.lean does not have. These are
  leads for the agent, never gates;
* `scratch/needs.md` (module `needs`): for each numbered `###` subsection of the README, the sections
  of the README its text cites and its `*Needs:*` line does not list, those cited in a Check only,
  the later sections a `*Needs:*` line lists, and cited numbers the README does not have. A
  reference after a roadmap's name (`Other §4.2, §4.3`) is that roadmap's. Computed from the text, no
  network; leads, since a section named for contrast is no need (a capitalised word before a
  section sign is read as another roadmap or a source, unless it opens a clause: By, Uses, See);
* `scratch/library-main.md` (module `librarymain`, `[prreview] library_main`): the directories of the
  library's main branch that hold Lean files the pinned tree lacks under a proper name the README
  uses (a capitalised word inside a sentence: Beltrami, Sobolev), those where a name's files are
  mostly new first, thirty at most (new files only: a declaration added to a file the pin has is not
  seen). The roadmap is checked at its pins, so what the library gained
  since is otherwise invisible to a review; the reviewer reports it for the human reviewers;
* `scratch/overlaps.md`: `roadmaps overlaps` on the roadmap (module `overlaps`), what neither main nor
  one pull request shows. It lists the other open pull requests that change the same roadmap folder,
  with whether each pair of heads merges (`git merge-tree --write-tree`, git 2.38 or later; "not
  checked" otherwise; a conflict git names no file for, such as a directory rename split, is still
  a conflict); the ids the README cites (`Name §1.2`, `Name Layer 3`, `Name A1.2`, a link to
  `../Name/README.md#heading`) that an open pull request revising that roadmap drops: defined on
  main and at the merge base of main and that head, and no longer at the head (a heading, a bold
  label or a numbered item defines an id; a mention, such as another roadmap's equal number, does
  not; a deleted or emptied README defines nothing), unless the head maps the old id to where it is
  now (`overlaps.mapped`: a row of a table whose header names the earlier numbering, "| Former label
  | … | Now |", or a sentence such as "The earlier separate Layer 1.5 is now §1.3"), which keeps a
  citation by the old id valid and asks nothing of the roadmaps that cite it (a heading anchor does
  not follow a mapping: a link to it lands at the top of the README, unless the head keeps the anchor
  as a line `<a id="old-anchor"></a>` before the renamed heading, which the gate allows when another
  roadmap links to that anchor and no heading has it as its own id: `gates.kept_anchor_lines`); the ids it cites that only an open revision
  defines, which make that revision a dependency; when the job is on a pull request of the content
  repository (never a board pull request), the ids it drops from a roadmap on main that other
  roadmaps cite, on main or at an open head (a mapping keeps their citations valid, but not the
  revision: a layer, section or item of the README on main keeps its id and subject, so its review
  raises the drop as a finding and the report's advice is to restore it, `overlaps.KEEP_IDS`); and
  the closest roadmaps, where a second owner of the
  same objects is likeliest: the five open ones and the three on main closest in vocabulary (tf-idf
  cosine over the README words), and the five, open or on main, closest in the results they name
  and in their headings (`overlaps.subject_neighbours`: capitalised names and heading words, the
  supplier section aside; two plans of one subject under different titles share these whatever
  their prose). First of all, when the pull request adds a roadmap main has gained since it
  branched, the report says it is a second copy (`overlaps.copies`: the README is on main, not at
  the merge base, and the head moves no roadmap there), with the share of main's lines the head has
  and the ids main defines that the head lacks and other roadmaps cite: a review reports that as
  its one P1 finding and reviews nothing else of the copy. The rules in the briefs' "Overlap with
  open pull requests" say what each item asks of the author and, in a review, which finding it is.
  A review closes its duplication audit with one line, `Overlap check:`, naming the listed roadmaps
  whose scope it read and the owner of each shared object; an acceptance without it is refused
  (`Lane.overlap_line_problem`) when the round had the report and its brief asked for the line.
  With no name, `roadmaps overlaps` lists every shared roadmap folder, every pull request that adds
  a roadmap main already has, and every dropped id that is cited somewhere, for the maintainers. The merge-order paragraph
  and the port lane's Dependencies sentence name the open revisions whose numbering a README cites
  (`mergeorder.revision_facts`), so the dependency the rule creates is written by the worker;
* no file, a step of the reviewing briefs (`prompts/sections/provenance.md`, in the reviews of designs,
  packages and pull requests and in the red-team passes): the roadmap's wording is compared with its
  sources at their locators, its layers with the table of contents of the source it cites most, and
  material taken over as it stands is looked for. A reproduced passage, a roadmap that follows one
  source's table of contents, and reused tables or figures are P2 findings. The review closes the
  step with one line, `Source independence:`, and every report ends with `## For the human
  reviewers`: what a human decides and the AI does not (whether the subject is mainstream research
  mathematics, a licence it could not settle), as facts, or `- none`. These are not findings and
  change no verdict. A report without the section, and an acceptance or a red-team pass without the
  line, is refused (`Lane.provenance_problems`) when its brief asked for them, and the posted
  comment says under its verdict how many questions it raises (`prreviews.human_notice`). Every
  report also states its scope in one line, in one of two forms: `Scope: mainstream mathematics — <the
  refereed sources of the headline targets, each with its journal or publisher and year>`, or `Scope:
  POSSIBLY OUT OF SCOPE — <the test that fails, with the evidence>`. The four tests are the field (a
  roadmap whose headline targets are statements of physics, chemistry, finance or another field is
  flagged, even when every step is a correct computation), published mathematics (the headline
  targets and the central notions are stated in a refereed journal or by an established academic
  publisher; a deposit repository, a site that hosts manuscripts without refereeing, a personal page or
  a code repository does not count, whatever else the README cites for background), personal
  mathematics (statements, notions or constants that are the pull request author's own, or come from
  the author's own manuscripts, repositories or notes, with no refereed source: the review compares the
  names of the cited manuscripts' authors and repositories' owners with the pull request's author and
  says what it found, as facts) and importance and fit (the standard theory or current line of
  research that uses the headline targets, named with its refereed source, and how far the roadmap's
  lowest rung is from what Mathlib or the project's library has); the earlier cases
  (unpublished notes, recreational or competition mathematics, no later theory) are flagged as well. A
  report of a round briefed for the line that lacks it, or writes it in neither form, is refused, whatever
  its verdict (`prreviews.scope_statement`, `prreviews.scope_form`). The line changes no verdict and no
  count of findings. A flagged report's comment opens, directly under its verdict line, with a warning
  (`> [!WARNING]`, `**Possibly out of scope.**` and the reason, then the sentence that a maintainer
  decides and that this is no finding), and its marker says `"scope": "flagged"`; a pull request whose
  review is flagged gets `[prreview] scope_label` ("A roadmap possibly out of scope", below). With that
  label set, a pull-request review makes these tests first and stops there when they fail ("The scope
  gate", below). A board may record the maintainers' decisions on scope (`[prreview] scope_decisions`,
  "Recorded scope decisions", below): every reviewing brief then gives them, and a test whose failure one
  covers is met, so that the line takes a third form, `Scope: in scope by a maintainers' decision — <the
  decision, the test it meets, the other tests>`, which flags nothing (marker `"scope": "decided"`); a
  report in that form on a board that records none is refused;
* `scratch/signatures.md` (lanes that elaborate, with the pin's Lake packages ready): the elaborated
  type of every declaration of Suggested.lean (`#check @name` appended to a copy, elaborated with
  `[gates] elaborate` and `--json`, split like a command line and run without a shell), and the
  section binders that look lost: an instance or a named hypothesis `h…` every variable of which the
  type keeps while the binder itself is gone. A red-team pass, which does not elaborate, gets the
  transcript only when the pin's packages are already fetched on the host: it never starts a fetch.
  The transcript is made before the lane's own gates read the file, so the worker first refuses a
  file that matches `[gates] forbidden_patterns` or runs code at elaboration (`#eval`, `run_cmd`,
  `initialize`, macros and elaborators, `unsafe`, `IO`); the brief then says why there is none.

When the worker's checks of a run's deliverables fail (the plan's schema, the report's shape, the
manifest, the privacy and source-material rules), the agent gets one repair run in the same
workspace, with the problems appended to its brief ("Repair these problems in place; change
nothing else"), before the job fails; the two runs count as one attempt. When a job is retried on
the same worker, its brief points at the earlier attempt's `problems.txt` (kept as
`problems.previous.txt`) and its `unsubmitted/` folder, so the agent repairs instead of starting
over. A design that needs something a supplier has not written yet says so with a `gap:<slug>`
prerequisite and a `gaps` entry naming the supplier and its section; the intake posts each such gap
on the supplier's open job on the board (or on the design's own issue when it has none).

A round that stops before it submits or parks its job (the lane fails, git or GitHub raises, the
agent hits a usage limit, its lease is lost, or you press Ctrl-C) releases the lease and puts the job
back to `state:available` with a "Released by worker" note (a job that needs a human goes to
`state:blocked` instead, and one with nothing left to do is closed: `moot`, below). Either move is
made only while the job is still as the round left it: the issue's newest "Claimed for" comment
names this worker, no other owner holds a live lease on the
job, and its labels, read again just before the write, still say `state:claimed`. A job another
worker took over, or that was submitted or finished meanwhile, is left as it is (logged `<JOB>: left
as it is, not set to available: <why>`). A usage limit is any agent run whose stdout or
stderr carries one of the CLIs' limit messages ("out of usage credits", "usage limit", "manage
usage credits", "hit/reached your … limit", "model is at capacity"; on a run that exited non-zero
also "rate limit", "Too many requests"/429), wherever the text appears and whatever the exit code:
the round is logged `limited: <message>` (`limited (after N min of work): <message>` when the agent
had worked before the limit stopped it), the job is released, no attempt is consumed, the run's
output stays in the job folder, and the family is paused until the reset time the message gives
(half an hour when it gives none, doubled for each such limit in a row that came before any
work, up to four hours).

A momentary service error is tried again in place before the round is given up. When the message
is one of the service's own ("model is at capacity", an overload, "Too many requests"/429, "rate
limit", `API Error: 429` or `API Error: 5xx` such as `API Error: 503 status code (no body)`) and
names no reset time, the worker waits 60 seconds and runs the same brief again in the same
workspace, then 120 and 240 seconds before a third and a fourth run. The agent is told that an
earlier run was cut off and that it continues from the files that run left. Each run has its own
`run-N` logs and its own usage record, and each wait is printed and kept in the job folder's
`requests.log` (`a service error cut the agent off (<message>): its brief runs again in 60 s
(further run 1 of 3)`). Only when the last of those runs is cut off too does the round end
`limited`, and the family is then paused for five minutes plus the usual five-minute margin. A
limit that names a reset time, a limit of the account (credits, a weekly or per-model limit) and a
run that reached its timeout are never run again. The summaries `tauceti-roadmap summary` writes
run their agent outside the lanes and are not tried again.

A Claude session can also change model while it runs: the CLI, after a notice from the first model's
service, carries on with another one. Work is recorded under the model the worker asked for, and the
independence of a review is decided by that record, so nothing such a run wrote is submitted, kept on
a `wip/` branch or handed to the next attempt: the round ends ``failed: the agent's session changed
model (`<first> -> <second>`): nothing of this run is submitted``, and in the repair that follows a
posted review the review is submitted and the repair is not pushed. The board checkout goes back to
the board's main, the job's scratch folder, its `unsubmitted/` copy and its problems file are removed,
and the port lane removes its worktree and the roadmap's branch. The worker compares the model the
session started on with the model of each answer, leaving out the sub-agents an agent starts, and the
model it asked for with the model the session started on (a full id with the id, an alias such as
`opus` with the id's family; any other name is not compared; when the CLI starts a session under a
name that is no `claude-` id, the first model that answered stands for the start, in this comparison
and in the one with the later answers); a repair that
runs on another model by `[prreview] repair_models` asks for it and starts on it, so that is no change.
Names are compared by their id: a context-window suffix (`[1m]`), a provider's prefix that ends at a
`.`, `/` or `:` before `claude-`, `-latest` and a minor version `-0` are left out. A release date
(`-20251001`, `@20251001`) or a provider's version (`-v1`, `-v1:0`) counts only where both names carry
one: two different dates are two models, a name without a date is any release of its id. Each
answer is compared with the start and with the first answer, so a session that moves between two
releases is seen unless the later answer carries no date, or neither the start nor the first answer
carries one. A session whose events could not be read to their end counts as changed too (the line
names the error that ended the reading), since what it answered after that is not known. An agent of
either CLI whose events can no longer be read is stopped at once, with the processes it started: the
run's log then has the line `the agent's events were not read to their end (<error>)` and ends with
`EXIT -9`, whenever the log itself can be written. When the log or the file of the events beside it
cannot be written (a full disk, for one), the round ends with that error, whatever the log shows. Token
usage that the CLI reports in a shape the worker does not read is left unknown, with the line
`the agent's usage was not read (<error>)`. A process the agent left behind does not hold the run:
after the agent has ended the worker waits a minute for the rest of its events, then writes
`the agent's output was still being read when the wait for its end was over` into the log and goes
on. What such a process writes after the run's closing lines is no part of the run; at the first whole
line it writes then the worker closes its end, and that process's later writes fail. The run's log has a
`MODEL-CHANGED` line before its `EXIT` line, and its usage record a `model_changed` field. A line of
the agent's own words that would read as either is written to the log after a space. The next
round of the job reads the `MODEL-CHANGED` line before it keeps anything the run left, so a worker stopped between
the run's end and the round's own check delivers nothing either. A run the worker was stopped under
has neither line: the next round reads that run's raw events instead, and keeps nothing when its
session had changed model. When such a job's folder is pruned (`[worker] keep_job_days`) before the job
runs again, a note of the change (`model-changed.txt`) stays in the logs' place and the next round
reads that. A round whose run ended with a changed session counts as a failed attempt of the job; a run the worker was
stopped under counts as none. A summary (`tauceti-roadmap summary`, and the one a port writes) and an
overview written by a session that changed model are refused in the same words as any other refusal.

A fault before any agent runs (a brief that does
not render, a checkout that fails) is on the operator's side: the job is released as
`setup-failed`, not counted against it, and the worker process leaves it alone until it restarts.

A round whose job has nothing left to do, and never will, ends `moot` (logged `<JOB> moot: <why>`):

* a gate round whose pull request was merged or closed, as a read of the pull request says. One that is
  only missing from the listing of open roadmap pull requests, or that cannot be read, is released as
  `setup-failed` with `pull request #N is not an open roadmap pull request`;
* a gate round none of whose reviews waits for an answer any more (a review's repair or a hand reply
  answered it), once something has happened on the pull request since the round was filed (a review, a
  comment or an inline comment newer than the round's issue). A round whose submission has started on
  this worker goes on and finishes its kept run. Three others are released as `setup-failed` with the
  one message `#N: no unanswered review`, so that the job's issue does not tell them apart:
  - nothing has happened on the pull request since the round was filed. The board filed it on its own
    reading of the same events, and a worker that reads them otherwise (another build, a configuration
    it has not reloaded yet) would otherwise close a round at every board run and see it filed again; so
    a round is closed at most once per new event, and a read that returns no events closes nothing;
  - its own reply is on the pull request, posted less than a day ago, and it left nothing to the
    operator: the worker whose kept run posted the reply may still owe the board submission, kept in that
    worker's folder, and finishes it when it takes the job. A day is longer than that worker's retries and
    its ordinary pauses (not than a usage limit that resets later still, which then costs the board's
    copy of the report, the reply being posted); past it the round is closed;
  - what waits is by a login this host answers by hand (`[worker] held_logins`): a `board sync` run
    without that setting filed the round and would file it again, and a worker of another host, if one
    may take the job, answers it.

  These rounds stay open: each worker process claims each of them once, releases it, and leaves it
  alone until it restarts (`setup-failed`), as for a fault before the agent. A round kept because
  nothing has happened since it was filed includes one whose answer arrived between the board's reading
  and the creation of its issue, one whose review was withdrawn by an edit, and one that a change of
  settings or of the worker made needless for every host. Each ends by itself at the next review or
  comment on the pull request (closed, or answered) or when the pull request is merged or closed; an
  operator may also close its issue by hand;
* a red-team pass or a red-team fix on a roadmap pull request that was merged. One whose pull request was
  closed without a merge may be reopened, and nothing would file the job again: it is released as
  `setup-failed` with `pull request #N is not an open roadmap pull request` (see "Known limits").

Instead of releasing the job, the worker closes it the way the board closes a round nobody needs:
`state:done` with the `superseded` label, the issue closed, and the comment ``<why>. This job has
nothing left to do; closed by worker `<id>`.`` (``Pull request #905 was merged. …``, ``#905: no
unanswered review is left. …``). As for a release, the close is made only while the issue's newest
"Claimed for" comment names this worker and its labels, read again just before the write, still say
`state:claimed`; a job moved on since is left as it is (logged `<JOB>: left as it is, not closed:
<why>`). No failure is counted, the run kept for the job (if any) is forgotten, and the worker process
never takes the job again. When the board refuses a write, nothing is forced: a job whose state could
not be written stays claimed (logged `<JOB>: left as it is, not closed: the board refused a write
(…)`), the stale-claim release puts it back, and a later process finds it moot again; a job set done
whose issue could not be closed (logged `<JOB>: set done, not closed: …`) is taken by nobody, and the
next `board sync` closes it when it is a gate round (a red-team job stays done on its open issue until
a person closes it). That close adds no comment: when the worker's comment was the write refused, the
issue shows `state:done` and `superseded` with no reason, which only the worker's log gives. GitHub's
rate limit or a halt during the close stops it where it is, as for a release, and the round is then
logged as GitHub's (`github-limited`, `halted`), not `moot`; a kept run is forgotten whenever the state
was written. A worker without write access to the board closes nothing: its claim was never written,
so the close finds no claim of its own (`left as it is, not closed: its issue carries no claim`); the
board closes the gate rounds of closed pull requests (see "Board maintenance"), and the other rounds
stay as they are. A one-shot `work` round that ends `moot` exits 0, also when the close was not
written; the job may then still be `available` for the next round a supervisor starts.

Nothing has to be done by hand to bring back a gate round closed this way: when a review of its pull
request waits, the next `board sync` files a new round, numbered after it. A red-team pass or fix closed
this way (its pull request was merged) comes back only by hand, should it have been closed by mistake:
reopen its issue, remove the `superseded` label and set `state:available` (its only state label); a
worker that still reads the pull request as merged closes it again.

**Upgrading.** At startup a worker copies the briefs and issue templates of its build into
`workers/<id>/build/<version>+<hash>/` and renders only from that copy, so reinstalling the tool
(`uv tool install --force ...`) under a running worker cannot mix new briefs with old code. At
every round boundary it compares the installed build with the one it started on; when they differ
it logs `installed build changed (old → new); exiting for restart` and exits 0, so run workers under
a service that restarts them (`Restart=always`), or start them again by hand.

**Upgrading to a build that changes what a review must hold.** A build that changes the review lane's
checks of a report, or what its gate reads, meets two kinds of work kept from the old one; handle both
when the workers stop for the upgrade.

1. *Kept review runs.* A run whose submission stopped part-way is kept in the worker's
   `pending-push.json` and finished at its next round, with the report checked again by the new build. Look
   in each worker's file for jobs `PRREVIEW-…`. With none, nothing is to do. Otherwise let those workers
   finish them (one more round) before the upgrade, or accept that each is refused once after it ("the
   kept run no longer passes its checks") and runs again from its agent; a review comment already posted
   is posted again only if the verdict changes.
2. *Kept gate records.* A review keeps its gate's result at the head reviewed (`gate.json` in the job's
   folder) and uses it again at that head. A record made by the old build differs from a new one only where
   the change matters (for the reading of a checked-out tree without following links: a head where a
   roadmap file is a symbolic link or not a regular file). With the workers stopped, look for symbolic links
   below the snapshots of pull requests in the state directory (`rev/`, leaving out `.git` and `.lake`). If
   none lies below a roadmap directory, keep the records. If one does, or to be safe without looking,
   delete the review jobs' gate records (`workers/*/jobs/PRREVIEW-*/gate.json` in the state directory):
   each review in flight then runs its gate once more, with its build.

**A changed configuration.** A worker holds the configuration it loaded when it started. A looping
worker therefore looks again at every round boundary, at most every five minutes: when the
project's file or the operator's overlay differs from what it loaded, it logs
`the configuration changed (old → new); exiting for restart` and exits 0, as for a new build, and
the service starts it on the new configuration. It never stops in the middle of a job. A
configuration that cannot be read, or that does not validate, restarts nothing: the worker goes on
with the one it has. A job that fails three times on one worker is
skipped by that worker (the count is in `workers/<id>/attempts.json`; delete the job's entry to let
the worker try it again); other workers may still try it. The design lane is capped per
operator per day (`[design] daily_cap`), counted in `design-ledger.jsonl` on the host.

Disk space: the port, red-team, red-team fix, gate and pull-request review lanes check out and build
the roadmap repository, so a worker does not start one when the state directory's disk has less than
`[worker] min_free_gb` GB free (default 20, at least 2; a host's setting, so it can go in the overlay):
it logs `skip <JOB>: only N GB free …` and takes other work. `doctor` names that floor and warns below
40 GB. Fetching the shared Lake packages of a pin stays at 20 GB whatever the setting says (a ready pin
costs nothing). Below 20 GB, a build job whose pin is ready runs; one whose pin is not ready stops at
its setup, before any agent run, review or push (its build would make Lake fetch the packages itself): the
worker logs `skip <JOB>: its Lake packages are not ready and fetching them needs 20 GB free (N GB free)`,
puts the job back to `state:available` without counting a failed attempt, and leaves it while that pin
is not ready and the disk below 20 GB (the pin is kept in the job's folder, `lake-wait.json`). Lower the
setting only on a host whose pins are provisioned; the worker never fetches a pin below 20 GB. Nor
does it start the targeted build of a `TauCeti.*` import below 20 GB (the package lane, the package
fix, the red-team fix on the board's pull request): a run whose only problems left are such builds
keeps its deliverables as a failed one does (`wip/<JOB>` for the package lane), but the worker logs
`skip <JOB>: Suggested.lean: not elaborated — only N GB free …`, puts the job back to
`state:available` without counting a failed attempt, and leaves it while the disk is below 20 GB
(`build-wait.txt` in the job's folder, removed when a build starts). A full
disk never crashes the worker loop: the round is logged and the worker waits for its next poll.

Job folders: a worker removes its own job folders (`workers/<id>/jobs/<JOB>/`: briefs, agent logs,
scratch) that nothing has written to for `[worker] keep_job_days` days (default 3; 0 keeps them all;
a host's setting, so it can go in the overlay). It does so at its start and when a round starts, and
logs `pruned N job folder(s) not written to for 3 days: <names>`. A folder's age is that of the
newest modification of the folder itself and of the entries directly inside it. Kept whatever their
age:

- the folder of the job the round is about to run (at a worker's start, when no job is chosen yet:
  of the job named with `--job`), so a retry still finds the earlier attempt's `problems.txt` and
  `unsubmitted/`;
- the folder of every job with a record in `pending-push.json` (a submission that stopped part-way:
  the next attempt finishes it from that folder).

A folder whose last run's session changed model is emptied all the same, but the folder stays with
one small file, `model-changed.txt`, that says how the session changed: the job's next round on this
worker reads it and keeps nothing of that run (`N job folder(s) whose last run changed model keep
only the note of it: <names>`). Once the job has run again on this worker the note counts for
nothing, and the folder goes like any other. A job that never runs here again keeps that one file for
good; remove it by hand if you want the folder gone. A job's runs are numbered above every file an
earlier run left in its folder, so a run after a pruning that was stopped half-way is never taken for
the one before it.

The logs of a job that failed or was parked go with its folder, so read them within those days.
Nothing outside the worker's own `jobs/` is touched, and a symbolic link there is neither followed
nor removed. A folder that cannot be read or removed stays and is one line in the round log (`N job
folder(s) could not be pruned and stay (<name>: <error>)`); it never fails a round. While
`pending-push.json` cannot be read, nothing is removed.

A run that fails the worker's checks gets repair runs in the same workspace, each fed only the
problems that remain, up to three while their number strictly falls (74 → 20 → 3 → 0 submits; a
repair that does not reduce them ends the attempt). A design or package run that still fails leaves
its deliverables (those safe to publish: no source material, no local path) on `wip/<JOB>` on the
operator's fork, recorded on the job; the next attempt, on any worker, starts from them, and the
branch is deleted when the job submits.

Pushes name the head the work was built on (`--force-with-lease=<branch>:<head>`, checked against
the remote itself). When the branch moved while the job ran, nothing is pushed and the job is set
to `state:blocked` ("the pull request moved from X to Y while the fix ran"): a human, or the next
round, rebases the work. A push that fails otherwise is tried three times, a minute apart; then the
run is kept (`pending-push/`) and the job released, and the next attempt on this worker restores the
deliverables and the commit, runs the checks again and pushes, without running the agent (after
three such attempts the run is given up). Every checkout the worker creates carries the operator's
git identity in its own configuration, so an agent's own `git commit` works.

The record in `pending-push.json` is written before a submission's first push: the commit, its
branch and pull request, the head the push expects, and the steps still `outstanding` (a fix on a
board pull request: `push`, `comment`, `submitted`; a submission pull request: `push`,
`pull-request`, `submitted`; a red-team fix or a gate reply on a roadmap pull request owes
`content-push` and `content-comment` first), each moved to `done` as it happens. A submission that
stops after something reached GitHub (a comment refused after the push, a lost answer, a crash) is
kept even when the error would not pass by itself, and the next attempt does only what is still
owed: a pushed fix gets its comment and `state:submitted`, with no agent run and no new commit.
Before finishing a kept run the worker compares it with GitHub: a push the pull request already
shows counts as done, and a comment is posted only if no comment of the operator's carries the
job's marker and head (on a roadmap pull request: the same text). A run that is no longer the
current one is dropped instead (`skipped: dropped the run kept after its submission stopped: …`;
the next round runs the job afresh): its pull request is closed, its branch moved past the pushed
commit or away from the head the run was built on, or the job was filed again.

## The job graph

```text
target ──triage──▶ DESIGN-Name ═══ board PR (needs-review) ════════════▶ merged ──▶ PKG-Name ═══ board PR (needs-review) ══╗
                         REV-DESIGN-Name ─accepted─┘                                   REV-PKG-Name ─accepted─┐          ║
                          │ needs_changes ▲                                             │ needs_changes ▲     ▼          ║
                          └▶ FIX-DESIGN-Name~2 (pushes to the PR) ┘                       └▶ FIX-PKG-Name~2 ┘  RT-Name~1a, RT-Name~1b
                                                                                                              ▼          ║
                                                                                                FIX-RT-Name~1 (pushes)  ║
                                                                                                              ▼          ║
                                                                                        RT-Name~2a, ~2b ─▶ FIX-RT-Name~2 ║
                                                                                                              ▼          ║
                                                                           PORT-Name ◀── merged ◀════════════════════════╝
                                                                              │ roadmap PR (draft, human reviews only)
                                                                              ▼
                                                                  GATE-Name~k (branch owner) ─▶ reply
```

A design or package submission is not merged right away: its board pull request stays open, labelled
`needs-review`, through its reviews, their fix rounds (pushed to its branch by its owner) and, for a
package, the red-team rounds; every review or pass is a comment on it (see "Reviewing from a browser
model" below for the shape). A round's fix follows only when every pass of the round reviewed the
same package: a pass done at a head whose package files changed since (`sources.toml` aside, as after
a rebase onto main) goes back to `state:available`, its issue reopened, with a note on the pull
request. After the last red-team fix the intake merges it and creates the port.
The merge carries the deliverables of the jobs that wrote the pull request and, for an explorer
import, the files its import marker declares under the roadmap's folder (the explorer's
`review.json`), each through the submission checks (source material, local paths, JSON/TOML). A merge
the checks refuse (`#N: FIX-RT-<Name>~r pushed, but not merged yet (...)`) leaves the fix submitted,
and every intake run tries it again; nothing needs to be pushed.

**Consolidation.** Before a target becomes a design, its triage compares it with every other open
target and every open design on the board (names, statements, and the triage or design files that
name their suppliers; the brief lists them). Besides `design`, `part-ii` and `duplicate`, the
triage may answer `Verdict: merge-into <TARGET-Name or DESIGN-Name>` when the target overlaps that
job. The intake then closes the target with the `merged-into` label and a link, and adds its
statement and sources to the surviving job's inputs (`absorbed`); a target that merges into
another target reaches that target's design brief, which lists every absorbed statement; a target
merged into an open design (one narrower than the design) is also posted on the design's issue as
a note for its author. A merge into a job that is not an open target or design is parked for a
human.

Job ids follow `KIND-NAME~roundN`. Round 1 of a design, package, review or design/package fix has
no suffix; red-team passes (`RT-Name~1a`), red-team fixes (`FIX-RT-Name~1`) and gate rounds
(`GATE-Name~1`) always name their round. A review that does not accept sends its artefact to a fix
round, and every fix round is followed by a fresh independent review, with one exception under
`[board] settle_minor` (off by default): a package review whose every finding is P3 ends with its
repair. When that repair round, from the head the review read to the head it pushed, changed at
most `[prreview] small_change_lines` lines of the package (its own report aside) and no file
outside the package, the intake files no further review round: it records the acceptance on the
review's job (the verdict file the merge writes names the review, the repair, both heads, the number
of findings and of lines), says so on the board pull request, and creates what an accepted package
releases, the red team on that pull request or, without one, the port. A repair of a review with a
P1 or P2 finding, a larger repair, and one that touched another file are reviewed again as before.
A design review that found P3 points only ends in the same way: once its small repair is pushed,
the intake merges the design's pull request at the repaired head with an accepting verdict file of
the same form, announces the plan's supplier gaps, creates the package job and places the roadmap
in the merge order; a merge that fails is tried again by the next scan. A package review round that was filed before the switch was turned on,
and that nobody has taken, is closed as `superseded` on the same test when a red team follows; a
round somebody took runs to its end. After `[board] max_rounds`
rounds (5 in the example) the next fix round is created as `state:blocked`, listing the last
review's findings, and the review's issue says so: a human moves the fix to `state:available` to
run the next round (the round counter keeps counting, and every later round parks the same way), or
closes it to stop. `board sync` creates that blocked fix for a review parked before this rule (the
last review of its roadmap, asking for changes, with the parking comment, and no later fix). A fix may mark a finding `not actionable in this
package` with its reason (it asks another roadmap for something, or for a decision outside the
package); when the next review's blocking findings only re-raise such findings (`Re-raised: <id>`
in the finding, or the same title), the intake creates the next fix round as `state:blocked` with
the findings named on the review's issue: a human decides them, then moves the fix to
`state:available` to run it, or closes it. A design's declared supplier gaps (`gap:<slug>` with a
named supplier and a one-sentence `needs`) are contracts, not findings. The package stage (the
package, its fixes, a red-team fix on its board pull request) may add gaps to the top-level `gaps`
list of `design/plan.json` and nothing else in it (every gate refuses another change, but for the
`gap:<slug>` prerequisites that named an entry removed from the list), stating each
under the README's "Exact supplier contracts" as `What <Supplier> must provide (gap:<slug>): ...`;
the intake announces such gaps on the supplier's job when the package is accepted. A review may accept
conditional on them (`conditional_gaps` in the verdict, or a `Conditional on the announced gaps:`
line in a comment review). A design-stage roadmap is checked as a merge-order candidate
(`gate --candidate <folder> --only <Name>` places it after its last supplier), since it enters the
merge order only when its design is accepted (an imported package or accepted design when it is
imported). The dependency check takes a roadmap the README names as its consumer (listed under
`## Downstream consumers` or a heading nested there, "X consumes ...", "consumed by X") as a supplier
only where an explicit supplier statement names it (a `*Needs:*` clause, a `### From X` heading, a
supplier table row or contract bullet, a `### Dependencies` sentence), never from a prose line that
also says "supplier".

### Supplier gaps or supplier additions (`[roadmap] supplier_gaps`)

`[roadmap] supplier_gaps` says what a roadmap does with a statement its supplier, another roadmap of
the repository, does not state. Under `"contract"` (the default) it declares a supplier gap, as the
paragraph above describes; the briefs read no variant section, no mode stamp is written (a job that
carries one from a time under `"add"` passes it on to the jobs it releases, and every lane ignores it),
and none of the checks below runs (`gaps` is then no check's label that a posted review must avoid). Under
`"add"` a roadmap leaves no gap. The same pull request adds the statement to the supplier as a
**supplier addition**, or states it in the roadmap itself when it is special to it (or when its
supplier is a completed roadmap or one still in a pull request, with a sentence saying where it
belongs), and cites the new section `<Supplier> §<id>` like any other.

- **How a README is read** (`additions.outline`). Its layers are its headings of level 2 or 3 that
  open with `Layer`, `Lane`, `Part`, `Stage` or `Milestone` and an identifier (outside a section such
  as `## Worked examples`), else its level-2 headings that open with a short label (`B4.`, `C5a:`,
  `M0.3:`, `1.`); a README with neither is one layer, its top level. A bold label opens a block (a
  line of a paragraph that opens with bold text is none) or a list item. An id is the first token of a
  heading or a bold label: letters, digits and `. : / - –`, ending in a digit with at most one letter,
  lower or upper case, after it, and a prime (`1.3`, `A1.3a`, `10D`, `E5:abstract.6`, `AS-B11`,
  `R07.3.20`, `7.T.10`, `§7.27`). An id is taken when a heading or a label opens with it, or with a
  range of one numbering that covers it (`3.1–3.4`); a mention elsewhere (`Theorem 3.7` in a label's
  text, a locator in a reference entry) takes nothing, and neither does a label inside an apparatus
  section (an LMFDB label `**1.3**` in `## Worked examples`). A layer's units, in the order they stand,
  are its headings that carry an id and hold no other such heading; its bold labels that carry an id
  (a label in a list item too), outside a section such as `### Examples` or `### References`, and
  outside those headings unless the label goes on with the heading's numbering (`**5.7**` inside `###
  5.5` is a unit of its own, `**5.5.1**` is part of 5.5); when it has neither, its outermost headings,
  titled only; when it has none of these either, its labels at the left margin whose title names a
  statement of its own (not `**Checks.**` or `**Proof.**`), titled only. A heading that carries an id
  and holds such headings is a group of the layer (`### AL.0.3` holding `#### AL.0.3.1`, ...), and its
  units are those inside it. In a layer with no such group whose units are headings of one level with
  ids `X.g.n` of one `X` (`### F.0.1`, `### F.0.2`, then `### F.1.1`, ...), each run of units that share
  `X.g` is a group too (a flat group), when there are two runs or more. A heading of the apparatus
  (`### Examples (…)`, `### Examples and Checks`, `## Ownership boundaries`, and one numbered by a run
  inside its last unit, `#### F.1 Examples` inside `### F.1.10`) is never a unit, and a rule (`---`)
  ends the unit before it.
- **What an addition is** (`additions.supplier_addition`): the change to `TauCetiRoadmap/<Supplier>/`
  is purely additive, checked mechanically by these rules and no others.
  - **Old lines.** The README, read without its section tags, keeps every old line, in order, and gains
    no blank line of its own between old lines. An old line changes only by growing at its end (the old
    line an exact prefix of the new one), and only inside one of the supplier's own lists (below);
    neighbouring old lines may each grow, with new lines between them. An old heading never grows, in a
    list or out of one ("an old heading stays as it is"). When the alignment of the lines matches an old
    line with the growth of another (an old line that is the exact start of the next, each growing),
    the lines are read again in order, each old line kept equal or grown, and the change is an addition
    all the same. A section tag added is no change; a tag of the
    old README removed, or moved to another line, is one, and a tag occurs once: an old tag copied onto
    a new unit is refused. A final newline gone, or come, is no change on its own.
  - **Every old line read as it was** (`additions._reading_problems`). Each line is read as
    CommonMark reads it inside the list items it stands in (`additions._reading`, with markdown-it's
    tables and its reading of a lone `</pre>`; it agrees with markdown-it on every non-blank line of
    every README on main). An old line that is outside code and raw HTML in the old README is outside
    them in the new one, and an old line inside stays inside (`additions._hidden`: a code fence, a line
    of three backticks with no backtick after them or of three tildes, to its closing fence, which
    stands at most three columns past the margin or past the text of the list item it is in, so a
    "closer" four columns in or after a tab closes nothing; an indented code block, four columns past
    the list item it stands in and after no paragraph line; CommonMark's seven kinds of raw HTML block,
    `additions.HTML_BLOCKS`, a lone closing tag of the raw kinds, `</pre>`, among them as markdown-it
    reads it; a block opened inside a list item ends where the item does; the rest of a list marker's
    line is the first line of its item, so a fence or a tag there opens inside the item). So an added
    lone fence, tilde fence, `<pre>`, `<script>`, `<?` or `</pre>` that runs over old text is refused,
    "an added line turns old text into code" (or "into a raw HTML block"), and so is an added fence
    that closes an old one early or a margin paragraph that makes an old indented code block a
    paragraph ("takes old text out of code"); one that no old line follows changes nothing and is
    accepted. Every old line is what it was, at the depth of list items it was: a line of a paragraph,
    a list item's first line, a thematic break, a table row, a heading's text or underline ("an added
    line changes how old line N reads: it was …, and is now …"): an underline (`===`, `---`) indented
    under an old list item's line makes it a heading; a plain line directly above an old `---` makes
    that a heading's underline, and above an old item numbered 2 makes it a line of a paragraph (a list
    item interrupts a paragraph only when it is numbered 1); a block quote line directly above an old
    table makes its rows lazy lines of the quote. Every old heading and bold label is read
    again as it stands, and no old line becomes one (an added line that runs into an old label, "is no
    longer a heading or a label of its own"). An added line of `=` or `-` signs directly under an old
    non-blank line at the margin is refused too, where CommonMark would read a thematic break after a
    list item. An added `<details>` (or `<dialog>`), whose content a reader does not see until he opens
    it, is closed in the lines added with it, or in the same growth of an old line, wherever it stands;
    one named in a code span or escaped (`` `<details>` ``, `\<details>`) is text. Each refusal names
    the added line and the first old line whose reading it changes. An added line that opens with a
    code span of three backticks closed on the same line (`` ```x``` ``) is no fence. The text inside a
    fence or an HTML block that the added text closes is not read.
  - **New units.** Every other added line lies inside a new unit or inside one of those lists. A new
    unit stands right after the last unit of an existing layer (after its opening text when it has
    none), or of a group of one, before what closes it (`### Examples`, `### Dependencies`, the next
    group, the next layer), and ends where the old text resumes. It has the form of the last unit there
    by position (the heading level, a bold label, a bold label in a list item, the `§` before the id),
    and a deeper heading only at a level the supplier's units hold one. Where the layer's last units are
    those of a group (`### D7.7` holding `#### D7.7.1` … `#### D7.7.6`), the next unit of the group
    (`#### D7.7.7`) and the next unit of the layer at the group's level (`### D7.8`) end it, each alone or
    both in one change, the group's first. Its id continues the numbering of the last unit there in the
    supplier's style (`additions.candidates`): the next id in sequence, which is the last unit's id with
    its last number (or its capital letter: `10C`, `10D`) raised to the first value no heading or label
    opens with, prefix, separators and zero padding kept (numbering that runs on into the next layer is
    skipped over); or a later id when every id it skips is mentioned in the README before the change. An
    id is mentioned when it stands outside code fences as a token of its own, not inside a longer id or
    number (after a section sign or a word, in a table, in a sentence such as "the section numbers 2.30
    and 2.52 are not used", as a bare decimal; `4.16` is not mentioned by `(2.4.16)` or by `14.16`), when
    it lies inside a range after a section sign (`2.9` in `§§2.8–2.10`), and when the worker skips it
    (below). Nothing the change adds makes an id mentioned, and an id that is itself mentioned is no
    reason to refuse it. A lettered id (`2.11a`) is accepted only when the plain id after the last unit is
    taken, and otherwise refused with the id to take named. In a layer with no unit, when the README
    numbers the units of each other layer by that layer's identifier (`2.1`, `2.2` in `Layer 2`), the new
    unit takes the first id of that numbering (`3.1` in `Layer 3`), or none. In a layer whose units carry
    no id, the new unit carries none and has a title no heading or label of the README has. It has a
    title, a statement (the rest of a label line counts) and a needs line: `*Needs:*`, or the labelled
    line the layer's own units write for what they rest on (`*Prerequisites:*`, `*Source and
    prerequisites.*`, `*Rests on:*`), compared without case, a plural `s` or the closing punctuation
    (`*Sources and prerequisites.*` is that line). No other labelled line is demanded: a record line
    (`*In Tau Ceti:*`, `*Tau Ceti:*`, `*Lean:*`, `*Origin:*`, `*Method of the formal proof:*`) never is,
    and the sources are the review's matter (a new unit cites a source only with a locator the
    consumer's or the supplier's README already gives; one without a source line derives its statement
    from the sections in its needs line).
  - **The worker's id** (`additions.next_ids`, `additions.apply_addition`, the renumbering at the port):
    the next id in sequence that is not taken, past only the ids the README on main names in a sentence
    saying numbers are not used (a word of "number", "numbering", "id", "identifier", or their plural,
    with "not used", "unused", "not assigned", "skipped" or "reserved"; a sentence ends at its full
    stop, at a blank line and at the end of its list item, and "Neighbouring roadmaps, not used here"
    is none) or cites after a bare section
    sign, one that no roadmap's name or source's key precedes (`see §2.9`, `(§2.9)`, `§§2.8–2.10` with
    its inner ids; not `Gears §2.9`, `[Quill], §2.9` or `p. 3, §2.9`; a capitalised word other than a
    common one such as See, In, By or Cf. counts as a name, and so does a word with a digit), which
    would read as a citation of the new unit (`additions.referenced_ids`). A sign cites another roadmap
    or a source, and is not bare, also when it stands under a heading of the list of suppliers that names
    a roadmap (`### From TauCetiRoadmap.Gears`, `### From Gears`, `### GearTrains`), in the text of a link
    out of the folder (`[§2.9](../Gears/README.md)`, `[§2.9](/Gears/README.md)`), or after a roadmap's
    name, a source's key or a link out of the folder earlier in its sentence, list item or paragraph
    (`GearTrains Layer 2 (§2.4 a cog, §2.9 a train)`, `GearTrains gives a cog, and its §2.9 a train`); a
    roadmap's name there is a capitalised compound word (`GearTrains`, `XYZSprings`,
    `TauCetiRoadmap.Gears`) and a source's key one in brackets (`[Quill]`, or a link to an anchor of the
    page, `[Quill](#quill)`) or of letters and a year (`Quill94`). Nor is a sign bare after an author
    earlier in its sentence (`additions._sourced`: a name, `Quill` or `Quill–Pen`, that does not open the
    sentence and goes on as a citation does, with a comma, a year or "et al.": `(Quill, the cog lemma;
    and §2.9)`, `Quill (<year>) shows in §2.9`; a name followed by a word, `Penlow transforms (§2.9)`
    or `Nibson inputs`, is none), after a key in lower case right after a bracket (`(quill, §2.9`), or
    before a page locator (`§2.9, p. 45`, `§2.9 (pp. 4–5)`, `§2.9, pp.4–5`: a locator with no space
    ends the list of ids, and is no id of it); a sentence ends there at `.`, `!`, `?` or
    `:` before a capital. A locator noun (`Lemma 2.32`) and a bare decimal (`1.5 times`) are no reason
    to skip, and an empty layer takes its first id unless one of those says otherwise. The checker
    counts every id after any section sign (`§6.8's` too), and every id the worker skips, as mentioned,
    so every id the worker gives is one it accepts; a unit that carries an id the checker accepts there
    keeps it.
  - **The supplier's own lists** (`additions._list_blocks`): the sections under the headings the
    READMEs on main write over a list of their own, with their subsections whatever their headings; the
    paragraph a `**Dependencies:**` label opens (up to a blank line or a heading, the label's own line
    one of its lines, and a paragraph or list item added after it one of its own lines unless it opens
    with a bold label that starts a unit, below); and the block of entries a label
    of `additions.LIST_LABELS` opens, where the census of main found a list under it: `**Owned
    elsewhere and consumed here.**` and `**Owned elsewhere.**` over what the roadmap
    takes from others, `**Owned elsewhere and applying this roadmap.**` over the roadmaps that use
    it, `**Dependency order.**` over its Dependencies. Such a block runs from the label's line, one
    of its lines, to the first blank line after which a heading or another bold label opens a block (or
    the end of the README), or to a heading; no heading goes in it. Inside a layer, a paragraph or list
    item added after a `**Dependencies:**` paragraph that opens with a bold label the new text reads as
    the start of a unit (in a layer with no unit, any bold label with a title of its own, `**Zeta.**` or
    `- **Zeta** …`; elsewhere, one that carries an id, `**3.2 Ratchets.**`) is no line of the list: it
    and the lines after it are judged as a new unit, accepted only as an honest unit at the end of the
    layer, and otherwise refused as one, most often with "the added unit Zeta runs into line N of the
    supplier (`…`): a new unit ends where the old text resumes, at a heading, the next unit or the end of
    the layer" or "the added unit Zeta stands in the middle of `Layer 1: …` (inside its opening text): an
    addition goes at the end of the layer, right after its last unit" ("(before …)" in a layer with
    units). A plain paragraph or list item there, and one that opens with a bold label that starts no
    unit (`**Checks.**`, `**Dependencies of …:**`), stay lines of the list. The headings come from a
    census of every heading outside the layers on main (of level 2, and those directly under a level-2
    section that is no layer), each read by what its section holds; the code holds the result as
    explicit vocabularies (`additions.LIST_HEADS`, `additions.LIST_TAILS`): a head of one kind, with
    nothing after it or one of the tails main writes after a head of that kind, and a number before it
    (`## 3. Exact supplier contracts`), or an id before a heading of Dependencies (`#### F.1
    Dependencies`).
    - *Suppliers* (what the roadmap takes from others, roadmaps or the library): `Exact supplier
      contracts`, `Results taken from other roadmaps`, `What the library already provides`, `What
      Mathlib already has (consume)`, `What Mathlib supplies`, `What Tau Ceti supplies`, `Already in
      Mathlib or Tau Ceti`, `Prerequisites`, `Consumed, not redefined`, `Imported interfaces`, `From
      other roadmaps`, `Cross-roadmap dependencies`, `Shared objects and their owners`, `Owned
      elsewhere`, `Not owned here` (a list of what the roadmap takes from others),
      `Library boundary`, `Supplier abbreviations` and the other heads of the list; tail "and
      boundaries".
    - *Consumers* (which roadmaps use this one): `Downstream consumers`, `Consumers`, `Downstream reuse
      contracts`, `Continuations in other roadmaps`, `Neighbouring roadmaps on main`, `Supplied to other
      roadmaps`, `The exported interface` and the others; tails "and boundaries", "and comparison
      boundaries".
    - *References*: `References`, `Bibliography`, `Mathematical sources`, `Sources`, `Design
      references`; tails "and numbering", "and source versions", "and locators".
    - *Dependencies*: `Dependencies`, `Dependency order`, `Ordering`, `Build order`, `Internal
      dependencies`, `Milestone graph`, `How they depend on one another` and the others; tails "and
      order", "and parallelism", "and completion", "and references", "and acceptance examples", "and
      claim size", "— the dependency graph".

    Any other heading opens no list, whatever its words: a section the census found holding scope,
    ownership or boundaries (`## Scope and ownership`, `## Coordination`, `## Boundaries`),
    conventions, how to read, notes or corrections on the sources, limits (`## Source and interface
    limits`, `## Sources and proof requirements`), worked examples or provenance, and a head with
    another tail (`## References and notes`). Inside a list, a subsection the census found holding no
    list (this roadmap's own targets, `### Foundations owned here`, `### Headline acceptance
    signatures`; hypotheses it carries, `### Inputs taken as hypotheses`; notes and corrections on its
    sources, `### Notes on the sources`: `additions.CLOSED_SUBSECTIONS`) is closed, as a subsection of
    contracts or gaps is (below), and so is a subsection that holds a unit of the roadmap, whatever its
    title (`additions._holds_unit`): its own heading opening with an id of the roadmap's numbering (`###
    8.1 …` under `## Downstream consumers`, the shape of the ids of its units, not after `§`), or, in
    its own text (up to its first subsection), a line opening with the needs label, a `**Checks.**`
    label or a label opening with such an id. A subsection whose heading opens with a roadmap's name
    or `From <Name>` (`### From TauCetiRoadmap.Gears`, `### GearTrains: pawls`) holds that roadmap's
    contracts, whose needs lines, Checks and ids are the list's own form there, so only a numbered
    heading of its own closes it; a heading of the lists' vocabulary (`### From other roadmaps`) is a
    list. This closes subsections the titles do not: subsections of
    contracts with Checks under a title that names no roadmap (`### Supplier: …`, `#### Interfaces
    consumed in §…`), statements under `## Downstream consumers` (`### 8.1 …`), and a numbered statement
    inside a supplier subsection (`#### 1.1 …`). The refusal under a closed subsection names it and says
    where the entry goes instead: before it, at the end of the list's lines above it, or in a new
    subsection after its section, at a level from the closed subsection's own up to that of the list's
    highest subsections, below the list's own heading and never at its level; it names those levels (a
    `###` heading after a closed `###` under a `##` list; a `###` or `####` heading after a closed `####`
    under a `###` subsection of a `##` list).

    A few sections are read as lists and hold prose or statements beside the list; their added lines
    and growths are accepted, and only the review reads them (it is given every one, below): the
    README's only list under a heading that also names its scope or design (`## Prerequisites`, `##
    Scope, carriers and suppliers`, `## Carriers, conventions and suppliers`, `## Native floor and
    design direction`, `## Dependency order and acceptance examples`, `## Dependencies and single
    ownership`, `## Design evidence and existing interfaces`, `### Imported interfaces`, `### Imported
    log …`, `### The canonical carrier`, `### The exported interface`, `### Supplied to later
    roadmaps`, `## Downstream consumers and boundaries`, `### Existing distribution and Frobenius
    implementation`, `### Existing interfaces`); a subsection of contracts
    whose entries are closed but whose last paragraph is prose (`### Supplier reductive-git`); a
    subsection of comparisons in prose (`#### Comparisons constructed in this roadmap`); the opening
    paragraph of a subsection whose own subsections are closed (`### Expanded supplier contracts`); and
    the block a label of `additions.LIST_LABELS` opens where it holds prose: owners named in paragraphs
    instead of entries, or paragraphs after its last entry, up to the block's end.
    Inside a list, any line may be added anywhere: a paragraph, a list
    item, a table row, a line under an old one, a heading below the list's own heading and not above the
    list's own highest subsections; and an old line other than a heading may grow at its end. Nothing
    about an entry is checked: its form, the roadmap it names, whether a new unit needs or cites it,
    where it stands. A heading at the list's own level or above, a new `##` section, is no line of the
    list. Added lines that run on from a list into a heading it does not hold, or into a label after the
    block a label opens, are judged in two parts: the lines up to it as lines of the list, and the lines
    from it on as a new unit when they open one (a sentence under the last line of `#### F.1
    Dependencies`, then the group's new unit `### F.1.11`), each accepted or refused by its own rule.
    When the lines from a heading on open no unit, the heading is refused ("`<heading>` added after the
    lines of a list of the supplier (…); this line is neither"); a label that opens no unit ends
    nothing, and the lines stay lines of the list, handed to the review with the rest. What the
    lines say is the review's to read (below), and the check hands them to it:
    `Addition.lines` holds each line it added to a list, each old line it grew there (whole, with the
    number of characters it appends), and each contents line, with its line number and the list it
    stands in.
  - **A contents line:** one list item per new unit in a contents section that comes before the first
    layer.
  - **Never**, in any text the change adds (a new unit, a line of a list, an old line's growth; a line of
    a code fence is not read): a gap, `gap:<slug>` in any letter case and with or without a space after
    the colon, or the words "must provide", "to be provided" (with "by" after it or not), "is requested
    from", "requested of", in any letter case (`additions.ADDED_GAP_WORDS`), read with the line ends of
    the added text as spaces (`must` ending an added line and `provide` opening the next), with the
    old text of a line before its growth (an old line ending `Gears must` that grows by `provide a
    pawl`), and with the old line right above an added line that opens no entry of its own (old `Gears
    must`, added `provide a pawl` under it), block quote markers and emphasis read as spaces (`must`
    over `> provide`, `**provide**` or `_provide_`); a blank line, a list item, a table row or a heading
    opens new text, so `must`, a blank line, `provide`, or `must` and a list item opening `provide`, is
    no wording; an HTML comment (`<!--`, anywhere in a line; a
    section tag's anchor is none); text that extends an old entry that states a contract, one that holds
    "must provide" in any letter case (`additions.CONTRACT_WORDS`): its line growing, or a line going on
    directly under it. A list item, a table row, a heading or a paragraph after a blank line is an entry
    of its own and no extension; an old line that names a `gap:<slug>` among other needs (a layer's
    Dependencies paragraph, a needs list) states no contract and grows at its end like any line of a
    list, its growth holding no gap. Under a heading inside the list of suppliers that states a contract
    or lists gaps, one holding "must provide", "gap", "gaps" or "to be provided" in any letter case
    (`additions.CONTRACT_HEADING_WORDS`, whatever stands before or after the words: `### What Gears must
    provide`, `### 2. Supplier gaps and open questions`), nothing is added: no line grows, and no line,
    paragraph, list item, table row or deeper heading goes in ("the contracts of … are not extended"); a
    subsection after it, at a level from its own up to that of the list's highest subsections (below the
    list's own heading), is one of its own. A list of suppliers whose own heading
    holds those words (`## Exact supplier contracts and gaps`) is closed as a whole.

  An old line that grows anywhere else (a statement, a proof, a check) is a changed line. Every
  refusal of a line names the rule: in a supplier's README a change may add units at the ends of layers
  and lines inside its own lists or its contents; the line is neither.

  **What the check does not read, and who reads it.** The check reads where an added line stands and
  that the old text stands; of what an added list line or an old line's growth says it reads only a
  gap's wording and an HTML comment. It does not read whether a list line is true, what it names, or
  whether it carries a statement, a proof, an instruction, or a correction or change of what an old
  entry or an old section says; nor a gap in other words (`### What Cogs shall deliver`, `### Open
  obligations of Gears`, ``must `provide` ``, `gap : x`, a zero-width character inside a wording); nor
  text a reader of the rendered page does not see: a link's title, an image's text, a link reference
  definition, a `[//]: #` comment, a hidden span, a details block, a processing instruction or another
  raw HTML block that closes, a zero-width or bidirectional character, an anchor that is no section
  tag; nor the text inside a code fence. All of that is the reviewing model's to read, under the
  general rule on untrusted text (`prompts/sections/untrusted.md`): the review brief of a supplier's
  folder says that the worker checked only that the old text stands and that the added sections are
  placed and numbered by the rule, that it read none of the added list lines, and that a statement, a
  proof, an instruction, a correction of or a change to an old entry or section in a list line is a
  finding; and it quotes those lines with their line numbers (`lanes/prreview.ADDITION`,
  `addition_lines`), or says in one sentence that there are none. The add-mode section on supplier
  additions says the same to every review.

  Its `Suggested.lean` keeps every old line and gains whole declarations at the end of the file or of
  a namespace or section body, and imports in the header; no `variable`, `include`, `open`,
  `namespace`, `section`, `end`, `axiom`, `set_option`, `attribute`, `macro`, `notation`, `notation3`,
  `syntax`, `elab`, `run_cmd`, `alias`, `unseal`, `deriving instance`, `irreducible_def`,
  `suppress_compilation`, `assert_not_exists`, `library_note`, `erase_aux_lemmas` or other command is
  added, at the margin or indented, whatever attributes or modifiers stand before it (`private axiom`,
  `@[simp] axiom`); `open ... in` inside a declaration is allowed. The gate's text checks of a
  `Suggested.lean` find nothing new in it (a hit is compared with the old file's by its text, the line
  numbers it names aside). No other file of the folder changes. An addition is made only to a roadmap
  on main under the active directory.
- **The gate.** A substance count `gaps` fails for every `gap:<slug>`, every `What <Supplier> must
  provide` line and every list item of a gap subsection under `## Exact supplier contracts` that the
  README on the merge base did not have, code fences aside. An entry with no slug is the base's entry
  under the same supplier whose words it matches best, when they match by half at least
  (`additions.GAP_SIMILAR`): rewording or re-wrapping it adds no gap, putting another entry in its
  place adds one. A folder the change moves is compared with its README where it was; a new roadmap
  fails for each gap it names. The gaps already there are a note, `N supplier gaps inherited from
  main: ...`, never counted. A change to another roadmap's folder that is an addition is no
  `outside-folder` hit and is listed in the result's `additions`, a change of its README alone in
  section tags added is no hit either (a tag removed or moved, or another file changed beside it, is
  one: `additions.tags_only_change`), and a change that is neither stays a hit, naming the line changed
  or removed. The targeted build then builds the supplier's module and its
  importers too. In the gate of a folder's review the other folders of its pull request are its
  own and allowed, except on a pull request the worker's port opened (the reviews, below).
  `tauceti-roadmap gate --supplier-gaps contract|add` checks in a mode other than the configuration's;
  the gate commands the lanes give their agents carry the mode of the pull request or package.
- **The package** keeps each addition as its unit: `packages/<Name>/additions/<slug>.md` (the unit
  exactly as it goes into the supplier's README) and `additions/<slug>.lean` (its declarations, import
  lines first), with one record each in `packages/<Name>/additions.json`,
  `{"additions": [{"slug", "supplier", "layer", "group", "id", "title"}]}` (`{"additions": []}` when it
  adds nothing; `group` only in a layer of groups, a flat group's being its `X.g`, `F.0`). Every `gaps`
  entry of the accepted plan has a record (a section of the roadmap itself names the roadmap as its
  supplier and has no unit file). The briefs ask that the plan gain no entry at this stage and name
  one change to it: an entry whose statement turned out to be stated already is removed, with the
  `gap:<slug>` prerequisites that name it, the roadmap cites what states it and the report says so
  (the check's line for an entry with no record names this way out; the plan's own gate at this
  stage admits any change within `gaps`).
  `additions.apply_addition` puts a unit right after the last unit of
  its layer in the supplier's README as it stands, or, in a layer of groups, of the group the record's
  `group` names (its heading's text or its id; when it names none, the group whose numbering the unit's
  id goes on with; a heading at the level of a group whose units end the layer, `### D7.8`, ends the
  layer), under the id the unit carries when the checker accepts it there on main, else under the
  worker's id there (above), and its declarations at the end of the supplier's `Suggested.lean`; a unit never
  moves to another group. It finds the layer by the
  heading's text, else, when main has reworded the heading, by its identifier (`Layer 3`, `B4.`); it
  refuses a unit of another form than the last unit there, one without an id where the units carry
  ids, and a text that once inserted is not read as a unit of that layer. Records are matched by slug
  and title, never by id (a label that carries its id alone in bold, `**11.3** Title. ...`, is named by
  the phrase after it). The package's check applies every unit to the supplier on main and refuses a
  gap in the README, a planned gap without a record, a layer or group main does not have, a unit that
  does not apply, a unit whose id the end of its layer (or group) on main does not accept (the next id
  there, or one past ids the supplier mentions; an id the supplier has already is named as such), a
  change that is not a supplier addition, a record whose title is not its unit's, a citation missing
  from the README, and a unit file no record names; it elaborates each supplier
  `Suggested.lean` the additions change. The package stage (the package, its fixes, a red-team fix on
  its board pull request) may write those files. The design keeps its plan schema: its `gaps` entries
  are planned additions, each general, belonging to its supplier, its `section` naming the layer it
  goes in. The review of a design is told to read them as such: that a planned unit is not written,
  and so is not in the supplier yet, is no finding at that stage, while an entry that is not
  general, belongs elsewhere or is already stated is one.
- **The port** applies the units to the supplier folders of its worktree before its agent runs, and
  commits them. When main has since taken an id, the unit takes the next free one, and after the
  agent's commit the port makes the roadmap's citations follow, once (a later pass of the repair loop
  reads them rewritten); then it checks each record there by title. When the additions do not apply
  to main as it stands (a layer main has removed or renumbered, a unit that is no addition there), the
  port stops before its agent and the job is set to `state:blocked`, with the reasons in a comment: no lane
  changes an accepted package, so an operator corrects the package on the board's main (the record's
  `layer` or `group` in `additions.json`, or the unit under `additions/`) and makes the job available
  again.
- **Fixes and repairs** write the addition (or state the statement in the roadmap) for a finding about
  a gap (the repair of a design adds or corrects the plan's entry and writes no unit; its refusal says
  so). A fix report that marks such a finding `not actionable` is refused when the finding, in the
  review, speaks of a gap (`gap:<slug>`, "supplier gap", "to be provided", `What <Supplier> must
  provide`, or `<Roadmap> must provide` for a roadmap on main) and names a roadmap on main other than
  the roadmap repaired; "the README must provide its scope" speaks of none. What a repair writes in a
  supplier's folder is checked as an addition where the change is read: the package fix and a red-team
  fix on the board pull request check the package's records and units (`additions.package_problems`);
  the port, a gate round and a red-team fix on a roadmap pull request run the gate, in which every
  other folder on main is an addition or an `outside-folder` hit; the repair of a pull-request review
  runs its gate as the review does (below).
- **Reviews.** A supplier addition is part of the work under review and is reviewed like the rest; a
  gap the change introduces is a P2 finding; one inherited from main is one remark, not blocking.
  Every supplier citation of a section the round reviews is checked in a table headed
  `| section | cites | found | states what is used? | note |`, one row per citation, which the review,
  pull-request review and red-team lanes (and the board, for a comment review of a package) require
  when such a section cites another roadmap in its `*Needs:*` clause (with the clause's continuation
  lines; `Name §1.2`, `Name (§1.2`, `Name — §1.2`, `Name Layer 2 …`). Only roadmaps count: those on
  the content repository's main and, in the lanes, those of the open roadmap pull requests (the board
  reads main's tree, kept for an hour, and leaves a comment review that would owe the table to its next
  scan when it cannot read that tree); a source's label such as `Stacks` owes no row. A row is matched
  to a citation by the section's id and the roadmap's name, bare or with the folders it sits under
  (`Folder/Name`); a section identified by its title, or a README read whole, is matched by the
  roadmap's name only. An incremental re-review owes the rows for what
  changed since the head the previous review read, a round on a pull request's text alone owes none.
  A citation of a missing section is P1, one of a section that does not state what is used P2, a
  dependency named only in prose P2. The sources of a new unit are checked by the review: a source
  cited with a locator neither README gives is a finding, and so is a unit without a source line whose
  statement does not follow from the sections in its needs line. The lines an addition adds to the
  supplier's own lists, which the worker's check does not read (above), are the review's: they are
  true, they name only what a new unit needs or cites or which roadmap uses it, and they carry no
  statement, proof or instruction; a correction of or a change to what an old entry or an old section
  says is a finding. A pull-request review of a supplier's folder whose change is an addition reviews,
  as a review of the change, the added sections and every added list line, which its brief quotes
  (`lanes/prreview.addition_lines`) in a fence, one row per line opening with its line number: a grown
  line whole, with the number of characters added at its end; at most 2,000 characters of a line (a
  grown line's last ones), with the number left out; every line separator other than the line end (a
  carriage return, a vertical tab, a form feed, U+0085, U+2028, U+2029 and the like) as its escape,
  `\u2028`, so that a row is one line whatever reads it; above 300 rows, the rows shared over the lists
  (each list an equal share, a list that needs fewer handing the rest on), and a note naming each list
  and the lines of it left to the change set. On a
  pull request the worker's port opened (its marker, its label and a listed author, below), the gate of
  each folder's review, and of the review's repair, holds the pull request's other folders that are on
  main to the additive rule, read since the merge base with the pull request's base, for the roadmap
  the port marker names: a repair that changes an old line of a supplier is refused there, as the gate
  rounds refuse it. No acceptance is conditional on gaps: `conditional_gaps` in a verdict is refused,
  the `Conditional on the announced gaps:` line is not written, and a comment review carrying one is
  not counted. A posted review that names the `gaps` check by its label is refused as for any other
  check's label.
- **The intake** announces a design's planned additions on the supplier's job, worded `` `<Name>` will
  add to this roadmap: ... ``.
- **Overlaps.** A new id that two open pull requests, a pull request and a board package, or two board
  packages add to the same roadmap with different texts is listed in the overlap report (`roadmaps
  overlaps`, and the brief's `scratch/overlaps.md`) with "the second to merge renumbers its addition and
  its citations"; nothing resolves it, and the same unit added twice (a stacked pull request) is none.
  Citations are read in every form above, and in `Family/Name §1.2`, `[Name] §1.2`, `Name **§1.2**`,
  `Name CL2, §1.2`, a table's `| Name | §1.2 |`, and with no section sign for an id that opens with a
  letter (`Name AL.0.3.8`, `Name SR.0–SR.4`), so a renumbering rewrites them all.

**Switching to `"add"`.** No record needs a hand migration. What was made under `"contract"` stays
under it, by a mode stamp (`"supplier_gaps": "add"`) that everything made under `"add"` carries and
that `"contract"` never writes; under `"contract"` every stamp is ignored.

- **Every worker first runs a build that has the rules above.** A worker on an older build reads the
  key as well, but under `"add"` it holds suppliers to older rules. A build from before the supplier's
  lists were read refuses every line added to a list, briefs its reviews that an addition changes
  nothing else in the folder, with no list lines, refuses a lone code fence before old text and
  accepts an unclosed `<pre>` in a new unit. A build that reads the lists under the headings it names
  but not under those of the census (`tauceti-roadmap --version` prints `tauceti-roadmap 0.1.0`, a
  version with no build) refuses a line added to a list under a heading it does not read (`## Results
  taken from other roadmaps`, `## What the library already provides`, `## Ordering`, `### Consumed,
  not redefined` and the others above); reads `## Source and interface limits` and `## Sources and
  proof requirements` as lists of references; accepts a lone fence, an unclosed `<pre>`, `<script>` or
  `<?` wherever no old heading or bold label follows it, an unclosed `<details>` anywhere, a line of
  `=` or `-` signs under an old paragraph line, a fence or `<pre>` on a list marker's line in front of
  an old item's continuation, a line of `=` or `-` signs indented under an old list item, a lone
  `</pre>`, and a plain line that makes an old `---` an underline or an old item numbered 2 a line of a
  paragraph; refuses a line added under `### Not owned here` or after `**Owned elsewhere.**` and the
  other labels above; takes a line in a subsection that holds a statement (`### 8.1 …` under `##
  Downstream consumers`); and quotes to its reviews only what a grown line appends, every line whole
  whatever its length and separators, and the 300 lines with the lowest numbers. So the switch is made
  only when every worker of every operator runs this build or a later
  one. To check: install the tool on every host and run `tauceti-roadmap --version`, which prints the
  installed build, `tauceti-roadmap <version>+<hash>`; each worker logs the build it runs when it
  starts, in the line `worker <id> as @<operator>, …, build <version>+<hash>` at the head of a run in
  `workers/<id>/rounds.log`, and a worker whose installed build changed exits at its next round
  boundary (`installed build changed (old → new); exiting for restart`) and starts on the new one.
  Switch when the last start line of every worker names the build `--version` printed on its host; a
  worker that has not restarted since names an older one.

- A review is held to the mode of the brief it was written from: a worker's comment by the stamp in
  its marker, a comment review without one by the stamp of the brief pinned on the pull request (a
  brief rewritten after the comment was posted counts as unstamped). A review counted under
  `"contract"` stays counted. A verdict file is judged by its stamp at the intake, and a pull-request
  review's kept gate record (`gate.json`) is used again only in the mode it was made in (another is set
  aside, and the gate runs again). So is the record a repair keeps at its repaired head until its push:
  an attempt that resumes the repair in the other mode runs the gate again there, and pushes nothing if
  it fails; once pushed, the record only words the reply.
- A package's mode is fixed when it is accepted. The acceptance is made in `"add"` when the
  configuration is `"add"` and every accepting review was written in it (its marker's or its pinned
  brief's stamp; a worker review submitted through a pull request, its verdict file's stamp). A review
  settled by its repair (`[board] settle_minor`) is accepted in the configuration's mode at the time
  the board reads the repair: a repair pushed under `"contract"` and read after the switch accepts the
  package in `"add"`. The verdict record the board keeps on the review job carries the stamp, and so do
  the jobs the acceptance releases (the red-team passes, their fixes, the port, and the red team that
  follows a port), each passing it to the next; `board resume` reads it from that record, else from
  the verdict file on the board's main. Those lanes read the mode from their job, never from the
  package's files, so a fix that deletes `additions.json` or writes a gap back changes nothing. A
  package accepted under `"contract"` (before the switch, or by a review written from a `"contract"`
  brief and counted after it) is red-teamed and ported under `"contract"`, and its gaps do not fail it.
  A package not accepted yet is held to `"add"` from the switch on: its next fix writes
  `additions.json` and repairs its gaps.
- The explorer import stamps the red-team passes it files for a package the explorer accepted with
  the configuration's mode at the time of the import (`explorer.plan_package`): imported under
  `"add"`, the package is red-teamed and ported under `"add"`, so its red-team fix writes
  `additions.json` and repairs its gaps. Passes imported under `"contract"` carry no stamp and run as
  `"contract"` to their end, the switch notwithstanding, as do their fixes and the port after them.
- A roadmap pull request is held to the mode its port fixed: its port marker carries the stamp under
  `"add"`, and a marker without one holds the pull request to `"contract"` only when the worker's port
  opened it, which is known by what the port alone does together: the marker, the label `[roadmap]
  pr_label`, and an author among the project's operators (`[board] operators`, else the running
  login) or the pool (`[roadmap] pool`). Every repair of the description keeps the marker verbatim.
  The pull-request review, the gate rounds and a red-team fix of the pull request all read it, and a
  red-team pass of the pull request whose job carries no stamp runs under the stamp its marker carries
  (a stamped job runs under `"add"` whatever the marker). Every
  other roadmap pull request the worker reviews, opened by a person before or after the switch, is
  held to `"add"` from the switch on: each gap its change adds since its merge base is a
  `gaps` hit, which an acceptance reports as a finding or calls a false positive. A pull request that
  is a chore (titled as one, or editing more than `[prreview] max_folders` roadmap folders without
  adding the README of each) is not reviewed in either mode, and nothing of this applies to it.
- A pull request made by hand over several roadmaps (it edits consumers, adds units to their
  suppliers, or both) is reviewed folder by folder when it is not a chore: one review for each roadmap
  folder whose README or Lean changes. A folder whose change is an addition is reviewed as a review of
  the change: its added sections and every line it adds to the supplier's lists, which its brief
  quotes; every other folder is reviewed in the ordinary way, its own
  `gaps` counted. In the gate of each folder's review the other folders of the pull request are its
  own, and allowed: they are not held to the additive rule there (that rule holds them only on a
  pull request the worker's port opened). Nothing about such a pull request is refused or held for
  its additions; a gate round on it, which allows no other folder, takes a folder on main whose change
  is an addition as no hit, and every other change outside its own folder as one.

Nothing closes the gaps already on main: a pull request that edits such a roadmap for another reason
is not blocked by them.

A roadmap on the content repository's main (a folder holding a README.md, at any depth, under the
active or the completed directory of `origin/<branch>`) is a supplier available to every pull
request: the dependency check never reads an edge to it as UPWARD, does not check it as a consumer
(`NOT IN ORDER`, UPWARD), and reports no cycle among such roadmaps alone. The merge order is the
order of the open pull requests, so one is never placed or moved there (a pull request that edits
it logs `<Name> is on main; the merge order does not list it`), and where the order lists one never
decides another roadmap's place or move. The lanes read them from their content checkout, which
every round syncs to main; `tauceti-roadmap gate <worktree> <Name>` from the worktree's own
`origin/<branch>` (or `--content <checkout>`), and the agents' `gate --depcheck` from the
`--content` checkout their brief names.

The merge order lists the board's roadmaps and the managed pull requests, so a roadmap that exists
only in another author's open pull request is invisible to it. The gate therefore also reads the
README of every roadmap at the head of every open roadmap pull request (the host's index and mirror
of `tauceti-roadmap roadmaps`, rebuilt first when older than ten minutes) and reports a
`CYCLE through open pull requests` line, counted under `depcheck`, when the citations of the roadmap
under check close a circle: a pull request waits for another when one of its READMEs cites a roadmap
that is not on main and that the other adds, the folders of one pull request merge together, and of
several pull requests carrying the same new roadmap the oldest adds it. The line names each citation
of the circle. The repair is on the side that is checked: the README withdraws its citation and
states the item itself (the special case stays where it is; an acyclic merge order comes before
citing the more general form). The agents' `gate --depcheck` prints the same line (`--pr N` names the
pull request that carries the roadmap). A host with no index yet makes no such check.

**The section check.** The content repository carries its own check of the needs its READMEs state
section by section, `.github/scripts/check_sections.py [--base REV] --roadmap NAME`, run from the
root of a content checkout. Every push gate (`tauceti-roadmap gate <worktree> <Name>`, and the
port, red-team fix, gate and PR-review lanes) runs the worktree's copy with `--base` the merge base
of the head with the branch it merges into (a repair, whose outside-folder diff is against the head
it repaired, is still checked against that branch), and the package gate (package, package fix,
red-team fix on the board) writes the package README over a throwaway shared clone of the round's
content checkout, commits it there, and checks it against that checkout's head. `CYCLE:`,
`UNRESOLVED:` and `HELD:` lines count under `section-needs`; so do `NO-NEEDS:` and `UNSECTIONED:`
lines when the roadmap's README is not at the base (a new roadmap), while for a roadmap on main they
are a note in the gate's result. A checkout without the script is not checked, and the gate's result
notes the skip. The PR-review lane's gates (the review's and its repairs') never run what the pull
request's head carries under `.github/scripts/`: the check runs in a throwaway shared clone of the
head whose scripts directory is replaced whole by the one on `origin/<project branch>`, so the head's
data is checked by main's script and modules (a head that changes them, or adds a module that would
shadow one, runs none of it). While main has no script, a PR review is not section-checked, whatever
the head carries; a main branch that cannot be read is a failure of the check. A run that crashes (a traceback, an exit code other than 0 or 1, an exit 1 with no
finding line) or outlives five minutes (its process group is killed) counts once under
`section-check`: the gate fails, as for `git`, and the rule tells the agent that nothing in the
roadmap is to change for it. A PR review does not start at such a head: the round ends `setup-failed`
before its agent runs (not counted against the job, the result not kept, so the next attempt runs the
gate again), and no verdict, comment or label is given until a run completes or the check is turned
off. The review's gate result kept in the job folder records whether its gate ran the section check;
while the check is required, a result kept with it off (or kept before that was recorded) is not
used, and the next attempt runs the whole gate again at that head. The same holds for the gate
result a repair keeps at its repaired head before its push: an attempt that resumes the repair runs
the gate again there, and pushes nothing if it fails. The briefs give the agents the same check as
`tauceti-roadmap gate --sections <README.md> --name <Name> --content <checkout> [--base REF]`, or
the sentence that it is unavailable in this checkout. `[gates] require_section_check = false` turns
it off in every gate, and the briefs then say that it is off instead of giving the command.

The script resolves a cited roadmap among the READMEs of the tree it runs in, where a roadmap that
only an open pull request adds is a name no roadmap has. With the dependency check on, every gate
(and the agents' `gate --sections`, from the host's index as it stands) knows each roadmap an open
pull request adds, at the head of the pull request the merge order records as adding it: the pool's
own pull request when one adds it (the port's, by its marker, draft or not, else one an operator or a
pool member opened that adds a roadmap of the merge order), never another author's folder of the same
name in its place; otherwise a ready one before a draft, then the lowest number, never one listed in
`dropped-external.txt`; and never the pull request of the roadmap checked (`overlaps.added_suppliers`,
`mergeorder.pool_adders`; the README is named in the host's mirror and read as a blob only when
needed). The check runs first as it always did. Only when it prints `<Name> …: no roadmap has that
name` for such a roadmap does it run again, with the READMEs of exactly those roadmaps written as
plain files into a throwaway clone (for a check that runs in place, a clone of the working tree as it
is, uncommitted changes included), never into a checkout; a roadmap the README does not cite, or
names only in passing, never enters the tree checked. A citation of such a roadmap is then checked
against the README that head proposes, section by section: a section the head does not have stays
`UNRESOLVED`, and so does a name that neither the tree nor an open pull request has; a cycle through
one of its sections is a `CYCLE`, and a cycle between whole pull requests is the dependency check's
line above. The gate's notes, which the review's agent reads, name each roadmap read this way with
its pull request and head, and each one left out with why, in fixed words that carry no output of
the script and no path. A roadmap is left out, and its citations stay `UNRESOLVED`, when its README
is over 4 MB (`sections.MAX_SUPPLIER_BYTES`: "its README is larger than the bound"), beyond the
first 32 cited (`sections.MAX_SUPPLIERS`: "over the bound on suppliers", each named), when its README
cannot be read, when the tree has a roadmap of that name in another case, and when the check does
not complete with it ("the checker stopped on its README", "the checker did not finish in time").
That path is bounded to three runs besides the first, so at most four runs of up to the check's
five minutes each (a run is repeated once, by the roadmap's path, when the script refuses the
roadmap's name as one that two roadmaps answer to): one with all the suppliers; then one without those the script's error names, or, when it
names none, one with each half of them, the half that completes alone being read. When the last run
fails too the first run stands. Such a supplier never fails the section check of the roadmap that
cites it. The dependency itself is the README's citation, from which the "Merge order" paragraph of
the port's pull request and the dependency labels are computed, as for any supplier not on main. On
a host with no index, or with the dependency check off, such a citation is `UNRESOLVED` as before.

**The fingerprint-change record.** The content repository fingerprints every unit of a roadmap (a
section, a layer, an item an id resolves to: a hash of the text that defines what it requires). A pull
request that changes the fingerprint of a unit main has adds one file of its own,
`goals/fingerprint-changes/NAME.toml`, classifying each change, by its key and its fingerprints before
and after, as `editorial` (what must be proved is unchanged: recorded completion carries forward) or
`strengthened` (the section requires more, or lost a result it rested on: it is open again). The goals
workflow's `sections` job runs `.github/scripts/check_fingerprint_changes.py --base HEAD^1` on GitHub's
merge commit and fails while a change is unclassified or a record file is wrong. The step is not
required for merging, but a change that lands unclassified cannot be classified later (record files are
history: one that has landed is never edited or removed), and the completion recorded for those
sections stops counting. `tauceti-roadmap fingerprints` runs the same check by hand:

```bash
tauceti-roadmap --conf $CONF fingerprints --pr 1201                           # each roadmap's changes and their state
tauceti-roadmap --conf $CONF fingerprints --prs 1201,1202 [--json]            # one line of counts a pull request
tauceti-roadmap --conf $CONF fingerprints --pr 1201 --template kinds.toml     # a kinds file to fill: one entry a change
tauceti-roadmap --conf $CONF fingerprints --pr 1201 --kinds kinds.toml        # the record it would write, and its diff
tauceti-roadmap --conf $CONF fingerprints --pr 1201 --kinds kinds.toml --yes  # committed and pushed to the branch
```

It keeps a checkout of the content repository under `<state>/fingerprints/` (one run at a time fetches
into it, under a lock), fetches the pull request's head and GitHub's merge commit into refs of its own
(`refs/fprecords/<N>/`), checks out once each commit a merge reads (the merge bases included, so that the
blobless checkout holds every file), and runs main's copy of the script, never the one the pull request
carries, in a throwaway clone that holds the merge with main's scripts directory, as the PR-review lane
runs the section check: GitHub's merge commit when its parents are the base branch's head as just fetched
and the pull request's head, else the head merged into the base branch there. Every form of the command
reads the same merge, so the changes `--pr N` lists are the ones `--kinds` builds the record from. A link
of the pull request's tree that leaves it is removed from the throwaway clone before the script reads it,
and said in what each form of the command prints (and in the reviewer's report, when there is one). A
records folder, or a record file of the pull request's own, that is a link or anything but a folder or a
regular file, an own record whose name the check would not take (`NAME.toml`, NAME of letters, digits,
`.`, `_` and `-`, directly in the folder), and a path under `TauCetiRoadmap/`, `Completed/` or `goals/`
that holds a character that is not printable (a line break, a control character, a byte that is not UTF-8:
the script prints such paths in its lines, and one such name could forge a line) are reported as what they
are, their names quoted with escapes, and nothing is read or written through them, whichever form of the
command runs; the script does not run on such a merge. The script's output is read only when every path,
key and roadmap id in it has the form the content repository gives one: a path, key or roadmap id of
another form is a name of the pull request's tree shaping the script's lines. The exit status is 0 when
nothing is unclassified and there is no problem; 1 for a change unclassified, a problem with the record
files, a merge that conflicts ("cannot be computed until the conflict with main is resolved"), or a
problem of the pull request that keeps the check from reading it (the refusals above, a record file main
has that the pull request edits, an error the script itself reports, such as a goal that does not resolve,
an output whose lines a name of the tree shapes); 2 when the check or the command failed (a crash, a run
that outlives five minutes, an output whose transitions cannot all be listed): that is never a finding.
Every line the command prints has each character that is not printable (a control character, a byte that
is not UTF-8) written as its escape: the script's lines quote the tree. Throwaway trees an earlier run
left in `<state>/fingerprints/trees/` are removed after a day. The script lists ten unclassified changes a
roadmap and counts the rest, and gives the classified ones only as counts, so the command runs it again
with the pull request's own record file set aside, then with the changes listed so far classified in a
scratch record of the throwaway tree, until every change is listed and their number is the one the script
counts (a pull request that changes 318 units of 16 roadmaps takes six runs, about a minute and a
quarter); nothing that scratch record says is read as a classification, and no fingerprint or digest is
computed by the worker. The report names each roadmap's changes with the state the worker carries from the
pull request's own record file (editorial, strengthened or unclassified: a kind only where the script
itself reads it, below), that file, its entries that classify nothing any more, every problem the check
prints, what of the script's output it could not read, and the head's full sha on a line of its own, `head
= "<sha>"`, the value for a kinds file written from the report.

The kinds file is TOML that a person, or an agent asked to classify the changes, writes from a report. Each
entry names the exact change its author saw, as the content repository's own entries do:

```toml
head = "0123456789abcdef0123456789abcdef01234567"   # optional: the head the report was read at, as it prints it

[[section]]               # one change: its key and fingerprints, as the report prints them
key = "Alpha.2.2"
from_fp = "0123456789ab"
to_fp = "ba9876543210"
kind = "editorial"
note = "a citation renumbered"

[[roadmap]]               # Beta's changes that no [[section]] of this file names, by the check's count and digest
roadmap = "Beta"
sections = 3
digest = "…the 64 hex digits the check prints for that set…"
kind = "strengthened"
```

`fingerprints --pr N --template FILE` writes such a file to a new FILE: one `[[section]]` entry for each change
nothing classifies, with an empty kind, and before each roadmap's entries its `[[roadmap]]` entry for the
roadmap's whole set, commented out, with the line saying it may take the place of those entries only when
they all have one kind. Its comments hold keys, fingerprints, README paths and the check's words for what
changed, never a title or a note of the pull request. An empty kind is refused, with its line.

An unknown key, a kind other than the two words (the check's placeholder included), a `fp_rule` other than
the script's, or an entry that names no change of the pull request is an error naming its line (exit 2),
and so is each error of an entry below; a head that does not match exits 1. The record is rebuilt from the
changes the check reports now. A `[[section]]` entry needs `key`, `from_fp` and `to_fp` and classifies
only the change with exactly those three; an entry by key alone is an error naming its line, saying to add
the fingerprints. When the pull request or main has moved since the report, so that the change an entry
names no longer exists, that entry is an error naming its line, and nothing is written: read the report
again. A `[[roadmap]]` entry needs `roadmap`, `sections` and `digest`, as the check prints them for the
set of that roadmap's changes that no `[[section]]` entry of the file names; it classifies that set only
when the check, run on this merge with the pull request's own record files set aside and the file's
`[[section]]` entries in place, prints exactly that digest and count for the roadmap, else it is an error
naming its line and nothing is written. A kind the file gives wins over the pull request's own record (for
the change, then for its roadmap). `head` is optional: the pull request's head at which the report was
read (the report prints it, `head = "<sha>"`, and `--json` gives it as `head`), the full sha or a prefix
of at least seven hex digits that names that commit alone; when it is given and the pull request's head is
another commit, nothing is written and the command says to read the report again. The entries bind more
exactly than the pin: a change of the base's fingerprint by main alters a change's `from_fp`, and so its
`[[section]]` entry and the digest of any set that holds it. The preview prints the head the record is
built for. A kind the pull request's own record gives is carried only where the script itself bears it
out. A `[[section]]` entry counts when its key and fingerprints name a change the script lists and every
entry of the record for that change has that one kind (two kinds for one change classify nothing, as the
script reads them). A `[[roadmap]]` entry counts only when the script, run with the record as it stands,
reports no problem with the record files other than entries that classify nothing, no `[[section]]` entry
of the record for that roadmap is left out, and the script, run with only the `[[section]]` entries kept
in place, prints for that roadmap exactly the entry's digest and count (the digest of the very set the
entry would classify). Then the script runs with exactly the record the worker would carry in place, and
the kinds are carried only when it reports no problem, every change it leaves unclassified is one that
record does not classify and every other one it does (sets of changes, from the script's own lines for
that run, every change listed), and its counts are main's records' plus that record's kinds; otherwise
none is. A record that holds a key, a fingerprint, a roadmap id or a digest of a form the script never
prints is not read at all. When the script's output was not read in full (a line this reader does not
know, a count that does not cross-check), nothing is carried from the record and nothing is written. A
note that is not text is dropped, its kind carried; every entry that is not carried is listed with why.
The record is written as `[[section]]` entries sorted by key, as text (`Alpha.10` before `Alpha.2`), then
by fingerprints, each bound to its own section's change and to nothing else. With `--roadmap-entries
[NAMES]` (bare: every roadmap) a roadmap whose changes that no `[[section]]` entry names all have one kind
gets one `[[roadmap]]` entry instead, with the digest the check prints for exactly those changes; such an
entry stops matching as soon as main moves in that roadmap or the pull request alters one more of its
sections, which is why it is not the default. The file is the pull request's own: the one its head adds
under `goals/fingerprint-changes/`, rewritten in place, else a new one under the name the check suggests
(and removed when nothing is left for it to classify). A pull request with several such files is left to a
person, and a record file main has is never touched. A change nobody classified stays unclassified: the
record is then written only with `--partial`, and the output lists what remains. The record is printed as
one to write only when the script, run on the merge with it in place, reads exactly the kinds it gives and
nothing else, in the same sense as above. Without `--yes` (or with `--dry-run`) nothing is written to
GitHub or to the pull request's branch, and nothing outside the command's own checkout (which it fetches
into and checks commits out in, as above) and its throwaway clones: the command prints the record, its
diff against the present file, and what the check says of the merge with it in place. With `--yes` it
writes the record inside a worktree of its checkout at the head it read (never through a link), stages
that one path as a literal path, commits it (`Record the fingerprint changes`), refuses a commit that
changes anything else, runs the check again on the merge of that commit with the base, and pushes only
when that reports no problem and nothing unclassified (or `--partial`), with a lease on the head it read:
a branch that moved is "run the command again", never a force, and a record the branch already holds is
not pushed again. It pushes only where the fix jobs push (the pull request's author is the operator, or
both are in `[roadmap] pool`), and, as `layout` does, never to a pull request a human approved, one in the
merge queue, or one a review or gate round is reading.

The classification is a judgement about the mathematics, and the pull request's reviewer reads it with
the change: the worker never chooses a kind, never writes the check's placeholder (`kind = "editorial or
strengthened"`), and never marks a change `editorial` to make the check pass.

The pull request's own record file is no change outside its roadmap folders: a regular file (git mode
100644 or 100755: not a link, not a submodule) directly under `goals/fingerprint-changes/`, under a name
the check takes (`NAME.toml`, NAME of letters, digits, `.`, `_` and `-`), that the pull request adds, one
that neither the branch it merges into, nor its merge base with it, nor the project branch has (a pull
request stacked on another branch merges into a base that may lack a record main has;
`fprecords.is_record_path`, `own_records_in`, read from git's NUL-separated `--raw` listing; where the
project branch cannot be read, no file is the own record). The push gate does not count it under
`outside-folder`, so no `[gates] outside_folder_allow` entry is needed for it; the review's brief says
that the pull request adds such a file, names it only in a data file of the job's scratch folder
(`own-records.md`), and its outside check leaves it out, as does the red team's policy step (each such
exclusion a literal pathspec, the whole command quoted for a shell); a commit that touches only it leaves
the roadmap folders byte for byte as they were reviewed, so an AI acceptance stays (`[prreview]
carry_unchanged`); a reply that records small repairs (`carry_accept`) carries across a push that also
adds it, and its lines do not count; the record of a review's small repairs (`carry_minor`) does not take
it for a change outside the folders; a folder changed in its section tags alone beside it is still not
reviewed (`tags_only`); and a review's repair is made, and carried, over a head that gained it while the
review or the repair ran. Everything else stays outside, as before: a record file the base has, edited,
removed or renamed (the content repository's check fails on it, and a reviewer must see it), the folder's
README, a file in a subfolder, a link or a submodule at a record's place, a file under a name the check
would not take, the path a rename removes (every listing of the worker names both paths of a rename), and
any other path beside the record, in the same commit or not. Where the worker reads GitHub's listing of
the files between two heads instead of git (carried acceptance, the tags-only rule), a record file counts
as the pull request's own only on positive evidence: the listing gives it as added, GitHub's tree gives it
as a regular file at the later head, and the folder's entries GitHub gives show that the base branches
have no file of that name (for carried acceptance, the branch the pull request merges into, read from the
pull request, the merge base of the later head with it, and the project branch; for the tags-only rule,
whose listing is against the merge base, the project branch) (`intake.regular_records`,
`prbatch.folder_entries`). A listing alone cannot tell a record the pull request adds from one main has,
merged into the branch and edited in the same span: without that evidence (a read that fails, a pull
request whose base cannot be read) the file counts outside. One an earlier head already had and a later
commit edits counts outside there too, and a comparison that lists 300 files (the most GitHub lists)
carries nothing; that costs a review, never an acceptance a change outside earned. The kinds are read by a
reviewer only when the record is there while a review runs (below): a record added or rewritten
afterwards, in a push that changes no roadmap folder, keeps the acceptance by the rules above, and a
repair or fix agent may add, edit or remove it too; such a record is read by the content repository's
check alone until a later review of the folder.

**The record follows a review's repair.** A repair that changes the text of a unit changes its
fingerprint at the head, so the record's entry for that unit classifies nothing any more and the
content repository's check fails on the repaired head. With `[prreview] repair_record` (on by
default, and only with `fingerprint_report`), a repair of a folder that is on the base branch is
followed by this step, once the repair has passed its checks and before it is pushed. The worker
runs the check on the merge of the repaired commit and reads it against the units the review's
report kept for the head reviewed. A unit whose change is, fingerprint for fingerprint, one that its
roadmap's `[[roadmap]]` entry classified then keeps its kind and that entry's note, whole, where the
record still holds that very entry (the same kind, rule, count and digest) and speaks of the unit in no
other entry that was not there then; an entry for a roadmap's whole set stops matching when another
unit of the set changes. Which units such an entry classified is settled at the head reviewed, also of
a record the check stops at (an entry whose kind is not chosen yet): after the repair its digest says
nothing. Where that could not be confirmed there, and the record still has the entry, a repair that
leaves one of those units to be asked about leaves the record as it is, and the reply says so. A unit
whose entry was removed or rewritten since the review is given no kind: the worker writes no entry for
it, and when nothing else is to do the reply says that units the record classified at the
head reviewed have no kind in it any more (it does not say who changed the record: the repair, or the
commits a carry found). A unit whose key names several
units is never carried. Every other unit of the folder without a kind (the repair changed its text,
the record never classified it, or its fingerprint on the base branch has moved) is listed in
`scratch/repair-kinds.toml` with an empty kind, and the repair agent gives it one in a further short
run (on the repair's model; its brief is kept as `brief-repair-kinds.md`): the kind of the whole
change from the base branch to the repaired text, not of the repair alone. It may add a note of one
plain line; a unit it gives the kind the record called it before keeps the note of the entry that
classified it, when the record of the head the new one is written on still has that entry (or, for a
set's entry, the one entry for that change that a record written again holds in its place) and the
agent adds none. An entry the repair left with nothing to classify, because it put a unit back as
the base has it, has the record written again too, with no further run when no unit needs a kind (a
unit kept by a review of an older build apart). The step also runs when the review found the record
behind, though the repair changed nothing: for units without a kind, and for entries that classified
nothing then and still do. While one of those is of another roadmap with a change that has no kind
yet, that roadmap's own round drops it, and the reply here says so. Whether the record is behind is the
check's own result, over all the record files of the pull request: it stops at an error in one, leaves a
unit of the folder unclassified, or reports an entry that classifies nothing or a wrong count in the
entry of the folder's roadmap. Several files that it reads as complete are not behind, though the worker
writes none of them. Where no unit needs a kind and the check still stops at the one record file (an
entry left over with no kind chosen, an unknown field or table), it is written again without what is at
fault. Whenever the record is written
again, every entry that classifies nothing as the check reads the record is left out, of whatever
folder, as `fingerprints --kinds` leaves them out: an entry that matches no change, and each of
several entries that give one change both kinds. The worker then builds the record from those kinds
as `fingerprints --kinds` does, has the check confirm it, and commits it on top of the repair as a
commit that changes that one file. The worker still chooses no kind. Nor does it take a kind away
that the check reads: where the check reads a unit as classified by the record as it stands and the
worker carries no kind for it (an entry the worker does not carry classifies it: a `[[roadmap]]`
entry beside an entry of its roadmap that classifies nothing, or beside one change given both
kinds), that unit is not asked about, is not counted as without a kind, and no record is written
that would leave it without one; of a roadmap whose unclassified units the check lists only in part,
this is told by how many of its units the check classifies. The repair's reply says one of four
things, in the worker's own words, or nothing where the repair left every unit's classification as
it was. What was done: how many units were classified and with which kinds, how many keep their
kind, how many earlier entries the record no longer holds (counted from the record before and
after), and how many units of the folder the record still gives no kind. Or that units classified at
the head reviewed have no kind any more, as above. Or that the record was left as it is and why (the
run did not finish or changed the worktree, its kinds could not be used, the check did not bear the
record out, the worker does not read the record as the check does, the pull request moved and the
kinds given are for other changes), with the command that shows where the record stands; that
sentence gives no count, and the check's and the kinds file's own words are kept in the job folder,
`repair-record-errors.txt`, never in the reply. Or that the record could not be checked (the same
file says why): the pull request has several record files of its own, the worker cannot read the
record as the check does, or the review kept no units for the head it read (its own check met a
conflict or did not run to its end). The repair's brief says that the worker writes the record, so a point asking only for that is
answered as `applied`, and the reply ends with what became of it. When a record the review found
behind could not be written (one of several files is not), the reply says so though the head did not
change, and `carry_minor` settles nothing, unless the repair itself left nothing of it to write; a finding about the record that an earlier repair deferred as outside the folder
stands, and the next review's brief asks for it to be raised again when this step can settle it
(never a kind already given that is wrong). Nothing of this step fails a repair, and it leaves the
worktree with no file of the further run (files git ignores apart). When the pull request moved
while the repair ran and the repair is put on top of the new head (another folder's repair of the
same head was pushed first, and may have written the same record), the record's commit is not
carried with it: the record is built again on that head from the kinds the agent gave (kept in the
job folder, `repair-kinds.json`, with the agent's own notes and the heads they are kept for), with
no further run, and only while those kinds are for exactly the changes found there; a carry that is
stopped inside this step is made again as it was. Where nothing is kept for the carried head (the
record was left as it is, the step had nothing to write, or the step did not run to its end there:
it was turned off since, or its job folder failed), every commit of the repair that is carried is
carried as it is, and a sentence the step had left, or the one owed for a record's commit left
behind, is the one that says the record could not be checked.

**The review reads the kinds.** With `[prreview] fingerprint_report` (on by default) each review job runs
the check, the project branch's copy, on the merge of the head it reviews with the pull request's base
(first letting the lanes' blobless checkout fetch every file that merge reads, then one to several runs of
about 15 s: the fetch and the runs take twenty minutes at most in all, the making of the throwaway clone
and its merge aside, two minutes at most each; the result is kept in the job folder for that head and
base, so a second attempt runs nothing), and hands the reviewer `scratch/fingerprints.md`: the check's
counts, the pull request's record file, and each unit of the folder under review whose fingerprint the
pull request changes, with what the record says of it (`editorial`, `strengthened`, both kinds, or
nothing), what the check reads of that record (`editorial`, `strengthened`, unclassified, "classified"
where its output does not tell the kind, or "not known here" where it lists only ten of a roadmap), said
plainly where the two differ, and the entry's `note` (cut at 600 characters); then why the worker's own
reading of the record falls short, where it does, and the problems the check reports. Names, titles and
notes in it are the pull request's text, quoted as data. Step 6 of the brief then has the reviewer read
each unit the record calls `editorial` as the branch it merges into has it and at the head: when the new
text requires more, changes a hypothesis or a conclusion, loses a result the unit rested on, or the id now
names another section, the kind is a finding (P2: the completion recorded for the unit would carry over to
a statement nobody proved); `strengthened` for a pure rewording is a small correction, and so is a unit
left unclassified, or one the check does not read as the record says, whose repair names `tauceti-roadmap
fingerprints --pr N --kinds FILE`. The reviewer never writes or edits the record. When the check cannot be
made (the project branch has no script, the merge conflicts with the base, the pull request's tree keeps
the check from reading it, a run crashes or the time runs out, the worker could not run it), the step is
one line that says which in the worker's own words, with no text of the pull request, and asks the
reviewer to say so under `## Not verifiable` and not to guess; the review goes on, and a check that failed
is tried again by the next attempt. With the setting off no check runs, there is no report, and step 6
reads as it did without it; that is all the setting switches off. The pull request's own record is no
change outside its folders whatever it says, for the push gate, the brief's sentence and outside check,
the red team's policy step and the carried acceptances above, none of which reads the kinds.

The outside-folder check diffs a pull request's branch against the merge base with the branch it
merges into. For most that is the project branch; a stacked pull request, whose base is another
roadmap pull request's branch (`roadmap/<parent>`), carries the parent's folder relative to main, so
it is checked against `origin/<its base branch>`, which the worker fetches first. The PR-review lane
(its review gate and its repair), the gate lane and their briefs' gate commands read the base from
the pull request (`base.ref`); `tauceti-roadmap gate <worktree> <Name> --base origin/roadmap/<parent>`
does the same by hand. The dependency check still reads the board's merge order.

A gate round answers for one roadmap folder of a pull request that may add or edit others. In a mode
other than "add", what the pull request held in its other roadmap folders when the round began is no
change outside the folder, as in the review lane's repair: the roadmap folders it adds or edits, found
as the intake finds them, from its changes at the commit the round took since the merge base with its
base branch (for a stacked pull request, the branch below it) and the folders holding a README.md
there, and the index files of the families above them and above the round's own folder. What the round
itself changes there since that commit is a problem of its check, listed with the gate's: a request
about another folder is left to the pull request's author. Where the pull request holds any of these, a
round that merged a branch into the pull request's or rewrote its commits is a problem as well, since its
own changes can then not be read. When the commit or
the base is not known, or git cannot say, nothing more is allowed than before. The gate command in the
round's brief carries `--round-head <commit>` and reads all of this the same way. Under "add" nothing
changes: another roadmap's folder is held to the additive rule.

States are the labels `state:available`, `claimed`, `submitted`, `done`, `blocked` and
`needs-references`. A job issue carries exactly one: every state change adds the new label first and
then removes every other `state:` label the issue carries at that moment. `board sync` repairs an
issue that still carries several (a removal failed, or two writers raced) from the issue's events:
the label added last is what the latest writer meant, so `done`, `blocked`, `needs-references` or
`submitted` added last stands, and when the last write moved the job to `claimed` or `available`
(out of a holding state too, such as an unblock) the lease decides between those two. Without the
events, a holding state wins (`done`, `blocked`, `needs-references`, `submitted`, in that order). Every job issue
carries a machine-readable spec in an HTML comment; the rest of the issue is for humans and is never
read as an instruction.

## Lanes

| Kind | Reads | Writes | Who may take it | Checked before submission |
| --- | --- | --- | --- | --- |
| target | the filed form (quoted as data), roadmaps, open roadmap PRs, packages, libraries | `packages/<Name>/target.md`, `sources.toml`; the worker writes `filed.md` | anyone | Verdict/Name/Base/Owner header, sources manifest if changed |
| design | `filed.md`, `target.md`, roadmaps, libraries, merge order | `design/README.md`, `design/plan.json`, `sources.toml`; the worker writes `filed.md` | daily cap | plan.json schema, sources manifest, residue, dependency check |
| package | `filed.md`, accepted design and its review | `README.md`, `Suggested.lean`, `metadata.toml`, `sources.toml`; the worker writes `filed.md` when the package has none | anyone | every text gate, the section check, the citations of other roadmaps on its supplier lines, sources manifest, elaboration |
| review | the board PR's head (read-only) | a comment on the board PR in the review shape (from its report and verdict) | not an author's operator (or, with `separation = "agent"`, not the authoring agent and model; with `"family"`, not the authoring family of models) | verdict schema, report header, reviewed files untouched, an acceptance's adversarial table with computed values |
| fix (design/package) | the review's comments | commits pushed to the board PR's branch | its owner (a fresh review follows) | a section for every finding of the review, gates, the citations of other roadmaps on the supplier lines its change writes; for a design, the problems of the plan's check that the plan did not have before the repair (a `gap:<slug>` prerequisite left behind by an entry it removed) |
| redteam | the board PR's head (read-only) | a comment on the board PR in the red-team shape | the agent and model the pass requires | report header, checkout untouched, a pass with no finding has its adversarial table with computed values |
| fix (red team) | the round's pass reports | commits pushed to the board PR's branch | its owner | a section for every finding of the round's passes, the package's gates, the citations of other roadmaps on the supplier lines its change writes, elaboration, the targeted build in a roadmap checkout |
| port | the merged, red-teamed package | branch `roadmap/<kebab-name>` on the operator's fork, the roadmap PR; the merge-order file when it places the roadmap | anyone | commit made, full gate with build, the citations of other roadmaps on its supplier lines, synopsis |
| gate | every review and comment no reply has acknowledged | commits on the PR branch, a reply recording what it answers and what it left to the operator, labels; the job blocked when it left anything to the operator | the PR branch owner | finding sections (an `operator` section says what, why, which comment and its author; no line that reads as a heading besides the `## ` ones, no point left to anyone in other words; in a round that answers a person's comment every section is applied with a commit, disputed with its reason on the heading line, or says what it is), clean tree, full gate with build (its dependency check never reads a roadmap on the content repository's main as an upward supplier), the citations of other roadmaps on the supplier lines its change writes, head check |
| prreview | one roadmap folder of a roadmap PR's head (read-only; any author), its title and description quoted as data, the worker's gate with build at that head; for a re-review, the previous report and the change since the head it read | one comment on the roadmap PR, the `ai-found-no-errors` label (on once every folder of the head accepts and no review that points out errors waits for an answer, off when this one blocks; with `[prreview] label_waits_for_checks` `board sync` puts it on, once no round of the pull request is under way or due); `[prreview] scope_label` when its `Scope:` line flags the roadmap as possibly out of scope; with that label set, a review that stops at the scope check posts `NOT REVIEWED — SCOPE CHECK NEEDED` and the warning alone, labels, takes the acceptance label off and repairs nothing; on the board its report and `reports/PRREVIEW-<Leaf>~k.json`; on a pool author's PR, after a review asking changes, the repair pushed onto its branch and the reply | any operator but the PR's author (with `separation = "agent"`, the author's operator too, on the review models) | verdict schema naming the PR, head and folder, report header, an acceptance's adversarial table, no P1/P2 finding and a passing gate on an acceptance, checkout untouched; an incremental re-review accounts for every earlier finding; a `scope_check` verdict only under the scope gate, with the short report (the `Scope:` line in its second form, the one question); a `Scope:` line in its third form only where `[prreview] scope_decisions` records decisions |

**What `Suggested.lean` holds.** It is the roadmap's acceptance test, not an API catalogue: the
headline theorems the finished roadmap will prove, stated now against the pinned Mathlib and Tau
Ceti with `sorry`, plus only the simple definitions they need; a headline that is not statable at
the pins is named in the module docstring. The package brief has its agent list the headline
theorems first; reviews and red-team passes ask whether every statable headline is stated and
report padding (API lemmas, boundary cases, declarations mirroring README Checks, value-computing
examples) as small corrections asking for their deletion; a review of someone else's pull request
asks only for the smallest repair (mark it as a sanity check, or state the comparison it stands for)
and never deletes a statement the author kept as a sanity check. README API bullets and Checks state their facts in prose and carry a
backticked Lean name only for a declaration of `Suggested.lean`. The text gates check form only
(imports, `set_option`, sorry'd data, an admitted `example`, and `readme-ids-missing`: every name of
the roadmap's own the README claims exists in the file, a name on a completed item's `*In Tau Ceti:*`
line being a library declaration and not such a claim); none counts declarations or examples, and
there is no minimum size.

**The filed text.** What was filed for a target (its form: statement, why it matters, known sources,
suggested name, licence class) is the specification of the roadmap made from it. The worker writes it
whole to `packages/<Name>/filed.md`, one section per target (its job and board issue, a line saying
where its text was read, then each field under a fixed heading, every line quoted and neutralised as
data): the target lane when it triages the target (its brief quotes the text up to 20,000 characters
and, where it cuts, says so and names the file), and the design lane into its own package, with every
target merged into it (`absorbed`). Each target's text is read from its own board issue as it stands
when the file is written, split only at the form's own five field headings (`board.split_target_form`:
a filer's own `### ` lines stay in their field), so the file follows an edit of the issue until the
design has written it. The board's record of a target, the form in the job's spec that `board sync`
appends to the issue and that the design job and every job a target is merged into carry, is bounded:
each field keeps at most 4,000 characters, less when the issue body would pass GitHub's limit of 65,536
characters (`board.fit_spec`), and none at all when even that does not fit, and says where it stops; the
record is only the fallback, and the issue number the pointer. No body is sent over the limit: a target
merged into one whose issue has no room left is parked for a person, with a note on the merged target's
issue. A filed form too long to leave room for the record (more than 64,534 characters once its comment
marks are written out) is left unsynced, with a line in `board sync`'s output; `targets file` and
`targets file-many` measure a form the same way before filing it, and file none that long, each with a line
saying so. When an issue is not on the board, or was deleted, the record is used, and the file and every
brief that names it (the brief pinned for a browser model included) say that a field may be cut; a file
written so is rebuilt from the issues at the next round that can read them all, when its headings name at
most 21 issues, its roadmap's own target among them. Any other failed read ends the round, to be tried
again. A target imported from an intention is named as such (split at the intention form's own headings),
with each field its import or the board's record cut marked; a target the explorer's queue moved here has
no filed text. Every brief that writes or judges the roadmap text (design, package, port, the fixes, the
gate rounds, the reviews, the red-team passes, the pull-request reviews and the brief pinned for a browser
model) names the file and includes `prompts/sections/filed-text.md`: each filed statement is carried as
filed, with its status and its citations (where a standing rule meets it, in the form that lets it stay:
a citation of its owner, a precise statement of an informal one); what an agent adds is listed apart; its
own doubts are reported, never acted on; but a review's finding that a statement is false stands, the
repair that answers it records the change (`corrected: <finding id>`), and every later round carries the
corrected statement and repeats the row (the reports are under the package's `reports/`, which the
pull-request review is also given). The report of a design, package or port maps each numbered section of
the filed text to its place in the roadmap (a one-paragraph target gets one line). The reviews hold the
roadmap to it in a step of their own: a filed headline dropped or replaced, or a status made weaker than
filed, is P1; any other filed statement dropped, weakened, strengthened or re-pointed is P2. A package
made before the file existed gets it from the next lane that needs it, rebuilt from the board issue of
the target its jobs name as their origin (`target:<issue>`, recorded by `board sync`): the package lane
writes it into the package, every other lane into its scratch folder (`the filed text, rebuilt from board
issue #N, is in …` in the round log). A pull-request review holds a roadmap to the filed text only when
the board's port opened that pull request; another author's roadmap of the same name gets none. A roadmap
with no filed text (an import, another author's pull request, a target issue that is not on the board)
gets a brief that says so in fixed words, each starting with `none`, and its reviews make no remark about
fidelity. The file is the worker's alone: after every agent run it is put back as the worker wrote or
found it (written beside and moved into place, never through a link or a hard link), and whatever an
agent puts in its place, or creates where there is none (a file, a link, a folder), is removed; a failed
round's work in progress never brings it back. The file repeats what the filer wrote in the public issue.
Deploy the intake before the workers: an intake of an older version refuses `filed.md` in a triage or
design submission. A known limit: a target merged into a design after the design ran is in the design
job's inputs, but not in the `filed.md` that design wrote, nor in a copy rebuilt from the origin target.

Before the agent of a package fix (or of a red-team fix on a board pull request) runs, the lane runs
the package gate on the package as it stands. It removes `<a id>` anchor tags itself (internal links
pointed at the heading slugs; a section tag's anchor, and a link to it, stay) and lists every other failure in the brief's mandatory section "Gate
failures to clear": the round log's line, the gate's rule and every hit (logged `before the agent: ...`).
The gate after the agent is unchanged.

Every review, and every comment of one, numbers its findings from F01. When a fix answers several
(the passes of a red-team round, or a review the intake concluded from several comments), its brief
lists the findings by qualified id, `RT-Foo~2a/F01` (and `REV-PKG-Foo~2/c<comment id>/F01` for a
comment), and the coverage check counts a section only for the one finding its id names: a bare `F01`
settles nothing when two reports have one. A section may settle several findings by naming each
(`## RT-Foo~2a/F01, RT-Foo~2b/F03 (P1) — applied`); `Re-raised:` takes the id as the repair wrote it.

Every lane writes its report to `packages/<Name>/reports/<JOB>.md` on the board, so the next lane
(often another operator) can read it. The roadmap's `sources.toml` is a deliverable of every job that
works on its sources (target, design, package, review, and the design and package fixes); the lanes
on the content repository (port, red team, red-team fix, gate) submit only their report. The port lane composes the pull-request description from
computed facts: the synopsis from the report, the dependencies on other open roadmap pull requests,
the merge-order chain and a validation paragraph from the gate result. `merge-order` refreshes the
chain paragraph in every open roadmap pull request, and the port lane writes the new pull request's
with the same renderer; it never states a position number. The paragraph reads

    **Merge order.** #a (Name) → #b (Name) → **this pull request** (#n). It depends on no other author's open pull request. Roadmaps already on main are not listed.

(or "No open pull request of ours must merge before this one; **this pull request** (#n) can merge
as soon as it is approved." when none of ours must come first). A pull request is ours when the
port lane opened it, or when the merge order names a roadmap folder it adds and one of the
project's operators opened it: a login in `[board] operators` (default: the running login) or one
the claims namespace records. So pull requests an operator opened by hand or with other tools are
links of the chain, which is the transitive closure of the roadmap's suppliers among ours, in
merge-order rank (a pull request that adds several roadmaps appears once). Every other open pull
request that adds a roadmap folder not on main is another author's, and counts when the README cites
that roadmap as a supplier: it is listed as `#248 (LFunctions, roed-math)` in "It also depends on
other authors' pull requests that add roadmaps it cites, which must merge first: ...". When the
open pull requests cannot be read, no paragraph is written (`merge-order` says so; the port lane
names it in its summary). A roadmap missing from the merge order gets no paragraph, and only the
port lane's pull requests get one from the tool.

`summary` writes the block that opens a roadmap pull request's description,
`<!-- roadmap-summary -->` … `<!-- /roadmap-summary -->`: three short paragraphs by an agent, which
is given the material as files and whose text is checked (three headed paragraphs, a word limit, no
pull-request number, date, file name or review history) before anything is written. What it
summarises depends on the pull request's files. One that adds a roadmap's README gets a summary of
the roadmap, read from the README at its head (**What this roadmap builds.**, **Why Tau Ceti wants
it.**, **Approach and generality.**). For a supplier roadmap (its own headline is not the result its
programme is after: a base text, a framework, a general roadmap written for a family, a part below
the top of a roadmap in several parts, one that says it serves another), the agent is asked to open
**Why Tau Ceti wants it.** with the end goal: its first sentence names the headline theorem or
theorems the roadmap ultimately serves, by the name of the roadmap that states them and in one plain
clause of mathematics, and the roadmaps between; then what the theory unlocks. The end goal is taken
from the README (its **Summary.**, downstream consumers and supplier statements), and none is named
when the README names none. A review's repair of such a block is held to the same rule
(`summary.SUPPLIER_WHY`); a summary of a revision has no such rule. Where the README places the
roadmap in a series of roadmaps, or says it is preliminary to a result that later roadmaps are to
prove, the agent is asked to open **What this roadmap builds.** with what the series is after and
which part this roadmap holds, taken from the README alone (`summary.SERIES_OPENING`); a review's
repair that writes the block anew follows the same rule, and a block that lacks the opening is not a
finding by that alone. One that changes the README or
`Suggested.lean` of a roadmap already on its base branch gets a summary of the revision, read from
the two texts, their differences against the merge base and the author's description (**What this
revision changes.**, **Why the change is made.**, **What the roadmap keeps.**). A pull request
that changes no roadmap
text, or that adds several unrelated roadmaps without a marker naming one, gets none. A block of the
right kind is left alone (`--force` rewrites it); a block of the other kind, such as a summary of the
whole roadmap on a revision, is replaced; a description without a block gets one for a pull request
named with `--pr`, and with `--all` only under `--missing`. The block is placed first, in place of
any earlier one wherever it stood, and the rest of the description is kept as it is; the description
is read again just before the write, and one that reads empty or as an API error is never rewritten.
`--list` reports what would be done and runs no agent. The port lane writes the block of the pull
request it opens, on the agent that did the port (`PortLane.write_summary`); when the generator
refuses its text or fails, the port stands and its result line names `summary --pr N`. The material and the result of each run stay
under `summaries/pr-<n>/` in the state directory.

Only the operator who opened a pull request can push to its branch, so the fix rounds on a board
pull request and the gate rounds on a roadmap pull request name that operator (`requires_operator`).
The red-team passes of one round name different agents and models (`requires_agent`,
`requires_model`), from `[redteam] passes`.

### Citations of other roadmaps on supplier lines

The content repository's goal reader (`.github/scripts/gen_umbrella.py` there) takes the supplier
edges from a README's statements of dependency: the `*Needs:*` and `*Prerequisites:*` labels, each to
the end of its paragraph, and the subsections headed `Dependencies`. It reads a citation of another
roadmap by its signs. `OtherRoadmap §2.1`, `OtherRoadmap §§2.1, 3.4 and 5.2`,
`OtherRoadmap §1.3, §2.2, §§4.1–4.3` and `OtherRoadmap Layers 2, 3` are read in full: the end of a
range goes with its start, and an id after `Layer` is a layer. In a list after a singular or bare
opener (`OtherRoadmap 1.3, 7.1, 7.2`, `OtherRoadmap §2.5, and 3.4`,
`OtherRoadmap Layer 1 and §§3.1, 3.3`), a section listed after the first with no sign of its own is
dropped whenever the citing README has a section of that number; a private shorthand (`base 4.7` for
a roadmap the text calls the base, `1.2 there`) is read as the citing roadmap's own ids. Neither shows
while the cited roadmaps are absent from the tree, so no other check sees it. The briefs state the
rule (`prompts/sections/readme-shape.md`): there, a section of another roadmap is written with that
roadmap's full name and a sign, `§` for one section and `§§` for a list or a range, `Layer` or
`Layers` for layers, the name again before each kind in a list that mixes them; an id of the
roadmap's own is written without a roadmap's name, and no shorthand stands for another roadmap. A
review raises a citation the reader drops or misreads as a finding (P2,
`prompts/sections/defect-classes.md`).

The worker reads the citations with a copy of the parts of that reader which decide these readings
(`citereader.py`), so that it reports what the reader drops, or will drop once the citing README has a
section of the same number, and nothing it reads in full. **A change of the reader must be mirrored in
the copy.** `tests/test_citereader.py` compares the two when the environment variable
`TAUCETI_ROADMAP_READER` names the reader's file in a content checkout, and is skipped otherwise:

    TAUCETI_ROADMAP_READER=~/TauCetiRoadmap/.github/scripts/gen_umbrella.py .venv/bin/python -m pytest tests/test_citereader.py

The section check's tests that run the content repository's own scripts (`tests/test_section_check.py`,
the `real` fixture: a cited roadmap of an open pull request, a source's lemma on a needs line, a name in
words, a cycle through a supplier, a supplier the script stops on) run when the environment variable
`TAUCETI_ROADMAP_SCRIPTS` names the `.github/scripts` directory of a content checkout, and are skipped
otherwise. They copy the directory into a temporary repository and run the copy there; the directory
named is only read, so it is as trusted as whoever sets the variable:

    TAUCETI_ROADMAP_SCRIPTS=~/TauCetiRoadmap/.github/scripts .venv/bin/python -m pytest tests/test_section_check.py

Every copied constant must have the reader's value, and every copied function the reader's code
(docstrings and comments aside); a difference names what to mirror. One input of the reader comes from
the worker: whether a cited roadmap defines an id, which decides whether a section id written with a
hyphen or a minus (`C−1.1`) is one id. The lanes read it from the cited README on main or at an open
pull request's snapshot (an id with a digit that a heading or bold label carries:
`citereader.defines_section`); without the README such an id is not read as one.

The lanes that hand back README text refuse it (`depgraph.sign_problems`, against the roadmaps of the
merge order, those on main and those of the open roadmap pull requests). A new README (the package
lane, and the port of a roadmap that main does not have) is refused for every such citation, whether
or not the citing README has a section of the same number today (it may gain one); the problem says
when it has. A changed one (a fix of a package on the board, a red-team fix on a roadmap pull request,
a gate round, the repair that follows a pull-request review, the port of a revision of a roadmap on
main) is refused only for what the change answers for, judged by what the reader does, against the
text the agent started from (the package before the agent ran, the head of the branch it started
from): a citation the reader drops now and did not drop before (a section the change adds may make
the reader drop an id of an untouched line), and a citation in a sentence of a statement of dependency
that the starting README did not hold as often, whitespace aside (a sentence written anew, or written
once more). A line kept as it was, moved with its section, or whose neighbours changed is never the
change's, so that an older README's backlog never blocks an unrelated repair. The refusal reaches the
repair pass like any check's: a line with the rule, then one line per citation with its line number
and the form to write, which keeps the citation's brackets, asides and the name as written.

    README.md: 1 citation of other roadmaps on its supplier lines is written in a form the content repository's reader drops or will drop. The rule: … Each is listed with the form to write
    README.md line 41: "SpectralWidgets §2.5, and 3.4": a list after the singular opener §; the reader is not sure that an id after the first with no sign of its own (3.4) is SpectralWidgets's, and drops it whenever this roadmap has a section of that number; 3.4 is also a section of this roadmap: the reader drops it. Write "SpectralWidgets §§2.5, and 3.4" (or, if 3.4 is meant as this roadmap's own, list it before any other roadmap's name on the line)

A shorthand for another roadmap is never a refusal: only its author knows which roadmap, if any, it
stands for, and prose looks alike (`in 2.3 there is`, `the base X0(N)`). The worker finds the likely
ones as notes (`depgraph.sign_notes`: `base` before a signed id, an id that opens with a digit or
`Layer`, and a list of ids followed by `there` that no verb follows, in a statement whose sentence names
another roadmap, or `base` in a `<Name>PartII` README), each asking to name the roadmap in full if it
is another roadmap's section, and naming none itself.

An operator checks a README with

    tauceti-roadmap signs TauCetiRoadmap/CogTrains/README.md --names roadmaps.txt

which prints each such citation with its corrected form, then `signs: N problem(s)`, then, under a
line `signs: N note(s), not problems: …`, the shorthand notes. It exits 1 when there is a problem and 0
otherwise (notes never count), and 4 when the README or the names file cannot be read (missing, a
directory, not UTF-8). `--names` lists the roadmaps a citation can name, one per line (`#` comments, as
in the merge-order file); without it the command reads this host's index of main and the open roadmap
pull requests (`roadmaps refresh` builds it; `--conf` is then needed). `--own NAME` is the README's own
roadmap, by default the name of its folder. What a cited roadmap defines is read from its README in
the tree that holds the README: the nearest folder above it that holds `TauCetiRoadmap/` or
`Completed/`, searched at any depth.

### Reviewing from a browser model

A browser model such as ChatGPT Pro reads GitHub and leaves comments, and that is all a review on
the board needs. The steps for the human who drives it:

1. Open the pinned "Review queue" issue on the job board (`board sync` keeps it current): it lists
   every review and red-team pass open on a board pull request, with links.
2. Pick a pull request and give the model its link. The pull request's first comment is the brief:
   the job, the files at the head (raw links), the principles, what to check, and the shape of the
   review. The model holds no sources: it samples locators against legal copies it can open itself
   (arXiv, HAL, Numdam, GDZ, publisher open pages) and marks the rest as not verifiable.
3. Optionally post `reviewing` (one word) first, to claim the review so that no worker starts it.
4. Post the review as one comment: first line `Review (<agent>) of <sha7>` (for a red-team pass,
   `Red team round <N> pass <x> (<agent>) of <sha7>`), then `Verdict: accepted`, `needs_changes` or
   `rejected`, then a `**Summary.**`, numbered findings `1. **F01** (P1) <the claim>` each with a
   short paragraph (why it matters, how the reviewer knows, the smallest change), small corrections
   `1. **C01** …` and format notes `1. **N01** …` under their own headings, then `## Verified sound`
   (with the adversarial table) and `## Not verifiable`. Only findings ask for changes.

The board reads such comments only from the logins in `[review] comment_reviewers` (and from the
workers that claimed the job), only of the pull request's current head (a review of an older head is
answered once, as stale), and only when the reviewer is independent of the authors in the
configured separation mode (a browser model's agent name counts as its agent; it names no model, so
in `agent` mode it is independent of an author under the same login only when its agent name differs
from the author's). A comment also keeps
the contract the review and red-team lanes keep, else it is answered once as not counted: an
acceptance has no P1 or P2 finding, an accepted review and a pass with no finding carry the
adversarial table, an acceptance is conditional only on gaps the plan at the head declares (under
`[roadmap] supplier_gaps = "add"`, on none, and a review of a package whose changed sections cite another
roadmap carries the table of supplier citations), and a red-team pass is signed with a name of its
pass's family of models (`codex` or `chatgpt` for the
`codex` pass, `claude` or `fable` for the `claude` pass; the brief lists them). The name is the
listed login's word for the model it drove; a worker's pass must also name its job's model in its
marker. A worker that already holds a review is not preempted: the board waits for its review, and
both count.

With `[redteam] sharded = true`, every red-team job runs its whole-document pass and then one section
pass per README section that states targets (the `## Layer` sections, or the `### Layer`
subsections of a single `## ` wrapper; framing sections such as the scope, conventions, references
and provenance are skipped). Each section pass instantiates every statement of its section on
small examples (brief `prompts/redteam-section.md`). At most `[redteam] shard_max` section passes run
per job; beyond that, adjacent sections are grouped, balanced by length. Their findings are
renumbered after the job's own, tagged `[§k Section]`, and merged into the job's report before the
fix lane reads it. A sharded job costs one agent run per section more than a whole-document pass.

Every lane makes the texts its roadmap's `sources.toml` records available in the sources cache before
the agent starts and lists their line-numbered files in the brief; agents fetch new sources through
`tauceti-roadmap sources fetch` (see [SOURCES.md](SOURCES.md)). Sources live only on the operator's
machine: the cache under the state directory is their only copy, and every submission gate refuses
source documents, extracted text, manifests that embed text and fenced passages of more than 40
lines (see "Sources never enter a repository" in SOURCES.md).

### Machine paths

Agents are told to write repository-relative paths only. As a safety net, after the agent runs and
before any check, the worker rewrites machine paths in the job's hand-off files (its report,
`target.md`, the verdict files and `sources.toml`) and in the references request it posts: the
project state directory becomes `<state>`, the home directory `~`, and a `/tmp/` path
`<scratch>/`. README and Lean content is never rewritten: a machine path there is a defect, and the
privacy gate refuses the submission ("local path in ...") as it refuses any path left elsewhere.

### Every round starts from the board

A worker never carries files from one round to the next in its checkouts. Each round fetches the
main branches of the board (packages) and content repositories and checks them out with `--force`:
edits, untracked files and, inside the roadmap's package folder, ignored files that an earlier
round left behind are discarded, and the board's copy wins. Whatever the last round left in the
board checkout beyond the board's main (uncommitted, or committed by a submission whose push or pull
request may have failed) is first copied to `workers/<id>/jobs/<JOB>/unsubmitted/` (the job whose
branch was checked out) for the operator to inspect. A lane gets those files back only if it
declares that it resumes a checkpoint (`resumes_checkpoint`; no lane does today), and only for the
same job.

The rule for lanes and their briefs follows: **anything a lane writes before a submission or a
parked request is either submitted or reproducible from the board.** Deliverables reach the board
only through the submission pull request; a `needs-references` request lives in its comment (with
its marker) and the answers in the board's `sources.toml`; fetched texts are in the sources cache by
hash and are fetched again from the URLs the manifest records. A parked job is therefore run again
from the start once it is answered, on the board's current files.

## Campaign-specific rules

A project adds its own rules without touching the code or the shared briefs, through three hooks in
`tauceti-roadmap.toml`:

| Hook | What it does | Where the file lives |
| --- | --- | --- |
| `[gates] forbidden_patterns` | regular expressions that must not match a roadmap's README.md or Suggested.lean; checked by the package lane, by every push gate and by `tauceti-roadmap gate` (count `forbidden`) | in the toml |
| `[gates] roadmap_files` | the files a roadmap folder may hold (default `README.md`, `Suggested.lean`, `metadata.toml`) besides `*.lean` files, which are always allowed, and the folders of nested roadmaps; anything else in the folder at the head (SOURCES.md, PROGRESS.md, STATUS.md, notes, scratch, another subfolder) fails every push gate and `tauceti-roadmap gate` (count `stray-files`), and a PR review reports it as P3 ("delete it; sources are the README's references") | in the toml |
| `[gates] dropped_names_file` | roadmap names that must never be cited (dropped or abandoned roadmaps), one per line, `#` comments; checked by the same gates (count `dropped`) and listed in every brief's dependency section | relative to each host's state directory |
| `[prompts] extra_rules_file` | Markdown appended to every brief under "Project rules" | relative to the packages repository (commit it there, CODEOWNERS-protected) |

**Worked example: a project decides that no roadmap targets the abc conjecture or its explicit forms.**
The rule has three parts: the gate catches the names in the files, the dropped-names file removes a
roadmap that was started on it, and the brief tells authors and reviewers why.

```toml
[gates]
# Single-quoted TOML strings keep the backslashes of the regular expressions.
forbidden_patterns = [
  '(?i)\babc[ -]conjecture\b',                    # prose: "the abc conjecture", "ABC-conjecture"
  '(?i)\b(?:explicit|effective|uniform) abc\b',    # its named forms
  '\babc_[A-Za-z]\w*',                             # Lean names: abc_conjecture, abc_effective_bound
]
dropped_names_file = "dropped-roadmaps.txt"

[prompts]
extra_rules_file = "rules/project-rules.md"
```

`dropped-roadmaps.txt`, in the state directory of every host that runs workers or the gate:

```text
# Roadmaps the project dropped; never cite them.
AbcConjecture
```

`rules/project-rules.md`, committed to the packages repository:

```markdown
- No roadmap targets the abc conjecture or any explicit, effective or uniform form of it, and no
  roadmap plans a route whose purpose is one of them. A statement that would serve only such a route
  is cut; say so in the report.
- Results of this family may be mentioned as background in prose; they are never targets, never
  `Suggested.lean` declarations, and never cited as suppliers.
```

Check the patterns before you rely on them: a configuration with an invalid regular expression is
refused at load time, and `tauceti-roadmap --conf $CONF gate <worktree> <Name>` on a roadmap that
mentions the family reports `forbidden=N` with the offending lines. Patterns are searched in the
whole text of both files, Lean comments included, and each match is reported with its line, so keep
them specific (a bare `\babc\b` would
also flag an unrelated variable named `abc`). The dropped-names file and the rules file are read
afresh for every job; a change to the toml itself (the patterns) reaches a `--loop` worker when it
restarts, since the configuration is loaded once per start.

## AI review of every roadmap pull request

With `[prreview] enabled`, every roadmap folder an open pull request of the content repository adds
or edits gets an AI review of each head the pull request reaches, whoever opened it; chores and
progress reports do not. `board sync` (right after the pull-request labels) lists the open pull
requests with their changed files, in one GraphQL request, reads main's tree once (which folders
hold a README.md), and works out each pull request's roadmap folders:

- A roadmap folder is a folder under `[roadmap] active_dir`, at any depth, named like a roadmap
  (`references/` is not one), that holds a README.md at the head: one the pull request adds or
  changes, or one on main it leaves alone. Nested roadmaps count: a pull request editing
  `TauCetiRoadmap/RepresentationTheory/CompactGroups/README.md` or a `*Targets.lean` beside it is a
  review of `RepresentationTheory/CompactGroups`. A family's index folder (one with roadmap folders
  below it, such as `RepresentationTheory/`) is not a roadmap.
- Each changed file belongs to the nearest roadmap folder above it. A folder is reviewed when its
  README.md or a Lean file in it changes; one whose only changes are other files (`PROGRESS.md`,
  `STATUS.md`, `metadata.toml`, `sources.toml`, notes) is not, nor one whose changes are all
  removals (a roadmap archived or deleted). Everything under `[roadmap] completed_dir` (`Completed/`)
  and outside the active directory is ignored.
- A chore is not reviewed, and the log says `#N: not reviewed (chore: 43 roadmap folders)` or
  `#N: not reviewed (chore by its title)`: a pull request titled as a conventional-commit chore or as an archive (`Archive X after …`: housekeeping that only touches the consumers of a roadmap moved to the completed directory)
  (`chore: ...`, `chore(Name): ...`), or one that edits more than `max_folders` roadmap folders,
  unless it adds the README.md of every one of them (a bundle of new roadmaps is reviewed).
- With `tags_only` (off by default), a roadmap folder whose whole change against the merge base is
  the anchors of section tags in its README (anchors added to its units, or moved with them, none
  removed, nothing else of the README changed: `sectiontags.tags_only`; no other file of the folder
  changed) is not reviewed and holds no label back, the log saying `#N: not reviewed (tags only):
  Foo`. Its review jobs still name it among the pull request's folders (`roadmaps`, and `tags_only`):
  the review of another folder takes it as the pull request's own, its posted comment says it changed in
  its section tags only and does not count it among the roadmaps the acceptance needs, and the lane's own
  label step does not wait for it. A round of an earlier head that names it is closed as superseded,
  saying so. A pull request all of whose folders are such is reported `#N: tags only: 3 roadmap
  folders` and is filed no round; its label follows the rule of any head on its whole plan: it is on
  when the acceptance of an earlier head carries to this one (the difference since being tags only,
  `carry_layout`), so it comes back after a review that pointed out errors is answered, and off when no
  head of it was ever accepted. An aggregate counts a member's tags-only folder as settled only when the
  member's last review of it accepted. The rule applies only to a pull request every changed file of
  which lies in a roadmap folder of its plan (a chore stays a chore), never to a folder that a review
  round of the present head names, open or ended (its verdict counts), and it fails towards reviewing: a
  folder whose README, merge base or tree GitHub did not give this run is planned as before. The reads,
  with the switch on: each run, one GraphQL read of the head README of every folder whose one listed
  change is its README.md, modified; for those with a tag, one REST comparison per head for the merge
  base, then the folder's entries and the two READMEs (`LayoutCheck`). All of them are kept in the object
  cache by commit, so with the cache a head is read once. Off, none of this runs and nothing is read.

Each roadmap folder gets its own job, `PRREVIEW-<Leaf>~k` (`<Leaf>` the folder's last component, `k`
one more than that name's earlier reviews), with inputs `folder` (relative to the active directory),
`pr`, `head`, `owner`, `name` (the leaf), when the pull request has several roadmap folders,
`roadmaps` (all of them), and `rereview`: `false` for the first review of that folder of that pull
request; `true` for a re-review of a repaired head, with `previous_head` and `previous_job`, the head
and the job of the review it follows (the latest done one, a superseded job not counting, else the
latest submitted one), and `not_worker` when a reply on the pull request records that a worker
produced the new head (the answered record of a review's repair or a gate round names the worker
and the head): that worker does not take the job (`the worker that repaired this head does not
review it`). A re-review is not filed in a run that cannot read the pull request's comments. It is filed for a head no review of that folder names yet, while no review
of that folder and no gate round of that pull request is open (a gate round is about to move the
head). `per_run` counts jobs; a run files every folder of one pull request before the next, so a
bundle is reviewed as a whole across runs. The count is a run's own: the step a full run does for a
run that asked for one pull request (`board sync --reviews-only --pr N`, below) stands for that run
and counts up to `per_run` of its own, not against the full run's.

A run takes the pull requests in this order: first those whose rounds are due, the most recently
pushed first (the date of the head commit, which the listing reads with each pull request; of one
date, the oldest pull request first), then the others, whose label alone is read again, oldest first.
Due means what the filing rule may file or close, on what the board says: a round nobody took of an
earlier head; with `carry_unchanged` or `carry_unchanged_folders`, a round nobody took of the head of a
pull request with a finished review (the label rule closes it when the folders hold files a review
settled); or a roadmap folder with no round under way and no round of the head yet (a new folder,
a head that moved, the rounds of an earlier head over), or whose head a pass before the final review
left where it was, or whose latest review of the head does not accept it (or is not read yet) while a
dispute round or a round for a rewritten text may still follow. A run reads the listing, the board and
the verdicts first, then finishes the pull requests in slices of `[board] graphql_batch` (15 when that
is 0): it reads a slice's pull requests in one batch, closes their superseded rounds, sets their labels
and files their rounds, and only then reads the next slice. So `per_run` goes to the pull requests
whose rounds are due, the most recently pushed first, and a pull request whose head moved by the time
a run starts gets its rounds in the first slices of that run. Every pull request of a slice is read
again before anything is decided for it: its head, state and labels come from the slice's batch read,
whether or not that read gave all its reviews and comments, and one the batch gave nothing for (a
batch size of 0, a query that failed) is read by its number (one REST read). A pull request whose
head, review label or state has changed since the listing by the time its slice is read (a push
during the run), or that cannot be read again, is left to the next run (`#N: left to the next run
(its head moved to <head7> since this run listed it)`); no pull request is decided on the head the
listing gave. The listing reads every label of a pull request: past its first 50, the rest by REST
(one read more for such a pull request), so that a pull request with many labels is not found moved
on every run. The rounds of the pull requests the listing does not show (closed ones) are closed
before the first slice, so that a run cut off later has closed them; after the last slice the
aggregates are labelled and the checks of accepted texts filed. The pull requests due a check of
their text are read again first, in one batch: one whose head moved since its slice was read gets no
check for the head it left (`#N: text not checked (its head moved to <head7> since its slice was
read)`). A pull request that cannot wait for the next run gets its rounds from `board sync
--reviews-only --pr N` (below).

A review nobody has taken is closed as `superseded` (set
done, with a comment `Superseded: #N is at <head7>` or `Closed: #N is closed`) when its pull request
moves on or closes; a claimed or submitted one finishes. The log reads `#N: PRREVIEW-<Leaf>~1
created`, `#N: PRREVIEW-<Leaf>~1 superseded`, `#N: ai-found-no-errors added (...)`, `#N: ai-found-no-errors removed
(head moved)`. A head that moved without changing the roadmap folders is not such a move
(`carry_unchanged`, below). The `superseded` label goes on with `state:done`, in one write; a round
whose issue could then not be closed is said so (`#N: PRREVIEW-<Leaf>~1 set done, not closed (...)`), and
the next run reads its issue by number and closes it while it is open, `state:done` and `superseded`
(`#N: PRREVIEW-<Leaf>~1 closed (set done as superseded by an earlier run)`); an issue that reads closed is
left as it is, with no second comment. A round of a closed pull request that cannot be read or closed holds
up no other round, nor the slices.

A head already reviewed gets a further round in four cases only. The first two are read from the
answered record of the reply on the pull request. A review that did not accept and was answered without moving the
head (the record names the reviewed head: a dispute) gets one more round, a full review by another
worker (`dispute_rereview`). When the answer to that second review rewrote the pull request's title
or description (`repair_text`; its record then carries `"text": true`), the head gets one check
round (`text_rereview`, with `rereview`, `previous_head` equal to the head and `previous_job` the
second review): an incremental re-review of an unchanged folder whose brief says that the title and
description are what changed. After that the head is settled, whatever the check round finds, until
it moves or the fourth case applies.

The third is a check of an accepted head's text. A review records in its verdict the digest of the
pull request's text it read (`text`, `summary.text_digest`: the title, the `roadmap-summary` block and
the description's prose, whitespace folded; the other generated blocks, the markers and the
attribution line are left out, so a tool that rewrites the dependency task list or the merge order
changes nothing; of the description, only the first `prompts.QUOTE_LIMIT` characters the review's
`pull-request.md` quotes, so a digest never stands for text no review was shown; a generated block that
crosses that cut is still left out whole). A review reads the text against its own folder's change only, so each roadmap
folder of an accepted pull request is checked on its own, against the head reviewed for it: the
current head, or the earlier head the acceptance comes from (`carry_accept`, `carry_unchanged`,
`carry_unchanged_folders`, or a P3-only repair), kept as the head of the review that established that
acceptance (`intake.acceptance_sources` for a head that only moved: the accepted earlier head itself,
the head a carried chain leads back to, or the folder's latest review for a P3-only settlement, never a
later review of other files; a carried chain that ends at a head P3-only repairs settled resolves, folder
by folder, to the review that settled it, `intake.reviewed_heads_at`). A folder
whose latest verdict (the later of the current head's latest review and that head's: an older review of
the current head, such as one a reset of the branch brings back, never stands in for the review the
acceptance comes from) records a digest other than the
current text's, or none (the review predates the record), gets one check round at the current head (`text_check`, with the digest
as `text_digest`, `rereview` and `previous_head` the head its latest review read): an incremental
re-review whose brief says the files are unchanged and asks for step 8, the text against the change.
What a round read is the digest its verdict records (the worker fetches the text when the round
starts), not the one it was filed for, so a text changed before the worker took it is checked again;
only when that latest verdict records none and is itself a check filed for the current text (it
finished on a worker of an older build) does it count for that text, so it is not filed on every
run; an older check never overrides a newer verdict's digest. A check that asks for a correction
answered without a push gets the second case's check round of the rewrite, as a second review would;
the rounds of the head before the latest check do not count against it, and each folder's answer is
matched to that folder's review, whose answering worker is the one that may not take the round
(`intake.answer_worker`, by the review answered, whatever head the reply names); a check of the text
likewise excludes the worker that answered the folder's latest review (a P3-only repair of its text,
under `carry_minor`), whoever answered the other folders and whether or not the head has only moved
since. A check that does not accept ends an acceptance carried to the head
(`carry_accept`, like `carry_unchanged`): the label comes off at the next sync even when the
reviewing worker could not take it off. A check waiting at a head whose folders an
earlier head settles is not superseded: what it checks is the text. These rounds come after the others of a run, at most `text_per_run` of `per_run` (with `label_waits_for_checks`, at least one a run, beyond `per_run` when the others took it all),
least deep in the dependency graph first (`intake.dependency_depths`): a pull request that waits for
nothing (without the `dependency_label`, or, when that is empty, whose description names no open pull
request), then those that wait only for such, and so on; then `awaiting-review` before the rest,
non-drafts before drafts, and the oldest first. The titles and descriptions are read for the run in
batches (`prbatch.pull_texts`). The log reads `#N: PRREVIEW-<Leaf>~k created (a check of its title and
description: changed since its review; dependency depth 0)`. While a folder is due its check, or a check
is under way, the pull request does not carry the label (`label_waits_for_checks`, "The label waits for
the reviews still to come" below).

**A supplier that merged after the acceptance** (`[prreview] supplier_checks`, off by default). An
accepted folder is not read again when a roadmap it declares supplier gaps against reaches the base
branch: its files did not change, so its acceptance carries, while what it says of the supplier (the
contracts, the section numbers, what `Suggested.lean` calls not statable for want of the supplier's
carriers) was written against a design. With the setting on:

- Every round filed for a folder is filed with the suppliers of its gaps (the `gaps` of
  `design/plan.json` on the board's main, `intake.gap_suppliers`) that are on the base branch at that
  moment, as `suppliers_read`, and its brief has it read what the folder says of them in the mode the
  lane then runs it in (`lanes.prreview.supplier_scope`): a full review and a review of the change
  against the base read all of them, the second being told that those passages are changed text; an
  incremental re-review reads what changed since the round it follows, and is told to read as well
  the suppliers that round's verdict does not record (`supplier_check`).
- The worker that runs the round records them in its verdict (`suppliers_read`,
  `lanes.prreview.supplier_record`, written by the worker and never taken from the agent), and only
  that record counts. A worker whose build predates it runs the round on a brief that names no
  supplier and records none, so during a rolling upgrade a supplier check it finishes leaves the
  supplier due.
- An accepted folder is due for the check round above when a gap supplier on the base branch has no
  such record at the head its acceptance comes from or at the head now (`intake.suppliers_due`): the
  supplier merged after those rounds were filed, or they predate the record. Only a finished round's
  record counts: one closed by hand before it ran, or closed as superseded, read nothing. A round of
  another head never counts, so a head that restores the files of an earlier acceptance is checked
  again. The round carries `supplier_check` besides `text_check`.

These rounds count within `text_per_run` and are filed in the same order; the plans are read in one
batched pass a run, and a plan GitHub does not serve leaves the folder as it is for the run. The log
reads `#N: PRREVIEW-<Leaf>~k created (a check against a supplier now on main: <Supplier>; dependency
depth 0)`. A folder whose rounds have no record is due once for each supplier already on the base
branch. (2026-11-13: QuasiregularMaps was accepted two days before its only gap supplier merged, and
merged eight days later still saying its definitions could not be stated without it.)

The fourth needs no record: a title or description that is not the text the head's latest review read,
when that review does not accept (`intake.text_moved`: the verdict's `text` against the digest of the
text now). An author outside the worker pool leaves no answered record and answers a review of the text
by correcting the description, with no push; before 2026-11-17 such a correction was never read and the
pull request stayed unapproved. The head gets the second case's check round (`text_rereview`, with the
digest as `text_digest`), whether it was reviewed once or twice, and again for each later text, up to
`intake.TEXT_ROUNDS` (3) such rounds at one head counted from its latest check; then it is settled until
it moves, and the run says so (`#N: no round is due at <head7> ...`). A verdict of an older build, which
records no digest, files nothing. The texts of the open pull requests are read in one batch, the one the
checks of accepted heads' texts use.

**Passes before the final review.** With `[prreview] pre_passes` the first rounds of a roadmap folder of a
pull request the pool repairs are passes on `pre_model` (a model that may also write the roadmaps and the
repairs): each is an ordinary review that ends with its repair, pinned to that model
(`requires_agent`, `requires_model`; its inputs say `pre`), and it never decides the label. Its verdict is
read as `passed` where it accepts and without the record of a P3-only repair (`intake.pass_verdict`), so
nothing is labelled, settled or carried on it, and the lane leaves the label alone and says in its comment
that the final review follows. When a pass leaves the head where it was (it asked for nothing, or its points
were answered without a push), or after `pre_passes` of them, the next round is the final review: a full
review on the lane's review models, which alone decides `label`. On a pull request with several roadmap
folders the head also moves when another folder is repaired or the base branch is merged; with
`carry_unchanged_folders`, a folder whose latest pass asked for nothing and which still holds the files
that pass read gets its final review at the new head, not another pass (`intake.passed_folders`). Once a review model has reviewed a folder
every later round of it is final (`intake.review_stage`), so pull requests reviewed before the setting was
turned on are unchanged; another author's pull request gets no pass, since nobody repairs it between the two
reviewers. A worker takes passes when it runs the pass model on the `prreview` lane (`--model`); a review
an operator files by hand at an accepted head (inputs `operator_check`) is not closed as superseded.

| Key | Default | Meaning |
| --- | --- | --- |
| `enabled` | `false` | file and retire review jobs and keep the label (nothing is read while off) |
| `label` | `"ai-found-no-errors"` | the label an accepted head carries on the content repository |
| `dependency_label` | `""` | the label `roadmaps dependency-labels` keeps when given no `--label` (below); `board sync` does not touch it |
| `approval_label` | `""` | the label the same run keeps on an accepted pull request that needs only a human approval, when given no `--approval-label` (below); empty: none |
| `scope_label` | `""` | the label a review puts on a pull request whose roadmap its `Scope:` line flags as possibly out of scope (for example `possibly-out-of-scope`; "A roadmap possibly out of scope", below); the worker never takes it off nor puts it back once someone has, and the approval label is never on a pull request that carries it. Set, it is also the scope gate ("The scope gate", below): a review stops at a failed check of scope and fit, and no review work is done for a pull request that carries the label; empty: no gate and no label (the comment still opens with the warning) |
| `scope_decisions` | `[]` | the maintainers' recorded decisions on scope, one string each, in plain sentences ("Recorded scope decisions", below): every review that checks scope reads them, numbered, and a test whose failure one covers is met (no flag, no stop, no label; the `Scope:` line says `in scope by a maintainers' decision`); the text is public; an entry that is not a non-empty string is a configuration error; empty: no decision, and every brief reads as without the setting |
| `pinned_packages` | `{ TauCeti = "TauCeti", Mathlib = "mathlib" }` | the library packages whose pins a pull request's imports are checked against before the approval label stands, and by `roadmaps stale-imports` (the approval label, below): root module name -> the package's name in `lake-manifest.json`; an import of any other root is not checked; `{}`: none is |
| `per_run` | `3` | new review jobs (one per roadmap folder) per `board sync` run, the pull requests whose rounds are due first, the most recently pushed first (above) |
| `text_per_run` | `10` | of those, check rounds of an accepted head's title and description that its review did not read (above), filed last, least deep in the dependency graph first; `0` files none |
| `supplier_checks` | `false` | a roadmap folder of an accepted pull request that declares supplier gaps gets one check round (within `text_per_run`) when the supplier of a gap has reached the base branch and no review of the folder read it there (below) |
| `label_waits_for_checks` | `true` | `label` is on only when nothing of the pull request is still to be reviewed: off an accepted pull request, with the approval label, while a review round of it is under way or one of its folders is due such a check of the text, and only a run of `board sync` that can label the content repository puts it on (no lane does); the checks get at least one place a run. The wait does not apply to a head a human approved, `operator_prs`, or with `text_per_run` or `per_run` 0, though a carried record still counts there on an unlabelled pull request whose folders' latest reviews settle it. Before switching it off, pause the checks until no pull request waits ("The label waits for the reviews still to come", below); `false`: the label follows the acceptance alone |
| `pre_passes` | `0` | passes before the final review of a pull request the pool repairs (below); `0`: none |
| `pre_agent`, `pre_model` | `"claude"`, `""` | the family and the model the passes run on; `pre_model` is required with `pre_passes` |
| `authors` | `[]` | only these authors' pull requests (empty: everyone's) |
| `skip_authors` | `[]` | never these authors' pull requests |
| `operator_prs` | `[]` | pull request numbers whose review rounds an operator files by hand (a serial chain over a many-folder pull request); `board sync` files none for them |
| `handed_over_prs` | `[]` | pull request numbers an operator handed to the maintainers without the acceptance label (they merge it on their own reading): the approval label is on them until an approving review stands, `board sync` takes `awaiting-author` off them and files no gate round for them (the approval label, below) |
| `aggregate_prs` | `[]` | aggregate pull requests: each carries, to merge in one piece, roadmap folders that other open pull requests (its members) add and are reviewed in. An aggregate is left out of everything done roadmap by roadmap (no review round, no overlap fact, no merge-order link, no layout request), and carries `label` exactly when every roadmap folder it adds holds, at its head, the files a member holds at a head the AI review accepts (with `label_waits_for_checks`, a member whose own label waits for its reviews to come does not count); while a member's review is being finished the aggregate's label is left as it is (with `label_waits_for_checks`, where the member's label waits, the aggregate's comes off: the member waits for its reviews to come). While the aggregate is accepted, the intake keeps on it a housekeeping note that records the git tree of each folder (`tauceti-roadmap-aggregate`): a folder that no other open pull request carries stays accepted while it holds recorded files, so the members can be closed once the aggregate is accepted. Only records by the pool, the maintainers and the listed comment reviewers count. A folder that changes after its member is closed is covered again only through a pull request of its own (reopen the member, or open a new one). The index of open roadmap pull requests keeps the aggregates apart (`aggregates`, never in `prs`), with their heads in its mirror, so that a roadmap whose member was closed in the aggregate's favour is still found: `roadmaps list` lists each aggregate after the pull requests, with the roadmaps it alone carries marked `(only here)`, and `roadmaps grep`, `show` (`--pr` the aggregate's number too) and `resolve` read such a roadmap at the aggregate's head, labelled `#N (aggregate)`. A brief says so when the index has an aggregate, so that a reviewer reads such a supplier there instead of reporting it as existing nowhere; merge order, dependency checks, overlap facts and labels still leave aggregates out |
| `late_authors` | `[]` | authors whose pull requests' reviews a worker takes only after every other job it could take |
| `late_except` | `[]` | pull request numbers of those authors that keep their ordinary place (the ones other roadmaps wait for) |
| `parent_roadmaps` | `[]` | roadmap folders that carry sub-roadmaps below them yet are roadmaps in their own right: their README stays under review instead of being read as a family index |
| `library_search` | `true` | before a PR review, ask Loogle and LeanSearch about every declaration of the roadmap's `Suggested.lean` and hand the reviewer `scratch/library-matches.md` (leads for targets Mathlib or Tau Ceti already prove under another name) |
| `library_main` | `true` | before a PR review, compare the tree of the library's main branch with the pinned tree (two reads of the Git tree API, kept in the state directory by commit; a pin that is not a full commit ID skips it) and hand the reviewer `scratch/library-main.md`: the directories that hold files the pin lacks under a proper name the README uses. What main provides past the pin is reported for the human reviewers, never as a finding against the pinned text |
| `max_folders` | `10` | a pull request editing more roadmap folders than this is a chore and not reviewed, unless it adds the README.md of every one of them |
| `small_change_lines` | `150` | a re-review whose folder changed by at most this many lines (insertions plus deletions) since the head the previous review read is incremental |
| `diff_cap_lines` | `2000` | lines of the folder's diff since that head the reviewer gets in `changes.md` |
| `review_changes_of_merged` | `false` | a review that is not incremental, of a roadmap folder whose `README.md` is on the pull request's base branch, reviews the change instead of the whole folder (below): `changes.md` holds the folder's change since the merge base, every passage it adds or changes and every untouched passage it affects is reviewed, and a defect in other untouched text is a non-blocking remark (`Untouched text: …`) for a separate pull request, which a repair leaves alone, in an incremental re-review of such a folder too; off: a review that is not incremental is full, and an incremental re-review has no such rule |
| `carry_minor` | `false` | an acceptance with small corrections applies them in one small commit on a pool author's pull request (and, in reviews before 2026-11-18, a review whose every finding is P3 ended with its repair): no further review of that folder is filed for the repaired head, and the pull request is labelled once every folder is settled (below) |
| `carry_unchanged` | `true` | a head that moved without changing the pull request's roadmap folders (a rebase, a merge of the base branch) keeps the acceptance of the head it came from: the label stays and no review of the new head is filed (below) |
| `carry_unchanged_folders` | `true` | the same folder by folder, on a pull request with several roadmap folders: a folder whose latest review settled the files it still holds is not reviewed again when another folder's repair moves the head, and counts as accepted there; a waiting round of a folder whose files did not change stays on the board (below) |
| `carry_layout` | `true` | with the two above, a roadmap folder whose README only had its top-level sections reordered, every other file unchanged, holds the same files: the acceptance carries however many lines moved, and the pull request gets one housekeeping note (below); with `tags_only`, so does one whose README only gained or moved anchors of section tags |
| `tags_only` | `false` | section tags understood: a folder whose whole change against the merge base is anchors of section tags is not reviewed (above), an acceptance carries across such a change (kind `tags`, with `carry_layout`), and the overlap report takes such a head as no revision; off, none of the three runs and none of their reads is made |
| `defer_outside` | `false` | a repair may settle a finding as `outside this folder: <where>`; the review's verdict records it and later reviews of the folder do not raise it again (below) |
| `repair_pool` | `true` | a review that asks for changes on a pool author's pull request, by a pool operator, repairs it in the same job |
| `repair_models` | `{}` | the model such a repair runs on, by the model that reviewed: `{ fable = "claude-opus-5-5" }` has a worker reviewing with `fable` run the repair with `claude-opus-5-5` (a model of the same agent; the usage record names the model that ran). A reviewing model that is not listed repairs with itself |
| `repair_text` | `true` | such a repair also answers the findings about the pull request's title and description, and puts right what its own change makes wrong in them: the agent writes the corrected text and the worker puts it on the pull request, keeping the generated blocks and markers; a finding about the summary block is answered by a new text for the block |
| `repair_index` | `true` | such a repair of a nested roadmap may also edit the family's `README.md`, when the pull request itself changes that file, for findings about what the index says of the roadmap reviewed |
| `statement_hygiene` | `true` | the push gate's statement-hygiene scan of Suggested.lean (count `statement-hygiene`; every push gate and `tauceti-roadmap gate` run it): `Nonempty`/`∃` isomorphism headlines, choice in data, `letI`/`haveI` in signatures, `[Fintype k]` beside `[Field k]`, `ULift`, instance removals, `HEq`/`cast`/`eqToHom` conclusions (P3), duplicate statements (P2); each hit names its line, severity and repair, and a review reports it as a finding |
| `repair_merges_base` | `true` | a repair of a pool author's pull request (`repair_pool`) first merges the base branch into the pull request's branch when the branch's Lake pins (manifest, toolchain, lakefile) are behind it and the branch changed none of them itself; a merge that conflicts is not made |
| `fingerprint_report` | `true` | each review job runs the content repository's fingerprint check on the merge of its head with the base and gives the reviewer the changes of the folder's units with what the pull request's record says of each and what the check reads of it, and a step of the brief that checks each `editorial` against the text ("The review reads the kinds", above); a check that cannot be made is one line of the brief, never a failure of the review; `false`: no check, no report and no step, and nothing else changes (the pull request's own record is no change outside its folders either way) |
| `repair_record` | `true` | with `fingerprint_report`: after a review's repair that changed the text of units of the folder which the pull request's own fingerprint-change record classified at the head reviewed, or which the pull request had left as the base has them, the repair agent gives each such unit its kind in one more short run and the worker rewrites the record from those kinds, in a commit of its own on the repair; a record that cannot be brought up to date is left as it is and the repair's reply says so; off: a repair leaves the record alone |

The review runs on the review models: `[agents.lanes.prreview]` pins them, and without that table the
lane uses `[agents.lanes.review]`'s. For example

```toml
[prreview]
enabled = true

[agents.lanes.prreview]
codex_model = "gpt-6-astra"
claude_model = "fable"
```

The lane reviews one roadmap folder. It checks the head the job names out read-only, runs the push
gate on that folder with the targeted build of its Suggested module (`TauCetiRoadmap.<folder,
dotted>.Suggested`; a nested roadmap may share its family's `metadata.toml`), and gives the agent the
gate's result and the pull request's title and description as data, followed by the folder's change
against the pull request's base (whether the roadmap is on the base, the diffstat, the headings
and Lean declarations the change removes and adds, and, for a roadmap on the base, the layers of its
README at the merge base that the head lacks or retitles, read by id as the progress tools read them,
with the command that prints that README: `layers_section`). A roadmap on main is also the record of
what the library contains (`prompts/sections/record.md`): the reviewer compares the README at the
merge base with the head layer by layer and item by item, and a layer or item the head removes, a
layer id given another subject, or a completed item reduced to a declaration name is a finding (P1)
whose repair is to restore it under its id with its statement; "the pinned Tau Ceti already proves
this target" is no duplication finding for the roadmap's own item, whose repair is to name the
declaration in it (`*In Tau Ceti:* …`). The agent reviews the folder's
README and every Lean file in it (Suggested.lean and any `*Targets.lean`) as a package review does;
the pull request's other roadmap folders, a nested roadmap's family index files, and the index files
of a family that another of its folders is nested in, are named as its own, not as changes outside
the folder. It also reads the title and the description's prose
against that change and the head: a sentence the head contradicts, or a change a reader must know
of that the text leaves unstated (whether it adds a roadmap or revises one on main, sections removed or
renumbered, headline theorems or `Suggested.lean` declarations removed, a supplier added or dropped),
is a small correction. Generated blocks are outside that check. It writes its report (first line
`# Review of <Leaf> (pull request #N at <head7>)`, then `Folder: <path>/` for a nested roadmap) and
verdict (`packages/<Leaf>/reports/PRREVIEW-<Leaf>~k.md` and `.json`, the head, pull request and
`folder` named in the verdict).

A rule of the brief may leave a question to the project's human reviewers (whether a roadmap on main may
hand a layer to a new roadmap under new numbers, say). A review cannot waive such a rule, and until
it is told what they decided it finds the same thing in every round, and the folder never reaches the
label. `[prreview] decisions` tells it: a table from the pull request's number (written as a string)
to the sentences the human reviewers decided, for example

```toml
[prreview.decisions]
"3027" = ["Foo: its Layer 6 and sections 5.4 to 5.6 leave it and are Layers 0 to 4 of Bar, under new numbers; the human reviewers allow this move."]
```

Every review of that pull request quotes them as binding (`lanes.prreview.decisions_text`): what a
decision allows is not raised, the review checks that the head does what the decision says and no
more, says under "For the human reviewers" that it was applied, and accounts for an earlier finding
it settles as repaired. A decision excuses no mathematical error. Only the board's configuration
carries decisions: the description and the comments of a pull request are its author's text and
never count as one, so record a decision only when a human reviewer has taken it.

A review is a referee's report with three kinds of remark, numbered apart (`prompts/sections/remarks.md`):

- **findings** (`R01`… in the report, `F01`… in the comment; P1 or P2 only): what makes a stated
  result false or unsupported, or the plan unsound (a false theorem, a missing hypothesis, a wrong
  definition, a source that does not prove the claim, copied passages, a cycle or an upward
  supplier, a build failure, sorry'd data, a `set_option`, a Lean statement that does not say what
  the README says, private material, a file that does not belong, a change outside the folder),
  and any sentence that asserts false mathematics, wherever it stands (a Check, an example, a proof
  sketch, commentary): P2 when it is outside the stated results;
- **small corrections** (`C01`…): true, verified and minor slips that mislead a reader without
  touching a stated result and without asserting false mathematics (a wrong label, an out-of-date
  sentence of commentary, a stale description, a statement true by unfolding the definitions);
- **format notes** (`N01`…): form only (section order and shape, TeX, pull-request numbers and
  process words, heading style, namespaces, import style, a suggested Check, wording).

Findings alone decide the verdict: an acceptance has none and may list small corrections and format
notes; a P3 finding is refused (a point below the bar is a correction or a note). Each remark is
written as a referee would: the claim as its title, then why it matters, how the reviewer knows and
the smallest change, without field labels; no remark rests on a scanner's message; what could not be
verified goes under `## Questions for the author`; a repair never deletes the author's choices; the
README's shape, the order of its sections and the number of Checks are never findings and never
small corrections. A roadmap in the order used before the README-shape change (scope and supplier
contracts near the top) is not raised at all.

The worker's automatic checks are evidence, not findings. Every rule of the gate is classified in
`gates.RULE_KINDS` as substance (the build, the dependency check, sorry'd data and examples,
`set_option`, statement hygiene, private paths, the forbidden and dropped lists, changes outside the
folder, stray files, a dirty checkout, copied source material) or format (LaTeX and TeX, pull-request
numbers, process residue, round labels, long fences, layer and target ids, empty Lean sections, the
import rules, the line limit, the metadata rule, commit-pinned links, and names in code font that
`Suggested.lean` does not declare: those are proposed names, said so or declared, never deleted). The
reviewer's list of failed checks (`gate.md` in the scratch folder) gives each failed check in plain
words with its kind and its hits, and no label; the reviewer drops a false positive (and says so in
one line, `Automatic checks set aside as false positives: …`, for the operator), turns a real failure
of a substance rule into a finding or a small correction in its own words, and of a format rule into
a format note. The build failing or a real cycle or upward supplier is always a finding. Four checks
are held so (`HARD_CHECKS`), each with one plain name used alike in the list, the brief and the refusals:
"the targeted build", "the dependency check", "the section check" (its blocking lines) and, under
`supplier_gaps = "add"`, "the supplier-gap check". The list prints the name under the failed check,
before its hits, with what a real failure means. The lane refuses an acceptance at a head where one of
them failed unless a set-aside line names it (the refusal lists those it does not name); refuses a
set-aside line that names one that did not fail at this head (by design also where none failed: a line
that only mentions one of the names is refused, whatever the verdict), or that gives the names and nothing else
(no reason can be judged from its words; a line of names alone gives none); and reads only lines posted
as written (not in a fenced block, an HTML comment, a link reference definition or a quotation), each on
its own. A name mentioned
without setting the check aside ("the section check passed") still counts as named. A head whose
README.md or Suggested.lean the worker could not read as a regular file (missing, a symbolic link, not
a regular file) has the gate's `missing-files` alone: the list says that no other check ran, and the
lane refuses any acceptance there, with or without a set-aside line. The lane
refuses a report whose posted parts name a check's label (`prnum`, `readme-ids-missing`, "gate:
residue"), a file or folder of the worker, a job id or a local path, and asks for the sentence.
The worker's own pushes (ports, repairs) still pass every rule, form included.

The gate reads every file of the tree it checks through `gates.tree_file`, and so do the lanes for every
file of a pull request's head or snapshot and of their own worktree, the snapshots of other pull requests
included (`worktree_read`, `sibling_readmes`, `lake_pin`): each component below the tree is opened without
following a symbolic link, and only a regular file of at most 16 MiB is read. A file of the board checkout,
a job's folder or the content checkout is read the same way when it goes through `worktree_read` (a
package's README, Suggested.lean or manifest read by the shared tools of the lanes); the package lanes'
other reads of the board's package folder read it as it is. Whether a path is there is asked without
following a link wherever the gate and these lanes ask it: a link is there, whatever it points at. A
file that is not read is a problem in fixed words that name paths of the tree, never what a link points
at: under `missing-files` for README.md and Suggested.lean (then nothing else runs), under `metadata` for
the topic file, under `source-material` for any other file of the folder or a changed file outside it,
and in a lane a line of the round's log. A gate round on a head whose README.md is not a regular file
stops before its agent; a red-team pass with no finding on such a head is refused. A head whose pin file
is a link gets a pin of its own, never its target's; the operator's own Lake checkout is read as it is.

A README may carry section tags, which the roadmap repository's own tool assigns and checks
(`.github/scripts/section_tags.py`): an anchor `<a id="7k2qxm"></a>` glued to a unit's heading or
right after its bold label. Citations stay written by number. The worker copies that repository's
`strip_tags` (`sectiontags.py`, to be kept equal to it), which removes those anchors and nothing else,
and its parsers read the README without them: the gate (`scan_folder`, `readme_layers`,
`readme_targets`), the supplier graph, the overlap report and the resolver, the layout request, the
heading list of a review's change against the base, the red-team section passes and the report intake.
Every count and every line number is that of the untagged twin. The residue rule never counts a tag's
anchor, and the briefs say what a tag is and that agents never add, remove, alter, invent or move one.
What writes a README (`layout`, `overview`, the anchor repair) keeps every tag where it is; what shows a
diff or a file to a model or a person shows it as it is.

The worker posts one comment on the pull request per folder, in the posted layout (the section on
`reformat-reviews` below): the header lines (`🤖 AI review (<agent>, <model>) of <sha>`, then
``Verdict: APPROVE (roadmap `<Folder>`)`` (an acceptance), ``Verdict: CHANGES NEEDED (roadmap
`<Folder>`)`` or ``Verdict: REJECT (roadmap `<Folder>`)``, `<Folder>` being the folder under the
active directory (`RepresentationTheory/CompactGroups` for a nested one), and directly under it, on a
pull request with several roadmap folders, `This review covers one of the <N> roadmaps this pull
request changes; the pull request is accepted when each of them is.`; then `Reviewed head: <sha>`,
`Roadmap folder: <path>/`), the report's `**Summary.**`, the findings, small corrections, format
notes, questions for the author, questions for the human reviewers and source issues, one collapsed
block of what was checked, and the `tauceti-roadmap-prreview` marker. The adversarial table and the
provenance lines stay in the report on the board, where the lane checks them. Comments posted before
the verdict line named its roadmap read `Verdict: APPROVE` alone; every reader takes both forms.
An acceptance never reads as a review to answer; a review that asks for changes does, so on a pull
request the board manages it brings a gate round like any other review. Only the latest AI review of
each roadmap folder can wait for an answer (`replies.unanswered`; the folder is the one the marker's
job names, else the `Roadmap folder:` line's): an earlier review of that folder is settled by the
later one, but an acceptance of one folder settles nothing of another's, so a pull request whose
other folders' reviews ask for changes stays `awaiting-author` until they are answered. A review
without the marker counts for every folder, as before. A pull request whose author
is the worker's operator is left to another operator, except under `[review] separation = "agent"`.

A re-review of a repaired head (`rereview`) comes first: a worker takes it before every first
review, within the PRREVIEW stage (the stage order and `[board] human_first` are unchanged). The
worker reads the head the previous review read (fetched when the checkout lacks it) and writes
`changes.md` in the job's scratch folder: the folder's `git diff --stat` since that head, its diff
cut at `diff_cap_lines` (with a note naming the command that shows the rest), and the names of the
files changed outside the folder. When the folder changed by at most `small_change_lines` lines and
the previous report is on the board's main, the review is incremental: the agent does not redo the
full review but checks the updates. It accounts for every finding of the previous report under
`## Previous findings` (`- R01 — repaired | partly repaired | not repaired: <passage>`; a repair
that introduced a problem is a new finding), reviews in full only the passages the diff adds or
changes and what cites or depends on them (names, section numbers, suppliers, the Lean statements
touched), runs the automatic checks and the elaboration, carries the previous report's adversarial
rows for the statements left untouched and adds rows for every changed one, and accepts when no
finding remains, its verdict notes saying `incremental re-review of <N> changed lines since <sha7>`.
The title and description are checked against the head in every re-review: a change makes them
wrong without touching them, so a stale sentence is a small correction. The worker refuses a report that leaves an earlier finding unaccounted for
(`incremental re-review: finding R03 of the previous report is not accounted for`). Every other
rule of the report and the verdict is that of a full review. A larger change, a previous head that
cannot be read, or a previous report not on the board yet gives a full review, with `changes.md`
offered as context. The first line of an incremental re-review's comment ends `(incremental re-review
since <sha7>)`, and every review's marker carries `mode`: `incremental`, `change` or `full`.

With `review_changes_of_merged` (off by default), a review that would be full, of a roadmap folder
that is on the pull request's base branch (that branch, as the job's worktree knows it, has the
folder's `README.md`), is a review of the change instead (`mode` `change`): the text on the base
branch was reviewed and accepted when it merged, so a short change to a long merged roadmap is not
reviewed as the whole roadmap again. The worker reads the merge base of the head with the base branch
and writes `changes.md` as the folder's change since that commit (the same summary, diff and outside
files as above). The agent reviews in full every passage the change adds or changes (statements,
routes, citations, Lean declarations) and every untouched passage it affects (one that cites a
changed or removed section, depends on a changed statement, or is contradicted by the change); a
defect in other untouched text is not a finding but a small correction or format note whose title
begins `Untouched text:`, with its place, for a separate pull request. The whole folder is in the
worktree as context, and the automatic checks still cover all of it (a build failure, a cycle or an
upward supplier, or a blocking line of the section check, stays a finding wherever it lies). The report's summary opens with the review of the
change against the base branch, its number of changed lines and the merge base's short sha; its
verdict notes say `review of the change against <branch>: <N> changed lines since <sha7>`. A
re-review that is not incremental is such a review too, and first checks the previous findings
finding by finding, as a full review does. Everything else is a full review's: the rules of the
report, the acceptance and the label. A repair after such a review (`repair_pool`) leaves alone the
untouched text the `Untouched text:` remarks point at, and an acceptance whose only small corrections
are such remarks applies nothing (`carry_minor`). A roadmap the pull request adds gets a full review,
and a git failure while reading the base branch or the merge base gives a full review, never a failed
job. An incremental re-review stays incremental (`mode` `incremental`). When its folder is on the base
branch and the worker read the change since the merge base in that round, it keeps the rule on
untouched text: beside `changes.md` (the change since the previous head) the worker writes
`base-changes.md`, the folder's change since the merge base; the brief says that a remark on text the
pull request neither changes nor affects is an `Untouched text:` remark; and the repair and
`carry_minor` treat those remarks as after a review of the change. When that change could not be read,
it is a plain incremental re-review. A gate round that answers a review leaves an `Untouched text:`
remark alone too (its brief says so; a review's own repair goes by the review's mode). With the setting
on, the round's log says which mode it chose, whether an incremental re-review is one of a change, and
why a full review, or an incremental re-review, is not one (`review mode: full (… not compared with
origin/main: …)`, `review mode: incremental, not of a change (…)`).

With `carry_minor`, a review that accepts with small corrections ends the loop for its folder on a
pool author's pull request: the same job applies the corrections (the repair brief asks for them and
nothing else; format notes alone never push) in one commit of at most `small_change_lines` lines of
the folder (a larger one is not pushed, and the head reviewed keeps its acceptance and the label);
the verdict records `carried` with `corrections: true`, the reply says `This review accepted the
head; its small corrections are applied here …`, the label waits for that head rather than going on
the head reviewed and coming off again, and `board sync` settles the folder at the new head as below.
When a review asks for changes, its repair applies the small corrections and the format notes too.
The same record was written before 2026-11-18 for a review that found P3 points only, which still
reads as before. When such a repair
was pushed and answered (or answered without a change) and changed at most `small_change_lines`
lines of the folder, the worker writes `carried` into the review's verdict record: `from` (the head
reviewed), `head` (the head the repair left), `findings`, `lines`, `folders` (the pull request's
roadmap folders the push changed), `onto` (the head the repair was carried onto, when the pull
request moved meanwhile) and `outside` (the push changed a file outside those folders: a merge of
the base branch, a family index). The reply says so, opening with the outcome in bold and the head
it holds at (`**Outcome of the AI review: nothing is left open for this folder at …; this reply
supersedes the verdict line of the review above.** Every finding of this review is P3 and …, so no
further review of this folder is filed for this head.`), because no review comment follows such a
round and the thread's last verdict line would otherwise read as the review's standing. `board sync`
then counts the folder as
settled at `head`: it files no review of it there, and no dispute round when the answer changed
nothing. A folder settled at an earlier head (accepted there, or brought there by such a repair)
stays settled across the P3-only repairs of the pull request's other folders that list neither it
nor `outside`. The pull request gets `label` once every folder is settled at its head; the log line
reads `ai-found-no-errors added (every roadmap folder is settled at <sha7>: …)`. The repaired head is
checked by the repair's gate and not read again by a reviewer; a review with one P1 or P2 finding
is followed by a re-review as before, and so is any later push.

With `carry_unchanged`, a head that only moved keeps what the head it came from had. A rebase, a
merge of the base branch, or a push that touches only files outside the pull request's roadmap
folders leaves every one of those folders with the git tree it had, so what a review reads is byte
for byte what was accepted. `board sync` compares the tree of each roadmap folder at the new head
with its tree at the earlier heads that could have been accepted (the last three at which every
folder has a finished review, the heads P3-only repairs left under `carry_minor`, and on a labelled
pull request (with `label_waits_for_checks`, also an unlabelled one whose folders' latest reviews all
settle them) the heads its carried records name under `carry_accept`): one GraphQL query per pull
request whose head has no accepting review of its own. When all trees agree with an earlier head
that was accepted, the label stays (`ai-found-no-errors kept (the roadmap folders at <sha7> are those of
<sha7>, whose acceptance stands: the head only moved, no review filed)`), or is put back when an
earlier run took it off (`ai-found-no-errors added (the roadmap folders …)`), the reviews of the new head
that nobody took are closed as superseded, and none is filed. A finished review of the new head that
asks for changes stands, and a review of it that is under way is left to finish and decides for its
folder, while the other folders get no review. So does a folder's latest finished review when it read
these same files at another head and asked for changes: an acceptance is never carried past a later
review of the same files. A folder that differs at all (the base branch changed
a roadmap the pull request also edits, or the rebase resolved a conflict in it) is reviewed as any
new head is. When GitHub does not give the trees, nothing is changed in that run: the log reads
`ai-found-no-errors not checked (the roadmap folders at <sha7> could not be compared with those of an
earlier head)`, the label is left as it is and no review is filed. The build of the unchanged
folders on the new base is not read again by a reviewer: the content repository's own checks run on
the new head.

With `carry_unchanged_folders`, the same holds folder by folder. On a pull request with several
roadmap folders a repair of one folder moves the head for all of them. A folder whose latest
finished review settled it (accepted it, or under `carry_minor` found P3 points only and had its
repair) is compared, by git tree, with what that review read or left: when the folder holds the same
files at the new head, no review of it is filed there, and for the label it counts as accepted. Only
the folders whose files changed since their last review are read again, so the label comes when the
last of those is accepted (`ai-found-no-errors added (every roadmap folder at <sha7> holds the files its
last review settled)`), and a review of an unchanged folder that was filed for the new head and
not yet taken is closed as superseded. The review that counts for a folder is its latest finished one: a later
review that asked for changes is never passed over for an earlier acceptance, and a folder with a
review under way is left to that review. What this gives up is the second reading of an accepted
folder after a sibling folder changed: a citation from the accepted folder into the repaired one is
checked by the repaired folder's own review and by the gate, not by a new review of the accepted
folder. Set `carry_unchanged_folders = false` to have every folder reviewed at every head again. The
operator's own filing (`operator_prs`) should apply the same test: `intake.unchanged_folders`.

The same test keeps the rounds that are waiting. A review nobody has taken, filed for a head the pull
request has since left, stays on the board when its folder holds at the new head the files it held at
the head the job names: it is neither closed nor filed again, and `board sync` says `N reviews nobody
took kept at <sha7>`. A worker takes such a round and reviews the head the job names, as a review
under way when the head moves does, and the review counts at the new head by the rule above. A round
whose folder's files did change is closed as superseded and filed at the new head, as every round is
with the switch off. So is a round filed before a change outside the active directory, such as a merge
of the base branch: the repair of a review is never carried over such a move, so the round is filed
again at the head that has it. The pull request's own fingerprint-change record is no such change here
either: commits pushed on top of the head that add, edit or remove it, and change nothing else outside
the active directory, leave the waiting rounds on the board. That holds only for a record shown to be
the pull request's own, as for a carried repair: a regular file under its own name that the base
branch, the merge base and the project branch lack (so it needs `[project] branch`, and a base branch
that has the records folder), which GitHub's comparison of the two heads lists plainly, not renamed or
moved in from another place. Where the record differs and that is not shown (a branch rewritten, the
record's mode alone, a move of 300 files or more, the base branch, the merge base or the comparison
not given) the rounds are closed and filed again; where GitHub does not give a tree, they are left as
they are until the next run. Rounds
that read the pull request's text or an answer given at their head (`text_check`, `operator_check`,
`text_rereview`, `dispute_rereview`) belong to that head and are always closed when it moves.
Without this, a pull request of many roadmap folders has all its waiting rounds closed and filed again
at each repair of one folder, and no worker can take one in between.

With `carry_layout` (on by default), a folder whose README only had its top-level sections reordered
counts as holding the same files, for both rules above. The test is made on the two heads' files and
nothing else: the folder's entries at both heads agree except `README.md`, and the two READMEs hold the
same opening and the same `##` sections, each byte for byte, in another order
(`layout.section_permutation`; the blank lines between sections are not text). There is no limit on
the lines moved. Any other difference in the folder, a word in a section, a new section, a change to
`Suggested.lean`, is a change, and the folder is reviewed as before. With `tags_only` the two READMEs
are compared without the anchors of their section tags (`sectiontags.strip_tags`): a README that only
gained anchors, or had them moved with their units, holds the same files too, with no record needed (kind
`tags`: the log reads `up to the section tags of the README of Foo`, the note `only the section tags
of the README changed in Foo/ …`); a reordering that also added or moved anchors is a reordering, its
note saying "apart from its section tags". A README that lost a tag is a change. A pass that asked
for nothing keeps its folder's next round the final review across such a change of tags
(`passed_folders`). Without `tags_only` the READMEs are compared as they are. Three comparisons stay by git tree id: a round nobody took is closed and filed
again across a change of tags (`unmoved_rounds`, `PRReviewLane.folder_unmoved`: its repair is carried
onto the branch only when the folder holds the files it read), and an aggregate's folder that differs
from its member's in tags alone differs (`aggregate_state`). For the carried acceptance the comparison
costs reads only where an acceptance would otherwise be lost: it is made when a folder's tree differs
from that of an accepted (or settled) earlier head, with one GraphQL query for the folder entries and,
when only the README differs, one for the two READMEs; with `tags_only`, the review plan's rule (above)
asks it every run for the folders it reads. When the acceptance carries this way the log reads
`ai-found-no-errors kept (the roadmap folders at <sha7> are those of <sha7>, up to the order of the README
sections of Foo, whose acceptance stands: …)`, and `board sync` posts one housekeeping note on the pull
request (`Housekeeping at <sha7>: only the order of the README's sections changed in Foo/ since
<sha7>. …`, with a `tauceti-roadmap-layout` record), unless a comment already records that head (the
`layout` command posts the same note after its push). The note opens with a housekeeping prefix and
says that no further change is needed, so no reading of the timeline takes it for a review. A token
that cannot write to the content repository leaves it unposted and says so. Only an acceptance is
carried: the head of a pull request whose last review asked for changes is reviewed as any new head
is, since the records that settle a disputed or answered review are kept per head.

With `defer_outside`, the repair brief offers one more disposition, `outside this folder: <where
the change belongs>`, for a point that no edit of the files the repair may change can settle
(another roadmap's folder, another pull request, the library). The section begins with the
review's number for the finding (`F03:`). The worker enters each such finding in the review's
verdict record under `deferred` (`id` D01…, `severity`, `title`, `where`, `raised`: the job), after
those standing from the folder's previous review. Every later review of the folder is given the
list: it does not raise those findings again, does not count them against acceptance, and writes
one line each under `## Deferred findings` (`- D01 — stands` or `- D01 — resolved: …`); a finding
it does not call resolved stays in its own verdict's `deferred`. The record is the place to track
them: the latest `packages/<Name>/reports/PRREVIEW-<Name>~k.json` of a folder lists what is still
open, and `git grep -l '"deferred"' -- 'packages/*/reports/PRREVIEW-*.json'` on the board's main
finds the folders that have any.

On a pull request whose author is in `[roadmap] pool`, a review that asks for changes goes on to
repair it in the same job, so that no gate round waits in the queue for it, when `repair_pool` is
on, the worker's operator is in the pool too, and the run is not a dry run; a rejection or an
acceptance never does. The repair runs after the review's comment and before the board submission,
so the job stays claimed throughout, on the same worktree, with the gate lane's own steps: the
review comment just posted is the review to answer (`scratch/reviews.md`, and `answered.json` in the
job folder records its version), the agent runs on the `gate` brief and writes its report to
`repair-report.md` in the job folder (one `## H01 (…) — <disposition>` section per point, in the
gate brief's forms, and `outside this folder: <where>` under `defer_outside`), and the checks are
the gate lane's: the report's sections, no uncommitted change, the push gate with the targeted build
at the repaired head, the elaboration. The repair leaves no point to the operator: that is a gate
round's (see "Requests a gate round cannot carry out"); its brief says so, and a repair report with
an `operator` section fails its checks (the repair is then not pushed and the review stands, for a
gate round to answer).
The worker then pushes onto the pull request's branch in its head repository while it is still at
the head reviewed, posts the finding-by-finding reply (`Fixed in <sha7> (reply to the review): …`)
whose answered record names the review comment, the worker and the new head, and sets
awaiting-review. Each step is an effect of the job's record (`repair`, `content-push`,
`repair-text`, `repair-comment`), so an attempt that stopped part-way finishes without running the agent again,
pushing twice or replying twice.

A repair edits the roadmap folder, so a finding about the pull request's own text (a description of
an earlier head, a supplier it names that the roadmap no longer has, a stale build report, a title
that no longer names the change) used to come back round after round. With `repair_text` on, the
brief lets the agent answer such a finding, or put right a sentence its own repair makes false or a
change of its own the text leaves unstated, by writing `scratch/description.md`: a first line
`Title: <the title>`, a blank line, then the whole description as prose. The worker refuses a text
that is not in that form, is over 200 characters of title or 12000 of description, carries an HTML
comment, a path of the machine or an @-mention, or would read as a review; the refusal goes to the
repair's second pass like any failed check. For a description whose prose is already near or over
12000 characters the limit is that prose and 2000 more (`description_limit`; never more than
GitHub's 65536 leave beside the generated blocks), and the brief says that nothing of the present
text is to be shortened to make room: under the fixed limit, the repairs of a pull request of 92
folders, at 11,905 characters, each shortened what stood about other folders, and two at once
rewrote the same lines. After the push (or with no push, when the files needed
no change) and before the reply, the worker writes the title and the description onto the pull
request: the summary block when the description has one (it stays first), the agent's prose, then,
verbatim and in their order, every other generated block of the present
description (`<!-- name -->` … `<!-- /name -->`: a dependency task list, the merge-order paragraph),
every other HTML comment (the worker's marker) and, as the last line, the attribution line (the last
line of the prose when it opens with 🤖, wherever the blocks stand, and also when the agent copied it
into its own prose). Prose outside those blocks is replaced. A description whose prose is no longer the one the repair read (another
folder's repair rewrote it meanwhile, or the author did) gets the two changes merged, line by line,
and where both fall in one line (a paragraph is one line) sentence by sentence, keeping two sentences
added at the same place, the present description's first (`merged_prose`): on a pull request with
several roadmap folders the repairs of two folders often run at once, and each rewrites or adds its
own sentence. When both changed the same sentence the description is left as it is, since the
repair's text would undo the other change. That, like a write GitHub refuses, is noted (`title and
description not written: <why>`) and not retried; the files' repair and its reply stand. The
round's summary says `title and description rewritten` (or which of the two).

The summary block that opens a description (`<!-- roadmap-summary -->`, written once by
`tauceti-roadmap summary`) is the one generated block a repair may answer for, since nothing else
rewrites it as the head moves: for a finding about it the agent writes `scratch/summary.md`, the
block's three paragraphs under the headings of its kind, checked as `summary` checks its own (form,
length, forbidden content) and for a path of the machine or an @-mention; a refusal goes to the
second pass. The worker puts it in place of the present block in the same write as the description,
and also when the prose was left alone because it changed under the repair: the block stands apart
from what an author rewrites. The round's summary then names it (`summary rewritten`, `title,
description and summary rewritten`), and the reply's record carries `"text": true` as for a
rewritten description. A description with no summary block gets none from a repair.

A nested roadmap's entry in its family's index is read by the review with the roadmap. With
`repair_index` on, a repair may edit the family's `README.md` (never its other index files) when the
pull request itself changes that file, for findings about what the index says of the roadmap
reviewed, and commits it with the folder's files; the push gate already takes a family's index files
as the pull request's own, in the review of every folder of the pull request. An index the pull request does not change stays out of the repair's
reach, since every roadmap of the family shares it.

When the pull request's branch moved while the repair
ran, the repair is carried onto the new head if the move is not its own folder's: the branch only
gained commits, those change files under the roadmap directory only and none in the folder reviewed
(another folder of the same pull request, repaired by its own review), the repair's commits apply
on top of them unchanged, and the push gate passes there. The summary then reads `repaired at X on
top of Y`, and the reply says which head the review read and which the repair stands on. Any other
move (a merge of main, a rewritten branch, a change to the folder reviewed or to a file outside the
roadmaps) is not carried.

A review often finds that the branch pins an older Tau Ceti than main (a declaration the README
cites is not in the pinned revision yet, or one the roadmap restates has landed since) and asks for
a merge of main, which no repair of the roadmap folder can make. With `repair_merges_base` on, the
repair therefore starts, before its agent runs, by merging the base branch into the worktree, when
the pull request merges into the project branch, that branch changed a pin file (`lake-manifest.json`,
`lean-toolchain`, the lakefile) since the pull request's branch left it, and the pull request's
branch changed none itself. The worktree is relinked to the shared Lake packages of the new pin,
the brief tells the agent of the merge (a finding asking for it is answered by it, and a folder
that no longer builds against the newer pins is repaired), the repair's push gate takes the merge
commit as what the repair starts from, and the push carries the merge and the repair's commits
together, onto the head reviewed. The summary reads `repaired at X with main merged at M`, and the
reply says that the reviewed head's pins were behind and where main was merged. A merge that
conflicts is given up (`main does not merge into the branch without conflicts`) and the repair runs
on the branch as it is; a pull request stacked on another branch, or one that bumps a pin itself,
is never merged into. Such a repair is carried onto a moved head as above, from its merge commit:
the moved head must differ from it only in other roadmap folders (another folder's repair, which
made the same merge), and the repair's own commits go on top of it.

A repair that fails its checks, or whose push or reply is
refused (the author pushed meanwhile, a token without write access), is not pushed: the worktree
goes back to the head reviewed, the review is submitted as it is, and the round's summary ends
`repair not pushed: <why>` (`repair pushed, not answered: <why>` when only the reply failed: the
review then stays unanswered and the next sync files a gate round for it). Whatever the repair agent changed in the board checkout is undone, so
the submission is the review's report and verdict only. While such a review is claimed, `board
sync` files no gate round for the pull request (`#N: gate round deferred: review PRREVIEW-<Leaf>~k
is repairing`); if the review is still unanswered at a later sync with no review of the pull request
claimed, the gate round is filed as usual. The next review of the repaired head is another
worker's (`not_worker`).

The label means: for every roadmap folder of the pull request, the latest AI review of the current
head accepted it, and (with `label_waits_for_checks`, below) nothing of the pull request is still to
be reviewed. Without that setting the worker adds it when its review accepts the head the pull request
still has and the latest reviews of the other folders at that head (their verdicts on the board's main)
accept too; otherwise its summary says `labelled later: N folders not yet accepted`. With it, where `board
sync` holds labels back (below), the worker adds none: its summary says `labelled later: board sync adds
ai-found-no-errors once no round of #N is under way or due`. It removes the label when its review blocks.
`board sync` applies the same rule: it adds the label when the last folder's verdict lands, and removes
it from a pull request one of whose folders no accepted review of the current head covers (the head
moved, a later review of that head blocks, a folder is not reviewed yet, the pull request is a chore, or
the label was added by hand); it leaves the label alone while a review of the current head is being
finished (with `label_waits_for_checks` it takes one that is on off). Verdicts are read only for a pull
request whose every folder has a finished review of its head, the most recent first, stopping at the
first that does not accept. A human still approves and merges; the AI never does, and the awaiting-author
and awaiting-review labels are left to the gate lane and `board sync`.

**The label waits for the reviews still to come** (`[prreview] label_waits_for_checks`, on by default).
A pull request of many roadmap folders carried the label and the approval label at its head, a
maintainer approved it, and minutes later a check of one folder's text, filed while the label was on,
asked for changes on lines a P3-only repair had written. So the label is on only when nothing of the
pull request is still to be reviewed: an accepted pull request (by any route: every folder accepted at
the head, `carry_accept`, `carry_minor`, `carry_unchanged`, `carry_unchanged_folders`, `carry_layout`,
section tags) does not get it, and loses it, while a review round of it is under way (available,
claimed or submitted, of whatever head; one of the current head being finished too) or one of its
roadmap folders is due a check of its title and description (the third case above, by the same test:
`intake.checks_due`). Only a run of `board sync` that can write the content repository's labels puts the
label on: a review lane that accepts leaves it to the sync, which knows whether another folder's check is
still due (a lane that labelled would have the next sync take the label off again while its own job is
still submitted, and both labels would be on meanwhile). The lane decides this on its own host's
`label_waits_for_checks` alone. A run that cannot take a waiting label off (a token that may not write
the content repository's labels, as a hosted run's) files no check of that pull request's text either
(`#N: ai-found-no-errors on <repo> not removed (...)`, then `#N: no check of its text filed
(ai-found-no-errors could not be taken off; left to a run that can)`): checks filed while the label is on
would run beside both labels. The approval label goes with the acceptance label when `[prreview] approval_label` names it
(`#N: <approval label> removed (ai-found-no-errors is off)`); one given on the command line alone
(`--approval-label`) waits for the next `dependency-labels` run. The checks of the text get at least
one place a run: when the other rounds have taken all of `per_run`, one check is filed beyond it, so that
the checks a label waits for are not put off for as long as other pull requests keep `per_run` full.

The log says what the label waits for when that changes, as for the other label lines: `#N:
ai-found-no-errors removed (waits: 3 roadmap folder(s) await a check of the title and description; 1
round under way)` in the run that takes it off, and, on a pull request that did not carry it,
`#N: ai-found-no-errors waits (...)` right after the first check of the wait that a run files for it
(nothing of the wait on the board before: no round of it under way, no check of its current head's
text). Every run also names, in one line, the pull requests whose label waits (`2 pull request(s)
without ai-found-no-errors wait for their review rounds: #12, #13`), as `N review job(s) wait` names the
rounds put off: that is the only line for a wait whose checks wait for room or an open gate round, or
for a wait for a round under way alone (an operator's round, a round of an earlier head). When the last
check accepts, the label goes on
in that run or the next, with no further round: a check is an incremental review of the head. An
acceptance carried to the head holds meanwhile: with the setting, `carry_accept` counts a carried record
on an unlabelled pull request too while the latest finished review of every folder settles it (it
accepted, or found P3 points only and had its repair), so its checks are filed and the wait files no
review of the carried head. A record that claims an acceptance past a later review that did not accept
counts on a labelled pull request only, as before. (A run that falls while a review of the head is
being finished decides nothing for the pull request, and may file a review of a folder the carried
repairs changed; that is so with the setting off too.)

The label waits only on the pull requests a check of the text is filed for, so that it never waits
for a check that will not come: a head a human has approved is labelled as before (no round is filed
for it, and the human has decided), and so is a pull request of `operator_prs` (the operator files its
rounds); with `text_per_run` or `per_run` 0 the label waits for nothing; a chore, a pull request whose
folders changed in their section tags only, and an author `authors` or `skip_authors` leave out get no
check either. An open gate round of the pull request puts its checks off, and the label with them, until
it closes. A round under way that no worker takes (an operator's round, one whose only eligible worker
is excluded) holds the label off for as long; the run's line keeps naming the pull request. A
pull request whose title and description could not be read keeps its label as it is for that run, on
or off (`#N: ai-found-no-errors not checked (its title and description could not be read)`, the one
line for it), unless a round of it is under way. The checks of a waiting pull request are filed in the
order above; a pull request with a check due does not carry the label (a run that cannot take it off
files no check for it), so no labelled one is served before it. An aggregate whose folders a waiting
member holds does not carry the label either (`#N: ai-found-no-errors removed (aggregate: Bar: #M holds
these files and waits for its reviews to come)`), whether that member's round is to be filed, available
or being finished. `false`: the label follows the acceptance alone, as before, and the lane labels.

Switching it on, off, and pausing it:

- The first run with the setting on (and after any edit of a title, summary block or prose, a tool
  rewriting summary blocks on many pull requests included) takes both labels off every labelled pull
  request with a folder due, at once, and files its checks a few at a time (`text_per_run` a run, the
  next ones of a pull request once its earlier ones are over). Read the log's `N roadmap folder(s) of
  accepted pull requests wait for a check of their text` beforehand: that backlog loses its labels.
- The setting needs a run of `board sync` that can write the content repository's labels (the host's
  own run, with the operator's token; a hosted run whose token writes to the board alone cannot). With
  it on, no lane labels: where no run of the sync can label, nothing labels, so set it `false` there.
- Run the review workers on the same build, with the same `label_waits_for_checks`, as every host whose
  `board sync` labels: a lane of an older build, or with the setting off, labels every accepting review,
  and a sync with it on takes the label off again while that review's job is submitted (two labelling
  syncs that differ in it undo each other the same way). The lane reads only that setting; the counts
  of the checks and `operator_prs` are the sync host's.
- Pausing the checks (`text_per_run = 0`, or `per_run = 0`), or listing a pull request in `operator_prs`,
  ends its wait: its label comes back on the acceptance it had, a carried one included, at the next run of
  a sync that can label, unless a review of its head is claimed or submitted then (that run decides
  nothing for it); then at the first such run after that review is done. A carried head in that case is
  named in the run's `... wait for their review rounds: #N` line while the checks are paused, and a run
  that falls while the review is claimed may file a review of a folder the carried repairs changed (as
  with the setting off).
- Switching the setting off, or installing a build without it, is not safe by itself: a carried
  acceptance (`carry_accept`) then counts only while the label is on, so a pull request whose label the
  wait took off loses that acceptance and has its carried head reviewed again. Nothing on GitHub or the
  board records why a label went off, and an older build would not read such a record. So:
  1. set `text_per_run = 0` in the configuration that the labelling host's `board sync` reads (its file
     or its overlay; a hosted run gives no label back);
  2. let that sync run until a run of it prints no `N pull request(s) without ai-found-no-errors wait for
     their review rounds: ...` line and no `#N: ai-found-no-errors on <repo> not added (...)` line: no
     pull request still waits then, and every label that waited is back (`#N: ai-found-no-errors added
     (...)`). A pull request a review of whose head is claimed or submitted stays named until the first
     run after that review is done, so this can take several runs;
  3. switch the setting off, or install the other build;
  4. set `text_per_run` back.

**A review that points out errors takes the label off** (the owner's rule of 2026-11-21: a pull request
that says the AI found no errors loses that label when a new review points out errors, until it is
fixed, whoever wrote the review). While a review or comment by someone other than the author's side
waits for an answer and points out errors, the label is off the pull request, whatever the AI reviews
say (`intake.errors_hold`). Such a review is one that waits for an answer by the reading that puts
`awaiting-author` on the pull requests the workers manage (`replies.unanswered`: a login of `[replies]
ignore_logins` or of this host's `[worker] held_logins`, an answerer's housekeeping note, a reply, an
approval and the author's own words never count), on any roadmap pull request the AI reviews cover, and
that

- is a GitHub review in state CHANGES_REQUESTED;
- is, or has, an inline comment that no later comment in its thread by the author's side answers; or
- states an error or asks for a correction in its own words: one of `[replies] error_cues` (default
  `incorrect`, `wrong`, `false`, `counterexample`, `does not hold`, `fails`, `missing hypothesis`,
  `missing hypotheses`, `please correct`, `please fix`, `please replace`, `reversed`, `typo`, `error`;
  whole words in any case, a plural or `-ly` ending allowed) in its prose (code spans, code blocks,
  quoted lines and HTML comments aside), once the negated forms are removed ("no errors", "found no
  error", "did not find any errors", "did not see anything wrong", "no issues", "without error",
  "nothing wrong", "is not wrong", "error-free", "Errors: none") and the mathematical terms "error term", "error bound", "error estimate" and "error
  function". `error_cues = []` leaves the state and the threads alone.

The text test is meant to be conservative. A review that says it found no errors and asks the author a
question keeps the label, and so does one that says it found no errors and lists gaps against the source
(what the source's definition mentions and the roadmap's does not) and asks whether an assumption could
go: a gap against a source is not an error of the text. Such a review still waits for an answer
(`awaiting-author`), as before. An inline comment of an approving review belongs to the approval.

Both steps of `board sync` and the review lane ask the same function with the same reviews, so none
undoes another: the pull-request step takes the acceptance label (and the approval label) off
(`#N: ai-found-no-errors removed (a review that points out errors waits for an answer: review-71 by
<login>, changes requested, and 2 more)`), the review step takes it off too (also while a review of the
head is being finished) and does not put it back (`#N: ai-found-no-errors not added (...)`, every run
while the head is accepted and the review waits), and the lane does not label an accepted head
(`not labelled ai-found-no-errors: ...` in its summary; one already on comes off). The reviews and the
rounds go on as if the label were there: an accepted head stays accepted and gets no new review, and on
a pull request the workers manage a gate round is filed for the review as for any other (on another
author's pull request, the author's own comment answers it, as it would `awaiting-author`).

The label comes back once the review is answered (a reply in reply form, a fix and its reply, or a
reply of the author's side that addresses the reviewer as `@login`, as for `awaiting-author`; a
change request or an inline thread a reply answers no longer holds it) and the AI reviews accept the
current head again, at the next `board sync`:

- answered without a push, the accepted head is still the head, and the label is back with no new
  review (`#N: ai-found-no-errors added (the AI review of <sha7> accepts it)`);
- answered by a push, the label waits for the new head's acceptance: its review (filed as for any new
  head), or an acceptance carried to it (a head that only moved, `carry_unchanged`; P3-only repairs,
  `carry_minor`; a carried record, `carry_accept`). With `carry_accept` a carried record counts on a
  pull request such a review may have taken the label off as on a labelled one (the worker keeps
  nothing between runs; it reads "may have" as "a review that points out errors, answered or not, is
  on the pull request, the board's own AI reviews aside"; with `label_waits_for_checks`, also on any
  pull request whose folders' latest finished reviews all settle them, labelled or not, an approved head
  and `operator_prs` included), so the acceptance of the repaired head comes back with the reply.

The review step reads the reviews, issue comments and inline comments of the open roadmap pull
requests for this in batches (`prbatch.PullReader`, GraphQL), the first time in a run that a pull
request needs them (one that carries the label, or one about to get it); a pull request GitHub did not
give them for keeps its label as it is and does not get it (`#N: reviews and comments not read (...)`).
The lane reads those of its own pull request when its review accepts.

**The dependency label.** `tauceti-roadmap roadmaps dependency-labels [--label NAME] [--approval-label NAME] [--yes]` (module
`deplabels`; the label defaults to `[prreview] dependency_label`; a dry run without `--yes`) keeps the
label on an open roadmap pull request exactly while it waits for another pull request, and takes it off
merged pull requests. Nothing is recorded between runs: each run fetches the head of every open pull
request that changes a file under the roadmap directories into the host's mirror
(`openroadmaps.refresh(force=True, any_file=True)`; a failed refresh writes nothing), reads every open
pull request's current description and the states (and, once closed, the added files) of the pull
requests the descriptions name (GraphQL batches), and computes, for each roadmap folder a pull request
touches (`deplabels.roadmap_folders`, by full path, so `Completed/Twin` and `TauCetiRoadmap/Twin` are
two: the folder of every README.md, Suggested.lean or metadata.toml it changes, and the deepest folder
holding a README.md above any other Lean file it changes; a PROGRESS.md or STATUS.md edit touches none),
`overlaps.dependency_record` at its head, from the README and every Lean file of the folder (a nested
roadmap's aside):

- `suppliers`: the roadmaps the README names as suppliers (as the dependency check reads it, file paths
  in code spans aside) and those its Lean files import (`import TauCetiRoadmap.<X>`; a namespace names
  none) that are not on main, with the open pull requests that add each, or none (a roadmap that exists
  nowhere waits too); the roadmaps the pull request carries itself never count;
- `revisions`: the open revisions whose numbering it cites (`overlaps.readme_facts`; an id the pull
  request's own revision of that roadmap defines is its own). A revision is read where its head has the
  roadmap (`overlaps.revisions`): at its merge base there, and on main there, or where main keeps the
  roadmap now when main has moved it to Completed/ since;
- `declared`: what its description declares (`declared_items`). First the structured block

  ```markdown
  <!-- depends-on -->
  **Depends on** (suppliers still open; they merge first):
  - [ ] #1126 AnalyticNumberTheoryPartI
  - [ ] PlanarTopology (no pull request yet)
  <!-- /depends-on -->
  ```

  where an unchecked item naming a roadmap not on main is a supplier (met once that roadmap is on main,
  whichever pull request brings it), any other unchecked item waits for its pull request, and a checked
  one is met; then the prose (`declared_dependencies`): the numbers after "depends on", "which merge
  first:", "merges after" or "after ... lands", the subject of "must merge first" or "merges before
  this pull request" ("#1125 and #1124 must merge first"), a chain ending in "→ this pull request", a
  list under "Depends on:", a "Stack." line; never a number after a negation ("does not depend on",
  "independent of"), about another pull request ("#22 depends on this pull request"), or after "merges
  before" ("it merges before #956": #956 waits for it) or "this pull request merges first". Nor does a
  clause that only states a condition or an alternative declare anything: from "if", "when", "whenever",
  "once", "in case", "unless", "whether", "whichever", "whoever", "either", "the one that" or a "should"
  that opens it, up to the next comma, semicolon or sentence end ("If #12 merges first, the rebase ...",
  "whichever merges second", "either #12 or #13"); nor the subject of what follows a condition about this
  pull request ("if this pull request merges first, #12 rewrites ..."). A number before the conditional
  word still counts ("#12 must merge first if the build is to pass").

A supplier the README names that the same README already names on main or at the merge base, or an id
of an open revision it already cites there, is not the pull request's to wait for (a pin bump of a
roadmap whose README names an open supplier waits for nothing), unless its Lean files import the
supplier or its description declares it. The same README is the folder's own, at its path; a folder new
at its path compares with nothing, unless the pull request moves a roadmap there
(`overlaps.rename_source`): the folder whose README.md GitHub's listing or `git diff -M` pairs with the
new one as renamed, or else the folder main holds under that name when the pull request removes its
README.md. A rename whose source neither names is no move. A new citation of another
id of the same revision still waits. A declared pull request is met once merged; one that added a
roadmap is met once that roadmap is on main, whichever pull request brought it. An open one added it
when no folder of that name held a README.md at its merge base, wherever main keeps the roadmap now (a
roadmap main has since moved to Completed/ was there all along); a closed one, when it added such a
README.md and removed none.

The dependency check rejects a supplier edge from a roadmap on main to an open one as UPWARD
(`depgraph.check_order`), and the remedy it asks of the author is to drop the edge, the newer roadmap
consuming the one on main if the two overlap. Until the edge is dropped, merging the pull request first
would leave main citing a roadmap it lacks, so a supplier not on main that the README or Lean of a
folder on main newly names is waited for like any other. The run also logs it for the author
(`#N: UPWARD: Name (on main) -> Supplier (#M); waited for until Supplier is on main or the edge is
dropped`). A citation main's README already makes is still not this pull request's to wait for, unless
its description declares it.

The label is added while one of those is outstanding and removed when none is. A pull request whose description, or the state of a
pull request its description names, GitHub did not give keeps its label (only GitHub's `HTTP 404` says
a number is no pull request). A carried acceptance, a description edited since the last review, a supplier opened
since, and a backlog never reviewed with this code are all read as they are now. `board sync` does not
manage the label. A run costs a fetch of the open heads (a fresh bare mirror on a new runner, about
140 MB) and a few dozen GraphQL queries, and takes about four minutes, so it suits a
workflow of the content repository that runs on every merged pull request and hourly, with a token that
may label its pull requests (TauCetiRoadmap's `dependency-labels.yml`).

**The approval label.** The same run keeps a second label when it is given one (`--approval-label`, else
`[prreview] approval_label`; neither: none): on an open roadmap pull request exactly while a human
approval is all that stands between it and a merge. That is: it carries the acceptance label
(`[prreview] label`, which with `label_waits_for_checks` is off while a review round of the pull request
is under way or a check of its text is due) and not the label of a review its author has yet to answer (`[replies]
awaiting_author`), nor the label of a review that flagged its scope (`[prreview] scope_label`), it waits for nothing by the reading above (and every answer that reading needs
came), it is no draft, no approving review stands and no reviewer requests changes, it is not in the
merge queue, it does not conflict with its base branch, and its Lean files import no library module that
the pins of its merge lack ("Imports the pins lack", below). The first two are read from the run's own
index and dependency records, the imports from the mirror; the rest is read afresh for the pull requests
those admit
(`deplabels.merge_states`, one GraphQL query per 40). GitHub computes whether a pull request merges
only when asked, so an `UNKNOWN` is read again, three readings in all, five seconds apart; one still
unknown, or a pull request GitHub gave no answer for, keeps the label as it is (`#N: <label> left as it
is (GitHub has not said whether it merges)`). The log reads `#N: <label> added (ai-found-no-errors,
waits for nothing, and no approving review yet)` and `#N: <label> removed (it is approved)`, `(it waits
for another pull request)`, `(it does not carry ai-found-no-errors)`, `(it carries awaiting-author)`,
`(it carries <scope label>)`, `(it is a draft)`, `(a reviewer
requests changes)`, `(it is in the merge queue)`, `(it conflicts with its base branch)` or `(merged)`.
The label follows the acceptance label and the dependency label with the delay of one run: a head
accepted or approved between two runs is relabelled at the next. Two removals do not wait: `board
sync` takes the label off in the write that puts `awaiting-author` on a pull request, and in the
write that takes the acceptance label off (`#N: <label> removed (ai-found-no-errors is off)`); it
never adds it. Create the label on the content repository beforehand to give it a colour and a
description.

**A red section check.** The content repository's `sections` check run is not required for merging,
and it is from the last push: a citation of a supplier that has merged since is still red there. So
where the newest run of `[prreview] approval_check` (`sections` by default; empty turns this off)
failed on a pull request that is otherwise ready, the run makes the section and fingerprint checks
again, with the base branch's scripts, on the merge with the base branch as it is. The label comes
off, or is not added, while they fail there (`#N: <label> removed (its section check fails on main
(3 errors))`, `(its fingerprint record fails on main (115 changes unclassified, 3 problems with the
record))`, or, for a record file the check stops at, `(its fingerprint record cannot be read on
main: the check stopped at an error in it)`), and stays when they pass. Four merges are checked at
once, for eight minutes at most; one not reached, or whose check did not complete, keeps the label
as it is. Check runs GitHub did not give hold nothing back (`sections check not read, so it holds
nothing back: #N`).

**Imports the pins lack.** A pull request's `build` check is from its last push. When main's pin of a
library moves, the library renames or splits modules, and an open pull request whose Lean file still
imports the old name keeps its green check (2026-12-12: two pull requests importing
`TauCeti.Analysis.Complex.Herglotz`, which main's new Tau Ceti pin had made the directory `Herglotz/`,
carried the approval label, were approved, and failed the merge queue 19 times with `bad import`). So,
for the pull requests the rules above admit, and before GitHub is asked about their merge state, the run
reads (module `pinnedimports`):

- the Lean files the pull request adds or changes under the roadmap directories, at its head in the mirror;
- every module an import of theirs names, in code (`import X`, with `public`, `meta` and `all` as Lean's
  header allows them; a line inside a comment is no import), whose root `[prreview] pinned_packages` maps to
  a package of `lake-manifest.json` (default `{ TauCeti = "TauCeti", Mathlib = "mathlib" }`; a module of the
  repository itself, of Lean or of another package is not checked);
- the pins: the base branch's `lake-manifest.json`, or the pull request's own when it changes that file (a
  pin bump's imports follow its new pins). A pull request's own manifest is read only when its author is
  in `[roadmap] pool`, and only for its commits: each package must still come from the URL the base branch
  names. A manifest is the pull request's text, and without this anyone could make the host fetch a
  repository or a commit of their choosing. Any other pull request that changes the file is not checked;
- the `.lean` files of each such package at its pin. They are listed without the GitHub API: a fetch of
  that one commit without blobs, at depth 1, into a scratch repository under
  `<state>/library-modules/` that is removed after, then `git ls-tree`. The list is kept there, one file per
  package URL and commit (written under a temporary name and renamed), so a host fetches each pin once
  (Tau Ceti: about a second and 3 MB fetched, a 4 MB list; Mathlib: under a second, 0.5 MB); a run reads
  each list once. Only `https` URLs are fetched.

A pull request one of whose imports names a module whose file the package lacks is not ready: the label
is not added, and is removed where it stands (`#N: <label> removed (<file> imports <module>, which
<package> at <rev> does not have (and 2 more))`). One whose imports could not be checked (the manifest
not read, a package it does not pin, a module list not fetched: no network, say) keeps the label as it
is (`#N: <label> left as it is (its imports were not checked: ...)`), like an unanswered merge state.

`tauceti-roadmap roadmaps stale-imports [--pr N]` prints the same finding for every open roadmap pull
request (it refreshes the index as `dependency-labels` does, and writes no label): one line per missing
import, `#N author <file>: <module>: became a directory with Basic.lean, ... (<package> at <rev>)` or `...:
absent (...)`, a `#N: not checked (...)` line for a pull request with no answer, and a count. Run it after
a pin moves on main, and ask the authors it names to rebase onto the new pins.

**A pull request handed to the maintainers.** Sometimes the maintainers decide to merge a pull request
on their own reading, without waiting for the AI review to accept it (a family of roadmaps that many
contributors wait for, say). Listing its number in `[prreview] handed_over_prs` says so on the labels:
the run puts the approval label on it whatever else it carries or waits for (`#N: <label> added (handed
over by an operator: prreview.handed_over_prs)`) and takes it off only once an approving review stands
(`(it is approved)`) or it merges, except while it carries `[prreview] scope_label` (`(it carries <scope
label>)`): whether it belongs in the project comes first; `board sync` takes `awaiting-author` off it, writes no reply label,
files no gate round for its reviews (`#N <name>: handed over by an operator
(prreview.handed_over_prs)`), and leaves its approval label alone when the acceptance label goes. The
setting does not stop the review rounds (`operator_prs` does, for rounds the operator files) and gives
no acceptance label: what the reviews found stays on the pull request for whoever approves it. Take
the number out of the list to return the pull request to the ordinary rules.

**A roadmap possibly out of scope** (`[prreview] scope_label`). Every AI review states in its report's
`Scope:` line whether the roadmap is mainstream mathematics: its subject is mathematics, not physics,
chemistry, finance or another field, and its headline targets and central notions are stated in refereed
journals or by established academic publishers, whose venues the reviewer checked. A review in doubt
flags. A flag is a statement of fact for the maintainers, not a finding: it changes neither the verdict
nor the count of findings, so a review may accept a roadmap and flag it. The comment of a flagged review
opens, directly under its verdict line, with a GitHub warning block: `**Possibly out of scope.**`, the
reviewer's reason and evidence, and the sentence that a maintainer decides whether the roadmap belongs in
the project, that this is not a finding and does not change the verdict and, when `scope_label` is set,
that the label marks the pull request until then. With `scope_label` set, the lane that posts the review
puts the label on the pull request, through the same writer as the acceptance label (the review identity
of `[worker] review_token_command`, else the operator's token); the round's summary says `labelled <scope
label>`, `<scope label> kept`, `not labelled <scope label>: it was taken off #N before, and a maintainer
decides`, or `<scope label> not written (...)` when GitHub refused the write, which does not fail the
review (and nothing for a pull request by an author of the host's `[worker]
scope_decided_authors`, which it does not label). The worker never takes the label off. Only a
maintainer does, once they have decided that the
roadmap belongs; the worker reads the pull request's timeline before it labels, and a pull request from
which the label was ever taken off (an `unlabeled` event of it) is left alone by every later review,
flagged or not. While the label is on, the pull request does not get the approval label and loses it at
the next `roadmaps dependency-labels` run, handed over or not. The label must exist in the content
repository: create it there beforehand (for example `possibly-out-of-scope`, with a description saying
that a maintainer decides). Empty, the default: no label is written, and the comment still opens with the
warning.

**The scope gate.** With `[prreview] scope_label` set, and only then (there is no other switch: a board
without the label keeps the flag above and nothing more), a review checks scope and fit first and reviews
nothing else of a roadmap folder that fails the check. Step 0 of its brief makes the four tests above,
each with its evidence, and, for a pull request that edits a roadmap already on its base branch, of what
the pull request adds: a new section or target must be a statement the roadmap's subject needs and its
literature (or other refereed literature) states, so a lemma of the contributor's own devising attached
to an existing roadmap fails however correct, while corrections, repairs a review asked for and changes
that add no target pass. In doubt, the check fails. An incremental re-review, or a review of a change,
checks what its diff adds, and carries the earlier `Scope:` line when the diff adds no section, no target
and no source. A review that stops writes a short report: its first line, `**Verdict:** scope check`, the
`Scope:` line in its second form, the evidence in at most 200 words and `## For the human reviewers` with
the one question; its verdict file says `"status": "scope_check"` with no finding. Only that is owed: no
adversarial table, no `Source independence:` or `Research link:` line; a report with a `scope_check`
verdict and a first-form `Scope:` line, with a finding or a small correction, or without its verdict line
or its question, is refused (`PRReviewLane.scope_check_problems`, `Lane.provenance_problems`), and so is a
`scope_check` verdict where the gate is off or a maintainer has decided. The worker then posts one
comment: the usual first line, `Verdict: NOT REVIEWED — SCOPE CHECK NEEDED (roadmap `<Name>`)`, and the
warning with the reason and the sentences "This roadmap has not been reviewed. A maintainer decides
whether it belongs in the project; the review runs once the label `<scope label>` is removed."
(`prreviews.render_scope_check`; marker `"verdict": "scope_check", "scope": "flagged"`). It puts the
label on by the rules above, takes the acceptance label off when it is on, files no repair, and submits
the round, which the intake marks done like any other: a `scope_check` round asks for no fix and no gate
round, and the gate lane does not read its comment as a review to answer (`replies.is_review`). A pass
before the final review (`pre_passes`) that stops at the check posts nothing and labels nothing; the final
review, which reads its report as claims, makes the check itself and decides.

While a pull request carries the label, however it got there (a review that stopped, a maintainer, an
operator's sweep), `board sync` does no review work for it: it files no review round and no check of its
title and description (`#N: no round filed: it carries <scope label> (a maintainer decides its scope
first)`), closes its review rounds nobody took (`#N: PRREVIEW-<Leaf>~k superseded (it carries <scope
label>)`; rounds an operator files, `operator_check` and `operator_prs`, are left alone), files no gate
round for its reviews (`#N: gate round not filed: it carries <scope label> ...`), and keeps the
acceptance label off it, carried acceptance or not (`#N: ai-found-no-errors removed (it carries <scope
label>)`, the approval label with it). Rounds already under way finish; their acceptance does not put
the acceptance label on (`not labelled ai-found-no-errors: #N carries <scope label>`). A label added or
taken off between a run's listing and its slice's read leaves the pull request to the next run.

What a maintainer does with such a pull request: read the warning and the report, then either remove the
label, to have the roadmap reviewed, or close the pull request. Once the label is off (the pull request
does not carry it and its timeline has an `unlabeled` event of it), the scope is decided: the next run
files rounds as usual, a folder whose latest review of the head stopped at the scope check (or whose
rounds of the head were closed while the label was on) gets a full review (`#N: PRREVIEW-<Leaf>~k created
(a full review: a maintainer decided its scope)`), and every round of the pull request carries
`scope_decided`, whose brief says "A maintainer has decided that this pull request is in scope: do not
stop at the scope check. Write the `Scope:` line as a statement of fact all the same." A review that then
writes the line in its second form still opens its comment with the warning; the label is not put back.
An operator may put the label on a pull request by hand to hold its reviews the same way; taking it off
again counts as a decision. A host may hold a standing decision for an author: a review by a host whose
`[worker] scope_decided_authors` names the pull request's author, in any case, reads the same sentence
in its brief, may not stop at the scope check, does not put the label on, and does not say in its
comment that the label marks the pull request; the label step adds nothing to the round's summary. The
setting is the host's and decides nothing for the board: `board sync` does not read it, so a pull
request that carries the label (another host's review put it, or a person), or whose earlier review
stopped at the check, waits for a maintainer as above, and the worker does not take the label off. A
round that reads that the scope is decided (one filed after the label's removal, or one of a listed
author) leaves the sentence about the label out of its warning. A review that stopped while its label
could not be written leaves the pull request waiting (`#N: no round filed for <folder>: its review of
<sha7> stopped at the scope check, and no maintainer has taken <scope label> off`): put the label on by
hand, and a maintainer decides as above.

The cost: a run reads a pull request's timeline (one paginated REST read) at most once, and only for a
pull request that does not carry the label and for which it is about to file a round, or one of whose
folders stopped at the scope check: so no more reads than the rounds it files (at most `per_run` and the
checks of the text) plus the pull requests left stopped at the check, and none on a board without the
label. A timeline GitHub does not give files no round for that pull request in that run (`#N: not filed
this run (its timeline could not be read: ...)`).

**Recorded scope decisions** (`[prreview] scope_decisions`). Taking the scope label off decides one pull
request, and only after a review round was spent, a public "not reviewed" comment was posted and the label
went on. The maintainers also take decisions that cover a whole body of mathematics: such a decision is
recorded once, as one string of `[prreview] scope_decisions`, and every later scope check reads it, so that
a roadmap it covers is not flagged, not stopped and not labelled. The label's removal decides one pull
request; a recorded decision decides every roadmap it covers, before any label. Neither replaces the other:
`scope_decided` and the `unlabeled` event work as above whatever the board records, and a pull request that
no decision covers is still gated, labelled and decided by hand.

Every brief that checks scope gives the decisions, numbered, under the heading "Decisions of the project's
maintainers on scope" in the section on copyright, licences and scope (the reviews of designs, packages and
pull requests, the red-team passes, and the brief a browser model reads), and step 0 of a pull-request
review applies them in every mode (`lanes.base.scope_decision_values`, `lanes.prreview.scope_decisions_step`).
The rule: the review first establishes the facts as always (the field; which source carries each headline
target and central notion, with its venue; whose the statements are; importance and fit), then asks of each
test that fails whether a decision covers that failure for this roadmap, by its subject or by the source that
carries its headline. A test whose failure a decision covers is met: no flag, no stop and no label on that
ground, and the whole review goes on. A test that fails and that no decision covers fails as before. In
doubt, a decision does not cover the roadmap, and it is never stretched to a neighbouring subject or source.
A decision bears on the scope alone and excuses no error. A pass before the final review reads the decisions
the same way and still decides nothing.

A review that applies a decision writes the third form of the line: `Scope: in scope by a maintainers'
decision — <which decision (its number and its first words), which test it meets and for which source or
subject, and the result of the other tests>`. The worker reads it wherever it reads the other two: no
warning, no scope label (the timeline is not read for it), the acceptance label as for the first form, a
marker that says `"scope": "decided"`, a composed summary that leaves no scope to decide, and a comment that
shows the line under its verdict as an ordinary line (`**Scope:** in scope by a maintainers' decision —
...`, `prreviews.scope_decided_line`), so that a reader of the pull request sees on what ground the roadmap
is in scope; a board review's comment shows it among its provenance lines, with the same marker key. On a
board that records no decision a report in that form is refused, with a message that asks for the first or
the second form (`Lane.provenance_problems`); a `scope_check` report still needs the second. An incremental
re-review whose diff adds no section, no target and no source writes the earlier line again as it stands,
the third form included, as long as the decision it names is still recorded.

The text is public: every review reads it, and a review's comment names the decision it applies by its
number and its first words. Word each decision so that a reviewer can tell from it alone whether it covers a
roadmap: what it covers (a subject, or the source that carries the headline targets, by name), which test
it meets (the field, published mathematics, personal mathematics, or importance and fit), and what still
applies. One decision per string. Add a new one at the end of the list: comments cite decisions by number,
and reordering or removing one renumbers those after it (their first words still identify them). For
example, with an invented library:

```toml
[prreview]
scope_decisions = [
  "Roadmaps whose headline targets the Example formal library carries are in scope although that library is not refereed, since the project's library builds on its definitions. This meets the test of published mathematics for what that library carries, and nothing else: the field, personal mathematics and importance and fit still apply, and a headline target that library does not carry needs a refereed source.",
]
```

A decision taken out of the list stops applying at the next review: a roadmap it covered is checked as
before. A worker built before the setting warns `unknown key prreview.scope_decisions` and flags as it did:
install the build on every host that reviews, and on every host that runs `reformat-reviews` (an older build
rebuilds a comment without its `**Scope:** in scope by a maintainers' decision` line), before recording a
decision. Recording a decision reviews nothing by itself: a pull request that carries the scope label, or whose
review stopped at the scope check, stays as it is until a maintainer takes the label off or its head moves.

An open pull request whose head ref GitHub does not have (`refs/pull/N/head` missing: its head
repository was deleted, or the ref was never written) is read from GitHub's test merge of it
(`refs/pull/N/merge`, whose second parent is the head) when that parent is the head GitHub lists; the
review lanes check it out the same way (`gitops.checkout_pr`). Without a usable test merge it is left
out of the index of open roadmap pull requests (`openroadmaps.refresh` records its number under
`unfetched`) instead of failing the fetch of every other head. The label run logs `#N: left out of this run, its labels as they are (GitHub
has no head ref for it to fetch)` and goes on; any other fetch failure still stops it before
anything is written.

The comment and the label are written with the operator's own token, which needs write access to
the content repository (triage at least, for labels); a token without it reports `ai-found-no-errors not
changed (...)` in the round's summary and the review is still submitted to the board. The hosted
board workflow's token can usually not write there, so its runs report `ai-found-no-errors on <repo> not
added (...)` or `not removed (...)`; a maintainer's `board sync --yes` does it. GitHub creates a label the first time it
is added; create `ai-found-no-errors` on the content repository, and `kind:prreview` and `superseded` on the
jobs repository, beforehand to give them a colour and a description.

### Reordering the READMEs of open pull requests (`layout`)

The README-shape brief puts `## Scope and ownership` and `## Exact supplier contracts` at the end,
just before `## References`, and `## How to read the build` directly after the opening summary. Older
roadmaps have them near the top. `tauceti-roadmap layout` moves them as a pure reordering: each
section moves whole (a section tag's anchor with its heading), no byte of any section changes, the blank
lines between sections stay where they were, and the result is checked to be a permutation of the original's sections (the command refuses a
README it cannot read as sections). Only those three headings move, matched exactly: a heading that
mixes them with other matter (`## Scope and conventions`) stays where its author put it. It is
idempotent: a README in order is left alone.

    tauceti-roadmap layout TauCetiRoadmap/Foo/README.md [--write]
    tauceti-roadmap layout --pr 1201 --pr 1187 [--yes] [--pace 2] [--limit N]
    tauceti-roadmap layout --pool [--accepted-only] [--yes] [--pace 2] [--limit N]
    tauceti-roadmap layout --author alice [--yes]

Without `--yes` it is a dry run: one line per pull request, saying which READMEs it would reorder and
which headings move, or why it leaves it alone, and whether the acceptance carries (the pull request
carries the review label) or the next review reads the new head. With `--yes` it makes, per pull
request, one commit on the branch through the git data API: a tree on the head's tree with the
reordered READMEs, a commit whose only parent is the head, and the branch moved to it without force,
after a last check that the pull request is still at the head read; then the housekeeping note. A
branch that moved in between refuses the update and nothing is lost. Pushes are `--pace` seconds
apart (2 by default); a rate-limit answer stops the run (`stopped at #N: …; K pushed, run again
later`). `--pool` (alias `--all-mine`) takes every open roadmap pull request of the authors in
`[roadmap] pool`, `--author` those of one author, deepest in the dependency graph of the open pull
requests first; `--pr` names them in the order given. `--accepted-only` keeps those carrying the
review label.

It refuses, and never pushes to, a pull request a human has approved (any approval: a push would
dismiss it) or one in the merge queue (a push would take it out): those merge as they are. It skips,
and reports, one with a review or gate round claimed or submitted (`#N: skipped: PRREVIEW-Foo~3 is
claimed (run again once it is over)`). Only the READMEs of the roadmap folders the pull request adds
or changes are touched: a README it leaves alone is as on main and is left alone. Each push starts a
build on the shared continuous integration, which also builds the merge queue: run it in small
batches (`--limit`).

### Suggesting the layout to another author (`layout --ask`)

A pull request of an author outside the pool is theirs to change, so the pool does not push to it:
it asks. `layout --ask` posts one comment on the pull request that lists, for each roadmap folder it
adds or changes, what the README lacks of the project's README layout (`layout.lacks`): the overview
(the text under the title does not begin with `**Summary.**`), sections (`## Conventions`, a
`## Layer k: …`, `## Scope and ownership`, `## Exact supplier contracts`, `## References`), the order
of the sections.

    tauceti-roadmap layout --ask --others [--yes] [--needs overview,sections,order] [--limit N]
    tauceti-roadmap layout --ask --pr 2516 --pr 2525 [--yes]
    tauceti-roadmap layout --ask --author alice [--yes] [--again]

Without `--yes` it says what it would ask. `--others` takes every open roadmap pull request of an
author outside the pool that the pull-request reviews cover (`[prreview] authors`, `skip_authors`),
except those of the authors this host reviews no pull requests of (`[worker] no_review_authors`,
unless `no_review_except` names the pull request) and the pull requests it reviews none of
(`[worker] no_review_prs`). A pull request is asked once (`--again` asks
again); a pull request of the pool is refused, since `layout` and `overview` do the work there.

The requests are kept in `<state>/layout-requests.json` on the host that asked. While one stands,
`board sync` on that host takes the review label off the pull request, with the approval label, and
does not put it back (`#N: ai-found-no-errors removed (a layout request stands: Foo lacks overview,
order)`); the reviews go on as usual. A request is settled when the READMEs at the head lack nothing
it asked for of the kinds `[prreview] layout_hold` names (all three by default; `[]` makes a request a
request only), and the label then follows the reviews again (`#N: layout request settled …`). A push
that only reorders the sections keeps an earlier acceptance, so an author asked for the order alone
gets the label back without a new review. A request leaves the file when its pull request closes.

The comment is a suggestion, and says so: an author who replies that the README stays as it is gets
the label back. Reading the reply is the operator's part, never the worker's:

    tauceti-roadmap layout --ask --withdraw --pr 2516 [--yes]

marks the suggestion withdrawn in the file, posts one line saying so, and the label follows the reviews
again at the next `board sync`. The record stays while the pull request is open, so a later
`layout --ask --others` leaves that pull request alone (`#N (author): not asked: the author declined
the suggestion (…)`; `--again` asks all the same). Without such a reply the suggestion stands.

### Rewriting the opening overview (`overview`)

The README-shape brief opens a roadmap with an overview a mathematician can read cold: for a
roadmap written for a result it does not itself state, first that end goal and the roadmaps
between; what it builds, its two to four headline theorems in ordinary language with their real
hypotheses, the two to five neighbours in Tau Ceti that place it (one clause each, never the full
supplier list), and a short guide to the layers. `tauceti-roadmap overview` writes it for the
READMEs of open pull requests, with the agent and model of the `summary` command (`--agent`,
`--model`; run it with the fix model, not a review model), from `prompts/overview.md`:

    tauceti-roadmap overview --pr 1201 [--pr 1187] [--list] [--force]       # proposals only
    tauceti-roadmap overview --pool [--accepted-only] --yes [--pace 2] [--limit N]
    tauceti-roadmap overview --author alice --yes

For each README the pull request adds or changes, the worker reorders the sections (`layout`),
corrects inside the sections that moved the direction words the move made wrong when the phrase
names what it points at (`overview.DIRECTIONS`: "the layer headings below" in a scope section that
now follows the layers becomes "above"; "the supplier contracts below" there stays), and gives the
agent the reordered README and `Suggested.lean`. The agent writes the new opening and a plan: whether
it folded a short `## How to read the build` into the opening (the section then goes, whole), the
direction fixes it proposes in the sections that moved (accepted only as swaps of below/above,
following/preceding, later/earlier, after/before, of a phrase found once in that section), and, for
the operator, where each headline and neighbour comes from. The opening is held to its form (it opens
with `**Summary.**`, at most about 500 words, no heading, no locator, no pull-request number, no Lean
name the old opening did not use, and the anchors of section tags the old opening had, no more, no
fewer); one refusal is sent back to the agent once. Then the whole README is
checked against the one at the head (`layout.rewrite_problems`): it may differ only in (a) the
opening, (b) the order of the top-level sections, (c) a `## How to read the build` section gone whole,
(d) direction-word swaps inside the scope, the supplier contracts and the guide. A README the check
refuses is never pushed; the agent's output stays in the scratch folder and the line says why.

That check says the layers kept their words, not that the opening is true to them, and the push carries
the acceptance with no review. So a second agent, which did not write the opening, then reads it against
the rest of the README (`prompts/overview-check.md`; `--check-agent`, `--check-model`, by default the
writer's, and for a reader of the other family that family's configured model: name a review model).
The worker cuts the opening into numbered sentences (`check-<attempt>/sentences.json`) and the reader
answers for each number in `check-<attempt>/check.json`: the subsection or declaration that supports
it, hypotheses, quantifier scope and strength of conclusion compared, or that it asserts nothing. A
sentence it cannot support is sent back to the writer once, then the README is refused (`refused: the
README does not support “…”`); so is a reader that leaves a number unanswered, answers one twice, calls
every sentence orientation, leaves no answer or does not finish, whatever it wrote first. A reader
whose session changed model has not given the reading asked for: nothing of that README is proposed
and it is not asked again (`the session of the agent that reads the opening changed model`).
`--no-check` skips the reading. (2026-11-18: an opening said a notion did not depend "on the metric"
where the layer proves it for any two continuous Riemannian metrics; a referee's report found it the
next day, on an accepted pull request.)

Without `--yes` nothing is pushed: each README's proposal is written to
`<state>/overviews/pr-<N>/<folder>/README.proposed.md` (beside it the README at the head, the agent's
`opening.md` and `overview.json`, and `record.json`), and the line gives the opening's size before and
after (`[dry run] #N (alice) Foo: opening 295 -> 410 words (2,060 -> 2,890 characters); moves …;
proposed README: …`). With `--yes` the checked READMEs of a pull request go up in one commit, as for
`layout` (the head read again just before, the note posted, then the branch moved without force), with
the note `Housekeeping at <sha7>: the opening overview of the README was rewritten in Foo/ since
<sha7>, and its sections were put in the new order …` and a `tauceti-roadmap-layout` record of kind
`overview`. It refuses an approved or queued pull request, skips one with a round under way, and skips
one that already carries an overview record of ours (`--force` to redo it). Several processes may run
it on disjoint lists: each works in its own scratch folder and re-reads the head before it pushes.

`board sync` carries the AI acceptance across such a push as it does across a pure reordering
(`carry_layout`): it runs the same check on the two heads' READMEs, the other files of the folder
must be identical, and a chain carries (an accepted head, its reordering, then the overview on top of
that: the overview head is compared with the accepted head directly). One condition more: an opening
rewritten by an overview pass counts only when a comment by a pool member (or a maintainer, or a
listed comment reviewer) records that pass for this head, as the command's note does. An opening
anybody else rewrote is a change like any other and is reviewed.

### Rebuilding the posted reviews (`reformat-reviews`)

A review comment is posted in this layout, top to bottom: the header lines the tools read (`🤖 AI
review (<agent>, <model>) of <sha>`, `Verdict:`, the warning that the roadmap is possibly out of scope
when the report's `Scope:` line flags it, or the line `**Scope:** in scope by a maintainers' decision — ...`
when that line takes its third form, `Reviewed head:`, `Roadmap folder:`), a
`**Summary.**` of two to four sentences (the verdict in words, the main findings by their titles,
the counts, and what is left for a human to decide), then `## Findings`, `## Small corrections
(non-blocking)`, `## Format notes (non-blocking)`, `## Questions for the author`, `## For the human
reviewers` and `## Source issues`, each only when it has something, then one collapsed block
(`<details><summary>What was checked</summary>`: the sentence on the worker's gate, the state of the
earlier findings, what could not be verified), then the marker. `## Verified sound` with its
adversarial table, `Source independence:`, `Research link:` and a `Scope:` line of the first form stay
in the job's report on the board and are not posted.

`tauceti-roadmap reformat-reviews` rebuilds the comments posted before this layout, in place and
without a model: for every open roadmap pull request (or those named with `--pr`), the latest AI review
of each roadmap folder, when it is ours (posted by the operator running it, or by a `--login` given;
the token must be allowed to edit it). It keeps the header lines, the warning on the scope (or the line
of a scope decided), the findings, the questions for the human reviewers and the source issues word for word, composes the summary from the verdict, the
findings' own titles and their counts by severity, folds the gate's sentence, `## Previous findings`,
`## Not verifiable`, `## Deferred findings` and any paragraph under no heading into the collapsed
block, and leaves out `## Verified sound`, the two provenance statements, the status sentence and the
notice of questions for the humans (the summary says it). Old reviews have no small corrections or
format notes: their findings, P3 ones included, stay findings, and the summary counts them by
severity.

    tauceti-roadmap reformat-reviews [--pr N ...] [--login LOGIN ...]            # a dry run
    tauceti-roadmap reformat-reviews --yes [--pace 1] [--limit N] [--pr N ...]

Nothing the pipeline reads may change: the verdict, the reviewed head, the folder, the findings' ids,
severities and titles, the marker, the questions for the human reviewers, the source issues and how
the timeline reads the comment (a review to answer or not, an approving verdict) are compared before
and after, and a comment for which any differs is left as it is (`#N Foo: comment C: rebuilding it
would change what the pipeline reads from it`). A reply records the text version of the review it
answered (`replies.text_version`, a digest of the text), so an edited review would read as a new one:
the rebuilt comment carries `<!-- tauceti-roadmap-text-version {"version": "<v>"} -->` with the version
of the text it replaces, and `text_version` returns that version for a comment that carries it and a
pull-request review's marker. An answered review stays answered. (A hand edit of a rebuilt comment
keeps the pin, so it does not read as a new version; delete the pin line in the same edit to make it
one.) A pull request with a review or gate round claimed or submitted is skipped and reported for a
later pass. A comment already in the layout is left alone, so the command can be run again; the dry
run prints each comment's size before and after (`[dry run] #N Foo: comment C: 14,923 -> 6,063
characters`) and the total; edits are `--pace` seconds apart (one a second by default), and a
rate-limit answer stops the run.

## Claims and separation

Leases use the TauCetiTools format (TauCetiWorker `scripts/claim.sh`): refs
`refs/tauceti-claims/roadmap/<project>/job/<JOB>` updated with an atomic compare-and-swap push. The
namespace is `$CLAIM_REPO` if set, else `[repositories] claims` when your account can push there,
else your own fork. A lease excludes only the workers that share its namespace: leases in your fork
keep your own workers apart and nobody else's, so two operators on fork namespaces can both run one
job, and the board's intake alone decides which submission is taken in. For that reason, when
`[repositories] claims` names a namespace your account cannot push to, `work` refuses to start: ask
the maintainer for push access, or pass `--private-claims` (or set `CLAIM_REPO`) to work with
private leases on purpose.

Taking a lease is fail-open: a lease that cannot be registered is logged and the round proceeds
unclaimed, trying to take the lease at every renewal; once another owner holds it, the round has
lost it. Holding a lease is not: a job lease lasts an hour from its last renewal (`[claims]
job_ttl_seconds`, default 3600), the worker renews it every 20 minutes while the round runs
(`[claims] renew_seconds`, default 1200), and the lease is lost when a renewal finds it gone or
another owner's, or when every renewal fails until it expires (an unreachable namespace: anyone may
take an expired lease). The round's work goes on, but it writes nothing more to GitHub: the first
write it attempts (or its submission, which checks before its first push) ends the round as
`lease-lost: the lease ... was lost: <why>`, a checked run is kept in `pending-push/` as a run whose
push failed is (the next attempt on this worker pushes it without the agent), and the job is
released only while it is still this worker's claim. A lease whose commit cannot be read (its fetch
fails, or it holds no lease) counts as another owner's live lease, never as a free one: a worker
skips the job (`skip <job>: its lease could not be read`), and a `reviewing` comment waits (`<job>:
claim by <login> waits (its lease could not be read); tried again`, and it is tried at every scan),
until the host has seen that same lease unread for longer than the longest lease a holder of a job
takes (a worker's, or the four hours of a `reviewing` comment's claim); the renewals of a round that
went on unclaimed wait as long before they take such a lease. The host counts from its first sight of
that lease, which it keeps beside the namespace's git directory in the state directory
(`<namespace>.git.unread.json`), so a restarted worker, the next board run and each comment go on from
it; a renewal of the lease writes another object, whose wait starts again. A first sight records the
wall clock, the steady clock (which counts from the host's boot and is never set) and the boot. Until
the host restarts, the wait must have passed on both clocks: a wall clock set forward takes no lease
early, and one set back makes the wait longer by as much. After a restart the wall clock alone counts,
so a wall clock set forward between the first sight and a later one, across a restart, shortens the
wait by as much. A file of first sights that cannot be read or written, or whose lock another process
holds for more than two seconds, leaves the sight in that process's memory (a lease stays held); an
entry goes at the file's next write once it is older than its wait by a day, and a time in the file that
is not a finite positive number counts as no sight. A `reviewing` comment that has waited for such a
lease longer than its claim would live claims nothing once the lease frees: `<job>: claim by <login> not
taken: it waited for a lease that could not be read longer than a comment's claim lives (4 h)`, and the
comment is handled. A lease commit git cannot write (a full disk) is an error: nothing is pushed, and
the ref keeps the lease it held.

A worker id runs one process at a time (`workers/<id>/worker.lock`): at its start a worker releases
any lease its previous process left behind (killed before it could release, or crashed), and any
claimed job whose last "Claimed for" comment names this worker id and operator even with no lease (a
process that died before it wrote one), and puts those jobs back to `state:available` while their
issues still say `state:claimed`. `board sync` puts back every claimed job whose lease has expired
(the worker stopped renewing it), and every claimed job with no lease at all whose "Claimed for"
comment is older than a job lease lasts ("Released: claimed by <worker> at <time> with no live
lease"; a claim made by a `reviewing` comment holds for its four hours), without waiting for `board
stale`; a claims namespace that cannot be read at that moment releases nothing.

When a design, package or fix is submitted, the worker also records an author lease
(`roadmap/<project>/author/<JOB>`, with the operator login, agent and model inside). A review job
lists every job that wrote the round it reviews (`independent_of`); a worker refuses it when its
operator authored any of them, and the intake refuses a submission whose GitHub author did (it reads
the board's own "Intake: merged #N from @login (agent, model)" notes, which only the board's logins
can write). With `[review] separation = "agent"` (a project with a single operator) the authoring
operator may take the review when the reviewing agent and model differ from the authoring ones
recorded for the job (an author record without its agent and model never counts as different), and
the intake applies the same test to the submission's agent and model. Projects with several
operators keep the default `"operator"`. With `separation = "family"` the reviewing agent's family of
models must differ from the authoring agent's (OpenAI's Codex and ChatGPT are one family, Anthropic's
Claude another), whoever the operators are; an author record without its agent falls back to another
operator. In every separation mode, a worker not pinned with `--agent` or `--model` that has
another family installed takes a review its default family may not take with that family: under
`"family"` that is what makes it independent, under `"agent"` another agent and model can be, and
under `"operator"` it changes nothing (the operator is the same), so the review is skipped as before. A fix worker's own acceptance never counts.

Under `separation = "agent"` a pinned red-team pass (`[redteam] passes` with a `model`) can only be run
by that agent and model, and it is independent of the package, of each of the package's fix rounds and
of the red-team fix before it. A worker running a pinned pass's agent and model therefore takes none of
those jobs (the log says "the red-team pass pinned to (agent, model) must be independent of this job's
author"): had it written one, the operator would have nothing left to run the pass with, and the package
would wait at that pass for ever. Give the package and fix lanes to workers on other models.

`[redteam] independent_of_fix_rounds = false` narrows what a red-team pass is independent of to the
package's first author and the red-team fix before it: the package's fix rounds (`FIX-PKG-X~k`) no
longer count, since an independent review accepted the package after each of them before the red
team started. The worker's eligibility check, the review-comment claim and the intake all apply it to
the passes already on the board (their specs still list the fix rounds), and a worker on a pinned
pass's agent and model may then take a package fix round. Use it when a pinned pass model has already
written fix rounds and the passes wait without a taker; the default keeps the stricter rule.

`[review] independent_of_earlier_fix_rounds = false` does the same for the review of a design or a
package: the review of round r stays independent of the first author and of the fix that wrote round
r, and the fix rounds before r no longer count, since an independent reviewer read each of those
rounds already. The eligibility check, the review-comment claim and the intake apply it to the reviews
already on the board. Use it under `separation = "agent"` when a review model wrote an early fix
round and the only other reviewer is unavailable; the default keeps the stricter rule.

## Board maintenance

Run with write access to the board (a scheduled workflow, or the maintainer). Every command is a dry
run unless `--yes` is given.

```bash
tauceti-roadmap --conf $CONF board sync --yes      # targets → TARGET jobs; one state label per job;
                                                   # expired leases released, live ones → state:claimed;
                                                   # PR labels;
                                                   # GATE jobs when humans await a reply (none while
                                                   # a round of that roadmap is open or waits for
                                                   # references); GATE jobs nobody holds whose PR is
                                                   # merged or closed superseded; of a roadmap's
                                                   # rounds waiting for references, all but the
                                                   # newest superseded;
                                                   # the pinned "Review queue" issue;
                                                   # held PRs back to draft;
                                                   # with [prreview] enabled: a PRREVIEW job per
                                                   # roadmap folder and new head of every open roadmap
                                                   # PR, ai-found-no-errors upkeep;
                                                   # the errata register (submitted ERRATA jobs → done)
                                                   # with [reports] enabled: REPORT jobs from the
                                                   # roadmap reports in the commits of the library's main
tauceti-roadmap --conf $CONF board sync --prune-order --yes   # first remove from the merge order every
                                                   # roadmap on the content repository's main
tauceti-roadmap --conf $CONF board intake --yes    # take in submissions (designs and packages stay open
                                                   # for review), answer needs-references jobs, then read
                                                   # the reviews and passes on the board's open PRs
tauceti-roadmap --conf $CONF board references --yes   # only the needs-references answers
tauceti-roadmap --conf $CONF board stale --release --yes   # release lapsed claims and closed submissions
tauceti-roadmap --conf $CONF merge-order           # refresh the chain paragraph on open roadmap PRs
tauceti-roadmap --conf $CONF summary --all --list  # summary blocks of the wrong kind; drop --list to rewrite them
tauceti-roadmap --conf $CONF targets import-intentions --yes   # intentions → TARGET jobs (10 per run)
tauceti-roadmap --conf $CONF board import-explorer --from ~/tauceti-explorer --yes   # see below
tauceti-roadmap --conf $CONF board errata seed [--limit N] --yes   # an ERRATA-<Name> job per roadmap on main or
                                                   # in an open roadmap PR whose sources no errata cover yet
```

When a package's port is created, the intake inserts the roadmap into the merge order on the board's
main if it is absent, after its last supplier as its merged README names them (logged `<Name>
inserted into the merge order` or `already in the merge order`). Every `board intake` also inserts
each open import pull request (`Import <Name> from the explorer (...)`) whose roadmap the order lacks,
by the README at its head, in one commit (logged `#N: <Name> inserted into the merge order (an open
explorer import)`); an import whose design is still under review is left to that review. The
package gate reads the board main's order when the head of a board pull request carries an older
file. A roadmap that still reaches the
port without a place in the merge order is placed by the port lane: right after its last supplier
that the order lists (its README's supplier lines, as the dependency check reads them, and every
`TauCetiRoadmap.<X>` its Lean names), at the end when it has none, with a warning for a supplier the
order lacks. The edited `ORDER.txt` is part of
the port's submission, so the intake merges it with the report. When the place would put one of
its suppliers after one of its consumers, the job is set to `state:blocked` with the cycle in a
comment, and nothing is submitted.

A roadmap the order lists above a supplier its README names (an UPWARD edge; typically an import
placed by a README that cited the supplier under a name the dependency check did not know, which a
later fix repointed) is moved right after its last supplier instead of failing, unless a consumer of
it comes at or before that supplier (then the UPWARD line stands, with the reason in the log). The
port lane and a red-team fix of a roadmap pull request move it in the board checkout's order, which
their submission carries; the package gate (a package, its fixes, a red-team fix on a board pull
request) checks against a copy with the move, and the agents' check (`gate --depcheck ... --movable`)
prints `moved: ...` instead of the UPWARD line; when the port is created, the intake moves it on the
board's main. Every `board intake` also moves each roadmap the order lists above a supplier its board
README names (at the head of its open pull request under review, else on main; read by one shallow
git fetch of the board, no REST request), all in one commit, logged `merge order: <Name> moved in the
merge order from #a to #b, right after its last supplier <S>` (or `... not moved ...` with the
reason). A clean order is only read. Neither repair moves a roadmap on the content repository's
main, nor anything after one.

`board sync --prune-order` (only when asked; a dry run without `--yes`) first removes from the merge
order on the board's main every roadmap that is on the content repository's main (its tree read
once: a folder holding a README.md under the active or the completed directory), in one commit
`Merge order: remove N roadmaps already on the content repository's main` naming them, the other
lines kept in their order, and logs `merge order: <Name> removed (on the content repository's
main)` per name (`... (dry run: not written)` without `--yes`; `it lists no roadmap on the content
repository's main` when there is none). Gate rounds of pull requests that only edited such roadmaps
used to place them as if new, which made every consumer listed above them fail its push gate with
an UPWARD edge; run it once after upgrading.

A gate round is filed for a roadmap pull request whose review awaits a reply only while no round of
that roadmap is open (available, claimed, submitted, blocked) or parked for references: a parked
round answers the review once its references come, and another would wait on the same references
(logged `#N: gate round not filed: GATE-<Name>~k is waiting for references`). Every `board sync`
also keeps only the newest of a roadmap's open rounds parked for references: each older one is set
done, labelled `superseded` and closed with `Superseded by GATE-<Name>~k, which waits on the same
references` (logged `GATE-<Name>~j: superseded by GATE-<Name>~k (waits on the same references)`;
`; dry run: not written` without `--yes`). A round a worker took meanwhile is left alone.

Before that, every `board sync` closes each open gate round that no worker holds (`available`, or
parked for references: never one claimed, submitted or blocked) whose pull request reads closed, merged
or not: it is set done, labelled `superseded` and closed with `#N was merged: nothing is left for this
round to answer` (or `was closed`), logged `GATE-<Name>~k: superseded (#N was merged)` (`; dry run: not
written` without `--yes`); a round a worker took meanwhile is left alone. A pull request the listing of
open roadmap pull requests shows is open and is not read again (one listing a run, made only when such
a round exists, the listing the "pull requests" step reads too; when the listing fails, the step is
skipped and closes nothing). Each other one is read once a
run: a read that fails or says open leaves its rounds as they are, since being absent from the listing
does not make a pull request closed. A parked round is never claimed, so without this pass it would
wait for ever, and hold back every later round of its roadmap. A round parked for references on an open
pull request that has nothing left to answer stays parked: it waits for the references to be answered
or waived, and the worker that then claims it closes it as `moot` when something has happened on the
pull request since it was filed (see "Running a fleet"). A round closed as superseded, by a worker or by
the board, holds back no later round and counts as a round: when a review of its pull request waits
(on a reopened pull request too; a reopening alone files nothing), the next `board sync` files a round
numbered after it; nothing is done by hand. One
set done whose issue could not be closed is closed by the next `board sync` (logged `GATE-<Name>~k:
closed (set done by an earlier run that could not close it)`), without a comment of its own: a round
whose closing comment was the refused write shows no reason on its issue.

**Requests a gate round cannot carry out (`operator`).** A gate round commits only inside its
roadmap's folder. Its report heads every section `## H01 (<login>) — <disposition>` and settles each
point of a review or comment as `applied`, `applied differently`, `disputed: <reason>` (the reason
on the heading line, the evidence below), `answered: question` (a question that asked for
information, answered), `already satisfied: <where>` (the head already meets the request, and the
section says where), or `operator: <what would have to be done>`: a request the round may not or
cannot carry out, such as renaming the roadmap (its folder, module path or canonical name), a change
in files the job may not commit to, the pull request's base, branch or merge, repository or board
settings, or a decision that belongs to the pull request's author (withdrawing or splitting the pull
request, its ownership, its scope against another roadmap). An `operator` section names in its
heading the comment it comes from and that comment's author, as `scratch/reviews.md` heads each
comment (`## H02 (<login>, comment-123) — operator: rename the roadmap Foo to BetterFoo (its folder,
its module path and its name in metadata.toml)`), puts what would have to be done after `operator:`,
and says in its first sentence why the round cannot do it.

The lane checks what it can see, not only the words. In every gate round, whether it answers a
person's comment or the board's own reviews alone, the report fails its checks before its push gate,
and nothing is posted, when: (1) a disposition that opens with none of `applied`, `disputed`,
`answered`, `already satisfied` leaves the point to someone in other words (`left to the operator:
…`, `handed over`, `for the author`, `deferred`, `to the maintainers`, …); (2) a disposition that
opens with one of them leaves it, after the form, with a verb of leaving and the role it is left to
(`disputed: left to the operator, …`, `applied differently: the folder is left to the operator`,
`deferred to the maintainers`, `handed over to the author`); the other words after a form are the
agent's own and are not read (`already satisfied: …, the bound for the operator norm`, `applied: the
factors now read left to right`, `applied: stated with the author's convention`, `the case p = 2 is
left for Part II`); (3) a disposition opens with the word `operator` without the full form above, or
an `operator` section lacks its what, its why or its comment, or names a comment of another author;
(4) a line reads as a section heading and is none of the report's `## ` headings: after spaces and a
`#`, a list marker or bold, a section id (`H02`, `F01`, `2`) followed by a space, bold, a bracket, a
colon or a dash, then within the line a dash, an en dash, a hyphen or a colon followed by a form
(`applied`, `disputed`, `answered`, `already satisfied`, `operator`) or a phrase of (1) (`**H02 —
answered.**`, `### H02 (…) — answered`, `## H02 (…): answered`, `- F02: applied to …`). The refusal
quotes the line; a line of an explanation is reworded so that it does not open that way. Bold
lead-ins pass (`**L2 — norm bound.**`, `**0 errors — build succeeded**`, `- **F01 — the hypothesis
on p.**`).

In a round that answers a person's comment (anything but the board's own AI reviews), the report has
`## ` sections and every section is held further: `applied` or `applied differently` only when the
round committed something (its head moved), `disputed` only with its reason on the heading line (a
bare `disputed`, the text below it included, is refused: below the last section stands the build
outcome, which the check cannot tell from a reason), and every other section one of `answered:
question`, `already satisfied: <where>` or `operator: <what>`, whatever the other sections did
(``report: H01 says `applied`, but this round's head did not move …``, `report: H01 disputes the
point without a reason on its heading line …`, `report: this round answers a person's comment, so
every point it neither applies nor disputes says which it is, …`). A round that answers the board's
own reviews alone keeps free dispositions, a plain `answered` or `disputed` among them, under the
four rules of the paragraph above. What no check can see stays the brief's: a request wrongly called
a question or already satisfied, disputed only because the change lies outside the round's files, a
hand-over after a form with no verb of leaving (`disputed: for the author to decide`, `disputed: a
matter for the operator`), or a point hidden in an explanation line that reads as no heading (`**H02
— fixed.**`).

The round's other points are handled as usual (repairs pushed, the reply posted). The reply opens
`Fixed in <sha7> (reply to the review; N request(s) left open for the pull request's author):`
(`reply to the review, no change made; …` when the head did not move: never "no change needed"), and
shows each such point as `- **H02** (left open for the pull request's author) — Requested: <what>.
This reply round cannot make that change. <why> The request stays open for the pull request's
author.` Its record names the comment under `operator`, never under `answered`. So no gate round
answers that comment again unless it is edited (an edit is a new version), and the comment keeps the
pull request `awaiting-author` until the author's side speaks after the reply: a later comment,
review or inline comment of the author in any words, or a hand reply in reply form of another
answerer (not a reply that carries a worker's record, a carried or chore note, a housekeeping note,
or an AI or maintainer's review posted under that login), or until an approver approves the head. A
later comment of a reviewer is a new comment and gets its round. While only such comments wait,
`board sync` logs `#N: gate round not filed: comment-123 left to the operator, open for the pull
request's author`. A review that points out errors and was left to the operator counts for
`ai-found-no-errors` as an unanswered one does (see the AI review section).

The round submits no report to the board: the job could not be both blocked and submitted (the
intake refuses a blocked job's submission). Its report stays in the worker's job folder (removed
after `[worker] keep_job_days`), so the repairs such a round pushes for its other points are
recorded only in its reply and its commits. The round records on its job the comments it left and
its reason (`inputs.operator_comments`, `inputs.operator_reason`) and ends in `state:blocked`, with
the note ``Blocked by worker `<id>`: #N comment-123 by `<login>`: to do: <what>. Not done by the
gate round: <why>. A human decides how to continue.``; `tauceti-roadmap status` shows that reason
under the job, one line per point, from the job itself. Such a round does not hold back the next
gate round of its roadmap (a blocked round without the record, or one in any other open state, still
does). A later round does not read again an inline comment left to the operator that still waits,
though it answers the review the comment belongs to: its record could not then count that comment as
answered.

What the operator does: see the change made (make it, or ask the pull request's author to), or have
the author decide against it. Either way it is a comment of the author's side on the pull request
after the change (the author's, or a pool member's in reply form: `Reply to …`) that settles the
request: it moves the label to `awaiting-review`, and the next `board sync` sets the round done
(only while it is still `state:blocked`) and closes its issue (logged `GATE-<Name>~k: done (nothing
it left to the operator on #N waits for the pull request's author any more …)`, with a `Settled:`
note on the issue). A change pushed without such a comment leaves the pull request `awaiting-author`
and the round blocked. A comment of someone outside the author's side is a new review and gets a
gate round of its own. `board sync` also closes the round once its pull request reads `closed`
(merged or closed: `… done (#N is closed)`); a read that fails or answers anything else leaves it.
When the issue cannot be closed, the round is left done on an open issue (logged `GATE-<Name>~k: set
done, not closed (…)`) and a later `board sync` closes it (`… closed (set done by an earlier run
that could not close it)`). The operator may close the issue by hand at any time. Moving the job
back to `state:available` does not run it again: its comment no longer waits for a round, so the
worker that claims it stops before its agent and closes it as `moot` (`#N: no unanswered review is
left`), unless another review waits by then, which the round answers.

No gate round is filed for a pull request that revises a completed roadmap in place: one whose head
holds `<completed_dir>/<Name>/README.md` and no `<active_dir>/<Name>/` (logged `#N: gate round not
filed: <Name> is a completed roadmap revised in place (answered by hand)`). The gate lane works under
`<active_dir>` only, so such a round could never pass; its review is answered by hand, and the
awaiting-author label stays until it is. A gate round whose roadmap folder has no README.md at the
pull request's head fails before its agent runs (`#N: no <active_dir>/<Name>/README.md at its head`).

`board sync` reads the open roadmap pull requests by GraphQL, `[board] graphql_batch` (default 15)
per query: each with its draft flag, labels, head, reviews, inline review comments and issue
comments, handed to the label, gate and review code in the shapes the REST reads give. A pull request
with more than a page of anything (50 reviews, 50 inline comments in one review, 60 issue comments,
100 labels), and every one of a query that fails, is read by REST (four requests). The verdicts the
`ai-found-no-errors` rule reads are read the same way, as blobs of the board's main, 60 per query, and the
pull requests of review jobs the listing no longer shows (closed ones) too. The `pull requests` step
ends with `pull requests read: N by GraphQL in Q queries, M by REST`. GraphQL has its own hourly
budget of 5,000 points; a query of 15 pull requests costs about eight. `graphql_batch = 0` reads
everything by REST, as before.

Every `board` command that writes (`intake`, `sync`, `references`, `stale --release`, `errata seed`
and `import-explorer`, each with `--yes`) first takes the board lock, a 15-minute lease ref in the
board repository (the workers' lease mechanism; the hosted workflow's token and a maintainer can
both push it), renews it every three minutes while it runs, and releases it at the end, so the
hosted run and a maintainer's shell never interleave, however long a run takes. A run that finds it
held prints `intake already running (intake:run-<id or host>, since <time>); nothing done` and exits
0: wait, or let the schedule pick things up. A lock whose lease cannot be read is held too
(`intake already running (its lease could not be read); nothing done`); no board run waits for that
lock, so such a ref holds every board run up until its lease can be read again, someone deletes it, or
a run of a host whose state directory persists finds it unread for longer than 15 minutes since that
host first saw it.
One step does not wait: a `board sync` that finds the board held (with `[prreview] enabled`) prints
`intake already running (...); pull-request reviews only` and still reads the pull-request reviews
(the review label, superseded rounds, new rounds),
since an intake with many submissions to merge holds the board for most of an hour, run after run.
That step has a lock of its own (`roadmap/<project>/board/reviews`), which a full sync takes for the
same step, so it runs once at a time: a run that finds it held prints `pull-request reviews already
running (...); left to that run`. A lock whose lease cannot be read (its commit could not be fetched,
or holds no lease) is held, not free: `pull-request reviews already running (its lease could not be
read)`, and the run waits or leaves the step as for any held lock. Once the host has seen the same
lease unread for longer than a full pass's lease lives (15 minutes), counted from its first sight of it
(kept in the state directory, as for job leases above), a run of that host takes it: a live holder
renews its lease every few minutes, which starts that wait again. A hosted runner starts with an empty
state directory, so only a run that keeps trying that long gets there (a run for one pull request,
below); a host on which that line comes back run after run cannot fetch the lease's commit (its
network, or its credentials for the board repository), and its passes leave the step until then.
Between runs the ref holds an expired lease that carries the record of the last rounds filed (below):
the lock is free. Leave it: a run that finds it deleted has no record to read. `board sync
--reviews-only --yes` is that step and nothing else, and never takes the board lock: use it in a schedule that runs
beside the hosted board run, where a plain sync landing between two hosted runs would take the board
from the next one. Give that schedule's run `--wait-lock 600` as well: the hosted workflow's token
writes to the board repository only, so its pass files and closes the review rounds but cannot set
the review label on the content repository (its log says `ai-found-no-errors on <content repository>
not added (... HTTP 403)`), and on a busy board hosted runs hold the reviews lock one after another; a
run that can label and yields every time leaves accepted pull requests without their label. With the
option it waits up to that many seconds for the lock and then does the step in full.

`board sync --reviews-only --pr N --yes` is that step for pull request N of the content repository
alone, read afresh (one query by its number) and decided by the same rules: its superseded rounds, its
label, its new rounds (and the check of its text), and its own layout request (the others are left as
they are). An aggregate is left to the full runs at once, with no lock taken (`#N: not handled alone (an
aggregate: ...)`), since its label follows its members; a pull request that is not open, or touches no
roadmap folder, has its
untaken rounds closed (`#N: not among the open roadmap pull requests`). Run it after a push to a
roadmap pull request, or when its last rounds end, to have the new rounds filed at once.

The run takes the reviews lock under a lease that names the pull request (`intake:<host>-<pid> for
#N`), lives two minutes and is renewed every 30 seconds, so that a run that dies holds nothing up for
long. When a full pass holds the lock, the run does not wait for that pass to end: it asks for a turn
(a lease of its own, `roadmap/<project>/board/reviews-turn/N/<run>`, beside the lock) and logs
`pull-request reviews already running (...); asked for a turn for #N; waiting up to 960 s for it`. A
full pass, hosted or local, holds the lock from its first read to its last write and renews it, and
at its start, between two slices (at most once a minute: one listing of the lease refs) and ahead of
its last steps looks for such requests. For each pull request asked for, it does the step itself, reading
that pull request and the board again (`#N: done for the run that asked for it`), and only then
deletes the requests it listed for it, each only while its ref still holds what the listing gave (a
request written again meanwhile gets a step of its own); it leaves that pull request alone for the
rest of the pass, its aggregates are not checked in that pass, and the rounds it filed for it count
for the numbering of the pass's next ones. A request for an aggregate is answered with no step of its
own (`#N: not handled alone (...); the request answered`): the pass labels the aggregate after its
members. The run looks every five seconds: once its request is gone it ends
(`pull-request reviews: #N done by the run that holds the lock`, exit 0); when the lock comes free
first (another run for one pull request held it, or the pass ended), it takes the lock, deletes its
request and does the step itself; after `--wait-lock` seconds (960 when not given: a minute longer than
the lease of a full pass that died lasts) it deletes its request and leaves the step to the next run
(`...; #N left to the next run`, exit 0). A request that
could not be written is said so (`a turn for #N could not be asked for`) and the run waits for the
lock alone; a look that fails is no answer, never a sign that the step was done. A second run for
the same pull request asks with a request of its own, and a step done for the first, whose read of the
pull request came ahead of the second request, does not answer it; each request carries a token of its
own, so that one written again within the same second is never taken for the one answered. A request a
killed run left behind is answered once by the next full pass, and deleted by the oid the pass listed,
whatever its commit holds. A request whose step fails stays for its run and is not tried
again in that pass (`#N: not done for the run that asked for it (...); left to that run`): GitHub did
not answer, another error stopped the step, a label write of the step was refused or failed (a
hosted pass's token cannot label the content repository), or the step left the pull request to the
next run (it moved since it was read: `(the step left it to the next run)`), so that the run does the
step itself, with its own token, once the lock is free. A request that has expired by then (its run
has stopped waiting) is deleted (`#N: the request of a run that has stopped waiting deleted (it
expired)`). The loss of the lock, and GitHub refusing the account or its rate limit spent, stop the
pass, not just that step.

A round is numbered by its name (`PRREVIEW-<Leaf>~N`), and the board's issue listing may not show the
last rounds filed yet: a round the listing does not show would be filed again under the same id. So
a run gives the lock up with a record of the rounds filed in the last 30 seconds, by name, and how
long ago, as far as it can tell: its own, and those of the record it took over, older by the time it
held the lock. The record is the lock's own ref: the run's lease is replaced by one that has expired
and carries it, so the lock is free, and the next run reads it in the same read that takes the lock.
That run reads the board only once 30 seconds have passed since the last round of each name it may
file: a pass for every name, before its listing; a run for one pull request for the names of that
pull request's folders, after its read of that pull request, which it then reads again (a push while
it waits is decided on, never left to the next run). Runs for pull requests of other names wait
for nothing, so a queue of them is not held up 30 seconds a run. A record cannot be stale: it is
written after the run's last write, only over the run's own lease, and replaced by the next run
that takes the lock. A run that took the lock without a record to read (the ref was absent, or its
holder stopped without giving it up, so its lease ran out) counts every name as filed when it took
the lock in the record it leaves, and, when it waited for another run, lets the 30 seconds pass for
every name before its first read; one that finds the lock free at its first try reads the board at
once. A listing that lags longer than that, or a run that takes the lease of a run that stopped the
moment it ran out, can still have a round filed twice; the intake keeps one of the two issues and
closes the other as a duplicate (`repair_duplicates`). The record lists names and seconds only; the
times are measured on each run's own clock, never compared between hosts.

Every `board` command reads the board incrementally (`cli.board_cmd` sets it for all of them): the
whole namespace, or the issues of one kind (open ones, or all), once in a run, and afterwards only the
issues changed since the newest change a listing of them returned, less five minutes. An issue the run
creates is held in each of those listings, the whole namespace's and its kind's (at once in a listing
read before, at its first read in one read after), and moves that point in neither: it is newer than
changes the listings have not read yet, and a creation can wait long for a write slot. A listing that
has not yet returned any issue is read whole each time, and an issue the run created that it does not
show yet is kept as last read, and read by its number again at most once a minute. So a pass that
answers runs for one pull request outside a full sync reads the board's rounds and the open gate rounds
whole once. An issue whose kind or namespace label someone takes off during a run stays in that run's
listings until the run ends (no listing filtered by that label returns it again; the board's own code
takes off neither label); the next run reads the board whole.

So the run waits, in the worst case, for the full pass to read its listing, the board and the
verdicts, or to finish the slice it is in and wait out the minute between two looks, and then for the
step itself (and up to 30 seconds above when it took the lock from another run). No two runs ever hold
the lock at once, and a pass keeps it from its first read to its last write. A full pass that finds the
lock held by a run for one pull request waits for it, at most five
minutes, instead of leaving the step to it: that run does the step for its own pull request only. In
a full `board sync` the step holds the reviews lock the same way; a loss of that lock stops the step
alone (`sync pull-request reviews: stopped: ...; the next run carries on`), and the other steps of the
sync go on. Whatever stops a pass, the lines of the slices it finished are printed. `board sync --pr
N` without `--reviews-only` is a full sync, the option being the intake's.

A run that cannot
take the board lock (no push access to the board repository, no network, a lease commit git cannot
write) prints `board lock not taken (the lock ref could not be written); nothing done` and exits 1. A
run whose lock is lost (a renewal finds another owner, or every renewal fails until the 15 minutes run
out: they are measured on the host's steady clock as well as on its wall clock, so a wall clock set
back does not lengthen them) stops at its next
write with `stopped: the lease ... was lost: <why>; the next run carries on` and exits 1. Every job
creation re-reads the live board first and skips a job whose issue exists (logged `already on the
board as #n`), and each intake closes an open job issue that duplicates another open one (`Duplicate
of #n`, labelled `duplicate`); a `state:done` twin is never closed. The twin kept is the one that
got furthest, not the older one: the twin an open submission pull request names (`Refs #n`, or
`state:submitted`), else the one a worker claimed and still holds the lease of, else any claimed or
parked one, else the oldest; the kept twin takes over the closed twin's pull request and state
(`submitted` while its submission is open, `claimed` while its lease is live), and the job's lease
is left alone (it is keyed by the job id, so it belongs to the worker on the kept twin).

### The board workflow

The board's maintenance need not depend on anyone running it: copy `board/board.yml` from this
repository to `.github/workflows/board.yml` in the jobs repository. Every ten minutes, when a
submission pull request opens or changes (`pull_request_target`), and on demand
(`workflow_dispatch`), it installs the tool from this repository's main and runs `board intake --yes`,
`board sync --yes` and `board stale --release --yes` with the workflow's own token (permissions:
contents, pull requests and issues write; one run at a time). Comments and issue edits are not
triggers: the schedule picks them up within ten minutes, and on a busy board event-driven runs spent
the token's budget. That budget is 1,000 REST requests per hour for the repository, whatever the
users' own tokens allow, and every run shares it; each `board intake|sync|stale` run ends with
`GitHub API calls this run: N (rate limit remaining R/L, resets HH:MMZ)` and a `WARN:` line when
fewer than 200 requests are left. A run also keeps what it reads of git objects at full commit shas
(folder ids, folder entries, file texts: answers that cannot change) in `git-objects.sqlite` in the
project's state directory, so a later run on the same machine does not ask GitHub for them again, and
ends with `git objects: N cached, M read`; a row unused for three weeks is dropped, and the file may be
deleted at any time.
Everything the board writes works with that token: its notes are signed by `github-actions[bot]`
(keep it in `[board] bot_logins`), and authorship always comes from the submission pull request's
author.

GitHub's schedule is unreliable (scheduled runs are skipped under load), so a worker asks for a
board run itself (`gh workflow run board.yml -R <board repository>`, logged `board run requested`)
after every round that submitted, parked, blocked or released a job, at most once a minute; the
workflow's concurrency group collapses bursts, a failure is ignored, and the schedule stays the
fallback. `[board] dispatch = false` turns it off.

An accepted board pull request that conflicts with main (GitHub reports it `mergeable_state:
dirty`, or the merge call names a conflict; a merge the API refuses with any other error, a 403
included, on a pull request it reports clean is a failure retried by the next scan) is merged by the
intake itself: it squashes the pull request onto main in a checkout of the board, resolves each
conflicting file, commits with the pull request's author, pushes to main and closes the pull request
with a note. A conflicting sources.toml (the intake recorded answers in the roadmap's manifest on
main while the branch changed it too) is merged by key (main's answered entries, those with a
`resolution`, are kept; the pull request's other entries win). A conflicting `ORDER.txt` (an older
import branch placed its roadmap in the merge order itself while the intake rewrote the order on
main) is taken from main, which is authoritative, and the pull request's roadmap is inserted after
its last supplier when main's copy lacks it. A conflict in any other file sets the job that
concluded it (the accepting review, or the last red-team fix) to `state:blocked`: "the pull request
#N conflicts with main in <files>; a human rebases it".

An accepted design whose merge failed stays in a retry state on its review job (`merge_pending`: the
reviewed head and the accepting comments), and every intake retries the merge. When the head has
moved (a human rebase), the intake compares the two heads: if the pull request's own deliverables
did not change beyond sources.toml (main merged in), it merges the new head; otherwise it asks for a
fresh review of the new head. A board pull request merged on GitHub by hand finishes its review
from the recorded (or last) accepting review, closes the jobs that wrote it and creates what follows
(the package for a design; for a package, its port, since no pull request is left for the board red
team, which then runs on the roadmap pull request); the review is never reopened.

A roadmap that stands still with every job done (its last job was finished and nothing was created
after it: a submission merged by hand before the intake read it, or a run that stopped between
finishing a job and creating what follows) is resumed by name: `board resume --names A,B` prints
what its last job would release, and `--yes` creates it, as the intake would have then, from the
verdict at the head of the review's report on the board's main. When the job's board pull request
is merged, what follows works on the board's main (a review or a repair names no pull request), an
accepted package is ported with its red team on the roadmap pull request, and a package merged
between two red-team rounds is ported with the next round there. A roadmap with an open job, a
ported one, and one whose last review rejected it are left as they are. A red-team pass that was
closed as `superseded` when its board pull request was merged is reopened, not created again, when
its round resumes after the port.

A GitHub blip never costs a run: every read is tried again after a 5xx answer or a timeout (2, 5
and 15 seconds later); a pull request whose reads still fail is skipped with a line in the log and
the run goes on with the next one (a sync step likewise), and the command exits 1 at the end listing
what it skipped, which the next run takes up. The intake reads the open pull requests' listing once
and uses its objects (no GET per pull request); a pull request whose head, labels and update time are
as at the last run, with a stable outcome (under review, left for the maintainer, not a submission),
is not read again (`intake-prs.json` in the state directory, empty on a fresh runner).

Two things that token cannot reach are skipped, not failed. The claims namespace is another
repository: `board intake` reads it to wait for a worker that holds a review (and to take a lease
for a `reviewing` comment), `board sync` to mirror live leases and release expired ones, and
`board stale` to spare a claim whose lease is live; without access they see no leases (the claim is
still made on the issue, and `board stale` falls back to the issue's inactivity). And the roadmap
repository: `board sync` flips its pull requests' labels (the awaiting ones, and `ai-found-no-errors`, on
exactly while accepted AI reviews cover every roadmap folder of the head and, with `label_waits_for_checks`,
nothing of the pull request is still to be reviewed) and keeps held ones as drafts only with a token that can write there, so a maintainer's own runs (or a token with that access) cover those;
the workflow notes what it skipped. Team membership for `[board] target_filers` comes from
`board/filers.json`, which every run with a maintainer's token keeps current.

The intake merges a submission only when all of these hold:

- its author is an operator of the board: a login in `[board] operators`, one with write access to
  the board, or the operator the job's claim names. An operator who works through a fork without
  write access is admitted by listing the login in `[board] operators`;
- it is against `main`; the job is open, neither blocked nor parked in `needs-references`, and every
  job it follows is done; the author is the job's `requires_operator`, and the marker names the
  author and records the agent and model the job requires;
- it adds or modifies regular files only (no deletion, no rename, no symbolic link, submodule or
  executable), all of them the job's deliverables and report, with no local path and valid JSON and
  TOML; a merge-order change only places the roadmaps it carries;
- its deliverables are at the head (the report, and the triage, design, package or verdict its kind
  delivers) with an outcome the next job can follow: a triage and a verdict the lanes' own checks
  accept, a port report naming the roadmap pull request its author opened;
- its checks passed, and its author is independent where required.

It reads the pull request's files at one head and merges that head only (`sha` on the merge): a push
while it reads, or after, waits for the next run. When a design is accepted it inserts the roadmap
into the merge-order file after its last supplier. With `[redteam] ready_after = true` the last
red-team fix marks the pull request ready for review; otherwise it stays a draft for a human to mark
ready.

A transition the intake starts finishes even when a GitHub write fails on the way: the job is set
`submitted` before its pull request is merged and `done` only once its successors exist, and every
`board intake` finishes a merged submission whose job is still `submitted` (from the most recently
closed pull requests: a run that stopped after the merge, or a maintainer who merged it by hand);
a board pull request is labelled `needs-review` only once its review jobs exist; and a package's last
red-team fix becomes done only once its port exists, a fix left submitted on a merged pull request
being finished by the next scan. The board creates no job twice, so a repeated step is harmless.

Pull requests listed in `hold-draft.txt` in the state directory stay drafts: `board sync` converts
them back if anything marks them ready.

For every job parked in `state:needs-references`, the intake reads the humans' answers after the
latest request (source, local, waive; see [SOURCES.md](SOURCES.md)), records them in the roadmap's
`sources.toml` on the packages repository, and makes the job available again once every key is
answered. Its notes carry a progress marker, so running it every few minutes repeats nothing.

### Importing from the explorer

`board import-explorer --from <checkout of CBirkbeck/tauceti-explorer> [--kinds package,design,target]
[--names A,B] [--yes]` carries the explorer's roadmap work onto this board, once per roadmap, and
prints a table of what it did (a dry run without `--yes`). It reads `research/blueprint/queue.json`
(job states), `issues.json` (explorer issue numbers), `packages/<Name>/` (with its `review.json`),
`readmes/<Name>.md`, `packets/<Name>.json` and the design reviews in `reviews/`. Per roadmap:

| Explorer state | Board job | Files carried to `packages/<Name>/` |
| --- | --- | --- |
| package accepted by an independent review (reviewer `independent-review-...`) | `PORT-<Name>` | README.md, Suggested.lean, metadata.toml, review.json |
| package accepted only by its fixer (reviewer `fix-...`), or not reviewed yet | `REV-PKG-<Name>` | README.md, Suggested.lean, metadata.toml |
| design accepted by its review, not packaged | `PKG-<Name>` | design/README.md (the design), design/plan.json (the packet) |
| design written, its review not done | `REV-DESIGN-<Name>` | design/README.md, design/plan.json |
| design queued, not written (`--kinds target`) | `TARGET-<Name>` | none |

A fixer's acceptance never counts: such a package gets its independent review here. Skipped, with
the reason in the table: a roadmap already ported (its folder on the roadmap repository's main,
active or completed, or an open pull request there adding its README; the table names the pull
request), a roadmap with an explorer job `external` or claimed (in flight), a review
that asks for changes or has no readable verdict, a roadmap the board already has a job for, and one
waiting in an open import pull request. Every job records the explorer job and issue it rests on
(`inputs.explorer`), so reruns import nothing twice.

On the way a README loses its `<a id>` anchor tags (process residue to the package gate; a section
tag's anchor stays), its internal links pointed at the heading slugs, and a roadmap whose `packets/<Name>.json` lists sources gets a
`sources.toml` made from them: each work `uncertified` (licence class `none`, since the board has
fetched none), with the URL, arXiv id, edition and the SHA-256 of the copy the explorer read; a lane
that fetches one with `sources fetch --id <id>` records it as certified. Once the pull requests are
open, the packages and accepted designs among them are inserted into the merge order on the board's
main after their last suppliers, in one commit (the outcome column says so).

Files never reach the board by a direct push: each roadmap gets one pull request from your fork,
after the submission gates have passed on its files, with a marker naming the job. `board intake`
merges an import pull request only from an owner, member or collaborator, only with the marker's
files under the named roadmaps' folders and passing checks, and only then creates the job. A
TARGET job carries no files and is created at once.

`targets import-intentions` turns open issues of the content repository that carry every label of
`[board] intention_labels` into TARGET jobs, oldest first, at most `--limit` (default 10) per run,
or one with `--number N`. Each intention is imported once: the mapping is kept in `intentions.json`
in the state directory, and an intention a board job already names is never imported again even if
that file is lost. The intention's text is quoted into the job as data; the triage decides whether
it asks for a new roadmap, a Part II, or is owned already.

### Roadmap reports

A Tau Ceti worker that finds a roadmap statement wrong (false, missing a hypothesis, a pinned
`Suggested.lean` statement it cannot prove, ...) says so in its library pull request: a `### Roadmap
report` section and a marker `<!--tauceti-roadmap-report:v1 {...}-->` naming the roadmap, the file, the
roadmap commit it read, a verbatim anchor, the kind and the Tau Ceti declarations that refute or
replace the statement.

A pull request merged on either forge, GitHub or Forgejo, lands on the library's one `main` as a
single commit whose message carries its description, markers included, and a `Source-PR:` trailer
naming it. With `[reports] enabled = true`, every `board sync` runs one GitHub commit search on that
main for the marker, for commits made in the last `lookback_days` days (default 3, so a run every day
or two misses nothing; a merge-queue commit is dated when the queue made it, which can be a little
before it lands, and three days cover that). Being on main is the merge, so nothing else is checked.
It keeps no state. A search GitHub marks incomplete, or one with more than 300 results, files nothing
that run (logged). A report's source is the pull request its commit's `Source-PR:` trailer names (a
GitHub or Forgejo link), or the commit when it has none. The worker's account is the commit message's
`### Roadmap report` section, up to the next heading, marker, signature or trailer. For each valid
marker whose anchor is in the named file on the roadmap repository's main (active or completed
directory), the board files a `REPORT-<Leaf>~k` job, at most `per_run` a run, with the report's
fields, the source link and the worker's own account quoted as data. A report the board already has
a REPORT job for (the same roadmap, file and anchor, open or closed) gets one note on that job naming
the new source, and nothing else. A marker that is not valid, or whose anchor main does not hold, is
logged and skipped.

A worker whose round ends with no pull request, because the statement it was given is wrong, has no
description to carry its report. It comments the same `### Roadmap report` section and marker on the
library's collecting issue instead (workers cannot post on the board). An issue is a collecting issue
because it carries a label, and only people with triage rights on the library can apply one, so nobody
else can make one. To turn this on, create the label on the library (`roadmap-reports`, say), open an
issue that tells workers what to post, apply the label to it, and put the label's name in `[reports]
collecting_label`. Every `board sync` then lists the library's issues carrying the label, open or
closed, updated in the last `lookback_days` days (pull requests with it are ignored), and reads each
one's comments created or edited in that window. At most 5 issues and 300 comments an issue are read;
a listing that fails or finds more issues does nothing for this source that run, an issue whose
comments cannot be read is skipped that run, and the commit search goes on either way (all logged).
Only comments whose author association is in `collecting_associations` count (default `OWNER`,
`MEMBER`, `COLLABORATOR`, `CONTRIBUTOR`: anyone can comment on a public issue); any other is logged and
skipped. A comment's report goes through the same checks, with the comment's link as its source. Its
job says, in its body, that the report comes from a round that opened no pull request and that nothing
in it has been reviewed, and its spec records `via = "collecting-issue"`. A report seen both in a merged
commit and on an issue is one job with two sources: the body is the one written when the job was
filed, and the later source gets the usual one-line note. An edited comment is read again and changes
nothing.

GitHub limits how many comments one issue holds. When the collecting issue nears that limit, rotate:
open a new issue, give it the label, and close the old one (keeping its label). The old issue is still
read until it has gone `lookback_days` without an update, so reports posted just before the rotation
are not lost; workers find the open issue with the label.

Rounds that work on the library's Forgejo instance report the same way on a collecting issue there.
To turn this on, create a label of the same name on the Forgejo repository, open an issue there, apply
the label, and set `[reports] forgejo` to the instance's https base URL (`forgejo_repository` only when
the repository's OWNER/NAME differs from the library's on GitHub). Every `board sync` then also lists
that repository's issues with the label (`type=issues`, so pull requests are left out; at most 5) and
reads their comments edited within the window, without a token, through the same pipeline; rotation
works as on GitHub. Forgejo reports no author association, so on Forgejo every account's comment
counts. That rests on two things: only people with write access can apply the label, and the
instance's registration is closed, so every account is one the project provisioned. Re-check the
second whenever the instance's sign-up settings change (an external login that creates accounts
counts as open registration); to narrow it, list the logins that may report in `forgejo_logins`. A
Forgejo read that fails is logged and skips that source for the run; the commit search and the GitHub
issues go on.

A worker of the `report` lane (on the review models unless `[agents.lanes.report]` says otherwise)
triages each REPORT job read-only: it reads the reported file on the roadmap repository's main and
submits `packages/<Leaf>/reports/REPORT-<Leaf>~k.md`, whose first lines are `Triage (<agent>) of
<JOB> at <sha7>` and `Verdict: confirmed | rejected | needs-human`, with `## Evidence` and, for
`confirmed`, `## Correction`. The intake merges it like any submission. A `rejected` job is then
done and closed. A `confirmed` or `needs-human` one gets the verdict and its correction (or
evidence) posted once and is set `blocked`, its issue open: a person corrects the roadmap with a pull
request on the roadmap repository, or says why not, and closes the issue. The board never decides
that a report is fixed, and never triages a job twice: a person who wants another look takes it
themselves.

## The state directory

`$TAUCETI_PROJECT_STATE`, else `$XDG_STATE_HOME/tauceti/projects/<project>/`, else
`~/.local/state/tauceti/projects/<project>/`. Files that used to live in `/tmp` on the maintainer's
machine are here:

| Path | What |
| --- | --- |
| `workers/<id>/board`, `content` | the worker's checkouts of the packages and content repositories |
| `workers/<id>/port/<Name>`, `pr/<Name>` | worktrees for the port lane and for work on a pull request branch; their `.lake/packages` is a link to `lake/<pin>/packages`; removed after the lane submits, and at worker start when the roadmap has no open job (only git worktrees of the content checkout under `pr/` and `port/`; `build/` holds the worker's snapshot of the briefs and is never swept) |
| `lake/<pin>/packages` | the machine's one copy of the Lake packages (Mathlib and Tau Ceti oleans, about 16 GB) per pin of the content repository's manifest, toolchain and lakefile, shared by every worktree of every worker; `lake exe cache get` fills it once (`.ready` marks it, with the pin) |
| `workers/<id>/jobs/<JOB>/` | brief, agent logs (`run-N.out` with START/USAGE/MODEL-CHANGED/EXIT lines, `run-N.err`, the raw events `run-N.jsonl`), scratch (with the worker's `citations.md` and `signatures.md`), problems, gate result, `usage.jsonl`, the pin a build job waits for (`lake-wait.json`, see "Disk space") and a targeted build refused for disk space (`build-wait.txt`); removed by its worker once nothing has written to it for `[worker] keep_job_days` days (default 3), unless a submission of the job is still to be finished (`pending-push.json`); of a job whose last run's session changed model only `model-changed.txt` stays, for the job's next round |
| `workers/<id>/usage.jsonl` | the tokens of every agent run of this worker (`tauceti-roadmap usage`) |
| `open-roadmaps/mirror.git`, `open-roadmaps/index.json` | the bare mirror of the roadmap repository with the head of every open roadmap pull request (`refs/open/<n>`), and their index; shared by the host's workers, rebuilt at most every half hour |
| `open-roadmaps/tokens-<pin>.txt` | the identifiers of the pinned Mathlib and Tau Ceti sources, for `roadmaps resolve` |
| `library-modules/<package>-<url hash>-<rev>.txt` | the `.lean` files of a pinned library package at one commit (Tau Ceti about 4 MB, Mathlib 0.4 MB), listed once from a fetch without blobs, for the approval label's check of imports and `roadmaps stale-imports`; `.fetch-*` is a fetch under way |
| `workers/<id>/attempts.json` | failures per job on this worker |
| `workers/<id>/pending-push.json`, `workers/<id>/jobs/<JOB>/pending-push/` | submissions that stopped part-way (a failed push or comment, a lost lease, a crash): the record (commits, branch, pull request, the steps `outstanding` and `done`) and the run (the job's deliverables, and the content commit as a bundle and a `refs/tauceti-pending/` ref): the next attempt on this worker finishes them without running the agent |
| `workers/<id>/rounds.log` | every line the worker printed, timestamped (what `tail` follows) |
| `workers/<id>/worker.lock` | locked by the worker's running process (its pid and host inside): a second process with the same id exits |
| `workers/<id>/jobs/<JOB>/unsubmitted/` | what the job's last round that left anything left in the board checkout beyond the board's main, set aside before the next round reset it |
| `rev/<pr>/` | read-only checkouts of open roadmap pull requests at their heads (was `/tmp/rev/<pr>`) |
| `prs.json` | open roadmap pull requests: number, roadmap, head, branch, owner (was `/tmp/rev-list.txt` and `/tmp/watch-prs`) |
| `claims/<repo>.git` | scratch object store for lease refs |
| `design-ledger.jsonl` | design jobs started per operator per day |
| `hold-draft.txt` | pull requests that must stay drafts (was `/tmp/hold-draft.txt`) |
| `stacks.toml` | stacked pull requests, `child = parent` (was hard-coded in merge_order.py) |
| `external-deps.json` | other authors' roadmap pull requests a pull request depends on that the scan cannot see, added to what it finds (was `/tmp/ext-deps.json`; ext_deps.py's shape is read too) |
| `other-prs.json` | the roadmap folders other authors' open pull requests add, by head (the scan's cache) |
| `dropped-external.txt` | other authors' pull requests that never count as dependencies, one number per line (was `decycle/DROPPED_EXTERNAL.txt`) |
| `mutual.txt` | `<pr> <other-pr>` pairs that cite each other: no whole-pull-request order between them, and an acyclic stage-level graph (was `decycle/MUTUAL.txt`) |
| `sources/<sha256>.<ext>`, `sources/<sha256>.txt` | the sources cache: fetched files and their line-numbered texts (see SOURCES.md) |
| `sources/local-index.json` | hashes of the texts in `[sources] local_dirs`, by path, size and modification time |
| `intentions.json` | intentions already imported: `<owner>/<repo>#<n>` → TARGET job and board issue |
| `workers/<id>/jobs/<JOB>/scratch/needs-references.toml` | the job's open request (`.previous.toml`: the one a resumed run archived) |
| `tauceti-roadmap.toml` | the saved copy of a configuration given as a URL |

`[gates] dropped_names_file` and a `merge_order_repo = "local"` order file are also relative to it.

## The sandbox profile (optional, off by default)

The bundled files are in the installed package's `sandbox/` folder.

* **off** (the default): the agent runs directly on the host as the operator, with the operator's
  home directory and permissions. It can read and write everything that account can (other
  workers' state, the `gh`, git and SSH credentials in the home directory) and reach any host; it
  runs with every permission check of its CLI turned off. What it does not get is a GitHub token
  in its environment, and a Claude agent's shell commands pass the hook below. Run workers in
  `off` only under an account that holds nothing an agent must not read.
* **proxy**: run `python3 -I sandbox/allowproxy.py` (127.0.0.1:3128 and a unix socket). It allows
  and logs every host except the deny lists (exfiltration channels and pirate mirrors, plus your own
  `deny.txt` in `~/.local/state/tauceti/allowproxy/`). Set `[sandbox] profile = "proxy"`. The agent
  gets the proxy variables; a program that ignores them still goes direct.
* **netjail**: build `cc -O2 -Wall -o netjail sandbox/netjail.c`, grant it user namespaces with
  `sandbox/netjail.apparmor` on Ubuntu, set `profile = "netjail"` and `netjail = "<path>"`. The agent
  then runs in a private network namespace whose only route out is the proxy.
* **Claude hook**: with `claude_hook = true`, Claude agents get a PreToolUse hook (`url-guard.py`)
  that refuses to execute fetched content, raw network tools, proxy changes and credential reads in
  shell commands; the CLI's own file tools do not pass through it.

`proxy` and `netjail` confine the network only: neither isolates the filesystem or credentials.

A requested profile fails closed. When the jail cannot start or nothing listens at `proxy_url`,
`work` refuses to start, and a worker whose sandbox breaks while it runs releases the job at hand
(not counted against it) and exits with status 1, the reason on stderr and in the round log; it
never runs an agent without the sandbox and never goes on to the next job. `doctor` reports both
as failures.

**Another launcher.** `netjail` may name any program that keeps the bundled jail's contract, a
container launcher for instance. The worker runs `<netjail> <agent argv...>` with:

* the brief on stdin, and the agent's JSON events read from stdout (stderr goes to the run's
  `.err` log);
* the job's workspace as the working directory;
* the agent's trimmed environment (home, path, locale, the agent's config directory and API key,
  never a GitHub token), plus `NETJAIL_FORWARDER`, the path of the bundled `nsforward.py`, which the
  bundled jail runs inside the namespace and another launcher may ignore;
* the launcher in its own process group, killed as a group (SIGKILL) on the wall-clock timeout, on
  a stop, or when the worker can no longer read the agent's events: a launcher whose agent outlives
  it (a container a daemon runs) must stop it some other way.

The launcher runs the agent in that directory with that environment and exits with the agent's
exit status. The worker calls `<netjail> /usr/bin/true` (exit 0) to decide that it is usable.

Agents always run with a minimal environment: no GitHub token is passed to them; the worker makes
every GitHub write itself after checking the result. None of these profiles separates the agent
from the operator's files, and TauCetiWorker's `--bubble` sandbox is not connected to this harness.
Isolating the agents' filesystem and credentials at the operating-system level (only the job's
workspace writable, the sources read-only, the harness's credentials and other workers' state out of
reach) is not built yet.

## What a human does when

* **A target**: use the issue template on the board (or `targets file`). For now only the logins and
  teams of `[board] target_filers` file targets (here the members of the TauCetiProject `humans`
  team, and `roed-math`): `board sync` closes a target issue from anyone else with one comment and
  the `not-a-filer` label, and `targets file` refuses. Team members are read through the API and
  kept for an hour in the state directory; a token that cannot read the organisation (the board
  workflow's) uses the last list it read, then `board/filers.json` in the board repository, which
  every run that can read the team keeps current; with no list at all nothing is closed. `board sync` turns it into a
  `TARGET-Name` job; the triage decides new roadmap, Part II, duplicate, or a merge into another
  open target or design. Many targets at once: `targets file-many --from targets.toml --yes` (a
  TOML file of `[[target]]` tables or a JSON Lines file, with `statement`, `why` and optionally
  `sources`, `name`, `licence`, `title`); an entry whose roadmap name the board already has, as a
  target issue or a job, is skipped, so a list can be filed again after it grows.
* **A `needs-references` request**: answer each key in a comment on the job, one line each:
  `source: KEY <DOI, arXiv id or URL>`, `local: KEY <file name>` (operators hold the text in
  `[sources] local_dirs`; only a worker whose operator holds it resumes the job), or `waive: KEY`
  (the citation is then cited by its locator alone, as `waived`). Never attach a file: sources never
  enter a repository or an issue, and attachments are not downloaded. The board's intake records the
  answers and makes the job available again once every key is answered. A `source:` whose host
  does not answer is tried again a few times over the next hour (one note says so); if it still
  fails, or the failure is not network trouble, the request is posted again and you answer anew.
* **An intention** on the roadmap repository becomes a TARGET job when the maintainer runs
  `targets import-intentions`; there is nothing else to do.
* **A draft pull request**: review it on GitHub. Your comments feed the gate lane; the reply answers
  every point, and the labels flip between awaiting-author and awaiting-review. Merging is yours.
  A long review is read as a whole: a settled phrase inside a condition ("the boundary is clean once
  item 3 is addressed", "I would approve if ...") settles nothing, and a report with a `Requested
  changes` heading or a verdict of minor or major changes waits for an answer whatever else it says
  (`replies.settles`, `replies.CHANGES`).
  A review that points out errors (requested changes, an inline comment, or words such as "false" or
  "please fix") takes `ai-found-no-errors` off until it is answered; one that found no errors and asks a
  question leaves it (see the AI review section).
  A request the gate round cannot carry out (renaming the roadmap, a change outside its folder, the
  pull request's base or branch, a setting, the author's decision) is left to the operator: the
  reply says it stays open for the pull request's author, the pull request stays awaiting-author,
  and the round's job is `state:blocked` with what is to be done (`status` shows it). See the change
  made (or have the author decide against it); then a comment of the author's side on the pull
  request settles it, and the next `board sync` closes the round (see "Requests a gate round cannot
  carry out").
  The reply records the exact reviews and comments it answers (an HTML comment at its end), so a
  review posted or edited while the gate works stays awaiting-author and gets its own round; a
  comment of the branch owner's acknowledges nothing once the pull request has such a reply, unless
  it is written in a reply form: `Fixed in <sha7> …`, `… (reply to the review)`, or a hand answer
  that opens `Reply to `. One that addresses a reviewer as `@login` in its own words (not in code, a
  quoted line or an HTML comment) still answers that reviewer's reviews and comments older than it,
  inline comments included, and nobody else's, nor one of the board's own AI reviews posted under
  that login: `@<login>, all three findings are fixed in <sha7>`.
  On a pull request of the pool, another pool member's comment in their own words is a review. A
  note that only says what was done to the branch must open with one of `[replies]
  housekeeping_prefixes` (`Merged main into this branch`, `Housekeeping at <sha7>`, …): it is then
  neither a review nor a reply, and the labels stay as they are. A comment under a login of `[roadmap]
  review_bot_logins` (the review identity, see "Running a fleet") is read as such a pool member's on
  every pull request, the pool's and others', and is never a word of the author's side.
  A comment of the author's side (the author's, or another answerer's in reply form) that opens with
  an attribution line, a first line that only says who or what wrote it, is read from the text after
  that line: a review marker in the line (`*🤖 Written by Claude (Opus 5.5)*`) does not make it a
  review, so such a reply that opens with thanks answers the reviews before it, whether or not its
  author is in the pool. An attribution line opens, after emphasis marks, emoji and shortcodes, with
  `Written by`, `Written with`, `Drafted by`, `Drafted with`, `Generated by`, `Generated with`,
  `Posted by` or `Posted for … by` (any case), is at most 100 characters long and names no review
  (`review`, `re-review` and `verdict` do not occur in it). A review marker right after the line
  (`🤖 AI-assisted review …`, the board's `🤖 AI review (…`) still makes the comment a review; an
  attribution at the end of a comment, a comment by anyone else and a maintainer's review are read
  as before. A speaker prefix is read the same way: an opening `<name> says:` (`:robot: Claude
  says:`, `**Codex says:**`; the name at most four words, not a sentence, naming no review, the colon
  required), the answer following on the same line or after blank lines. A speaker that is one of
  `review_markers` (`ChatGPT says:`) is a review tool speaking, and the comment stays a review.
  A round is under way only while its issue is open. Closing a job issue by hand ends the round
  whatever state label it still carries: the next review of that roadmap gets its round.
  A maintainer whose login is also the one the workers act as is the author of every worker-ported
  draft, so on those drafts their comments would read as the author's own replies. List that login
  in `[replies] maintainer_logins` and open each review with `[replies] maintainer_review_prefix`
  (default `Maintainer review`; case-insensitive, emoji and whitespace before it allowed), for
  example `gh pr review <n> --comment --body "Maintainer review of Suggested.lean: ..."`. Such a
  review or issue comment counts as anyone else's review: the next `board sync` flips the draft to
  awaiting-author and creates its GATE job, and the gate lane answers it with its inline comments.
  Every other comment of that login on its own drafts stays a reply; the gate lane's replies open
  with `Fixed in`, never with the prefix.
* **The configuration and the prompts** are CODEOWNERS-protected; changes go through review.

## Known limits of this version

* Comments on a Forgejo collecting issue count from any account unless `[reports] forgejo_logins` lists
  some: this assumes the instance's registration stays closed (see "Roadmap reports").
* A REPORT job id is triaged once. If its merged triage cannot be read when the intake finishes it,
  the job stays `submitted` and `reconcile_merged` tries again, but only while the submission is among
  the 50 most recently closed board pull requests; after that a person moves or closes the job.

* The harness runs standalone; running the lanes as TauCetiWorker `only=` kinds, with its quota
  pacing, dashboard and Bubble sandbox, is the intended integration.
* Two workers of the branch owner may run a red-team fix and a gate round on the same pull request
  at once; the branch push uses `--force-with-lease`, so one of them fails and retries rather than
  overwriting the other.
* Leases and the board lock are not fencing tokens: a writer stops at the first write after it
  notices the loss, but a write already under way when the lease lapses still lands, and the board
  does not check which attempt a submission or a state change comes from. The conditional release
  reads the issue and then writes it, so a change made in between is overwritten.
* The citation resolver and the lost-binder flags are heuristics: a citation written in running
  prose, a generated Lean name (`to_additive`, `simps`, a structure projection) or a binder named
  otherwise than `h…` can be missed or flagged wrongly. They are leads for the agent, never gates.
* The sibling checkouts (`rev/<pr>/`), the merge-order chain and the push gate's sibling READMEs still
  come from the pull requests labelled `[roadmap] pr_label`; the index of every open roadmap pull
  request feeds the agents' search and the citation resolver only.
* A job parked for references is run again from the start once answered; its earlier partial work
  stays only in that worker's job folder (`unsubmitted/`).
* A red-team pass or red-team fix on a roadmap pull request closed without a merge is not closed: each
  worker process that claims it releases it as `setup-failed` (`pull request #N is not an open roadmap
  pull request`), and it runs again if the pull request is reopened. Close its issue by hand once the
  pull request is abandoned.
* A `local:` requirement is recorded on the answered job only: a later job of the roadmap (its
  review, say) that needs the text runs on any worker and lists the text as unavailable when its
  operator does not hold it.
* The weekly digest issue of open `needs-references` requests is not implemented; use the label.
* The intake reads a request only from the board's logins and `[sources] request_associations`: an
  operator with no association on the board yet (before a first merged submission) has their request
  ignored, and a maintainer reposts it with `sources request ... --post`.
* Which README sections get a sharded red-team pass is a heuristic on the headings (layers, and
  sections with bold-labelled statements, numbered subsections or Lean, minus framing sections).
* The dropped-names file lives in each host's state directory, so every operator keeps a copy.
