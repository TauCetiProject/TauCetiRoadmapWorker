"""The `report` lane: the triage of a roadmap report (`REPORT-<Leaf>~k`, filed by `board sync`: reports.py).

Read-only, like the target triage. The worker finds the reported file on the content repository's main in its
checkout and gives the agent the report the job records and the job's issue (the board's text, the reporter's
account quoted in it as data). The agent writes one triage report, `packages/<Leaf>/reports/<JOB>.md`:

    Triage (<agent>) of <JOB> at <sha7 of main>
    Verdict: confirmed | rejected | needs-human

then `## Evidence`, and for `confirmed` the `## Correction`. It is submitted like every job's report; after
its merge the intake finishes a `rejected` job and parks a `confirmed` or `needs-human` one for a person
(`intake.finish_report`).
"""

from __future__ import annotations

import re

from .. import gitops, prompts, references, reports
from ..board import Job
from ..gh import GHError
from .base import Context, Lane, LaneBlocked, LaneError, Workspace

VERDICTS = ("confirmed", "rejected", "needs-human")
HEADER = re.compile(r"Triage \([^)\n]+\) of (\S+) at ([0-9a-f]{7,40})")
VERDICT = re.compile(r"Verdict:\s*`?(confirmed|rejected|needs-human)`?")
ISSUE_LIMIT = 8000      # characters of the job's issue a brief quotes


def section(text: str, name: str) -> str:
    """The body of `## <name>` ('' when absent)."""
    m = re.search(rf"^## {name}[ \t]*\n(.*?)(?=^## |\Z)", text or "", re.M | re.S)
    return m.group(1).strip() if m else ""


def verdict_of(text: str) -> str:
    lines = (text or "").split("\n")
    m = VERDICT.fullmatch(lines[1].strip()) if len(lines) > 1 else None
    return m.group(1) if m else ""


def report_problems(text: str, job_id: str) -> list[str]:
    """What keeps a triage report from being the job's answer (the lane's check and the intake's)."""
    m = HEADER.fullmatch((text or "").split("\n", 1)[0].strip())
    out = [] if m and m.group(1) == job_id else [f"report: the first line is `Triage (<agent>) of {job_id} at <sha7>`"]
    if not verdict_of(text):
        out.append("report: the second line is `Verdict: confirmed`, `Verdict: rejected` or `Verdict: needs-human`")
    if not section(text, "Evidence"):
        out.append("report: no `## Evidence`")
    if verdict_of(text) == "confirmed" and not section(text, "Correction"):
        out.append("report: a `confirmed` verdict states the `## Correction`")
    return out


class ReportLane(Lane):
    kind = "report"
    prompt = "report"

    def prepare(self, job: Job, ctx: Context) -> Workspace:
        report = reports.report_of(job)
        if report is None:
            raise LaneError(f"{job.id}: its spec holds no valid roadmap report")
        ws = super().prepare(job, ctx)
        place = next((p for p in reports.paths(ctx.cfg, report.roadmap, report.file) if (ws.content / p).is_file()), "")
        if not place:
            raise LaneBlocked(f"`{report.roadmap}/{report.file}` is not on main: a person answers this report")
        ws.extra.update(report=report, place=place, head=gitops.git(ws.content, "rev-parse", "HEAD").strip())
        return ws

    def values(self, job: Job, ctx: Context, ws: Workspace) -> dict:
        r: reports.Report = ws.extra["report"]
        fields = [f"- Roadmap `{r.roadmap}`, file `{r.file}`: `{ws.extra['place']}`; the reporter read "
                  f"`{r.roadmap_sha[:12]}`, main is `{ws.extra['head'][:7]}`.",
                  f"- Kind: `{r.kind}`; effect: `{r.effect}`.",
                  "- Refutes: " + (", ".join(f"`{n}`" for n in r.refutes) or "none named"),
                  "- Replaces: " + (", ".join(f"`{n}`" for n in r.replaces) or "none named"),
                  "- Reported in: " + ", ".join(str(s) for s in job.inputs.get("sources", []))]
        if job.inputs.get("via") == "collecting-issue":
            fields.append("- This report was posted on the library's collecting issue by a worker whose round opened "
                          "no pull request: nothing in it was checked by CI or reviewed. Hold it to the same standard "
                          "of evidence as any other report.")
        return {"FIELDS": "\n".join(fields), "ANCHOR": prompts.quote_untrusted(r.anchor, 1000),
                "FILE": str(ws.content / ws.extra["place"]), "HEAD7": ws.extra["head"][:7], "AGENT": ctx.agent,
                "ISSUE": prompts.quote_untrusted(self.issue(job, ctx), ISSUE_LIMIT) or "(not read)"}

    @staticmethod
    def issue(job: Job, ctx: Context) -> str:
        """The job's issue as the board wrote it; an issue that cannot be read fails the round."""
        if ctx.gh is None or not job.number:
            return ""
        try:
            return str((ctx.gh.api(f"repos/{ctx.cfg.repositories.board_repo()}/issues/{job.number}") or {})
                       .get("body") or "")
        except GHError as exc:
            raise LaneError(f"the job's issue #{job.number} could not be read") from exc

    def missing_references(self, job: Job, ctx: Context, ws: Workspace) -> list[references.MissingReference]:
        """None, as for errata: a triage never waits for a source; what it could not read is in its evidence."""
        items = references.read_missing(ws.scratch / "needs-references.toml")
        if items:
            self.note(ws, "not requested (a triage records what it could not read in its evidence): "
                      + ", ".join(m.key for m in items))
        return []

    def check(self, job: Job, ctx: Context, ws: Workspace) -> list[str]:
        problems = super().check(job, ctx, ws)
        if ws.report.is_file():
            text = ws.report.read_text(encoding="utf-8")
            problems += report_problems(text, job.id)
            m = HEADER.fullmatch(text.split("\n", 1)[0].strip())
            if m and not ws.extra["head"].startswith(m.group(2)):
                problems.append(f"report: the first line names main at `{ws.extra['head'][:7]}`")
        if [p for p in gitops.changed_files(ws.content) if not p.startswith(".lake")]:
            problems.append("the triage changed the read-only checkout of the roadmap repository")
        return problems

    def finish(self, job: Job, ctx: Context, ws: Workspace) -> str:
        return f"triage of {job.id}: {verdict_of(ws.report.read_text(encoding='utf-8'))}"
