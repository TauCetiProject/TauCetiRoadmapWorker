"""The `port` lane: copy the accepted package into the content repository on a fork branch, run the
gates, open the draft pull request with the dependency and merge-order paragraphs (the latter by the
renderer `merge-order` uses).

Port of the maintainer's mk-port.sh, mk-syn.sh and open-port-pr.sh: the brief is rendered from
prompts/port.md, the synopsis is taken from the report's "Draft pull request body" section, and the
description is composed here from computed facts (the gate result, the merge chain), so nothing in
it is asserted without having been checked.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .. import additions, agents, depgraph, gates, gitops
from ..board import Job
from ..config import stamp
from ..gh import GHError, pr_writer
from .base import (PR_MARKER, Context, Lane, LaneBlocked, LaneError, Workspace, accepted_mode, count, dropped_names,
                   ensure_in_order_logged, gate_mode_args, load_order, merged_for, open_cycle_inputs, open_roadmap_prs,
                   order_path, repair_order_file, scan_problems, sibling_checkouts, sibling_readmes,
                   worktree_sign_problems, worktree_text)
from .pr import fresh_worktree, release_branch, remove_worktree

PORTED_ALREADY = ("{name} has an open pull request already (#{pr}, at `{head}`), opened by an earlier run of this "
                  "port that did not finish: this run's port is not pushed over it. A human closes this job when "
                  "that pull request is the port, or closes the pull request and releases the job.")


def extract_synopsis(report: str) -> str:
    """The first descriptive paragraph of the report's draft pull-request body (port of mk-syn.sh)."""
    m = (re.search(r"#+\s*Draft pull[- ]request body[^\n]*\n(.*?)(?=\n#+ |\Z)", report, re.S | re.I)
         or re.search(r"#+\s*Draft pull[- ]request[^\n]*\n(.*?)(?=\n#+ |\Z)", report, re.S | re.I))
    body = m.group(1) if m else ""
    paras = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
    paras = [p for p in paras if not re.match(r"^(Title:|\*\*Title|Body:|Roadmap folder|Validation|AI )", p)]
    synopsis = paras[0].replace("\n", " ") if paras else ""
    if len(synopsis) <= 80:
        raise LaneError("the port report has no draft pull-request synopsis (over 80 characters)")
    return synopsis


def validation_paragraph(gate: gates.GateResult) -> str:
    c = gate.counts
    build = ("the targeted Lake build succeeds with `sorry` as the only warning" if c.get("build") == 0
             else "the targeted build was not run")
    return (f"Validation: {build}; README identifiers missing from the Lean: {c.get('readme-ids-missing', 0)}; "
            f"no `set_option` overrides ({c.get('set_option', 0)}); sorry'd data: {c.get('sorry-data', 0)}; "
            f"the dependency gate shows "
            f"{c.get('depcheck', 'no')} problem(s) for this roadmap; the outside-folder diff has {c.get('outside-folder', 0)} path(s).")


def model_name(model: str) -> str:
    """A model's name as a description prints it, from its id. An id that ends in a word is named by that
    word (`fable` and `gpt-6-astra` are Fable and Astra); one that ends in a version is named by the word
    before the version, with the version (`claude-opus-5-6` is Opus 5.6, not 6). A variant in brackets and a
    snapshot date at the end are not part of the name (`claude-opus-5-6[1m]`, `claude-opus-4-5-20251101`)."""
    parts = [p for p in re.sub(r"\[[^\]]*\]$", "", model).split("-") if p]
    if len(parts) > 1 and re.fullmatch(r"\d{8}", parts[-1]):
        parts.pop()
    last = len(parts)
    while last and parts[last - 1][:1].isdigit():
        last -= 1
    if not last:
        return model
    return " ".join([parts[last - 1].capitalize(), ".".join(parts[last:])]).strip()


