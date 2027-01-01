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
base has is never edited or removed. An own record, or the records folder, that is a link or anything
but a regular file or a folder, or an own record whose name the check would not take, is refused
(`MergedTree.refused`): nothing is read or written through it, whichever entry point runs.

A kind is carried from the own record only on positive evidence from the check's output for this run
(`own_entries`), and nothing is carried or written when that output was not read in full
(`Inspection.incomplete`) or the states read from the record disagree with the check's counts.

Form of the entries. `[[section]]` entries by default: a `[[section]]` entry is bound to its own
section's transition alone. A `[[roadmap]]` entry classifies the transitions of one roadmap that no
`[[section]]` entry names, by a digest of exactly that set, so it stops matching as soon as main
moves in that roadmap or the pull request alters one more of its sections, and the check then fails
on it. It is written only when the caller asks for it for that roadmap and every transition of the
roadmap left to it has one kind.
"""

from __future__ import annotations

import difflib
import fcntl
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import tomllib
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from pathlib import Path, PurePosixPath

from . import gitops, relayout, sections
from .gh import GHError

SCRIPT = ".github/scripts/check_fingerprint_changes.py"
RECORDS = "goals/fingerprint-changes"
FOLDER_README = f"{RECORDS}/README.md"          # the folder's README: no record
KINDS = ("editorial", "strengthened")
PLACEHOLDER = "editorial or strengthened"       # the kind of the entries the check suggests, which it refuses
UNCLASSIFIED = "unclassified"
BOTH = "both kinds"                 # a record that gives one transition two kinds (the check reads it unclassified)
CLASSIFIED = "classified"           # the check reads a kind, which this reader cannot tell
TIMEOUT = 300           # seconds a run; the check takes about 15 s on the full tree
LISTING_RUNS = 40       # runs `listing` makes at most (the check lists ten transitions a roadmap a run)
LISTING_NAME = "fprecords-listing.toml"         # the scratch record `listing` writes in the throwaway tree
MESSAGE = "Record the fingerprint changes"
TRACEBACK = "Traceback (most recent call last)"
FILE_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*\.toml")     # a record file's name, as the check reads one
REGULAR = ("100644", "100755")                                  # the modes of a regular file in a git tree
TREES_AGE = 24 * 3600   # seconds after which a throwaway tree an earlier run left in `trees/` is removed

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
WRONG_COUNT = re.compile(r"^(?P<file>\S+): the \[\[roadmap\]\] entry for (?P<roadmap>\S+) says sections = ")
SUMMARY = re.compile(r"^check_fingerprint_changes: (?P<sections>\d+) sections? of (?P<roadmaps>\d+) roadmaps? change "
                     r"fingerprint against (?P<base>\S+): (?P<editorial>\d+) editorial, (?P<strengthened>\d+) "
                     r"strengthened, (?P<unclassified>\d+) unclassified; (?P<problems>\d+) problems? with the record "
                     r"files(?:; (?P<moved>\d+) items? that a goal moves to another line of (?:its|their) key)?\.$")
EARLY_SUMMARY = re.compile(r"^check_fingerprint_changes: (?P<sections>\d+) sections change fingerprint against "
                           r"(?P<base>\S+); none is read as classified until the record files are fixed\.$")
SUGGESTED = re.compile(r"^To record them, write a new file, such as (?P<path>\S+\.toml), with these entries, and "
                       r"replace each kind with \"editorial\" if what must be proved is unchanged, or \"strengthened\" "
                       r"if the section now requires more or lost a result it rested on:$")
ALTERNATIVE = re.compile(r"^or, (?:for these \d+ sections of \S+ at once|as an entry for \S+):$")
COVERS = ("A [[roadmap]] entry covers exactly the sections it was computed for: after adding [[section]] entries "
          "for some of them, run this again for the rest's.")
# The forms the content repository gives what the check prints of a tree: a roadmap's README under the roadmap
# folders, a roadmap id (`roadmap_ids.py`), a key in the slug alphabet (`gen_umbrella.make_slug`), a fingerprint
# and a digest in hex. An output that prints another form came from a tree that can forge the check's lines.
README_FORM = re.compile(r"(?:TauCetiRoadmap|Completed)(?:/[A-Za-z0-9][A-Za-z0-9._-]*)+/README\.md")
ROADMAP_FORM = re.compile(r"[A-Za-z][A-Za-z0-9]*")
KEY_FORM = re.compile(r"[A-Za-z][A-Za-z0-9]*\.[A-Za-z0-9_.-]+")
FP_FORM = re.compile(r"[0-9a-f]{12}")
DIGEST_FORM = re.compile(r"[0-9a-f]{64}")
WATCHED = ("TauCetiRoadmap", "Completed", "goals")      # the folders whose paths the check prints or reads
ELAPSED = re.compile(r"^\(\d+ s\)$")
OWN_ERROR = re.compile(r"^error: (?P<text>.+)$")     # the check's own error on its error output (a goal that fails)
SUMMARY_ANY = re.compile(r"^check_fingerprint_changes: ", re.M)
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
    state: str = UNCLASSIFIED           # the kind the worker carries from the record (confirmed by the check), or none
    said: str = ""                      # what the pull request's record says of it: a kind, BOTH (two kinds), ''
    #                                     nothing
    read: str = ""                      # what the check reads of that record as it stands: a kind, UNCLASSIFIED,
    #                                     CLASSIFIED (some kind, not told), '' not known
    tail: str = ""                      # what its line held after its reason that is no remark the check makes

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
    error: str = ""                     # the check's own error, on a tree it cannot read (a goal that fails)
    forged: str = ""                    # what it printed of a form the content repository does not give: a name of
    #                                     the tree shapes its lines, which are not read (`forms_problem`)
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
    mismatches: list[str] = field(default_factory=list)        # counts of the summary its lines do not bear out
    stderr: str = ""
    returncode: int = 0

    @property
    def completed(self) -> bool:
        return self.ran and not self.failure and not self.error and not self.forged

    @property
    def incomplete(self) -> list[str]:
        """Why this run's output is not read in full: lines this reader does not know, counts that do not
        cross-check. Such a run lets nothing be carried from a `[[roadmap]]` entry, and nothing be pushed."""
        return ([f"the check printed lines this reader does not know: {' | '.join(self.unparsed[:3])}"]
                if self.unparsed else []) + self.mismatches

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
    own = next((m["text"] for x in errors.splitlines() if (m := OWN_ERROR.match(x.strip()))), "")
    if returncode == 1 and own and not SUMMARY_ANY.search(output):
        return FingerprintCheck(ran=True, returncode=returncode, error=own[:300])
    check = FingerprintCheck(ran=True, returncode=returncode, stderr=errors.strip())
    blocks: list[list[str]] = []
    block: list[str] | None = None
    summary = False
    for raw in output.split("\n"):              # (a line ends at a line feed alone: a name may hold another break)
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
        elif m := SUMMARY.match(line):           # (the last summary decides: the check prints its own last)
            summary, check.early = True, False
            check.counts = {k: int(m[k] or 0) for k in COUNTS}
        elif m := EARLY_SUMMARY.match(line):
            summary = check.early = True
            check.counts = {"sections": int(m["sections"])}
        elif m := SUGGESTED.match(line):
            check.suggested = m["path"]
        elif not (ALTERNATIVE.match(line) or line == COVERS or ELAPSED.match(line)):
            check.unparsed.append(line)
    if block is not None:
        blocks.append(block)
    for lines in blocks:
        read_entry(check, lines)
    if not summary:
        return failed(f"exited {returncode} without its summary line")
    if odd := forms_problem(check):
        return FingerprintCheck(ran=True, returncode=returncode,
                                forged=f"printed {odd}, of a form the content repository does not give it")
    found = check.early or check.problems or any(check.counts.get(k) for k in ("unclassified", "problems", "moved"))
    if bool(found) != (returncode == 1):
        return failed(f"exited {returncode}, which its summary contradicts")
    if not check.early and len(check.problems) != check.counts["problems"] + check.counts["moved"]:
        check.mismatches.append(f"the check printed {len(check.problems)} ERROR lines and counts "
                                f"{check.counts['problems']} problems and {check.counts['moved']} moved items")
    return check


def transition_of(m: re.Match) -> Transition:
    """An `UNCLASSIFIED:` line's transition: its remark and the README's other lines of its key are
    read off the end of the line (a title may hold any character, the line numbers come last)."""
    rest, shared = m["rest"], ()
    if s := SHARED.search(rest):
        shared, rest = tuple(int(x) for x in s["lines"].split(", ")), rest[:s.start()]
    remark = r["titles"] if (r := REASSIGNED.match(rest)) else ""
    return Transition(m["key"], m["from"], m["to"], file=m["file"], line=int(m["line"]), reason=m["reason"],
                      remark=remark.strip(), shared=shared, tail="" if r or not rest.strip() else rest)


def forms_problem(check: FingerprintCheck) -> str:
    """What of a run's lines is not of a form the content repository gives it ('' when all are): each
    transition's README, key, fingerprints and remark, each roadmap id, the entries it suggests, which must
    be exactly the transitions it lists of a roadmap with ten or fewer, and each roadmap's count."""
    by_roadmap: dict[str, set] = {}
    for t in check.transitions:
        if not (README_FORM.fullmatch(t.file) and KEY_FORM.fullmatch(t.key) and FP_FORM.fullmatch(t.from_fp)
                and FP_FORM.fullmatch(t.to_fp) and not t.tail):
            return f"a transition {shown(t.file + ' ' + t.key)}"
        by_roadmap.setdefault(t.roadmap, set()).add(t.transition)
    for roadmap in (*check.hidden, *check.roadmaps):
        if not ROADMAP_FORM.fullmatch(roadmap):
            return f"a roadmap id {shown(roadmap)}"
    for key, a, b in check.entries:
        if not (KEY_FORM.fullmatch(key) and FP_FORM.fullmatch(a) and FP_FORM.fullmatch(b)):
            return f"an entry {shown(key)}"
    for roadmap, (digest, count) in check.roadmaps.items():
        listed = len(by_roadmap.get(roadmap, ())) + check.hidden.get(roadmap, 0)
        if not DIGEST_FORM.fullmatch(digest) or listed != count:
            return f"the entry of roadmap {shown(roadmap)}"
    if not check.early and set(check.roadmaps) != set(by_roadmap) | set(check.hidden):
        return "suggestions for other roadmaps than it lists"
    for roadmap, listed in by_roadmap.items():
        printed = {e for e in check.entries if e[0].split(".", 1)[0] == roadmap}
        wanted = listed if len(listed) <= 10 and roadmap not in check.hidden else set()
        if printed != wanted:
            return f"suggested entries of {shown(roadmap)} that are not the transitions it lists"
    if {e[0].split(".", 1)[0] for e in check.entries} - set(by_roadmap):
        return "suggested entries of a roadmap it lists nothing of"
    return ""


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


# --- paths inside a tree that holds a pull request's files -----------------------------------------
#
# A pull request chooses every name and every kind of entry in its tree: a record file may be a link to a
# file elsewhere, the records folder a link to a directory elsewhere, a name may hold a glob, a leading dash,
# a quote, a tab or a newline. So every path this module writes, removes, reads or stages in such a tree is
# shown first to lie inside it with no link among its components (`inside`) and is opened without following
# a link; git is given such a path after `--` as a literal pathspec, and git's listings of them are read with
# `-z`, split on NUL, never unquoted.

class UnsafePath(Exception):
    """A path in a tree of a pull request's files that cannot be written, removed or read there without
    following a link, or that names something other than a regular file."""


def inside(tree: Path, relative: str) -> Path:
    """`tree / relative`, shown to lie inside `tree` with no link among its components: `relative` is
    relative and written as git writes a path (no `.`, `..`, empty or trailing component); each of its
    components below `tree` that exists is a directory (a regular file for the last), never a symbolic link.
    What lies below a component that does not exist does not exist yet. UnsafePath otherwise."""
    parts = PurePosixPath(relative).parts
    if (not parts or PurePosixPath(relative).is_absolute() or ".." in parts
            or PurePosixPath(relative).as_posix() != relative):
        raise UnsafePath(f"{shown(relative)} is not a path inside the tree")
    path = Path(tree)
    for n, part in enumerate(parts, 1):
        path = path / part
        try:
            mode = os.lstat(path).st_mode
        except FileNotFoundError:
            return Path(tree, *parts)
        where = "/".join(parts[:n])
        if stat.S_ISLNK(mode):
            raise UnsafePath(f"{shown(where)} is a symbolic link")
        if n < len(parts) and not stat.S_ISDIR(mode):
            raise UnsafePath(f"{shown(where)} is not a directory")
        if n == len(parts) and not stat.S_ISREG(mode):
            raise UnsafePath(f"{shown(where)} is not a regular file")
    return path


def read_inside(tree: Path, relative: str, limit: int | None = None) -> bytes | None:
    """The bytes of the regular file `relative` of `tree`; None when it, or a component above it, does not
    exist. Nothing is checked before it is opened: each component below `tree` is opened in turn, relative
    to the one above it (`dir_fd`), without following a link (`O_NOFOLLOW`; a directory with `O_DIRECTORY`,
    the file with `O_NONBLOCK`, so that a FIFO never blocks), and the file read is the one `fstat` found a
    regular file. A link put in place of a component at any moment is never followed. UnsafePath, in the
    words of `inside`: a path not written as git writes one, a component that is a symbolic link or, short
    of the last, not a directory, a last one that is not a regular file; with `limit`, a file of more than
    `limit` bytes (`is larger than ...`), of which no more than `limit` + 1 bytes are read."""
    parts = PurePosixPath(relative).parts
    if (not parts or PurePosixPath(relative).is_absolute() or ".." in parts
            or PurePosixPath(relative).as_posix() != relative):
        raise UnsafePath(f"{shown(relative)} is not a path inside the tree")
    try:
        fd = os.open(tree, os.O_RDONLY | os.O_DIRECTORY)
    except FileNotFoundError:
        return None
    try:
        for n, part in enumerate(parts, 1):
            last = n == len(parts)
            try:
                inner = os.open(part, os.O_RDONLY | os.O_NOFOLLOW | (os.O_NONBLOCK if last else os.O_DIRECTORY),
                                dir_fd=fd)
            except FileNotFoundError:
                return None
            except OSError as exc:
                raise _refusal(fd, part, "/".join(parts[:n]), last) or exc
            os.close(fd)
            fd = inner
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise UnsafePath(f"{shown(relative)} is not a regular file")
        chunks, size = [], 0
        while chunk := os.read(fd, 1 << 20 if limit is None else min(1 << 20, limit + 1 - size)):
            chunks.append(chunk)
            size += len(chunk)
            if limit is not None and size > limit:
                raise UnsafePath(f"{shown(relative)} is larger than {limit:,} bytes")
        return b"".join(chunks)
    finally:
        os.close(fd)


