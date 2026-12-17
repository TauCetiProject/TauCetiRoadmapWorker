"""A worker never fills the disk with Lake packages (regression: the root disk filled at 08:55Z, every
worker crashed in record_failure with ENOSPC; each pr/<Name> and port/<Name> worktree had its own
16 GB `.lake`, six of them for two finished roadmaps)."""

import dataclasses
import os
import subprocess
from types import SimpleNamespace

import pytest

from tauceti_roadmap_worker import config, worker
from tauceti_roadmap_worker.board import new_job
from tauceti_roadmap_worker.lanes import base, lake, lane_for, pr

from .fakes import FakeBoard, example_config
from .test_checkout import needs_git
from .test_lane_dry_run import SHA
from .test_lane_dry_run import ctx as dry_ctx  # noqa: F401 (fixture)


def checkout(path, manifest="{}"):
    path.mkdir(parents=True)
    (path / "lake-manifest.json").write_text(manifest)
    (path / "lean-toolchain").write_text("leanprover/lean4:v4.30.0\n")
    return path


def test_worktrees_of_one_pin_share_one_package_directory(tmp_path):
    state, content = tmp_path / "state", tmp_path / "content"
    content.mkdir()
    a, b = checkout(tmp_path / "pr" / "Alpha"), checkout(tmp_path / "port" / "Beta")
    other = checkout(tmp_path / "pr" / "Gamma", manifest='{"packages": [{"rev": "new"}]}')
    sa, sb, sg = (pr.link_lake_packages(content, w, state) for w in (a, b, other))
    assert sa == sb == state / "lake" / pr.lake_pin(a) / "packages" and sg != sa      # a new pin: its own copy
    assert (a / ".lake" / "packages").is_symlink() and os.path.realpath(a / ".lake" / "packages") == str(sa.resolve())
    # A copy left by an earlier build is replaced by the link.
    (b / ".lake" / "packages").unlink()
    (b / ".lake" / "packages" / "mathlib").mkdir(parents=True)
    pr.link_lake_packages(content, b, state)
    assert (b / ".lake" / "packages").is_symlink()
    # The content checkout's own build is shared by the worktrees of its pin, and only by them.
    (content / ".lake" / "packages").mkdir(parents=True)
    assert pr.link_lake_packages(content, a, state) == sa
    for name in pr.PIN_FILES:
        if (a / name).is_file():
            (content / name).write_text((a / name).read_text())
    assert pr.link_lake_packages(content, a, state) == content / ".lake" / "packages"
    assert pr.link_lake_packages(content, other, state) == sg


def test_the_cache_is_fetched_once_per_pin(tmp_path):
    state, content = tmp_path / "state", tmp_path / "content"
    content.mkdir()
    wt = checkout(tmp_path / "pr" / "Alpha")
    shared = pr.link_lake_packages(content, wt, state)
    calls = []

    def run(cmd, **kw):
        calls.append(cmd)
        return subprocess.CompletedProcess(cmd, 0, "", "")
    assert pr.ensure_lake_cache(wt, shared, run) == "shared Lake packages fetched"
    assert pr.ensure_lake_cache(wt, shared, run) == "shared Lake packages ready" and len(calls) == 1
    failing = pr.link_lake_packages(content, checkout(tmp_path / "pr" / "New", manifest='{"x": 1}'), state)
    assert "exited 1" in pr.ensure_lake_cache(wt, failing, lambda cmd, **kw: subprocess.CompletedProcess(cmd, 1))
    assert not (failing.parent / ".ready").exists()                            # tried again next time


@needs_git
def test_finished_roadmaps_lose_their_worktrees(tmp_path):
    content = tmp_path / "w1" / "content"
    subprocess.run(["git", "init", "-q", str(content)], check=True)
    subprocess.run(["git", "-C", str(content), "-c", "user.name=t", "-c", "user.email=t@x", "commit", "-q",
                    "--allow-empty", "-m", "base"], check=True)
    state = tmp_path / "state"
    for kind, name in (("pr", "Done"), ("port", "Done"), ("pr", "Open")):
        wt = tmp_path / "w1" / kind / name
        subprocess.run(["git", "-C", str(content), "worktree", "add", "-q", "--detach", str(wt), "HEAD"], check=True)
        pr.link_lake_packages(content, wt, state)
    shared = state / "lake"
    (next(shared.iterdir()) / "packages" / "mathlib.olean").write_text("x")
    removed = pr.sweep_worktrees(tmp_path / "w1", content, {"Open"})
    assert removed == ["pr/Done", "port/Done"] and (tmp_path / "w1" / "pr" / "Open").is_dir()
    assert (next(shared.iterdir()) / "packages" / "mathlib.olean").is_file()   # the shared packages stay


