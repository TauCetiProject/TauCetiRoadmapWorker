"""The fingerprint-change record of a roadmap pull request: the content repository's check of it, and
the record file the worker writes and keeps.

Every unit of a roadmap (a section, a layer, an item an id resolves to) has a fingerprint, a hash of
the text that defines what it requires. A pull request that changes the fingerprint of a unit main
has adds one file of its own, `goals/fingerprint-changes/NAME.toml`, that classifies each such change
(a transition: key, from_fp, to_fp) as `editorial` (what must be proved is unchanged) or
`strengthened` (the unit requires more, or lost a result it rested on). The content repository's
`.github/scripts/check_fingerprint_changes.py --base REV`, run on the merge of the pull request into
its base against that base (its CI step runs it on GitHub's merge commit with `--base HEAD^1`), fails
while a transition is unclassified or a record file is wrong. The classification is a judgement about
mathematics: the worker never chooses a kind. It reads the check, carries the kinds a record already
gives, writes those a person or an agent supplies (`read_kinds`), and leaves the rest unclassified.

Everything comes from the check's output (`parse`): no fingerprint and no digest is computed here,
and none of the content repository's code is imported. The check prints the unclassified transitions
only, at most ten a roadmap (`hidden` counts the others, and its `[[roadmap]]` entry with its digest
stands for them all), and the classified ones only as counts. So `inspect` runs it with the pull
request's own record file set aside, which lists everything a record file of main does not classify,
and again with the transitions listed so far classified in a scratch record of the throwaway tree
(`listing`), until every transition is listed; the scratch record is a device for listing, never
read as a classification and never written anywhere else. A `[[roadmap]]` entry's digest is the one
the check prints for the record's `[[section]]` entries in place (`build`).

The check runs as `sections` runs the section check (`sections.execute`), with the scripts of a
trusted ref (main), never those of the tree under check, in a throwaway shared clone that holds the
merge (`MergedTree`): GitHub's merge commit (`refs/pull/N/merge`, its first parent the base), or a
merge of the head into the base made there. A merge that conflicts is a result of its own
(`CONFLICT`); a run that crashes or outlives `TIMEOUT` is a failure of the check, never a finding; a
trusted ref without the script is `unavailable`.

The pull request's own record file is what its head has under `goals/fingerprint-changes/` and its
base has not (the folder's README is no record): none, and a new file is written under the name the
check suggests; one, and it is rewritten in place; several, and nothing is written. A record file the
base has is never edited or removed.

Form of the entries. `[[section]]` entries by default: a `[[section]]` entry is bound to its own
section's transition alone. A `[[roadmap]]` entry classifies the transitions of one roadmap that no
`[[section]]` entry names, by a digest of exactly that set, so it stops matching as soon as main
moves in that roadmap or the pull request alters one more of its sections, and the check then fails
on it. It is written only when the caller asks for it for that roadmap and every transition of the
roadmap left to it has one kind.
"""

from __future__ import annotations

import difflib
import json
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib
from dataclasses import asdict, dataclass, field
from pathlib import Path

from . import gitops, relayout, sections
from .gh import GHError

SCRIPT = ".github/scripts/check_fingerprint_changes.py"
RECORDS = "goals/fingerprint-changes"
FOLDER_README = f"{RECORDS}/README.md"          # the folder's README: no record
KINDS = ("editorial", "strengthened")
PLACEHOLDER = "editorial or strengthened"       # the kind of the entries the check suggests, which it refuses
UNCLASSIFIED = "unclassified"
TIMEOUT = 300           # seconds a run; the check takes about 15 s on the full tree
LISTING_RUNS = 40       # runs `listing` makes at most (the check lists ten transitions a roadmap a run)
LISTING_NAME = "fprecords-listing.toml"         # the scratch record `listing` writes in the throwaway tree
MESSAGE = "Record the fingerprint changes"
TRACEBACK = "Traceback (most recent call last)"

# The lines the check prints (`against` in the script): one per unclassified transition, one per roadmap
# with more than ten, one per problem, the entries that would classify them, and its summary.
UNCLASSIFIED_LINE = re.compile(r"^UNCLASSIFIED: (?P<file>.+?):(?P<line>\d+): (?P<key>\S+): fp (?P<from>[0-9a-f]+) → "
                               r"(?P<to>[0-9a-f]+) \((?P<reason>[^)]*)\)(?P<rest>.*)$")
HIDDEN_LINE = re.compile(r"^UNCLASSIFIED: … and (?P<count>\d+) more sections? of (?P<roadmap>\S+)$")
SHARED = re.compile(r"; lines? (?P<lines>\d+(?:, \d+)*) ha(?:s|ve) the key too$")
REASSIGNED = re.compile(r"^; the id now names another section, (?P<titles>.+)$")
ERROR_LINE = re.compile(r"^ERROR: (?P<text>.*)$")
STALE_SECTION = re.compile(r"^(?P<file>\S+): an entry this change adds classifies nothing in it: \[\[section\]\] "
                           r"(?P<key>\S+) (?P<from>\S+) → (?P<to>\S+)$")
STALE_ROADMAP = re.compile(r"^(?P<file>\S+): an entry this change adds classifies nothing in it: \[\[roadmap\]\] "
                           r"(?P<roadmap>\S+) digest (?P<digest>\S+)$")
SUMMARY = re.compile(r"^check_fingerprint_changes: (?P<sections>\d+) sections? of (?P<roadmaps>\d+) roadmaps? change "
                     r"fingerprint against (?P<base>\S+): (?P<editorial>\d+) editorial, (?P<strengthened>\d+) "
                     r"strengthened, (?P<unclassified>\d+) unclassified; (?P<problems>\d+) problems? with the record "
                     r"files(?:; (?P<moved>\d+) items? that a goal moves to another line of (?:its|their) key)?\.$")
EARLY_SUMMARY = re.compile(r"^check_fingerprint_changes: (?P<sections>\d+) sections change fingerprint against "
                           r"(?P<base>\S+); none is read as classified until the record files are fixed\.$")
SUGGESTED = re.compile(r"^To record them, write a new file, such as (?P<path>\S+\.toml), with these entries, ")
ALTERNATIVE = re.compile(r"^or, (?:for these \d+ sections of \S+ at once|as an entry for \S+):$")
COVERS = "A [[roadmap]] entry covers exactly the sections it was computed for:"
ELAPSED = re.compile(r"^\(\d+ s\)$")
ENTRY_HEAD = re.compile(r"^\[\[(?P<table>section|roadmap)\]\]$")
COUNTS = ("sections", "roadmaps", "editorial", "strengthened", "unclassified", "problems", "moved")


def unavailable_text(checker: str) -> str:
    return (f"the fingerprint check is unavailable: {checker} has no `{SCRIPT}`, and the copy a pull request carries "
            "is not run")


def conflict_text(base_name: str) -> str:
    return f"cannot be computed until the conflict with {base_name or 'the base branch'} is resolved"


# --- the check's output ----------------------------------------------------------------------------

@dataclass
class Transition:
    """One change of a unit's fingerprint, which an entry classifies by (key, from_fp, to_fp)."""
    key: str
    from_fp: str
    to_fp: str
    file: str = ""                      # the README, and the unit's line in it
    line: int = 0
    reason: str = ""                    # the parts of its text that changed, as the check words them
    remark: str = ""                    # “old title” → “new title”, when the id now names another section
    shared: tuple[int, ...] = ()        # the other lines of the README given the key too
    fp_rule: int = 0
    state: str = UNCLASSIFIED           # as the check reads the merge: editorial, strengthened or unclassified

    @property
    def roadmap(self) -> str:
        """The roadmap's id: the key's first component (an id is letters and digits)."""
        return self.key.split(".", 1)[0]

    @property
    def transition(self) -> tuple[str, str, str]:
        return self.key, self.from_fp, self.to_fp

    def to_dict(self) -> dict:
        return {**asdict(self), "shared": list(self.shared), "roadmap": self.roadmap}


