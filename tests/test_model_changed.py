"""A Claude session that leaves the model it started on part-way: the change is read from the CLI's
events, and nothing such a run wrote is delivered (its work would be recorded under a model that did not
write it, and the independence of a review is decided by that record)."""

import dataclasses
import json
from types import SimpleNamespace

import pytest

from tauceti_roadmap_worker import agents, gitops, summary, usage
from tauceti_roadmap_worker.board import new_job
from tauceti_roadmap_worker.lanes import base, lane_for, pr

from .fakes import FakeGH, FakeTransport
from .test_checkout import NAME, PKG, live, needs_git  # noqa: F401 - the shared fixture
from .test_momentary_retry import BRIEF, Ctx, VALIDATION_503
from .test_prreview import (MANIFEST_BEFORE, NEW_RECORD, pool_ctx, repair_setup, reviewed, seed_board_plan_and_manifest,
                            sh)
from .test_submission_recovery import hub  # noqa: F401 - the shared fixture
from .test_usage import CODEX_EVENTS
from .test_usage_limit_messages import FakeProc

FIRST, SECOND, HELPER = "claude-opus-5-6", "claude-opus-5-5", "claude-haiku-4-5"
CHANGED = f"{FIRST} -> {SECOND}"
MESSAGE = f"the agent's session changed model (`{CHANGED}`): nothing of this run is submitted"


def init(model=FIRST):
    return {"type": "system", "subtype": "init", "model": model}


def says(model, text="ok", parent=None):
    return {"type": "assistant", "message": {"model": model, "content": [{"type": "text", "text": text}]},
            "parent_tool_use_id": parent}


def notice(category="example", **more):
    return {"type": "system", "subtype": "model_refusal_fallback", "trigger": "refusal", "direction": "retry",
            "scope": "session", "original_model": FIRST, "fallback_model": SECOND, "request_id": "req_1",
            "api_refusal_category": category,
            "api_refusal_explanation": "You've hit your usage limit (free text)", **more}


DONE = {"type": "result", "subtype": "success", "is_error": False, "result": "ok"}


def run_events(tmp_path, events, agent="claude", model=FIRST, code=0):
    """`agents.run_agent` on a CLI that streams `events`: (the result, the run's log)."""
    task = agents.AgentRun(agent=agent, model=model, workdir=tmp_path, brief="b", log_out=tmp_path / "run-1.out",
                           log_err=tmp_path / "run-1.err", claude_hook=False)
    lines = [json.dumps(e) + "\n" for e in events]
    return agents.run_agent(task, launch=lambda *a, **k: FakeProc(lines, code)), task.log_out.read_text()


def test_a_session_that_stays_on_its_model(tmp_path):
    result, log = run_events(tmp_path, [init(), says(FIRST), says(FIRST), DONE])
    assert result.models == {FIRST: 2} and result.model_changed == "" and result.ok
    assert "MODEL-CHANGED" not in log


def test_an_announced_change_names_both_models_and_the_category(tmp_path):
    result, log = run_events(tmp_path, [init(), says(FIRST), notice(), says(SECOND), says(SECOND), DONE])
    assert result.models == {FIRST: 1, SECOND: 2} and result.model_changed == f"{CHANGED} (notice: example)"
    before, last = log.splitlines()[-2:]
    assert before == f"MODEL-CHANGED {CHANGED} (notice: example)" and last.startswith("EXIT 0 ")
    assert "free text" not in log and not result.limited


def test_a_notice_counts_with_no_answer_after_it(tmp_path):
    result, _log = run_events(tmp_path, [init(), says(FIRST), notice(category=None)])
    assert result.models == {FIRST: 1} and result.model_changed == f"{CHANGED} (notice)"


def test_a_change_without_a_notice(tmp_path):
    assert run_events(tmp_path, [init(), says(FIRST), says(SECOND), DONE])[0].model_changed == CHANGED


def test_every_change_is_named_once(tmp_path):
    events = [init(), notice(), says(SECOND), notice(), says(SECOND), says("claude-other-1"), DONE]
    assert run_events(tmp_path, events)[0].model_changed == f"{CHANGED} (notice: example); {FIRST} -> claude-other-1"


