"""The `fix` lane: resolve a review's findings.

* `FIX-DESIGN-Name~r` / `FIX-PKG-Name~r`: round r of a design or package, edited in the board's
  package folder only, after the review of round r-1 did not accept it. A fresh independent review
  of round r follows (but for a small repair of a review that found P3 points only, under
  `[board] settle_minor`: `boardpr.minor_settled`).
* `FIX-RT-Name~r`: the repairs after red-team round r, on the pull request branch (only the branch
  owner can push there, so the job names its operator). Port of mk-redfix.sh / mk-redfix2.sh /
  mk-gfix.sh: the brief is the same, the reviews are the round's pass reports, and after the
  repairs the gate must pass before the branch is pushed. A housekeeping comment records the new
  head; it is not a reply to a human review.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path

from .. import additions, board, gates, gitops, prreviews, replies
from ..board import Job
from ..config import adds_to_suppliers, gap_mode
from .base import (CONTENT_COMMENT, CONTENT_PUSH, PULL_REQUEST, PUSH, SUBMITTED, Context, Lane, LaneError, LaneMoot,
                   Workspace, accepted_mode, board_reports, checkout_board_pr, count, dropped_names,
                   ensure_in_order_logged, gate_mode_args, load_order, merged_for, open_cycle_inputs, open_roadmap_prs,
                   order_path, owe, owes, readme_sign_problems, repair_order_file, scan_problems, settle,
                   sibling_checkouts, sibling_readmes, worktree_sign_problems, worktree_text)
from .design import validate_plan
from .errata import pr_state
from .package import (PACKAGE_FILES, addition_elaboration_problems, addition_problems, elaboration_problems,
                      package_gate, package_scan)
from .pr import fresh_worktree, pr_branch_worktree, remove_worktree


# --- before the agent: the package gate on the package as it stands ------------------------------------

GATE_HEADING = "## Gate failures to clear (the submission is refused until these pass)"
# The lines of the supplier-addition checks (`additions.package_problems`, under `[roadmap] supplier_gaps = "add"`).
ADDITION_PROBLEMS = ("README.md line ", "design/plan.json gap ", additions.RECORDS, additions.FOLDER + " ")
HITS_LISTED = 40         # hits listed per failure in the brief (the round log shows three)
COUNT_LINE = re.compile(r"^(?P<key>[a-z][a-z-]*)=\d+: ")


def problem_rule(problem: str, fetch: str) -> str:
    """The gate's rule behind one problem line of the package gate."""
    m = COUNT_LINE.match(problem)
    if m and m.group("key") in gates.GATE_RULES:
        return gates.GATE_RULES[m.group("key")]
    manifest = ("the sources manifest `sources.toml` (schema `tauceti-roadmap-sources/v1`) records every work the "
                "package cites, at least one, each with `id`, `authors`, `title`, `year`, `locator_scheme`, "
                f"`licence_class` and `status`: fetch each cited work with `{fetch} --id KEY --locator-scheme theorem "
                "--locator \"Theorem 2.3\" --cited-for \"1.2\" \"<citation>\"`, which records its entry (a work "
                "behind a paywall is recorded as `uncertified` with its locator), as the section on sources below says")
    if problem.startswith("missing "):
        return (f"a package folder holds {', '.join(PACKAGE_FILES)}"
                + ("; " + manifest if "sources.toml" in problem else ""))
    if problem.startswith("sources.toml"):
        return manifest
    if problem.startswith(ADDITION_PROBLEMS):
        return gates.GATE_RULES["gaps"]
    if problem.startswith("README names gap:"):
        return ("every `gap:<slug>` the README names is declared in the top-level `gaps` of design/plan.json, with "
                "`needs`, `supplier` and `section`")
    return "the worker's package check"


