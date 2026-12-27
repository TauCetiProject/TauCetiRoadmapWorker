"""The content repository's check of the needs its READMEs state section by section.

`.github/scripts/check_sections.py [--base REV] --roadmap NAME`, run from the root of a content
checkout, prints one line per finding (`CYCLE:`, `UNRESOLVED:`, `HELD:`, `NO-NEEDS:`,
`UNSECTIONED:`) and exits 1 on errors; with `--base` it reports only what is new relative to REV,
and a README that REV does not have is held to every kind. The worker runs the copy the checkout
carries (or the trusted branch's, below): a checkout without one is not checked (`SectionCheck.ran` False), and a run that crashes or
outlives `TIMEOUT` is a failure of the check (`SectionCheck.failure`), never a finding against the
roadmap.

A tree whose scripts are not to be trusted (the head of a pull request under review) is checked with
`checker`, a ref of the trusted branch: the script and its sibling modules come from there, written
over the scripts directory of a throwaway clone of the tree, so that nothing the tree proposes under
`.github/scripts/` runs (`check_tree`).

`check_tree` checks a roadmap in a checkout or worktree of the content repository; `check_overlay`
checks a README that lives elsewhere (a package on the board) by writing it into a throwaway clone
of a content checkout, at the roadmap's place, and checking it against that clone's head.

The script resolves a cited roadmap among the READMEs of the tree it runs in, so a roadmap that only
an open pull request adds is, there, a name no roadmap has. Both take `suppliers` (roadmap ->
`Supplier`: its README at the head of the open pull request the merge order records as adding it,
`overlaps.added_suppliers`). The check runs first as it always did, without them; only when that run
prints `<Name> ...: no roadmap has that name` for a name `suppliers` has does it run again, with the
READMEs of exactly those roadmaps written into the throwaway clone it runs in (`with_suppliers`,
`add_readmes`). A roadmap the README does not cite, by the script's own reading, never enters the
tree checked. A citation of such a roadmap is checked, section by section, against the README that
pull request proposes, as it will read once that pull request merges first: a section that README
does not have stays UNRESOLVED, and so does a name that neither the tree nor an open pull request
has; a cycle through a supplier's sections is a CYCLE. The suppliers are in the tree checked, not at
the base, and the check is scoped to the roadmap: a line about a supplier's own sections is not
reported. A supplier is left out, and its citations stay unresolved, when its README is larger than
`MAX_SUPPLIER_BYTES`, when it comes after the first `MAX_SUPPLIERS`, when its README cannot be read,
and when the check does not complete with it (the script stops on it, or runs out of time): a
supplier never fails the check of a roadmap, and the runs it can cost are bounded (three besides the
first, `with_suppliers`). The result names the suppliers read and those left out, with why in fixed
words that carry nothing of the script's output (`SectionCheck.suppliers`, `SectionCheck.left_out`).

The script takes a roadmap by id, by directory name or by path. A name that more than one roadmap
answers to (a roadmap whose directory has the name of an archived one's, which keeps another id) it
refuses as ambiguous; the worker then runs it once more with the path of the roadmap's folder in
the tree, which only that roadmap has (`run`, `ambiguous`, `directory`).
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath

from .board import NAME_RE

SCRIPT = ".github/scripts/check_sections.py"
TIMEOUT = 300           # seconds; the check takes about 30 s on the full tree
BLOCKING = ("CYCLE", "UNRESOLVED", "HELD")
NEW_ROADMAP = ("NO-NEEDS", "UNSECTIONED")      # blocking only for a roadmap that is not on main yet
LINE = re.compile(r"^(?P<kind>CYCLE|UNRESOLVED|HELD|NO-NEEDS|UNSECTIONED):")
TRACEBACK = "Traceback (most recent call last)"
USAGE = 2               # the script's exit status when it refuses its arguments
# What the script says of a name more than one roadmap answers to (`roadmap_ids.Unresolved`), before it
# lists them and asks for "the id or the path of the one meant".
AMBIGUOUS = " is ambiguous: it names "
UNAVAILABLE = f"the section check is unavailable in this checkout (it has no `{SCRIPT}`)"
OFF = "the section check is turned off on this worker (`[gates] require_section_check = false`)"
# The commits the check makes for itself: under an identity of their own, unsigned, with no hook run.
IDENTITY = ("-c", "user.name=section-check", "-c", "user.email=section-check@invalid", "-c", "commit.gpgsign=false")
COMMIT = (*IDENTITY, "commit", "-q", "--no-verify")
MAX_SUPPLIERS = 32                 # roadmaps of open pull requests written into one check (a roadmap cites 8)
MAX_SUPPLIER_BYTES = 4_000_000     # a supplier's README larger than this is not read (main's largest: under 2 MB)
# Why a supplier is left out, in fixed words: a note is published (the review's gate document, an agent's
# report), so it never carries the script's output, a path of this host, or a second line.
TOO_LARGE = "its README is larger than the bound"
TOO_MANY = "over the bound on suppliers"
UNREADABLE = "its README could not be read"
OTHER_CASE = "a roadmap of the tree has that name in another case"
STOPPED = "the checker stopped on its README"
SLOW = "the checker did not finish in time"
NO_RUN = "the check could not run with it"
# A line of a roadmap the tree has none of: its name is the reference's first word.
NO_ROADMAP = re.compile(r"^UNRESOLVED: \S+:\d+: (?P<name>[A-Z][A-Za-z0-9]*) [^\n]*: no roadmap has that name$")


@dataclass
class SectionCheck:
    ran: bool = False                   # False: the checkout has no script, nothing was checked
    findings: list[str] = field(default_factory=list)       # the lines that block
    other: list[str] = field(default_factory=list)          # NO-NEEDS/UNSECTIONED of a roadmap on main
    failure: str = ""                   # why the check did not complete (a crash, a timeout)
    new: bool = False
    base: str = ""
    unavailable: str = ""               # why there was nothing to run, when not ran ('' : `UNAVAILABLE`)
    suppliers: list[str] = field(default_factory=list)      # the roadmaps of open pull requests read (`Supplier.label`)
    left_out: list[str] = field(default_factory=list)       # those cited and left out, each with why

    @property
    def ok(self) -> bool:
        return not self.findings and not self.failure


@dataclass(frozen=True)
class Supplier:
    """A roadmap that only an open pull request adds, as the check reads it (`overlaps.added_suppliers`):
    that pull request and its head, the README's blob there and its size in bytes, how to read its text
    (`read`, which raises OSError or subprocess.SubprocessError when it cannot), and the other open pull
    requests that add a roadmap of that name."""
    pr: int
    head: str
    blob: str
    size: int
    read: Callable[[], str] = field(repr=False, compare=False)
    others: tuple[int, ...] = ()

    def label(self, name: str) -> str:
        """`Name (#12 at 1a2b3c4; also added by #15)`: a plain roadmap name, numbers and a commit's hex
        digits, nothing else (a head that is not hex is left out)."""
        also = "; also added by " + ", ".join(f"#{int(n)}" for n in self.others) if self.others else ""
        head = self.head[:7] if re.fullmatch(r"[0-9a-f]{7,64}", self.head or "") else ""
        name = name if re.fullmatch(NAME_RE, name) else "?"
        return f"{name} (#{int(self.pr)}" + (f" at {head}" if head else "") + also + ")"


def available(root: Path) -> bool:
    return (Path(root) / SCRIPT).is_file()


def classify(output: str, errors: str, returncode: int, new: bool) -> SectionCheck:
    """The check's lines sorted into what blocks and what does not, or its failure: a traceback, an
    exit code other than 0 and 1, or an exit 1 that printed no finding line."""
    found = [line.strip() for line in (output + "\n" + errors).splitlines() if LINE.match(line.strip())]
    if TRACEBACK in errors or returncode not in (0, 1) or (returncode == 1 and not found):
        tail = next((x.strip() for x in reversed((errors or output).splitlines()) if x.strip()), "")
        return SectionCheck(ran=True, new=new,
                            failure=f"{SCRIPT} exited {returncode}" + (f": {tail[:300]}" if tail else ""))
    blocks = BLOCKING + (NEW_ROADMAP if new else ())
    return SectionCheck(ran=True, new=new, findings=[x for x in found if LINE.match(x).group("kind") in blocks],
                        other=[x for x in found if LINE.match(x).group("kind") not in blocks])


@dataclass
class Process:
    """What a run of one of the content repository's scripts gave (`execute`): its output, its error
    output and its exit status, or why it did not complete (`failure`)."""
    output: str = ""
    errors: str = ""
    returncode: int = 0
    failure: str = ""                   # it did not start, or did not finish within its time


def execute(root: Path, command: list[str], timeout: int, script: str = SCRIPT, env: dict | None = None) -> Process:
    """`command` run from `root`, bounded by `timeout` seconds; `script` names it in a failure, and
    `env` adds variables to the worker's environment. It writes no bytecode (`PYTHONDONTWRITEBYTECODE`,
    which the Python processes it starts inherit): the content repository's scripts import modules of
    their own directory, and the repository does not ignore `__pycache__/`, so a run would leave the
    checkout it checks changed. Its output is read as UTF-8, a byte that is not replaced."""
    try:
        # Its own process group: on a timeout the git processes it started go with it.
        proc = subprocess.Popen(command, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                encoding="utf-8", errors="replace", start_new_session=True,
                                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", **(env or {})})
    except OSError as exc:
        return Process(failure=f"{script} did not run: {exc}")
    try:
        output, errors = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        # The output is not read to its end: a descendant that left the group (a session of its own)
        # could hold the pipes open long after.
        proc.wait()
        for pipe in (proc.stdout, proc.stderr):
            pipe.close()
        return Process(failure=f"{script} did not finish within {timeout} s")
    return Process(output, errors, proc.returncode)


def ambiguous(done: Process) -> bool:
    """Whether the script refused the roadmap's name because more than one roadmap answers to it: a
    roadmap whose directory has the name of an archived one's (which keeps another id), for one."""
    return not done.failure and done.returncode == USAGE and AMBIGUOUS in done.errors