def test_without_an_init_event_the_first_answer_names_the_start(tmp_path):
    result, _log = run_events(tmp_path / "a", [says(FIRST), says(FIRST), DONE])
    assert result.models == {FIRST: 2} and result.model_changed == ""
    assert run_events(tmp_path / "b", [says(FIRST), says(SECOND), DONE])[0].model_changed == CHANGED


def test_a_sub_agent_may_run_another_model(tmp_path):
    events = [init(), says(HELPER, parent="toolu_1"), says(FIRST), notice(parent_tool_use_id="toolu_1"), DONE]
    result, _log = run_events(tmp_path, events)
    assert result.models == {FIRST: 1} and result.model_changed == ""


@pytest.mark.parametrize("asked, started, answered", [
    ("fable", "claude-fable-5-2", "claude-fable-5-2"),                  # an alias, resolved by the CLI
    ("claude-opus-5-6[1m]", "claude-opus-5-6[1m]", "claude-opus-5-6"),  # the context-window suffix
    (HELPER, HELPER, HELPER + "-20251001")])                            # the release date
def test_another_name_of_the_same_model_is_no_change(tmp_path, asked, started, answered):
    result, _log = run_events(tmp_path, [init(started), says(answered), DONE], model=asked)
    assert result.models == {answered: 1} and result.model_changed == ""


@pytest.mark.parametrize("asked, started, changed", [
    (FIRST, SECOND, CHANGED),                                    # a full id against another id
    ("opus", "claude-fable-5-2", "opus -> claude-fable-5-2"),    # a family's alias against another family
    ("opus", FIRST, ""), ("sonnet", "claude-3-5-sonnet-20241022", ""),
    (HELPER, HELPER.replace("-4-5", "-4-5@20251001"), ""),       # the release date after an at-sign
    ("a-name-of-the-deployment", SECOND, ""), ("", SECOND, "")])  # nothing to compare
def test_a_session_that_starts_on_another_model_than_the_one_asked_for(tmp_path, asked, started, changed):
    result, log = run_events(tmp_path, [init(started), says(started), DONE], model=asked)
    assert result.model_changed == changed and ("MODEL-CHANGED" in log) == bool(changed)


def cut_off(job_dir, events, n=1, agent="claude", model=FIRST, finished=False):
    """The files of a run: with no `EXIT` line unless `finished` (the worker was stopped under it)."""
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / f"run-{n}.out").write_text(f"START 2026-01-01T00:00:00Z {agent} {model} /somewhere\nEXIT is a word\n"
                                          + ("EXIT 0 2026-01-01T00:10:00Z\n" if finished else ""))
    (job_dir / f"run-{n}.jsonl").write_text("not JSON\n" + "".join(json.dumps(e) + "\n" for e in events))


def test_a_run_the_worker_was_stopped_under_is_read_from_its_events(tmp_path):
    changed, kept = [init(), says(FIRST), notice(), says(SECOND)], [init(), says(FIRST)]
    cut_off(tmp_path / "a", changed)
    assert agents.unfinished_change(tmp_path / "a") == f"{CHANGED} (notice: example)"
    cut_off(tmp_path / "b", changed, finished=True)          # it reached its own check
    cut_off(tmp_path / "c", kept)
    cut_off(tmp_path / "d", changed, agent="codex")
    cut_off(tmp_path / "e", changed)
    cut_off(tmp_path / "e", kept, n=2)                       # the newest run counts
    assert [agents.unfinished_change(tmp_path / x) for x in "bcde"] == [""] * 4
    assert agents.unfinished_change(tmp_path / "no-such-job") == ""
    cut_off(tmp_path / "f", kept, n=9)
    cut_off(tmp_path / "f", changed, n=10)                   # by its number, not by its name
    assert agents.unfinished_change(tmp_path / "f") == f"{CHANGED} (notice: example)"
    cut_off(tmp_path / "g", [init(SECOND), says(SECOND)])    # it started on another model than asked
    assert agents.unfinished_change(tmp_path / "g") == CHANGED


def test_an_error_message_the_cli_writes_itself_is_no_change(tmp_path):
    result, _log = run_events(tmp_path, [init(), says(FIRST), says("<synthetic>", VALIDATION_503)], code=1)
    assert result.models == {FIRST: 1} and result.model_changed == "" and result.momentary