def model_names(cfg) -> str:
    """`Fable and Astra`: the review and red-team models, each named once (`model_name`)."""
    models = [cfg.lane_models("review").get(a, "") for a in sorted(cfg.lane_models("review"))]
    models += [p.model for p in sorted(cfg.redteam.passes, key=lambda p: p.agent)]
    names = list(dict.fromkeys(model_name(m) for m in models if m))
    return " and ".join(names) if len(names) < 3 else ", ".join(names[:-1]) + " and " + names[-1]


def rounds_on_board(reports: Path, name: str) -> tuple[int, int]:
    """(package review rounds, red-team rounds) whose reports the board holds for the roadmap."""
    def rounds(pattern: str) -> int:
        found = [re.match(pattern, p.name) for p in reports.glob("*.md")] if reports.is_dir() else []
        return max((int(m.group(1) or 1) for m in found if m), default=0)
    return (rounds(rf"^REV-PKG-{re.escape(name)}(?:~(\d+))?\.md$"), rounds(rf"^RT-{re.escape(name)}~(\d+)[a-z]\.md$"))


def assistance_paragraph(agent: str, model: str, red_teamed: tuple[int, int] | None, models: str = "") -> str:
    """Who ported the package and what it went through. `red_teamed` is (review rounds, red-team rounds)
    when the red team ran on the job board before the port, None for a port whose red team runs on
    this pull request (from before the board pull requests)."""
    if red_teamed is None:
        return (f"AI assistance: {agent} ({model}) ported the independently reviewed package; author-side red-team "
                "passes by different agents follow on this draft before it is marked ready for human review.")
    reviews, redteam = red_teamed
    return (f"AI assistance: {agent} ({model}) ported the package after {count(reviews, 'independent review round')} "
            f"and {count(redteam, 'red-team round')} on the job board" + (f" ({models})" if models else "")
            + "; this draft awaits human review.")


def compose_body(name: str, synopsis: str, active_dir: str, deps: str, gate: gates.GateResult, agent: str,
                 model: str, job_id: str, assistance: str = "", mode: str = "contract") -> str:
    marker = f"<!-- {PR_MARKER} " + json.dumps({"roadmap": name, "job": job_id, **stamp(mode)}) + " -->"
    added = (["Supplier additions: " + ", ".join(f"`{active_dir}/{f}`" for f in gate.additions)
              + " (new sections at the end of a layer, cited from this roadmap; nothing else in those folders "
              "changes)."]
             if gate.additions else [])
    return "\n\n".join([
        synopsis,
        f"Roadmap folder `{active_dir}/{name}` (README, `Suggested.lean`, `metadata.toml`); the Lean states only "
        "real-bodied definitions and theorems statable against the pinned Mathlib and Tau Ceti; every target is in the README.",
        *added,
        deps,
        validation_paragraph(gate),
        assistance or assistance_paragraph(agent, model, None),
        marker,
    ]) + "\n"


UNAPPLIED = ("{name}: the package's supplier additions do not apply to main as it stands, so the port stops "
             "before its agent: {problems}. An accepted package is changed by no lane: correct the package on the board (the record's "
             "`layer` in additions.json, or the unit under additions/) and make this job available again.")