@dataclass
class FingerprintCheck:
    """One run of the check, read (`parse`)."""
    ran: bool = False                   # False: nothing was run (`unavailable` says why)
    failure: str = ""                   # why the run did not complete: a crash, a timeout, output it does not end with
    unavailable: str = ""
    base: str = ""
    transitions: list[Transition] = field(default_factory=list)    # the unclassified transitions it lists
    hidden: dict[str, int] = field(default_factory=dict)            # roadmap -> unclassified transitions not listed
    problems: list[str] = field(default_factory=list)               # its ERROR lines, verbatim
    # the entries of a file the change adds that classify nothing: (file, "section", key, from_fp, to_fp) or
    # (file, "roadmap", roadmap, digest), read off the problems
    stale: list[tuple] = field(default_factory=list)
    suggested: str = ""                 # the file name it suggests for a new record
    fp_rule: int = 0                    # the fingerprint rule of the entries it prints
    # roadmap -> (digest, sections) of the [[roadmap]] entry it prints for the roadmap's unclassified transitions
    roadmaps: dict[str, tuple[str, int]] = field(default_factory=dict)
    entries: dict[tuple, int] = field(default_factory=dict)     # (key, from_fp, to_fp) -> fp_rule of an entry printed
    counts: dict[str, int] = field(default_factory=dict)        # its summary line (`COUNTS`)
    early: bool = False                 # it stopped at problems with the record files: nothing read as classified
    unparsed: list[str] = field(default_factory=list)          # lines this reader does not know
    stderr: str = ""
    returncode: int = 0

    @property
    def completed(self) -> bool:
        return self.ran and not self.failure

    @property
    def ok(self) -> bool:
        """It completed, and reports nothing unclassified and no problem."""
        return (self.completed and not self.early and not self.problems
                and not any(self.counts.get(k) for k in ("unclassified", "problems", "moved")))


def parse(output: str, errors: str, returncode: int) -> FingerprintCheck:
    """The check's output read line by line. A traceback, an exit status other than 0 and 1, output
    without its summary line, or an exit status the summary contradicts (1 for a run that found
    nothing, 0 for one that did) is a failure of the check: nothing it printed is read as a finding."""
    def failed(why: str) -> FingerprintCheck:
        tail = next((x.strip() for x in reversed((errors or output).splitlines()) if x.strip()), "")
        return FingerprintCheck(ran=True, returncode=returncode,
                                failure=f"{SCRIPT} {why}" + (f": {tail[:300]}" if tail else ""))
    if TRACEBACK in errors or returncode not in (0, 1):
        return failed(f"exited {returncode}")
    check = FingerprintCheck(ran=True, returncode=returncode, stderr=errors.strip())
    blocks: list[list[str]] = []
    block: list[str] | None = None
    summary = False
    for raw in output.splitlines():
        line = raw.rstrip()
        if block is not None:
            if line and not ENTRY_HEAD.match(line):
                block.append(line)
                continue
            blocks.append(block)
            block = None
        if not line:
            continue
        if ENTRY_HEAD.match(line):
            block = [line]
        elif m := HIDDEN_LINE.match(line):
            check.hidden[m["roadmap"]] = int(m["count"])
        elif m := UNCLASSIFIED_LINE.match(line):
            check.transitions.append(transition_of(m))
        elif m := ERROR_LINE.match(line):
            check.problems.append(m["text"])
            if s := STALE_SECTION.match(m["text"]):
                check.stale.append((s["file"], "section", s["key"], s["from"], s["to"]))
            elif s := STALE_ROADMAP.match(m["text"]):
                check.stale.append((s["file"], "roadmap", s["roadmap"], s["digest"]))
        elif m := SUMMARY.match(line):
            summary = True
            check.counts = {k: int(m[k] or 0) for k in COUNTS}
        elif m := EARLY_SUMMARY.match(line):
            summary = check.early = True
            check.counts = {"sections": int(m["sections"])}
        elif m := SUGGESTED.match(line):
            check.suggested = m["path"]
        elif not (ALTERNATIVE.match(line) or line.startswith(COVERS) or ELAPSED.match(line)):
            check.unparsed.append(line)
    if block is not None:
        blocks.append(block)
    for lines in blocks:
        read_entry(check, lines)
    if not summary:
        return failed(f"exited {returncode} without its summary line")
    found = check.early or check.problems or any(check.counts.get(k) for k in ("unclassified", "problems", "moved"))
    if bool(found) != (returncode == 1):
        return failed(f"exited {returncode}, which its summary contradicts")
    return check


def transition_of(m: re.Match) -> Transition:
    """An `UNCLASSIFIED:` line's transition: its remark and the README's other lines of its key are
    read off the end of the line (a title may hold any character, the line numbers come last)."""
    rest, shared = m["rest"], ()
    if s := SHARED.search(rest):
        shared, rest = tuple(int(x) for x in s["lines"].split(", ")), rest[:s.start()]
    remark = r["titles"] if (r := REASSIGNED.match(rest)) else rest
    return Transition(m["key"], m["from"], m["to"], file=m["file"], line=int(m["line"]), reason=m["reason"],
                      remark=remark.strip(), shared=shared)


def read_entry(check: FingerprintCheck, lines: list[str]) -> None:
    """One entry the check suggests, cut out of its output and read as TOML: a `[[section]]` entry
    gives its transition's fingerprint rule, a `[[roadmap]]` entry the digest and count of the
    roadmap's transitions that no `[[section]]` entry classifies. Lines that are no such entry stay
    unparsed."""
    try:
        data = tomllib.loads("\n".join(lines))
        table = ENTRY_HEAD.match(lines[0])["table"]
        [entry] = data[table]
        rule = entry["fp_rule"]
        if table == "section":
            check.entries[(entry["key"], entry["from_fp"], entry["to_fp"])] = rule
        else:
            check.roadmaps[entry["roadmap"]] = (entry["digest"], entry["sections"])
    except (tomllib.TOMLDecodeError, KeyError, ValueError, TypeError):
        check.unparsed.extend(lines)
        return
    check.fp_rule = check.fp_rule or rule


def run(tree: Path, base: str, timeout: int | None = None, tmpdir: Path | None = None) -> FingerprintCheck:
    """The check that `tree` carries, run from its root against `base` (a commit `tree` can read),
    bounded by `timeout` (default `TIMEOUT`), with no bytecode written and no user site (`-B -E -s`);
    `tmpdir`, when given, is where its own temporary copy of the base goes."""
    if not (Path(tree) / SCRIPT).is_file():
        return FingerprintCheck(unavailable=f"the fingerprint check is unavailable in this tree (it has no `{SCRIPT}`)")
    done = sections.execute(Path(tree), [sys.executable, "-B", "-E", "-s", SCRIPT, "--base", base],
                            timeout or TIMEOUT, script=SCRIPT, env={"TMPDIR": str(tmpdir)} if tmpdir else None)
    if done.failure:
        return FingerprintCheck(ran=True, base=base, failure=done.failure)
    check = parse(done.output, done.errors, done.returncode)
    check.base = base
    return check


# --- the merge, in a throwaway tree with the trusted scripts --------------------------------------

def _rev(root: Path, rev: str) -> str:
    return sections._must(root, "rev-parse", "--verify", "-q", f"{rev}^{{commit}}")


def record_files(root: Path, rev: str) -> set[str]:
    """The paths under `RECORDS` at commit `rev` of `root`, the folder's README included."""
    return set(sections._must(root, "ls-tree", "-r", "--name-only", rev, "--", f"{RECORDS}/").splitlines())


# --- the pull request's own record among the files it changes ------------------------------------------
#
# The worker's checks of what a pull request changes outside its roadmap folders (the push gate, the
# reviewer's listing, carried acceptance, a repair carried onto a moved head) take the pull request's own
# record file as no such change. They ask these.