def _refusal(fd: int, part: str, where: str, last: bool) -> UnsafePath | None:
    """Why the component `part` (the path `where`) of the directory open as `fd` could not be opened, in the
    words of `inside`, from what it is (`lstat`, never followed); None when it is none of those (a file the
    worker may not read: the error stands)."""
    try:
        mode = os.stat(part, dir_fd=fd, follow_symlinks=False).st_mode
    except OSError:
        return None
    if stat.S_ISLNK(mode):
        return UnsafePath(f"{shown(where)} is a symbolic link")
    if not last and not stat.S_ISDIR(mode):
        return UnsafePath(f"{shown(where)} is not a directory")
    if last and not stat.S_ISREG(mode):
        return UnsafePath(f"{shown(where)} is not a regular file")
    return None


def write_inside(tree: Path, relative: str, data: bytes | None) -> None:
    """Write `data` to the regular file `relative` of `tree`, or remove it (None), each component shown to
    lie inside the tree (`inside`); a missing folder is made, the file opened without following a link."""
    path = inside(tree, relative)
    if data is None:
        path.unlink(missing_ok=True)
        return
    at = Path(tree)
    for part in PurePosixPath(relative).parts[:-1]:
        at = at / part
        if not at.exists():
            at.mkdir()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
    with os.fdopen(fd, "wb") as handle:
        handle.write(data)


def _must_raw(root: Path, *args: str) -> str:
    """git's output as it printed it, byte for byte (`sections._must` strips it; read as bytes, so that a
    carriage return stays one), bytes that are not UTF-8 kept as the file system's own escapes; GitFailed
    when git fails."""
    out = subprocess.run(["git", "-C", str(root), *args], capture_output=True, timeout=120)
    if out.returncode:
        raise sections.GitFailed(out.stderr.decode("utf-8", "replace").strip()[:200]
                                 or f"git {args[0]} exited {out.returncode}")
    return out.stdout.decode("utf-8", "surrogateescape")


def tree_entries(root: Path, rev: str, *paths: str, recursive: bool = False) -> dict[str, str]:
    """Path -> git mode of the entries of commit `rev` of `root` at `paths` (with `recursive`, every file
    below them), read with `-z`: a name is taken as git stores it, whatever it holds."""
    args = ["ls-tree", "-z", *(["-r"] if recursive else []), rev, "--", *paths]
    out = {}
    for item in _must_raw(root, *args).split("\0"):
        meta, tab, path = item.partition("\t")
        if tab:
            out[path] = meta.split(" ", 1)[0]
    return out


def mode_name(mode: str) -> str:
    return {"120000": "a symbolic link", "160000": "a submodule", "040000": "a folder"}.get(mode,
                                                                                         f"an entry of mode {mode}")


# --- the merge, in a throwaway tree with the trusted scripts --------------------------------------

def _rev(root: Path, rev: str) -> str:
    return sections._must(root, "rev-parse", "--verify", "-q", f"{rev}^{{commit}}")


def record_files(root: Path, rev: str) -> set[str]:
    """The paths under `RECORDS` at commit `rev` of `root`, the folder's README included (`tree_entries`)."""
    return set(tree_entries(root, rev, f"{RECORDS}/", recursive=True))


# --- the pull request's own record among the files it changes ------------------------------------------
#
# The worker's checks of what a pull request changes outside its roadmap folders (the push gate, the
# reviewer's listing, carried acceptance, a repair carried onto a moved head) take the pull request's own
# record file as no such change. They ask these. A name of the pull request's tree is data: only a regular
# file under a name the check takes is a record here, and git's listings are read with `-z`.

class ListingFailed(RuntimeError):
    """git could not list what the record files are: none is taken for the pull request's own."""


def record_path(path: str) -> bool:
    """Whether `path` is at a record file's place under a name the content repository's check takes: a
    `NAME.toml` directly under `RECORDS`, NAME of letters, digits, `.`, `_` and `-` (`FILE_NAME`, the
    check's own rule). The folder's README, a file in a subfolder, a name the check refuses and every
    other path are not: they stay changes outside the roadmaps, which the gate and the reviewer see."""
    folder, _sep, name = path.rpartition("/")
    return folder == RECORDS and bool(FILE_NAME.fullmatch(name))


def is_record_path(path: str, base) -> bool:
    """Whether `path` is the pull request's own record file: at a record's place (`record_path`) and
    not among `base`, the paths under `RECORDS` that the base has (`record_files` of the branch the pull
    request merges into, and of its merge base with it). A record file the base has is never the pull
    request's own, whatever the change does to it: an edit or a removal of one is a change outside the
    roadmaps, which the content repository's check fails and a reviewer must see. A caller asks it of
    a path the change adds, edits or removes (`own_records_in`), never of one a rename or a copy names."""
    return record_path(path) and path not in base


def own_records_in(listing: str, base) -> set[str]:
    """The pull request's own record files (`is_record_path`, `base` as there) among the entries of
    `listing`, what `git diff --raw -z` or `git log --format= --raw -z` prints for commits of the pull
    request: `:<old mode> <new mode> <old id> <new id> <status>`, NUL, the path (two paths for a rename
    or a copy), NUL. A path counts only when git lists it as a regular file (mode 100644 or 100755: the
    new mode for an addition or an edit, the old one for a removal; a link, a submodule or a type change
    never), added, edited or removed; a path a rename or a copy names, on either side, never: a listing
    of names gives a renamed file under its new name alone, so a record file the base has, moved to
    another name, would leave unseen."""
    out, items, at = set(), listing.split("\0"), 0
    while at < len(items):
        meta, at = items[at].lstrip("\n"), at + 1
        fields = meta[1:].split() if meta.startswith(":") else []
        if len(fields) < 5:
            continue
        old, new, status = fields[0], fields[1], fields[4][:1]
        width = 2 if status in ("R", "C") else 1
        paths, at = items[at:at + width], at + width
        mode = old if status == "D" else new
        if width == 1 and len(paths) == 1 and status in ("A", "M", "D") and mode in REGULAR \
                and is_record_path(paths[0], base):
            out.add(paths[0])
    return out


def own_records(cwd: Path, bases, *listing: str) -> set[str]:
    """`own_records_in` of what `git <listing>` prints in `cwd` (a listing with `--raw -z`), against the
    record files git lists at each of `bases` (`record_files`). ListingFailed when git fails: a listing of
    the base that failed must not read as an empty one, and the caller then takes no file for the pull
    request's own record."""
    try:
        base: set[str] = set()
        for rev in bases:
            base |= record_files(Path(cwd), rev)
        return own_records_in(_must_raw(Path(cwd), *listing), base)
    except (sections.GitFailed, OSError, subprocess.SubprocessError) as exc:
        raise ListingFailed(str(exc)[:200]) from exc


def shown(text: str, limit: int = 120) -> str:
    """`text`, a string of a pull request's tree (a name, a path, git's words about one), as the worker's own
    words may quote it: in quotes, ASCII on one line (every other character, a line break, a backtick and
    a byte that is not UTF-8 escaped), at most `limit` characters."""
    quoted = ascii(str(text)).replace("`", "\\x60")
    return quoted if len(quoted) <= limit + 2 else quoted[:limit + 1] + "..." + quoted[0]


def printable(text: str) -> str:
    """`text` as the command prints it on a terminal: each character that is not printable (a control
    character, an escape sequence's start, a byte that is not UTF-8), line feeds apart, as its Python escape.
    The check's lines quote the pull request's tree (a record's key names, a title), and a terminal would
    act on what they hold."""
    return "".join(c if c.isprintable() or c == "\n" else ascii(c)[1:-1] for c in text)


def terminal(out):
    """`out`, given every line through `printable`."""
    return lambda line: out(printable(line))


def own_name(path: str) -> str:
    """An own record's path as the command prints it: as it is when the check takes it for a record's
    name (`record_path`), else quoted (`shown`)."""
    return path if record_path(path) else shown(path)


def unlink_leaving(tree: Path) -> list[str]:
    """The symbolic links of the checked-out `tree` (its index's entries of mode 120000, read with `-z`)
    whose target lies outside it, or nowhere, removed without being followed; their paths. The check
    reads the tree's files where they stand: through such a link it would read, and print parts of, a
    file of the host that runs it."""
    top, out = os.path.realpath(tree), []
    for item in _must_raw(tree, "ls-files", "-s", "-z").split("\0"):
        meta, tab, path = item.partition("\t")
        if not tab or not meta.startswith("120000 "):
            continue
        place = Path(tree, path)
        target = os.path.realpath(place)
        if (target != top and not target.startswith(top + os.sep)) or not os.path.exists(place):
            if place.is_symlink():
                place.unlink()
                out.append(path)
    return out


class MergedTree:
    """A throwaway shared clone of the content repository `root` holding the merge of a pull request:
    GitHub's merge commit `merge` (its first parent the base, its second the head), or `head` merged
    into `base` there (a merge that is not committed). Its scripts directory is the trusted ref
    `checker`'s (`sections.replace_scripts`), and its links that leave it are removed (`unlink_leaving`).
    A context manager: on entry `failure`, `conflict`, `unavailable` or `refused` says why there is
    nothing to check, else `ready`; on exit the clone is gone. `work`: the directory the clone, and the
    check's own temporary copy of the base, go in (default: the system's temporary directory).

    `refused`: the records folder, or a record file of the pull request's own, is not a plain folder or
    a regular file, at the head or in the merge (a link, a submodule): nothing of it is read or written,
    since a write there could land outside the tree, and what it should be is a person's decision. Also
    refused: a merge with a path under the folders the check reads (`WATCHED`) that holds a character that
    is not printable, since the check prints such paths in lines a line break in one could forge."""

    def __init__(self, root: Path, checker: str, *, merge: str = "", head: str = "", base: str = "",
                 work: Path | None = None, base_name: str = "main"):
        self.root, self.checker, self.base_name = Path(root), checker, base_name
        self.merge, self.head, self.base = merge, head, base
        self.work = Path(work) if work else None
        self.failure = self.conflict = self.unavailable = self.refused = ""
        self.tree: Path | None = None
        self.own: list[str] = []                    # the pull request's own record files
        self.main_records: set[str] = set()         # the record files the base has
        self.unlinked: list[str] = []               # links of the merge that left it, removed
        self.deadline: float | None = None          # (`time.monotonic`) no run of the check goes past it
        self._tmp: tempfile.TemporaryDirectory | None = None

    @property
    def ready(self) -> bool:
        return self.tree is not None and not (self.failure or self.conflict or self.unavailable or self.refused)

    def __enter__(self) -> MergedTree:
        errors = (sections.GitFailed, OSError, subprocess.SubprocessError, UnsafePath)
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
            self.unlinked = unlink_leaving(tree)
            sections.replace_scripts(tree, trusted)
            self.main_records = record_files(self.root, self.base)
            at_head = tree_entries(self.root, self.head, f"{RECORDS}/", recursive=True)
            self.own = sorted(p for p in at_head if p not in self.main_records and p != FOLDER_README)
            self.refused = self.refusal(tree, at_head)
        except errors as exc:
            self.failure = f"no copy of the merge to check: {exc}"
            return self
        self.tree = tree
        return self

    def refusal(self, tree: Path, at_head: dict[str, str]) -> str:
        """Why the records folder or an own record file is not read or written (`refused`), or ''."""
        def said(path: str, what: str, wanted: str) -> str:
            return (f"{shown(path)} is {what} in the pull request's tree, not {wanted}: nothing is read or written "
                    "through it, and what it should be is a person's decision")
        for path in _must_raw(tree, "ls-files", "-z", "--", *WATCHED).split("\0"):
            if path and not path.isprintable():
                return (f"{shown(path)} holds a character that is not printable (a line break, a control character "
                        "or a byte that is not UTF-8): the check prints such a path in its lines, which a name of "
                        "that kind could forge, so nothing is checked, and a person renames it")
        folders = tree_entries(self.root, self.head, "goals", RECORDS)
        for path in ("goals", RECORDS):
            if path in folders and folders[path] != "040000":
                return said(path, mode_name(folders[path]), "a folder")
        for path in self.own:
            if at_head[path] not in REGULAR:
                return said(path, mode_name(at_head[path]), "a record file")
            folder, _sep, name = path.rpartition("/")
            if folder != RECORDS or not FILE_NAME.fullmatch(name):
                return (f"{shown(path)} is not a name the check takes for a record file ({RECORDS}/NAME.toml, NAME of "
                        "letters, digits, `.`, `_` and `-`): nothing is read or written under it, and a person "
                        "renames it")
        for path in ("goals", RECORDS):
            try:
                mode = os.lstat(tree / path).st_mode
            except FileNotFoundError:
                break
            if not stat.S_ISDIR(mode):
                return said(path, "a link or a file in the merge", "a folder")
        for path in self.own:
            try:
                inside(tree, path)
            except UnsafePath as exc:
                return said(path, f"unsafe in the merge ({exc})", "a record file")
        return ""

    def __exit__(self, *exc) -> None:
        if self._tmp is not None:
            self._tmp.cleanup()

    def run(self, files: dict[str, str | None] | None = None, timeout: int | None = None) -> FingerprintCheck:
        """The check of the merge against the base, with `files` (record paths -> text; None: removed)
        in place of what the merge holds at those paths, for this run only; each written, removed and
        restored inside the tree (`write_inside`). A path that is not a record's place, or that is not
        safe to write, makes the run a failure: nothing is written."""
        if not self.ready:          # (a conflict, a refusal are the tree's to say: nothing ran)
            return FingerprintCheck(ran=bool(self.failure), failure=self.failure, unavailable=self.unavailable)
        if self.deadline is not None:
            left = self.deadline - time.monotonic()
            if left < 1:
                return FingerprintCheck(ran=True, base=self.base, failure="the time given to the check ran out")
            timeout = int(min(timeout or TIMEOUT, left))
        saved: dict[str, bytes | None] = {}
        try:
            for path, text in (files or {}).items():
                if not path.startswith(f"{RECORDS}/") or path == FOLDER_README:
                    raise UnsafePath(f"{shown(path)} is not a record's place")
                saved[path] = read_inside(self.tree, path)
                write_inside(self.tree, path, None if text is None else text.encode("utf-8"))
            return run(self.tree, self.base, timeout, tmpdir=self.work)
        except (UnsafePath, OSError) as exc:
            return FingerprintCheck(ran=True, base=self.base, failure=f"a record could not be set in place: {exc}")
        finally:
            for path, data in saved.items():
                try:
                    write_inside(self.tree, path, data)
                except (UnsafePath, OSError):
                    pass

    def text(self, path: str) -> str:
        """The text of the file `path` of the merge (`read_inside`); '' when it is none or not safe to read."""
        try:
            data = read_inside(self.tree, path) if self.ready else None
        except (UnsafePath, OSError):
            data = None
        return data.decode("utf-8", errors="replace") if data is not None else ""


