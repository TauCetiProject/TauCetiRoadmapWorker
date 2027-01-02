"""Project configuration: `tauceti-roadmap.toml`.

The file is human-owned (CODEOWNERS) and public: it never contains credentials. It is selected in
this order: `--conf PATH_OR_HTTPS_URL`, `$TAUCETI_ROADMAP_CONF`, `./tauceti-roadmap.toml`, then
`tauceti-roadmap.toml` at the root of the current git checkout. A URL is fetched once and saved
in the project state directory, as TauCetiTools does with `tauceti.toml`.

Every field is documented in `tauceti-roadmap.toml.example`; the dataclasses below carry the
defaults, so a minimal file needs only `[project] name` and `[repositories] content`.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import re
import subprocess
import time
import tomllib
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

from . import paths

AGENTS = ("codex", "claude")
# Job stages, closest to delivery first: what `[board] priority` orders. A review of a roadmap pull
# request comes after the repairs of pull requests in flight (gate rounds, red-team fixes); the triage of a
# roadmap report reads a roadmap on main; the errata of a roadmap's sources deliver nothing to its pull
# request: they come last.
STAGE_ORDER = ("GATE", "PORT", "FIX-RT", "PRREVIEW", "RT", "FIX-PKG", "REV-PKG", "PKG", "FIX-DESIGN", "REV-DESIGN",
               "DESIGN", "TARGET", "REPORT", "ERRATA")
# A lane with no `[agents.lanes.<kind>]` table of its own runs on the models of this one: the errata of
# a roadmap's sources, the reviews of roadmap pull requests and the triage of roadmap reports run on the
# review models.
LANE_FALLBACK = {"errata": "review", "prreview": "review", "report": "review"}
SANDBOX_PROFILES = ("off", "proxy", "netjail")
# What an operator's overlay (`--overlay`, `$TAUCETI_ROADMAP_OVERLAY`) may set over the project file:
# settings of the host or the operator, never the board's rules. None: every key of the table.
OVERLAY_KEYS = {"sandbox": None, "worker": None, "board": ("dispatch",), "sources": ("local_dirs",),
                "agents": ("timeout_minutes",)}
DEFAULT_OVERLAY = "~/.config/tauceti/roadmap-overlay.toml"      # read when no overlay is named and it is there
LICENCE_CLASSES = ("open-repository", "publisher-open", "author-page", "institutional", "operator-local")
# GitHub's author_association values: who may answer a `needs-references` request.
ASSOCIATIONS = ("OWNER", "MEMBER", "COLLABORATOR", "CONTRIBUTOR", "FIRST_TIME_CONTRIBUTOR", "FIRST_TIMER", "NONE")
REPO_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
SCHEMA_VERSIONS = (1, 2)    # the `schema_version` values this worker reads
# The version from which a key may be set: a worker that does not know the key refuses the version (it reads
# only those it knows), where it would read the file with the key as an unknown one and act on it wrongly.
# `[roadmap] review_bot_logins`: a worker that does not read it takes every comment the review identity
# writes for another party's review, which it files gate rounds to answer.
SCHEMA_SINCE = {"roadmap.review_bot_logins": 2}


class ConfigError(Exception):
    pass


@dataclass
class Project:
    name: str = ""
    branch: str = "main"


@dataclass
class Repositories:
    content: str = "TauCetiProject/TauCetiRoadmap"
    board: str = ""
    packages: str = ""
    claims: str = ""
    library: str = "TauCetiProject/TauCeti"

    def board_repo(self) -> str:
        return self.board or self.content

    def packages_repo(self) -> str:
        return self.packages or self.board_repo()


@dataclass
class Board:
    namespace_label: str = "roadmap-job"
    packages_dir: str = "packages"
    max_rounds: int = 3
    # A design or package review whose every finding is P3 ends with its repair: when the repair round
    # changed at most `[prreview] small_change_lines` lines of the package folder and nothing outside
    # it, no further review round is filed. The package goes on as an accepted one (its red team, or
    # its port); the design is merged and its package follows.
    settle_minor: bool = False
    bot_logins: list[str] = field(default_factory=lambda: ["github-actions[bot]"])
    stale_hours: float = 24.0
    intentions: bool = True
    # `targets import-intentions` imports open issues of the content repository carrying all of these.
    intention_labels: list[str] = field(default_factory=lambda: ["intention"])
    # Who may file targets: logins, or teams as "team:<org>/<slug>". Empty: anyone.
    target_filers: list[str] = field(default_factory=list)
    # The project's operators, besides every login the claims namespace records (empty: the running
    # login). Their open roadmap pull requests in the merge order count as ours in a "Merge order"
    # paragraph, whoever opened them and however.
    operators: list[str] = field(default_factory=list)
    # Who may answer a needs-references request with `source:` (a legal source they have checked,
    # fetched whatever its host's licence class, except a denied host): logins or "team:<org>/<slug>".
    # Empty: the target filers and the operators.
    reference_answerers: list[str] = field(default_factory=list)
    # The order in which a worker takes jobs: first those whose roadmap descends from a target a human
    # filed (`human_first`), then imported ones; within each, by stage in this order (within PRREVIEW,
    # the re-reviews of a repaired head first), then oldest first.
    # After every round that submitted, parked, blocked or released a job, the worker asks GitHub to
    # run the board workflow now (`gh workflow run <dispatch_workflow>`, needs a token that may dispatch
    # it; the workflow's concurrency group collapses bursts): GitHub's schedule is unreliable.
    dispatch: bool = True
    dispatch_workflow: str = "board.yml"
    human_first: bool = True
    priority: list[str] = field(default_factory=lambda: list(STAGE_ORDER))
    # `board sync` reads the open roadmap pull requests (each with its reviews, issue comments and inline
    # comments) and the verdicts of finished reviews by GraphQL, this many pull requests per query,
    # instead of four REST requests per pull request (0: by REST, as before). REST still reads a pull
    # request with more than a page of anything, and every one of a query that fails.
    graphql_batch: int = 15


@dataclass
class Roadmap:
    active_dir: str = "TauCetiRoadmap"
    completed_dir: str = "Completed"
    merge_order_repo: str = "packages"
    merge_order_file: str = "merge-order/ORDER.txt"
    pr_label: str = "roadmap-worker"
    open_as_draft: bool = True
    main_extended: list[str] = field(default_factory=list)
    # The pool (2026-10-27): operators who may act for one another on managed roadmap pull requests.
    # A pull request whose author is in the pool gets gate rounds any pool member may take; a pool
    # member's reply counts as the author's reply, and the repair is pushed onto the pull request's
    # own branch. Pull requests of authors outside the pool stay with their author.
    pool: list[str] = field(default_factory=list)
    # The logins (`<slug>[bot]`) of the GitHub Apps under which this project's hosts write their reviews,
    # replies, housekeeping notes and labels on roadmap pull requests (`[worker] review_token_command`).
    # A comment under one of them is read as the same comment of a pool member: one of the board's own
    # reviews, replies and notes, never a review by another party, nor a person's word for the author.
    # A file that lists one says `schema_version = 2` (`SCHEMA_SINCE`), so that a worker too old to read the
    # list refuses it. Only an App whose key the project's hosts alone hold: its comments get a pool member's
    # trust. Empty: no comment is read so, and no host writes under a review identity.
    review_bot_logins: list[str] = field(default_factory=list)
    # What a roadmap does with a statement its supplier does not state. "contract": it declares a supplier
    # gap (`gap:<slug>`, a `What <Supplier> must provide` line) that the intake announces and a review
    # may accept conditionally. "add": it leaves no gap; the same pull request adds the statement to the
    # supplier as a new section at the end of one of its layers (`additions.supplier_addition`), or
    # states it in the roadmap itself, and every gate, brief and review holds to that.
    supplier_gaps: str = "contract"


SUPPLIER_GAP_MODES = ("contract", "add")


def adds_to_suppliers(cfg) -> bool:
    """Whether the configuration has a roadmap add what its suppliers lack (`[roadmap] supplier_gaps =
    "add"`); False for any configuration without the key (a test's stand-in included)."""
    return getattr(getattr(cfg, "roadmap", None), "supplier_gaps", "contract") == "add"


def gap_mode(cfg) -> str:
    """`[roadmap] supplier_gaps`, "contract" when the configuration has no such key."""
    return "add" if adds_to_suppliers(cfg) else "contract"


# The mode stamp: the key a review's marker, a pinned brief's marker, a verdict record and a port's pull-request
# marker carry, with the value "add", when they were made under `[roadmap] supplier_gaps = "add"`. A record
# without it was made under "contract", and is read under "contract" after the switch too.
STAMP = "supplier_gaps"


def stamp(mode: str) -> dict:
    """The mode stamp a marker or record made in `mode` carries: none under "contract"."""
    return {STAMP: "add"} if mode == "add" else {}


def stamped(record) -> str:
    """The mode a marker or record was made in: "add" when it carries the stamp, else "contract"."""
    return "add" if isinstance(record, dict) and record.get(STAMP) == "add" else "contract"


def held_mode(cfg, record) -> str:
    """The mode what `record` stamps (a job's inputs, a port marker) is held to: its stamp under "add",
    "contract" under "contract" whatever it carries."""
    return "add" if adds_to_suppliers(cfg) and stamped(record) == "add" else "contract"


@dataclass
class Gates:
    build: str = "lake build {module}"
    elaborate: str = "lake env lean {file}"
    max_lean_lines: int = 5000
    # Not read: `Suggested.lean` imports the Mathlib modules it needs (`gates.scan_lean_imports`), so
    # `import Mathlib.<Module>` is the correct form. Accepted so that a configuration that sets it loads.
    forbid_mathlib_subimports: bool = True
    forbidden_patterns: list[str] = field(default_factory=list)
    dropped_names_file: str = ""
    outside_folder_allow: list[str] = field(default_factory=list)
    require_depcheck: bool = True
    # Run the content checkout's `.github/scripts/check_sections.py` in the gates (skipped where absent).
    require_section_check: bool = True
    # The files a roadmap folder may hold besides `*.lean` files (always allowed) and the folders of
    # nested roadmaps; anything else in it is a `stray-files` hit of the push gate.
    roadmap_files: list[str] = field(default_factory=lambda: ["README.md", "Suggested.lean", "metadata.toml"])


@dataclass
class RedTeamPass:
    agent: str = "codex"
    model: str = ""


@dataclass
class RedTeam:
    rounds: int = 2
    passes: list[RedTeamPass] = field(default_factory=lambda: [RedTeamPass("codex"), RedTeamPass("claude")])
    sharded: bool = False
    shard_max: int = 8
    ready_after: bool = False
    # Whether a red-team pass must be independent of the package's fix rounds too (`FIX-PKG-X~k`),
    # besides the package's first author and the red-team fix before it. An independent review
    # accepted the package after each fix round, so a single-operator project whose pinned pass
    # model once wrote a fix round can switch this off instead of leaving the pass without a taker.
    independent_of_fix_rounds: bool = True


@dataclass
class Design:
    daily_cap: int = 2


@dataclass
class LaneAgent:
    agent: str = ""          # pin the family (codex | claude); '' leaves it to the worker
    model: str = ""          # pin the model of `agent` (or of the default family)
    codex_model: str = ""    # pin the model per family, leaving the family free
    claude_model: str = ""


@dataclass
class Agents:
    default: str = "codex"
    codex_model: str = "gpt-6.1-sol"
    claude_model: str = "claude-opus-5-5"
    timeout_minutes: int = 360
    lanes: dict[str, LaneAgent] = field(default_factory=dict)


@dataclass
class Sources:
    allow: dict[str, list[str]] = field(default_factory=lambda: {
        "open-repository": ["arxiv.org", ".arxiv.org", "hal.science", ".hal.science", ".archives-ouvertes.fr",
                            "numdam.org", ".numdam.org",
                            "gdz.sub.uni-goettingen.de", "eudml.org", ".eudml.org", "projecteuclid.org",
                            "stacks.math.columbia.edu", "zbmath.org", ".zbmath.org"],
        "publisher-open": ["doi.org"],
        "author-page": [],
        "institutional": [],
    })
    deny: list[str] = field(default_factory=lambda: [
        ".libgen.is", ".libgen.rs", ".libgen.li", ".sci-hub.se", ".sci-hub.st", ".sci-hub.ru",
        ".z-lib.org", ".z-library.sk", ".annas-archive.org", ".library.lol", ".booksc.org",
    ])
    uncertified_ok: bool = True
    # Directories of texts the operator already holds (licence class operator-local); `~` is expanded.
    local_dirs: list[str] = field(default_factory=list)
    # Hosts whose pages are paywalled: never fetched, so a citation that resolves only there is
    # recorded as uncertified. DOIs with these prefixes are not even resolved.
    paywalled: list[str] = field(default_factory=lambda: [
        ".sciencedirect.com", ".elsevier.com", ".springer.com", ".springerlink.com", ".springernature.com"])
    paywalled_doi_prefixes: list[str] = field(default_factory=lambda: ["10.1016", "10.1007"])
    user_agent: str = ""
    max_megabytes: int = 200
    ocr: bool = False
    ocr_dpi: int = 300
    ocr_min_chars: int = 250
    # Who may answer a needs-references request (name a source, name a local file, waive).
    answer_associations: list[str] = field(default_factory=lambda: ["OWNER", "MEMBER", "COLLABORATOR"])
    # Whose request comments the intake reads (the board's bot logins always count): operators post
    # them, and an operator whose submissions were merged is at least a CONTRIBUTOR.
    request_associations: list[str] = field(default_factory=lambda: ["OWNER", "MEMBER", "COLLABORATOR",
                                                                      "CONTRIBUTOR"])
    # How many times a `source:` answer whose fetch failed for network trouble (a timeout, a refused
    # connection, a 5xx) is tried again on later intake runs before the request is raised again.
    answer_retries: int = 3


@dataclass
class Sandbox:
    profile: str = "off"
    proxy_url: str = "http://127.0.0.1:3128"
    netjail: str = ""
    claude_hook: bool = True


@dataclass
class Replies:
    review_markers: list[str] = field(default_factory=lambda: [
        "ChatGPT", "GPT-", "Astra", "\U0001f916", ":robot:", "AI-assisted", "Deep re-review", "Deep review"])
    approvers: list[str] = field(default_factory=list)
    ignore_logins: list[str] = field(default_factory=lambda: ["github-actions[bot]"])
    awaiting_author: str = "awaiting-author"
    awaiting_review: str = "awaiting-review"
    housekeeping_prefixes: list[str] = field(default_factory=lambda: [
        "Red-team repairs at", "Scope change at", "Supplier change at", "Ownership change at", "Housekeeping at",
        "Merged main into this branch", "Owner's request applied at"])
    # Logins of maintainers who may act as the same login as the workers: their review or comment that
    # opens with `maintainer_review_prefix` (case-insensitive, after optional emoji) is a review even
    # on a pull request that login owns.
    maintainer_logins: list[str] = field(default_factory=list)
    maintainer_review_prefix: str = "Maintainer review"
    # The words of an unanswered review (or comment) that state an error or ask for a correction
    # (`replies.states_errors`): while such a review by someone other than the author's side waits for an
    # answer, `[prreview] label` is off the pull request (`intake.errors_hold`). Whole words, any case, a
    # plural or -ly ending allowed; read in the reviewer's prose (code, quoted lines and HTML comments
    # aside) once the negated forms ("no errors", "did not find any errors", "without error", ...) are
    # removed. A review in state CHANGES_REQUESTED, or one with an inline comment its thread has not
    # answered, points out errors whatever its words. [] = the words alone never do.
    error_cues: list[str] = field(default_factory=lambda: [
        "incorrect", "wrong", "false", "counterexample", "does not hold", "fails", "missing hypothesis",
        "missing hypotheses", "please correct", "please fix", "please replace", "reversed", "typo", "error"])


@dataclass
class Prompts:
    extra_rules_file: str = ""


@dataclass
class Review:
    # Who counts as independent of an author: "operator" (another operator login; multi-operator
    # projects) or "agent" (also the same operator, when the reviewing agent and model differ from
    # the authoring ones recorded for the job; for single-operator projects).
    separation: str = "operator"
    # Logins whose review comments on a board pull request count (besides the board's bots and the
    # project's own workers), for example a maintainer who reviews from a browser model.
    comment_reviewers: list[str] = field(default_factory=list)
    # Whether the review of round r of a design or a package must be independent of every fix round
    # before r too, besides the first author and the fix that wrote round r. Each earlier round was
    # read by an independent reviewer already. A single-operator project that separates by agent can
    # switch this off when one of its review models once wrote an early fix round and the only other
    # reviewer is unavailable, instead of leaving the review without a taker.
    independent_of_earlier_fix_rounds: bool = True


@dataclass
class PRReview:
    # The AI review of every open roadmap pull request of the content repository, whoever opened it:
    # `board sync` files a PRREVIEW job for each roadmap folder a head adds or edits that no review
    # covers yet, and a pull request whose every roadmap folder an AI review of its current head
    # accepts carries `label` (with `label_waits_for_checks`, once nothing of it is still to be reviewed).
    # A human still approves and merges.
    enabled: bool = False
    label: str = "ai-found-no-errors"
    # The label `roadmaps dependency-labels` keeps (when it is given no `--label`): on an open roadmap
    # pull request exactly while it waits for another pull request, recomputed from the current heads,
    # descriptions and main on every run (`deplabels`). `board sync` does not touch it.
    dependency_label: str = ""
    # The label the same run keeps (when it is given no `--approval-label`) on an open roadmap pull
    # request exactly while a human approval is all it still needs: it carries `label` and neither
    # `[replies] awaiting_author` nor `scope_label`, waits for nothing, is no draft, has no approving review and no
    # requested changes, is not in the merge queue and does not conflict with its base branch.
    # `board sync` takes it off when it puts `awaiting_author` on. Empty: the run keeps no such label.
    approval_label: str = ""
    # The content repository's check run that also holds `approval_label` back. When its newest run failed, the
    # worker runs the section and fingerprint checks on the merge with the base branch as it is now, and the
    # label waits only while they still fail there (`deplabels.section_verdicts`). Empty: no such wait.
    approval_check: str = "sections"
    # The label a review puts on a pull request whose roadmap its `Scope:` line flags as possibly out of scope
    # (not mainstream mathematics: the subject is another field's, no refereed source states the headline
    # targets, they are the author's own, or they serve nothing one can name). Set, it is also the scope gate:
    # a review checks scope and fit first and, when the check fails, stops there (`scope_check`) and puts the
    # label on; while it is on, `board sync` files no review round, check of the text or gate round for the
    # pull request, and neither `label` nor `approval_label` stands on it; once a maintainer takes it off,
    # the reviews run in full. The lane that posts the review adds it through the identity that writes
    # `label`; the worker never takes it off, and never puts it back on a pull request it was taken off (a
    # maintainer decided). The label must exist in the content repository. Empty: no gate and no label; a
    # review still states the scope, and the comment of a flagged one still opens with the warning.
    scope_label: str = ""
    # Decisions the maintainers took on the scope of the project, one string each, in plain sentences: what a
    # decision covers (a subject, or the source that carries the headline targets), which test of the scope
    # check it meets, and what still applies. Every review that checks scope reads them, numbered, with the
    # rule that a decision covers what it says and nothing more: a test whose failure a decision covers is met
    # (no flag, no stop at the scope check, no label; the `Scope:` line says `in scope by a maintainers'
    # decision`), and a test that fails and that no decision covers fails as before. The text is public: every
    # review reads it, and a comment names the decision it applies. Where `scope_label`'s removal decides one
    # pull request, a decision here decides every roadmap it covers, before any label. Empty: no decision, and
    # the briefs read as without the setting.
    scope_decisions: list[str] = field(default_factory=list)
    # The library packages whose pins an open roadmap pull request's imports are checked against before it
    # gets the approval label (and by `roadmaps stale-imports`): root module name -> the package's name in
    # `lake-manifest.json`. An import of a module whose root is not here is not checked. {}: none is.
    pinned_packages: dict[str, str] = field(default_factory=lambda: {"TauCeti": "TauCeti", "Mathlib": "mathlib"})
    per_run: int = 3                 # new jobs filed per `board sync` run, in the order of `intake.pass_order`;
    #                                  a step done for a run that asked for one pull request counts for that run
    # Of those, at most this many check rounds of an accepted head's title and description, when the
    # text is not the text its review read (`summary.text_digest`), filed after the other rounds, least
    # deep in the dependency graph first (0: none).
    text_per_run: int = 10
    # Every round filed for a roadmap folder that declares supplier gaps (the `gaps` of its plan on the
    # board) records the suppliers on the base branch then and reads what the folder says of them; an
    # accepted folder with a gap supplier on the base branch that no round of its accepted head recorded
    # gets one such check round against the merged supplier (`intake.suppliers_due`), counted within
    # `text_per_run`. Off: none is filed and nothing is recorded.
    supplier_checks: bool = False
    # `label` is on only when nothing of the pull request is still to be reviewed: an accepted pull request
    # does not get it, and loses it with `approval_label`, while a review round of it is under way (available,
    # claimed or submitted) or one of its roadmap folders is due such a check of the text, which a run files
    # for it now or later. Only a `board sync` run that can write the content repository's labels puts it on
    # (no review lane does: with this on, a board where no sync run can label gets no label; set it false
    # there). A run that cannot take a waiting label off files no check for that pull request. The wait does
    # not apply to a head a human has approved, a pull request of `operator_prs`, or with `text_per_run` or
    # `per_run` 0 (no check is ever filed). A pull request whose text could not be read keeps its label as it
    # is for that run, on or off. The checks of the text get at least one place a run, beyond `per_run` when
    # the other rounds took it all. A carried record (`carry_accept`) also counts on an unlabelled pull request
    # while every folder's latest review settles it (also where the wait does not apply), so that an
    # acceptance the wait took the label from comes back when the checks accept, or when they are paused.
    # Before switching this off, or installing a build without it: set `text_per_run = 0` for the labelling
    # host's sync and keep it so until a run of it prints no `... wait for their review rounds: ...` line and
    # no `not added` line (docs/OPERATORS.md). Off: the label follows the acceptance alone, and a lane labels.
    label_waits_for_checks: bool = True
    # Passes before the final review (0: none; with any, `pre_model` names their model, of the family
    # `pre_agent`). The first rounds of a roadmap folder of a pull request the pool repairs run on that
    # model, each ending with its repair, and never accept or settle the folder. When one leaves the
    # head where it was (it asked for nothing, or was answered without a push), or after `pre_passes` of
    # them, the next round is the final review: a full review on the lane's review models, which alone
    # decides `label`. A folder a review model has reviewed gets no further pass.
    pre_passes: int = 0
    pre_agent: str = "claude"
    pre_model: str = ""
    authors: list[str] = field(default_factory=list)        # only these authors' pull requests (empty: all)
    skip_authors: list[str] = field(default_factory=list)   # never these authors' pull requests
    operator_prs: list[int] = field(default_factory=list)   # pull requests whose review rounds an operator files; `board sync` files none for them
    # Pull requests an operator handed to the maintainers without the acceptance label: the approval label is
    # on them until an approving review stands (never while `scope_label` is), and the label of a review
    # awaiting its author is off them.
    handed_over_prs: list[int] = field(default_factory=list)
    # Aggregate pull requests: each carries, to merge in one piece, roadmap folders that other open pull requests
    # (its members) add and are reviewed in. An aggregate is left out of everything done roadmap by roadmap (no
    # review round, no overlap fact, no merge-order link, no layout request). It carries `label` exactly when every
    # roadmap folder it adds holds, at its head, the files a member holds at a head the AI review accepts (and
    # whose label does not wait for its reviews to come, `label_waits_for_checks`).
    aggregate_prs: list[int] = field(default_factory=list)
    # Title prefixes the project fixes (a series the maintainers find by its title, e.g. "Template update: "): a
    # pull request whose title begins with one keeps its title through every review and repair.
    fixed_title_prefixes: list[str] = field(default_factory=list)
    # Authors whose pull requests' reviews a worker takes after every other job it could take, and the
    # pull requests of theirs that keep their ordinary place (those other roadmaps wait for).
    late_authors: list[str] = field(default_factory=list)
    late_except: list[int] = field(default_factory=list)
    parent_roadmaps: list[str] = field(default_factory=list)  # roadmaps that carry sub-roadmaps yet are roadmaps themselves (reviewed), not family indexes
    library_search: bool = True      # ask Loogle and LeanSearch about every declaration of the roadmap's Lean file for the reviewer (`scratch/library-matches.md`)
    library_main: bool = True        # list for the reviewer what the library's main branch holds past the pin under the README's proper names (`scratch/library-main.md`)
    # A pull request that edits more roadmap folders than this is a chore and is not reviewed, unless
    # it adds the README.md of every one of them (a bundle of new roadmaps).
    max_folders: int = 10
    # A re-review of a repaired head whose roadmap folder changed by at most this many lines
    # (insertions plus deletions since the head the previous review read) is incremental: it checks
    # the previous findings and the changed passages instead of reviewing the folder again in full.
    small_change_lines: int = 150
    # Lines of the folder's diff since the previous reviewed head the reviewer is given in changes.md.
    diff_cap_lines: int = 2000
    # A review that is not incremental, of a roadmap folder that is on the pull request's base branch (its
    # README.md is there), reviews the change instead of the whole folder: the text on the base branch was
    # reviewed when it merged. The reviewer gets the folder's change since the merge base in changes.md and
    # reviews every passage it adds or changes and every untouched passage it affects; a defect in other
    # untouched text is a non-blocking remark for a separate pull request. An incremental re-review of such a
    # folder keeps that rule, with the change since the merge base beside the one since the previous head.
    # Off: a review that is not incremental is full, and an incremental re-review has no such rule.
    review_changes_of_merged: bool = False
    # A review that asks for changes on a pull request by a pool author (`[roadmap] pool`), run by a
    # pool operator, goes on in the same job to repair it as a gate round would (push onto its branch,
    # reply finding by finding); the next review of the repaired head is another worker's.
    repair_pool: bool = True
    # The model such a repair runs on, by the model that reviewed: `{ fable = "claude-opus-5-5" }` has
    # a worker that reviews with `fable` repair with `claude-opus-5-5` (a model of the same agent). A
    # reviewing model that is not listed repairs with itself.
    repair_models: dict[str, str] = field(default_factory=dict)
    # Decisions of the project's human reviewers, by pull request number (written as a string: a TOML key). The
    # reviewing brief quotes each as binding: where a rule leaves a question to the human reviewers, or makes a
    # finding of what a decision allows (an item of a roadmap on main that the head hands to another roadmap, say),
    # the review checks that the head does what the decision says and raises no finding. Only the board's
    # configuration carries them, which a pull request's author cannot write; the text of a pull request never
    # counts as one.
    decisions: dict[str, list[str]] = field(default_factory=dict)
    # Such a repair also answers findings about the pull request's title and description, and puts right what
    # its own change makes wrong in them: its agent writes the corrected text, and the worker puts it on the
    # pull request with the push, keeping the generated blocks and markers of the description as they are.
    repair_text: bool = True
    # Such a repair may also edit the README of the family index above a nested roadmap, when the pull
    # request itself changes that file, for findings about what the index says of the roadmap reviewed.
    repair_index: bool = True
    # Such a repair first merges the base branch into the pull request's branch when the branch's Lake
    # pins (manifest, toolchain, lakefile) are behind it and the branch changed none of them itself: a
    # review's finding that the branch pins an older Tau Ceti is one no repair of the roadmap folder can
    # answer otherwise. A merge that conflicts is not made.
    repair_merges_base: bool = True
    # A reply on a labelled pull request that records `<!-- tauceti-roadmap-carried {"from": H0, "head": H1} -->`
    # carries the acceptance of H0 (a head an AI review accepted) to H1 when, between the two, the roadmap
    # folders changed by at most `small_change_lines` lines and nothing outside them changed: the label stays
    # and no review of H1 is filed. For the small repairs an accepting review lists (its P3 findings), applied
    # without a re-review at the maintainer's decision. With `label_waits_for_checks`, on an unlabelled pull
    # request too while the latest review of every folder settles it (the label may be off for the wait).
    carry_accept: bool = False
    # A review whose every finding is P3 ends with its repair: once the repair is pushed and answered (or
    # answered without a change) and changed at most `small_change_lines` lines of the folder, the review's
    # verdict records it (`carried`: the head reviewed, the head repaired), the intake files no further
    # review of that folder for the repaired head, and the pull request carries `label` once every folder
    # is settled at its head: accepted there, or brought there by such repairs, which changed no other
    # folder's files. The repaired head is checked by the repair's gate, not read again by a reviewer.
    carry_minor: bool = False
    # A head that moved without changing the pull request's roadmap folders (a rebase, a merge of the base
    # branch, a push that touches only files outside them) keeps what an earlier head had: when the git
    # tree of every roadmap folder is the one of a head that was accepted (reviewed and accepted there, or
    # settled there by `carry_accept` or `carry_minor`), the label stays, or is put back, and no review of
    # the new head is filed. What a review reads is the folder, and it is byte for byte what was accepted;
    # the build on the new base is the continuous integration's to check. A finished review of the new
    # head that asks for changes stands.
    carry_unchanged: bool = True
    # The same, folder by folder, on a pull request with several roadmap folders: a folder whose latest
    # finished review settled it (accepted it, or under `carry_minor` found P3 points only and had its
    # repair) at a head where the folder held the files it holds now is not reviewed again when a repair
    # of another folder, or a merge of the base branch, moves the head, and it counts as accepted at the
    # new head for `label`. Only the folders whose files changed since their last review are read again.
    # Off: every folder of a pull request is reviewed at every head one of its folders' repairs leaves.
    carry_unchanged_folders: bool = True
    # With the two settings above, a roadmap folder whose README only had its top-level sections
    # reordered (each section byte for byte, every other file of the folder unchanged: `layout.reorder`,
    # the `layout` command) holds the same files as before, however many lines moved: the acceptance or
    # settlement of the earlier head stands, no review is filed, and the pull request gets one
    # housekeeping note saying that only the order of the sections changed.
    carry_layout: bool = True
    # Section tags understood (`sectiontags`: anchors `<a id="7k2qxm"></a>` on the units of a README).
    # On, three rules apply: a roadmap folder whose whole change against the merge base is anchors added to
    # its README's units (or moved with them, none removed) is not reviewed, when no review round of the
    # present head names it and every file of the pull request lies in a folder of its plan
    # (`intake.tags_only_folders`: a README read per such folder, and a merge base per head, both cached by
    # commit); with `carry_layout`, an acceptance carries across such a change (kind "tags"); and
    # `overlaps` takes a head whose README changed so as no revision. Off: none of them runs and none of
    # their reads is made; a README that carries tags is still read without them by every parser, its
    # anchors are no residue, and the writers keep them.
    tags_only: bool = False
    # A layout request (`layout --ask`: a comment asking an author outside the pool to bring the READMEs
    # of a pull request into the README layout) keeps `label` off the pull request while a README at its
    # head lacks one of these kinds of what was asked: "overview" (the opening begins `**Summary.**`),
    # "sections" (Conventions, a Layer, Scope and ownership, Exact supplier contracts, References),
    # "order" (the sections stand in the layout's order). [] = a request is a request only.
    layout_hold: list[str] = field(default_factory=lambda: ["overview", "sections", "order"])
    # A repair may settle a finding as `outside this folder: <where>` when no edit of the files it may
    # change can act on it. The review's verdict records it (`deferred`), each later review of the folder
    # is told of it, does not raise it again and does not count it against acceptance, and it leaves the
    # record when a review finds it resolved. The finding stays open in the record until then.
    defer_outside: bool = False
    # A chore (a pull request titled `chore:`/`archive`, or one editing more roadmap folders than
    # `max_folders`) is reviewed by no folder review. With this on, it carries `label` when a comment
    # by a pool member or a `comment_reviewers` login records `<!-- tauceti-roadmap-chore-review
    # {"head": H, "status": "accepted"} -->` for its current head (the AI review of the whole change,
    # posted by the operator who ran it); the label goes when the head moves. For pin bumps.
    chore_review: bool = False
    # The push gate's statement-hygiene scan of Suggested.lean (count `statement-hygiene`): no
    # `Nonempty`-isomorphism headline, no choice in data, no `letI`/`haveI` in a signature, `[Finite k]`
    # over `[Fintype k]` beside `[Field k]`, no `ULift`, no instance removals, no `HEq`/`eqToHom`
    # conclusion, no duplicate statement. Each hit names its severity and repair, and a review reports
    # it as a finding; every push gate runs it, as it runs the other Lean scans.
    statement_hygiene: bool = True
    # The worker's fingerprint report in every review: the content repository's fingerprint check, the
    # project branch's copy (`fprecords`), run once per review job on the merge of the head with the pull
    # request's base, and a step of the brief that reads, for each unit of the folder whose fingerprint the
    # pull request changes, the kind its record file under `goals/fingerprint-changes/` gives it (an
    # `editorial` the text does not bear out is a finding). One to several runs of about 15 s; a check that
    # cannot be made is one line of the brief, never a failure of the review. Off: no report and no step.
    fingerprint_report: bool = True
    # The pull request's own fingerprint-change record follows a review's repair (with `fingerprint_report`):
    # when units of the folder have no kind in the record after the repair, whether the repair changed them or the
    # record never classified them, the repair agent gives each its kind in one more short run and the worker rewrites the record from those kinds, in a commit of its own on the repair. A
    # record that cannot be brought up to date is left as it is, and the repair's reply says so. Off: a
    # repair leaves the record alone (an entry for a unit it changed then classifies nothing).
    repair_record: bool = True


@dataclass
class Reports:
    # Roadmap reports: the markers Tau Ceti workers leave in the library's pull requests when a roadmap
    # statement is wrong, read from the commits that merged them into its main (either forge). With `enabled`,
    # `board sync` files a REPORT job per new report (`reports.py`).
    enabled: bool = False
    library: str = ""                 # the library on GitHub (empty: `[repositories] library`)
    lookback_days: int = 3            # commits of main made this many days back are read, every run
    per_run: int = 5                  # REPORT jobs filed per run; the rest by later runs
    # The label of the library's collecting issues (empty: none), where a worker whose round opened no pull
    # request comments its report, and the author associations whose comments there count.
    collecting_label: str = ""
    # The library's Forgejo instance (its https base URL; empty: not read) and repository there (empty: the
    # same OWNER/NAME), whose issues with `collecting_label` are read too. Forgejo has no author association:
    # every account's comment counts (the instance's registration is closed), or only these logins when listed.
    forgejo: str = ""
    forgejo_repository: str = ""
    forgejo_logins: list[str] = field(default_factory=list)
    collecting_associations: list[str] = field(default_factory=lambda: ["OWNER", "MEMBER", "COLLABORATOR",
                                                                        "CONTRIBUTOR"])


@dataclass
class Worker:
    # Seconds a `--loop` worker sleeps when no job is eligible; every poll is a board listing on the
    # operator's GitHub quota. After a failure, and once the board answers a job the worker parked
    # for references, the next poll comes within a minute whatever this says.
    idle_seconds: int = 600
    # GitHub content writes (comments, issues, pull requests, labels, merges) this host may make per
    # minute and per hour, across every worker, timer and script that writes as the operator: GitHub's
    # secondary rate limit blocks the account after bursts of about 80 a minute or 500 an hour. 0 = no cap.
    writes_per_minute: int = 20
    writes_per_hour: int = 400
    # A command that prints a GitHub token of a second identity (an installation token of a GitHub App
    # with Issues write on the board repository): the board's own bookkeeping on its job issues (state
    # labels, notes, creating, closing and reopening them) is then written under it, with a write budget
    # of its own (the two rates above, counted apart), and only what must carry the operator's name
    # (pull requests, merges; reviews and replies unless `review_token_command` takes them) spends the
    # operator's. List that identity's login in `[board] bot_logins`, or its notes do not count as the
    # board's. Host-specific: set it in the operator's overlay. Empty: everything is written as the operator.
    board_token_command: str = ""
    # The same for the worker's own writes on the roadmap repository's pull requests (`gh.pr_writer`): its
    # review comments, replies and housekeeping notes (posted, edited, deleted), their labels, the edits of
    # their titles and descriptions, and switching them between draft and ready, with a write budget of its
    # own (`gh-writes-review.json`). Pull requests are still opened, pushed to, merged and given another
    # base as the operator. Used only while `[roadmap] review_bot_logins` lists a login (the
    # identity's comments would otherwise read as another party's). Host-specific, like the board's; may
    # name the same App. Empty: written as the operator.
    review_token_command: str = ""
    # Days a job's folder (`workers/<id>/jobs/<JOB>/`: briefs, agent logs, scratch) stays after the
    # last write to it; a worker removes its own older ones at its start and when a round starts.
    # 0 = they are never removed.
    keep_job_days: int = 3
    # Gigabytes free on the state directory's disk below which this host's workers start no job whose lane
    # checks out and builds the roadmap (`lanes.base.builds`); at least 2. Fetching the shared Lake packages
    # of a pin needs 20 GB whatever this says (`lanes.lake.MIN_FREE_GB_BUILD`; a ready pin costs nothing): below
    # 20, such a job whose pin is ready runs, and one whose pin is not is released at its setup, uncounted,
    # and left for later while the pin is not ready and the disk below 20 GB (`lanes.base.defer_unfetched`).
    min_free_gb: float = 20.0
    # The order and the models of this host's own workers, an operator's matter like the rest of the
    # table (the overlay sets it). `late_authors`, `late_except`: as `[prreview] late_authors` and
    # `late_except`, for this host's workers alone (both lists count). `author_models`: login -> model;
    # a review of a pull request by that author (one `late_except` does not name) is taken only by a
    # worker of this host that runs that model, whatever the lane's models are.
    late_authors: list[str] = field(default_factory=list)
    late_except: list[int] = field(default_factory=list)
    author_models: dict[str, str] = field(default_factory=dict)
    # Authors whose pull requests this host's workers do not review at all (their operator reads them, or
    # asks for a review of one by naming it in `no_review_except`): no worker of the host takes such a
    # review, whatever agent or model the job names.
    no_review_authors: list[str] = field(default_factory=list)
    no_review_except: list[int] = field(default_factory=list)
    # Pull requests this host's workers do not review, whoever wrote them (their operator has read them, or
    # their maintainer asked for no automated review): no worker of the host takes a review of one.
    no_review_prs: list[int] = field(default_factory=list)
    # Authors whose pull requests a maintainer decided are in scope, whatever a review's check of scope says
    # (a maintainer's own, for one): a review of one by this host's workers does not stop at the scope check
    # and does not put `[prreview] scope_label` on it, as for a pull request the label was taken off
    # (`lanes.prreview.scope_author`), and its summary on the board says nothing of it. The review states the
    # scope all the same, and a label already on the pull request is left alone. []: none.
    scope_decided_authors: list[str] = field(default_factory=list)
    # Logins whose reviews and comments this host answers by hand: its `board sync` files no gate round
    # and moves no label for them, and its gate rounds do not count them among the reviews to answer.
    # A human reads them first. They count with `[replies] ignore_logins` (`ignored_logins`).
    held_logins: list[str] = field(default_factory=list)


@dataclass
class Claims:
    # Seconds a job lease lasts after its last renewal: a worker that dies holds its job this long,
    # and `board sync` releases a claim with no lease once its "Claimed for" comment is this old.
    job_ttl_seconds: int = 3600
    # Seconds between a running worker's renewals of its lease (each a push to the claims namespace).
    renew_seconds: int = 1200


@dataclass
class Config:
    schema_version: int = 1
    project: Project = field(default_factory=Project)
    repositories: Repositories = field(default_factory=Repositories)
    board: Board = field(default_factory=Board)
    roadmap: Roadmap = field(default_factory=Roadmap)
    gates: Gates = field(default_factory=Gates)
    redteam: RedTeam = field(default_factory=RedTeam)
    design: Design = field(default_factory=Design)
    agents: Agents = field(default_factory=Agents)
    sources: Sources = field(default_factory=Sources)
    sandbox: Sandbox = field(default_factory=Sandbox)
    replies: Replies = field(default_factory=Replies)
    prompts: Prompts = field(default_factory=Prompts)
    worker: Worker = field(default_factory=Worker)
    claims: Claims = field(default_factory=Claims)
    review: Review = field(default_factory=Review)
    prreview: PRReview = field(default_factory=PRReview)
    reports: Reports = field(default_factory=Reports)
    path: str = ""
    warnings: list[str] = field(default_factory=list)
    overlay_path: str = ""
    overlaid: list[str] = field(default_factory=list)

    def state_dir(self) -> Path:
        return paths.state_root(self.project.name)

    def lane_settings(self, kind: str) -> LaneAgent | None:
        """The lane's `[agents.lanes.<kind>]` table; for a lane without one, the table of the lane it
        falls back to (`LANE_FALLBACK`: errata jobs and pull-request reviews run on the review models),
        else None."""
        return self.agents.lanes.get(kind) or self.agents.lanes.get(LANE_FALLBACK.get(kind, ""))

    def lane_agent(self, kind: str) -> tuple[str, str]:
        """(agent, model) for a lane: the lane override, else the default agent and its model."""
        lane = self.lane_settings(kind)
        agent = (lane.agent if lane and lane.agent else self.agents.default)
        return agent, self.lane_model(kind, agent) or self.model_for(agent)

    def lane_model(self, kind: str, agent: str) -> str:
        """The model a lane pins for an agent family, or '' when it pins none for that family."""
        lane = self.lane_settings(kind)
        if not lane:
            return ""
        if lane.model and (not lane.agent or lane.agent == agent):
            return lane.model
        return {"codex": lane.codex_model, "claude": lane.claude_model}.get(agent, "")

    def lane_models(self, kind: str) -> dict[str, str]:
        """agent family -> the model the lane pins for it (only pinned families)."""
        return {a: m for a in AGENTS if (m := self.lane_model(kind, a))}

    def model_for(self, agent: str) -> str:
        return self.agents.claude_model if agent == "claude" else self.agents.codex_model


# --- loading -------------------------------------------------------------------------------------

# Keys this worker does not read, each with what took its place: a file that sets one loads, with this
# warning instead of "unknown key".
RETIRED = {"prreview.require_single_folder": "every roadmap folder of a pull request gets its own review; "
                                             "see prreview.max_folders"}

def _build(cls, data, where: str, warnings: list[str]):
    """Instantiate dataclass `cls` from a TOML table, recursing into nested dataclasses and lists of
    them. Unknown keys are reported as warnings rather than errors, so an older worker keeps
    running against a newer file."""
    if not isinstance(data, dict):
        raise ConfigError(f"{where}: expected a table")
    kwargs = {}
    hints = {f.name: f for f in dataclasses.fields(cls)}
    for key, value in data.items():
        if key not in hints or key in ("path", "warnings", "overlay_path", "overlaid"):
            full = f"{where}.{key}" if where else key
            warnings.append(f"{full} is no longer read ({RETIRED[full]}): remove it" if full in RETIRED
                            else f"unknown key {full}")
            continue
        default = getattr(cls(), key)
        if dataclasses.is_dataclass(default):
            kwargs[key] = _build(type(default), value, f"{where}.{key}".strip("."), warnings)
        elif key == "passes" and cls is RedTeam:
            kwargs[key] = [_build(RedTeamPass, item, f"{where}.passes", warnings) for item in value]
        elif key == "lanes" and cls is Agents:
            kwargs[key] = {k: _build(LaneAgent, v, f"agents.lanes.{k}", warnings) for k, v in value.items()}
        else:
            if default is not None and not isinstance(value, type(default)) and not (
                    isinstance(default, float) and isinstance(value, int)):
                raise ConfigError(f"{where}.{key}: expected {type(default).__name__}, got {type(value).__name__}")
            kwargs[key] = value
    return cls(**kwargs)


def parse(text: str, path: str = "<string>", overlay: dict | None = None, overlay_path: str = "") -> Config:
    """The configuration in `text`, with an operator's overlay (see `read_overlay`) merged over it
    table by table."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{path}: {exc}") from exc
    version = data.get("schema_version", 1)
    if isinstance(version, bool) or version not in SCHEMA_VERSIONS:
        # Before the tables are read: a newer schema may change what they mean, not only add keys.
        raise ConfigError(f"{path}: schema_version {version!r} is not supported by this worker (it reads "
                          f"{', '.join(map(str, SCHEMA_VERSIONS))}): upgrade tauceti-roadmap-worker, or run "
                          "against a configuration of a supported version")
    for table, values in (overlay or {}).items():
        data[table] = {**data.get(table, {}), **values}
    warnings: list[str] = []
    cfg = _build(Config, data, "", warnings)
    cfg.path, cfg.warnings = path, warnings
    cfg.overlay_path = overlay_path
    cfg.overlaid = sorted(f"{table}.{key}" for table, values in (overlay or {}).items() for key in values)
    validate(cfg)
    if cfg.worker.review_token_command and not cfg.roadmap.review_bot_logins:
        cfg.warnings.append("worker.review_token_command is not used: [roadmap] review_bot_logins lists no login, "
                            "and the identity's comments would read as another party's; the operator writes them")
    return cfg


def validate(cfg: Config) -> None:
    problems = []
    if not cfg.project.name or not re.match(r"^[A-Za-z0-9_.-]+$", cfg.project.name):
        problems.append("project.name must be a non-empty [A-Za-z0-9_.-] string")
    for key in ("content", "board", "packages", "claims", "library"):
        value = getattr(cfg.repositories, key)
        if value and not REPO_RE.match(value):
            problems.append(f"repositories.{key} must be OWNER/NAME, got {value!r}")
    if cfg.sandbox.profile not in SANDBOX_PROFILES:
        problems.append(f"sandbox.profile must be one of {SANDBOX_PROFILES}")
    if cfg.agents.default not in AGENTS:
        problems.append(f"agents.default must be one of {AGENTS}")
    for kind, lane in cfg.agents.lanes.items():
        if lane.agent and lane.agent not in AGENTS:
            problems.append(f"agents.lanes.{kind}.agent must be one of {AGENTS}")
    if cfg.redteam.rounds < 1:
        problems.append("redteam.rounds must be at least 1")
    if cfg.redteam.shard_max < 1:
        problems.append("redteam.shard_max must be at least 1")
    if not cfg.redteam.passes:
        problems.append("redteam.passes must list at least one pass")
    for p in cfg.redteam.passes:
        if p.agent not in AGENTS:
            problems.append(f"redteam.passes: agent must be one of {AGENTS}")
    if cfg.board.max_rounds < 1:
        problems.append("board.max_rounds must be at least 1")
    if cfg.board.graphql_batch < 0:
        problems.append("board.graphql_batch must be 0 or more")
    unknown = [x for x in cfg.board.priority if x not in STAGE_ORDER]
    if unknown:
        problems.append(f"board.priority: unknown stage(s) {', '.join(unknown)} (stages: {', '.join(STAGE_ORDER)})")
    if cfg.design.daily_cap < 0:
        problems.append("design.daily_cap must be >= 0")
    if cfg.review.separation not in ("operator", "agent", "family"):
        problems.append("review.separation must be operator, agent or family")
    if any(not isinstance(f, str) or not re.fullmatch(r"[^/\\\s]+", f) for f in cfg.gates.roadmap_files) \
            or "README.md" not in cfg.gates.roadmap_files:
        problems.append("gates.roadmap_files must list plain file names, README.md among them")
    if cfg.prreview.per_run < 0:
        problems.append("prreview.per_run must be >= 0")
    if cfg.prreview.text_per_run < 0:
        problems.append("prreview.text_per_run must be >= 0")
    if cfg.prreview.pre_passes < 0:
        problems.append("prreview.pre_passes must be >= 0")
    if cfg.prreview.pre_passes and not cfg.prreview.pre_model:
        problems.append("prreview.pre_passes needs prreview.pre_model, the model of the passes before the final review")
    if cfg.prreview.pre_agent not in AGENTS:
        problems.append(f"prreview.pre_agent must be one of {', '.join(AGENTS)}")
    if cfg.prreview.max_folders < 1:
        problems.append("prreview.max_folders must be at least 1")
    if cfg.prreview.small_change_lines < 0:
        problems.append("prreview.small_change_lines must be >= 0")
    if any(not (isinstance(k, str) and isinstance(v, str) and k and v) for k, v in cfg.prreview.repair_models.items()):
        problems.append("prreview.repair_models maps a reviewing model to the model that repairs: both non-empty strings")
    if any(not (isinstance(k, str) and re.fullmatch(r"[A-Za-z_][\w']*", k) and isinstance(v, str) and v)
           for k, v in cfg.prreview.pinned_packages.items()):
        problems.append("prreview.pinned_packages maps a root module name (TauCeti) to the name of its package in "
                        "lake-manifest.json (TauCeti): both non-empty strings")
    if any(not (isinstance(k, str) and k.isdigit() and isinstance(v, list) and v
                and all(isinstance(x, str) and x.strip() and "<!--" not in x and len(x) <= 1200 for x in v))
           for k, v in cfg.prreview.decisions.items()):
        problems.append("prreview.decisions maps a pull request number to the decisions of the human reviewers for "
                        "it: non-empty sentences of at most 1200 characters, without HTML comments")
    if any(not isinstance(x, str) or not x.strip() or "<!--" in x or len(x) > 1200
           for x in cfg.prreview.scope_decisions):
        problems.append("prreview.scope_decisions must list the maintainers' decisions on scope, each a non-empty "
                        "string of plain sentences of at most 1200 characters, without HTML comments")
    if cfg.prreview.diff_cap_lines < 1:
        problems.append("prreview.diff_cap_lines must be at least 1")
    if cfg.prreview.enabled and not re.fullmatch(r"[^\s,][^,]{0,49}", cfg.prreview.label or ""):
        problems.append("prreview.label must be a GitHub label name (1 to 50 characters, no comma)")
    for key in ("authors", "skip_authors", "late_authors"):
        if any(not isinstance(a, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9-]*", a)
               for a in getattr(cfg.prreview, key)):
            problems.append(f"prreview.{key} must list GitHub logins")
    if any(not isinstance(x, str) or not x.strip() for x in cfg.prreview.fixed_title_prefixes):
        problems.append("prreview.fixed_title_prefixes must list non-empty title prefixes")
    if any(not isinstance(x, str) or not re.fullmatch(r"\w[\w' -]*", x.strip()) for x in cfg.replies.error_cues):
        problems.append("replies.error_cues must list words or phrases")
    for key in ("operator_prs", "handed_over_prs", "late_except", "aggregate_prs"):
        if any(isinstance(n, bool) or not isinstance(n, int) or n < 1 for n in getattr(cfg.prreview, key)):
            problems.append(f"prreview.{key} must list pull request numbers")
    login = r"[A-Za-z0-9][A-Za-z0-9-]*"
    if any(not isinstance(a, str) or not re.fullmatch(login, a) for a in cfg.worker.late_authors):
        problems.append("worker.late_authors must list GitHub logins")
    if any(not isinstance(a, str) or not re.fullmatch(login, a) for a in cfg.worker.held_logins):
        problems.append("worker.held_logins must list GitHub logins")
    if any(not isinstance(a, str) or not re.fullmatch(login, a) for a in cfg.worker.no_review_authors):
        problems.append("worker.no_review_authors must list GitHub logins")
    if any(not isinstance(a, str) or not re.fullmatch(login, a) for a in cfg.worker.scope_decided_authors):
        problems.append("worker.scope_decided_authors must list GitHub logins")
    if any(isinstance(n, bool) or not isinstance(n, int) or n < 1 for n in cfg.worker.no_review_except):
        problems.append("worker.no_review_except must list pull request numbers")
    if any(isinstance(n, bool) or not isinstance(n, int) or n < 1 for n in cfg.worker.no_review_prs):
        problems.append("worker.no_review_prs must list pull request numbers")
    if any(isinstance(n, bool) or not isinstance(n, int) or n < 1 for n in cfg.worker.late_except):
        problems.append("worker.late_except must list pull request numbers")
    if any(not (isinstance(k, str) and re.fullmatch(login, k) and isinstance(v, str) and v)
           for k, v in cfg.worker.author_models.items()):
        problems.append("worker.author_models maps a GitHub login to a model name")
    # A review identity is trusted as a pool member is: only an App's login (no person can register a login
    # ending in `[bot]`), never the login every workflow of the repository writes under, and never one whose
    # comments no reading counts (its AI reviews would never be answered).
    if any(not isinstance(a, str) or not re.fullmatch(login + r"\[bot\]", a) for a in cfg.roadmap.review_bot_logins):
        problems.append("roadmap.review_bot_logins must list the logins of GitHub Apps (`<slug>[bot]`)")
    else:
        reviewers = review_identities(cfg)
        if "github-actions[bot]" in reviewers:
            problems.append("roadmap.review_bot_logins: github-actions[bot] is the login of every workflow of the "
                            "repository, not a review identity; list the review App's own login")
        if shared := sorted(reviewers & {str(x).lower() for x in ignored_logins(cfg)}):
            problems.append(f"roadmap.review_bot_logins: {', '.join(shared)} is also in replies.ignore_logins or "
                            "worker.held_logins, so the reviews written under it would never be answered")
    for key, since in SCHEMA_SINCE.items():
        table, name = key.split(".")
        if getattr(getattr(cfg, table), name) and cfg.schema_version < since:
            problems.append(f"{key} needs schema_version = {since}, which a worker too old to read it refuses to "
                            "run with: upgrade every host and the hosted runner first, then raise the version")
    if any(not isinstance(a, str) or not re.fullmatch(r"[A-Z][A-Za-z0-9]*(/[A-Z][A-Za-z0-9]*)*", a)
           for a in cfg.prreview.parent_roadmaps):
        problems.append("prreview.parent_roadmaps must list roadmap folder names")
    if cfg.reports.library and not REPO_RE.match(cfg.reports.library):
        problems.append(f"reports.library must be OWNER/NAME, got {cfg.reports.library!r}")
    if cfg.reports.lookback_days < 1 or cfg.reports.per_run < 0:
        problems.append("reports.lookback_days must be at least 1 and reports.per_run 0 or more")
    if cfg.reports.forgejo and not re.fullmatch(r"https://[A-Za-z0-9.-]+(:\d+)?/?", cfg.reports.forgejo):
        problems.append("reports.forgejo must be the https base URL of a Forgejo instance")
    if cfg.reports.forgejo_repository and not REPO_RE.match(cfg.reports.forgejo_repository):
        problems.append(f"reports.forgejo_repository must be OWNER/NAME, got {cfg.reports.forgejo_repository!r}")
    for assoc in cfg.reports.collecting_associations:
        if assoc not in ASSOCIATIONS:
            problems.append(f"reports.collecting_associations: unknown association {assoc!r} "
                            f"(known: {', '.join(ASSOCIATIONS)})")
    if cfg.worker.idle_seconds < 30:
        problems.append("worker.idle_seconds must be at least 30")
    if cfg.worker.writes_per_minute < 0 or cfg.worker.writes_per_hour < 0:
        problems.append("worker.writes_per_minute and writes_per_hour must be 0 or more")
    if cfg.worker.keep_job_days < 0:
        problems.append("worker.keep_job_days must be 0 or more")
    if not cfg.worker.min_free_gb >= 2:          # not `< 2`, which a TOML `nan` passes
        problems.append("worker.min_free_gb must be at least 2")
    if not 30 <= cfg.claims.renew_seconds < cfg.claims.job_ttl_seconds:
        problems.append("claims.renew_seconds must be at least 30 and below claims.job_ttl_seconds")
    if cfg.roadmap.merge_order_repo not in ("packages", "content", "local"):
        problems.append("roadmap.merge_order_repo must be packages, content or local")
    if cfg.roadmap.supplier_gaps not in SUPPLIER_GAP_MODES:
        problems.append("roadmap.supplier_gaps must be contract or add")
    for cls in cfg.sources.allow:
        if cls not in LICENCE_CLASSES:
            problems.append(f"sources.allow: unknown licence class {cls!r} (known: {', '.join(LICENCE_CLASSES)})")
    for key in ("answer_associations", "request_associations"):
        for assoc in getattr(cfg.sources, key):
            if assoc not in ASSOCIATIONS:
                problems.append(f"sources.{key}: unknown association {assoc!r} (known: {', '.join(ASSOCIATIONS)})")
    if cfg.sources.max_megabytes < 1 or cfg.sources.ocr_dpi < 72:
        problems.append("sources.max_megabytes must be at least 1 and sources.ocr_dpi at least 72")
    if cfg.sources.answer_retries < 0:
        problems.append("sources.answer_retries must be >= 0")
    if not cfg.board.intention_labels:
        problems.append("board.intention_labels must name at least one label")
    for pattern in cfg.gates.forbidden_patterns + cfg.gates.outside_folder_allow:
        try:
            re.compile(pattern)
        except re.error as exc:
            problems.append(f"gates: bad regular expression {pattern!r}: {exc}")
    if problems:
        raise ConfigError("; ".join(problems))


def discover(conf: str | None, cwd: Path | None = None) -> str:
    """The configuration location by the documented precedence, or raise ConfigError."""
    if conf:
        return conf
    if os.environ.get("TAUCETI_ROADMAP_CONF"):
        return os.environ["TAUCETI_ROADMAP_CONF"]
    cwd = cwd or Path.cwd()
    local = cwd / "tauceti-roadmap.toml"
    if local.is_file():
        return str(local)
    try:
        top = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=cwd, capture_output=True, text=True, timeout=10)
        if top.returncode == 0:
            candidate = Path(top.stdout.strip()) / "tauceti-roadmap.toml"
            if candidate.is_file():
                return str(candidate)
    except (OSError, subprocess.SubprocessError):
        pass
    raise ConfigError("no configuration: pass --conf PATH_OR_URL or set TAUCETI_ROADMAP_CONF")


RETRY_DELAYS = (5, 20, 60)   # seconds before each retry of a URL read at startup


def url_cache(url: str, env: dict | None = None) -> Path:
    """Where the last good copy of a configuration URL is kept: `<state>/config/<sha256 of the url>.toml`,
    under the explicit state directory if one is set, else under the tauceti state root (the
    project, and so its state directory, is only known once the file is read)."""
    env = os.environ if env is None else env
    root = Path(env["TAUCETI_PROJECT_STATE"]).expanduser() if env.get("TAUCETI_PROJECT_STATE") else \
        paths.state_root("x", env).parent.parent
    return root / "config" / (hashlib.sha256(url.encode()).hexdigest() + ".toml")


def fetch(url: str, opener=None, sleep=time.sleep, delays: tuple[int, ...] = RETRY_DELAYS) -> str:
    """The text at an https URL, tried once and then after each delay; raises the last error."""
    opener = opener or (lambda u: urllib.request.urlopen(u, timeout=30))  # noqa: S310 - https only
    last: Exception | None = None
    for delay in (0, *delays):
        if delay:
            sleep(delay)
        try:
            with opener(url) as response:
                return response.read().decode("utf-8")
        except (OSError, ValueError) as exc:   # URLError, HTTPError, timeouts are OSErrors
            last = exc
    raise last if last else OSError(f"{url}: not read")


def fingerprint(conf: str | None = None, overlay: str | None = None, opener=None, sleep=time.sleep) -> str:
    """A hash of the configuration a worker starting now would load: the text behind `conf`, read as
    `load` reads it (fetched from an https URL, else from the file), and the operator's overlay. '' when
    the text cannot be read, or does not parse and validate: unknown, never a different configuration,
    so a network fault or a broken edit of the project's file restarts no worker (`worker.work_loop`).
    Nothing is cached or written."""
    try:
        where = discover(conf)
        extra, extra_path = read_overlay(overlay)
        if where.startswith("https://"):
            text = fetch(where, opener, sleep, delays=())
        elif where.startswith("http://"):
            return ""
        else:
            text = Path(where).expanduser().read_text(encoding="utf-8")
        parse(text, where, extra, extra_path)
    except (ConfigError, OSError, ValueError):
        return ""
    digest = hashlib.sha256(text.encode("utf-8"))
    digest.update(b"\0" + json.dumps(extra, sort_keys=True, default=str).encode("utf-8"))
    return digest.hexdigest()[:16]


def ignored_logins(cfg) -> set[str]:
    """The logins whose reviews and comments no worker of this host answers: the project's
    `[replies] ignore_logins` (bots) and the host's own `[worker] held_logins` (answered by hand)."""
    return set(cfg.replies.ignore_logins) | set(cfg.worker.held_logins)


def review_identities(cfg) -> set[str]:
    """The logins under which this project's hosts write their own reviews, replies and notes on roadmap
    pull requests (`[roadmap] review_bot_logins`), in lower case; empty for a configuration without the
    key (a test's stand-in included). Every reading of a pull request's comments takes a comment under one
    of them as the same comment of a pool member."""
    logins = getattr(getattr(cfg, "roadmap", None), "review_bot_logins", None) or ()
    return {str(x).lower() for x in logins if x}


def read_overlay(overlay: str | None = None) -> tuple[dict, str]:
    """(the operator's overlay as tables, its path): `--overlay`, else `$TAUCETI_ROADMAP_OVERLAY`, else
    `DEFAULT_OVERLAY` when that file is there (every worker and script of the host then reads it), else none.
    Only keys in `OVERLAY_KEYS` are accepted."""
    named = os.environ.get("TAUCETI_ROADMAP_OVERLAY")       # set and empty: no overlay, not even the default
    where = overlay or named or ""
    if not where and named is None and Path(DEFAULT_OVERLAY).expanduser().is_file():
        where = DEFAULT_OVERLAY
    if not where:
        return {}, ""
    path = Path(where).expanduser()
    try:
        data = tomllib.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ConfigError(f"overlay {path}: {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"overlay {path}: {exc}") from exc
    refused = []
    for table, values in data.items():
        if table not in OVERLAY_KEYS or not isinstance(values, dict):
            refused.append(table)
        elif OVERLAY_KEYS[table] is not None:
            refused += [f"{table}.{key}" for key in values if key not in OVERLAY_KEYS[table]]
    if refused:
        raise ConfigError(f"overlay {path}: only host and operator settings may be overlaid; refused "
                          + ", ".join(refused))
    return data, str(path.resolve())


def load(conf: str | None = None, opener=None, sleep=time.sleep, overlay: str | None = None) -> Config:
    where = discover(conf)
    extra, extra_path = read_overlay(overlay)
    if where.startswith("https://"):
        cache = url_cache(where)
        try:
            text = fetch(where, opener, sleep)
        except (OSError, ValueError) as exc:
            if not cache.is_file():
                raise ConfigError(f"{where}: {exc} (after {1 + len(RETRY_DELAYS)} tries, and no cached copy)") from exc
            age = time.time() - cache.stat().st_mtime
            cfg = parse(cache.read_text(encoding="utf-8"), where, extra, extra_path)
            cfg.warnings.append(f"{where} could not be read ({exc}); using the copy cached {age / 3600:.1f} h ago")
            return cfg
        cfg = parse(text, where, extra, extra_path)
        for saved in (cache, cfg.state_dir() / "tauceti-roadmap.toml"):
            saved.parent.mkdir(parents=True, exist_ok=True)
            saved.write_text(text, encoding="utf-8")
        return cfg
    if where.startswith("http://"):
        raise ConfigError("refusing a plain-http configuration URL; use https")
    path = Path(where).expanduser()
    if not path.is_file():
        raise ConfigError(f"configuration not found: {path}")
    return parse(path.read_text(encoding="utf-8"), str(path), extra, extra_path)