def run(root: Path, name: str, base: str = "", new: bool = False, timeout: int | None = None,
        path: str = "") -> SectionCheck:
    """The checkout's own script on the roadmap `name`, from the checkout's root, bounded by `timeout`
    (default `TIMEOUT`), as `execute` runs it. The script takes a roadmap by id, by directory name or by
    path, and refuses a name that two roadmaps answer to; it is then run once more with `path`, the
    roadmap's directory relative to the root, which names one roadmap only. A script that knows no
    paths never calls a name ambiguous, so it is never given one."""
    if not available(root):
        return SectionCheck()
    limit = timeout or TIMEOUT
    command = [sys.executable, SCRIPT, *(("--base", base) if base else ()), "--roadmap"]
    done = execute(root, [*command, name], limit)
    if path and path != name and ambiguous(done):
        done = execute(root, [*command, path], limit)
    if done.failure:
        return SectionCheck(ran=True, new=new, base=base, failure=done.failure)
    check = classify(done.output, done.errors, done.returncode, new)
    check.base = base
    return check


def directory(readme: str) -> str:
    """The directory of a roadmap whose README is `readme` (a path relative to the root), as the script
    takes a roadmap by path: `TauCetiRoadmap/Name` of `TauCetiRoadmap/Name/README.md`."""
    folder = PurePosixPath(readme).parent.as_posix().strip("/")
    return "" if folder in ("", ".") else folder