# --- what the merge needs recorded ----------------------------------------------------------------

@dataclass
class Inspection:
    """A pull request's merge, read: what the check says of it as it is (`check`, what CI reads), and
    every transition a record file of main does not classify (`transitions`), each with its state."""
    head: str = ""
    base: str = ""
    merge: str = ""                     # GitHub's merge commit; '' for a merge made in the throwaway tree
    failure: str = ""                   # the check, or this reader, could not do its part (exit 2)
    conflict: str = ""
    unavailable: str = ""
    blocked: str = ""                   # a problem of the pull request keeps the transitions from being listed
    check: FingerprintCheck = field(default_factory=FingerprintCheck)
    transitions: list[Transition] = field(default_factory=list)
    by_main: int = 0                    # transitions a record file of main classifies (counted, not listed)
    main_kinds: tuple[int, int] = (0, 0)    # ... of them editorial, strengthened
    own: list[str] = field(default_factory=list)
    own_text: str = ""                  # the one own record file's text
    own_record: dict = field(default_factory=dict)
    own_problem: str = ""               # why that file could not be read
    own_mismatch: str = ""              # why the states read from it do not agree with the check: none is carried
    main_records: set[str] = field(default_factory=set)
    suggested: str = ""
    fp_rule: int = 0
    # roadmap -> (digest, sections) the check printed with only the own record's [[section]] entries in place:
    # the evidence a [[roadmap]] entry of it matches (`own_entries`)
    probed: dict[str, tuple[str, int]] = field(default_factory=dict)
    # roadmap -> (digest, sections) the check printed with the own record files set aside: each roadmap's whole set
    whole: dict[str, tuple[str, int]] = field(default_factory=dict)
    incomplete: list[str] = field(default_factory=list)    # why the check's output was not read in full
    record_problems: list[str] = field(default_factory=list)   # the record's problems as it stands, stale ones aside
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
                "incomplete": self.incomplete, "own_mismatch": self.own_mismatch,
                "unparsed": self.check.unparsed, "classified": self.ok,
                "transitions": [t.to_dict() for t in self.transitions]}


class TreeProblem(Exception):
    """A run of the listing (`listing`) whose output the pull request's tree keeps from being read: lines a name
    of the tree shapes (`FingerprintCheck.forged`), or the check's own error on the tree. The pull request's to
    mend, as in the first runs (`Inspection.blocked`), never a failure of the check."""


def listing(tree: MergedTree, files: dict[str, str | None], first: FingerprintCheck
            ) -> tuple[dict[tuple, Transition], str, list[str]]:
    """Every transition `first` (a run with `files` in place of what the merge holds there: the pull
    request's own record set aside, or a candidate record) leaves unclassified, by (key, from_fp, to_fp);
    '' or why they could not all be listed; why a run's output was not read in full. The check lists ten
    a roadmap: while it hides some, it runs again with those listed so far classified by a scratch record
    of the throwaway tree (`LISTING_NAME`, written inside the tree as every record is, `MergedTree.run`),
    which lists the next ten. Nothing that scratch record says is read as a classification. The
    transitions listed must number what the check counts, in all and roadmap by roadmap. TreeProblem when a
    later run's output is the tree's to mend."""
    found = {t.transition: t for t in first.transitions}
    hidden, runs, partial = dict(first.hidden), 1, []
    name = next(f"{RECORDS}/{n}{LISTING_NAME}" for n in ("", *range(2, 100))
                if f"{RECORDS}/{n}{LISTING_NAME}" not in {*tree.main_records, *files})
    rule = first.fp_rule
    while hidden:
        if runs >= LISTING_RUNS or not rule:
            return found, f"the check lists ten transitions a roadmap a run, and {runs} runs did not list them all", []
        scratch = [{"key": k, "from_fp": a, "to_fp": b, "fp_rule": rule, "kind": "editorial"} for k, a, b in found]
        more = tree.run({**files, name: render(scratch, [])})
        runs += 1
        if more.forged or more.error:
            raise TreeProblem(forged_text(more) if more.forged
                              else f"the check stops with an error of its own: {shown(more.error, 200)}")
        if not more.completed or more.early or more.problems:
            why = more.failure or more.error or "; ".join(more.problems[:2])
            return found, f"the check failed while it listed the transitions: {why}", []
        partial += more.incomplete
        new = {t.transition: t for t in more.transitions if t.transition not in found}
        if not new:
            return found, "the check stopped listing new transitions while it still hid some", []
        found.update(new)
        hidden = dict(more.hidden)
    if len(found) != first.counts.get("unclassified", 0):
        return found, (f"the check counts {first.counts.get('unclassified', 0)} unclassified transitions and "
                       f"{len(found)} were listed"), []
    for roadmap, (_digest, count) in sorted(first.roadmaps.items()):
        listed = sum(1 for t in found.values() if t.roadmap == roadmap)
        if listed != count:
            return found, f"the check counts {count} transitions of {roadmap} and lists {listed}", []
    return found, "", partial


def record_forms(record: dict) -> str:
    """What string of a record's entries is not of a form the check itself prints ('' when none is): a key,
    fingerprints, a roadmap id or a digest. The check prints such strings of an entry back in its lines, so
    one of another form (a line break in a key) could forge them."""
    for e in record.get("section") or [] if isinstance(record.get("section"), list) else []:
        if isinstance(e, dict):
            for k, form in (("key", KEY_FORM), ("from_fp", FP_FORM), ("to_fp", FP_FORM)):
                if isinstance(e.get(k), str) and not form.fullmatch(e[k]):
                    return f"a [[section]] entry's {k} {shown(e[k])}"
    for e in record.get("roadmap") or [] if isinstance(record.get("roadmap"), list) else []:
        if isinstance(e, dict):
            for k, form in (("roadmap", ROADMAP_FORM), ("digest", DIGEST_FORM)):
                if isinstance(e.get(k), str) and not form.fullmatch(e[k]):
                    return f"a [[roadmap]] entry's {k} {shown(e[k])}"
    return ""


def kind_text(entry: dict) -> str | None:
    """An entry's kind when that is text, else None (a list or a table cannot be a member of a set)."""
    return entry["kind"] if isinstance(entry.get("kind"), str) else None


def record_says(record: dict, transitions: list[Transition], rule: int) -> dict[tuple, str]:
    """What the record's entries say of each transition, as the check groups them: the one kind its
    `[[section]]` entries give it, BOTH for two, else the one kind of its roadmap's `[[roadmap]]` entries
    for one not named by a `[[section]]` entry; nothing ('') otherwise. Whether an entry matches is the
    check's to say (`Transition.read`); this is the record's own words."""
    named: dict[tuple, set] = {}
    for e in record.get("section") or [] if isinstance(record.get("section"), list) else []:
        if isinstance(e, dict) and _text(e.get("key"), e.get("from_fp"), e.get("to_fp")) \
                and (not rule or e.get("fp_rule") == rule):
            named.setdefault((e["key"], e["from_fp"], e["to_fp"]), set()).add(kind_text(e))
    bulk: dict[str, set] = {}
    for e in record.get("roadmap") or [] if isinstance(record.get("roadmap"), list) else []:
        if isinstance(e, dict) and _text(e.get("roadmap")):
            bulk.setdefault(e["roadmap"], set()).add(kind_text(e))
    out = {}
    for t in transitions:
        kinds = named.get(t.transition) if t.transition in named else bulk.get(t.roadmap, set())
        kinds = {k for k in kinds if isinstance(k, str)}
        out[t.transition] = (BOTH if len(kinds) > 1 else next(iter(kinds)) if kinds and kinds <= set(KINDS)
                             else "")
    return out


def record_note(record: dict, t: Transition) -> str:
    """The `note` of the entry of `record` that speaks of `t` (`record_says`): of its one `[[section]]`
    entry, else of its roadmap's one `[[roadmap]]` entry when no `[[section]]` entry names it; '' for none,
    for several, or for a note that is not text."""
    sections_ = [e for e in record.get("section") or [] if isinstance(e, dict)] \
        if isinstance(record.get("section"), list) else []
    named = [e for e in sections_ if (e.get("key"), e.get("from_fp"), e.get("to_fp")) == t.transition]
    if not named:
        named = [e for e in record.get("roadmap") or [] if isinstance(e, dict) and e.get("roadmap") == t.roadmap] \
            if isinstance(record.get("roadmap"), list) else []
    note = named[0].get("note") if len(named) == 1 else ""
    return note if isinstance(note, str) else ""


def as_read(check: FingerprintCheck, transitions: list[Transition], said: dict[tuple, str]) -> dict[tuple, str]:
    """What the check, run with the record as it stands (`check`), reads of each transition: UNCLASSIFIED for
    one it lists, or for every transition of a roadmap whose listed and hidden ones are all it has; for one it
    does not list, of a roadmap it hides nothing of, the kind the record gives it (CLASSIFIED when the record
    gives none or two); '' where it hides some and this one is not among those it lists."""
    listed = {t.transition for t in check.transitions}
    out = {}
    for t in transitions:
        mine = [x for x in transitions if x.roadmap == t.roadmap]
        if t.transition in listed or check.early:
            out[t.transition] = UNCLASSIFIED
        elif sum(1 for x in mine if x.transition in listed) + check.hidden.get(t.roadmap, 0) >= len(mine):
            out[t.transition] = UNCLASSIFIED
        elif t.roadmap in check.hidden:
            out[t.transition] = ""
        else:
            out[t.transition] = said.get(t.transition) if said.get(t.transition) in KINDS else CLASSIFIED
    return out


def candidate_text(own: "OwnEntries") -> str:
    """The record the worker would carry from the own one: its entries `own_entries` keeps, as they are."""
    sections_ = [{**{k: e[k] for k in ("key", "from_fp", "to_fp", "fp_rule", "kind")}, "note": e.get("note") or ""}
                 for e in own.sections.values()]
    bulk = [{**{k: e[k] for k in ("roadmap", "kind", "fp_rule", "sections", "digest")}, "note": e.get("note") or ""}
            for e in own.roadmaps.values()]
    return render(sections_, bulk)


def covered(own: "OwnEntries", transitions: list[Transition]) -> dict[tuple, str]:
    """The kind each transition gets from the entries `own` keeps: its `[[section]]` entry's, else its
    roadmap's `[[roadmap]]` entry's."""
    out = {}
    for t in transitions:
        if t.transition in own.sections:
            out[t.transition] = own.sections[t.transition]["kind"]
        elif t.roadmap in own.roadmaps and t.transition not in own.named:
            out[t.transition] = own.roadmaps[t.roadmap]["kind"]
    return out


def confirm(tree: MergedTree, insp: Inspection, files: dict[str, str | None], kinds: dict[tuple, str],
            first: FingerprintCheck | None = None) -> str:
    """'' when the check, run with `files` in place (a candidate record), reads exactly `kinds`
    (transition -> kind) and nothing else of the transitions `insp` lists: no problem, every transition
    not in `kinds` listed as unclassified and every one in it not (the sets, from the check's own lines for
    this run, every one listed: `listing`), and its counts those of main's records plus `kinds`. Else why
    not. `first`: the run with `files` in place, when it was made already."""
    first = first if first is not None else tree.run(files)
    if not first.completed or first.early or first.problems or first.incomplete:
        return ("the check, with that record in place, "
                + (first.failure or first.error or (forged_text(first) if first.forged else "")
                   or "; ".join([*first.problems, *first.incomplete][:2]) or "stops at problems with it"))
    try:
        found, why, partial = listing(tree, files, first)
    except TreeProblem as exc:
        return f"the check, with that record in place: {exc}"
    if why or partial:
        return f"the check, with that record in place: {why or partial[0]}"
    left, wanted = set(found), {t.transition for t in insp.transitions} - set(kinds)
    if left != wanted:
        odd = sorted(left ^ wanted)[:3]
        return ("the check, with that record in place, reads other transitions as unclassified than the record "
                "leaves: " + ", ".join(f"{k} {a} → {b}" for k, a, b in odd))
    c = first.counts
    said = (c.get("editorial", 0), c.get("strengthened", 0))
    meant = tuple(sum(1 for v in kinds.values() if v == k) + made for k, made in zip(KINDS, insp.main_kinds))
    if said != meant:
        return f"the check, with that record in place, counts {said[0]} editorial and {said[1]} strengthened, not " \
               f"{meant[0]} and {meant[1]}"
    return ""


def forged_text(check: FingerprintCheck) -> str:
    """Why a run whose lines the pull request's tree shapes is not read (`FingerprintCheck.forged`)."""
    return (f"the check {check.forged}: a name of the pull request's tree shapes its lines, which are not read, "
            "and a person mends the tree")