def test_a_codex_run_has_no_models(tmp_path):
    result, _log = run_events(tmp_path, [*CODEX_EVENTS, notice()], agent="codex", model="m")
    assert result.models == {} and result.model_changed == ""


@pytest.mark.parametrize("category", ["rate_limit", "usage limit reached, resets at 9pm", "two\nlines", ["x"]])
def test_the_line_in_the_log_is_never_a_usage_limit(tmp_path, category):
    result, log = run_events(tmp_path, [init(), notice(category)], code=1)
    assert not result.limited and result.model_changed == f"{CHANGED} (notice: ?)" and "limit" not in log


# --- the lanes ------------------------------------------------------------------------------------

def scripted(monkeypatch, runs):
    """The agent's runs in turn, each (a function of its task, its `model_changed`); returns the tasks."""
    seen, left = [], iter(runs)

    def agent(task, launch=None):
        seen.append(task)
        writes, changed = next(left)
        writes(task)
        task.log_out.write_text("START\nEXIT 0\n")
        return agents.AgentResult(exit_code=0, seconds=1.0, model_changed=changed)
    monkeypatch.setattr(agents, "run_agent", agent)
    return seen


@needs_git
@pytest.mark.parametrize("repairs", [0, 1])
def test_a_round_whose_session_changed_model_delivers_nothing(live, monkeypatch, repairs):  # noqa: F811
    """In the main run, and in a repair after a main run that kept its model."""
    ctx, _board = live
    ctx = dataclasses.replace(ctx, gh=FakeGH(), transport=FakeTransport())
    job = new_job(f"PKG-{NAME}")
    job.number = 1
    lane = lane_for(job)
    assert lane.keeps_wip

    def writes(task):
        (task.workdir / PKG / "README.md").write_text("# QSeries\n")
        (lane_dir / "scratch" / "left.md").write_text("x")
    lane_dir = ctx.wdir / "jobs" / job.id
    seen = scripted(monkeypatch, [(writes, "")] * repairs + [(writes, f"{CHANGED} (notice: example)")])
    monkeypatch.setattr(lane, "validate", lambda job, ctx, ws: ["readme-ids-missing: id1"] if len(seen) <= repairs
                        else pytest.fail("the checks ran on a run whose model changed"))
    for step in ("push_wip", "deliver"):
        monkeypatch.setattr(lane, step, lambda *a, step=step: pytest.fail(f"{step} after a change of model"))
    result = lane.run(job, ctx)
    assert (result.status, result.detail) == ("failed", MESSAGE) and len(seen) == repairs + 1
    rows = [json.loads(line) for line in (lane_dir / "usage.jsonl").read_text().splitlines()]
    assert [r.get("model_changed", "") for r in rows] == [""] * repairs + [f"{CHANGED} (notice: example)"]
    # Nor does the next attempt get what the run wrote.
    assert gitops.changed_files(ctx.wdir / "board", "refs/remotes/origin/main") == []
    ws = lane.prepare(job, ctx)
    assert lane.earlier_attempt(ws) == "" and not (ws.job_dir / base.UNSUBMITTED).exists()
    assert not (ws.scratch / "left.md").exists()


def test_a_run_cut_off_after_a_change_of_model_is_not_continued(tmp_path, monkeypatch):
    job = new_job("REV-PKG-Foo~2")
    lane, wdir = lane_for(job), tmp_path / "w1"
    ws = base.Workspace(job_dir=wdir / "jobs" / "REV-PKG-Foo_r2", scratch=tmp_path / "s", board=tmp_path,
                        content=tmp_path, workdir=tmp_path, report=tmp_path / "r.md", branch="b", job_id=job.id)
    ws.job_dir.mkdir(parents=True)
    results = iter([dataclasses.replace(agents.classify(1, VALIDATION_503, ""), model_changed=changed)
                    for changed in ("", CHANGED)])
    monkeypatch.setattr(agents, "run_agent", lambda task: next(results))
    sleeps = []
    monkeypatch.setattr(lane, "sleep", sleeps.append)
    with pytest.raises(base.ModelChanged):
        lane.run_agent(Ctx(wdir), ws, BRIEF)
    assert len(sleeps) == 1 and next(results, None) is None          # the first was run again, the second was not
    assert len((ws.job_dir / "usage.jsonl").read_text().splitlines()) == 2