class GitFailed(Exception):
    pass


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=120)


def _must(root: Path, *args: str) -> str:
    out = _git(root, *args)
    if out.returncode:
        raise GitFailed(out.stderr.strip()[:200] or f"git {args[0]} exited {out.returncode}")
    return out.stdout.strip()


def check_tree(root: Path, name: str, readme: str, base: str = "", checker: str = "",
               suppliers: dict[str, Supplier] | None = None, dirs: tuple[str, ...] = ()) -> SectionCheck:
    """The check of the roadmap whose README is `readme` (relative to `root`) in a content checkout or
    worktree. With `base` (a ref of the branch the roadmap is built on), against the merge base with
    HEAD, and the roadmap counts as new when its README is not there.

    With `checker` (a ref of the trusted branch in `root`'s repository), the tree's own scripts are not
    run: the check runs in a throwaway shared clone of `root` at its HEAD whose scripts directory is
    replaced whole by the one at `checker` (`cloned_tree`), so that neither the entry script nor a
    module it imports, nor a module that would shadow one, comes from the tree checked. The data
    checked is HEAD's: a change not committed is not seen (the gate reports it as `dirty`). A trusted
    branch without the script is no check (not `ran`), whatever the tree carries; a `checker` that does
    not resolve is a failure of the check.

    With `suppliers` and `dirs`, the directories the script reads roadmaps from, the active one first,
    the check runs again with the suppliers the first run found no roadmap of (`with_suppliers`), in a
    throwaway clone (`cloned_tree`); without `checker`, with the tree's own scripts, at a commit of the
    working tree as it is (`snapshot`: an agent runs the check before it commits)."""
    first = cloned_tree(root, name, readme, base, checker) if checker else in_place(root, name, readme, base)
    return with_suppliers(first, suppliers if dirs else None,
                          lambda readmes: cloned_tree(root, name, readme, base, checker, readmes, dirs))