def inspect(tree: MergedTree, deadline: float | None = None) -> Inspection:
    """The merge in `tree` read: the check as it stands, then with the pull request's own record files
    set aside and every transition listed (`listing`). Each transition then has what the own record says of
    it (`said`), what the check reads of that record as it stands (`read`), and the kind the worker carries
    from it (`state`): only the entries the check's output gives evidence for (`own_entries`), and only when
    the check, run with exactly that candidate record in place, confirms the exact sets (`confirm`; else
    none: `own_mismatch`). `deadline` (a `time.monotonic` value): no run starts after it, and a run that
    would end after it is cut there (a failure of the check)."""
    out = Inspection(head=tree.head, base=tree.base, merge=tree.merge, failure=tree.failure, conflict=tree.conflict,
                     unavailable=tree.unavailable, blocked=tree.refused, own=list(tree.own),
                     main_records=set(tree.main_records))
    if tree.unlinked:
        out.notes.append("links of the pull request's tree that leave it were removed before the check ran: "
                         + ", ".join(shown(x) for x in tree.unlinked[:5])
                         + (" and more" if len(tree.unlinked) > 5 else ""))
    if not tree.ready:
        return out
    tree.deadline = deadline
    if len(out.own) == 1:
        out.own_text = tree.text(out.own[0])
        try:
            data = tomllib.loads(out.own_text)
            out.own_record = data if isinstance(data, dict) else {}
        except tomllib.TOMLDecodeError as exc:
            out.own_problem = f"{out.own[0]} does not parse: {shown(str(exc))}"
        if odd := record_forms(out.own_record):
            out.blocked = (f"the pull request's record holds {odd}, of a form the check never prints: nothing of the "
                           "record is read, and a person mends it")
            return out
    out.check = tree.run()
    if out.check.error:
        out.blocked = f"the check stops with an error of its own: {shown(out.check.error, 200)}"
        return out
    if out.check.forged:
        out.blocked = forged_text(out.check)
        return out
    if not out.check.completed:
        out.failure, out.unavailable = out.check.failure, out.check.unavailable
        return out
    clear: dict[str, str | None] = dict.fromkeys(out.own)
    opened = tree.run(clear) if out.own else out.check
    if opened.error:
        out.blocked = f"the check stops with an error of its own: {shown(opened.error, 200)}"
        return out
    if opened.forged:
        out.blocked = forged_text(opened)
        return out
    if not opened.completed:
        out.failure = opened.failure or "the check did not run with the record files of the pull request set aside"
        return out
    if opened.early:
        out.blocked = ("with the pull request's own record files set aside the check still stops at problems with the "
                       "record files (" + "; ".join(opened.problems[:3]) + "): no transition can be listed")
        return out
    try:
        found, why, partial = listing(tree, clear, opened)
    except TreeProblem as exc:
        out.blocked = str(exc)
        return out
    if why:
        out.failure = f"the transitions could not all be listed: {why}"
        return out
    out.incomplete = list(dict.fromkeys(out.check.incomplete + opened.incomplete + partial))
    out.main_kinds = (opened.counts.get("editorial", 0), opened.counts.get("strengthened", 0))
    out.whole = dict(opened.roadmaps)
    out.by_main = sum(out.main_kinds)
    out.suggested, out.fp_rule = opened.suggested, opened.fp_rule
    for t in found.values():
        t.fp_rule = opened.entries.get(t.transition) or opened.fp_rule
    out.transitions = sorted(found.values(), key=lambda t: (t.roadmap, t.file, t.line, t.transition))
    if len(out.own) > 1:
        out.notes.append("with several record files of its own the kinds are read from none of them")
        return out
    said = record_says(out.own_record, out.transitions, out.fp_rule)
    read = as_read(out.check, out.transitions, said) if out.own else {t.transition: UNCLASSIFIED
                                                                       for t in out.transitions}
    for t in out.transitions:
        t.said, t.read = said.get(t.transition, ""), read.get(t.transition, "")
    out.record_problems = [p for p in out.check.problems if not (STALE_SECTION.match(p) or STALE_ROADMAP.match(p))]
    if not out.own:
        return out
    own = own_entries(out)
    if out.own_record.get("roadmap") and not (out.check.early or out.record_problems or out.incomplete):
        # (a [[roadmap]] entry matches when the check, with only the kept [[section]] entries in place, prints
        # for its roadmap the digest and count the entry has)
        probe = tree.run({out.own[0]: render(candidate_text_sections(own), [])}) if own.sections else opened
        if probe.completed and not probe.early and not probe.incomplete and not probe.problems:
            out.probed = dict(probe.roadmaps)
        own = own_entries(out)
    kinds = {} if out.incomplete else covered(own, out.transitions)     # (an output not read in full carries none)
    if kinds:
        why = confirm(tree, out, {out.own[0]: candidate_text(own)}, kinds)
        if why:
            out.own_mismatch = f"the record's kinds are not carried: {why}"
            kinds = {}
    for t in out.transitions:
        t.state = kinds.get(t.transition, UNCLASSIFIED)
    return out


def candidate_text_sections(own: "OwnEntries") -> list[dict]:
    return [{k: e[k] for k in ("key", "from_fp", "to_fp", "fp_rule", "kind")} for e in own.sections.values()]


@dataclass
class OwnEntries:
    """The entries of a pull request's own record file that still classify a transition of it."""
    sections: dict[tuple, dict] = field(default_factory=dict)     # (key, from_fp, to_fp) -> entry
    roadmaps: dict[str, dict] = field(default_factory=dict)       # roadmap -> entry whose digest still matches
    named: set[tuple] = field(default_factory=set)                 # every transition a [[section]] entry of it names
    dropped: list[str] = field(default_factory=list)              # the others, and why


def _text(*values) -> bool:
    return all(isinstance(v, str) for v in values)


def _count(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _carried(out: OwnEntries, what: str, entry: dict) -> dict:
    """`entry` as carried: its note only when that is text."""
    if "note" in entry and not isinstance(entry["note"], str):
        out.dropped.append(f"{what}: its note is not text: the kind is carried, the note is not")
        return {k: v for k, v in entry.items() if k != "note"}
    return entry


def with_note(entries: list[dict]) -> dict:
    """The one of several entries for the same change and of one kind that is carried: the first that has a note,
    else the first. (Two different notes: `note_conflicts`.)"""
    return next((e for e in entries if isinstance(e.get("note"), str) and e["note"]), entries[0])


def of_rule(insp: Inspection) -> dict[str, list[dict]]:
    """The own record's entries of the check's rule, the only ones the check reads: table -> entries."""
    return {table: [e for e in entries if isinstance(e, dict) and _count(e.get("fp_rule"))
                    and e["fp_rule"] == insp.fp_rule] if isinstance(entries := insp.own_record.get(table), list) else []
            for table in ("section", "roadmap")}


def note_conflicts(insp: Inspection, asked: list[Transition] = (), before: list | None = None) -> list[str]:
    """The keys of the merge's changes, and its roadmaps, to which entries of the own record of the check's rule and
    of one kind give different notes: a record written again holds one entry for them, with one note. So are the
    changes the units `asked` about were at the head reviewed (`before`: `earlier_unit`), whose note goes with the
    kind they had (`earlier_note`)."""
    wanted = {t.transition for t in insp.transitions} | {t.roadmap for t in insp.transitions}
    wanted |= {(u["key"], u["from_fp"], u.get("to_fp")) for t in asked if (u := earlier_unit(before, t.transition))
               and _text(u.get("to_fp"))}
    record = of_rule(insp)
    notes: dict[tuple, set[str]] = {}
    for table, fields in (("section", ("key", "from_fp", "to_fp")), ("roadmap", ("roadmap", "digest"))):
        for e in record[table]:
            if not _text(*(e.get(k) for k in fields)) or e.get("kind") not in KINDS:
                continue
            of = tuple(e[k] for k in fields)
            if (of if table == "section" else of[0]) in wanted and isinstance(e.get("note"), str) and e["note"]:
                notes.setdefault((*of, e["kind"]), set()).add(e["note"])
    return sorted({of[0] for of, said in notes.items() if len(said) > 1})


def own_entries(insp: Inspection) -> OwnEntries:
    """The own record file's entries the check's output gives evidence for, the candidate `inspect` then
    has the check confirm. A `[[section]]` entry: its (key, from_fp, to_fp) is a transition the check
    listed, under the rule it printed, and every entry of the record for that transition has that one kind
    (entries with two kinds classify nothing, as the check reads them). A `[[roadmap]]` entry: the check,
    run with only the kept `[[section]]` entries in place, printed for its roadmap exactly its digest and
    count (`Inspection.probed`), no `[[section]]` entry of the record for a transition of that roadmap was
    dropped (the set the entry classifies is then the one its digest was made for), the check reports no
    problem with the record as it stands but entries that classify nothing, its output was read in full,
    and no entry of that digest gives another kind. Nothing is carried when the check did not confirm the
    candidate (`own_mismatch`). Every other entry is dropped, with why; a value that is not of its type is
    dropped, never read."""
    out, record = OwnEntries(), insp.own_record
    listed = {table: entries if isinstance(entries := record.get(table), list) else []
              for table in ("section", "roadmap")}
    wanted = {t.transition for t in insp.transitions}
    roadmaps = {t.roadmap for t in insp.transitions}
    if insp.own_mismatch:
        out.dropped.append(f"every entry: {insp.own_mismatch}")
        return out
    groups: dict[tuple, list[dict]] = {}
    for e in listed["section"]:
        if not isinstance(e, dict):
            out.dropped.append("a [[section]] entry that is not a table")
            continue
        triple, rule = (e.get("key"), e.get("from_fp"), e.get("to_fp")), e.get("fp_rule")
        if not _text(*triple):
            out.dropped.append(f"a [[section]] entry whose key or fingerprints are not text "
                               f"({shown(repr(e.get('key')))})")
            continue
        what = f"[[section]] {triple[0]} {triple[1]} → {triple[2]}"
        if not _count(rule) or (insp.fp_rule and rule != insp.fp_rule):
            out.dropped.append(f"{what}: of fingerprint rule {rule!r}, not {insp.fp_rule}")
            continue
        out.named.add(triple)
        groups.setdefault(triple, []).append(e)
    lost: set[str] = set()                  # roadmaps a [[section]] entry of which is not kept
    for triple, entries in groups.items():
        what = f"[[section]] {triple[0]} {triple[1]} → {triple[2]}"
        kinds = [e.get("kind") for e in entries]
        if any(k not in KINDS for k in kinds):
            out.dropped.append(f"{what}: its kind {next(k for k in kinds if k not in KINDS)!r} is neither of the two")
        elif len(set(kinds)) > 1:
            out.dropped.append(f"{what}: classified both editorial and strengthened in the record, which the check "
                               "reads as unclassified")
        elif triple not in wanted:
            out.dropped.append(f"{what}: classifies no transition of the merge that main's record files leave open")
        else:
            out.sections[triple] = _carried(out, what, with_note(entries))
            continue
        lost.add(str(triple[0]).split(".", 1)[0])
    bulk: dict[tuple, list[dict]] = {}
    for e in listed["roadmap"]:
        if not isinstance(e, dict):
            out.dropped.append("a [[roadmap]] entry that is not a table")
            continue
        if not (_text(e.get("roadmap"), e.get("digest")) and _count(e.get("sections")) and _count(e.get("fp_rule"))):
            out.dropped.append(f"a [[roadmap]] entry whose roadmap, digest, count or rule is not of its type "
                               f"({shown(repr(e.get('roadmap')))})")
            continue
        bulk.setdefault((e["roadmap"], e["digest"]), []).append(e)
    for (roadmap, digest), entries in bulk.items():
        what, kinds = f"[[roadmap]] {roadmap}", [e.get("kind") for e in entries]
        if any(k not in KINDS for k in kinds):
            out.dropped.append(f"{what}: its kind {next(k for k in kinds if k not in KINDS)!r} is neither of the two")
        elif len(set(kinds)) > 1:
            out.dropped.append(f"{what}: classified both editorial and strengthened in the record, which the check "
                               "reads as unclassified")
        elif insp.check.early or insp.record_problems:
            out.dropped.append(f"{what}: not carried while the check reports problems with the record other than "
                               "entries that classify nothing")
        elif insp.incomplete:
            out.dropped.append(f"{what}: not carried, the check's output was not read in full ({insp.incomplete[0]})")
        elif roadmap in lost:
            out.dropped.append(f"{what}: not carried, a [[section]] entry of the record for the same roadmap is "
                               "not, so the set it would classify is not the one its digest was made for")
        elif roadmap not in roadmaps or insp.probed.get(roadmap) != (digest, entries[0]["sections"]) \
                or (insp.fp_rule and entries[0]["fp_rule"] != insp.fp_rule):
            out.dropped.append(f"{what}: its digest no longer matches the roadmap's transitions (the check printed "
                               "no such digest for them)")
        elif roadmap in out.roadmaps:
            out.dropped.append(f"{what}: a second entry for the roadmap")
        else:
            out.roadmaps[roadmap] = _carried(out, what, with_note(entries))
    return out


# --- the kinds a person or an agent supplies --------------------------------------------------------

@dataclass
class Kinds:
    """A kinds file. Each entry names the exact change its author saw, as the content repository's own
    entries do: `[[section]]` with `key`, `from_fp` and `to_fp` as the report prints them (and optionally
    `fp_rule`, the check's rule), `kind` (editorial or strengthened) and optionally `note`, classifying that
    one transition; `[[roadmap]]` with `roadmap`, `sections` and `digest` as the check prints them for the
    set of that roadmap's transitions that no `[[section]]` entry of the file names, `kind` and optionally
    `note`, classifying that set only while the check, with the file's `[[section]]` entries in place,
    prints exactly that digest and count (`bulk_errors`). Each entry is kept with its line: name -> (kind,
    note, line). `head`, optional: the pull request's head the report was read at (`head = "<sha>"`, at
    least seven hex digits), checked when given (`pin_refusal`)."""
    head: str = ""
    head_line: int = 0
    name: str = "the kinds file"        # how its errors name it
    transitions: dict[tuple, tuple[str, str, int]] = field(default_factory=dict)    # (key, from_fp, to_fp) -> ...
    roadmaps: dict[str, tuple[str, str, int]] = field(default_factory=dict)        # roadmap -> (kind, note, line)
    bulk: dict[str, tuple[int, str]] = field(default_factory=dict)                 # roadmap -> (sections, digest)
    rules: dict[tuple, tuple[object, int]] = field(default_factory=dict)            # ... -> (its fp_rule, line)
    # (`repair_kinds`, `kept_kinds`) the notes their author wrote for the units a repair changed, before a unit
    # without one is given the record's (`record_notes`): what is kept for a carry
    own_notes: dict[tuple, str] = field(default_factory=dict)

    def named(self, t: Transition) -> bool:
        """Whether a `[[section]]` entry of the file names the transition `t`."""
        return t.transition in self.transitions

    def given(self, t: Transition) -> tuple[str, str, int] | None:
        """The (kind, note, line) the file gives `t`: its own transition's entry, else, when no `[[section]]`
        entry names it, its roadmap's; None."""
        return self.transitions.get(t.transition) or (None if self.named(t) else self.roadmaps.get(t.roadmap))


HEAD_PIN = re.compile(r"[0-9a-f]{7,40}")          # a kinds file's `head`: a commit, by its full sha or a prefix
REASON_FORM = re.compile(r"[A-Za-z][A-Za-z ,]*")  # the words the check gives for what of a unit changed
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
    unknown table or key, a `[[section]]` entry without its key and both fingerprints, a `[[roadmap]]`
    entry without its roadmap, count and digest, a kind other than the two words (an empty kind, as the
    template leaves it, included), a note that is not text, a change or a roadmap named twice, a `head`
    that is not seven to forty hex digits."""
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        return Kinds(), [f"{name} does not parse: {exc}"]
    where, out, errors = line_index(text), Kinds(name=name), []
    for key in sorted(set(data) - {"section", "roadmap", "head"}):
        errors.append(f"{name}, line {where.get(('', 0, key), 1)}: unknown key `{key}`: a kinds file holds `head` "
                      "and [[section]] and [[roadmap]] entries only")
    if "head" in data:
        out.head_line = where.get(("", 0, "head"), 1)
        if isinstance(data["head"], str) and HEAD_PIN.fullmatch(data["head"].lower()):
            out.head = data["head"].lower()
        else:
            errors.append(f"{name}, line {out.head_line}: head is the commit of the pull request whose report the file "
                          "was written from, seven to forty hex digits (`fingerprints --pr N` prints it)")
    for table in ("section", "roadmap"):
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
            before = len(errors)
            known = ({"key", "from_fp", "to_fp", "fp_rule", "kind", "note"} if table == "section"
                     else {"roadmap", "sections", "digest", "kind", "note"})
            for key in sorted(set(entry) - known):
                errors.append(f"{name}, line {line(key)}: unknown key `{key}` in [[{table}]] (it takes "
                              + ", ".join(sorted(known - {"note"})) + " and note)")
            kind, note = entry.get("kind"), entry.get("note", "")
            if table == "section":
                key, fps = entry.get("key"), (entry.get("from_fp"), entry.get("to_fp"))
                if not isinstance(key, str) or not key.strip():
                    errors.append(f"{name}, line {line('key')}: [[section]] needs `key`, a section key such as "
                                  "`Name.2.2`")
                if fps == (None, None):
                    errors.append(f"{name}, line {line('key')}: [[section]] names one change: give `from_fp` and "
                                  "`to_fp` beside `key`, as the report prints them")
                elif not (_text(*fps) and all(FP_FORM.fullmatch(f) for f in fps)):
                    errors.append(f"{name}, line {line('from_fp' if 'from_fp' in entry else 'to_fp')}: from_fp and "
                                  "to_fp come together, each the twelve hex digits of a fingerprint as the report "
                                  "prints it")
            else:
                key, count, digest = entry.get("roadmap"), entry.get("sections"), entry.get("digest")
                if not isinstance(key, str) or not key.strip():
                    errors.append(f"{name}, line {line('roadmap')}: [[roadmap]] needs `roadmap`, a roadmap id")
                if not (_count(count) and count > 0 and isinstance(digest, str) and DIGEST_FORM.fullmatch(digest)):
                    errors.append(f"{name}, line {line('sections' if 'sections' in entry else 'digest')}: [[roadmap]] "
                                  "gives one kind to a set of changes: give `sections` and `digest` as the check "
                                  "prints them for that roadmap's changes that no [[section]] entry of the file "
                                  "names (`fingerprints --pr N --template FILE` writes them)")
            if kind == "":
                errors.append(f"{name}, line {line('kind')}: kind is empty: write \"editorial\" or \"strengthened\"")
            elif kind not in KINDS:
                errors.append(f"{name}, line {line('kind')}: kind {kind!r} is neither \"editorial\" nor "
                              "\"strengthened\"")
            if not isinstance(note, str):
                errors.append(f"{name}, line {line('note')}: note is not text")
            if len(errors) > before:
                continue
            place, named = (out.transitions, (key, *fps)) if table == "section" else (out.roadmaps, key)
            if named in place:
                errors.append(f"{name}, line {at}: `{' '.join(named) if isinstance(named, tuple) else named}` is "
                              f"named twice (also on line {place[named][2]})")
                continue
            place[named] = (kind, note, at)
            if table == "roadmap":
                out.bulk[key] = (count, digest)
            elif "fp_rule" in entry:
                out.rules[named] = (entry["fp_rule"], line("fp_rule"))
    return out, errors


def kinds_errors(kinds: Kinds, transitions: list[Transition], name: str = "the kinds file") -> list[str]:
    """The kinds file's entries that name nothing of this pull request as it stands: a change (key and
    fingerprints) that is not one of its transitions main's record files leave open, which is what an
    entry written before the pull request or main moved names, and a roadmap with no such transition."""
    roadmaps = {t.roadmap for t in transitions}
    rules = {t.transition: t.fp_rule for t in transitions}
    out = [f"{name}, line {line}: `{named[0]}` {named[1]} → {named[2]} is not a change of this pull request as it "
           "stands (its head or main moved since the report, or a record file main has classifies it): read the "
           "report again" for named, (_k, _n, line) in kinds.transitions.items() if named not in rules]
    out += [f"{name}, line {line}: fp_rule {rule!r} is not the check's rule ({rules[named]}) for `{named[0]}`"
            for named, (rule, line) in kinds.rules.items() if named in rules and rule != rules[named]]
    out += [f"{name}, line {line}: roadmap `{r}` has no transition of this pull request to classify"
            for r, (_k, _n, line) in kinds.roadmaps.items() if r not in roadmaps]
    return out


def bulk_errors(tree: MergedTree, insp: Inspection, kinds: Kinds, name: str = "the kinds file") -> list[str]:
    """The kinds file's `[[roadmap]]` entries whose set is not the one the check, run on this merge with the
    pull request's own record files set aside and the file's `[[section]]` entries in place, leaves to them:
    the digest and count it prints for the roadmap must be the entry's ([] when they all are)."""
    if not kinds.roadmaps:
        return []
    rule = {t.transition: t.fp_rule or insp.fp_rule for t in insp.transitions}
    named = [{"key": k, "from_fp": a, "to_fp": b, "fp_rule": rule.get((k, a, b), insp.fp_rule),
              "kind": kinds.transitions[(k, a, b)][0]} for k, a, b in kinds.transitions]
    path = insp.own[0] if insp.own else next(
        f"{RECORDS}/{n}{LISTING_NAME}" for n in ("", *range(2, 100)) if f"{RECORDS}/{n}{LISTING_NAME}" not in
        insp.main_records)
    probe = tree.run({**dict.fromkeys(insp.own), path: render(named, [])})
    lines = sorted(line for _k, _n, line in kinds.roadmaps.values())
    if not probe.completed or probe.early or probe.problems or probe.incomplete:
        why = (probe.failure or probe.error or probe.forged or "; ".join([*probe.problems, *probe.incomplete][:2])
               or "it stopped")
        return [f"{name}, line {lines[0]}: the [[roadmap]] entries cannot be checked: the check, with the file's "
                f"[[section]] entries in place, {shown(why, 300)}"]
    # (the digest CI prints with a record that names some of a roadmap's changes in [[section]] entries is that of
    # the others; this check sets the record aside, so the file must name those changes itself)
    own_named = {e.get("key", "").split(".", 1)[0] for e in insp.own_record.get("section") or []
                 if isinstance(e, dict) and isinstance(e.get("key"), str)} \
        if isinstance(insp.own_record.get("section"), list) else set()

    def hint(r: str) -> str:
        return (f"; the pull request's own record names changes of {r} in [[section]] entries, which this check "
                "sets aside: give them [[section]] entries in this file too, or give every change of the roadmap one"
                if r in own_named else "")
    return [f"{name}, line {line}: the [[roadmap]] entry for {r} names another set of changes than the one the check, "
            f"with this file's [[section]] entries in place, leaves to it now (the pull request or main moved since "
            "the report, or the file names other changes of the roadmap): read the report again "
            f"(`--template` writes the entry for a roadmap's whole set){hint(r)}"
            for r, (_k, _n, line) in sorted(kinds.roadmaps.items(), key=lambda x: x[1][2])
            if probe.roadmaps.get(r) != (kinds.bulk[r][1], kinds.bulk[r][0])]