def repairing(rh, ws, commit_on_board=False):
    """What a review's repair writes: the README of its folder, its report, and a source on the board."""
    def writes(task):
        (ws.workdir / "TauCetiRoadmap" / "Foo" / "README.md").write_text("# Foo\n\nFor every odd prime p.\n")
        sh(ws.workdir, "commit", "-q", "-am", "Foo: review repairs")
        (ws.board / "packages" / "Foo" / "sources.toml").write_text(MANIFEST_BEFORE + NEW_RECORD)
        if commit_on_board:
            sh(ws.board, "commit", "-q", "-am", "a commit the brief forbids")
        (ws.job_dir / "repair-report.md").write_text(
            "## H01 (AI review PRREVIEW-Foo~2) — applied\nThe README now states the hypothesis on p.\n")
    return writes


@needs_git
def test_a_reviews_repair_on_the_model_configured_for_it_is_no_change(hub, monkeypatch, tmp_path):  # noqa: F811
    rh, head, job = repair_setup(hub, monkeypatch, tmp_path)
    seed_board_plan_and_manifest(rh, tmp_path)
    ctx = pool_ctx(rh)
    ctx.cfg.prreview.repair_models = {ctx.model: SECOND}
    lane = lane_for(job)
    ws = reviewed(lane, job, ctx, head)
    real, writes = agents.run_agent, repairing(rh, ws)

    def agent(task):
        writes(task)
        lines = [json.dumps(e) + "\n" for e in (init(task.model), says(task.model), DONE)]
        return real(dataclasses.replace(task, agent="claude", claude_hook=False),
                    launch=lambda *a, **k: FakeProc(lines, 0))
    monkeypatch.setattr(agents, "run_agent", agent)
    result = lane.deliver(job, ctx, ws)
    assert result.status == "submitted" and "repaired at" in result.detail, result.detail
    assert rh.head(905) != head and "sources.toml" in rh.opened[0]["body"]


@needs_git
@pytest.mark.parametrize("commit_on_board", [False, True])
def test_a_reviews_repair_that_changed_model_is_not_pushed_and_the_review_stands(
        hub, monkeypatch, tmp_path, commit_on_board):  # noqa: F811
    rh, head, job = repair_setup(hub, monkeypatch, tmp_path)
    seed_board_plan_and_manifest(rh, tmp_path)
    ctx = pool_ctx(rh)
    lane = lane_for(job)
    ws = reviewed(lane, job, ctx, head)
    seen = scripted(monkeypatch, [(repairing(rh, ws, commit_on_board), CHANGED)])
    result = lane.deliver(job, ctx, ws)
    assert result.status == "submitted" and f"repair not pushed: {MESSAGE}" in result.detail, result.detail
    assert len(seen) == 1 and rh.head(905) == head and len(rh.comments[905]) == 1      # the review's comment alone
    [opened] = rh.opened
    assert ("Files: `packages/Foo/reports/PRREVIEW-Foo~2.json`, "
            "`packages/Foo/reports/PRREVIEW-Foo~2.md`") in opened["body"]
    assert sh(ws.board, "show", "HEAD:packages/Foo/sources.toml").strip() == MANIFEST_BEFORE.strip()


@needs_git
@pytest.mark.parametrize("changed", [True, False])
def test_a_round_cut_off_after_a_change_of_model_leaves_nothing_to_the_next(live, changed):  # noqa: F811
    """The worker was stopped under the run: no check of the round ran, so the next round asks."""
    ctx, _board = live
    job = new_job(f"PKG-{NAME}")
    lane = lane_for(job)
    ws = lane.prepare(job, ctx)
    (ws.board / PKG / "README.md").write_text("# QSeries\n")
    (ws.scratch / "left.md").write_text("x")
    (ws.job_dir / "problems.txt").write_text("readme-ids-missing: id1\n")
    cut_off(ws.job_dir, [init("m"), says("m")] + ([says(SECOND)] if changed else []), model="m")
    again = lane.prepare(job, ctx)
    assert (again.job_dir / base.UNSUBMITTED / PKG / "README.md").is_file() != changed
    assert (again.scratch / "left.md").exists() != changed and again.scratch.is_dir()
    assert bool(lane.earlier_attempt(again)) != changed
    assert (again.job_dir / "run-1.out").is_file()           # the logs stay