def test_build_lanes_wait_for_disk_space(monkeypatch):
    monkeypatch.setattr(base, "free_gb", lambda path: 12.0)
    ctx = SimpleNamespace(cfg=example_config(), claims=None, agent="codex", model="m", operator="alice",
                          state=__import__("pathlib").Path("/tmp"))
    for job_id in ("PORT-Foo", "RT-Foo~1a", "FIX-RT-Foo~1", "GATE-Foo~1"):
        job = new_job(job_id)
        assert "only 12 GB free" in lane_for(job).eligible(job, ctx), job_id
    review = new_job("REV-PKG-Foo")
    assert lane_for(review).eligible(review, ctx) == ""                          # no build: no threshold


def test_a_full_disk_never_crashes_the_worker(tmp_path, monkeypatch):
    ctx = SimpleNamespace(wdir=tmp_path / "w1")

    def full(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(type(tmp_path), "write_text", full)
    assert worker.record_failure(ctx, "RT-Foo~1a") == 1                          # no exception
    monkeypatch.undo()

    def work_once(*a, **k):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(worker, "work_once", work_once)
    sleeps, lines = [], []

    def sleep(s):
        sleeps.append(s)
        raise KeyboardInterrupt
    cfg = example_config()
    with pytest.raises(KeyboardInterrupt):
        worker.work_loop(SimpleNamespace(cfg=cfg, board=FakeBoard()), None, list, log=lines.append, sleep=sleep)
    assert "No space left on device" in lines[0] and sleeps == [cfg.worker.idle_seconds]


def test_doctor_warns_below_forty_gigabytes(monkeypatch, tmp_path):
    from tauceti_roadmap_worker import cli
    monkeypatch.setattr(base, "free_gb", lambda path: 31.0)
    level, what, text = cli.free_space_row(tmp_path)
    assert (level, what) == (cli.WARN, "free space") and text.startswith("31 GB free on the state directory's disk (below 40")
    monkeypatch.setattr(base, "free_gb", lambda path: 128.0)
    assert cli.free_space_row(tmp_path)[0] == cli.OK


# --- the floor of the build lanes is the host's `[worker] min_free_gb`; fetching a pin stays at 20 GB ----

BUILD_JOBS = ("PORT-Foo", "RT-Foo~1a", "FIX-RT-Foo~1", "GATE-Foo~1", "PRREVIEW-Foo~1")
LOW = "only 10 GB free on the state directory's disk; fetching the shared Lake packages needs 20 GB"


def test_a_build_job_starts_at_or_above_the_hosts_floor_and_is_skipped_below_it(monkeypatch, tmp_path):
    """A host whose disk hovers around 20 GB lowers `[worker] min_free_gb`: its pull-request reviews and the
    other lanes that build start again, and a job below the floor is skipped with that floor in the reason."""
    ctx = SimpleNamespace(cfg=example_config(), claims=None, agent="codex", model="m", operator="alice", state=tmp_path,
                          wdir=tmp_path / "workers" / "w1")
    assert ctx.cfg.worker.min_free_gb == 20 == config.parse('[project]\nname = "P"\n').worker.min_free_gb
    monkeypatch.setattr(base, "free_gb", lambda path: 10.0)
    job = new_job("PRREVIEW-Foo~1")
    assert lane_for(job).eligible(job, ctx).endswith("needs 20 GB ([worker] min_free_gb)")       # the default
    ctx.cfg.worker.min_free_gb = 8
    for free, reason in ((10.0, ""), (8.0, ""), (7.0, "only 7 GB free on the state directory's disk; a lane that "
                                                      "builds the roadmap needs 8 GB ([worker] min_free_gb)")):
        monkeypatch.setattr(base, "free_gb", lambda path, free=free: free)
        for job_id in BUILD_JOBS:
            job = new_job(job_id)
            assert lane_for(job).eligible(job, ctx) == reason, (job_id, free)


def test_the_floor_is_at_least_two_and_a_host_sets_it_in_its_overlay(tmp_path):
    """Refused below 2 (TOML's `nan` too); a file of schema_version 1 that sets it loads without a warning."""
    project = '[project]\nname = "P"\n'
    for bad in ("1.9", "0", "-5", "nan"):
        with pytest.raises(config.ConfigError, match=r"worker\.min_free_gb must be at least 2"):
            config.parse(project + f"[worker]\nmin_free_gb = {bad}\n")
    two = config.parse(project + "[worker]\nmin_free_gb = 2\n")
    assert two.worker.min_free_gb == 2 and two.schema_version == 1 and two.warnings == []
    overlay = tmp_path / "overlay.toml"
    overlay.write_text("[worker]\nmin_free_gb = 8.5\n")
    tables, path = config.read_overlay(str(overlay))
    hosted = config.parse(project, overlay=tables, overlay_path=path)
    assert hosted.worker.min_free_gb == 8.5 and hosted.overlaid == ["worker.min_free_gb"]


def test_a_pin_is_never_fetched_below_twenty_gigabytes_whatever_the_floor(monkeypatch, tmp_path):
    """With the floor at 8 a review starts at 10 GB free: its worktree is wired, a pin that is not ready is
    not fetched (`MIN_FREE_GB_BUILD`) and the setup says why; a ready pin costs nothing."""
    cfg = example_config()
    cfg.worker.min_free_gb = 8
    ctx = SimpleNamespace(cfg=cfg, state=tmp_path / "state", dry_run=False)
    content, wt = checkout(tmp_path / "content"), checkout(tmp_path / "pr" / "Alpha")
    fetches = []
    monkeypatch.setattr(lake, "lake_on_path", lambda: "/usr/bin/lake")
    monkeypatch.setattr(lake, "ensure_lake_cache", lambda *a, **k: fetches.append(a) or "shared Lake packages fetched")
    monkeypatch.setattr(pr, "free_gb", lambda path: 10.0)
    setup = pr.wire_worktree(ctx, content, wt)
    assert setup.reason == LOW and setup.low_disk and not setup.ready and fetches == []
    assert lake.prepare_lake(content, ctx.state, free=lambda p: 10.0).low_disk and fetches == []
    shared = lake.shared_packages(ctx.state, wt)
    lake.mark_ready(shared, lake.lake_pin(wt))
    ready = pr.wire_worktree(ctx, content, wt)
    assert ready.ready and not ready.low_disk and fetches == []


class ClaimingBoard(FakeBoard):
    """The board's claim and release notes land on the job's issue, where the worker reads its claim back."""

    def set_state(self, job, state, comment="", expect="", labels=()):
        moved = super().set_state(job, state, comment, expect, labels)
        if moved and comment:
            self.comment(job.number, comment)
        return moved


REVIEW_PIN_DEFERRED = "its Lake packages are not ready and fetching them needs 20 GB free (10 GB free)"


def review_round(dry_ctx, monkeypatch, free, floor=8):
    """A pull-request review on a host with `min_free_gb = floor` and `free` GB free (git faked): the context,
    the job, the fetches of a pin, the builds of the gate."""
    from tauceti_roadmap_worker import gates
    ctx = dataclasses.replace(dry_ctx, dry_run=False, board=ClaimingBoard())
    ctx.cfg.worker.min_free_gb = floor
    job = new_job("PRREVIEW-Foo~1", inputs={"pr": 905, "head": SHA, "owner": "carol", "name": "Foo"}, number=7,
                  state="available")
    ctx.board.jobs = [job]
    for module in (base, pr):
        monkeypatch.setattr(module, "free_gb", lambda path: free)
    monkeypatch.setattr(lake, "lake_on_path", lambda: "/usr/bin/lake")
    fetches, built = [], []
    monkeypatch.setattr(lake, "ensure_lake_cache", lambda *a, **k: fetches.append(a) or "shared Lake packages fetched")
    monkeypatch.setattr(gates, "run_gate", lambda wt, name, opts, base="", build_cmd="": built.append(build_cmd)
                        or gates.GateResult(name))
    return ctx, job, fetches, built


def review_pin_ready(ctx):
    """The pin of the review's worktree (`<wdir>/pr/Foo`) marked fetched, as another worker would leave it."""
    wt = ctx.wdir / "pr" / "Foo"
    shared = lake.shared_packages(ctx.state, wt)
    shared.mkdir(parents=True, exist_ok=True)
    lake.mark_ready(shared, lake.lake_pin(wt))


def test_a_build_job_whose_pin_is_ready_starts_and_builds_below_twenty_gigabytes(dry_ctx, monkeypatch):  # noqa: F811
    ctx, job, fetches, built = review_round(dry_ctx, monkeypatch, 10.0)
    review_pin_ready(ctx)
    lane = lane_for(job)
    assert lane.eligible(job, ctx) == ""
    ws = lane.prepare(job, ctx)
    assert ws.extra["lake"].ready and fetches == [] and built == [ctx.cfg.gates.build]
    assert not (ws.job_dir / base.LAKE_WAIT).exists()


def test_a_build_job_whose_pin_is_not_ready_is_left_for_later_uncounted(dry_ctx, monkeypatch):  # noqa: F811
    """Below 20 GB a review whose pin would have to be fetched does not run: the round ends at the setup as for
    a job that was not eligible (released, no failure counted, nothing posted on the pull request, which `gh`
    None would refuse), and the next round leaves the job before claiming it while that pin is not ready."""
    ctx, job, fetches, built = review_round(dry_ctx, monkeypatch, 10.0)
    lines = []
    result = worker.run_job(ctx, job, lane_for(job), "key", log=lines.append)
    assert (result.status, result.detail) == ("skipped", REVIEW_PIN_DEFERRED)
    assert f"skip {job.id}: {REVIEW_PIN_DEFERRED}" in lines
    assert fetches == [] and built == []                           # neither the fetch nor the gate's build
    assert ctx.board.states == [(job.id, "claimed"), (job.id, "available")] and job.state == "available"
    assert [body.split(" by worker")[0] for _n, body in ctx.board.posted] == [f"Claimed for `{job.id}`", "Released"]
    assert worker.failures(ctx) == {}
    lines.clear()
    assert worker.work_once(ctx, None, log=lines.append).status == "idle"
    assert f"skip {job.id}: {REVIEW_PIN_DEFERRED}" in lines and len(ctx.board.states) == 2     # not claimed again
    # Taken again once the pin is ready (another worker of the host fetched it), or the disk has room for the fetch.
    for module in (base, pr):
        monkeypatch.setattr(module, "free_gb", lambda path: 20.0)
    assert lane_for(job).eligible(job, ctx) == ""
    for module in (base, pr):
        monkeypatch.setattr(module, "free_gb", lambda path: 10.0)
    review_pin_ready(ctx)
    assert lane_for(job).eligible(job, ctx) == ""
    ws = lane_for(job).prepare(job, ctx)
    assert built == [ctx.cfg.gates.build] and not (ws.job_dir / base.LAKE_WAIT).exists()


@pytest.mark.parametrize("job_id", [*BUILD_JOBS, "PKG-Foo", "REV-PKG-Foo~2", "FIX-PKG-Foo~2", "FIX-RT-Foo~2"])
def test_only_a_build_job_is_deferred_and_only_for_disk_space(tmp_path, monkeypatch, job_id):
    """The lanes that build stop at the setup; the package lanes keep `Suggested.lean: not elaborated — …`. A
    fetch that failed otherwise is no deferral (the lane says why, as before), and it forgets a kept pin."""
    monkeypatch.setattr(base, "free_gb", lambda path: 10.0)
    ws = base.Workspace(job_dir=tmp_path / "job", scratch=tmp_path, board=tmp_path, content=tmp_path, workdir=tmp_path,
                        report=tmp_path / "r.md", branch="b", job_id=job_id,
                        extra={"lake": lake.LakeSetup(tmp_path / "packages", reason=LOW, low_disk=True)})
    ws.job_dir.mkdir()
    ctx, wait = SimpleNamespace(state=tmp_path), ws.job_dir / base.LAKE_WAIT
    if base.builds(new_job(job_id)):
        with pytest.raises(base.LaneDeferred, match=r"needs 20 GB free \(10 GB free\)$"):
            base.defer_unfetched(ctx, ws, tmp_path)
        assert wait.is_file()
        ws.extra["lake"] = lake.LakeSetup(tmp_path / "packages", reason="lake exe cache get exited 1")
    base.defer_unfetched(ctx, ws, tmp_path)
    assert not wait.exists()


def test_at_the_default_floor_nothing_changes(dry_ctx, monkeypatch):  # noqa: F811
    """Below 20 GB the job is not started; above, a pin that is not ready is fetched, then built, as before."""
    ctx, job, fetches, built = review_round(dry_ctx, monkeypatch, 10.0, floor=20)
    assert lane_for(job).eligible(job, ctx) == ("only 10 GB free on the state directory's disk; a lane that builds "
                                                "the roadmap needs 20 GB ([worker] min_free_gb)")
    for module in (base, pr):
        monkeypatch.setattr(module, "free_gb", lambda path: 30.0)
    assert lane_for(job).eligible(job, ctx) == ""
    lane_for(job).prepare(job, ctx)
    assert len(fetches) == 1 and built == [ctx.cfg.gates.build]


def test_doctor_names_the_configured_floor(monkeypatch, tmp_path):
    from tauceti_roadmap_worker import cli
    cfg = config.parse('[project]\nname = "P"\n\n[worker]\nmin_free_gb = 8\n')
    monkeypatch.setattr(base, "free_gb", lambda path: 31.0)
    assert cli.free_space_row(tmp_path, cfg.worker.min_free_gb) == (
        cli.WARN, "free space", "31 GB free on the state directory's disk (below 40 GB; the build lanes (port, red "
                                "team, red-team fix, gate, pull-request review) stop below 8 GB)")
    assert cli.free_space_row(tmp_path)[2].endswith("stop below 20 GB)")                     # the default
    monkeypatch.setattr(base, "free_gb", lambda path: 128.0)
    level, _what, text = cli.free_space_row(tmp_path, cfg.worker.min_free_gb)
    assert level == cli.OK and text.endswith("stop below 8 GB)")
    # A floor above 40 GB: the warning follows it, since the build lanes stop there.
    monkeypatch.setattr(base, "free_gb", lambda path: 50.0)
    assert cli.free_space_row(tmp_path, 60)[:2] == (cli.WARN, "free space")


def git_repo(path):
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    subprocess.run(["git", "-C", str(path), "-c", "user.name=t", "-c", "user.email=t@x", "commit", "-q",
                    "--allow-empty", "-m", "base"], check=True)
    return path


@needs_git
def test_the_sweep_never_touches_the_workers_briefs(tmp_path):
    """Regression (e9c34fc, chris-1 at 09:18Z): the start sweep removed build/<version>, the worker's
    snapshot of the briefs, and every lane after it failed "no brief for lane 'redteam'"."""
    from tauceti_roadmap_worker import build, prompts, references
    wdir = tmp_path / "workers" / "w1"
    content = git_repo(wdir / "content")
    try:
        snap = build.snapshot(wdir, "0.1.0+cdd51166a2")
        done = wdir / "pr" / "Finished"
        subprocess.run(["git", "-C", str(content), "worktree", "add", "-q", "--detach", str(done), "HEAD"], check=True)
        stray = wdir / "port" / "NotAWorktree"
        stray.mkdir(parents=True)
        (stray / "notes.md").write_text("kept")
        ctx = SimpleNamespace(wdir=wdir, board=FakeBoard(jobs=[]))
        assert worker.sweep_worktrees(ctx, log=lambda line: None) == ["pr/Finished"]
        assert (snap / "prompts" / "redteam.md").is_file() and (stray / "notes.md").is_file()
        assert "__REPORT__" in prompts.template("redteam")                    # a lane after the sweep renders its brief
    finally:
        prompts.use(None)
        references.use_templates(None)


@needs_git
def test_a_branch_an_earlier_lane_still_holds_is_freed(tmp_path):
    """Regression (chris-1 at 04:32Z): "fatal: 'roadmap/arithmetic-dynamics' is already used by worktree"."""
    content = git_repo(tmp_path / "content")
    old = tmp_path / "w1" / "port" / "ArithmeticDynamics"
    subprocess.run(["git", "-C", str(content), "worktree", "add", "-q", "-b", "roadmap/arithmetic-dynamics", str(old),
                    "HEAD"], check=True)
    new = tmp_path / "w1" / "pr" / "ArithmeticDynamics"
    subprocess.run(["git", "-C", str(content), "worktree", "add", "-q", "--detach", str(new), "HEAD"], check=True)
    assert [p.resolve() for p in pr.worktrees_holding(content, "roadmap/arithmetic-dynamics")] == [old.resolve()]
    removed = pr.release_branch(content, "roadmap/arithmetic-dynamics", keep=new)
    assert [p.resolve() for p in removed] == [old.resolve()] and not old.exists()
    subprocess.run(["git", "-C", str(new), "checkout", "-q", "-B", "roadmap/arithmetic-dynamics", "HEAD"], check=True)