def gate_section(problems: list[str], result: gates.GateResult | None, repairs: list[str], fetch: str) -> str:
    """The brief's section on the package gate run before the agent: each failure as the round log
    shows it, its rule and every hit; and what the worker repaired itself. '' when there is neither."""
    if not problems and not repairs:
        return ""
    lines = [GATE_HEADING, ""]
    if problems:
        lines += [("The worker ran the package gate on the package as checked out, before this round, and it "
                   "failed. Clearing these failures is part of this round's work, beside the findings and whatever "
                   "they say (it is not widening the scope): the worker runs the same gate after you and refuses the "
                   "submission while any of them remains. Each item is the gate's own line, then its rule and its "
                   "hits (line numbers of README.md or Suggested.lean)."), ""]
        for problem in problems:
            lines += [f"- {problem}", f"  - Rule: {problem_rule(problem, fetch)}."]
            m = COUNT_LINE.match(problem)
            hits = (result.details.get(m.group("key"), []) if result is not None and m else [])
            for h in hits[:HITS_LISTED]:
                lines.append(f"  - line {h.line}: {h.text}" if isinstance(h, gates.Hit) else f"  - {h}")
            if len(hits) > HITS_LISTED:
                lines.append(f"  - ... and {len(hits) - HITS_LISTED} more of the same kind")
        lines += ["", "Say in the report, after the finding sections, what you changed for each of them."]
    if repairs:
        lines += ["", "Repaired by the worker before this round, mechanically (no longer a gate failure; do not undo "
                  "it): " + "; ".join(repairs) + ". GitHub gives every heading its own id, so those tags were residue; "
                  "a section tag's anchor (`<a id=\"7k2qxm\"></a>` glued to a unit's heading or bold label) is not, "
                  "and the worker left every section tag as it was."]
    return "\n".join(lines)


def pre_gate(lane: Lane, job: Job, ctx: Context, ws: Workspace) -> str:
    """Before the agent runs: the anchor tags of the package README removed (with its internal links
    pointed at the heading slugs), then the package gate on the package as checked out. Returns the
    brief's section on what fails ('' when the gate passes and nothing was repaired)."""
    pkg = ws.package(ctx.cfg, job.name)
    readme, repairs = pkg / "README.md", []
    if readme.is_file():
        fixed = gates.strip_anchors(readme.read_text(encoding="utf-8"))
        if fixed.removed:
            readme.write_text(fixed.text, encoding="utf-8")
            repairs.append(fixed.summary())
    mode = lane.gap_mode(job, ctx, ws)
    problems = scan_in_mode(ctx, ws, job.name, pkg, mode)        # the post-agent check's own lines
    problems += addition_problems(ctx, ws, job.name, pkg, mode)
    result = package_gate(ctx, ws, job.name, pkg, mode)[1] if any(COUNT_LINE.match(p) for p in problems) else None
    if problems or repairs:
        found = [f"{count(len(problems), 'gate failure')} in the brief"] if problems else []
        lane.note(ws, "before the agent: " + "; ".join(repairs + found))
    # The README the agent starts from: the check of its supplier lines after it reads only what the agent changes.
    ws.extra["readme_before"] = readme.read_text(encoding="utf-8") if readme.is_file() else ""
    return gate_section(problems, result, repairs, lane.fetch_command(job, ctx, ws))


def worktree_elaboration_problems(ctx: Context, ws: Workspace, name: str) -> list[str]:
    """On a pull request branch the targeted build (`[gates] build`) elaborates Suggested.lean; without
    a build command, `[gates] elaborate` runs in the worktree, wired to the shared packages like the
    content checkout, and says so when it cannot."""
    if ctx.cfg.gates.build or not ctx.cfg.gates.elaborate:
        return []
    lean = ws.workdir / ctx.cfg.roadmap.active_dir / name / "Suggested.lean"
    return elaboration_problems(ctx, ws, lean, where=ws.workdir)


GAPS_ONLY = (" (its top-level `gaps` list only: a supplier gap the package needs, with `slug`, `needs`, `supplier` "
             "and `section`, and the same slug under the README's \"Exact supplier contracts\"; nothing else in it "
             "changes)")