def record_path(path: str) -> bool:
    """Whether `path` is at a record file's place: a `*.toml` directly under `RECORDS`. The folder's
    README, a file in a subfolder and every other path are not. A name the check refuses is still at
    that place: whether the file is a valid record is the check's to say, and the review's."""
    folder, _sep, name = path.rpartition("/")
    return folder == RECORDS and name.endswith(".toml")


def is_record_path(path: str, base) -> bool:
    """Whether `path` is the pull request's own record file: at a record's place (`record_path`) and
    not among `base`, the paths under `RECORDS` that the base has (`record_files` of the branch the pull
    request merges into, and of its merge base with it). A record file the base has is never the pull
    request's own, whatever the change does to it: an edit or a removal of one is a change outside the
    roadmaps, which the content repository's check fails and a reviewer must see. A caller asks it of
    a path the change adds, edits or removes (`own_records_in`), never of one a rename or a copy names."""
    return record_path(path) and path not in base


def own_records_in(listing: str, base) -> set[str]:
    """The pull request's own record files (`is_record_path`, `base` as there) among the paths of
    `listing`, what `git diff --name-status -M` or `git log --format= --name-status -M` prints for
    commits of the pull request. A path that a rename or a copy names, on either side, is none: a
    listing of names gives a renamed file under its new name alone, so a record file the base has,
    moved to another name, would leave unseen."""
    out = set()
    for line in listing.splitlines():
        status, *paths = line.split("\t")
        if len(paths) == 1 and status[:1] in ("A", "M", "D") and is_record_path(paths[0], base):
            out.add(paths[0])
    return out


def own_records(git, bases, *listing: str) -> set[str]:
    """`own_records_in` of what `git(*listing)` prints, against the record files that `git` lists at
    each of `bases`. `git(*args) -> str` runs git where the commits are and raises when git fails (a
    listing of the base that failed must not read as an empty one); what it raises is the caller's,
    which then takes no file for the pull request's own record."""
    base: set[str] = set()
    for rev in bases:
        base |= set(git("ls-tree", "-r", "--name-only", rev, "--", f"{RECORDS}/").splitlines())
    return own_records_in(git(*listing), base)


class MergedTree:
    """A throwaway shared clone of the content repository `root` holding the merge of a pull request:
    GitHub's merge commit `merge` (its first parent the base, its second the head), or `head` merged
    into `base` there (a merge that is not committed). Its scripts directory is the trusted ref
    `checker`'s (`sections.replace_scripts`). A context manager: on entry `failure`, `conflict` or
    `unavailable` says why there is nothing to check, else `ready`; on exit the clone is gone. `work`:
    the directory the clone, and the check's own temporary copy of the base, go in (default: the
    system's temporary directory)."""

    def __init__(self, root: Path, checker: str, *, merge: str = "", head: str = "", base: str = "",
                 work: Path | None = None, base_name: str = "main"):
        self.root, self.checker, self.base_name = Path(root), checker, base_name
        self.merge, self.head, self.base = merge, head, base
        self.work = Path(work) if work else None
        self.failure = self.conflict = self.unavailable = ""
        self.tree: Path | None = None
        self.own: list[str] = []                    # the pull request's own record files
        self.main_records: set[str] = set()         # the record files the base has
        self._tmp: tempfile.TemporaryDirectory | None = None

    @property
    def ready(self) -> bool:
        return self.tree is not None and not (self.failure or self.conflict or self.unavailable)

    def __enter__(self) -> MergedTree:
        errors = (sections.GitFailed, OSError, subprocess.SubprocessError)
        try:
            trusted = _rev(self.root, self.checker)
        except errors as exc:
            self.failure = f"the trusted copy of {SCRIPT} ({self.checker}) cannot be read: {exc}"
            return self
        if sections._git(self.root, "cat-file", "-e", f"{trusted}:{SCRIPT}").returncode != 0:
            self.unavailable = unavailable_text(self.checker)
            return self
        if self.work:
            self.work.mkdir(parents=True, exist_ok=True)
        self._tmp = tempfile.TemporaryDirectory(prefix="fingerprint-check-", dir=self.work)
        tree = Path(self._tmp.name) / "content"
        try:
            if self.merge:
                self.merge = _rev(self.root, self.merge)
                self.base, self.head = _rev(self.root, f"{self.merge}^1"), _rev(self.root, f"{self.merge}^2")
                sections.shared_clone(self.root, self.merge, tree)
            else:
                self.head, self.base = _rev(self.root, self.head), _rev(self.root, self.base)
                sections.shared_clone(self.root, self.base, tree)
                merged = sections._git(tree, "-c", "user.name=fingerprint-check", "-c",
                                       "user.email=fingerprint-check@invalid", "merge", "-q", "--no-ff", "--no-commit",
                                       "--no-edit", self.head)
                if merged.returncode:
                    said = (merged.stdout + merged.stderr).strip()
                    if "CONFLICT" in said or "conflict" in said:
                        self.conflict = conflict_text(self.base_name)
                    else:
                        self.failure = f"the head could not be merged into the base: {said[:200]}"
                    return self
            sections.replace_scripts(tree, trusted)
            self.main_records = record_files(self.root, self.base)
            self.own = sorted(record_files(self.root, self.head) - self.main_records - {FOLDER_README})
        except errors as exc:
            self.failure = f"no copy of the merge to check: {exc}"
            return self
        self.tree = tree
        return self

    def __exit__(self, *exc) -> None:
        if self._tmp is not None:
            self._tmp.cleanup()

    def run(self, files: dict[str, str | None] | None = None, timeout: int | None = None) -> FingerprintCheck:
        """The check of the merge against the base, with `files` (record paths -> text; None: removed)
        in place of what the merge holds at those paths, for this run only."""
        if not self.ready:          # (a conflict is the tree's to say: nothing ran)
            return FingerprintCheck(ran=bool(self.failure), failure=self.failure, unavailable=self.unavailable)
        saved: dict[str, bytes | None] = {}
        try:
            for path, text in (files or {}).items():
                if not path.startswith(f"{RECORDS}/") or path == FOLDER_README or ".." in path.split("/"):
                    raise ValueError(f"not a record path: {path}")
                target = self.tree / path
                saved[path] = target.read_bytes() if target.is_file() else None
                if text is None:
                    target.unlink(missing_ok=True)
                else:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_text(text, encoding="utf-8")
            return run(self.tree, self.base, timeout, tmpdir=self.work)
        finally:
            for path, data in saved.items():
                target = self.tree / path
                if data is None:
                    target.unlink(missing_ok=True)
                else:
                    target.write_bytes(data)

    def text(self, path: str) -> str:
        return (self.tree / path).read_text(encoding="utf-8", errors="replace") if self.ready else ""


# --- what the merge needs recorded ----------------------------------------------------------------

@dataclass
class Inspection:
    """A pull request's merge, read: what the check says of it as it is (`check`, what CI reads), and
    every transition a record file of main does not classify (`transitions`), each with its state."""
    head: str = ""
    base: str = ""
    merge: str = ""                     # GitHub's merge commit; '' for a merge made in the throwaway tree
    failure: str = ""
    conflict: str = ""
    unavailable: str = ""
    blocked: str = ""                   # why no transition can be listed although the check ran
    check: FingerprintCheck = field(default_factory=FingerprintCheck)
    transitions: list[Transition] = field(default_factory=list)
    by_main: int = 0                    # transitions a record file of main classifies (counted, not listed)
    own: list[str] = field(default_factory=list)
    own_text: str = ""                  # the one own record file's text
    own_record: dict = field(default_factory=dict)
    own_problem: str = ""               # why that file could not be read
    main_records: set[str] = field(default_factory=set)
    suggested: str = ""
    fp_rule: int = 0
    notes: list[str] = field(default_factory=list)

    @property
    def completed(self) -> bool:
        return not (self.failure or self.conflict or self.unavailable or self.blocked) and self.check.completed

    @property
    def ok(self) -> bool:
        return self.completed and self.check.ok

    @property
    def unclassified(self) -> list[Transition]:
        return [t for t in self.transitions if t.state == UNCLASSIFIED]

    def to_dict(self) -> dict:
        return {"head": self.head, "base": self.base, "merge": self.merge, "failure": self.failure,
                "conflict": self.conflict, "unavailable": self.unavailable, "blocked": self.blocked,
                "counts": self.check.counts, "early": self.check.early, "problems": self.check.problems,
                "stale": [list(s) for s in self.check.stale if s[0] in self.own], "own": self.own,
                "suggested": self.suggested, "by_main": self.by_main, "notes": self.notes,
                "unparsed": self.check.unparsed, "classified": self.ok,
                "transitions": [t.to_dict() for t in self.transitions]}


