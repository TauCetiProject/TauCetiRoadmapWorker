"""Whether the Lean files of an open roadmap pull request import only library modules that exist at the
pins its merge builds with: for the approval label (`deplabels._approval`) and `roadmaps stale-imports`.

A pull request's `build` check is from its last push. When main's pin of a library moves, the library
renames or splits modules, and a pull request whose Lean file still imports the old name keeps its green
check (2026-12-12: `TauCeti.Analysis.Complex.Herglotz` had become the directory `Herglotz/`, two pull
requests importing it were approved under the approval label, and the merge queue failed 19 times with
`bad import`). So, for an open roadmap pull request (`check`):

* the files: every Lean file it adds or changes under the roadmap directories (`lean_files`, the index's
  listing of its changed files), read at its head in the host's mirror (`openroadmaps`);
* the imports: every module an import of those files names, in code (`imported_modules`: `import X` with
  the `public`, `meta` and `all` of Lean's header; a line in a comment is no import), whose root is a
  pinned package's (`[prreview] pinned_packages`, root module name -> the package's name in the manifest).
  A module of the repository itself or of a package not in that map is not checked;
* the pins: the base branch's `lake-manifest.json` in the mirror, or the head's when the pull request
  changes that file (`manifest_ref`: a pin bump's imports follow its own pins). A pull request's own
  manifest is read only for an author of the pool and only for its commits: the packages' URLs are the
  base branch's (`check`);
* the modules: the `.lean` paths of the package's repository at the pinned commit (`module_list`), read
  without the GitHub API, by a blobless fetch of that one commit at depth 1 into a scratch repository
  under `<state>/library-modules/` (removed after) and `git ls-tree`; the list is kept there, one file per
  package URL and commit, so that a host fetches each pin once. A run reads each list once (`Libraries`).

An import whose `<Root>/<Path>.lean` is not in its package's list is missing (`missing`), and the path
that is now a directory is said so (`detail`). A manifest that cannot be read or does not pin a package
the imports need, and a module list that cannot be fetched, give no answer: `check` returns None and
why, and the caller leaves its label as it is.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from . import gates, gitops, openroadmaps, overlaps

MANIFEST = "lake-manifest.json"
COMMIT = re.compile(r"[0-9a-f]{40}|[0-9a-f]{64}")
# The transports a pin is fetched over. A pin bump's manifest is the pull request's own text: its URL must
# not make the host read a local path or open an ssh connection.
TRANSPORTS = ("https",)
FETCH_TIMEOUT = 600            # seconds for the fetch of one pin
LISTED = 10                    # entries of a directory `detail` names


@dataclass(frozen=True)
class Pin:
    package: str               # its name in the manifest
    url: str
    rev: str
    subdir: str = ""           # the manifest's `subDir`: where the package is in its repository


@dataclass(frozen=True)
class Missing:
    file: str                  # the pull request's Lean file
    module: str                # the module it imports
    pin: Pin                   # the package's pin it was judged at
    detail: str                # "absent", or "became a directory with A.lean, B/"


# --- pure ------------------------------------------------------------------------------------------

def imported_modules(lean: str) -> list[str]:
    """Every module the Lean file imports, in order, each once: `import X`, `public import X`, `meta
    import X`, `public meta import X` and `import all X` (Lean's header: `public`, then `meta`, then
    `import`, then `all`), in code only, so an import line inside a comment is none."""
    return list(dict.fromkeys(module for _line, module, _text in gates.lean_imports(lean)))


def root(module: str) -> str:
    """The first component of a module's name: its package's root module (`TauCeti` of `TauCeti.A.B`)."""
    return gates.module_components(module)[0]


def pinned_imports(lean: str, packages: dict[str, str]) -> list[str]:
    """The modules of `imported_modules` that are checked: those whose root is a key of `packages` (root
    module name -> the package's name in the manifest). A module of the repository itself
    (`TauCetiRoadmap.*`), of Lean (`Lean.*`) or of a package not in the map is not."""
    return [m for m in imported_modules(lean) if all(gates.module_components(m)) and root(m) in packages]


def module_path(module: str) -> str:
    """Where a module's source is in its package: `TauCeti.Analysis.Complex.Herglotz` is
    `TauCeti/Analysis/Complex/Herglotz.lean` (a `«»` component without its guillemets)."""
    return "/".join(gates.module_components(module)) + ".lean"


def pins(manifest: str, packages: dict[str, str]) -> dict[str, Pin]:
    """Root module -> its package's pin, for each root of `packages` (root module name -> the package's name
    in the manifest) whose package the `lake-manifest.json` text lists; a root whose package it does not list
    is left out. Raises ValueError when the text is no manifest."""
    data = json.loads(manifest)
    listed = data.get("packages") if isinstance(data, dict) else None
    by_name = {p.get("name"): p for p in listed if isinstance(p, dict)} if isinstance(listed, list) else None
    if by_name is None:
        raise ValueError(f"{MANIFEST} lists no packages")
    out = {}
    for module, name in packages.items():
        p = by_name.get(name)
        if p is not None:
            out[module] = Pin(name, str(p.get("url") or ""), str(p.get("rev") or ""), str(p.get("subDir") or ""))
    return out


def detail(path: str, modules: frozenset[str]) -> str:
    """What the package has where a missing module's file would be: "became a directory with Basic.lean,
    Weak/" when files are under `<Path>/` (its entries, at most `LISTED` of them named), else "absent"."""
    prefix = path.removesuffix(".lean") + "/"
    entries = sorted({rest.split("/")[0] + ("/" if "/" in rest else "")
                      for rest in (p[len(prefix):] for p in modules if p.startswith(prefix))})
    if not entries:
        return "absent"
    more = f" and {len(entries) - LISTED} more" if len(entries) > LISTED else ""
    return "became a directory with " + ", ".join(entries[:LISTED]) + more