def pin_refusal(root: Path, kinds: Kinds, head: str) -> str:
    """Why the kinds file is not for the merge of `head` ('' when it is): it names another head (`Kinds.head`, a
    prefix of `head` that the checkout `root` resolves to `head` alone). The pin is optional: each entry of a
    kinds file names its change, or its set of changes by digest, itself."""
    if not kinds.head:
        return ""
    if not head.startswith(kinds.head):
        return (f"the kinds file was written from the report of head {kinds.head}, and the pull request's head is now "
                f"{head}: read the report again (`fingerprints --pr N`) and write the kinds for that head; nothing "
                "written")
    found = sections._git(Path(root), "rev-parse", "--verify", "-q", "--end-of-options", f"{kinds.head}^{{commit}}")
    if found.returncode or found.stdout.strip() != head:
        return (f"the kinds file's head {kinds.head} names more than one commit here: give more of its digits "
                f"({head}); nothing written")
    return ""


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
    errors: list[str] = field(default_factory=list)                # entries of the kinds file that name no change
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
    the kinds file's `[[section]]` for that transition, its `[[roadmap]]` for its roadmap's transitions no
    `[[section]]` of the file names, the own record file's entries the check's output gives evidence for
    (`own_entries`); none otherwise. A kinds file whose entries name a change this merge does not have, or
    a set of changes other than the one the check leaves to a `[[roadmap]]` entry, is refused with its
    errors (`kinds_errors`, `bulk_errors`; `Record.errors`).
    A note goes with a kind: the kinds file's, else `note`, else the own file's for the same kind. An
    entry of the own file that classifies nothing any more is dropped. `[[section]]` entries, except for
    the roadmaps `roadmap_entries` names whose transitions left to such an entry (those no `[[section]]`
    entry of the kinds file or of the own file names) all have one kind: their digest is the one the
    check prints with the `[[section]]` entries in place. A record that leaves transitions unclassified
    is written only with `partial`; one with no entry removes the own file. Finally the check runs with
    the record in place (`check`), and must read in it exactly the kinds written. Nothing is written when
    the kinds file names another head than `insp`'s (`pin_refusal`), or when
    the check's output was not read in full, or did not agree with the states read from the own record
    (`Inspection.incomplete`, `own_mismatch`)."""
    rec = Record(old=insp.own_text)
    if not insp.completed:
        rec.refused = insp.failure or insp.conflict or insp.unavailable or insp.blocked or "the check did not complete"
        return rec
    if kinds is not None and (why := pin_refusal(tree.root, kinds, insp.head)):
        rec.refused = why
        return rec
    if len(insp.own) > 1:
        rec.refused = (f"the pull request has {len(insp.own)} record files of its own "
                       f"({', '.join(own_name(p) for p in insp.own)}): "
                       "which one stands is a person's decision; nothing written")
        return rec
    if insp.incomplete or insp.own_mismatch:
        why = [x for x in (*insp.incomplete, insp.own_mismatch) if x]
        rec.refused = f"the check's output was not read in full or did not cross-check ({'; '.join(why[:2])}): " \
                      "nothing is written"
        return rec
    if kinds is not None and (errors := kinds_errors(kinds, insp.transitions, kinds.name)
                              or bulk_errors(tree, insp, kinds, kinds.name)):
        rec.errors, rec.refused = errors, f"{errors[0]}; nothing written"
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
        supplied = kinds.given(t)
        if supplied:
            kind, given, _line = supplied
            given = given or note or (carried.get("note") or "" if kind == carried.get("kind") else "")
            chosen[t.transition] = (kind, given, "section" if kinds.named(t) else "roadmap")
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
    why = confirm(tree, insp, {**rest_of_own, **rec.files}, {t: v[0] for t, v in chosen.items()}, first=rec.check)
    if why:
        rec.refused = f"{why}; nothing written"
    return rec


def template_text(number: int, insp: Inspection) -> str:
    """A kinds file for the transitions `insp` leaves unclassified (`fingerprints --template`): one
    `[[section]]` entry each, with the key and fingerprints the check printed and an empty `kind`, and before
    each roadmap's entries its `[[roadmap]]` entry for the roadmap's whole set, commented out, when that set
    is exactly the entries below it. Its comments hold keys, fingerprints, README paths of the content
    repository's form and the check's words for what changed (`REASON_FORM`), never text of the pull request."""
    left = [t for t in insp.transitions if t.state == UNCLASSIFIED]
    by_roadmap: dict[str, list[Transition]] = {}
    for t in left:
        by_roadmap.setdefault(t.roadmap, []).append(t)
    lines = [f"# Kinds for pull request #{number}, head {insp.head} merged with {insp.base}: every change of a unit's",
             "# fingerprint that nothing classifies. Give each `kind` \"editorial\" (what must be proved is unchanged)",
             "# or \"strengthened\" (the unit requires more, or lost a result it rested on); an empty kind is refused.",
             f"# Then: tauceti-roadmap fingerprints --pr {number} --kinds FILE",
             f'head = "{insp.head}"', ""]
    for roadmap, ts in sorted(by_roadmap.items()):
        digest, count = insp.whole.get(roadmap, ("", 0))
        whole = count == len(ts) == sum(1 for t in insp.transitions if t.roadmap == roadmap) and digest
        lines.append(f"# {roadmap}: {len(ts)} change{'s' if len(ts) != 1 else ''}.")
        if whole:
            lines += [f"# Instead of the {len(ts)} [[section]] entries of {roadmap} below, only when all have one "
                      "kind: delete them, uncomment this, give the kind.",
                      "# [[roadmap]]", f'# roadmap = "{roadmap}"', f"# sections = {count}", f'# digest = "{digest}"',
                      '# kind = ""']
        else:
            lines.append(f"# (no [[roadmap]] entry: the pull request's own record classifies other changes of "
                         f"{roadmap})")
        lines.append("")
        for t in ts:
            reason = f" ({t.reason})" if REASON_FORM.fullmatch(t.reason) else ""
            lines += [f"[[section]]    # {t.file}:{t.line}{reason}", f'key = "{t.key}"', f'from_fp = "{t.from_fp}"',
                      f'to_fp = "{t.to_fp}"', 'kind = ""', ""]
    return "\n".join(lines)


# --- after a repair -----------------------------------------------------------------------------------

REPAIR_NOTE = 300                         # characters of a note an agent may give a unit its repair changed

BULK_FIELDS = ("roadmap", "kind", "fp_rule", "sections", "digest")     # what says which `[[roadmap]]` entry one is


def units_of(insp: Inspection, readme: str, note_limit: int = 600, early: EarlySets | None = None) -> list[dict]:
    """The units of the README `readme` whose fingerprint the merge changes, as a review keeps them for the
    repair that may follow it (`repair_units`): each one's key and fingerprints, the kind the worker carries for
    it from the pull request's record (`Transition.state`) and that entry's note, cut at `note_limit` (what is
    kept stays small; a note that goes back into the record is read from the record: `earlier_note`), and
    `entry`: for a unit that has its kind from its roadmap's `[[roadmap]]` entry, that entry (BULK_FIELDS), else
    None; one with `entry` None and a kind has it from a `[[section]]` entry of its own. (A kept unit without
    `entry` is one an older build kept: nothing is carried, noted or counted for it.)
    The digest of a set matches nothing once one of its units changes, so what else is to be told of an entry is told
    here (of a record the check stops at, what `early_sets` confirmed: `early`). Where they hold, a unit also has:
    `beside`, the record speaks of a unit with `entry` in another entry too, which classifies nothing
    (`speaks_beside`); `unread`, the record gives the unit a kind that could not be confirmed (`EarlySets.lost`,
    `misread`)."""
    own, out, early = own_entries(insp), [], early or EarlySets()
    unread, keys = {t.transition for t in (*early.lost, *misread(insp))}, section_keys(insp)
    for t in insp.transitions:
        if t.file != readme:
            continue
        unit = {"key": t.key, "from_fp": t.from_fp, "to_fp": t.to_fp, "state": t.state,
                "note": record_note(insp.own_record, t)[:note_limit]}
        bulk = own.roadmaps.get(t.roadmap)
        by_set = (t.state in KINDS and bulk is not None and t.transition not in own.named
                  and bulk.get("kind") == t.state)
        if t.transition in early.kept:
            bulk, by_set = early.entries[t.roadmap], True
            unit["state"] = early.kept[t.transition][0]
        unit["entry"] = {k: bulk[k] for k in BULK_FIELDS} if by_set else None
        if by_set and speaks_beside(t, unit["state"], keys):
            unit["beside"] = True
        if t.transition in unread:
            unit["unread"] = True
        out.append(unit)
    return out


def section_keys(insp: Inspection) -> set[str]:
    """The keys the own record's `[[section]]` entries of the check's rule name, for whichever change."""
    return {e["key"] for e in of_rule(insp)["section"] if _text(e.get("key"))}


def speaks_beside(t: Transition, kind: str, keys: set[str]) -> bool:
    """Whether the record says more of a unit than the `[[roadmap]]` entry that gives it `kind`: a `[[section]]`
    entry has its key (`keys`: `section_keys`), or another `[[roadmap]]` entry of its roadmap has another kind."""
    return t.said != kind or t.key in keys


def bulk_entry(record: dict, was) -> dict | None:
    """The `[[roadmap]]` entry of `record` that `was` names (the `entry` of a unit as `units_of` kept it: the
    entry that classified the unit then), when the record holds it still: every `[[roadmap]]` entry it has of
    that roadmap and digest is that entry, with its kind, rule and count (held twice, it is read as
    `own_entries` reads it: `with_note`). None otherwise: the entry is gone or was rewritten, or `was` names
    none. (An entry of the roadmap under another digest is another entry: it does not stand in for this one.)"""
    if not (isinstance(was, dict) and _text(was.get("roadmap"), was.get("kind"), was.get("digest"))
            and _count(was.get("sections")) and _count(was.get("fp_rule"))):
        return None
    found = [e for e in record.get("roadmap") or []
             if isinstance(e, dict) and (e.get("roadmap"), e.get("digest")) == (was["roadmap"], was["digest"])] \
        if isinstance(record.get("roadmap"), list) else []
    if found and all(type(e.get(k)) is type(was[k]) and e.get(k) == was[k] for e in found for k in BULK_FIELDS):
        return with_note(found)
    return None


def earlier_note(record: dict, was, kind: str) -> str:
    """The note, in the record `record`, of the entry that classified a unit at the head a review read (`was`:
    the unit as `units_of` kept it), for a unit given the kind `kind` again once a repair changed it: of the
    `[[roadmap]]` entry kept for it, when the record holds that entry still (`bulk_entry`); else, and for a unit
    that had its kind from a `[[section]]` entry (`entry` None), of the record's `[[section]]` entry for that
    earlier change (the key and both fingerprints: a record written again holds a set's entry as one such entry
    a unit, with the set's note; of several of one kind, `with_note`). '' for none, for an entry of another kind, for a note that is
    not text, for a unit kept without `entry` (by an older build): always the note `record` has for an entry
    of that earlier change and that kind, never one written here."""
    if not (isinstance(was, dict) and _text(was.get("key"), was.get("from_fp"), was.get("to_fp"))):
        return ""
    entry = None
    if isinstance(was.get("entry"), dict):
        entry = bulk_entry(record, was["entry"])
    if entry is None and "entry" in was and (was["entry"] is None or isinstance(was["entry"], dict)):
        earlier = (was["key"], was["from_fp"], was["to_fp"])
        named = [e for e in record.get("section") or []
                 if isinstance(e, dict) and (e.get("key"), e.get("from_fp"), e.get("to_fp")) == earlier] \
            if isinstance(record.get("section"), list) else []
        entry = with_note(named) if named and all(e.get("kind") == kind for e in named) else None
    note = entry.get("note") if entry is not None and entry.get("kind") == kind else ""
    return note if isinstance(note, str) else ""


def stale_of(insp: Inspection) -> list[list]:
    """The entries of the pull request's own record that classify nothing at this merge, as the check reports
    them (`FingerprintCheck.stale`), for a review to keep beside `units_of` (`repair_stale`)."""
    return [list(s) for s in insp.check.stale if s[0] in insp.own]


def misread(insp: Inspection) -> list[Transition]:
    """The transitions the check reads as classified by the pull request's record as it stands
    (`Transition.read`: a kind, or CLASSIFIED) for which the worker carries no kind (`state`): the worker does
    not read the record as the check does for them. A record written from what the worker carries would take
    their kind away, and a count of units without a kind would count them; a step that writes or counts tests
    for them first (`lanes.prreview.record_after_repair`).
    Of a roadmap of which the check lists only some unclassified transitions (`FingerprintCheck.hidden`), what
    it reads of the others is not told (`read` ''), but how many it classifies is: all of the roadmap's, less
    those listed and those hidden. Where that is more than the worker carries a kind for, each of those others
    the worker carries none for may be one the check classifies, and all of them are named."""
    out = [t for t in insp.transitions if t.state == UNCLASSIFIED and t.read in (*KINDS, CLASSIFIED)]
    listed = {t.transition for t in insp.check.transitions}
    for roadmap, hidden in insp.check.hidden.items():
        mine = [t for t in insp.transitions if t.roadmap == roadmap]
        classified = len(mine) - sum(1 for t in mine if t.transition in listed) - hidden
        if classified > sum(1 for t in mine if t.state != UNCLASSIFIED):
            out += [t for t in mine if t.state == UNCLASSIFIED and t.read == ""]
    return out


def repair_units(insp: Inspection, readme: str, before: list) -> tuple[list[Transition], dict[tuple, tuple[str, str]]]:
    """What a repair of the roadmap whose README is `readme` did to the pull request's record: `insp` is the
    merge of the repaired head, `before` the units of that README at the head the review read (`units_of`).
    (asked, same), of the transitions of `readme` the merge leaves unclassified.
    `same`: transition -> (kind, note), for those that are, change for change, ones their roadmap's
    `[[roadmap]]` entry classified at the head reviewed (`units_of` kept which), where the record at the
    repaired head holds that very entry still (`bulk_entry`), names the change in no `[[section]]` entry, and
    speaks of the unit in no other entry (`speaks_beside`) unless it did so then (`beside`). The repair left their
    text and their entry alone; the entry, which is for its roadmap's whole set, stopped matching when another unit
    of the set changed. Each keeps its kind, as an entry that still matches is carried (`own_entries`), and the note
    that entry has in the record now.
    `asked`: every other one, whether the repair changed it, the record never classified it, its fingerprint on
    the base moved, or its key names several units. The kind of the change it now is is a judgement: it is asked
    of the agent that made the repair (`repair_template`), never chosen here.
    In neither: a unit the repair left alone whose entry the repair removed or rewrote (`repair_withdrawn`): the
    record stays as the repair left it. A unit that had its kind from a `[[section]]` entry is never carried: that
    entry, left alone, classifies it still. (A `[[section]]` entry whose key is not text names no unit.)"""
    was: dict[str, list[dict]] = {}
    for unit in before if isinstance(before, list) else []:
        if isinstance(unit, dict) and _text(unit.get("key"), unit.get("from_fp"), unit.get("to_fp"), unit.get("state")):
            was.setdefault(unit["key"], []).append(unit)
    mine = [t for t in insp.unclassified if t.file == readme]
    keys = [t.key for t in insp.transitions]
    record, record_keys, named = of_rule(insp), section_keys(insp), own_entries(insp).named
    same: dict[tuple, tuple[str, str]] = {}
    for t in mine:
        old = was.get(t.key) or []
        if (keys.count(t.key) == 1 and not t.shared and len(old) == 1 and old[0]["state"] in KINDS
                and (old[0]["from_fp"], old[0]["to_fp"]) == (t.from_fp, t.to_fp)
                and t.transition not in named
                and (old[0].get("beside") or not speaks_beside(t, old[0]["state"], record_keys))
                and (entry := bulk_entry(record, old[0].get("entry"))) is not None):
            note = entry.get("note")
            same[t.transition] = (old[0]["state"], note if isinstance(note, str) else "")
    left = {*same, *(t.transition for t in repair_withdrawn(insp, readme, before, same))}
    return [t for t in mine if t.transition not in left], same


def repair_withdrawn(insp: Inspection, readme: str, before: list, same: dict) -> list[Transition]:
    """The units of the README `readme` that the pull request's record classified at the head a review read
    (`before`: `units_of` then), whose change is the same at the repaired head (`insp`), and that have no kind
    there and are not carried (`same`: `repair_units`): the entry that classified them was removed or
    rewritten since, by the repair or, at a carry, by the move. The record stays as it is. Not counted: a key
    that names several units, and a unit kept without `entry` (by an older build), of which what classified
    it is not known. (The caller tests first that the check reads none of them as classified: `misread`.)"""
    was: dict[str, list[dict]] = {}
    for unit in before if isinstance(before, list) else []:
        if isinstance(unit, dict) and _text(unit.get("key"), unit.get("from_fp"), unit.get("to_fp"), unit.get("state")):
            was.setdefault(unit["key"], []).append(unit)
    keys = [t.key for t in insp.transitions]
    return [t for t in insp.unclassified if t.file == readme and t.transition not in same
            and keys.count(t.key) == 1 and not t.shared
            and len(old := was.get(t.key) or []) == 1 and "entry" in old[0] and old[0]["state"] in KINDS
            and (old[0]["from_fp"], old[0]["to_fp"]) == (t.from_fp, t.to_fp)]


def repair_stale(insp: Inspection, before: list, stale_before: list | None) -> list[tuple]:
    """The entries of the pull request's own record that a repair left with nothing to classify: those the
    check reports so at the repaired head (`insp`) that it did not report at the head reviewed (`stale_before`:
    `stale_of` then), and that are the entry of a unit the record classified then (`before`: `units_of` of the
    repaired README): the `[[roadmap]]` entry kept for the unit, or a `[[section]]` entry for the unit's change
    (its key and both fingerprints), in whichever of the two forms the record holds it now (a record written
    again holds a set's entry as one `[[section]]` entry a unit). The repair put the unit back as the base has
    it, or changed it. Where no unit needs a kind, this is what has the record written again; `build` then
    leaves out every entry that classifies nothing, and no kind is involved. An entry the repair itself wrote
    that is no unit's change of then is not among them: the record stays as the repair left it. Nor is the
    entry of a unit kept without `entry` (by an older build). [] when what the review kept does not say what
    was stale then (`stale_before` is no list): nothing is told apart."""
    if not isinstance(stale_before, list):
        return []
    earlier = {tuple(s) for s in stale_before if isinstance(s, list) and _text(*s)}
    classified: set[tuple] = set()
    for unit in before if isinstance(before, list) else []:
        if not (isinstance(unit, dict) and "entry" in unit and unit.get("state") in KINDS):
            continue
        entry = unit["entry"]
        if isinstance(entry, dict) and _text(entry.get("roadmap"), entry.get("digest")):
            classified.add(("roadmap", entry["roadmap"], entry["digest"]))
        if (entry is None or isinstance(entry, dict)) and _text(unit.get("key"), unit.get("from_fp"), unit.get("to_fp")):
            classified.add(("section", unit["key"], unit["from_fp"], unit["to_fp"]))
    return [s for s in insp.check.stale
            if s[0] in insp.own and len(s) > 2 and s not in earlier and tuple(s[1:]) in classified]


def record_gaps(insp: Inspection, readme: str) -> bool:
    """Whether the check, as it reads the pull request's record at `insp`, leaves something of it to write in the
    round of the folder whose README is `readme`: it stops at the record, and reads no kind in it; it lists a unit
    of the folder as unclassified; an entry of the record classifies nothing, of whatever folder; or the
    `[[roadmap]]` entry of the folder's roadmap has a wrong count. Read from the check's own lines, never from the
    kinds the worker carries (`Transition.state`): the worker reads none from several record files, and none it
    cannot confirm, where the check may read every unit as classified."""
    roadmaps = {t.roadmap for t in insp.transitions if t.file == readme}
    return (insp.check.early or bool(stale_of(insp)) or any(t.file == readme for t in insp.check.transitions)
            or any(m["file"] in insp.own and m["roadmap"] in roadmaps
                   for p in insp.check.problems if (m := WRONG_COUNT.match(p))))


def still_unread(insp: Inspection, asked: list[Transition], before: list | None) -> list[Transition]:
    """The units `asked` about to which the record gave a kind at the head reviewed that could not be confirmed
    there (`units_of`: `unread`; `before`), while the record holds such an entry still: a `[[section]]` entry of a
    kind for the change the unit was then, or a `[[roadmap]]` entry of a kind for its roadmap. Once the repair
    changes a unit of the set, or the unit itself, no run of the check shows what that entry was for (`early_sets`
    finds nothing `lost`), and the record written again would drop its kind and note."""
    current, out = of_rule(insp), []
    for t in asked:
        was = earlier_unit(before, t.transition)
        if was and was.get("unread") and (
                any((e.get("key"), e.get("from_fp"), e.get("to_fp")) == (was["key"], was["from_fp"], was.get("to_fp"))
                    and e.get("kind") in KINDS for e in current["section"])
                or any(e.get("roadmap") == t.roadmap and e.get("kind") in KINDS for e in current["roadmap"])):
            out.append(t)
    return out


def still_stale(insp: Inspection, stale_before: list | None) -> list[tuple]:
    """The entries of the pull request's own record that classified nothing at the head reviewed
    (`stale_before`: `stale_of` then) and classify nothing at `insp`."""
    earlier = {tuple(s) for s in stale_before or [] if isinstance(s, list) and _text(*s)}
    return [s for s in insp.check.stale if s[0] in insp.own and s in earlier]


def unmatched(insp: Inspection) -> list[tuple]:
    """The entries of the pull request's own record that classify nothing at `insp`, as the check reports them. Of a
    record it stops at it reports none: then the `[[section]]` entries that have a kind and name no change of the
    merge (a `[[roadmap]]` entry with a kind is `early_sets`' to confirm)."""
    if not insp.check.early:
        return [s for s in insp.check.stale if s[0] in insp.own]
    wanted = {t.transition for t in insp.transitions}
    named = [(e.get("key"), e.get("from_fp"), e.get("to_fp")) for e in of_rule(insp)["section"]
             if e.get("kind") in KINDS]
    return [(insp.own[0], "section", *t) for t in named if _text(*t) and t not in wanted]


def stale_waits(insp: Inspection, readme: str, stale: list[tuple], kept=()) -> bool:
    """Whether one of the entries `stale` is of another folder's roadmap with a change that has no kind yet (`kept`:
    those `early_sets` gives one): writing the record drops every entry that classifies nothing, and that one holds
    the kind and note its folder's own round starts from. Where every change there has its kind, nothing is lost
    with it."""
    others = {t.roadmap for t in insp.unclassified if t.file != readme and t.transition not in kept}
    return any(f"{s[2]}.".startswith(f"{r}.") for s in stale for r in others)


@dataclass
class EarlySets:
    """(`early_sets`) What the `[[roadmap]]` entries give of a record the check stops at."""
    kept: dict[tuple, tuple[str, str]] = field(default_factory=dict)    # transition -> (kind, note), confirmed
    entries: dict[str, dict] = field(default_factory=dict)  # roadmap -> the entry that gives those of it theirs
    lost: list[Transition] = field(default_factory=list)    # those whose kind writing the record again would drop


def early_sets(tree: MergedTree, insp: Inspection, asked: list[Transition], same) -> EarlySets:
    """For a record the check stops at (`FingerprintCheck.early`: it reads nothing in it as classified, and
    `own_entries` carries no `[[roadmap]]` entry); nothing for any other. The check is run with a kind for each
    transition a `[[section]]` entry names, so that it prints the digest and count of what each roadmap has left.
    `kept`: the transitions of such a set, where the entries of its digest, grouped before anything else of them is
    read as the check groups them, agree on one kind and all have that count. `lost`: a
    transition in neither `asked` nor `same` that would have no kind though the record speaks of it
    (`Transition.said`, or an unconfirmed `[[roadmap]]` entry of its roadmap); and one of `asked` to which the
    entries that have a kind give one kind, though others lack one: its `[[section]]` entries, or unconfirmed
    `[[roadmap]]` entries of the digest of what its roadmap has left with those `[[section]]` entries, or with only
    the ones that have a kind (the check prints no digest while an entry lacks one, so an entry is of no other
    current set). An entry of another rule than the check's, or of none, gives nothing. Raises TreeProblem when the
    check does not print the sets."""
    out = EarlySets()
    if not insp.check.early or not insp.own:
        return out
    current = of_rule(insp)
    named = own_entries(insp).named & {t.transition for t in insp.transitions}
    given: dict[tuple, set[str]] = {}
    for e in current["section"]:
        t = (e.get("key"), e.get("from_fp"), e.get("to_fp"))
        if e.get("kind") in KINDS and _text(*t) and t in named:
            given.setdefault(t, set()).add(e["kind"])
    with_kind = set(given)

    def left_by(some: set[tuple]) -> dict[str, tuple[str, int]]:
        if not some:
            return insp.whole
        run = tree.run({insp.own[0]: render([{"key": k, "from_fp": a, "to_fp": b, "fp_rule": insp.fp_rule,
                                              "kind": KINDS[0]} for k, a, b in sorted(some)], [])})
        if not run.completed or run.early or run.incomplete or run.problems:
            raise TreeProblem("the check does not print the sets the [[section]] entries leave")
        return run.roadmaps

    sets = left_by(named)
    settled = sets if with_kind == named else left_by(with_kind)
    groups: dict[str, dict[str, list[dict]]] = {}
    for e in current["roadmap"]:
        if _text(e.get("roadmap"), e.get("digest")):
            groups.setdefault(e["roadmap"], {}).setdefault(e["digest"], []).append(e)
    kinds_of = {(r, d): {str(e.get("kind")) for e in es} for r, by_digest in groups.items()
                for d, es in by_digest.items()}
    confirmed = set()
    for roadmap, (digest, count) in sets.items():
        found = groups.get(roadmap, {}).get(digest, [])
        kinds = kinds_of.get((roadmap, digest), set())
        if len(kinds) != 1 or not kinds <= set(KINDS) \
                or any(not _count(e.get("sections")) or e["sections"] != count for e in found):
            continue
        confirmed.add((roadmap, digest))
        out.entries[roadmap] = with_note(found)
        note = out.entries[roadmap].get("note")
        out.kept.update({t.transition: (found[0]["kind"], note if isinstance(note, str) else "")
                         for t in insp.transitions if t.roadmap == roadmap and t.transition not in named})
    wanted = {t.transition for t in asked}
    for t in insp.unclassified:
        if t.transition in out.kept or t.transition in same:
            continue
        open_ = {d: kinds_of[(t.roadmap, d)] for d in groups.get(t.roadmap, {}) if (t.roadmap, d) not in confirmed}
        if t.transition in wanted:
            digests = {x[t.roadmap][0] for x in (sets, settled) if t.roadmap in x}
            if len(given.get(t.transition, ())) == 1 \
                    or any(len(kinds & set(KINDS)) == 1 for d, kinds in open_.items() if d in digests):
                out.lost.append(t)
        elif t.said or any(kinds & set(KINDS) for kinds in open_.values()):
            out.lost.append(t)
    return out


def left_out(record: dict, text: str | None) -> int:
    """How many entries of `record` (the pull request's own record as it was read, before it is written again)
    the text written in its place does not hold (`text`; None: the file is removed). Counted from the two
    texts, so that the number cannot differ from what was written: an earlier entry is held when the new text
    has an entry of the same table equal to it, field for field and type for type (an empty note is no note),
    each new entry standing for one earlier entry at most. One that is not held was replaced (its unit has a
    new entry, or the entry was written without a note that is not text) or is not among those the worker
    carries (`own_entries`): it classified nothing, or gave a change both kinds."""
    def same_as(entry) -> str:
        if isinstance(entry, dict):
            entry = {k: v for k, v in entry.items() if not (k == "note" and v == "")}
        return json.dumps(entry, sort_keys=True, default=repr)

    try:
        new = tomllib.loads(text) if text is not None else {}
    except tomllib.TOMLDecodeError:
        new = {}
    count = 0
    for table in ("section", "roadmap"):
        held = [same_as(e) for e in new[table]] if isinstance(new.get(table), list) else []
        for entry in record.get(table) if isinstance(record.get(table), list) else []:
            if same_as(entry) in held:
                held.remove(same_as(entry))
            else:
                count += 1
    return count


def repair_template(number: int, insp: Inspection, asked: list[Transition], before: list) -> str:
    """A kinds file for the units a repair changed (`repair_units`), in the form of `template_text`: one
    `[[section]]` entry each with an empty `kind`, and in a comment the kind the record gave the unit before
    the repair. Its comments hold keys, fingerprints, README paths of the content repository's form and the
    check's words for what changed, never text of the pull request."""
    known = told_apart(insp, before)
    keys = {u.get("key") for u in before if isinstance(u, dict)} if isinstance(before, list) else set()
    lines = [f"# Kinds for pull request #{number}, head {insp.head} merged with {insp.base}: the units its record",
             "# leaves without a kind. Give each `kind` \"editorial\" (what must be proved is unchanged) or \"strengthened\"",
             "# (the unit requires more, or lost a result it rested on), for the whole change from the base to this",
             "# head; an empty kind is refused. A `note` line may say why, in one line. A unit given the kind the",
             "# record called it before keeps that entry's note unless a `note` line gives another.",
             f'head = "{insp.head}"', ""]
    for t in asked:
        reason = f" ({t.reason})" if REASON_FORM.fullmatch(t.reason) else ""
        was = earlier_unit(known, t.transition)
        earlier = was["state"] if was else ""
        lines += [f"[[section]]    # {t.file}:{t.line}{reason}",
                  f"# before the repair the record called this unit: {earlier}" if earlier in KINDS
                  else "# the pull request's record gave this unit no one kind before the repair" if was
                  else "# what the record called this unit before the repair is not told: its key names several units, "
                       "or its text on the base branch changed" if t.key in keys
                  else "# before the repair this unit had no change for the pull request's record to classify",
                  *(["# the check says this id now names another section"] if t.remark else []),
                  f'key = "{t.key}"', f'from_fp = "{t.from_fp}"', f'to_fp = "{t.to_fp}"', 'kind = ""', ""]
    return "\n".join(lines)


def repair_kinds(text: str, asked: list[Transition], same: dict[tuple, tuple[str, str]], before: list | None = None,
                 name: str = "the kinds file", record: dict | None = None) -> tuple[Kinds, list[str]]:
    """The kinds an agent gave the units a repair changed (`text`: `repair_template`, filled in), with the kinds
    carried for `same` (`repair_units`); and the errors that keep them from being used: the file's own
    (`read_kinds`), a `[[roadmap]]` entry, an entry for a change the template did not ask about, a unit asked
    about that has no entry, a note that is not one plain line of at most REPAIR_NOTE characters (it goes into
    the pull request's record as it is). A unit given the kind the record called it before the repair
    (`before`) keeps that entry's note when the agent gives none, as a note goes with a kind (`build`): the
    note the pull request's record has at the repaired head (`record`) for the entry that classified the unit
    then, whole, and none when that entry is gone (`earlier_note`)."""
    kinds, errors = read_kinds(text, name)
    if errors:
        return kinds, errors
    for (key, a, b), (_kind, note, line) in sorted(kinds.transitions.items(), key=lambda x: x[1][2]):
        if len(note) > REPAIR_NOTE or not note.isprintable():
            errors.append(f"{name}, line {line}: the note of {shown(key)} {a} → {b} is not one plain line of at most "
                          f"{REPAIR_NOTE} characters")
    want = {t.transition for t in asked}
    if kinds.roadmaps:
        errors.append(f"{name}: it gives [[roadmap]] entries ({', '.join(sorted(kinds.roadmaps))}): the units a "
                      "repair changed are classified one by one")
    for key, a, b in sorted(set(kinds.transitions) - want):
        errors.append(f"{name}, line {kinds.transitions[(key, a, b)][2]}: {shown(key)} {a} → {b} is not a change "
                      "the repair was asked about")
    for key, a, b in sorted(want - set(kinds.transitions)):
        errors.append(f"{name}: no entry for {shown(key)} {a} → {b}")
    if not errors:
        kinds.own_notes = {transition: kinds.transitions[transition][1] for transition in want}
        record_notes(kinds, want, before, record)
        for transition, (kind, note) in same.items():
            kinds.transitions[transition] = (kind, note, 0)
    return kinds, errors


def record_notes(kinds: Kinds, want: set, before: list | None, record: dict | None) -> None:
    """(`repair_kinds`, `kept_kinds`) A unit asked about (`want`) that the agent gave the kind the record called
    it at the head reviewed (`before`), without a note, gets the note of the entry that classified it then, as
    the record `record` has it: the record of the head the new one is written on (`earlier_note`)."""
    for transition in want:
        kind, note, line = kinds.transitions[transition]
        was = earlier_unit(before, transition)
        if not note and was and was["state"] == kind:
            kinds.transitions[transition] = (kind, earlier_note(record or {}, was, kind), line)


def earlier_unit(before: list | None, transition: tuple) -> dict | None:
    """The one unit of `before` (`units_of` at the head reviewed) with the key and the base fingerprint of
    `transition`; None for none or several. A key alone may name several units of a README."""
    found = [u for u in before if isinstance(u, dict) and _text(u.get("key"), u.get("from_fp"), u.get("state"))
             and (u["key"], u["from_fp"]) == transition[:2]] if isinstance(before, list) else []
    return found[0] if len(found) == 1 else None


def told_apart(insp: Inspection, before: list | None) -> list[dict]:
    """The units of `before` whose key and base fingerprint at most one change of `insp` has: of two such
    changes, `earlier_unit` could not say which one the unit was."""
    now = [t.transition[:2] for t in insp.transitions]
    return [u for u in before if isinstance(u, dict) and now.count((u.get("key"), u.get("from_fp"))) < 2] \
        if isinstance(before, list) else []


def kept_kinds(given: list, asked: list[Transition], same: dict[tuple, tuple[str, str]],
               before: list | None = None, record: dict | None = None) -> Kinds | None:
    """The kinds of `repair_kinds`, from the kinds an agent gave earlier as they were kept (`given`: key,
    fingerprints, kind and the agent's own note of each unit asked about then) rather than from its file: for a
    repair put on top of a head that moved, where no agent runs again. None unless `given` names exactly the
    changes asked about now (`asked`), each once and with a kind: a kind is of one change, and is not carried to
    another. A unit the agent gave no note gets the record's as `repair_kinds` gives it, read from the record of
    this head (`record`, `before`: `record_notes`), never from the one the kinds were given on: the move may
    have changed or removed that note."""
    kinds = Kinds()
    for unit in given if isinstance(given, list) else [None]:
        if not (isinstance(unit, dict) and _text(unit.get("key"), unit.get("from_fp"), unit.get("to_fp"))
                and unit.get("kind") in KINDS and isinstance(unit.get("note", ""), str)):
            return None
        transition = (unit["key"], unit["from_fp"], unit["to_fp"])
        if transition in kinds.transitions:
            return None
        kinds.transitions[transition] = (unit["kind"], unit.get("note", ""), 0)
    if set(kinds.transitions) != {t.transition for t in asked}:
        return None
    kinds.own_notes = {transition: kinds.transitions[transition][1] for transition in kinds.transitions}
    record_notes(kinds, set(kinds.transitions), before, record)
    for transition, (kind, note) in same.items():
        kinds.transitions[transition] = (kind, note, 0)
    return kinds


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
    problems, and whether everything is classified; each line `printable`."""
    head = f"#{number}: {where_text(insp)}"
    if insp.conflict or insp.unavailable or insp.failure:
        why = insp.conflict or insp.unavailable or f"the check itself failed ({insp.failure}); nothing was " \
              "checked, and this is not a finding against the pull request"
        return [printable(x) for x in [f"{head}: {why}", *(f"note: {n}" for n in insp.notes)]]
    if not insp.check.completed:          # (refused, or the check's own error: the pull request's to mend)
        return [printable(x) for x in [f"{head}: {insp.blocked or insp.check.failure or 'the check did not run'}",
                                         *(f"note: {n}" for n in insp.notes)]]
    lines = [head, f"fingerprints: {counts_text(insp.check)}"]
    if len(insp.own) > 1:
        lines.append(f"own record files: {', '.join(own_name(p) for p in insp.own)} (several: the worker writes none "
                     "of them)")
    elif insp.own:
        lines.append(f"own record file: {own_name(insp.own[0])}")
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
    lines += [f"not read in full: {n}" for n in insp.incomplete]
    if insp.own_mismatch:
        lines.append(f"the record's kinds disagree with the check: {insp.own_mismatch}")
    lines.append(f'head = "{insp.head}"  # the value for `head =` in a kinds file written from this report')
    if insp.check.ok:
        lines.append("everything is classified")
    else:
        lines.append(f"not everything is classified: {insp.check.counts.get('unclassified', 0)} unclassified, "
                     f"{len(insp.check.problems)} problem(s)" if not insp.check.early else
                     "not everything is classified: the record files have problems, and the check reads none of them")
    return [printable(x) for x in lines]       # (the check's lines quote the tree)


def record_lines(number: int, rec: Record, head: str = "") -> list[str]:
    """What `fingerprints --kinds` prints: the record, the head of the pull request it is built for, its
    diff against the present file, and what it leaves."""
    lines = []
    if rec.path:
        what = ("removed (nothing is left for it to classify)" if rec.remove else
                f"{rec.sections} [[section]] entr{'ies' if rec.sections != 1 else 'y'}"
                + (f", [[roadmap]] entries for {', '.join(rec.roadmaps)}" if rec.roadmaps else ""))
        lines.append(f"#{number}: record {rec.path}: {what}")
    if head:
        lines.append(f'head = "{head}"  # the pull request\'s head this record is built for')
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
    if rec.refused and not rec.text:
        return lines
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


@contextmanager
def checkout_lock(cfg):
    """One run at a time fetches into the command's checkout, checks commits out there, adds and removes
    worktrees of it and pushes from them; the throwaway trees, clones of its objects, are each run's own."""
    path = workdir(cfg) / "content.lock"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def prune_trees(cfg, now: float | None = None) -> list[str]:
    """Remove from `trees/` what an earlier run left there more than `TREES_AGE` ago (a run killed in the
    middle leaves its throwaway tree, a check killed at its timeout its copy of the base); the names
    removed. An entry that is a link is unlinked, never followed."""
    trees, out = workdir(cfg) / "trees", []
    if trees.is_symlink() or not trees.is_dir():
        return out
    now = time.time() if now is None else now
    for entry in sorted(trees.iterdir()):
        try:
            if now - entry.lstat().st_mtime < TREES_AGE:
                continue
            if entry.is_symlink() or not entry.is_dir():
                entry.unlink()
            else:
                shutil.rmtree(entry)
            out.append(entry.name)
        except OSError:
            continue
    return out


def content_checkout(cfg) -> Path:
    """The command's checkout of the content repository at its main (`gitops.sync_checkout`)."""
    dest = workdir(cfg) / "content"
    gitops.sync_checkout(cfg.repositories.content, dest, cfg.project.branch)
    return dest


PULL_REFS = "refs/fprecords"            # where a run fetches a pull request's refs (never FETCH_HEAD)


def fetch_pull(root: Path, number: int, base_ref: str) -> tuple[str, str, str]:
    """(the head, GitHub's merge commit or '', the base branch's commit) of pull request #number, fetched
    into named refs of the checkout `root` (`PULL_REFS`: what one run fetches, another run cannot move
    under it). GitHub sometimes lists a pull request without refs/pull/N/head; the head is then its merge
    commit's second parent. Each commit the throwaway trees read is checked out once, the merge bases of
    the head and the base included (a merge reads their copy of every file both sides changed), so that
    a checkout that fetches blobs on demand holds them all."""
    def fetched(name: str) -> str:
        try:
            gitops.git(root, "fetch", "-q", "origin", f"+refs/pull/{number}/{name}:{PULL_REFS}/{number}/{name}")
        except gitops.GitError as exc:
            if "couldn't find remote ref" not in str(exc):
                raise
            return ""
        return gitops.git(root, "rev-parse", "--verify", f"{PULL_REFS}/{number}/{name}^{{commit}}").strip()
    head, merge = fetched("head"), fetched("merge")
    if not head:
        if not merge:
            raise gitops.GitError(f"pull request #{number} has neither refs/pull/{number}/head nor a merge commit")
        head = gitops.git(root, "rev-parse", "--verify", f"{merge}^2").strip()
    gitops.git(root, "fetch", "-q", "origin", f"+refs/heads/{base_ref}:refs/remotes/origin/{base_ref}")
    base = gitops.git(root, "rev-parse", "--verify", f"origin/{base_ref}^{{commit}}").strip()
    bases = gitops.git(root, "merge-base", "--all", head, base, check=False).split()
    for sha in dict.fromkeys(x for x in (merge, *bases, head, base) if x):
        gitops.git(root, "checkout", "-q", "--force", "--detach", sha)
    return head, merge, base


def current_merge(root: Path, merge: str, head: str, base: str) -> str:
    """GitHub's merge commit when it is the merge of `head` into `base`, the base branch's head as fetched
    now (its first parent `base`, its second `head`); else '': a merge made when the base was older is
    not what the base branch's merge gives now."""
    if not merge:
        return ""
    parents = gitops.git(root, "rev-list", "--parents", "-n", "1", merge, check=False).split()
    return merge if parents[1:] == [base, head] else ""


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


def open_tree(ctx, number: int, *, pr: dict | None = None) -> tuple[dict, Path, MergedTree]:
    """Pull request #number (`pr`: GitHub's object, read when not given) fetched, and the throwaway
    tree of its merge (not yet entered): GitHub's merge commit when it is the merge of the current head
    into the base branch's current head (`current_merge`), else the head merged into the base branch as
    fetched now. Every form of the command reads its merge so: the listing a report prints is the one a
    record is built from. Throwaway trees older than a day are removed first (`prune_trees`)."""
    pr = pr or pull(ctx, number)
    base_ref = str((pr.get("base") or {}).get("ref") or ctx.cfg.project.branch)
    with checkout_lock(ctx.cfg):
        prune_trees(ctx.cfg)
        root = content_checkout(ctx.cfg)
        head, merge, base = fetch_pull(root, number, base_ref)
        merge = current_merge(root, merge, head, base)
    tree = MergedTree(root, checker_ref(ctx.cfg), merge=merge, head=head, base=base, work=workdir(ctx.cfg) / "trees",
                      base_name=base_ref)
    return pr, root, tree


def report(ctx, number: int, as_json: bool = False, out=print) -> int:
    """`fingerprints --pr N`: exit 0 when nothing is unclassified and there is no problem, 1 otherwise
    (a conflict with the base, a problem of the pull request that keeps the check from reading it,
    included), 2 when the check, or this reader, could not do its part."""
    out = terminal(out)
    _pr, _root, tree = open_tree(ctx, number)
    with tree:
        insp = inspect(tree)
    if as_json:
        out(json.dumps({"pr": number, **insp.to_dict()}, indent=1))
    else:
        for line in report_lines(number, insp):
            out(line)
    if insp.failure or insp.unavailable:
        return 2
    return 0 if insp.ok and not insp.incomplete else 1


def sweep(ctx, numbers: list[int], as_json: bool = False, out=print) -> int:
    """`fingerprints --prs N,M,...`: one line (or one JSON object) a pull request, from one run of the
    check each; exit 2 when a check could not be made, else 1 when one is not clean, else 0. Whatever
    goes wrong with one pull request is its line, and the next is read."""
    out = terminal(out)
    worst, rows = 0, []
    for number in numbers:
        check = FingerprintCheck()
        try:
            _pr, _root, tree = open_tree(ctx, number)
            with tree:
                check = tree.run()
                row = {"pr": number, "head": tree.head, "base": tree.base, "merge": tree.merge, "own": tree.own,
                       "counts": check.counts, "early": check.early, "problems": len(check.problems),
                       "conflict": tree.conflict, "refused": tree.refused or check.error
                       or (forged_text(check) if check.forged else ""),
                       "failure": check.failure or tree.failure, "unavailable": check.unavailable or tree.unavailable,
                       "incomplete": check.incomplete, "classified": check.ok and not check.incomplete,
                       "unlinked": len(tree.unlinked)}
        except Exception as exc:  # noqa: BLE001 - one pull request's failure is its own line
            row = {"pr": number, "failure": f"{type(exc).__name__}: {(str(exc).splitlines() or [''])[0][:200]}",
                   "classified": False}
        rows.append(row)
        failed = row.get("failure") or row.get("unavailable")
        worst = max(worst, 2 if failed else 0 if row["classified"] else 1)
        if as_json:
            continue
        links = f"; {row['unlinked']} link(s) of its tree that leave it removed first" if row.get("unlinked") else ""
        if row.get("conflict") or row.get("refused"):
            out(f"#{number}: {row.get('conflict') or row.get('refused')}{links}")
        elif failed:
            out(f"#{number}: not checked: {failed}{links}")
        else:
            how = f"GitHub's merge commit {row['merge'][:7]}" if row["merge"] else "merged here"
            out(f"#{number}: against {row['base'][:7]} ({how}): {counts_text(check)}; own record file: "
                + (", ".join(own_name(p) for p in row["own"]) or "none")
                + (f"; not read in full: {row['incomplete'][0]}" if row["incomplete"] else "")
                + links)
    if as_json:
        out(json.dumps(rows, indent=1))
    return worst


def write_template(ctx, number: int, path: Path, out=print) -> int:
    """`fingerprints --pr N --template FILE`: the kinds file `template_text` makes of the merge the report
    reads, written to the new file `path` (an existing one is never overwritten). Exit 0 when written, or
    when nothing is unclassified (nothing written); 1 when the check's output was not read in full or a
    problem of the pull request keeps it from being read; 2 when the check could not be made."""
    out = terminal(out)
    path = Path(path)
    if path.exists() or path.is_symlink():
        out(f"#{number}: {path} exists: the template is written to a new file only")
        return 2
    _pr, _root, tree = open_tree(ctx, number)
    with tree:
        insp = inspect(tree)
    if not insp.completed:
        for line in report_lines(number, insp):
            out(line)
        return 2 if insp.failure or insp.unavailable else 1
    for note in insp.notes:
        out(f"note: {note}")
    if insp.incomplete:
        out(f"#{number}: no template: the check's output was not read in full ({insp.incomplete[0]})")
        return 1
    left = [t for t in insp.transitions if t.state == UNCLASSIFIED]
    if not left:
        out(f"#{number}: nothing is unclassified; no template written")
        return 0
    with open(path, "x", encoding="utf-8") as handle:
        handle.write(template_text(number, insp))
    roadmaps = len({t.roadmap for t in left})
    out(f"#{number}: template {path}: {len(left)} [[section]] entr{'ies' if len(left) != 1 else 'y'} of {roadmaps} "
        f"roadmap{'s' if roadmaps != 1 else ''}, each kind empty; give each its kind, then "
        f"`fingerprints --pr {number} --kinds {path}`")
    return 0


def record(ctx, number: int, kinds_text: str, *, kinds_name: str = "the kinds file", note: str = "",
           roadmap_entries: str = "", partial: bool = False, write: bool = False, out=print) -> int:
    """`fingerprints --pr N --kinds FILE`: the record of the merge the report reads (`open_tree`), built
    from the kinds file (`build`) and printed with its diff. With `write`: refused
    unless the worker may push (`push_refusal`) and no review or gate round of the pull request is under
    way; a record the branch already holds is not pushed again; otherwise the record is committed in a
    worktree at the head that was read (`push_record`), the check is run again on the merge of that commit
    with the base, and only when it reports no problem and nothing unclassified (or `partial`) is the
    commit pushed, with a lease on that head (`gitops.push`). A head that moved is "run again", never a
    force. Exit 0 when the record leaves nothing unclassified and is (or would be) written, 1 when it is
    refused or leaves transitions unclassified, 2 on a kinds file in error or a check that could not be
    made."""
    out = terminal(out)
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
    _pr, root, tree = open_tree(ctx, number, pr=pr)
    with tree:
        insp = inspect(tree)
        if not insp.completed:
            for line in report_lines(number, insp):
                out(line)
            return 2 if insp.failure or insp.unavailable else 1
        errors = kinds_errors(kinds, insp.transitions, kinds_name)
        if errors:
            for line in [*(f"note: {n}" for n in insp.notes), *errors]:
                out(line)
            return 2
        rec = build(tree, insp, kinds, note=note, roadmap_entries=roadmap_entries, partial=partial)
    if rec.errors:
        for line in [*(f"note: {n}" for n in insp.notes), *rec.errors]:
            out(line)
        return 2
    for line in [*(f"note: {n}" for n in insp.notes), *record_lines(number, rec, insp.head)]:
        out(line)
    if rec.refused:
        return 1
    done = 0 if not rec.remaining else 1
    if not write or not rec.path:
        return done
    if not rec.remove and rec.text == rec.old:
        out(f"#{number}: nothing to push: {rec.path} on the branch already reads so")
        return done
    if insp.head != str((pr.get("head") or {}).get("sha") or ""):
        out(f"#{number}: not pushed: the pull request moved from {str(pr['head'].get('sha'))[:7]} to {insp.head[:7]} "
            "while it was read; run the command again")
        return 1
    with checkout_lock(cfg):
        return push_record(ctx, number, pr, root, insp, rec, partial, out) or done


def push_record(ctx, number: int, pr: dict, root: Path, insp: Inspection, rec: Record, partial: bool, out) -> int:
    """The record committed on the head in a worktree of the command's checkout of its own, checked again on
    its merge with the base, and pushed with a lease on the head (`record`); 0 when pushed, 1 otherwise. The
    file is written or removed inside the worktree (`write_inside`) and staged as a literal pathspec, and the
    commit must change that one path and nothing else."""
    branch = str(pr["head"].get("ref") or "")
    head_repo = str(((pr["head"].get("repo") or {}).get("full_name")) or "")
    if not branch or not head_repo:
        out(f"#{number}: not pushed: its branch cannot be named (a deleted fork?)")
        return 1
    (workdir(ctx.cfg) / "worktrees").mkdir(parents=True, exist_ok=True)
    gitops.git(root, "worktree", "prune", check=False)
    holder = Path(tempfile.mkdtemp(prefix=f"{number}-", dir=workdir(ctx.cfg) / "worktrees"))
    wt = holder / "tree"
    gitops.git(root, "worktree", "add", "-q", "--detach", str(wt), insp.head)
    try:
        try:
            write_inside(wt, rec.path, None if rec.remove else rec.text.encode("utf-8"))
        except (UnsafePath, OSError) as exc:
            out(f"#{number}: not pushed: {rec.path} cannot be written inside the pull request's tree ({exc})")
            return 1
        gitops.git(wt, "--literal-pathspecs", "add", "-A", "--", rec.path)
        if not gitops.git(wt, "diff", "--cached", "--name-only", "-z", check=False).strip("\0"):
            out(f"#{number}: nothing to push: {rec.path} on the branch already reads so")
            return 0
        gitops.git(wt, *gitops.identity(ctx.operator or "tauceti-roadmap-worker"), "commit", "-q", "-m", MESSAGE)
        new = gitops.git(wt, "rev-parse", "HEAD").strip()
        changed = [x for x in gitops.git(wt, "diff", "--name-only", "-z", insp.head, new).split("\0") if x]
        if changed != [rec.path]:
            out(f"#{number}: not pushed: the commit changes {changed!r}, not {rec.path!r} alone")
            return 1
        with MergedTree(root, checker_ref(ctx.cfg), head=new, base=insp.base, work=workdir(ctx.cfg) / "trees",
                        base_name=str((pr.get("base") or {}).get("ref") or "")) as again:
            check = again.run()
        unclassified = check.counts.get("unclassified", 0)
        if (not check.completed or check.early or check.problems or check.incomplete or again.refused
                or (unclassified and not partial)):
            why = (again.conflict or again.refused or check.failure or check.error or check.forged or check.unavailable
                   or "; ".join(check.problems[:3] or check.incomplete[:1])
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
        shutil.rmtree(holder, ignore_errors=True)