def listing(tree: MergedTree, clear: dict[str, None], first: FingerprintCheck) -> tuple[dict[tuple, Transition], str]:
    """Every transition `first` (a run with the pull request's own record files set aside: `clear`)
    leaves unclassified, by (key, from_fp, to_fp), and '' or why they could not all be listed. The
    check lists ten a roadmap: while it hides some, it runs again with those listed so far classified
    by a scratch record of the throwaway tree (`LISTING_NAME`), which lists the next ten. Nothing that
    scratch record says is read as a classification."""
    found = {t.transition: t for t in first.transitions}
    hidden, runs = dict(first.hidden), 1
    name = next(f"{RECORDS}/{n}{LISTING_NAME}" for n in ("", *range(2, 100))
                if f"{RECORDS}/{n}{LISTING_NAME}" not in tree.main_records)
    rule = first.fp_rule
    while hidden:
        if runs >= LISTING_RUNS or not rule:
            return found, f"the check lists ten transitions a roadmap a run, and {runs} runs did not list them all"
        scratch = [{"key": k, "from_fp": a, "to_fp": b, "fp_rule": rule, "kind": "editorial"} for k, a, b in found]
        more = tree.run({**clear, name: render(scratch, [])})
        runs += 1
        if not more.completed or more.early:
            why = more.failure or "; ".join(more.problems[:2])
            return found, f"the check failed while it listed the transitions: {why}"
        new = {t.transition: t for t in more.transitions if t.transition not in found}
        if not new:
            return found, "the check stopped listing new transitions while it still hid some"
        found.update(new)
        hidden = dict(more.hidden)
    for roadmap, (_digest, count) in sorted(first.roadmaps.items()):
        listed = sum(1 for t in found.values() if t.roadmap == roadmap)
        if listed != count:
            return found, f"the check counts {count} transitions of {roadmap} and lists {listed}"
    return found, ""


def inspect(tree: MergedTree) -> Inspection:
    """The merge in `tree` read: the check as it stands, then with the pull request's own record files
    set aside and every transition listed (`listing`), each with the state the check gives it, from the
    own record file's entries that it reads (`own_entries`)."""
    out = Inspection(head=tree.head, base=tree.base, merge=tree.merge, failure=tree.failure, conflict=tree.conflict,
                     unavailable=tree.unavailable, own=list(tree.own), main_records=set(tree.main_records))
    if not tree.ready:
        return out
    out.check = tree.run()
    if not out.check.completed:
        out.failure, out.unavailable = out.check.failure, out.check.unavailable
        return out
    if len(out.own) == 1:
        out.own_text = tree.text(out.own[0])
        try:
            data = tomllib.loads(out.own_text)
            out.own_record = data if isinstance(data, dict) else {}
        except tomllib.TOMLDecodeError as exc:
            out.own_problem = f"{out.own[0]} does not parse: {exc}"
    clear = dict.fromkeys(out.own)
    opened = tree.run(clear) if out.own else out.check
    if not opened.completed:
        out.failure = opened.failure or "the check did not run with the record files of the pull request set aside"
        return out
    if opened.early:
        out.blocked = ("with the pull request's own record files set aside the check still stops at problems with the "
                       "record files (" + "; ".join(opened.problems[:3]) + "): no transition can be listed")
        return out
    found, why = listing(tree, clear, opened)
    if why:
        out.blocked = why
        return out
    out.by_main = opened.counts.get("editorial", 0) + opened.counts.get("strengthened", 0)
    out.suggested, out.fp_rule = opened.suggested, opened.fp_rule
    for t in found.values():
        t.fp_rule = opened.entries.get(t.transition) or opened.fp_rule
    out.transitions = sorted(found.values(), key=lambda t: (t.roadmap, t.file, t.line, t.transition))
    if opened.unparsed or out.check.unparsed:
        out.notes.append("the check printed lines this reader does not know: "
                         + " | ".join((opened.unparsed + out.check.unparsed)[:3]))
    own = own_entries(out)
    for t in out.transitions:
        if out.check.early:
            continue
        if t.transition in own.sections:
            t.state = own.sections[t.transition]["kind"]
        elif t.roadmap in own.roadmaps and t.transition not in own.named:
            t.state = own.roadmaps[t.roadmap]["kind"]
    if not out.check.early and len(out.unclassified) != out.check.counts.get("unclassified", 0):
        out.notes.append(f"the states read here leave {len(out.unclassified)} transitions unclassified and the check "
                         f"{out.check.counts.get('unclassified', 0)}: the check's count decides")
    return out


@dataclass
class OwnEntries:
    """The entries of a pull request's own record file that still classify a transition of it."""
    sections: dict[tuple, dict] = field(default_factory=dict)     # (key, from_fp, to_fp) -> entry
    roadmaps: dict[str, dict] = field(default_factory=dict)       # roadmap -> entry whose digest still matches
    named: set[tuple] = field(default_factory=set)                 # every transition a [[section]] entry of it names
    dropped: list[str] = field(default_factory=list)              # the others, and why


def own_entries(insp: Inspection) -> OwnEntries:
    """The own record file's entries that classify a transition the merge leaves to it: a `[[section]]`
    entry whose (key, from_fp, to_fp) is one, a `[[roadmap]]` entry that the check read as matching
    (it is not among the entries it says classify nothing; that cannot be told while it stops at
    problems with the record files). Every other entry is dropped, with why."""
    out, record = OwnEntries(), insp.own_record
    wanted = {t.transition for t in insp.transitions}
    roadmaps = {t.roadmap for t in insp.transitions}
    stale = {(s[2], s[3]) for s in insp.check.stale if s[1] == "roadmap" and s[0] in insp.own}
    listed = {table: entries if isinstance(entries := record.get(table), list) else []
              for table in ("section", "roadmap")}
    for e in listed["section"]:
        if not isinstance(e, dict):
            continue
        triple = (e.get("key"), e.get("from_fp"), e.get("to_fp"))
        out.named.add(triple)
        what = f"[[section]] {triple[0]} {triple[1]} → {triple[2]}"
        if e.get("kind") not in KINDS:
            out.dropped.append(f"{what}: its kind {e.get('kind')!r} is neither of the two")
        elif triple not in wanted:
            out.dropped.append(f"{what}: classifies no transition of the merge that main's record files leave open")
        elif insp.fp_rule and e.get("fp_rule") != insp.fp_rule:
            out.dropped.append(f"{what}: of fingerprint rule {e.get('fp_rule')!r}, not {insp.fp_rule}")
        else:
            out.sections[triple] = e
    for e in listed["roadmap"]:
        if not isinstance(e, dict):
            continue
        what = f"[[roadmap]] {e.get('roadmap')}"
        if e.get("kind") not in KINDS:
            out.dropped.append(f"{what}: its kind {e.get('kind')!r} is neither of the two")
        elif insp.check.early:
            out.dropped.append(f"{what}: whether its digest still matches is not known (the check stopped at problems "
                               "with the record files)")
        elif (e.get("roadmap"), e.get("digest")) in stale or e.get("roadmap") not in roadmaps:
            out.dropped.append(f"{what}: its digest no longer matches the roadmap's transitions")
        else:
            out.roadmaps[e["roadmap"]] = e
    return out