def missing(imports: dict[str, list[str]], pinned: dict[str, Pin], modules: dict[str, frozenset[str]]) -> list[Missing]:
    """Each import of `imports` (file -> the modules it imports) whose root has a module list in `modules`
    (root -> the `.lean` paths of its package at its pin in `pinned`) and whose file is not in that list, in
    the order of the files and their imports. A module of any other root is not judged."""
    out = []
    for file, names in imports.items():
        for module in names:
            got = modules.get(root(module))
            if got is not None and (path := module_path(module)) not in got:
                out.append(Missing(file, module, pinned[root(module)], detail(path, got)))
    return out


def reason(found: list[Missing]) -> str:
    """Why a pull request with missing imports is not ready for a human approval: the first, and how many
    more there are."""
    first = found[0]
    more = f" (and {len(found) - 1} more)" if len(found) > 1 else ""
    return f"{first.file} imports {first.module}, which {first.pin.package} at {first.pin.rev[:7]} does not have{more}"


# --- the module lists ------------------------------------------------------------------------------

def home(state: Path) -> Path:
    return Path(state) / "library-modules"


def list_path(state: Path, pin: Pin) -> Path:
    """Where the module list of a pin is kept: one file per package URL (and `subDir`) and commit."""
    key = hashlib.sha256(f"{pin.url}\0{pin.subdir}".encode()).hexdigest()[:12]
    return home(state) / f"{re.sub(r'[^A-Za-z0-9_.-]', '_', pin.package)}-{key}-{pin.rev}.txt"