def in_place(root: Path, name: str, readme: str, base: str = "") -> SectionCheck:
    """`check_tree` with the tree's own scripts, in the tree itself."""
    if not available(root):
        return SectionCheck()
    rev = ""
    if base:
        try:
            rev = _must(root, "merge-base", base, "HEAD")
        except (GitFailed, OSError, subprocess.SubprocessError) as exc:
            return SectionCheck(ran=True, failure=f"no merge base with {base}: {exc}")
    new = bool(rev) and _git(root, "cat-file", "-e", f"{rev}:{readme}").returncode != 0
    return run(root, name, base=rev, new=new, path=directory(readme))


SCRIPTS = SCRIPT.rsplit("/", 1)[0]       # the content repository's scripts directory


def unlink_above(tree: Path, relative: str) -> None:
    """Remove the first symbolic link among the components of `relative` below `tree`, the last one
    included, without following it. A tree under check chooses what its paths are: one that tracks
    `.github` as a link to a directory elsewhere would have a removal of `.github/scripts` delete that
    directory's `scripts`, and a write there land outside the tree. With the link gone, what the path
    names is the tree's own, or nothing."""
    path = Path(tree)
    for part in Path(relative).parts:
        path = path / part
        if path.is_symlink():
            path.unlink()
            return


def shared_clone(root: Path, commit: str, into: Path) -> Path:
    """A throwaway clone of `root` at `into` sharing its objects, checked out at `commit`. Raises GitFailed."""
    _must(into.parent, "clone", "-q", "--shared", "--no-checkout", str(Path(root).resolve()), str(into))
    _must(into, "checkout", "-q", "--detach", commit)
    return into


def snapshot(root: Path) -> str:
    """A commit of the checkout `root` holding its working tree as it is: its changes not committed and
    the files git neither tracks nor ignores included, on top of HEAD (HEAD itself when there are none),
    made as `git stash create` makes one, under an index of its own, a copy of the checkout's, so that
    git reads again only what changed. The checkout, its index and its refs stay as they are: only
    objects are written. Raises GitFailed."""
    head = _must(root, "rev-parse", "--verify", "-q", "HEAD^{commit}")
    index = Path(root) / _must(root, "rev-parse", "--git-path", "index")
    with tempfile.TemporaryDirectory(prefix="section-index-") as tmp:
        copy = Path(tmp) / "index"
        if index.is_file():
            shutil.copyfile(index, copy)
        env = {**os.environ, "GIT_INDEX_FILE": str(copy)}
        for args in (("add", "-A", "--", "."), ("write-tree",)):
            out = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, errors="replace",
                                 timeout=300, env=env, check=False)
            if out.returncode:
                raise GitFailed(out.stderr.strip()[:200] or f"git {args[0]} exited {out.returncode}")
    tree = out.stdout.strip()
    if tree == _must(root, "rev-parse", "HEAD^{tree}"):
        return head
    return _must(root, *IDENTITY, "commit-tree", tree, "-p", head, "-m", "working tree")