# Under `[roadmap] supplier_gaps = "add"` a package declares no gap (`sections/package-gaps.add.md`): the note
# above would have the repair write the `gap:<slug>` that `additions.package_problems` refuses.
PLAN_AS_ACCEPTED = (" (it stays as the accepted design has it: a statement found missing now gets no new `gaps` "
                    "entry, and the README names no `gap:<slug>`; write such a statement as a supplier addition, "
                    "or as a section of this roadmap, as the section on supplier additions says; one change is made "
                    "to the plan: an entry of its top-level `gaps` list whose statement turns out to be stated "
                    "already is removed, with the `gap:<slug>` prerequisites that name it, the README cites what "
                    "states it, and the report names the entry and what states it)")


def scan_in_mode(ctx: Context, ws: Workspace, name: str, pkg: Path, mode: str) -> list[str]:
    """`package_scan` in the `[roadmap] supplier_gaps` mode `mode` the lane holds the package to (a red-team fix
    holds it to the mode it was accepted in, which may not be the configuration's)."""
    return package_scan(ctx, ws, name, pkg) if mode == gap_mode(ctx.cfg) else package_scan(ctx, ws, name, pkg, mode)


def carried_suppliers(ctx: Context, pkg: Path, name: str, wt: Path, mode: str) -> list[str]:
    """Under `[roadmap] supplier_gaps = "add"` (`mode`): the package's additions applied to the supplier folders of
    the worktree `wt`, and the roadmap's citations of them made to follow there (`additions.write_package`), so
    that a build there builds the suppliers and the files that import them. Returns the supplier folders whose
    `Suggested.lean` changed."""
    if mode != "add" or not (pkg / additions.RECORDS).is_file():
        return []
    active = wt / ctx.cfg.roadmap.active_dir
    _written, leans, ids, problems = additions.write_package(pkg, name, active)
    additions.rewrite_roadmap(active, name, ids)
    return [] if problems else leans


def findings_listing(reviews: list[tuple[str, str]]) -> str:
    """The brief's sentence naming the findings by the qualified ids that head the report's sections,
    when the reviews in scope number their findings alike (`prreviews.review_findings`); '' when the
    reviews' own ids name them."""
    found = prreviews.review_findings(reviews)
    if not any("/" in fid for fid, _sev, _title, _body in found):
        return ""
    return ("\n\nThe findings, by the qualified ids that head the report's sections: "
            + ", ".join(f"`{fid}` ({sev or 'P?'})" for fid, sev, _title, _body in found) + ".")


def files_list(paths: list[str], package_stage: bool, adding: bool = False) -> str:
    """The FILES of a fix brief; at the package stage the design's plan.json is editable in its gaps only,
    and under `[roadmap] supplier_gaps = "add"` (`adding`) it gains no gap there."""
    note = (PLAN_AS_ACCEPTED if adding else GAPS_ONLY) if package_stage else ""
    return "\n".join(f"- `{f}`" + (note if f.endswith("design/plan.json") else "") for f in paths)


def plan_repair_problems(ws: Workspace, plan: Path, name: str) -> list[str]:
    """What the repair of a design broke in its plan.json: the problems `validate_plan` finds in it now and did
    not find before the repair (the plan at the checkout's HEAD), so that a repair answers for its own changes
    and not for what an earlier check let through. The two are compared line by line, and a line names its
    target or gap: a repair that renames one whose line stood before answers for that line under the new name,
    and one that mends a plan the check could not read before answers for every line the mended plan shows.
    A plan that does not parse is reported by the submission check (`board.file_problems`)."""
    def found(text: str) -> list[str] | None:
        try:
            data = json.loads(text)
            return validate_plan(data, name) if isinstance(data, dict) else ["plan.json: not a JSON object"]
        except ValueError:
            return None
        except (AttributeError, TypeError) as exc:
            return [f"plan.json: not in the shape of a plan ({exc})"]
    if not plan.is_file():
        return []
    after = found(plan.read_bytes().decode("utf-8", errors="replace"))
    if not after:
        return []
    before = found(str(gitops.git(ws.board, "show", f"HEAD:{plan.relative_to(ws.board).as_posix()}", check=False)))
    return [p for p in after if p not in (before or [])]


