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
"""

from __future__ import annotations

import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

SCRIPT = ".github/scripts/check_sections.py"
TIMEOUT = 300           # seconds; the check takes about 30 s on the full tree
BLOCKING = ("CYCLE", "UNRESOLVED", "HELD")
NEW_ROADMAP = ("NO-NEEDS", "UNSECTIONED")      # blocking only for a roadmap that is not on main yet
LINE = re.compile(r"^(?P<kind>CYCLE|UNRESOLVED|HELD|NO-NEEDS|UNSECTIONED):")
TRACEBACK = "Traceback (most recent call last)"
UNAVAILABLE = f"the section check is unavailable in this checkout (it has no `{SCRIPT}`)"
OFF = "the section check is turned off on this worker (`[gates] require_section_check = false`)"


@dataclass
class SectionCheck:
    ran: bool = False                   # False: the checkout has no script, nothing was checked
    findings: list[str] = field(default_factory=list)       # the lines that block
    other: list[str] = field(default_factory=list)          # NO-NEEDS/UNSECTIONED of a roadmap on main
    failure: str = ""                   # why the check did not complete (a crash, a timeout)
    new: bool = False
    base: str = ""
    unavailable: str = ""               # why there was nothing to run, when not ran ('' : `UNAVAILABLE`)

    @property
    def ok(self) -> bool:
        return not self.findings and not self.failure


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


def run(root: Path, name: str, base: str = "", new: bool = False, timeout: int | None = None) -> SectionCheck:
    """The checkout's own script on the roadmap `name`, from the checkout's root, bounded by `timeout`
    (default `TIMEOUT`), as `execute` runs it."""
    if not available(root):
        return SectionCheck()
    limit = timeout or TIMEOUT
    done = execute(root, [sys.executable, SCRIPT, *(("--base", base) if base else ()), "--roadmap", name], limit)
    if done.failure:
        return SectionCheck(ran=True, new=new, base=base, failure=done.failure)
    check = classify(done.output, done.errors, done.returncode, new)
    check.base = base
    return check


class GitFailed(Exception):
    pass


def _git(root: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=120)


def _must(root: Path, *args: str) -> str:
    out = _git(root, *args)
    if out.returncode:
        raise GitFailed(out.stderr.strip()[:200] or f"git {args[0]} exited {out.returncode}")
    return out.stdout.strip()


def check_tree(root: Path, name: str, readme: str, base: str = "", checker: str = "") -> SectionCheck:
    """The check of the roadmap whose README is `readme` (relative to `root`) in a content checkout or
    worktree. With `base` (a ref of the branch the roadmap is built on), against the merge base with
    HEAD, and the roadmap counts as new when its README is not there.

    With `checker` (a ref of the trusted branch in `root`'s repository), the tree's own scripts are not
    run: the check runs in a throwaway shared clone of `root` at its HEAD whose scripts directory is
    replaced whole by the one at `checker` (`trusted_tree`), so that neither the entry script nor a
    module it imports, nor a module that would shadow one, comes from the tree checked. The data
    checked is HEAD's: a change not committed is not seen (the gate reports it as `dirty`). A trusted
    branch without the script is no check (not `ran`), whatever the tree carries; a `checker` that does
    not resolve is a failure of the check."""
    if checker:
        return trusted_tree(root, name, readme, base, checker)
    if not available(root):
        return SectionCheck()
    rev = ""
    if base:
        try:
            rev = _must(root, "merge-base", base, "HEAD")
        except (GitFailed, OSError, subprocess.SubprocessError) as exc:
            return SectionCheck(ran=True, failure=f"no merge base with {base}: {exc}")
    new = bool(rev) and _git(root, "cat-file", "-e", f"{rev}:{readme}").returncode != 0
    return run(root, name, base=rev, new=new)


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


def replace_scripts(tree: Path, trusted: str) -> None:
    """The scripts directory of the checkout `tree` replaced whole by the one at `trusted` (a commit
    `tree` can read), so that neither an entry script nor a module it imports, nor a module that would
    shadow one, comes from the tree's own; a link among the directory's components is removed first,
    never followed (`unlink_above`). Raises GitFailed."""
    unlink_above(tree, SCRIPTS)
    shutil.rmtree(tree / SCRIPTS, ignore_errors=True)
    _must(tree, "checkout", "-q", trusted, "--", SCRIPTS)


def trusted_tree(root: Path, name: str, readme: str, base: str, checker: str) -> SectionCheck:
    """`check_tree` with the scripts of `checker` (above)."""
    try:
        trusted = _must(root, "rev-parse", "--verify", "-q", f"{checker}^{{commit}}")
        head = _must(root, "rev-parse", "--verify", "-q", "HEAD^{commit}")
    except (GitFailed, OSError, subprocess.SubprocessError) as exc:
        return SectionCheck(ran=True, failure=f"the trusted copy of {SCRIPT} ({checker}) cannot be read: {exc}")
    if _git(root, "cat-file", "-e", f"{trusted}:{SCRIPT}").returncode != 0:
        return SectionCheck(unavailable=f"the section check is unavailable: {checker} has no `{SCRIPT}`, and the "
                                        "copy a tree under review carries is not run")
    with tempfile.TemporaryDirectory(prefix="section-check-") as tmp:
        tree = Path(tmp) / "content"
        try:
            shared_clone(root, head, tree)
            replace_scripts(tree, trusted)
        except (GitFailed, OSError, subprocess.SubprocessError) as exc:
            return SectionCheck(ran=True, failure=f"no copy of the tree to check with the trusted {SCRIPT}: {exc}")
        rev = ""
        if base:
            try:
                rev = _must(root, "merge-base", base, "HEAD")      # (`base` names a ref of `root`, not of the clone)
            except (GitFailed, OSError, subprocess.SubprocessError) as exc:
                return SectionCheck(ran=True, failure=f"no merge base with {base}: {exc}")
        new = bool(rev) and _git(root, "cat-file", "-e", f"{rev}:{readme}").returncode != 0
        return run(tree, name, base=rev, new=new)


def roadmap_readme(root: Path, active_dir: str, name: str) -> Path:
    """Where the roadmap `name`'s README sits in a content tree: `<active_dir>/<name>/README.md`, or a
    nested roadmap's folder of that name; the former when there is none yet."""
    direct = root / active_dir / name / "README.md"
    if direct.is_file():
        return direct
    nested = sorted((root / active_dir).glob(f"**/{name}/README.md")) if (root / active_dir).is_dir() else []
    return nested[0] if nested else direct


def check_overlay(content: Path, name: str, readme: str, active_dir: str) -> SectionCheck:
    """The check of a README that is not in a content tree: written over the roadmap's README in a
    throwaway shared clone of `content` at its HEAD, and checked with `--base` that HEAD, so a revision
    of a roadmap on main answers for what it changes and a new roadmap for everything."""
    if not available(content):
        return SectionCheck()
    with tempfile.TemporaryDirectory(prefix="section-check-") as tmp:
        tree = Path(tmp) / "content"
        try:
            head = _must(content, "rev-parse", "HEAD")
            shared_clone(content, head, tree)
        except (GitFailed, OSError, subprocess.SubprocessError) as exc:
            return SectionCheck(ran=True, failure=f"no copy of the content checkout to check in: {exc}")
        target = roadmap_readme(tree, active_dir, name)
        new = not target.is_file()
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(readme, encoding="utf-8")
        # Committed, so that the script finds the candidate whether it reads the tree or HEAD.
        try:
            _must(tree, "add", "--", target.relative_to(tree).as_posix())
            _must(tree, "-c", "user.name=section-check", "-c", "user.email=section-check@invalid",
                  "-c", "commit.gpgsign=false", "commit", "-q", "--no-verify", "--allow-empty", "-m", "candidate")
        except (GitFailed, OSError, subprocess.SubprocessError) as exc:
            return SectionCheck(ran=True, failure=f"no copy of the content checkout to check in: {exc}")
        return run(tree, name, base=head, new=new)


def check_readme(readme: Path, name: str, content: Path, active_dir: str, base: str = "") -> SectionCheck:
    """The check of `readme` wherever it lives: in place when it sits under the active directory of a
    content tree that carries the script (a pull request's worktree), else over `content`."""
    path = Path(readme).resolve()
    for root in path.parents:
        if available(root) and path.is_relative_to(root / active_dir):
            return check_tree(root, name, path.relative_to(root).as_posix(), base)
    return check_overlay(content, name, path.read_text(encoding="utf-8"), active_dir)


def report_lines(check: SectionCheck) -> list[str]:
    """What the agents' command prints: every line of the check, then one line saying what blocks."""
    if not check.ran:
        return [f"sections: {check.unavailable or UNAVAILABLE}; not checked"]
    if check.failure:
        return [f"sections: the check itself failed ({check.failure}); nothing was checked, and this is not a "
                "finding against the roadmap"]
    held = "CYCLE, UNRESOLVED and HELD" + (", NO-NEEDS and UNSECTIONED (a roadmap new to main)" if check.new else "")
    lines = [*check.findings, *(f"not blocking (a roadmap on main): {x}" for x in check.other)]
    against = f" against {check.base[:12]}" if check.base else ""
    return lines + [f"sections: {len(check.findings)} finding(s){against} ({held} block)"]
