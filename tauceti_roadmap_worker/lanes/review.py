"""The `review` lane: an independent review of a design or a package, read-only on the artefact.
The one file it may add to is the sources manifest, where it records what it fetched to check a
locator; the author's entries stay as they were.

The reviewer is never the author's operator: `independent_of` lists every job that wrote the
round under review, and both the lease namespace (before the run) and the intake (on submission)
refuse a reviewer who did any of them. Source locators are checked on a seeded sample: the seed is
the job id, so the sample is reproducible and differs between rounds.
"""

from __future__ import annotations

import hashlib
import json
import random
import tomllib

from .. import additions, board, gitops, prreviews, sources
from ..board import Job
from ..config import stamp, stamped
from ..gh import GHError
from ..gates import readme_targets
from .base import Context, Lane, Workspace, board_reports, checkout_board_pr, citable_names, count
from .design import manifest_problems
from .package import build_tauceti_imports

SAMPLE_SIZE = 15
STATUSES = ("accepted", "needs_changes", "rejected")      # a review's verdicts (a pull-request review has one more)


def sample_items(readme: str) -> list[str]:
    """The README's targets, in order, as the summaries count them (`gates.readme_targets`): the
    `### k.n` subsections of its layers, else the bold target names inside them."""
    return readme_targets(readme)


def seeded_sample(items: list[str], k: int, seed: str) -> list[str]:
    """k items chosen reproducibly from the seed, kept in document order."""
    if len(items) <= k:
        return list(items)
    rng = random.Random(int.from_bytes(hashlib.sha256(seed.encode()).digest()[:8], "big"))
    picked = set(rng.sample(range(len(items)), k))
    return [item for i, item in enumerate(items) if i in picked]


def verdict_problems(data: dict, job_id: str, declared: set[str] | None = None, subject: str = "design",
                     adding: bool = False, statuses: tuple[str, ...] = STATUSES) -> list[str]:
    """`subject`: a package acceptance lists no finding at all (the same rule as the pull-request
    review: a repair, whatever its priority, is requested with `needs_changes` and applied by a fix
    round before the package is ported; under `[board] settle_minor` the intake records the
    acceptance itself once the repair of a review with P3 findings only is in, `boardpr.accept_settled`);
    a design acceptance may carry non-blocking notes. `adding` (`[roadmap] supplier_gaps = "add"`): no
    acceptance is conditional on gaps, so a verdict that names any is refused. `statuses`: the verdicts
    the review may give (a pull-request review's include `scope_check`)."""
    review = data.get("review") if isinstance(data, dict) else None
    if not isinstance(review, dict):
        return ["verdict file: no review object"]
    problems = []
    if review.get("status") not in statuses:
        problems.append(f"verdict file: status must be {', '.join(statuses[:-1])} or {statuses[-1]}")
    if review.get("reviewer") != f"independent-review-{job_id}":
        problems.append(f"verdict file: reviewer must be independent-review-{job_id}")
    if review.get("status") == "accepted" and int(review.get("blocking") or 0) > 0:
        problems.append("verdict file: accepted with blocking findings")
    elif review.get("status") == "accepted" and subject == "package" and int(review.get("findings") or 0) > 0:
        problems.append("verdict file: a package acceptance lists no finding (request the repairs with needs_changes)")
    conditional = review.get("conditional_gaps")
    if adding and conditional:
        problems.append("verdict file: no acceptance is conditional on gaps (a roadmap leaves none): drop "
                        "`conditional_gaps`; a statement a supplier lacks is a supplier addition or a finding")
    elif conditional is not None:
        if not isinstance(conditional, list) or not all(isinstance(g, str) for g in conditional):
            problems.append("verdict file: conditional_gaps must be a list of gap slugs")
        elif conditional and review.get("status") != "accepted":
            problems.append("verdict file: conditional_gaps belong to an acceptance only")
        elif declared is not None and set(conditional) - declared:
            problems.append("verdict file: conditional_gaps names gaps the plan does not declare: "
                            + ", ".join(sorted(set(conditional) - declared)))
    return problems