ADDITION_FILES = ("- `{pkg}/additions.json` and the units under `{pkg}/additions/` (`<slug>.md`, `<slug>.lean`): the "
                  "supplier additions, as the section on supplier additions says")
WORKTREE_ADDITIONS = ("- another roadmap's folder in the worktree: a supplier addition only (a new section at the end "
                      "of one of its layers, and its signature), as the section on supplier additions says")


def unanswered_gaps(lane: Lane, job: Job, ctx: Context, ws: Workspace) -> list[str]:
    """Under `[roadmap] supplier_gaps = "add"`: the findings about a gap that the repair report marks not
    actionable, when the finding names a roadmap on main other than this one (`additions.gap_left_unanswered`).
    The repair of a design is told what a design can do about it."""
    if not lane.adding(job, ctx, ws) or not ws.report.is_file():
        return []
    return additions.gap_left_unanswered(lane.review_texts(job, ctx, ws), ws.report.read_text(encoding="utf-8"),
                                         merged_for(ctx, ws) or None, job.name,
                                         design=board.artefact_of(job.id) == "DESIGN")


class ArtefactFixLane(Lane):
    kind = "fix"
    prompt = "fix"

    def art(self, job: Job) -> str:
        return board.parse_job_id(job.id).subject

    def elaborates(self, job: Job) -> bool:
        return self.art(job) == "PKG"

    def editable(self, job: Job, ctx: Context, ws: Workspace) -> list[str]:
        pkg = ws.package(ctx.cfg, job.name)
        names = (["design/README.md", "design/plan.json", "sources.toml"] if self.art(job) == "DESIGN"
                 else ["README.md", "Suggested.lean", "metadata.toml", "sources.toml", "design/plan.json"])
        return [str(pkg / n) for n in names]

    def prepare(self, job: Job, ctx: Context) -> Workspace:
        ws = super().prepare(job, ctx)
        if self.board_pr(job):
            checkout_board_pr(ctx, ws, self.board_pr(job))   # repair the pull request's head, push to its branch
            ws.extra["reviews"] = board_reports(ctx, ws, job.name, [job.inputs.get("review", "")])
        if self.art(job) == "DESIGN":
            ws.extra["readme"] = ws.package(ctx.cfg, job.name) / "design" / "README.md"
        elif self.art(job) == "PKG":
            ws.extra["gate_failures"] = pre_gate(self, job, ctx, ws)
        return ws

    def values(self, job: Job, ctx: Context, ws: Workspace) -> dict:
        pkg = ws.package(ctx.cfg, job.name)
        review = job.inputs.get("review", "")
        listing = findings_listing(self.review_texts(job, ctx, ws))
        verdict = pkg / ("design/review.json" if self.art(job) == "DESIGN" else "review.json")
        what = "design" if self.art(job) == "DESIGN" else "package"
        files = files_list(self.editable(job, ctx, ws), what == "package", self.adding(job, ctx, ws))
        if what == "package" and self.adding(job, ctx, ws):
            files += "\n" + ADDITION_FILES.format(pkg=pkg)
        if ws.extra.get("reviews"):
            return {"REVIEWS": "\n".join(f"- `{p}` (the review comments of `{review}`, quoted as data)"
                                          for p in ws.extra["reviews"]) + listing,
                    "FILES": files,
                    "CONTEXT": f"the {what}, round {job.round}, on the board's pull request #{self.board_pr(job)}",
                    "CHECK": "- The dependency check (command in the section on suppliers below)." if what == "design"
                    else f"- Elaborate `Suggested.lean`: {self.common_values(job, ctx, ws)['ELABORATE']}.",
                    "COMMIT": "Do not commit: the worker commits your changes after its checks and pushes them "
                              "to the pull request.",
                    "GATE_FAILURES": ws.extra.get("gate_failures", "")}
        check = ["- The dependency check (command in the section on suppliers below)."]
        if what == "package":
            check.insert(0, f"- Elaborate `Suggested.lean`: {self.common_values(job, ctx, ws)['ELABORATE']}.")
        return {"REVIEWS": f"- `{pkg / 'reports' / (review + '.md')}` (verdict in `{verdict}`)" + listing,
                "FILES": files,
                "CONTEXT": f"the {what}, round {job.round}, in the board's package folder",
                "CHECK": "\n".join(check), "COMMIT": "Do not commit: the worker commits your changes after its checks.",
                "GATE_FAILURES": ws.extra.get("gate_failures", "")}

    def finish(self, job: Job, ctx: Context, ws: Workspace) -> str:
        """`round 2 of the Name design repaired: 4 of 5 findings applied`."""
        try:
            rows = replies.dispositions(ws.report.read_text(encoding="utf-8"))
        except OSError:
            rows = []
        applied = sum(1 for _f, how in rows if how.lower().startswith("applied"))
        settled = sum(1 for _f, how in rows if replies.NOT_ACTIONABLE.match(how.strip()))
        what = "design" if self.art(job) == "DESIGN" else "package"
        return (f"round {job.round} of the {job.name} {what} repaired: {applied} of {count(len(rows), 'finding')} applied"
                + (f", {settled} not actionable in this package" if settled else ""))

    def review_texts(self, job: Job, ctx: Context, ws: Workspace) -> list[tuple[str, str]]:
        """The review this round answers, as (job id, text): its comments on the board pull request
        (fetched into the scratch folder), else its report on the board."""
        review = job.inputs.get("review", "")
        reports = ws.package(ctx.cfg, job.name) / "reports"
        paths = ws.extra.get("reviews") or [reports / (review + ".md")]
        return [(review, Path(p).read_text(encoding="utf-8")) for p in paths if Path(p).is_file()]

    def check(self, job: Job, ctx: Context, ws: Workspace) -> list[str]:
        problems = super().check(job, ctx, ws)
        if ws.report.is_file() and not replies.parse_findings(ws.report.read_text(encoding="utf-8")):
            problems.append("report: no finding sections in the required heading style")
        elif ws.report.is_file():
            problems += replies.coverage_problems(self.review_texts(job, ctx, ws),
                                                  ws.report.read_text(encoding="utf-8"))
        problems += unanswered_gaps(self, job, ctx, ws)
        if self.art(job) == "DESIGN":
            problems += plan_repair_problems(ws, ws.package(ctx.cfg, job.name) / "design" / "plan.json", job.name)
        elif self.art(job) == "PKG":
            pkg = ws.package(ctx.cfg, job.name)
            problems += scan_in_mode(ctx, ws, job.name, pkg, self.gap_mode(job, ctx, ws))
            problems += readme_sign_problems(ctx, ws, job.name, pkg / "README.md", ws.extra.get("readme_before"))
            problems += addition_problems(ctx, ws, job.name, pkg, self.gap_mode(job, ctx, ws))
            if not problems:
                problems += elaboration_problems(ctx, ws, pkg / "Suggested.lean")
            if not problems:
                problems += addition_elaboration_problems(ctx, ws, pkg, job.name, self.gap_mode(job, ctx, ws))
        return problems