@needs_git
def test_another_jobs_round_forgets_a_cut_off_run_of_the_job_before_it(live):  # noqa: F811
    ctx, _board = live
    first, second = new_job(f"PKG-{NAME}"), new_job(f"TARGET-{NAME}")
    ws = lane_for(first).prepare(first, ctx)
    (ws.board / PKG / "README.md").write_text("# QSeries\n")
    (ws.scratch / "left.md").write_text("x")
    cut_off(ws.job_dir, [init("m"), says("m"), says(SECOND)], model="m")
    lane_for(second).prepare(second, ctx)
    assert not (ws.job_dir / base.UNSUBMITTED).exists() and not ws.scratch.exists()


def test_the_change_is_raised_whatever_the_bookkeeping_after_the_run_does(tmp_path, monkeypatch):
    job = new_job("REV-PKG-Foo~2")
    lane, wdir = lane_for(job), tmp_path / "w1"
    ws = base.Workspace(job_dir=wdir / "jobs" / "REV-PKG-Foo_r2", scratch=tmp_path / "s", board=tmp_path,
                        content=tmp_path, workdir=tmp_path, report=tmp_path / "r.md", branch="b", job_id=job.id)
    ws.job_dir.mkdir(parents=True)
    monkeypatch.setattr(agents, "run_agent", lambda task: agents.AgentResult(exit_code=0, seconds=1.0, model_changed=CHANGED))

    def full_disk(*a, **k):
        raise OSError("no space left on device")
    monkeypatch.setattr(usage, "record", full_disk)
    with pytest.raises(base.ModelChanged):
        lane.run_once(Ctx(wdir), ws, BRIEF, "", "m")


@needs_git
def test_a_port_whose_session_changed_model_leaves_no_branch_to_build_on(tmp_path):
    content, board = tmp_path / "content", tmp_path / "board"
    for repo in (content, board):
        repo.mkdir()
        sh(repo, "init", "-q", "-b", "main")
        (repo / "f").write_text("x\n")
        sh(repo, "add", "f")
        sh(repo, "commit", "-q", "-m", "one")
    wt = pr._add_worktree(content, tmp_path / "w1" / "port" / "Foo")
    sh(wt, "checkout", "-q", "-b", "roadmap/foo")
    (wt / "g").write_text("written after the change\n")
    sh(wt, "add", "g")
    sh(wt, "commit", "-q", "-m", "the roadmap")
    job_dir = tmp_path / "w1" / "jobs" / "PORT-Foo"
    (job_dir / "scratch").mkdir(parents=True)
    ws = base.Workspace(job_dir=job_dir, scratch=job_dir / "scratch", board=board, content=content, workdir=wt,
                        report=board / "r.md", branch="b", extra={"branch": "roadmap/foo"}, job_id="PORT-Foo")
    lane_for(new_job("PORT-Foo")).discard(ws)
    assert not wt.exists() and sh(content, "branch", "--list", "roadmap/foo") == ""
    assert not ws.scratch.exists() and sh(content, "worktree", "list").count("\n") == 0
    pr._add_worktree(content, wt)                              # the next attempt's worktree, and its brief's first step
    sh(wt, "checkout", "-q", "-b", "roadmap/foo")
    assert sh(wt, "rev-parse", "HEAD") == sh(content, "rev-parse", "main")


def test_a_summary_written_by_a_session_that_changed_model_is_refused(tmp_path):
    subject = summary.Subject(kind="new", folders=["TauCetiRoadmap/Alpha"])

    def run(brief, attempt):
        (tmp_path / summary.OUT_NAME).write_text("A text that would pass.\n")
        return SimpleNamespace(limited=False, model_changed=CHANGED)
    assert summary.write_summary(tmp_path, subject, "t", [], run) == ("", ["the agent's session changed model"])