def declared_slugs(pkg) -> set[str] | None:
    """The gap slugs a roadmap's design/plan.json declares, or None when it cannot be read."""
    try:
        plan = json.loads((pkg / "design" / "plan.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return plan_slugs(plan) if isinstance(plan, dict) else None


def plan_slugs(plan) -> set[str]:
    """The gap slugs a parsed plan declares (none when it is not a plan object)."""
    if not isinstance(plan, dict):
        return set()
    return {str(g.get("slug") or g.get("id")) for g in plan.get("gaps", []) if isinstance(g, dict)}


def review_summary(what: str, verdict: dict, report: str) -> str:
    """`review of the Name package, round 2 at abc1234: needs changes, 5 findings (2 P1/P2)`: the
    findings are the report's `## R01 (P1)` blocks, else the verdict file's blocking count."""
    findings, _rest = prreviews.report_findings(report)
    blocking = sum(1 for severity, _t, _b in findings if severity in ("P1", "P2"))
    if not findings:
        blocking = int(verdict.get("blocking") or 0)
    status = str(verdict.get("status") or "?").replace("_", " ")
    tally = f"{count(len(findings), 'finding')} ({blocking} P1/P2)" if findings else f"{blocking} blocking"
    return f"{what}: {status}, {tally}"


NOTES_FILE = "MAINTAINER-NOTES.md"


def maintainer_notes(ctx: Context, ws: Workspace, name: str):
    """The notes a maintainer left for the reviews of this roadmap
    (`packages/<Name>/reports/MAINTAINER-NOTES.md` on the board's main), fetched into the scratch
    folder; None when there are none. Read from main, like the earlier reviews, since the checkout may
    be a pull request's branch. The notes are claims for the reviewer to check, never findings."""
    pkg = board.package_dir(ctx.cfg.board.packages_dir, name)
    try:
        text = ctx.gh.raw_file(ctx.cfg.repositories.packages_repo(), f"{pkg}/reports/{NOTES_FILE}") if ctx.gh else ""
    except GHError:
        text = ""
    local = ws.board / pkg / "reports" / NOTES_FILE
    if not text and not ctx.gh and local.is_file():
        text = local.read_text(encoding="utf-8")
    if not text.strip():
        return None
    path = ws.scratch / "maintainer-notes.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class ReviewLane(Lane):
    kind = "review"
    prompt = "review"
    manifest_add_only = True

    def subject(self, job: Job) -> str:
        return "design" if board.parse_job_id(job.id).subject == "DESIGN" else "package"

    def elaborates(self, job: Job) -> bool:
        return self.subject(job) == "package"       # the reviewer elaborates with the brief's command

    def prepare(self, job: Job, ctx: Context) -> Workspace:
        ws = super().prepare(job, ctx)
        if self.board_pr(job):
            checkout_board_pr(ctx, ws, self.board_pr(job))   # the design or package under review is its head
        if self.elaborates(job):
            build_tauceti_imports(ctx, ws, job.name)         # the reviewer's `lake env lean` finds their object files
        if self.subject(job) == "design":
            # The dependency check runs on the design's README: the package README does not exist yet.
            ws.extra["readme"] = ws.package(ctx.cfg, job.name) / "design" / "README.md"
        return ws

    def comment_body(self, job: Job, ctx: Context, ws: Workspace) -> str:
        try:
            review = json.loads(self.verdict_file(job, ctx, ws).read_text(encoding="utf-8"))["review"]
            status, conditional = review["status"], review.get("conditional_gaps") or []
        except (OSError, ValueError, KeyError, TypeError):
            status, conditional = "needs_changes", []
        if self.adding(job, ctx, ws):
            conditional = None                 # no acceptance is conditional on gaps: the line is not written
        return prreviews.render(prreviews.review_head(ctx.agent, ws.extra["head"]), status,
                                ws.report.read_text(encoding="utf-8"), self.marker(job, ctx, ws),
                                conditional if status == "accepted" and isinstance(conditional, list) else None)

    def finish(self, job: Job, ctx: Context, ws: Workspace) -> str:
        try:
            verdict = json.loads(self.verdict_file(job, ctx, ws).read_text(encoding="utf-8"))["review"]
            report = ws.report.read_text(encoding="utf-8") if ws.report.is_file() else ""
        except (OSError, ValueError, KeyError, TypeError):
            return ""
        at = f" at {ws.extra['head'][:7]}" if self.board_pr(job) and ws.extra.get("head") else ""
        what = f"review of the {job.name} {self.subject(job)}, round {job.round}{at}"
        return review_summary(what, verdict if isinstance(verdict, dict) else {}, report)

    def submit_on_board_pr(self, job: Job, ctx: Context, ws: Workspace, summary: str) -> str:
        """The review as a comment on the pull request, in the shape the board reads."""
        return self.comment_submission(job, ctx, ws, self.comment_body(job, ctx, ws))

    def files(self, job: Job, ctx: Context, ws: Workspace) -> list[str]:
        pkg = ws.package(ctx.cfg, job.name)
        if self.subject(job) == "design":
            return [str(pkg / "design" / "README.md"), str(pkg / "design" / "plan.json"), str(pkg / "sources.toml")]
        files = [str(pkg / f) for f in ("README.md", "Suggested.lean", "metadata.toml", "sources.toml")]
        if self.adding(job, ctx, ws):         # the supplier additions the package carries are reviewed with it
            root = pkg / additions.FOLDER
            files += [str(p) for p in [pkg / additions.RECORDS, *(sorted(root.rglob("*")) if root.is_dir() else [])]
                      if p.is_file()]
        return files

    def scrub_outputs(self, job: Job, ctx: Context, ws: Workspace) -> list:
        """The base scrub, and under `[roadmap] supplier_gaps = "add"` the mode stamp in the verdict record
        (`config.STAMP`): a verdict without it was made under "contract", and is read so after a switch."""
        changed = super().scrub_outputs(job, ctx, ws)
        path = self.verdict_file(job, ctx, ws)
        if self.adding(job, ctx, ws) and path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                data = None
            if isinstance(data, dict) and isinstance(data.get("review"), dict) and stamped(data["review"]) != "add":
                data["review"].update(stamp("add"))
                path.write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
                changed.append(path)
        return changed

    def verdict_file(self, job: Job, ctx: Context, ws: Workspace):
        pkg = ws.package(ctx.cfg, job.name)
        return pkg / "design" / "review.json" if self.subject(job) == "design" else pkg / "review.json"

    def values(self, job: Job, ctx: Context, ws: Workspace) -> dict:
        pkg = ws.package(ctx.cfg, job.name)
        readme = pkg / ("design/README.md" if self.subject(job) == "design" else "README.md")
        items = sample_items(readme.read_text(encoding="utf-8")) if readme.is_file() else []
        sample = seeded_sample(items, SAMPLE_SIZE, job.id)
        j = board.parse_job_id(job.id)
        previous = ""
        if j.round > 1:
            prev_id = board.format_job_id(board.JobId("REV", j.name, j.round - 1, j.subject))
            fix_id = board.format_job_id(board.JobId("FIX", j.name, j.round, j.subject))
            if self.board_pr(job):
                # The checkout is the pull request's head: the repair report is on its branch, but the
                # previous review is a comment the intake copied to the board's main, so it is fetched.
                prev_path, fix_path = board_reports(ctx, ws, job.name, [prev_id, fix_id], "previous")
            else:
                prev_path, fix_path = pkg / "reports" / (prev_id + ".md"), pkg / "reports" / (fix_id + ".md")
            previous = f"`{prev_path}` (its repair report: `{fix_path}`)"
        return {"SUBJECT": self.subject(job), "FILES": "\n".join(f"- `{f}`" for f in self.files(job, ctx, ws)),
                "SAMPLE": "; ".join(f"“{s}”" for s in sample) or f"a random sample of {SAMPLE_SIZE} targets (none found by heading)",
                "VERDICT_FILE": str(self.verdict_file(job, ctx, ws)), "PREVIOUS": previous or "none",
                "NOTES": f"`{notes}`" if (notes := maintainer_notes(ctx, ws, job.name)) else "none"}

    def accepts(self, job: Job, ctx: Context, ws: Workspace) -> bool:
        try:
            verdict = json.loads(self.verdict_file(job, ctx, ws).read_text(encoding="utf-8"))
            return verdict["review"]["status"] == "accepted"
        except (OSError, ValueError, KeyError, TypeError):
            return False

    def check(self, job: Job, ctx: Context, ws: Workspace) -> list[str]:
        problems = super().check(job, ctx, ws)
        vf = self.verdict_file(job, ctx, ws)
        declared = declared_slugs(ws.package(ctx.cfg, job.name))
        try:
            data = json.loads(vf.read_text(encoding="utf-8"))
            problems += verdict_problems(data, job.id, declared, self.subject(job), self.adding(job, ctx, ws))
        except (OSError, ValueError) as exc:
            problems.append(f"verdict file: {exc}")
        if ws.report.is_file() and not ws.report.read_text(encoding="utf-8").startswith(f"# Review of {job.name}"):
            problems.append("report: first line must be '# Review of <Name> (...)'")
        if ws.report.is_file() and self.accepts(job, ctx, ws) and not prreviews.adversarial_rows(
                ws.report.read_text(encoding="utf-8")):
            problems.append("report: " + prreviews.EVIDENCE)
        if ws.report.is_file() and self.accepts(job, ctx, ws):
            missing = self.overlap_line_problem(ws, ws.report.read_text(encoding="utf-8"))
            problems += [missing] if missing else []
        if ws.report.is_file():
            problems += self.provenance_problems(ws, ws.report.read_text(encoding="utf-8"),
                                                 line=self.accepts(job, ctx, ws),
                                                 scope_decisions=bool(ctx.cfg.prreview.scope_decisions))
        if ws.report.is_file() and self.subject(job) == "package" and self.adding(job, ctx, ws):
            problems += package_citation_problems(ctx, ws, job.name, ws.report.read_text(encoding="utf-8"))
        manifest = board.manifest_path(ctx.cfg.board.packages_dir, job.name)
        changed = gitops.changed_files(ws.board)
        touched = [p for p in changed if str(ws.board / p) in self.files(job, ctx, ws) and p != manifest]
        if touched:
            problems.append("a review changes none of the reviewed files: " + ", ".join(touched))
        if manifest in changed:
            problems += manifest_record_problems(ctx, ws, manifest)
        if self.board_pr(job) and not problems and ws.report.is_file():
            problems += self.comment_problems(self.comment_body(job, ctx, ws), job, declared)
        return problems


def package_citation_problems(ctx: Context, ws: Workspace, name: str, report: str) -> list[str]:
    """Under `[roadmap] supplier_gaps = "add"`: the review's table of supplier citations, owed when a section
    the package adds or changes (its README against the roadmap on main, which a new roadmap lacks, and
    each unit it adds to a supplier, applied to the supplier on main) cites another roadmap in its
    `*Needs:*` clause (`additions.citation_table_problems`, `base.citable_names`)."""
    pkg, active = ws.package(ctx.cfg, name), ws.content / ctx.cfg.roadmap.active_dir

    def read(path):
        return path.read_text(encoding="utf-8") if path.is_file() else None
    pairs = [(read(active / name / "README.md"), read(pkg / "README.md") or "", name)]
    carried, _problems = additions.apply_package(pkg, name, active)
    pairs += [(c.old_readme, c.readme, c.supplier) for c in carried.values() if c.inserted]
    names = citable_names(ctx, ws)
    for old, new, own in pairs:
        found = additions.citation_table_problems(report, old, new, own, names)
        if found:
            return found
    return []


def manifest_record_problems(ctx: Context, ws: Workspace, manifest: str) -> list[str]:
    """A review records in the sources manifest the sources it fetched that the manifest lacked
    (its fetches run with `--add-only`): it never removes or rewrites an entry the author recorded."""
    path = ws.board / manifest
    if not path.is_file():
        return ["a review keeps the sources manifest: sources.toml was deleted"]
    problems = manifest_problems(ctx, path)
    if problems:
        return problems
    try:
        before = tomllib.loads(gitops.git(ws.board, "show", f"HEAD:{manifest}", check=False))
    except tomllib.TOMLDecodeError:
        before = {}
    after = tomllib.loads(path.read_text(encoding="utf-8"))
    return [f"sources.toml: a review keeps the author's entries: {p}" for p in sources.altered_entries(before, after)]