@contextmanager
def _lock(state: Path):
    home(state).mkdir(parents=True, exist_ok=True)
    with open(home(state) / ".lock", "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _kept(path: Path) -> frozenset[str] | None:
    try:
        paths = frozenset(line for line in path.read_text(encoding="utf-8").split("\n") if line)
    except OSError:
        return None
    return paths or None


def module_list(state: Path, pin: Pin) -> frozenset[str]:
    """The `.lean` paths of a package's repository at its pin, relative to its `subDir`: the list kept under
    `<state>/library-modules/` when one was made, else made now and kept. Made by a fetch of that one commit
    without blobs at depth 1 (`git fetch --depth=1 --filter=blob:none`, no GitHub API call) into a scratch
    repository there, listed with `git ls-tree -r --name-only` and written under a temporary name, then
    renamed: a reader never finds half a list, and the scratch repository is removed. Under a lock, so that
    two runs of the host fetch a pin once. Raises ValueError for a pin that is no commit or a URL of another
    transport than `TRANSPORTS`, and gitops.GitError, subprocess.TimeoutExpired or OSError when the fetch or
    the listing fails; nothing is kept then."""
    if not COMMIT.fullmatch(pin.rev):
        raise ValueError(f"its pin {pin.rev[:40]!r} is no commit")
    scheme, sep, _rest = pin.url.partition("://")
    if not sep or scheme not in TRANSPORTS:
        raise ValueError(f"its URL {pin.url[:80]!r} is not fetched (only {', '.join(TRANSPORTS)})")
    path = list_path(state, pin)
    found = _kept(path)
    if found is not None:
        return found
    with _lock(state):
        found = _kept(path)                   # another run of the host made it while this one waited
        if found is not None:
            return found
        scratch = Path(tempfile.mkdtemp(prefix=".fetch-", dir=home(state)))
        allow = ["-c", "protocol.allow=never"] + [arg for t in TRANSPORTS for arg in ("-c", f"protocol.{t}.allow=always")]
        try:
            gitops.git(None, "init", "-q", "--bare", str(scratch))
            gitops.git(scratch, "remote", "add", "origin", pin.url)
            gitops.git(scratch, *allow, "fetch", "-q", "--depth=1", "--filter=blob:none", "--no-tags", "origin",
                       pin.rev, timeout=FETCH_TIMEOUT)
            listing = gitops.git(scratch, "ls-tree", "-r", "-z", "--name-only", pin.rev)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        prefix = pin.subdir.strip("/") + "/" if pin.subdir.strip("/") else ""
        paths = sorted(p[len(prefix):] for p in listing.split("\0") if p.startswith(prefix) and p.endswith(".lean"))
        if not paths:
            raise gitops.GitError(f"{pin.package} at {pin.rev[:7]} holds no .lean file")
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text("\n".join(paths) + "\n", encoding="utf-8")
        os.replace(tmp, path)
        return frozenset(paths)


class Libraries:
    """The module lists of one run: each pin's read once (`module_list`), and a failure kept too, so that a
    fetch that failed is not tried again for every pull request of the run."""

    def __init__(self, state: Path):
        self.state = Path(state)
        self.lists: dict[Pin, tuple[frozenset[str] | None, str]] = {}

    def modules(self, pin: Pin) -> tuple[frozenset[str] | None, str]:
        """(the pin's module list, '') or (None, why it was not read)."""
        if pin not in self.lists:
            try:
                self.lists[pin] = (module_list(self.state, pin), "")
            except (ValueError, gitops.GitError, subprocess.TimeoutExpired, OSError) as exc:
                why = (str(exc).strip().splitlines() or [type(exc).__name__])[0][:200]
                self.lists[pin] = (None, f"the modules of {pin.package} at {pin.rev[:7]} were not listed ({why})")
        return self.lists[pin]


# --- one pull request ------------------------------------------------------------------------------

def lean_files(index: dict, pr: dict) -> list[str]:
    """The Lean files an open pull request of the index adds or changes under the roadmap directories (any
    change GitHub lists but a removal)."""
    dirs = tuple(index.get("dirs", []))
    return [f["path"] for f in pr.get("files") or [] if f.get("path", "").endswith(".lean")
            and f["path"].split("/")[0] in dirs and f.get("change") != "removed"]


def manifest_ref(index: dict, pr: dict) -> str:
    """Where the pins of a pull request's merge are read in the mirror: at its head when it changes
    `lake-manifest.json` (a pin bump), else on the base branch."""
    bump = any(f.get("path") == MANIFEST and f.get("change") != "removed" for f in pr.get("files") or [])
    return openroadmaps.pr_ref(pr["pr"]) if bump else f"refs/heads/{index.get('branch', 'main')}"


def check(state: Path, index: dict, pr: dict, packages: dict[str, str], libraries: Libraries,
          trusted: frozenset[str] | set[str] = frozenset()) -> tuple[list[Missing] | None, str]:
    """(the missing imports of an open roadmap pull request of the index, '') (module docstring), [] when it
    has none; (None, why) when there is no answer: a Lean file or the manifest not read, a package its
    imports need that the manifest does not pin, a module list not fetched. Only the module lists its
    imports need are read: a pull request without a Lean file importing a pinned package reads none.

    A pull request that changes `lake-manifest.json` writes the pins it is judged by, so its manifest is
    read only when its author is one of `trusted` (the pool's logins), and only for the commits: each
    package must still be fetched from where the base branch fetches it. Otherwise anyone who opens a pull
    request could make the host fetch a repository or a commit of their choosing. Such a pull request has
    no answer, and its label is left as it is."""
    files = lean_files(index, pr)
    if not files:
        return [], ""
    head = openroadmaps.pr_ref(pr["pr"])
    where = manifest_ref(index, pr)
    try:
        texts = overlaps._batch(state, [f"{head}:{f}" for f in files])
        imports = {}
        for file, text in zip(files, texts):
            if text is None:
                return None, f"{file} was not read at its head"
            names = pinned_imports(text, packages)
            if names:
                imports[file] = names
        if not imports:
            return [], ""
        manifest = overlaps._batch(state, [f"{where}:{MANIFEST}"])[0]
    except (subprocess.CalledProcessError, OSError) as exc:
        return None, f"the mirror was not read ({type(exc).__name__})"
    branch = index.get("branch", "main")
    label = "its head" if where == head else branch
    try:
        pinned = pins(manifest, packages) if manifest is not None else None
    except ValueError:
        pinned = None
    if pinned is None:
        return None, f"{MANIFEST} at {label} was not read"
    needed = sorted({root(m) for names in imports.values() for m in names})
    if where == head:
        if (pr.get("author") or "").lower() not in {login.lower() for login in trusted}:
            return None, f"it changes {MANIFEST}, and a pull request's own pins are read only for an author of the pool"
        try:
            text = overlaps._batch(state, [f"refs/heads/{branch}:{MANIFEST}"])[0]
            based = pins(text, packages) if text is not None else None
        except (subprocess.CalledProcessError, OSError, ValueError):
            based = None
        if based is None:
            return None, f"{MANIFEST} at {branch} was not read"
        for name in needed:
            if name in pinned and (name not in based or (pinned[name].url, pinned[name].subdir)
                                   != (based[name].url, based[name].subdir)):
                return None, f"it changes where {pinned[name].package} is fetched from"
    lists = {}
    for name in needed:
        if name not in pinned:
            return None, f"{MANIFEST} at {label} pins no package {packages[name]} (for {name}.*)"
        lists[name], why = libraries.modules(pinned[name])
        if lists[name] is None:
            return None, why
    return missing(imports, pinned, lists), ""


def report(state: Path, index: dict, packages: dict[str, str], only: int = 0,
           trusted: frozenset[str] | set[str] = frozenset()) -> list[str]:
    """`roadmaps stale-imports`: one line per missing import of every open roadmap pull request of the
    index (or of `only`), `#N author <file>: <module>: absent | became a directory with ... (<package> at
    <rev7>)`, one per pull request with no answer, `#N: not checked (why)`, and a count. Writes nothing
    but the module lists it makes."""
    libraries, out = Libraries(state), []
    prs = sorted((p for p in index.get("prs", []) if not only or p["pr"] == only), key=lambda x: x["pr"])
    stale, unread, count = 0, 0, 0
    for p in prs:
        found, why = check(state, index, p, packages, libraries, trusted)
        if found is None:
            unread += 1
            out.append(f"#{p['pr']}: not checked ({why})")
            continue
        for m in found:
            out.append(f"#{p['pr']} {p.get('author', '')} {m.file}: {m.module}: {m.detail} "
                       f"({m.pin.package} at {m.pin.rev[:7]})")
        count, stale = count + len(found), stale + bool(found)
    out.append(f"{count} missing imports in {stale} of {len(prs)} open roadmap pull requests, {unread} not "
               f"checked (main {index.get('main', '')[:7]}; the pins of {index.get('branch', 'main')}, or of the "
               f"head of a pull request that changes {MANIFEST})")
    return out
