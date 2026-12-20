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

A pull request may cite roadmaps that exist only in other open pull requests, its suppliers, which its
description declares in its `<!-- depends-on -->` block. With `pending` (the commits at the heads of
those pull requests, fetched into the repository the check runs in as data: nothing from them is
checked out or run), the script resolves such a citation in the supplier's head and prints it as
`PENDING:` (never blocking), and a cycle through a supplier is an ordinary `CYCLE:` line. A script
that does not know `--pending` (an older content repository) runs as before, without them, and the
check says that the suppliers were not considered (`SectionCheck.pending_ignored`).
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
PENDING = "PENDING"                             # a citation resolved in a declared open supplier: never blocking
LINE = re.compile(r"^(?P<kind>CYCLE|UNRESOLVED|HELD|NO-NEEDS|UNSECTIONED|PENDING):")
PENDING_OPTION = "--pending"
TRACEBACK = "Traceback (most recent call last)"
UNAVAILABLE = f"the section check is unavailable in this checkout (it has no `{SCRIPT}`)"
OFF = "the section check is turned off on this worker (`[gates] require_section_check = false`)"


@dataclass
class SectionCheck:
    ran: bool = False                   # False: the checkout has no script, nothing was checked
    findings: list[str] = field(default_factory=list)       # the lines that block
    other: list[str] = field(default_factory=list)          # NO-NEEDS/UNSECTIONED of a roadmap on main
    pending: list[str] = field(default_factory=list)        # PENDING: citations a declared open supplier resolves
    failure: str = ""                   # why the check did not complete (a crash, a timeout)
    new: bool = False
    base: str = ""
    unavailable: str = ""               # why there was nothing to run, when not ran ('' : `UNAVAILABLE`)
    pending_ignored: int = 0            # supplier heads not passed: the script does not take `--pending`

    @property
    def ok(self) -> bool:
        return not self.findings and not self.failure


def available(root: Path) -> bool:
    return (Path(root) / SCRIPT).is_file()


def takes_pending(root: Path) -> bool:
    """Whether the script `root` carries takes `--pending` (the content repository added it later): its
    text names the option. An older script is run without the suppliers, never with an option it would
    refuse."""
    try:
        return PENDING_OPTION in (Path(root) / SCRIPT).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False


def classify(output: str, errors: str, returncode: int, new: bool) -> SectionCheck:
    """The check's lines sorted into what blocks and what does not, or its failure: a traceback, an
    exit code other than 0 and 1, or an exit 1 that printed no finding line."""
    found = [line.strip() for line in (output + "\n" + errors).splitlines() if LINE.match(line.strip())]
    if TRACEBACK in errors or returncode not in (0, 1) or (returncode == 1 and not found):
        tail = next((x.strip() for x in reversed((errors or output).splitlines()) if x.strip()), "")
        return SectionCheck(ran=True, new=new,
                            failure=f"{SCRIPT} exited {returncode}" + (f": {tail[:300]}" if tail else ""))
    blocks = BLOCKING + (NEW_ROADMAP if new else ())
    kind = {x: LINE.match(x).group("kind") for x in found}
    return SectionCheck(ran=True, new=new, findings=[x for x in found if kind[x] in blocks],
                        other=[x for x in found if kind[x] not in blocks and kind[x] != PENDING],
                        pending=[x for x in found if kind[x] == PENDING])