class RedTeamFixLane(Lane):
    kind = "fix"
    prompt = "fix"

    def review_texts(self, job: Job, ctx: Context, ws: Workspace) -> list[tuple[str, str]]:
        """The round's pass reports, as (job id, text): fetched into the scratch folder, else on the board."""
        passes = job.inputs.get("reviews", [])
        reports = ws.package(ctx.cfg, job.name) / "reports"
        paths = ws.extra.get("reviews") or [reports / (r + ".md") for r in passes]
        return [(r, Path(p).read_text(encoding="utf-8")) for r, p in zip(passes, paths) if Path(p).is_file()]

    def records_author(self, job: Job) -> bool:
        return False

    def gap_mode(self, job: Job, ctx: Context, ws: Workspace) -> str:
        """On the board pull request, the mode the package was accepted in (`accepted_mode`); on a roadmap pull
        request, the mode its port fixed (`base.pr_mode`, read in `prepare`). A red team follows them."""
        if self.board_pr(job):
            return accepted_mode(ctx.cfg, job)
        return ws.extra.get("pr_mode") or accepted_mode(ctx.cfg, job)

    def elaborates(self, job: Job) -> bool:
        return bool(self.board_pr(job))      # on the pull request branch the worktree builds instead

    # -- on the board pull request (the red team runs on the package before the port) --
    def files(self, job: Job, ctx: Context, ws: Workspace) -> list:
        pkg = ws.package(ctx.cfg, job.name)
        return [pkg / f for f in ("README.md", "Suggested.lean", "metadata.toml", "sources.toml", "design/plan.json")]

    def board_values(self, job: Job, ctx: Context, ws: Workspace) -> dict:
        elaborate = self.common_values(job, ctx, ws)["ELABORATE"]
        return {"REVIEWS": "\n".join(f"- `{p}`" for p in ws.extra["reviews"])
                + "\n\nThese are internal adversarial red-team reviews by different agents; treat them exactly like an "
                  "external review, including disputing findings whose witness does not hold."
                + findings_listing(self.review_texts(job, ctx, ws)),
                "FILES": files_list([str(p) for p in self.files(job, ctx, ws)], True, self.adding(job, ctx, ws))
                + ("\n" + ADDITION_FILES.format(pkg=ws.package(ctx.cfg, job.name))
                   if self.adding(job, ctx, ws) else ""),
                "CONTEXT": f"red-team round {job.round} on the board's pull request #{self.board_pr(job)}",
                "CHECK": f"- Elaborate `Suggested.lean`: {elaborate}.\n- The dependency check (command in the section "
                         "on suppliers below).",
                "COMMIT": "Do not commit: the worker builds the module, commits your changes after its checks and "
                          "pushes them to the pull request.",
                "GATE_FAILURES": ws.extra.get("gate_failures", "")}

    def board_check(self, job: Job, ctx: Context, ws: Workspace) -> list[str]:
        """The package's text gates, its elaboration, and the targeted build of the module in a fresh
        checkout of the roadmap repository with the package copied into its folder."""
        problems = Lane.check(self, job, ctx, ws)
        if ws.report.is_file() and not replies.parse_findings(ws.report.read_text(encoding="utf-8")):
            problems.append("report: no finding sections in the required heading style")
        elif ws.report.is_file():
            problems += replies.coverage_problems(self.review_texts(job, ctx, ws),
                                                  ws.report.read_text(encoding="utf-8"))
        problems += unanswered_gaps(self, job, ctx, ws)
        pkg = ws.package(ctx.cfg, job.name)
        mode = self.gap_mode(job, ctx, ws)
        problems += scan_in_mode(ctx, ws, job.name, pkg, mode)
        problems += readme_sign_problems(ctx, ws, job.name, pkg / "README.md", ws.extra.get("readme_before"))
        problems += addition_problems(ctx, ws, job.name, pkg, mode)
        if problems:
            return problems
        problems += elaboration_problems(ctx, ws, pkg / "Suggested.lean")
        problems += addition_elaboration_problems(ctx, ws, pkg, job.name, mode)
        cfg = ctx.cfg
        if cfg.gates.build and ws.extra.get("lake") is not None and ws.extra["lake"].ready:
            # A throwaway worktree (never under build/, which holds the worker's own briefs).
            wt = fresh_worktree(ctx, ws.content, job.name, "buildcheck")
            try:
                folder = wt / cfg.roadmap.active_dir / job.name
                folder.mkdir(parents=True, exist_ok=True)
                for f in ("README.md", "Suggested.lean", "metadata.toml"):
                    if (pkg / f).is_file():
                        shutil.copy2(pkg / f, folder / f)
                modules = gates.build_targets(wt, cfg.roadmap.active_dir, job.name)
                for supplier in carried_suppliers(ctx, pkg, job.name, wt, mode):     # its supplier additions too
                    more = gates.build_targets(wt, cfg.roadmap.active_dir, supplier).split()
                    modules += "".join(f" {m}" for m in more if m not in modules.split())
                problems += gates.build_problems(wt, cfg.gates.build.format(module=modules))
            finally:
                remove_worktree(ws.content, wt)
        return problems

    def prepare(self, job: Job, ctx: Context) -> Workspace:
        if self.board_pr(job):
            ws = Lane.prepare(self, job, ctx)
            checkout_board_pr(ctx, ws, self.board_pr(job))
            prs = open_roadmap_prs(ctx)
            ws.extra.update(prs=prs, siblings=sibling_checkouts(ctx, prs, skip=job.name),
                            reviews=board_reports(ctx, ws, job.name, job.inputs.get("reviews", [])))
            pkg = ws.package(ctx.cfg, job.name)
            ws.extra["readme"] = pkg / "README.md"
            texts = [(pkg / f).read_text(encoding="utf-8") if (pkg / f).is_file() else "" for f in ("README.md", "Suggested.lean")]
            ws.extra["order_notes"] = ensure_in_order_logged(ctx, ws, job.name, *texts)
            ws.extra["gate_failures"] = pre_gate(self, job, ctx, ws)
            return ws
        ws = super().prepare(job, ctx)
        pr = int(job.inputs.get("pr") or 0)
        prs = open_roadmap_prs(ctx)
        mine = next((p for p in prs if p["pr"] == pr), None)
        if not mine:
            # A merged pull request takes no repair on its branch, and what would follow (the next red-team
            # round on it) has no head to read; one closed without a merge may be reopened, and since nothing
            # files this repair again, it waits.
            if pr_state(ctx, pr) == "merged":
                raise LaneMoot(f"pull request #{pr} was merged")
            raise LaneError(f"pull request #{pr} is not an open roadmap pull request")
        ws.extra.update(prs=prs, siblings=sibling_checkouts(ctx, prs, skip=job.name), pr=pr, branch=mine["branch"])
        if adds_to_suppliers(ctx.cfg):
            ws.extra["pr_mode"] = mine.get("mode") or gap_mode(ctx.cfg)
        wt, head = pr_branch_worktree(ctx, ws.content, job.name, pr, mine["branch"], ws)
        ws.workdir, ws.extra["head"] = wt, head
        ws.extra["readme"] = wt / ctx.cfg.roadmap.active_dir / job.name / "README.md"
        return ws

    def values(self, job: Job, ctx: Context, ws: Workspace) -> dict:
        if self.board_pr(job):
            return self.board_values(job, ctx, ws)
        cfg, folder = ctx.cfg, f"{ctx.cfg.roadmap.active_dir}/{job.name}"
        reports = ws.package(cfg, job.name) / "reports"
        reviews = "\n".join(f"- `{reports / (r + '.md')}`" for r in job.inputs.get("reviews", []))
        build = (cfg.gates.build.format(module=gates.build_targets(ws.workdir, cfg.roadmap.active_dir, job.name))
                 if cfg.gates.build else "")
        gate = ctx.cli("gate", str(ws.workdir), job.name, "--base", f"origin/{cfg.project.branch}",
                       *gate_mode_args(cfg, self.gap_mode(job, ctx, ws)))
        return {"REVIEWS": reviews + "\n\nThese are internal adversarial red-team reviews by different agents; treat "
                "them exactly like an external review, including disputing findings whose witness does not hold."
                + findings_listing(self.review_texts(job, ctx, ws)),
                "FILES": f"- `{ws.workdir / folder / 'README.md'}`\n- `{ws.workdir / folder / 'Suggested.lean'}`"
                + ("\n" + WORKTREE_ADDITIONS if self.adding(job, ctx, ws) else ""),
                "CONTEXT": f"red-team round {job.round} on pull request #{ws.extra['pr']}, branch `{ws.extra['branch']}`",
                "CHECK": (f"    {build}\n\n" if build else "") + f"    {gate}",
                "COMMIT": (f"Then `git add {folder} && git commit -m \"{job.name}: red-team repairs (<your summary, at most "
                           "15 words>)\"` on the checked-out branch. Do not push."),
                "GATE_FAILURES": ""}

    def check(self, job: Job, ctx: Context, ws: Workspace) -> list[str]:
        if self.board_pr(job):
            return self.board_check(job, ctx, ws)
        problems = super().check(job, ctx, ws)
        if ws.report.is_file() and not replies.parse_findings(ws.report.read_text(encoding="utf-8")):
            problems.append("report: no finding sections in the required heading style")
        elif ws.report.is_file():
            problems += replies.coverage_problems(self.review_texts(job, ctx, ws),
                                                  ws.report.read_text(encoding="utf-8"))
        problems += unanswered_gaps(self, job, ctx, ws)
        if gitops.git(ws.workdir, "rev-parse", "HEAD").strip() == ws.extra["head"]:
            problems.append("no repair commit on the pull request branch")
        if gitops.git(ws.workdir, "status", "--short").strip():
            problems.append("uncommitted changes left in the worktree")
        if problems:
            return problems
        # A repair that names a supplier the order lists after the roadmap: the job's board submission
        # carries the board checkout's order, with the roadmap moved after its last supplier.
        folder = ws.workdir / ctx.cfg.roadmap.active_dir / job.name
        texts = [worktree_text(ws, folder / f, errors="strict") or "" for f in ("README.md", "Suggested.lean")]
        order = load_order(repair_order_file(ctx, ws, job.name, *texts, order_path(ctx.cfg, ws.board, ws.content),
                                             carry=True))
        opts = gates.GateOptions.from_config(ctx.cfg, order=order or None, dropped=dropped_names(ctx.cfg),
                                             siblings=sibling_readmes(ctx.state, ctx.cfg.roadmap.active_dir, ws.extra["prs"]),
                                             merged=merged_for(ctx, ws), **open_cycle_inputs(ctx, ws))
        opts.supplier_gaps = self.gap_mode(job, ctx, ws)
        result = gates.run_gate(ws.workdir, job.name, opts, base=f"origin/{ctx.cfg.project.branch}",
                                build_cmd=ctx.cfg.gates.build)
        ws.extra["gate"] = result
        return (problems + scan_problems(result) + worktree_elaboration_problems(ctx, ws, job.name)
                + worktree_sign_problems(ctx, ws, job.name, job.name, ws.extra["head"]))

    def finish(self, job: Job, ctx: Context, ws: Workspace) -> str:
        if self.board_pr(job):
            return f"red-team round {job.round} repaired on #{self.board_pr(job)}"
        new = gitops.git(ws.workdir, "rev-parse", "HEAD").strip()
        if new == ws.extra["head"]:
            raise LaneError("the head did not move; nothing to push")
        if ctx.dry_run:
            return f"[dry-run] would push {new[:7]} to {ws.extra['branch']}"
        repo, pr = ctx.cfg.repositories.content, ws.extra["pr"]
        if owes(ctx, job, CONTENT_PUSH):
            fork = gitops.ensure_fork(ctx.gh, repo, ctx.operator)
            base = ws.extra.get("push_base") or ws.extra["head"]
            owe(ctx, job, ws, (CONTENT_PUSH, CONTENT_COMMENT, PUSH, PULL_REQUEST, SUBMITTED),
                content={"sha": new, "base": base, "branch": ws.extra["branch"], "repo": fork, "pr": pr})
            self.push(lambda: gitops.push(ws.workdir, fork, ws.extra["branch"], expected=base))
            settle(ctx, job, CONTENT_PUSH)
        self.await_pr_head(ctx, repo, pr, new, then="no repair comment posted")
        if owes(ctx, job, CONTENT_COMMENT):
            rows = replies.dispositions(ws.report.read_text(encoding="utf-8"))
            applied = sum(1 for _, how in rows if how.startswith("applied"))
            body = (f"Red-team repairs at `{new[:7]}`: {applied} of {len(rows)} internal findings applied, the rest "
                    f"disputed with evidence. {replies.validation_sentence(new[:7], ws.extra['gate'])}")
            self.comment_once(ctx, repo, pr, body, lambda text: text.strip() == body.strip(), review=True)
            settle(ctx, job, CONTENT_COMMENT)
        return f"red-team round {job.round} repaired on #{pr} at {new[:7]}"