# --- the kinds a person or an agent supplies --------------------------------------------------------

@dataclass
class Kinds:
    """A kinds file: `[[section]] key = "Name.2.2"` and `[[roadmap]] roadmap = "Name"`, each with `kind`
    (editorial or strengthened) and optionally `note`; a `[[roadmap]]` entry gives the kind of every
    transition of the roadmap that no `[[section]]` entry of the file names. Each entry is kept with its
    line: name -> (kind, note, line)."""
    sections: dict[str, tuple[str, str, int]] = field(default_factory=dict)
    roadmaps: dict[str, tuple[str, str, int]] = field(default_factory=dict)


HEADER = re.compile(r"^\s*\[\[\s*(section|roadmap)\s*\]\]")
TABLE_LINE = re.compile(r"""^\s*\[\[?\s*("[^"]*"|'[^']*'|[A-Za-z0-9_-]+)""")
KEY_LINE = re.compile(r"""^\s*("(?:[^"\\]|\\.)*"|'[^']*'|[A-Za-z0-9_-]+)\s*=""")


def line_index(text: str) -> dict[tuple, int]:
    """Where each entry of a kinds file and each of its keys starts: (table, n) and (table, n, key) ->
    line; ("", 0, name) for a key or a table outside the entries. Read line by line, for the messages
    only."""
    where: dict[tuple, int] = {}
    count: dict[str, int] = {}
    current: tuple = ("", 0)
    for number, line in enumerate(text.splitlines(), 1):
        if m := HEADER.match(line):
            count[m[1]] = count.get(m[1], 0) + 1
            current = (m[1], count[m[1]])
            where.setdefault(current, number)
        elif m := TABLE_LINE.match(line):
            where.setdefault(("", 0, m[1].strip("\"'")), number)
            current = ("?", number)
        elif m := KEY_LINE.match(line):
            where.setdefault((*current, m[1].strip("\"'")), number)
    return where


def read_kinds(text: str, name: str = "the kinds file") -> tuple[Kinds, list[str]]:
    """The kinds file's entries, and its errors, each naming its line: a file that does not parse, an
    unknown table or key, an entry without its name or kind, a kind other than the two words, a note
    that is not text, a name given twice."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return Kinds(), [f"{name} does not parse: {exc}"]
    where, out, errors = line_index(text), Kinds(), []
    for key in sorted(set(data) - {"section", "roadmap"}):
        errors.append(f"{name}, line {where.get(('', 0, key), 1)}: unknown key `{key}`: a kinds file holds [[section]] "
                      "and [[roadmap]] entries only")
    for table, label, store in (("section", "key", out.sections), ("roadmap", "roadmap", out.roadmaps)):
        entries = data.get(table, [])
        if not isinstance(entries, list):
            errors.append(f"{name}, line {where.get(('', 0, table), 1)}: `{table}` must be an array of tables, "
                          f"[[{table}]]")
            continue
        for n, entry in enumerate(entries, 1):
            at = where.get((table, n), 1)

            def line(key: str, table=table, n=n, at=at) -> int:
                return where.get((table, n, key), at)
            if not isinstance(entry, dict):
                errors.append(f"{name}, line {at}: [[{table}]] is not a table")
                continue
            bad = False
            for key in sorted(set(entry) - {label, "kind", "note"}):
                errors.append(f"{name}, line {line(key)}: unknown key `{key}` in [[{table}]] (it takes {label}, kind "
                              "and note)")
                bad = True
            value, kind, note = entry.get(label), entry.get("kind"), entry.get("note", "")
            if not isinstance(value, str) or not value.strip():
                errors.append(f"{name}, line {line(label)}: [[{table}]] needs `{label}`, a "
                              + ("section key such as `Name.2.2`" if table == "section" else "roadmap id"))
                bad = True
            if kind not in KINDS:
                errors.append(f"{name}, line {line('kind')}: kind {kind!r} is neither \"editorial\" nor "
                              "\"strengthened\"")
                bad = True
            if not isinstance(note, str):
                errors.append(f"{name}, line {line('note')}: note is not text")
                bad = True
            if bad:
                continue
            if value in store:
                errors.append(f"{name}, line {at}: `{value}` is named twice (also on line {store[value][2]})")
                continue
            store[value] = (kind, note, at)
    return out, errors


def kinds_errors(kinds: Kinds, transitions: list[Transition], name: str = "the kinds file") -> list[str]:
    """The kinds file's entries that name nothing of this pull request: a key or a roadmap with no
    transition that main's record files leave open."""
    keys, roadmaps = {t.key for t in transitions}, {t.roadmap for t in transitions}
    out = [f"{name}, line {line}: `{key}` is not a unit whose fingerprint this pull request changes (or a record "
           "file main has classifies its change)" for key, (_k, _n, line) in kinds.sections.items() if key not in keys]
    out += [f"{name}, line {line}: roadmap `{r}` has no transition of this pull request to classify"
            for r, (_k, _n, line) in kinds.roadmaps.items() if r not in roadmaps]
    return out


# --- the record --------------------------------------------------------------------------------------

def toml_string(text: str) -> str:
    """`text` as a TOML basic string (JSON's escapes are TOML's, DEL aside)."""
    return json.dumps(text, ensure_ascii=False).replace("\x7f", "\\u007f")


def render(section_entries: list[dict], roadmap_entries: list[dict]) -> str:
    """A record file: the `[[section]]` entries sorted by key (then from_fp, to_fp), then the
    `[[roadmap]]` entries sorted by roadmap, each with its fields in the check's order and its note
    when it has one. Only the two kinds are ever written (ValueError otherwise)."""
    blocks = []
    tables = [("section", ("key", "from_fp", "to_fp", "fp_rule", "kind"),
               sorted(section_entries, key=lambda e: (e["key"], e["from_fp"], e["to_fp"]))),
              ("roadmap", ("roadmap", "kind", "fp_rule", "sections", "digest"),
               sorted(roadmap_entries, key=lambda e: e["roadmap"]))]
    for table, order, entries in tables:
        for e in entries:
            if e["kind"] not in KINDS:
                raise ValueError(f"a record entry's kind is {e['kind']!r}: only {' and '.join(KINDS)} are written")
            fields = [(k, e[k]) for k in order] + ([("note", e["note"])] if e.get("note") else [])
            blocks.append("\n".join([f"[[{table}]]"] + [f"{k} = {toml_string(v) if isinstance(v, str) else v}"
                                                         for k, v in fields]))
    return "\n\n".join(blocks) + "\n" if blocks else ""


@dataclass
class Record:
    """The record `build` makes of a pull request's merge, and what it leaves."""
    path: str = ""                      # the file written ('' : nothing to write)
    text: str = ""
    old: str = ""                       # the file's text at the head ('' : a new file)
    remove: bool = False                # the own file is removed: nothing is left for it to classify
    refused: str = ""                   # why nothing is written
    sections: int = 0
    roadmaps: list[str] = field(default_factory=list)              # the roadmaps given a [[roadmap]] entry
    remaining: list[Transition] = field(default_factory=list)      # transitions nobody classified
    dropped: list[str] = field(default_factory=list)               # entries of the own file not carried
    notes: list[str] = field(default_factory=list)
    check: FingerprintCheck | None = None                          # the check of the merge with the record in place

    @property
    def files(self) -> dict[str, str | None]:
        return {self.path: None if self.remove else self.text} if self.path else {}

    def diff(self) -> str:
        return "".join(difflib.unified_diff(self.old.splitlines(keepends=True),
                                            ("" if self.remove else self.text).splitlines(keepends=True),
                                            fromfile=f"a/{self.path}" if self.old else "/dev/null",
                                            tofile="/dev/null" if self.remove else f"b/{self.path}"))