class PortLane(Lane):
    kind = "port"
    prompt = "port"

    def prepare(self, job: Job, ctx: Context) -> Workspace:
        ws = super().prepare(job, ctx)
        prs = open_roadmap_prs(ctx)
        ws.extra["prs"] = prs
        pkg = ws.package(ctx.cfg, job.name)
        texts = [(pkg / f).read_text(encoding="utf-8") if (pkg / f).is_file() else "" for f in ("README.md", "Suggested.lean")]
        ws.extra["order_notes"] = ensure_in_order_logged(ctx, ws, job.name, *texts)
        ws.extra["siblings"] = sibling_checkouts(ctx, prs, skip=job.name)
        wt = fresh_worktree(ctx, ws.content, job.name, "port", ws)
        release_branch(ws.content, f"roadmap/{gitops.kebab(job.name)}", keep=wt)   # the agent creates it here
        if agents.last_run_change(ws.job_dir):
            # The job's last run changed model (its log says so, or the folder's note): its commits are not continued.
            gitops.git(ws.content, "branch", "-q", "-D", f"roadmap/{gitops.kebab(job.name)}", check=False)
        if self.adding(job, ctx, ws) and not ctx.dry_run:
            ws.extra["addition_ids"] = self.apply_additions(job, ctx, ws, wt)
        ws.extra["base"] = gitops.git(wt, "rev-parse", "HEAD").strip()
        ws.extra["branch"] = f"roadmap/{gitops.kebab(job.name)}"
        ws.extra["readme"] = wt / ctx.cfg.roadmap.active_dir / job.name / "README.md"
        ws.workdir = wt
        return ws

    def discard(self, ws: Workspace) -> None:
        """The agent's branch goes too: the next attempt's worktree starts at main (`prepare`), and a
        branch left behind would stand ready for its agent to check out and build on."""
        super().discard(ws)
        if ws.workdir != ws.board:
            remove_worktree(ws.content, ws.workdir)
        if ws.extra.get("branch"):
            gitops.git(ws.content, "branch", "-q", "-D", ws.extra["branch"], check=False)

    def gap_mode(self, job: Job, ctx: Context, ws: Workspace) -> str:
        """The mode the package was accepted in (`accepted_mode`): the port follows the acceptance."""
        return accepted_mode(ctx.cfg, job)

    def apply_additions(self, job: Job, ctx: Context, ws: Workspace, wt: Path) -> dict[str, dict[str, str]]:
        """The package's supplier additions applied to the supplier folders of the worktree, before the agent
        runs (`additions.write_package`: each unit at the end of its layer under the next free id there, its
        declarations in the supplier's Suggested.lean) and committed there, so that the agent's build and gate
        see them; returns supplier -> the ids the package's units carry -> the ids they took, which `check`
        makes the roadmap's citations follow once the agent has written it. A layer main does not have (by its
        heading's text or its identifier), or a unit that does not apply there as an addition, blocks the port for
        a human (`state:blocked`, with the reasons): no lane changes an accepted package."""
        active = wt / ctx.cfg.roadmap.active_dir
        written, _leans, ids, problems = additions.write_package(ws.package(ctx.cfg, job.name), job.name, active)
        if problems:
            raise LaneBlocked(UNAPPLIED.format(name=job.name, problems="; ".join(problems[:6])))
        if written:
            gitops.commit_paths(wt, [f"{ctx.cfg.roadmap.active_dir}/{p}" for p in written],
                                f"{job.name}: supplier additions (new sections at the end of a layer)", ctx.operator)
            self.note(ws, f"supplier additions applied: {', '.join(written)}"
                      + (f"; renumbered {ids}" if ids else ""))
        return ids

    def values(self, job: Job, ctx: Context, ws: Workspace) -> dict:
        module = gates.build_targets(ws.workdir, ctx.cfg.roadmap.active_dir, job.name)
        build = ctx.cfg.gates.build.format(module=module) if ctx.cfg.gates.build else "(no build configured: skip)"
        return {"BASE": ws.extra["base"][:7], "BRANCH": ws.extra["branch"], "BUILD": build,
                "GATE": ctx.cli("gate", str(ws.workdir), job.name, "--base", f"origin/{ctx.cfg.project.branch}",
                                *gate_mode_args(ctx.cfg, self.gap_mode(job, ctx, ws)))}

    def gate(self, job: Job, ctx: Context, ws: Workspace) -> gates.GateResult:
        # The ported README may name a supplier the order lists after it: the port's submission
        # carries the board checkout's order, with the roadmap moved after its last supplier.
        folder = ws.workdir / ctx.cfg.roadmap.active_dir / job.name
        texts = [worktree_text(ws, folder / f, errors="strict") or "" for f in ("README.md", "Suggested.lean")]
        order = load_order(repair_order_file(ctx, ws, job.name, *texts, order_path(ctx.cfg, ws.board, ws.content),
                                             carry=True))
        opts = gates.GateOptions.from_config(ctx.cfg, order=order or None, dropped=dropped_names(ctx.cfg),
                                             siblings=sibling_readmes(ctx.state, ctx.cfg.roadmap.active_dir, ws.extra["prs"]),
                                             merged=merged_for(ctx, ws), **open_cycle_inputs(ctx, ws))
        opts.supplier_gaps = self.gap_mode(job, ctx, ws)
        return gates.run_gate(ws.workdir, job.name, opts, base=f"origin/{ctx.cfg.project.branch}",
                              build_cmd=ctx.cfg.gates.build)

    def check(self, job: Job, ctx: Context, ws: Workspace) -> list[str]:
        problems = super().check(job, ctx, ws)
        if gitops.git(ws.workdir, "rev-parse", "HEAD").strip() == ws.extra["base"]:
            problems.append("no commit on the port branch")
        if problems:
            return problems
        if self.adding(job, ctx, ws) and ws.extra.get("addition_ids") and not ctx.dry_run:
            # The ids the additions took on main, where they differ from the package's: the roadmap cites those.
            # Once: a later pass of the repair loop reads the citations rewritten (`1.3` -> `1.4`, `1.4` -> `1.5`
            # applied again would turn the first into §1.5).
            active, mapping = ctx.cfg.roadmap.active_dir, ws.extra.pop("addition_ids")
            ws.extra["addition_ids_applied"] = mapping
            cited = additions.rewrite_roadmap(ws.workdir / active, job.name, mapping)
            if cited:
                gitops.commit_paths(ws.workdir, [f"{active}/{p}" for p in cited],
                                    f"{job.name}: cite the supplier additions by the ids they take on main",
                                    ctx.operator)
        result = self.gate(job, ctx, ws)
        ws.extra["gate"] = result
        (ws.job_dir / "gate.json").write_text(json.dumps(result.to_dict(), indent=1) + "\n", encoding="utf-8")
        problems += scan_problems(result)
        problems += worktree_sign_problems(ctx, ws, job.name, job.name, ws.extra["base"])   # against main: a new roadmap in full
        if self.adding(job, ctx, ws):
            # Every addition the package records is in its supplier's folder here, and the roadmap cites it.
            records, bad = additions.read_records(ws.package(ctx.cfg, job.name))
            active = ws.workdir / ctx.cfg.roadmap.active_dir
            readme = active / job.name / "README.md"
            problems += bad + additions.worktree_record_problems(
                records, job.name, worktree_text(ws, readme, errors="strict") or "", active)
        try:
            ws.extra["synopsis"] = extract_synopsis(ws.report.read_text(encoding="utf-8"))
        except LaneError as exc:
            problems.append(str(exc))
        return problems

    def finish(self, job: Job, ctx: Context, ws: Workspace) -> str:
        cfg, prs = ctx.cfg, ws.extra["prs"]
        readme = worktree_text(ws, ws.workdir / cfg.roadmap.active_dir / job.name / "README.md", errors="strict") or ""
        order = load_order(order_path(cfg, ws.board, ws.content))
        from ..mergeorder import facts_for
        found = None if ctx.dry_run else facts_for(ctx, job.name, readme, prs, order)   # the chain, once
        deps = depgraph.dependency_paragraph()
        red_teamed = (rounds_on_board(ws.package(cfg, job.name) / "reports", job.name)
                      if any(a.startswith("FIX-RT-") for a in job.after) else None)
        body = compose_body(job.name, ws.extra["synopsis"], cfg.roadmap.active_dir, deps, ws.extra["gate"],
                            ctx.agent, ctx.model, job.id,
                            assistance_paragraph(ctx.agent, ctx.model, red_teamed, model_names(cfg)),
                            self.gap_mode(job, ctx, ws))
        title = f"{job.name}: roadmap"
        if ctx.dry_run:
            return f"[dry-run] would open a draft pull request {title!r}"
        fork = self.push(lambda: gitops.ensure_fork(ctx.gh, cfg.repositories.content, ctx.operator))
        ported = gitops.git(ws.workdir, "rev-parse", "HEAD").strip()
        standing = self.push(lambda: gitops.replaced_pull(ctx.gh, cfg.repositories.content,
                                                          f"{ctx.operator}:{ws.extra['branch']}", ported))
        if standing:
            # An earlier run of this job opened it and never finished: this run's push would replace
            # what was reviewed there since (2026-11-16: four runs each replaced a reviewed head).
            raise LaneBlocked(PORTED_ALREADY.format(name=job.name, pr=standing.get("number"),
                                                    head=str((standing.get("head") or {}).get("sha") or "")[:7]))
        self.push(lambda: gitops.push(ws.workdir, fork, ws.extra["branch"]))
        pr = self.push(lambda: gitops.open_pull_request(
            ctx.gh, cfg.repositories.content, f"{ctx.operator}:{ws.extra['branch']}", cfg.project.branch, title, body,
            draft=cfg.roadmap.open_as_draft and not cfg.redteam.ready_after))
        number = int(pr["number"])
        # A pull request an earlier attempt opened (a retry, a lost answer) follows the push late.
        self.await_pr_head(ctx, cfg.repositories.content, number,
                           gitops.git(ws.workdir, "rev-parse", "HEAD").strip(),
                           seen=(pr.get("head") or {}).get("sha") or None, then="not labelling it")
        try:
            pr_writer(ctx).write("POST", f"repos/{cfg.repositories.content}/issues/{number}/labels",
                                 {"labels": [cfg.roadmap.pr_label, cfg.replies.awaiting_review]})
        except GHError:
            pass
        head7 = gitops.git(ws.workdir, "rev-parse", "--short=7", "HEAD").strip()
        with open(ws.report, "a", encoding="utf-8") as f:
            f.write(f"\n\nPull request: #{number} ({ws.extra['branch']} at {head7})\n")
        return (f"ported {job.name}: draft pull request #{number}"
                + self.write_merge_order(ctx, number, job.name, body, found, order)
                + self.write_summary(ctx, number))

    def write_summary(self, ctx: Context, number: int) -> str:
        """The new pull request's summary block, written by the generator `tauceti-roadmap summary` runs
        (`summary.refresh`) on the agent that did the port: a port opened the description without one, and
        the block was there only when an operator ran the command by hand afterwards. '' when the block is
        written or already there, else why not; the port stands either way."""
        from .. import summary
        retry = f"; run summary --pr {number})"
        try:
            lines = summary.refresh(ctx, [number], agent=ctx.agent, model=ctx.model, missing=True)
        except Exception as exc:  # noqa: BLE001 - the agent, GitHub or the disk: the port is done, the block is an extra
            return f" (summary block not written: {type(exc).__name__}: {exc}" + retry
        line = lines[0] if lines else f"#{number}: nothing was reported"
        if ": wrote " in line or line.endswith("; unchanged"):
            return ""
        return f" (summary block not written: {line}" + retry

    def write_merge_order(self, ctx: Context, number: int, name: str, body: str, found, order: list[str]) -> str:
        """The new pull request's "Merge order" paragraph, rendered from the facts its Dependencies
        sentence came from (the renderer `merge-order` uses; the number is known only once the pull
        request is open); '' when written, else why not."""
        if found is None:
            return f" (the open pull requests could not be read: no merge-order paragraph; run merge-order --pr {number})"
        if name not in order:
            return " (not in the merge order: no merge-order paragraph)"
        para = found.paragraph(number)
        text = depgraph.apply_paragraph(body, para) or body.rstrip() + "\n\n" + para + "\n"
        try:
            pr_writer(ctx).write("PATCH", f"repos/{ctx.cfg.repositories.content}/pulls/{number}", {"body": text})
        except GHError as exc:
            return f" (merge-order paragraph not written: {exc}; run merge-order --pr {number})"
        return ""


def pr_number_from_report(text: str) -> int:
    m = re.search(r"^Pull request: #(\d+)", text or "", re.M)
    return int(m.group(1)) if m else 0