def run(root: Path, name: str, base: str = "", new: bool = False, timeout: int | None = None,
        pending: tuple[str, ...] = ()) -> SectionCheck:
    """The checkout's own script on the roadmap `name`, from the checkout's root, bounded by `timeout`
    (default `TIMEOUT`). It writes no bytecode (`PYTHONDONTWRITEBYTECODE`, which the Python processes
    it starts inherit): the script imports modules of its own directory, and the content repository
    does not ignore `__pycache__/`, so a run would leave the checkout it checks changed. Its output is
    read as UTF-8, a byte that is not replaced. Each commit of `pending` (a declared open supplier's
    head, which must resolve in `root`'s repository) is passed as `--pending REV` when the script takes
    the option (`takes_pending`); otherwise none is, and `pending_ignored` counts them."""
    if not available(root):
        return SectionCheck()
    limit = timeout or TIMEOUT
    passed = tuple(pending) if pending and takes_pending(root) else ()
    command = [sys.executable, SCRIPT, *(("--base", base) if base else ()), "--roadmap", name,
               *(arg for rev in passed for arg in (PENDING_OPTION, rev))]
    try:
        # Its own process group: on a timeout the git processes it started go with it.
        proc = subprocess.Popen(command, cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                encoding="utf-8", errors="replace", start_new_session=True,
                                env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    except OSError as exc:
        return SectionCheck(ran=True, new=new, base=base, failure=f"{SCRIPT} did not run: {exc}")
    try:
        output, errors = proc.communicate(timeout=limit)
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
        return SectionCheck(ran=True, new=new, base=base, failure=f"{SCRIPT} did not finish within {limit} s")
    check = classify(output, errors, proc.returncode, new)
    check.base = base
    check.pending_ignored = len(pending) - len(passed)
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


def check_tree(root: Path, name: str, readme: str, base: str = "", checker: str = "",
               pending: tuple[str, ...] = ()) -> SectionCheck:
    """The check of the roadmap whose README is `readme` (relative to `root`) in a content checkout or
    worktree. With `base` (a ref of the branch the roadmap is built on), against the merge base with
    HEAD, and the roadmap counts as new when its README is not there.

    With `checker` (a ref of the trusted branch in `root`'s repository), the tree's own scripts are not
    run: the check runs in a throwaway shared clone of `root` at its HEAD whose scripts directory is
    replaced whole by the one at `checker` (`trusted_tree`), so that neither the entry script nor a
    module it imports, nor a module that would shadow one, comes from the tree checked. The data
    checked is HEAD's: a change not committed is not seen (the gate reports it as `dirty`). A trusted
    branch without the script is no check (not `ran`), whatever the tree carries; a `checker` that does
    not resolve is a failure of the check. `pending`: the declared open suppliers' heads (`run`), commits
    of `root`'s repository."""
    if checker:
        return trusted_tree(root, name, readme, base, checker, pending)
    if not available(root):
        return SectionCheck()
    rev = ""
    if base:
        try:
            rev = _must(root, "merge-base", base, "HEAD")
        except (GitFailed, OSError, subprocess.SubprocessError) as exc:
            return SectionCheck(ran=True, failure=f"no merge base with {base}: {exc}")
    new = bool(rev) and _git(root, "cat-file", "-e", f"{rev}:{readme}").returncode != 0
    return run(root, name, base=rev, new=new, pending=pending)


def trusted_tree(root: Path, name: str, readme: str, base: str, checker: str,
                 pending: tuple[str, ...] = ()) -> SectionCheck:
    """`check_tree` with the scripts of `checker` (above). The clone shares `root`'s objects, so the
    commits of `pending` resolve in it; whether `--pending` is passed is the trusted script's to say."""
    scripts = SCRIPT.rsplit("/", 1)[0]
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
            _must(Path(tmp), "clone", "-q", "--shared", "--no-checkout", str(Path(root).resolve()), str(tree))
            _must(tree, "checkout", "-q", "--detach", head)
            shutil.rmtree(tree / scripts, ignore_errors=True)
            _must(tree, "checkout", "-q", trusted, "--", scripts)
        except (GitFailed, OSError, subprocess.SubprocessError) as exc:
            return SectionCheck(ran=True, failure=f"no copy of the tree to check with the trusted {SCRIPT}: {exc}")
        rev = ""
        if base:
            try:
                rev = _must(root, "merge-base", base, "HEAD")      # (`base` names a ref of `root`, not of the clone)
            except (GitFailed, OSError, subprocess.SubprocessError) as exc:
                return SectionCheck(ran=True, failure=f"no merge base with {base}: {exc}")
        new = bool(rev) and _git(root, "cat-file", "-e", f"{rev}:{readme}").returncode != 0
        return run(tree, name, base=rev, new=new, pending=pending)


def roadmap_readme(root: Path, active_dir: str, name: str) -> Path:
    """Where the roadmap `name`'s README sits in a content tree: `<active_dir>/<name>/README.md`, or a
    nested roadmap's folder of that name; the former when there is none yet."""
    direct = root / active_dir / name / "README.md"
    if direct.is_file():
        return direct
    nested = sorted((root / active_dir).glob(f"**/{name}/README.md")) if (root / active_dir).is_dir() else []
    return nested[0] if nested else direct


def check_overlay(content: Path, name: str, readme: str, active_dir: str,
                  pending: tuple[str, ...] = ()) -> SectionCheck:
    """The check of a README that is not in a content tree: written over the roadmap's README in a
    throwaway shared clone of `content` at its HEAD, and checked with `--base` that HEAD, so a revision
    of a roadmap on main answers for what it changes and a new roadmap for everything."""
    if not available(content):
        return SectionCheck()
    with tempfile.TemporaryDirectory(prefix="section-check-") as tmp:
        tree = Path(tmp) / "content"
        try:
            head = _must(content, "rev-parse", "HEAD")
            _must(Path(tmp), "clone", "-q", "--shared", "--no-checkout", str(Path(content).resolve()), str(tree))
            _must(tree, "checkout", "-q", "--detach", head)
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
        return run(tree, name, base=head, new=new, pending=pending)


def check_readme(readme: Path, name: str, content: Path, active_dir: str, base: str = "",
                 pending: tuple[str, ...] = ()) -> SectionCheck:
    """The check of `readme` wherever it lives: in place when it sits under the active directory of a
    content tree that carries the script (a pull request's worktree), else over `content`."""
    path = Path(readme).resolve()
    for root in path.parents:
        if available(root) and path.is_relative_to(root / active_dir):
            return check_tree(root, name, path.relative_to(root).as_posix(), base, pending=pending)
    return check_overlay(content, name, path.read_text(encoding="utf-8"), active_dir, pending=pending)


def report_lines(check: SectionCheck) -> list[str]:
    """What the agents' command prints: every line of the check, then one line saying what blocks."""
    if not check.ran:
        return [f"sections: {check.unavailable or UNAVAILABLE}; not checked"]
    if check.failure:
        return [f"sections: the check itself failed ({check.failure}); nothing was checked, and this is not a "
                "finding against the roadmap"]
    held = "CYCLE, UNRESOLVED and HELD" + (", NO-NEEDS and UNSECTIONED (a roadmap new to main)" if check.new else "")
    lines = [*check.findings, *(f"not blocking (a roadmap on main): {x}" for x in check.other),
             *(f"pending (a declared open supplier): {x}" for x in check.pending)]
    if check.pending_ignored:
        lines.append(f"sections: {pending_ignored_note(check.pending_ignored)}")
    against = f" against {check.base[:12]}" if check.base else ""
    return lines + [f"sections: {len(check.findings)} finding(s){against} ({held} block)"]


def pending_ignored_note(count: int) -> str:
    """Why a citation of a declared open supplier may still read as UNRESOLVED: the script ran without
    the suppliers' heads."""
    return (f"{count} declared open supplier(s) not considered: this `{SCRIPT}` does not take "
            f"`{PENDING_OPTION}`, so a citation of a roadmap that only such a supplier has reads as UNRESOLVED")
