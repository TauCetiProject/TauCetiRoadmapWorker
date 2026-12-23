"""The `package` lane: expand the accepted design into README.md, Suggested.lean, metadata.toml."""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import time
import tomllib
from pathlib import Path

from .. import additions, gates, sections
from ..board import Job
from ..config import gap_mode
from .base import (BUILD_WAIT, Context, Lane, Workspace, count, dropped_names, gate_order_file, load_order, merged_for,
                   open_cycle_inputs, readme_sign_problems, repair_order_file, scan_problems, sibling_readmes,
                   unbuilt_reason, worktree_read)
from .lake import MIN_FREE_GB_BUILD, free_gb, pin_lock
from .design import manifest_problems

PACKAGE_FILES = ("README.md", "Suggested.lean", "metadata.toml", "sources.toml")


def package_scan(ctx: Context, ws: Workspace, name: str, pkg: Path, mode: str = "") -> list[str]:
    """Every text gate on a package folder (no git, no build), plus the sources manifest."""
    return package_gate(ctx, ws, name, pkg, mode)[0]


def package_gate(ctx: Context, ws: Workspace, name: str, pkg: Path,
                 mode: str = "") -> tuple[list[str], gates.GateResult | None]:
    """`package_scan`'s problems, and the text gates' result behind them (every hit; None when the
    README or Suggested.lean is missing, so nothing could be scanned). A missing metadata.toml or
    sources.toml is a problem of its own; the text gates still run. `mode`: the `[roadmap] supplier_gaps`
    mode the lane holds the package to ('' : the configuration's); under "contract" every gap the README
    names is declared in the plan (`gap_reference_problems`)."""
    missing = [f for f in PACKAGE_FILES if not (pkg / f).is_file()]
    if "README.md" in missing or "Suggested.lean" in missing:
        return [f"missing {', '.join(missing)}"], None
    # The intake inserts a roadmap into the merge order when its design is accepted (an imported
    # package when it is imported), so a package missing from the order is a real problem; the head of
    # a board pull request older than the insertion is checked against the board main's order. A
    # roadmap listed above one of its suppliers is checked as moved right after the last of them (the
    # worker's copy; the intake moves it on the board's main), unless that puts a consumer before it.
    readme = (pkg / "README.md").read_text(encoding="utf-8")
    lean = (pkg / "Suggested.lean").read_text(encoding="utf-8")
    order = load_order(repair_order_file(ctx, ws, name, readme, lean, gate_order_file(ctx.cfg, ws, name)))
    opts = gates.GateOptions.from_config(ctx.cfg, order=order or None, dropped=dropped_names(ctx.cfg),
                                         siblings=sibling_readmes(ctx.state, ctx.cfg.roadmap.active_dir),
                                         tauceti=gates.tauceti_sources(ws.content), merged=merged_for(ctx, ws),
                                         mathlib=gates.mathlib_sources(ws.content),
                                         **open_cycle_inputs(ctx, ws))
    result = gates.scan_folder(name, readme, lean, opts)
    if ctx.cfg.gates.require_section_check:
        gates.record_section_check(result, package_section_check(ctx, ws, name, readme, opts.open_suppliers))
    problems = [f"missing {', '.join(missing)}"] if missing else []
    problems += scan_problems(result)
    if (pkg / "sources.toml").is_file():
        problems += manifest_problems(ctx, pkg / "sources.toml")
    if (mode or gap_mode(ctx.cfg)) == "add":      # a gap is refused outright (`addition_problems`), declared or not
        return problems, result
    return problems + gap_reference_problems(readme, pkg / "design" / "plan.json"), result


def package_section_check(ctx: Context, ws: Workspace, name: str, readme: str,
                          suppliers: dict[str, sections.Supplier] | None = None) -> sections.SectionCheck:
    """The content repository's section check of a package README, over the round's content checkout
    (`sections.check_overlay`), with the roadmaps open pull requests add (`suppliers`,
    `GateOptions.open_suppliers`), once per README text and supplier READMEs (their blobs) in a round: a
    fix checks the package before its agent and again after it."""
    done = ws.extra.setdefault("section_checks", {})
    key = (name, hashlib.sha256(readme.encode("utf-8")).hexdigest(),
           tuple(sorted((supplier, s.pr, s.blob) for supplier, s in (suppliers or {}).items())))
    if key not in done:
        done[key] = sections.check_overlay(ws.content, name, readme, ctx.cfg.roadmap.active_dir, suppliers,
                                           ctx.cfg.roadmap.completed_dir)
    return done[key]