def replace_scripts(tree: Path, trusted: str) -> None:
    """The scripts directory of the checkout `tree` replaced whole by the one at `trusted` (a commit
    `tree` can read), so that neither an entry script nor a module it imports, nor a module that would
    shadow one, comes from the tree's own; a link among the directory's components is removed first,
    never followed (`unlink_above`). Raises GitFailed."""
    unlink_above(tree, SCRIPTS)
    shutil.rmtree(tree / SCRIPTS, ignore_errors=True)
    _must(tree, "checkout", "-q", trusted, "--", SCRIPTS)


def missing_names(check: SectionCheck) -> list[str]:
    """The roadmaps the check found no roadmap of, in the order of its lines: the name each line
    `UNRESOLVED: <README>:<line>: <Name> <id>: no roadmap has that name` gives (`NO_ROADMAP`)."""
    return list(dict.fromkeys(m.group("name") for line in check.findings if (m := NO_ROADMAP.match(line))))


def completed(check: SectionCheck) -> bool:
    return check.ran and not check.failure


def why_left(check: SectionCheck) -> str:
    """The fixed words for a run that did not complete (`STOPPED`, `SLOW`, `NO_RUN`)."""
    if " did not finish within " in check.failure:
        return SLOW
    return STOPPED if check.failure.startswith(f"{SCRIPT} exited ") else NO_RUN