def wanted_roadmaps(spec: str | set[str] | None, transitions: list[Transition]) -> set[str]:
    """The roadmaps the caller asks `[[roadmap]]` entries for: "*" every one, else a comma list or a set."""
    if not spec:
        return set()
    if spec == "*":
        return {t.roadmap for t in transitions}
    return {x.strip() for x in spec.split(",") if x.strip()} if isinstance(spec, str) else set(spec)


def build(tree: MergedTree, insp: Inspection, kinds: Kinds | None = None, note: str = "",
          roadmap_entries: str | set[str] | None = None, partial: bool = False) -> Record:
    """The record of the merge in `tree` (`insp`, read from it): each transition's kind, by precedence
    the kinds file's `[[section]]` for its key, its `[[roadmap]]` for its roadmap, the own record file's
    `[[section]]` entry for the same (key, from_fp, to_fp), its `[[roadmap]]` entry for the roadmap when
    the check still reads that entry as matching; none otherwise. A note goes with a kind: the kinds
    file's, else `note`, else the own file's for the same kind. An entry of the own file that classifies
    nothing any more is dropped. `[[section]]` entries, except for the roadmaps `roadmap_entries` names
    whose transitions left to such an entry (those no `[[section]]` entry of the kinds file or of the
    own file names) all have one kind: their digest is the one the check prints with the `[[section]]`
    entries in place. A record that leaves transitions unclassified is written only with `partial`;
    one with no entry removes the own file. Finally the check runs with the record in place (`check`)."""
    rec = Record(old=insp.own_text)
    if not insp.completed:
        rec.refused = insp.failure or insp.conflict or insp.unavailable or insp.blocked or "the check did not complete"
        return rec
    if len(insp.own) > 1:
        rec.refused = (f"the pull request has {len(insp.own)} record files of its own ({', '.join(insp.own)}): "
                       "which one stands is a person's decision; nothing written")
        return rec
    own = own_entries(insp)
    rec.dropped = own.dropped + ([insp.own_problem] if insp.own_problem else [])
    rec.path = insp.own[0] if insp.own else insp.suggested
    if rec.path in insp.main_records:
        rec.refused = f"{rec.path} is a record file main has; it is never edited"
        return rec
    kinds = kinds or Kinds()
    chosen: dict[tuple, tuple[str, str, str]] = {}          # transition -> (kind, note, source)
    for t in insp.transitions:
        carried = (own.sections.get(t.transition)
                   or (own.roadmaps.get(t.roadmap) if t.transition not in own.named else None)) or {}
        supplied = kinds.sections.get(t.key) or kinds.roadmaps.get(t.roadmap)
        if supplied:
            kind, given, _line = supplied
            given = given or note or (carried.get("note") or "" if kind == carried.get("kind") else "")
            chosen[t.transition] = (kind, given, "section" if t.key in kinds.sections else "roadmap")
        elif carried:
            chosen[t.transition] = (carried["kind"], carried.get("note") or "",
                                    "own-section" if t.transition in own.sections else "own-roadmap")
    bulk: dict[str, tuple[str, str, list[Transition]]] = {}
    for roadmap in sorted(wanted_roadmaps(roadmap_entries, insp.transitions)):
        mine = [t for t in insp.transitions if t.roadmap == roadmap]
        rest = [t for t in mine if chosen.get(t.transition, ("", "", ""))[2] not in ("section", "own-section")]
        if not mine:
            rec.notes.append(f"{roadmap}: no transition of this pull request; no [[roadmap]] entry")
            continue
        if not rest:
            continue
        kinds_left = sorted({chosen[t.transition][0] if t.transition in chosen else UNCLASSIFIED for t in rest})
        if len(kinds_left) != 1 or kinds_left[0] == UNCLASSIFIED:
            told = ", ".join(f"{sum(1 for t in rest if chosen.get(t.transition, (UNCLASSIFIED,))[0] == k)} {k}"
                             for k in kinds_left)
            rec.notes.append(f"{roadmap}: no [[roadmap]] entry: the {len(rest)} transitions no [[section]] entry names "
                             f"are {told}; written as [[section]] entries")
            continue
        kind = kinds_left[0]
        given = kinds.roadmaps.get(roadmap, ("", "", 0))[1] or note
        notes = {chosen[t.transition][1] for t in rest}
        bulk[roadmap] = (kind, given or (notes.pop() if len(notes) == 1 else ""), rest)
    in_bulk = {t.transition for _k, _n, rest in bulk.values() for t in rest}

    def section_entries() -> list[dict]:
        return [{"key": t.key, "from_fp": t.from_fp, "to_fp": t.to_fp, "fp_rule": t.fp_rule or insp.fp_rule,
                 "kind": chosen[t.transition][0], "note": chosen[t.transition][1]}
                for t in insp.transitions if t.transition in chosen and t.transition not in in_bulk]
    rest_of_own = dict.fromkeys(insp.own)
    roadmap_list: list[dict] = []
    if bulk:
        probe = tree.run({**rest_of_own, rec.path: render(section_entries(), [])})
        for roadmap, (kind, given, rest) in bulk.items():
            digest, count = probe.roadmaps.get(roadmap, ("", 0)) if probe.completed and not probe.early else ("", 0)
            if not digest or count != len(rest):
                rec.notes.append(f"{roadmap}: no [[roadmap]] entry: the check printed no digest for exactly its "
                                 f"{len(rest)} transitions; written as [[section]] entries")
                in_bulk -= {t.transition for t in rest}
                continue
            rec.roadmaps.append(roadmap)
            roadmap_list.append({"roadmap": roadmap, "kind": kind, "fp_rule": probe.fp_rule or insp.fp_rule,
                                 "sections": count, "digest": digest, "note": given})
    entries = section_entries()
    rec.sections = len(entries)
    rec.text = render(entries, roadmap_list)
    rec.remaining = [t for t in insp.transitions if t.transition not in chosen]
    if rec.remaining and not partial:
        rec.refused = (f"{len(rec.remaining)} transition{'s' if len(rec.remaining) != 1 else ''} nobody classified "
                       "would stay unclassified; nothing written (a partial record is written only when allowed)")
        return rec
    if not rec.text:
        if rec.remaining:
            rec.refused = "no transition is classified; nothing written"
            return rec
        if not insp.own:
            rec.path = ""
            return rec
        rec.remove = True
    rec.check = tree.run({**rest_of_own, **rec.files})
    if not rec.check.completed:
        rec.refused = f"the check of the merge with this record did not complete: {rec.check.failure}"
    elif rec.check.early or rec.check.problems:
        rec.refused = "the check reports problems with this record: " + "; ".join(rec.check.problems[:3])
    elif rec.check.counts.get("unclassified", 0) != len(rec.remaining):
        rec.refused = (f"the check leaves {rec.check.counts.get('unclassified', 0)} transitions unclassified with this "
                       f"record, not the {len(rec.remaining)} it was built to leave; nothing written")
    return rec


# --- what is printed ----------------------------------------------------------------------------------

def counts_text(check: FingerprintCheck) -> str:
    c = check.counts
    if check.early:
        return (f"{c.get('sections', 0)} transitions; the check stops at problems with the record files and reads "
                "none as classified")
    moved = f"; {c['moved']} item(s) a goal moves to another line of its key" if c.get("moved") else ""
    return (f"{c.get('sections', 0)} transitions of {c.get('roadmaps', 0)} roadmaps: "
            f"{c.get('editorial', 0)} editorial, {c.get('strengthened', 0)} strengthened, "
            f"{c.get('unclassified', 0)} unclassified; "
            f"{c.get('problems', 0)} problem(s) with the record files{moved}")


def where_text(insp: Inspection) -> str:
    how = f"GitHub's merge commit {insp.merge[:7]}" if insp.merge else "merged here"
    return f"head {insp.head[:7]} into base {insp.base[:7]} ({how})"