GAP_REF = re.compile(r"\bgap:([A-Za-z0-9][\w.-]*)")


def gap_reference_problems(readme: str, plan_path: Path) -> list[str]:
    """Every `gap:<slug>` the README names is declared in the plan's `gaps` (when there is a plan)."""
    try:
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    declared = {str(g.get("slug") or g.get("id")) for g in plan.get("gaps", []) if isinstance(g, dict)} \
        if isinstance(plan, dict) else set()
    named = {m.rstrip(".") for m in GAP_REF.findall(readme)}
    return [f"README names gap:{slug}, which design/plan.json `gaps` does not declare (add the entry there, with "
            "`needs`, `supplier` and `section`)" for slug in sorted(named - declared)]


def addition_problems(ctx: Context, ws: Workspace, name: str, pkg: Path, mode: str = "") -> list[str]:
    """Under `[roadmap] supplier_gaps = "add"` (or `mode`, the lane's): the package leaves no gap, realises
    every `gaps` entry of the accepted plan as a supplier addition or a section of its own, and each addition
    it records applies as one to the supplier on main (`additions.package_problems`)."""
    if (mode or gap_mode(ctx.cfg)) != "add":
        return []
    try:
        plan = json.loads((pkg / "design" / "plan.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        plan = None
    return additions.package_problems(pkg, name, plan if isinstance(plan, dict) else None,
                                      ws.content / ctx.cfg.roadmap.active_dir)


def addition_elaboration_problems(ctx: Context, ws: Workspace, pkg: Path, name: str = "", mode: str = "") -> list[str]:
    """Each supplier `Suggested.lean` the package's additions change (`additions.apply_package`, against the
    supplier on main), elaborated as the package's own is (`elaboration_problems`), from a copy in the
    workspace's scratch folder."""
    if (mode or gap_mode(ctx.cfg)) != "add" or not (pkg / additions.RECORDS).is_file():
        return []
    carried, problems = additions.apply_package(pkg, name or pkg.name, ws.content / ctx.cfg.roadmap.active_dir)
    if problems:
        return []                  # the package check reports them
    out = []
    for c in carried.values():
        if c.lean is None or c.lean == c.old_lean:
            continue
        copy = ws.scratch / additions.FOLDER / c.folder / "Suggested.lean"
        copy.parent.mkdir(parents=True, exist_ok=True)
        copy.write_text(c.lean, encoding="utf-8")
        out += [f"{c.supplier} (supplier addition): {p}" for p in elaboration_problems(ctx, ws, copy, name=c.folder)]
    return out


NOT_ELABORATED = "Suggested.lean: not elaborated — "
ELABORATE_NOTE = "Elaborate Suggested.lean: "
NO_BUILD_FOR_TAUCETI = ("the `TauCeti.*` imports need the targeted build (`[gates] build`), which is not configured; "
                        "`lake env lean` finds no object file for them")
BUILT_TAUCETI = re.compile(r"\bBuilt TauCeti\.")
TARGETED_BUILD_TIMEOUT = gates.BUILD_TIMEOUT


def elaboration_problems(ctx: Context, ws: Workspace, lean: Path, where: Path | None = None,
                         name: str = "") -> list[str]:
    """Elaborate Suggested.lean in the content checkout, wired to the machine's shared Lake packages by
    the lane's prepare step (or in `where`, a worktree wired the same way). A file that imports only
    Mathlib, all of it or the modules it needs, is elaborated with `[gates] elaborate` (`lake env lean`,
    fast: the object file of every Mathlib module is in the shared packages). A file that imports
    `TauCeti.*` modules goes through the targeted build of its module (`[gates] build`): the shared
    packages hold Tau Ceti's sources without object files, and the build makes them, once per
    machine, for every worker. When the elaboration cannot run — no command configured by the
    operator is the one silent case — the problem says why, so it reaches the report and the repair
    pass instead of being skipped. A file below the lane's worktree that `worktree_read` does not read (a
    symbolic link) is not elaborated: the problem is why, in its fixed words. The way taken is a note:
    `Elaborate Suggested.lean: lake env lean …` or `… targeted build … (built N Tau Ceti modules, M s)`."""
    cfg = ctx.cfg
    if not cfg.gates.elaborate:
        return []
    setup = ws.extra.get("lake")
    how = ""
    if setup is None or setup.reason:
        problems = [NOT_ELABORATED + (setup.reason if setup is not None else "the Lake packages were not wired for this lane")]
    else:
        where = where or ws.content
        try:
            text, refused = worktree_read(ws, lean)
        except OSError:
            text, refused = None, ""
        text = text or ""    # a missing file is the package scan's finding: no import to build for
        modules = gates.tauceti_imports(text)
        if refused:          # below the worktree and not read: Lean would read what a link points at
            raw = [refused]
        elif modules and cfg.gates.build:
            raw, how = targeted_build(ctx, ws, lean, where, name or lean.parent.name)
        else:
            command = cfg.gates.elaborate.format(file=str(lean.resolve()))
            raw, how = gates.build_problems(where, command), f"{command} in {where}"
            if modules and any("object file" in p for p in raw):
                raw = raw + [NO_BUILD_FOR_TAUCETI]
        problems = [NOT_ELABORATED + p.removeprefix("build did not run: ") if p.startswith("build did not run: ")
                    else "Suggested.lean: elaboration exited" + p.removeprefix("build exited") if p.startswith("build exited")
                    else p for p in gates.explain_build_problems(text, raw, gates.tauceti_sources(where),
                                                                 gates.mathlib_sources(where))]
    notes = ws.extra.setdefault("notes", [])          # the round log shows what happened; a problem shows itself
    if how:
        notes[:] = [n for n in notes if not n.startswith(ELABORATE_NOTE)] + [ELABORATE_NOTE + how]
    if not problems and "Suggested.lean elaborated: sorry the only warning" not in notes:
        notes.append("Suggested.lean elaborated: sorry the only warning")
    return problems


PADDING_RULE = ("padding: one trivial tactic closes it, so it restates a definition, mirrors a Check or computes a "
                "value; delete it from Suggested.lean (the README keeps the statement)")


def padding_problems(ctx: Context, ws: Workspace, lean: Path) -> list[str]:
    """The one-tactic probe of the reviews, run on a copy of an elaborated Suggested.lean with
    `[gates] elaborate` (its object files exist once the elaboration above succeeded): every sorried
    theorem that `rfl`, `infer_instance` or `simp` closes is a problem the author removes before
    submitting, so the package reaches its review, and later its pull request, without padding."""
    cfg = ctx.cfg
    setup = ws.extra.get("lake")
    if not cfg.gates.elaborate or setup is None or setup.reason:
        return []
    try:
        text = lean.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []
    probe, probed = gates.padding_probe_text(text)
    if not probed:
        return []
    copy = lean.parent / ".padding-probe.lean"
    try:
        copy.write_text(probe, encoding="utf-8")
        command = cfg.gates.elaborate.format(file=str(copy.resolve()))
        output, _code, failure = gates.build_output(ws.content, command)
    finally:
        try:
            copy.unlink()
        except OSError:
            pass
    if failure:
        return []
    hits = gates.padding_hits(output, probed)
    notes = ws.extra.setdefault("notes", [])
    notes.append(f"padding probe: {len(probed)} sorried theorems tried with one tactic, {len(hits)} closed")
    return [f"{PADDING_RULE}: {h}" for h in hits[:12]]


def place_module(lean: Path, target: Path):
    """Put the package's Suggested.lean at the module's path in the checkout (nothing to do when it is
    already that file). Returns the function that undoes it: the folder goes when it was created, the
    earlier file (a roadmap of main by the same name) comes back when it was overwritten."""
    if lean.resolve() == target.resolve():
        return lambda: None
    folder = target.parent
    existed, previous = folder.is_dir(), target.read_bytes() if target.is_file() else None
    folder.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(lean, target)

    def undo() -> None:
        if not existed:
            shutil.rmtree(folder, ignore_errors=True)
        elif previous is None:
            target.unlink(missing_ok=True)
        else:
            target.write_bytes(previous)
    return undo


def targeted_build(ctx: Context, ws: Workspace, lean: Path, where: Path, name: str) -> tuple[list[str], str]:
    """The targeted build of `<active_dir>.<Name>.Suggested` in `where` (the content checkout, or a
    worktree that already holds the module), with the package's Suggested.lean synced to the module's
    path for the build's duration, under the pin's lock (one build into the shared packages at a
    time), the disk guard and a timeout. Returns (problems, how it went). A build the disk guard does not start
    defers the run instead of failing it (`base.unbuilt`), and keeps BUILD_WAIT in the job's folder until a build
    starts, so that the job is not claimed again while the disk is below the bound."""
    cfg = ctx.cfg
    command = cfg.gates.build.format(module=f"{cfg.roadmap.active_dir}.{name.replace('/', '.')}.Suggested")
    free, wait = free_gb(ctx.state), ws.job_dir / BUILD_WAIT
    if free is not None and free < MIN_FREE_GB_BUILD:
        try:
            wait.write_text(unbuilt_reason(free) + "\n", encoding="utf-8")
        except OSError:
            pass         # a full disk may refuse the marker too: the run is still deferred, not failed
        return [NOT_ELABORATED + unbuilt_reason(free)], f"targeted build `{command}` not started"
    wait.unlink(missing_ok=True)
    undo = place_module(lean, where / cfg.roadmap.active_dir / name / "Suggested.lean")
    started = time.monotonic()
    try:
        with pin_lock(ws.extra["lake"].packages):
            text, code, failure = gates.build_output(where, command, timeout=TARGETED_BUILD_TIMEOUT)
    finally:
        undo()
    seconds = time.monotonic() - started
    problems = [failure] if failure else gates.build_output_problems(text, code)
    return problems, (f"targeted build `{command}` in {where} (built {count(len(BUILT_TAUCETI.findall(text)), 'Tau Ceti module')}, "
                      f"{seconds:.0f} s)")


def build_tauceti_imports(ctx: Context, ws: Workspace, name: str) -> None:
    """Before an agent that elaborates with `lake env lean` itself (the reviewer): the `TauCeti.*`
    modules the package's Suggested.lean imports get their object files through the targeted build,
    so that the agent's command finds them. What the build finds in the file is the agent's to report."""
    lean = ws.package(ctx.cfg, name) / "Suggested.lean"
    try:
        text = lean.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return
    if ctx.cfg.gates.build and ctx.cfg.gates.elaborate and gates.tauceti_imports(text) and not ctx.dry_run:
        elaboration_problems(ctx, ws, lean, name=name)


def package_summary(name: str, pkg: Path, what: str = "package") -> str:
    """`package of Name: 38 targets, 52 Lean declarations, 9 sources`."""
    try:
        readme = (pkg / "README.md").read_text(encoding="utf-8")
        lean = (pkg / "Suggested.lean").read_text(encoding="utf-8")
    except OSError:
        return ""
    try:
        manifest = tomllib.loads((pkg / "sources.toml").read_text(encoding="utf-8"))
    except (OSError, tomllib.TOMLDecodeError):
        manifest = {}
    return (f"{what} of {name}: {count(len(gates.readme_targets(readme)), 'target')}, "
            f"{count(len(gates.lean_names(lean)), 'Lean declaration')}, {count(len(manifest.get('source', [])), 'source')}")


class PackageLane(Lane):
    kind = "package"
    prompt = "package"
    keeps_wip = True

    def elaborates(self, job: Job) -> bool:
        return True

    def check(self, job: Job, ctx: Context, ws: Workspace) -> list[str]:
        problems = super().check(job, ctx, ws)
        pkg = ws.package(ctx.cfg, job.name)
        problems += package_scan(ctx, ws, job.name, pkg)       # the package is in the configuration's mode
        problems += readme_sign_problems(ctx, ws, job.name, pkg / "README.md")      # a new README: every line
        problems += addition_problems(ctx, ws, job.name, pkg, self.gap_mode(job, ctx, ws))
        if not problems:
            problems += elaboration_problems(ctx, ws, pkg / "Suggested.lean")
        if not problems:
            problems += addition_elaboration_problems(ctx, ws, pkg, job.name, self.gap_mode(job, ctx, ws))
        if not problems:
            problems += padding_problems(ctx, ws, pkg / "Suggested.lean")
        return problems

    def finish(self, job: Job, ctx: Context, ws: Workspace) -> str:
        return package_summary(job.name, ws.package(ctx.cfg, job.name))