def with_suppliers(first: SectionCheck, suppliers: dict[str, Supplier] | None,
                   again: Callable[[dict[str, str]], SectionCheck]) -> SectionCheck:
    """`first`, the check run without the roadmaps open pull requests add; or, when it found no roadmap
    of names `suppliers` has (`missing_names`), the check run `again` with the READMEs of exactly those
    (roadmap -> text) written into the tree it checks (`again` returns, in `suppliers`, the names it
    wrote), with `suppliers` and `left_out` saying which were read and which were not, and why, in fixed
    words (`TOO_LARGE` ... `NO_RUN`): the script's output never reaches a note.

    Left out, so that their citations stay unresolved: a README larger than `MAX_SUPPLIER_BYTES` (not
    read), the names after the first `MAX_SUPPLIERS` (each named), a README that cannot be read, a name
    the tree has in another case (`add_readmes`), and the suppliers with which the check does not
    complete. The failure path is bounded: besides `first`, at most three runs, so the check takes at
    most four runs whatever the suppliers, each of up to `TIMEOUT`, or twice that when the name is one
    two roadmaps answer to and the run is repeated by path (`run`). One run with all of them; when it does not
    complete, either one without those the script's error names (`.../<Name>/README.md`), or, when it
    names none, one with each half of them, the half that completes alone being read and the other left
    out (when both or neither complete alone, none is read). When the last run does not complete either,
    `first` stands. Halves, not one run each: with up to `MAX_SUPPLIERS` suppliers, a run each could
    multiply the time of a gate by thirty, and a slow or broken README is rare enough that losing the
    half it sits in is the better trade. A supplier never fails the check."""
    names = [n for n in missing_names(first) if n in (suppliers or {})] if completed(first) else []
    if not names:
        return first
    left: dict[str, str] = {}
    texts: dict[str, str] = {}
    for name in names:
        supplier = suppliers[name]
        if supplier.size > MAX_SUPPLIER_BYTES:
            left[name] = TOO_LARGE
        elif len(texts) >= MAX_SUPPLIERS:
            left[name] = TOO_MANY
        else:
            try:
                texts[name] = supplier.read()
            except (OSError, ValueError, subprocess.SubprocessError):
                left[name] = UNREADABLE
    result = again(texts) if texts else first
    if texts and not completed(result):
        named = [n for n in texts if f"/{n}/README.md" in result.failure]
        if named or len(texts) == 1:
            left.update(dict.fromkeys(named or texts, why_left(result)))
            texts = {n: text for n, text in texts.items() if n not in left}
            result = again(texts) if texts else first
            if texts and not completed(result):
                left.update(dict.fromkeys(texts, why_left(result)))
                texts, result = {}, first
        else:
            ordered = sorted(texts)
            runs = [(half, again({n: texts[n] for n in half}))
                    for half in (ordered[:len(ordered) // 2], ordered[len(ordered) // 2:])]
            done = [(half, run) for half, run in runs if completed(run)]
            if len(done) == 1:
                failed, stopped = next((half, run) for half, run in runs if not completed(run))
                left.update(dict.fromkeys(failed, why_left(stopped)))
                texts, result = {n: texts[n] for n in done[0][0]}, done[0][1]
            else:              # neither half completes alone, or both do and not together: none is read
                for half, run in runs:
                    left.update(dict.fromkeys(half, why_left(result if completed(run) else run)))
                texts, result = {}, first
    read = [n for n in texts if n in result.suppliers]
    left.update((n, OTHER_CASE) for n in texts if n not in read)
    return replace(result, suppliers=[suppliers[n].label(n) for n in read],
                   left_out=[f"{suppliers[n].label(n)}: {why}" for n, why in left.items()])


def roadmaps_at_head(tree: Path, dirs: tuple[str, ...]) -> set[str]:
    """The roadmaps of the checkout `tree` at its HEAD as the script reads them: the name of every
    folder below one of `dirs`, at any depth, that holds a README.md. Read from git, never by walking
    the tree, whose paths are its own. Raises GitFailed."""
    tops = [d.strip("/") for d in dirs if d.strip("/")]
    out = subprocess.run(["git", "-C", str(tree), "ls-tree", "-r", "-z", "--name-only", "HEAD", "--", *tops],
                         capture_output=True, timeout=120, check=False)
    if out.returncode:
        why = out.stderr.decode("utf-8", errors="replace").strip()[:200]
        raise GitFailed(why or f"git ls-tree exited {out.returncode}")
    names = set()
    for path in out.stdout.decode("utf-8", errors="replace").split("\0"):
        top = next((t for t in tops if path.startswith(t + "/")), None)
        parts = path[len(top) + 1:].split("/") if top else []
        if len(parts) >= 2 and parts[-1] == "README.md":
            names.add(parts[-2])
    return names


def add_readmes(tree: Path, readmes: dict[str, str], dirs: tuple[str, ...]) -> list[str]:
    """The READMEs `readmes` (roadmap -> text) written into the throwaway checkout `tree` and committed
    there, each as the regular file `<dirs[0]>/<name>/README.md`, `dirs` being the directories the
    script reads roadmaps from, the active one first; returns the roadmaps written. A roadmap the tree's
    HEAD has under one of `dirs` (`roadmaps_at_head`: a branch stacked on the pull request that adds it
    carries it) keeps the tree's copy, and so does one whose name it has in another case (the script
    reads a name written in words in any case, and two such names would cancel each other out); a name
    that is not one plain path component (`NAME_RE`) is not written. The tree's paths are its own: a
    link among the components of a path written is removed first, never followed (`unlink_above`), and
    the text is written as it is, never run. Raises GitFailed, or OSError when a path cannot be written
    (a file of the tree where the folder would be)."""
    if not readmes or not dirs or not dirs[0].strip("/"):
        return []
    present = {n.lower() for n in roadmaps_at_head(tree, dirs)}
    written = []
    for name, text in sorted(readmes.items()):
        if name.lower() in present or not re.fullmatch(NAME_RE, name):
            continue
        relative = f"{dirs[0].strip('/')}/{name}/README.md"
        unlink_above(tree, relative)
        (tree / relative).parent.mkdir(parents=True, exist_ok=True)
        (tree / relative).write_text(text, encoding="utf-8")
        written.append(relative)
    if written:
        # Committed, as a candidate is (`check_overlay`), and only these: a trusted copy of the scripts stays as it is.
        _must(tree, "add", "-f", "--", *written)
        _must(tree, *COMMIT, "-m", "open suppliers", "--", *written)
    return [path.split("/")[-2] for path in written]


def cloned_tree(root: Path, name: str, readme: str, base: str, checker: str,
                readmes: dict[str, str] | None = None, dirs: tuple[str, ...] = ()) -> SectionCheck:
    """`check_tree` in a throwaway shared clone of `root`: at its HEAD with the scripts of `checker`
    (above) when one is given, else at its working tree (`snapshot`) with the tree's own scripts; with
    the `readmes` (roadmap -> text) the tree does not have written into it (`add_readmes`), whose names
    the result gives in `suppliers`."""
    try:
        trusted = _must(root, "rev-parse", "--verify", "-q", f"{checker}^{{commit}}") if checker else ""
        head = _must(root, "rev-parse", "--verify", "-q", "HEAD^{commit}") if checker else snapshot(root)
    except (GitFailed, OSError, subprocess.SubprocessError) as exc:
        return SectionCheck(ran=True, failure=(f"the trusted copy of {SCRIPT} ({checker}) cannot be read" if checker
                                               else "no copy of the working tree to check") + f": {exc}")
    if trusted and _git(root, "cat-file", "-e", f"{trusted}:{SCRIPT}").returncode != 0:
        return SectionCheck(unavailable=f"the section check is unavailable: {checker} has no `{SCRIPT}`, and the "
                                        "copy a tree under review carries is not run")
    with tempfile.TemporaryDirectory(prefix="section-check-") as tmp:
        tree = Path(tmp) / "content"
        try:
            shared_clone(root, head, tree)
            if trusted:
                replace_scripts(tree, trusted)
            written = add_readmes(tree, readmes or {}, dirs)
        except (GitFailed, OSError, subprocess.SubprocessError) as exc:
            return SectionCheck(ran=True, failure="no copy of the tree to check" + (f" with the trusted {SCRIPT}"
                                                                                  if trusted else "") + f": {exc}")
        rev = ""
        if base:
            try:
                rev = _must(root, "merge-base", base, "HEAD")      # (`base` names a ref of `root`, not of the clone)
            except (GitFailed, OSError, subprocess.SubprocessError) as exc:
                return SectionCheck(ran=True, failure=f"no merge base with {base}: {exc}")
        new = bool(rev) and _git(root, "cat-file", "-e", f"{rev}:{readme}").returncode != 0
        return replace(run(tree, name, base=rev, new=new, path=directory(readme)), suppliers=written)


def roadmap_readme(root: Path, active_dir: str, name: str) -> Path:
    """Where the roadmap `name`'s README sits in a content tree: `<active_dir>/<name>/README.md`, or a
    nested roadmap's folder of that name; the former when there is none yet."""
    direct = root / active_dir / name / "README.md"
    if direct.is_file():
        return direct
    nested = sorted((root / active_dir).glob(f"**/{name}/README.md")) if (root / active_dir).is_dir() else []
    return nested[0] if nested else direct


def check_overlay(content: Path, name: str, readme: str, active_dir: str,
                  suppliers: dict[str, Supplier] | None = None, completed_dir: str = "") -> SectionCheck:
    """The check of a README that is not in a content tree: written over the roadmap's README in a
    throwaway shared clone of `content` at its HEAD, and checked with `--base` that HEAD, so a revision
    of a roadmap on main answers for what it changes and a new roadmap for everything. With `suppliers`,
    run again with those it found no roadmap of (`with_suppliers`), written into the clone first under
    `active_dir` when the clone has them under neither `active_dir` nor `completed_dir`."""
    return with_suppliers(overlay(content, name, readme, active_dir), suppliers,
                          lambda readmes: overlay(content, name, readme, active_dir, readmes,
                                                  (active_dir, completed_dir)))


def overlay(content: Path, name: str, readme: str, active_dir: str, readmes: dict[str, str] | None = None,
            dirs: tuple[str, ...] = ()) -> SectionCheck:
    """`check_overlay` with the `readmes` (roadmap -> text) written into the clone (`add_readmes`, under
    `dirs`), whose names the result gives in `suppliers`; never one of the roadmap checked, which is
    written after them."""
    readmes = {n: text for n, text in (readmes or {}).items() if n != name}
    if not available(content):
        return SectionCheck()
    with tempfile.TemporaryDirectory(prefix="section-check-") as tmp:
        tree = Path(tmp) / "content"
        try:
            head = _must(content, "rev-parse", "HEAD")
            shared_clone(content, head, tree)
            written = add_readmes(tree, readmes or {}, dirs)
        except (GitFailed, OSError, subprocess.SubprocessError) as exc:
            return SectionCheck(ran=True, failure=f"no copy of the content checkout to check in: {exc}")
        target = roadmap_readme(tree, active_dir, name)
        new = not target.is_file()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(readme, encoding="utf-8")
        # Committed, so that the script finds the candidate whether it reads the tree or HEAD.
        try:
            _must(tree, "add", "--", target.relative_to(tree).as_posix())
            _must(tree, *COMMIT, "--allow-empty", "-m", "candidate")
        except (GitFailed, OSError, subprocess.SubprocessError) as exc:
            return SectionCheck(ran=True, failure=f"no copy of the content checkout to check in: {exc}")
        return replace(run(tree, name, base=head, new=new, path=target.parent.relative_to(tree).as_posix()),
                       suppliers=written)


def check_readme(readme: Path, name: str, content: Path, active_dir: str, base: str = "",
                 suppliers: dict[str, Supplier] | None = None, completed_dir: str = "") -> SectionCheck:
    """The check of `readme` wherever it lives: in place when it sits under the active directory of a
    content tree that carries the script (a pull request's worktree), else over `content`; with the
    `suppliers`, as `check_tree` and `check_overlay` take them."""
    path = Path(readme).resolve()
    for root in path.parents:
        if available(root) and path.is_relative_to(root / active_dir):
            return check_tree(root, name, path.relative_to(root).as_posix(), base, suppliers=suppliers,
                              dirs=(active_dir, completed_dir))
    return check_overlay(content, name, path.read_text(encoding="utf-8"), active_dir, suppliers, completed_dir)


def report_lines(check: SectionCheck) -> list[str]:
    """What the agents' command prints: every line of the check, the roadmaps of open pull requests it
    read and those it left out (`supplier_notes`), then one line saying what blocks."""
    if not check.ran:
        return [f"sections: {check.unavailable or UNAVAILABLE}; not checked"]
    if check.failure:
        return [f"sections: the check itself failed ({check.failure}); nothing was checked, and this is not a "
                "finding against the roadmap"]
    held = "CYCLE, UNRESOLVED and HELD" + (", NO-NEEDS and UNSECTIONED (a roadmap new to main)" if check.new else "")
    lines = [*check.findings, *(f"not blocking (a roadmap on main): {x}" for x in check.other), *supplier_notes(check)]
    against = f" against {check.base[:12]}" if check.base else ""
    return lines + [f"sections: {len(check.findings)} finding(s){against} ({held} block)"]


def supplier_notes(check: SectionCheck) -> list[str]:
    """One line for the roadmaps of open pull requests the check read, and one for those it left out."""
    return ([("sections: citations of roadmaps not on main read against the head of the open pull request that "
              "adds each: ") + "; ".join(check.suppliers)] if check.suppliers else []) + \
           ([("sections: roadmaps of open pull requests left out, their citations unresolved: ")
             + "; ".join(check.left_out)] if check.left_out else [])