def transition_line(t: Transition) -> str:
    extra = f"; the id now names another section, {t.remark}" if t.remark else ""
    if t.shared:
        extra += f"; line{'s' if len(t.shared) > 1 else ''} {', '.join(map(str, t.shared))} with the same key"
    return f"  {t.state:<12} {t.key}  {t.from_fp} → {t.to_fp}  {t.file}:{t.line} ({t.reason}){extra}"


def report_lines(number: int, insp: Inspection) -> list[str]:
    """The report of one pull request: where it was checked, the check's counts, the own record file,
    each roadmap's transitions with their state, the own file's entries that classify nothing, the
    problems, and whether everything is classified."""
    head = f"#{number}: {where_text(insp)}"
    if insp.conflict or insp.unavailable or insp.failure or not insp.check.completed:
        why = insp.conflict or insp.unavailable or f"the check itself failed ({insp.failure or insp.check.failure}); " \
              "nothing was checked, and this is not a finding against the pull request"
        return [f"{head}: {why}"]
    lines = [head, f"fingerprints: {counts_text(insp.check)}"]
    if len(insp.own) > 1:
        lines.append(f"own record files: {', '.join(insp.own)} (several: the worker writes none of them)")
    elif insp.own:
        lines.append(f"own record file: {insp.own[0]}")
    else:
        lines.append("own record file: none" + (f" (a new one: {insp.suggested})" if insp.suggested else ""))
    if insp.blocked:
        lines.append(f"transitions not listed: {insp.blocked}")
    by_roadmap: dict[str, list[Transition]] = {}
    for t in insp.transitions:
        by_roadmap.setdefault(t.roadmap, []).append(t)
    for roadmap, ts in sorted(by_roadmap.items()):
        states = ", ".join(f"{n} {s}" for s in (*KINDS, UNCLASSIFIED) if (n := sum(1 for t in ts if t.state == s)))
        lines.append(f"{roadmap}: {len(ts)} transition{'s' if len(ts) != 1 else ''} ({states})")
        lines += [transition_line(t) for t in ts]
    if insp.by_main:
        lines.append(f"classified by record files main has: {insp.by_main}")
    stale = [p for p in insp.check.problems if (STALE_SECTION.match(p) or STALE_ROADMAP.match(p))
             and p.split(":", 1)[0] in insp.own]
    lines += [f"stale entry: {p}" for p in stale]
    lines += [f"problem: {p}" for p in insp.check.problems if p not in stale]
    lines += [f"note: {n}" for n in insp.notes]
    if insp.check.ok:
        lines.append("everything is classified")
    else:
        lines.append(f"not everything is classified: {insp.check.counts.get('unclassified', 0)} unclassified, "
                     f"{len(insp.check.problems)} problem(s)" if not insp.check.early else
                     "not everything is classified: the record files have problems, and the check reads none of them")
    return lines


def record_lines(number: int, rec: Record) -> list[str]:
    """What `fingerprints --kinds` prints: the record, its diff against the present file, and what it
    leaves."""
    lines = []
    if rec.path:
        what = ("removed (nothing is left for it to classify)" if rec.remove else
                f"{rec.sections} [[section]] entr{'ies' if rec.sections != 1 else 'y'}"
                + (f", [[roadmap]] entries for {', '.join(rec.roadmaps)}" if rec.roadmaps else ""))
        lines.append(f"#{number}: record {rec.path}: {what}")
    lines += [f"dropped: {d}" for d in rec.dropped]
    lines += [f"note: {n}" for n in rec.notes]
    if rec.remaining:
        lines.append(f"unclassified: {len(rec.remaining)} transition(s) nobody classified")
        lines += [transition_line(t) for t in rec.remaining]
    if rec.refused:
        lines.append(f"#{number}: not written: {rec.refused}")
    if not rec.path:
        if not rec.refused:
            lines.append(f"#{number}: no transition needs a record; nothing to write")
        return lines
    if rec.text:
        lines += ["--- the record ---", rec.text.rstrip("\n")]
    diff = rec.diff()
    lines += (["--- its diff against the present file ---", diff.rstrip("\n")] if diff
              else ["(the present file already reads so)"])
    if rec.check is not None and rec.check.completed:
        lines.append(f"with this record the check says: {counts_text(rec.check)}")
    return lines


# --- a pull request: fetch, check, write ------------------------------------------------------------

def workdir(cfg) -> Path:
    """The command's own directory: its content checkout, throwaway trees and worktrees."""
    return cfg.state_dir() / "fingerprints"


def checker_ref(cfg) -> str:
    return f"origin/{cfg.project.branch}"


def content_checkout(cfg) -> Path:
    """The command's checkout of the content repository at its main (`gitops.sync_checkout`)."""
    dest = workdir(cfg) / "content"
    gitops.sync_checkout(cfg.repositories.content, dest, cfg.project.branch)
    return dest


def fetch_pull(root: Path, number: int, base_ref: str) -> tuple[str, str, str]:
    """(the head, GitHub's merge commit or '', the base branch's commit) of pull request #number, fetched
    into the checkout `root`; each is checked out once, so that a checkout that fetches blobs on demand
    holds the files the throwaway trees read."""
    head = gitops.fetch_pr_head(root, number)
    merge = gitops.fetch_pr_merge(root, number)
    gitops.git(root, "fetch", "-q", "origin", f"+refs/heads/{base_ref}:refs/remotes/origin/{base_ref}")
    base = gitops.git(root, "rev-parse", "--verify", f"origin/{base_ref}^{{commit}}").strip()
    for sha in dict.fromkeys(x for x in (merge, head, base) if x):
        gitops.git(root, "checkout", "-q", "--force", "--detach", sha)
    return head, merge, base


def current_merge(root: Path, merge: str, head: str) -> str:
    """GitHub's merge commit when it is the merge of `head` (its second parent), else ''."""
    if not merge:
        return ""
    second = gitops.git(root, "rev-parse", "--verify", "-q", f"{merge}^2", check=False).strip()
    return merge if second == head else ""


def push_refusal(cfg, operator: str, author: str, status: dict | None, head: str) -> str:
    """Why the worker may not push to the pull request ('' when it may), by the test its fix jobs and hand
    tools make: its author is this operator, or both are in `[roadmap] pool` (pool members act for one
    another: the PR-review lane's repairs); and, as `relayout.refusal` reads its state, it is open, no
    human approval stands, it is not in the merge queue, it is still at `head`, and its branch can be
    named."""
    pool = {str(x).lower() for x in cfg.roadmap.pool}
    me, them = (operator or "").lower(), (author or "").lower()
    if not them or (them != me and not (them in pool and me in pool)):
        return (f"its author {author or '(unknown)'} is not this operator ({operator or 'unknown'}), and the two are "
                "not both in `[roadmap] pool`: the worker pushes only to its operator's own pull requests and, within "
                "the pool, to one another's")
    return relayout.refusal(status, head)


def pull(ctx, number: int) -> dict:
    data = ctx.gh.api(f"repos/{ctx.cfg.repositories.content}/pulls/{number}") or {}
    if not data.get("head"):
        raise GHError(f"pull request #{number} could not be read")
    return data


def open_tree(ctx, number: int, *, local: bool, pr: dict | None = None) -> tuple[dict, Path, MergedTree]:
    """Pull request #number (`pr`: GitHub's object, read when not given) fetched, and the throwaway
    tree of its merge (not yet entered): GitHub's merge commit when it is the merge of the current head
    and `local` is False, else the head merged into the base branch as fetched now."""
    pr = pr or pull(ctx, number)
    root = content_checkout(ctx.cfg)
    base_ref = str((pr.get("base") or {}).get("ref") or ctx.cfg.project.branch)
    head, merge, base = fetch_pull(root, number, base_ref)
    merge = "" if local else current_merge(root, merge, head)
    tree = MergedTree(root, checker_ref(ctx.cfg), merge=merge, head=head, base=base, work=workdir(ctx.cfg) / "trees",
                      base_name=base_ref)
    return pr, root, tree


