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
    error: str = ""                     # the check's own error, on a tree it cannot read (a goal that fails)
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
        return self.ran and not self.failure and not self.error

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
        elif m := SUMMARY.match(line):           # (the last summary decides: the check prints its own last)
            summary, check.early = True, False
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
        raise UnsafePath(f"{relative!r} is not a path inside the tree")
    path = Path(tree)
    for n, part in enumerate(parts, 1):
        path = path / part
        try:
            mode = os.lstat(path).st_mode
        except FileNotFoundError:
            return Path(tree, *parts)
        where = "/".join(parts[:n])
        if stat.S_ISLNK(mode):
            raise UnsafePath(f"{where} is a symbolic link")
        if n < len(parts) and not stat.S_ISDIR(mode):
            raise UnsafePath(f"{where} is not a directory")
        if n == len(parts) and not stat.S_ISREG(mode):
            raise UnsafePath(f"{where} is not a regular file")
    return path


def read_inside(tree: Path, relative: str) -> bytes | None:
    """The bytes of the regular file `relative` of `tree` (`inside`), opened without following a link;
    None when it does not exist."""
    path = inside(tree, relative)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as handle:
        return handle.read()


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
    """git's output as it printed it (`sections._must` strips it), bytes that are not UTF-8 kept as the
    file system's own escapes; GitFailed when git fails."""
    out = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, encoding="utf-8",
                         errors="surrogateescape", timeout=120)
    if out.returncode:
        raise sections.GitFailed(out.stderr.strip()[:200] or f"git {args[0]} exited {out.returncode}")
    return out.stdout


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
    return {"120000": "symbolic link", "160000": "submodule", "040000": "folder"}.get(mode, f"entry of mode {mode}")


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
    since a write there could land outside the tree, and what it should be is a person's decision."""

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
            return (f"`{path}` is {what} in the pull request's tree, not {wanted}: nothing is read or written "
                    "through it, and what it should be is a person's decision")
        folders = tree_entries(self.root, self.head, "goals", RECORDS)
        for path in ("goals", RECORDS):
            if path in folders and folders[path] != "040000":
                return said(path, f"a {mode_name(folders[path])}", "a folder")
        for path in self.own:
            if at_head[path] not in REGULAR:
                return said(path, f"a {mode_name(at_head[path])}", "a record file")
            folder, _sep, name = path.rpartition("/")
            if folder != RECORDS or not FILE_NAME.fullmatch(name):
                return (f"{path!r} is not a name the check takes for a record file ({RECORDS}/NAME.toml, NAME of "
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
        saved: dict[str, bytes | None] = {}
        try:
            for path, text in (files or {}).items():
                if not path.startswith(f"{RECORDS}/") or path == FOLDER_README:
                    raise UnsafePath(f"{path!r} is not a record's place")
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
    incomplete: list[str] = field(default_factory=list)    # why the check's output was not read in full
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


def listing(tree: MergedTree, clear: dict[str, None], first: FingerprintCheck
            ) -> tuple[dict[tuple, Transition], str, list[str]]:
    """Every transition `first` (a run with the pull request's own record files set aside: `clear`)
    leaves unclassified, by (key, from_fp, to_fp); '' or why they could not all be listed; why a run's
    output was not read in full. The check lists ten a roadmap: while it hides some, it runs again with
    those listed so far classified by a scratch record of the throwaway tree (`LISTING_NAME`, written
    inside the tree as every record is, `MergedTree.run`), which lists the next ten. Nothing that scratch
    record says is read as a classification. The transitions listed must number what the check counts,
    in all and roadmap by roadmap."""
    found = {t.transition: t for t in first.transitions}
    hidden, runs, partial = dict(first.hidden), 1, []
    name = next(f"{RECORDS}/{n}{LISTING_NAME}" for n in ("", *range(2, 100))
                if f"{RECORDS}/{n}{LISTING_NAME}" not in tree.main_records)
    rule = first.fp_rule
    while hidden:
        if runs >= LISTING_RUNS or not rule:
            return found, f"the check lists ten transitions a roadmap a run, and {runs} runs did not list them all", []
        scratch = [{"key": k, "from_fp": a, "to_fp": b, "fp_rule": rule, "kind": "editorial"} for k, a, b in found]
        more = tree.run({**clear, name: render(scratch, [])})
        runs += 1
        if not more.completed or more.early:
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


def section_entries_of(record: dict) -> list[dict]:
    """The `[[section]]` entries of a record that the check reads (every one of a record it found no
    problem in), each with its note when that is text; ValueError, KeyError or TypeError otherwise."""
    entries = record.get("section") or []
    if not isinstance(entries, list):
        raise TypeError("`section` is not an array of tables")
    return [{**{k: e[k] for k in ("key", "from_fp", "to_fp", "fp_rule", "kind")},
             **({"note": e["note"]} if isinstance(e.get("note"), str) else {})} for e in entries]


def inspect(tree: MergedTree) -> Inspection:
    """The merge in `tree` read: the check as it stands, then with the pull request's own record files
    set aside and every transition listed (`listing`), each with the state the check gives it, read from
    the own record file's entries for which the check's output gives positive evidence (`own_entries`),
    and only when those states agree with the check's counts (else none is: `own_mismatch`)."""
    out = Inspection(head=tree.head, base=tree.base, merge=tree.merge, failure=tree.failure, conflict=tree.conflict,
                     unavailable=tree.unavailable, blocked=tree.refused, own=list(tree.own),
                     main_records=set(tree.main_records))
    if tree.unlinked:
        out.notes.append("links of the pull request's tree that leave it were removed before the check ran: "
                         + ", ".join(tree.unlinked[:5]) + (" and more" if len(tree.unlinked) > 5 else ""))
    if not tree.ready:
        return out
    out.check = tree.run()
    if out.check.error:
        out.blocked = f"the check stops with an error of its own: {out.check.error}"
        return out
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
    if opened.error:
        out.blocked = f"the check stops with an error of its own: {opened.error}"
        return out
    if not opened.completed:
        out.failure = opened.failure or "the check did not run with the record files of the pull request set aside"
        return out
    if opened.early:
        out.blocked = ("with the pull request's own record files set aside the check still stops at problems with the "
                       "record files (" + "; ".join(opened.problems[:3]) + "): no transition can be listed")
        return out
    found, why, partial = listing(tree, clear, opened)
    if why:
        out.failure = f"the transitions could not all be listed: {why}"
        return out
    out.incomplete = list(dict.fromkeys(out.check.incomplete + opened.incomplete + partial))
    out.main_kinds = (opened.counts.get("editorial", 0), opened.counts.get("strengthened", 0))
    out.by_main = sum(out.main_kinds)
    out.suggested, out.fp_rule = opened.suggested, opened.fp_rule
    for t in found.values():
        t.fp_rule = opened.entries.get(t.transition) or opened.fp_rule
    out.transitions = sorted(found.values(), key=lambda t: (t.roadmap, t.file, t.line, t.transition))
    if out.own_record.get("roadmap") and not out.check.early and not out.incomplete:
        # (a [[roadmap]] entry matches when the check, with only the record's [[section]] entries in place,
        # prints for its roadmap the digest and count the entry has: nothing less counts)
        # (only entries of a listed transition: the others would print the record's own strings back)
        try:
            listed = {t.transition for t in out.transitions}
            only = [e for e in section_entries_of(out.own_record) if (e["key"], e["from_fp"], e["to_fp"]) in listed]
            probe = tree.run({out.own[0]: render(only, [])}) if only else opened
        except (ValueError, KeyError, TypeError) as exc:
            probe = FingerprintCheck(ran=True,
                                     failure=f"the record's [[section]] entries could not be set alone: {exc}")
        if probe.completed and not probe.early and not probe.incomplete:
            out.probed = dict(probe.roadmaps)
        else:
            out.incomplete += probe.incomplete or [probe.failure or probe.error or "the check of the record's "
                                                   "[[section]] entries alone stopped at problems"]
    own = own_entries(out)
    for t in out.transitions:
        if out.check.early:
            continue
        if t.transition in own.sections:
            t.state = own.sections[t.transition]["kind"]
        elif t.roadmap in own.roadmaps and t.transition not in own.named:
            t.state = own.roadmaps[t.roadmap]["kind"]
    if len(out.own) > 1:
        out.notes.append("with several record files of its own the states are read from none of them")
    elif not out.check.early:
        c = out.check.counts
        read = tuple(sum(1 for t in out.transitions if t.state == k) for k in (*KINDS, UNCLASSIFIED))
        said = (c.get("editorial", 0) - out.main_kinds[0], c.get("strengthened", 0) - out.main_kinds[1],
                c.get("unclassified", 0))
        if read != said:
            out.own_mismatch = (f"the record's entries read here give {read[0]} editorial, {read[1]} strengthened and "
                                f"{read[2]} unclassified, the check {said[0]}, {said[1]} and {said[2]}: none of its "
                                "kinds is carried")
            for t in out.transitions:
                t.state = UNCLASSIFIED
    return out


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


def own_entries(insp: Inspection) -> OwnEntries:
    """The own record file's entries whose kind the check's output gives positive evidence for. A
    `[[section]]` entry: its (key, from_fp, to_fp) is a transition the check listed, under the rule it
    printed, and every entry of the record for that transition has that one kind (entries with two
    kinds classify nothing, as the check reads them). A `[[roadmap]]` entry: the check, run with only
    the record's `[[section]]` entries in place, printed for its roadmap exactly its digest and count
    (`Inspection.probed`), the output was read in full, and no entry of that digest gives another kind.
    Nothing is carried when the states read so disagree with the check's counts (`own_mismatch`). Every
    other entry is dropped, with why; a value that is not of its type is dropped, never read."""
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
            out.dropped.append(f"a [[section]] entry whose key or fingerprints are not text ({e.get('key')!r})")
            continue
        what = f"[[section]] {triple[0]} {triple[1]} → {triple[2]}"
        if not _count(rule) or (insp.fp_rule and rule != insp.fp_rule):
            out.dropped.append(f"{what}: of fingerprint rule {rule!r}, not {insp.fp_rule}")
            continue
        out.named.add(triple)
        groups.setdefault(triple, []).append(e)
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
            out.sections[triple] = _carried(out, what, entries[0])
    bulk: dict[tuple, list[dict]] = {}
    for e in listed["roadmap"]:
        if not isinstance(e, dict):
            out.dropped.append("a [[roadmap]] entry that is not a table")
            continue
        if not _text(e.get("roadmap"), e.get("digest")) or not _count(e.get("sections")):
            out.dropped.append(f"a [[roadmap]] entry whose roadmap, digest or count is not of its type "
                               f"({e.get('roadmap')!r})")
            continue
        bulk.setdefault((e["roadmap"], e["digest"]), []).append(e)
    for (roadmap, digest), entries in bulk.items():
        what, kinds = f"[[roadmap]] {roadmap}", [e.get("kind") for e in entries]
        if any(k not in KINDS for k in kinds):
            out.dropped.append(f"{what}: its kind {next(k for k in kinds if k not in KINDS)!r} is neither of the two")
        elif len(set(kinds)) > 1:
            out.dropped.append(f"{what}: classified both editorial and strengthened in the record, which the check "
                               "reads as unclassified")
        elif insp.check.early:
            out.dropped.append(f"{what}: whether its digest still matches is not known (the check stopped at problems "
                               "with the record files)")
        elif insp.incomplete:
            out.dropped.append(f"{what}: not carried, the check's output was not read in full ({insp.incomplete[0]})")
        elif roadmap not in roadmaps or insp.probed.get(roadmap) != (digest, entries[0]["sections"]):
            out.dropped.append(f"{what}: its digest no longer matches the roadmap's transitions (the check printed "
                               "no such digest for them)")
        elif roadmap in out.roadmaps:
            out.dropped.append(f"{what}: a second entry for the roadmap")
        else:
            out.roadmaps[roadmap] = _carried(out, what, entries[0])
    return out


# --- the kinds a person or an agent supplies --------------------------------------------------------

@dataclass
class Kinds:
    """A kinds file: `[[section]] key = "Name.2.2"` and `[[roadmap]] roadmap = "Name"`, each with `kind`
    (editorial or strengthened) and optionally `note`. A `[[section]]` entry may also give `from_fp` and
    `to_fp` (both; and `fp_rule`, the check's rule), which bind it to that one transition of its key, as
    the entries the check suggests are bound: a key can have two transitions. A `[[roadmap]]` entry gives
    the kind of every transition of the roadmap that no `[[section]]` entry of the file names. Each entry
    is kept with its line: name -> (kind, note, line)."""
    sections: dict[str, tuple[str, str, int]] = field(default_factory=dict)
    roadmaps: dict[str, tuple[str, str, int]] = field(default_factory=dict)
    transitions: dict[tuple, tuple[str, str, int]] = field(default_factory=dict)    # (key, from_fp, to_fp) -> ...
    rules: dict[tuple, tuple[object, int]] = field(default_factory=dict)            # ... -> (its fp_rule, line)

    def named(self, t: Transition) -> bool:
        """Whether a `[[section]]` entry of the file names the transition `t`."""
        return t.transition in self.transitions or t.key in self.sections

    def given(self, t: Transition) -> tuple[str, str, int] | None:
        """The (kind, note, line) the file gives `t`: its own transition's entry, else its key's, else its
        roadmap's; None."""
        return self.transitions.get(t.transition) or self.sections.get(t.key) or self.roadmaps.get(t.roadmap)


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
            known = {label, "kind", "note", *(("from_fp", "to_fp", "fp_rule") if table == "section" else ())}
            for key in sorted(set(entry) - known):
                errors.append(f"{name}, line {line(key)}: unknown key `{key}` in [[{table}]] (it takes "
                              + ", ".join(sorted(known - {"note"})) + " and note)")
                bad = True
            value, kind, note = entry.get(label), entry.get("kind"), entry.get("note", "")
            fps = (entry.get("from_fp"), entry.get("to_fp")) if table == "section" else (None, None)
            if fps != (None, None) and not (_text(*fps) and all(re.fullmatch(r"[0-9a-f]+", f) for f in fps)):
                errors.append(f"{name}, line {line('from_fp' if 'from_fp' in entry else 'to_fp')}: from_fp and to_fp "
                              "come together, each the hex digits of a fingerprint")
                bad = True
            if "fp_rule" in entry and fps == (None, None):
                errors.append(f"{name}, line {line('fp_rule')}: fp_rule goes with from_fp and to_fp")
                bad = True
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
            place, named = (out.transitions, (value, *fps)) if fps != (None, None) else (store, value)
            if named in place:
                errors.append(f"{name}, line {at}: `{' '.join(named) if isinstance(named, tuple) else named}` is "
                              f"named twice (also on line {place[named][2]})")
                continue
            place[named] = (kind, note, at)
            if "fp_rule" in entry:
                out.rules[named] = (entry["fp_rule"], line("fp_rule"))
    return out, errors


def kinds_errors(kinds: Kinds, transitions: list[Transition], name: str = "the kinds file") -> list[str]:
    """The kinds file's entries that name nothing of this pull request: a key or a roadmap with no
    transition that main's record files leave open."""
    keys, roadmaps = {t.key for t in transitions}, {t.roadmap for t in transitions}
    rules = {t.transition: t.fp_rule for t in transitions}
    out = [f"{name}, line {line}: `{key}` is not a unit whose fingerprint this pull request changes (or a record "
           "file main has classifies its change)" for key, (_k, _n, line) in kinds.sections.items() if key not in keys]
    out += [f"{name}, line {line}: `{' '.join(named)}` is not a transition of this pull request (or a record file "
            "main has classifies it)" for named, (_k, _n, line) in kinds.transitions.items() if named not in rules]
    out += [f"{name}, line {line}: fp_rule {rule!r} is not the check's rule ({rules[named]}) for `{named[0]}`"
            for named, (rule, line) in kinds.rules.items() if named in rules and rule != rules[named]]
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
    the kinds file's `[[section]]` for that transition, for its key, its `[[roadmap]]` for its roadmap,
    the own record file's entries the check's output gives evidence for (`own_entries`); none otherwise.
    A note goes with a kind: the kinds file's, else `note`, else the own file's for the same kind. An
    entry of the own file that classifies nothing any more is dropped. `[[section]]` entries, except for
    the roadmaps `roadmap_entries` names whose transitions left to such an entry (those no `[[section]]`
    entry of the kinds file or of the own file names) all have one kind: their digest is the one the
    check prints with the `[[section]]` entries in place. A record that leaves transitions unclassified
    is written only with `partial`; one with no entry removes the own file. Finally the check runs with
    the record in place (`check`), and must read in it exactly the kinds written. Nothing is written when
    the check's output was not read in full, or did not agree with the states read from the own record
    (`Inspection.incomplete`, `own_mismatch`)."""
    rec = Record(old=insp.own_text)
    if not insp.completed:
        rec.refused = insp.failure or insp.conflict or insp.unavailable or insp.blocked or "the check did not complete"
        return rec
    if len(insp.own) > 1:
        rec.refused = (f"the pull request has {len(insp.own)} record files of its own ({', '.join(insp.own)}): "
                       "which one stands is a person's decision; nothing written")
        return rec
    if insp.incomplete or insp.own_mismatch:
        why = [x for x in (*insp.incomplete, insp.own_mismatch) if x]
        rec.refused = f"the check's output was not read in full or did not cross-check ({'; '.join(why[:2])}): " \
                      "nothing is written"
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
    if not rec.check.completed:
        rec.refused = f"the check of the merge with this record did not complete: {rec.check.failure}"
    elif rec.check.early or rec.check.problems:
        rec.refused = "the check reports problems with this record: " + "; ".join(rec.check.problems[:3])
    elif rec.check.incomplete:
        rec.refused = f"the check of the merge with this record was not read in full ({rec.check.incomplete[0]})"
    else:
        c = rec.check.counts
        wanted = tuple(sum(1 for v in chosen.values() if v[0] == k) + made for k, made in zip(KINDS, insp.main_kinds))
        said = (c.get("editorial", 0), c.get("strengthened", 0))
        if said != wanted or c.get("unclassified", 0) != len(rec.remaining):
            rec.refused = (f"the check reads {said[0]} editorial, {said[1]} strengthened and "
                           f"{c.get('unclassified', 0)} unclassified with this record, not the {wanted[0]}, "
                           f"{wanted[1]} and {len(rec.remaining)} it was built to give; nothing written")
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
    if insp.conflict or insp.unavailable or insp.failure:
        why = insp.conflict or insp.unavailable or f"the check itself failed ({insp.failure}); nothing was " \
              "checked, and this is not a finding against the pull request"
        return [f"{head}: {why}"] + [f"note: {n}" for n in insp.notes]
    if not insp.check.completed:          # (refused, or the check's own error: the pull request's to mend)
        return [f"{head}: {insp.blocked or insp.check.failure or 'the check did not run'}"]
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
    lines += [f"not read in full: {n}" for n in insp.incomplete]
    if insp.own_mismatch:
        lines.append(f"the record's kinds disagree with the check: {insp.own_mismatch}")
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


def open_tree(ctx, number: int, *, local: bool, pr: dict | None = None) -> tuple[dict, Path, MergedTree]:
    """Pull request #number (`pr`: GitHub's object, read when not given) fetched, and the throwaway
    tree of its merge (not yet entered): GitHub's merge commit when it is the merge of the current head
    into the base branch's current head (`current_merge`) and `local` is False, else the head merged into
    the base branch as fetched now. Throwaway trees older than a day are removed first (`prune_trees`)."""
    pr = pr or pull(ctx, number)
    base_ref = str((pr.get("base") or {}).get("ref") or ctx.cfg.project.branch)
    with checkout_lock(ctx.cfg):
        prune_trees(ctx.cfg)
        root = content_checkout(ctx.cfg)
        head, merge, base = fetch_pull(root, number, base_ref)
        merge = "" if local else current_merge(root, merge, head, base)
    tree = MergedTree(root, checker_ref(ctx.cfg), merge=merge, head=head, base=base, work=workdir(ctx.cfg) / "trees",
                      base_name=base_ref)
    return pr, root, tree


def report(ctx, number: int, as_json: bool = False, out=print) -> int:
    """`fingerprints --pr N`: exit 0 when nothing is unclassified and there is no problem, 1 otherwise
    (a conflict with the base, a problem of the pull request that keeps the check from reading it,
    included), 2 when the check, or this reader, could not do its part."""
    _pr, _root, tree = open_tree(ctx, number, local=False)
    with tree:
        insp = inspect(tree)
    if as_json:
        out(json.dumps({"pr": number, **insp.to_dict()}, indent=1, ensure_ascii=False))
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
    worst, rows = 0, []
    for number in numbers:
        check = FingerprintCheck()
        try:
            _pr, _root, tree = open_tree(ctx, number, local=False)
            with tree:
                check = tree.run()
                row = {"pr": number, "head": tree.head, "base": tree.base, "merge": tree.merge, "own": tree.own,
                       "counts": check.counts, "early": check.early, "problems": len(check.problems),
                       "conflict": tree.conflict, "refused": tree.refused or check.error,
                       "failure": check.failure or tree.failure, "unavailable": check.unavailable or tree.unavailable,
                       "incomplete": check.incomplete, "classified": check.ok and not check.incomplete}
        except Exception as exc:  # noqa: BLE001 - one pull request's failure is its own line
            row = {"pr": number, "failure": f"{type(exc).__name__}: {(str(exc).splitlines() or [''])[0][:200]}",
                   "classified": False}
        rows.append(row)
        failed = row.get("failure") or row.get("unavailable")
        worst = max(worst, 2 if failed else 0 if row["classified"] else 1)
        if as_json:
            continue
        if row.get("conflict") or row.get("refused"):
            out(f"#{number}: {row.get('conflict') or row.get('refused')}")
        elif failed:
            out(f"#{number}: not checked: {failed}")
        else:
            how = f"GitHub's merge commit {row['merge'][:7]}" if row["merge"] else "merged here"
            out(f"#{number}: against {row['base'][:7]} ({how}): {counts_text(check)}; own record file: "
                + (", ".join(row["own"]) or "none")
                + (f"; not read in full: {row['incomplete'][0]}" if row["incomplete"] else ""))
    if as_json:
        out(json.dumps(rows, indent=1, ensure_ascii=False))
    return worst


def record(ctx, number: int, kinds_text: str, *, kinds_name: str = "the kinds file", note: str = "",
           roadmap_entries: str = "", partial: bool = False, write: bool = False, out=print) -> int:
    """`fingerprints --pr N --kinds FILE`: the record of the merge of the head with the base branch as
    fetched now, built from the kinds file (`build`) and printed with its diff. With `write`: refused
    unless the worker may push (`push_refusal`) and no review or gate round of the pull request is under
    way; a record the branch already holds is not pushed again; otherwise the record is committed in a
    worktree at the head that was read (`push_record`), the check is run again on the merge of that commit
    with the base, and only when it reports no problem and nothing unclassified (or `partial`) is the
    commit pushed, with a lease on that head (`gitops.push`). A head that moved is "run again", never a
    force. Exit 0 when the record leaves nothing unclassified and is (or would be) written, 1 when it is
    refused or leaves transitions unclassified, 2 on a kinds file in error or a check that could not be
    made."""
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
            return 2 if insp.failure or insp.unavailable else 1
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
            why = (again.conflict or again.refused or check.failure or check.error or check.unavailable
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