def report(ctx, number: int, as_json: bool = False, out=print) -> int:
    """`fingerprints --pr N`: exit 0 when nothing is unclassified and there is no problem, 1 otherwise
    (a conflict with the base included), 2 when the check could not be made."""
    _pr, _root, tree = open_tree(ctx, number, local=False)
    with tree:
        insp = inspect(tree)
    if as_json:
        out(json.dumps({"pr": number, **insp.to_dict()}, indent=1, ensure_ascii=False))
    else:
        for line in report_lines(number, insp):
            out(line)
    if insp.failure or insp.unavailable or insp.blocked or (not insp.check.completed and not insp.conflict):
        return 2
    return 0 if insp.ok else 1


def sweep(ctx, numbers: list[int], as_json: bool = False, out=print) -> int:
    """`fingerprints --prs N,M,...`: one line (or one JSON object) a pull request, from one run of the
    check each; exit 2 when a check could not be made, else 1 when one is not clean, else 0."""
    worst, rows = 0, []
    for number in numbers:
        try:
            _pr, _root, tree = open_tree(ctx, number, local=False)
            with tree:
                check = tree.run()
                row = {"pr": number, "head": tree.head, "base": tree.base, "merge": tree.merge, "own": tree.own,
                       "counts": check.counts, "early": check.early, "problems": len(check.problems),
                       "conflict": tree.conflict, "failure": check.failure or tree.failure,
                       "unavailable": check.unavailable or tree.unavailable, "classified": check.ok}
        except (gitops.GitError, GHError) as exc:
            row = {"pr": number, "failure": str(exc).splitlines()[0][:200], "classified": False}
        rows.append(row)
        failed = row.get("failure") or row.get("unavailable")
        worst = max(worst, 2 if failed else 0 if row["classified"] else 1)
        if as_json:
            continue
        if row.get("conflict"):
            out(f"#{number}: {row['conflict']}")
        elif failed:
            out(f"#{number}: not checked: {failed}")
        else:
            own = ", ".join(row["own"]) or "none"
            out(f"#{number}: {counts_text(check)}; own record file: {own}")
    if as_json:
        out(json.dumps(rows, indent=1, ensure_ascii=False))
    return worst


def record(ctx, number: int, kinds_text: str, *, kinds_name: str = "the kinds file", note: str = "",
           roadmap_entries: str = "", partial: bool = False, write: bool = False, out=print) -> int:
    """`fingerprints --pr N --kinds FILE`: the record of the merge of the head with the base branch as
    fetched now, built from the kinds file (`build`) and printed with its diff. With `write`: refused
    unless the worker may push (`push_refusal`) and no review or gate round of the pull request is under
    way; the record is committed in a worktree at the head that was read (`MESSAGE`), the check is run
    again on the merge of that commit with the base, and only when it reports no problem and nothing
    unclassified (or `partial`) is the commit pushed, with a lease on that head (`gitops.push`). A head
    that moved is "run again", never a force. Exit 0 when the record leaves nothing unclassified and is
    (or would be) written, 1 when it is refused or leaves transitions unclassified, 2 on a kinds file in
    error or a check that could not be made."""
    kinds, errors = read_kinds(kinds_text, kinds_name)
    if errors:
        for line in errors:
            out(line)
        return 2
    cfg, repo = ctx.cfg, ctx.cfg.repositories.content
    pr = pull(ctx, number)
    author = str((pr.get("user") or {}).get("login") or "")
    if write:
        status = relayout.statuses(ctx.gh, repo, [number]).get(number)
        why = push_refusal(cfg, ctx.operator, author, status, str((pr.get("head") or {}).get("sha") or ""))
        if why:
            out(f"#{number}: refused: {why}")
            return 1
        rounds = [*ctx.board.kind_jobs("prreview", "open"), *ctx.board.kind_jobs("gate", "open")]
        busy = relayout.rounds_under_way(rounds, number)
        if busy:
            out(f"#{number}: skipped: " + "; ".join(busy) + " (run again once it is over)")
            return 1
    _pr, root, tree = open_tree(ctx, number, local=True, pr=pr)
    with tree:
        insp = inspect(tree)
        if not insp.completed:
            for line in report_lines(number, insp):
                out(line)
            return 1 if insp.conflict else 2
        errors = kinds_errors(kinds, insp.transitions, kinds_name)
        if errors:
            for line in errors:
                out(line)
            return 2
        rec = build(tree, insp, kinds, note=note, roadmap_entries=roadmap_entries, partial=partial)
    for line in record_lines(number, rec):
        out(line)
    if rec.refused:
        return 1
    done = 0 if not rec.remaining else 1
    if not write or not rec.path:
        return done
    if insp.head != str((pr.get("head") or {}).get("sha") or ""):
        out(f"#{number}: not pushed: the pull request moved from {str(pr['head'].get('sha'))[:7]} to {insp.head[:7]} "
            "while it was read; run the command again")
        return 1
    return push_record(ctx, number, pr, root, insp, rec, partial, out) or done


def push_record(ctx, number: int, pr: dict, root: Path, insp: Inspection, rec: Record, partial: bool, out) -> int:
    """The record committed on the head in a worktree of the command's checkout, checked again on its
    merge with the base, and pushed with a lease on the head (`record`); 0 when pushed, 1 otherwise."""
    branch = str(pr["head"].get("ref") or "")
    head_repo = str(((pr["head"].get("repo") or {}).get("full_name")) or "")
    if not branch or not head_repo:
        out(f"#{number}: not pushed: its branch cannot be named (a deleted fork?)")
        return 1
    wt = workdir(ctx.cfg) / "worktrees" / str(number)
    gitops.git(root, "worktree", "remove", "--force", str(wt), check=False)
    shutil.rmtree(wt, ignore_errors=True)
    gitops.git(root, "worktree", "prune", check=False)
    wt.parent.mkdir(parents=True, exist_ok=True)
    gitops.git(root, "worktree", "add", "-q", "--detach", str(wt), insp.head)
    try:
        if rec.remove:
            gitops.git(wt, "rm", "-q", "--", rec.path)
        else:
            (wt / rec.path).parent.mkdir(parents=True, exist_ok=True)
            (wt / rec.path).write_text(rec.text, encoding="utf-8")
            gitops.git(wt, "add", "--", rec.path)
        gitops.git(wt, *gitops.identity(ctx.operator or "tauceti-roadmap-worker"), "commit", "-q", "-m", MESSAGE)
        new = gitops.git(wt, "rev-parse", "HEAD").strip()
        with MergedTree(root, checker_ref(ctx.cfg), head=new, base=insp.base, work=workdir(ctx.cfg) / "trees",
                        base_name=str((pr.get("base") or {}).get("ref") or "")) as again:
            check = again.run()
        unclassified = check.counts.get("unclassified", 0)
        if not check.completed or check.early or check.problems or (unclassified and not partial):
            why = (again.conflict or check.failure or check.unavailable or "; ".join(check.problems[:3])
                   or f"{unclassified} transitions stay unclassified")
            out(f"#{number}: not pushed: the check of {new[:7]} merged with the base does not pass: {why}")
            return 1
        try:
            gitops.push(wt, head_repo, branch, expected=insp.head)
        except gitops.BranchMoved as exc:
            out(f"#{number}: not pushed: {exc}; run the command again")
            return 1
        except gitops.PushError as exc:
            out(f"#{number}: not pushed: {str(exc).splitlines()[0][:200]}")
            return 1
        out(f"#{number}: pushed {new[:7]} on {head_repo}:{branch} ({rec.path}"
            + (", removed" if rec.remove else "") + f"); the check of its merge says: {counts_text(check)}")
        return 0
    finally:
        gitops.git(root, "worktree", "remove", "--force", str(wt), check=False)
