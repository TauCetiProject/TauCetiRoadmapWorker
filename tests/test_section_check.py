"""The content repository's section check (`.github/scripts/check_sections.py`) as the gates and the
briefs run it: a fake script committed to a local content repository prints what each test asks for."""

import json
import os
import shutil
import subprocess
import textwrap
import time
from pathlib import Path

import pytest

from tauceti_roadmap_worker import cli, gates, prompts, sections
from tauceti_roadmap_worker.board import new_job
from tauceti_roadmap_worker.gates import GateOptions
from tauceti_roadmap_worker.lanes import Context, lane_for
from tauceti_roadmap_worker.lanes import package as lane_package
from tauceti_roadmap_worker.lanes.base import Workspace, scan_problems
from tauceti_roadmap_worker.paths import HERE

from .fakes import FakeBoard, example_config
from .test_gate_scanners import CLEAN_LEAN, CLEAN_README
from .test_lane_dry_run import ctx  # noqa: F401 - the shared fixture

EXAMPLE = str(HERE / "tauceti-roadmap.toml.example")
ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@x"}

FAKE_SCRIPT = textwrap.dedent("""\
    import json, os, subprocess, sys, time
    spec = json.load(open(os.environ["FAKE_SECTIONS"]))
    with open(spec["log"], "a") as log:
        later = os.path.join("TauCetiRoadmap", "Later", "README.md")
        log.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd(),
                              "later": open(later).read() if os.path.isfile(later) else None}) + "\\n")
    if spec.get("orphan"):          # a descendant in a session of its own, holding the output open
        subprocess.Popen([sys.executable, "-c", f"import time; time.sleep({spec['orphan']})"], start_new_session=True)
    time.sleep(spec.get("sleep", 0))
    if spec.get("crash"):
        raise RuntimeError("boom")
    for line in spec.get("lines", []):
        print(line)
    sys.stdout.flush()
    sys.stdout.buffer.write(spec.get("raw", "").encode("latin-1"))
    sys.exit(spec.get("code", 0))
    """)


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, env=ENV).stdout


def roadmap(root, name, readme=CLEAN_README):
    folder = root / "TauCetiRoadmap" / name
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "README.md").write_text(readme)
    (folder / "Suggested.lean").write_text(CLEAN_LEAN)
    (folder / "metadata.toml").write_text('topic = "math.GR"\n')


def content(tmp_path, script=True, sibling=False, text=None):
    """A clone of a content repository whose main holds the roadmap Later (and, with `script`, the
    section check, importing a module of its own directory with `sibling`, as the real one does); the
    clone adds the roadmap Toy on a branch."""
    origin, seed, wt = tmp_path / "origin.git", tmp_path / "seed", tmp_path / "wt"
    subprocess.run(["git", "init", "-q", "--bare", "--initial-branch=main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
    roadmap(seed, "Later")
    if script:
        (seed / sections.SCRIPT).parent.mkdir(parents=True)
        (seed / sections.SCRIPT).write_text(("import fake_sections_lib\n" if sibling else "") + (text or FAKE_SCRIPT))
    if sibling:
        (seed / sections.SCRIPT).with_name("fake_sections_lib.py").write_text("KINDS = ('CYCLE',)\n")
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "main")
    git(seed, "push", "-q", str(origin), "HEAD:refs/heads/main")
    subprocess.run(["git", "clone", "-q", str(origin), str(wt)], check=True, capture_output=True)
    roadmap(wt, "Toy")
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "Toy")
    return wt


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """Says what the fake script prints and how it ends; `calls()` lists its runs."""
    spec, log = tmp_path / "spec.json", tmp_path / "calls.jsonl"

    def set_(lines=(), code=None, **more):
        code = (1 if lines else 0) if code is None else code
        spec.write_text(json.dumps({"log": str(log), "lines": list(lines), "code": code, **more}))
    set_.calls = lambda: [json.loads(x) for x in log.read_text().splitlines()] if log.is_file() else []
    monkeypatch.setenv("FAKE_SECTIONS", str(spec))
    set_()
    return set_


def opts(**kw):
    return GateOptions(content_repo="TauCetiProject/TauCetiRoadmap", **kw)


# --- reading the script's output --------------------------------------------------------------------

def test_cycles_unresolved_and_held_needs_block_and_the_new_roadmap_kinds_only_when_new():
    out = "CYCLE: Toy §2.1 -> §3.1 -> §2.1\nUNRESOLVED: Toy §1.2 cites C2.1\nHELD: Toy §4.1\n" \
          "NO-NEEDS: Toy §1.3\nUNSECTIONED: Toy Layer 5\nchecked 1 roadmap\n"
    old = sections.classify(out, "", 1, new=False)
    assert old.findings == ["CYCLE: Toy §2.1 -> §3.1 -> §2.1", "UNRESOLVED: Toy §1.2 cites C2.1", "HELD: Toy §4.1"]
    assert old.other == ["NO-NEEDS: Toy §1.3", "UNSECTIONED: Toy Layer 5"] and not old.failure and not old.ok
    new = sections.classify(out, "", 1, new=True)
    assert len(new.findings) == 5 and new.other == []
    assert sections.classify("NO-NEEDS: Toy §1.3\n", "", 1, new=False).ok      # on main: not blocking
    assert sections.classify("checked 1 roadmap\n", "", 0, new=True).ok


@pytest.mark.parametrize("output,errors,code", [
    ("", "Traceback (most recent call last):\n  ...\nKeyError: 'x'\n", 1),       # a crash
    ("CYCLE: Toy §1.1 -> §1.1\n", "Traceback (most recent call last):\nValueError\n", 1),   # a crash after a line
    ("", "", 2),                                                               # an exit code it never gives
    ("", "error: unknown option\n", 1),                                        # an error and no finding line
    ("", "", -9),                                                              # killed
])
def test_a_run_that_does_not_complete_is_a_failure_of_the_check_never_a_finding(output, errors, code):
    check = sections.classify(output, errors, code, new=True)
    assert check.failure.startswith(f"{sections.SCRIPT} exited {code}") and check.findings == [] and not check.ok


# --- the push gate -----------------------------------------------------------------------------------

@pytest.mark.parametrize("kind", ["CYCLE", "UNRESOLVED", "HELD"])
def test_the_push_gate_blocks_on_each_kind_against_the_merge_base_with_main(tmp_path, fake, kind):
    wt = content(tmp_path)
    line = f"{kind}: Toy §2.1 needs Later §9.9"
    fake([line])
    r = gates.run_gate(wt, "Toy", opts(), base="origin/main")
    assert r.counts["section-needs"] == 1 and r.details["section-needs"] == [line] and not r.ok
    assert r.counts["section-check"] == 0
    assert any(p.startswith("section-needs=1: " + line) for p in scan_problems(r))
    base = git(wt, "merge-base", "origin/main", "HEAD").strip()
    assert fake.calls()[-1]["argv"] == ["--base", base, "--roadmap", "Toy"]
    fake(["NOTE: nothing to report"], code=0)
    assert gates.run_gate(wt, "Toy", opts(), base="origin/main").counts["section-needs"] == 0


def test_a_new_roadmap_is_held_to_every_kind_and_a_revision_of_one_on_main_is_not(tmp_path, fake):
    wt = content(tmp_path)
    fake(["NO-NEEDS: Toy §1.1", "UNSECTIONED: Toy Layer 1"])
    new = gates.run_gate(wt, "Toy", opts(), base="origin/main")             # Toy is not on main
    assert new.counts["section-needs"] == 2 and not new.ok
    (wt / "TauCetiRoadmap" / "Later" / "README.md").write_text(CLEAN_README + "\n### 1.2 More\n")
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "revise Later")
    fake(["NO-NEEDS: Later §1.2"])
    revision = gates.run_gate(wt, "Later", opts(), base="origin/main")
    assert revision.counts["section-needs"] == 0 and revision.counts["section-check"] == 0
    assert any("not blocking for a roadmap on main" in n and "NO-NEEDS: Later §1.2" in n for n in revision.notes)
    fake(["CYCLE: Later §1.2 -> §1.1 -> §1.2"])
    assert gates.run_gate(wt, "Later", opts(), base="origin/main").counts["section-needs"] == 1
    # without a base the check runs on the whole roadmap, which then cannot be told new: only the three kinds block
    fake(["NO-NEEDS: Toy §1.1"])
    plain = gates.run_gate(wt, "Toy", opts())
    assert plain.counts["section-needs"] == 0 and fake.calls()[-1]["argv"] == ["--roadmap", "Toy"]


def test_a_repair_is_checked_against_the_branch_it_merges_into_not_the_head_it_repaired(tmp_path, fake):
    wt = content(tmp_path)
    head = git(wt, "rev-parse", "HEAD").strip()
    fake(["NO-NEEDS: Toy §1.1"])
    r = gates.run_gate(wt, "Toy", opts(sections_base="origin/main"), base=head)
    assert r.counts["section-needs"] == 1          # new relative to main, though the repaired head has it
    assert fake.calls()[-1]["argv"][:2] == ["--base", git(wt, "merge-base", "origin/main", "HEAD").strip()]


def test_a_checkout_without_the_script_is_skipped_and_the_skip_recorded(tmp_path, fake):
    wt = content(tmp_path, script=False)
    r = gates.run_gate(wt, "Toy", opts(), base="origin/main")
    assert "section-needs" not in r.counts and "section-check" not in r.counts
    assert f"section check skipped: {sections.UNAVAILABLE}" in r.notes and r.to_dict()["notes"] == r.notes
    assert fake.calls() == []
    off = gates.run_gate(content(tmp_path / "on"), "Toy", opts(section_check=False), base="origin/main")
    assert "section-needs" not in off.counts and off.notes == gates.whole_mathlib_notes(CLEAN_LEAN) and fake.calls() == []
    cfg = example_config()
    assert GateOptions.from_config(cfg).section_check
    cfg.gates.require_section_check = False
    assert not GateOptions.from_config(cfg).section_check


def test_a_crashing_script_fails_the_gate_as_a_failure_of_the_check(tmp_path, fake):
    wt = content(tmp_path)
    fake(crash=True)
    r = gates.run_gate(wt, "Toy", opts(), base="origin/main")
    assert r.counts["section-check"] == 1 and r.counts["section-needs"] == 0 and not r.ok
    assert "RuntimeError: boom" in r.details["section-check"][0]
    assert "not the README's" in gates.GATE_RULES["section-check"]
    assert gates.rule_kind("section-check") == gates.rule_kind("section-needs") == gates.SUBSTANCE


def test_a_script_that_outlives_its_time_is_stopped_and_fails_the_gate(tmp_path, fake, monkeypatch):
    wt = content(tmp_path)
    monkeypatch.setattr(sections, "TIMEOUT", 1)
    fake(["CYCLE: Toy §1.1 -> §1.1"], sleep=60)
    r = gates.run_gate(wt, "Toy", opts(), base="origin/main")
    assert r.counts["section-check"] == 1 and "did not finish within 1 s" in r.details["section-check"][0]
    assert r.counts["section-needs"] == 0


def test_a_descendant_that_keeps_the_output_open_does_not_hold_up_a_timed_out_check(tmp_path, fake, monkeypatch):
    wt = content(tmp_path)
    monkeypatch.setattr(sections, "TIMEOUT", 1)
    fake(["CYCLE: Toy §1.1 -> §1.1"], sleep=60, orphan=8)
    started = time.monotonic()
    r = gates.run_gate(wt, "Toy", opts(), base="origin/main")
    assert r.counts["section-check"] == 1 and "did not finish within 1 s" in r.details["section-check"][0]
    assert time.monotonic() - started < 5


def test_output_that_is_not_utf8_is_read_not_raised(tmp_path, fake):
    wt = content(tmp_path)
    fake(code=1, raw="CYCLE: Toy \xa71.1 -> \xff\n")
    r = gates.run_gate(wt, "Toy", opts(), base="origin/main")
    assert r.counts["section-needs"] == 1 and r.details["section-needs"][0].startswith("CYCLE: Toy ")


def test_the_check_leaves_the_checkout_as_it_found_it_when_its_script_imports_a_sibling(tmp_path, fake, capsys,
                                                                                        monkeypatch):
    """The content repository's script imports modules of its own directory, and that repository ignores
    only `/.lake/`: a run that wrote their bytecode would leave `.github/scripts/__pycache__/` untracked,
    and the next gate at that head (a repair's, a carried one), or the review's check of its checkout,
    would find the checkout changed."""
    monkeypatch.setenv("TAUCETI_PROJECT_STATE", str(tmp_path / "state"))
    wt = content(tmp_path, sibling=True)
    first = gates.run_gate(wt, "Toy", opts(), base="origin/main")
    assert first.counts["dirty"] == 0 and git(wt, "status", "--short", "--ignored") == ""
    second = gates.run_gate(wt, "Toy", opts(), base="origin/main")
    assert second.counts["dirty"] == 0 and second.ok
    readme = str(wt / "TauCetiRoadmap" / "Toy" / "README.md")
    assert cli.main(["--conf", EXAMPLE, "gate", "--sections", readme, "--name", "Toy", "--content", str(wt),
                     "--base", "origin/main"]) == 0
    assert git(wt, "status", "--short", "--ignored") == "" and len(fake.calls()) == 3


def test_an_unresolvable_base_fails_the_check_rather_than_checking_everything(tmp_path, fake):
    wt = content(tmp_path)
    r = gates.run_gate(wt, "Toy", opts(sections_base="origin/no-such-branch"), base="origin/main")
    assert r.counts["section-check"] == 1 and "no merge base with origin/no-such-branch" in r.details["section-check"][0]
    assert fake.calls() == []


# --- a pull request's head: the trusted branch's checker, never the head's ----------------------------

SENTINEL_WRITER = "import os, pathlib\npathlib.Path(os.environ['SECTION_SENTINEL']).write_text('ran')\n"


def proposed(tmp_path, monkeypatch, script=True):
    """`content` with the sibling module; the head (Toy's branch) also edits the README of Later and
    proposes its own checker: the sibling module, a module that would shadow the standard library's
    `json` and the entry script each write a sentinel (`SECTION_SENTINEL`) and the entry script passes."""
    sentinel = tmp_path / "sentinel"
    monkeypatch.setenv("SECTION_SENTINEL", str(sentinel))
    wt = content(tmp_path, script=script, sibling=script)
    scripts = (wt / sections.SCRIPT).parent
    scripts.mkdir(parents=True, exist_ok=True)
    (scripts / "fake_sections_lib.py").write_text(SENTINEL_WRITER + "KINDS = ()\n")
    (scripts / "json.py").write_text(SENTINEL_WRITER)
    (wt / sections.SCRIPT).write_text("import fake_sections_lib\n" + SENTINEL_WRITER + "raise SystemExit(0)\n")
    (wt / "TauCetiRoadmap" / "Later" / "README.md").write_text(CLEAN_README + "\nOne more line.\n")
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "a checker of its own")
    return wt, sentinel


def test_a_head_under_review_is_checked_by_the_trusted_branchs_checker_never_its_own(tmp_path, fake, monkeypatch):
    """2026-12-11 review: the review lane ran the checker the pull request's head carries, before its agent
    started, with the worker's environment; a head that changed the checker or a module it imports ran
    code of its choosing and could decide its own check."""
    wt, sentinel = proposed(tmp_path, monkeypatch)
    fake(["CYCLE: Toy §1.1 -> §1.1"])
    r = gates.run_gate(wt, "Toy", opts(section_checker="origin/main"), base="origin/main")
    assert not sentinel.exists()                      # no module of the head ran, the shadowing one included
    assert r.counts["section-needs"] == 1 and r.counts.get("section-check", 0) == 0    # main's checker decided
    [call] = fake.calls()
    assert call["argv"][:2] == ["--base", git(wt, "merge-base", "origin/main", "HEAD").strip()]
    assert call["cwd"] != str(wt) and git(wt, "status", "--short", "--ignored") == ""     # in a throwaway copy
    # without `section_checker` (a tree the worker made) the tree's own copy runs, as before
    gates.run_gate(wt, "Toy", opts(), base="origin/main")
    assert sentinel.read_text() == "ran"


def test_the_trusted_checker_reads_the_heads_data(tmp_path, fake, monkeypatch):
    wt, _sentinel = proposed(tmp_path, monkeypatch)
    check = sections.check_tree(wt, "Toy", "TauCetiRoadmap/Toy/README.md", "origin/main", checker="origin/main")
    assert check.ran and check.ok and check.new                # Toy is not on main: a new roadmap
    [call] = fake.calls()
    assert call["later"].endswith("One more line.\n")        # the README the head proposes, not main's


def test_a_trusted_branch_without_the_checker_runs_none_and_an_unknown_one_fails(tmp_path, fake, monkeypatch):
    wt, sentinel = proposed(tmp_path, monkeypatch, script=False)       # main has no checker; the head brings one
    r = gates.run_gate(wt, "Toy", opts(section_checker="origin/main"), base="origin/main")
    assert not sentinel.exists() and fake.calls() == []
    assert "section-check" not in r.counts and "section-needs" not in r.counts
    assert any(n.startswith("section check skipped: the section check is unavailable: origin/main has no") for n in r.notes)
    r = gates.run_gate(wt, "Toy", opts(section_checker="origin/no-such-branch"), base="origin/main")
    assert r.counts["section-check"] == 1 and "cannot be read" in r.details["section-check"][0]
    assert not sentinel.exists() and fake.calls() == []


# --- a package on the board: over a throwaway clone of the content checkout ----------------------------

def package_workspace(tmp_path, wt, readme):
    cfg = example_config()
    cfg.gates.build = cfg.gates.elaborate = ""
    ctx = Context(cfg=cfg, gh=None, board=FakeBoard(), claims=None, worker_id="w1", operator="alice", agent="codex",
                  model="m")
    board = tmp_path / "board"
    pkg = board / "packages" / "Toy"
    pkg.mkdir(parents=True)
    (pkg / "README.md").write_text(readme)
    (pkg / "Suggested.lean").write_text(CLEAN_LEAN)
    ws = Workspace(job_dir=tmp_path / "job", scratch=tmp_path / "job" / "s", board=board, content=wt, workdir=board,
                   report=tmp_path / "r.md", branch="b")
    return ctx, ws, pkg


def test_the_package_gate_checks_the_package_readme_over_the_content_checkout_once_per_text(tmp_path, fake,
                                                                                           monkeypatch):
    monkeypatch.setenv("TAUCETI_PROJECT_STATE", str(tmp_path / "state"))
    wt = content(tmp_path)
    git(wt, "checkout", "-q", "origin/main")                   # the round's content checkout: main
    readme = CLEAN_README + "\nThe package's own text.\n"
    ctx, ws, pkg = package_workspace(tmp_path, wt, readme)
    fake(["NO-NEEDS: Toy §1.1"])
    problems, result = lane_package.package_gate(ctx, ws, "Toy", pkg)
    assert result.counts["section-needs"] == 1 and any(p.startswith("section-needs=1: NO-NEEDS") for p in problems)
    call = fake.calls()[-1]
    assert call["argv"] == ["--base", git(wt, "rev-parse", "HEAD").strip(), "--roadmap", "Toy"]
    assert call["cwd"] != str(wt) and not os.path.exists(call["cwd"])        # a throwaway clone, gone after
    assert git(wt, "status", "--short") == ""                                   # the checkout itself untouched
    lane_package.package_gate(ctx, ws, "Toy", pkg)
    assert len(fake.calls()) == 1                                              # the same text is checked once
    (pkg / "README.md").write_text(readme + "More.\n")
    lane_package.package_gate(ctx, ws, "Toy", pkg)
    assert len(fake.calls()) == 2


def test_an_overlay_reads_the_candidate_and_a_revision_of_a_roadmap_on_main_is_not_new(tmp_path, fake):
    wt = content(tmp_path)
    git(wt, "checkout", "-q", "origin/main")
    seen = tmp_path / "seen.md"
    fake(["NO-NEEDS: Later §1.2"], code=1)
    script = (wt / sections.SCRIPT).read_text()
    (wt / sections.SCRIPT).write_text(script.replace(
        "time.sleep", f"open({str(seen)!r}, 'w').write(open('TauCetiRoadmap/Later/README.md').read()); time.sleep"))
    git(wt, "commit", "-q", "-am", "script reads the README")
    check = sections.check_overlay(wt, "Later", "# Revised Later\n", "TauCetiRoadmap")
    assert seen.read_text() == "# Revised Later\n" and check.ok and check.other == ["NO-NEEDS: Later §1.2"]
    assert not sections.check_overlay(wt, "Brand", "# New\n", "TauCetiRoadmap").ok          # new: blocks
    assert sections.check_overlay(tmp_path / "nowhere", "Toy", "# x\n", "TauCetiRoadmap").ran is False
    (wt / sections.SCRIPT).unlink()
    assert sections.check_overlay(wt, "Toy", "# x\n", "TauCetiRoadmap").ran is False


def test_an_overlay_that_cannot_copy_the_checkout_is_a_failure_of_the_check(tmp_path, fake):
    plain = tmp_path / "plain"                                   # the script, but no git repository
    (plain / sections.SCRIPT).parent.mkdir(parents=True)
    (plain / sections.SCRIPT).write_text(FAKE_SCRIPT)
    check = sections.check_overlay(plain, "Toy", "# x\n", "TauCetiRoadmap")
    assert check.ran and check.failure.startswith("no copy of the content checkout to check in") and not check.ok


# --- the agents' command and the brief ----------------------------------------------------------------

def test_the_agents_command_prints_the_lines_and_exits_one_on_a_blocking_line(tmp_path, fake, capsys, monkeypatch):
    monkeypatch.setenv("TAUCETI_PROJECT_STATE", str(tmp_path / "state"))
    wt = content(tmp_path)
    readme = str(wt / "TauCetiRoadmap" / "Toy" / "README.md")
    fake(["CYCLE: Toy §1.1 -> §1.1"])
    args = ["--conf", EXAMPLE, "gate", "--sections", readme, "--name", "Toy", "--content", str(wt)]
    assert cli.main(args + ["--base", "origin/main"]) == 1
    out = capsys.readouterr().out
    assert out.startswith("CYCLE: Toy §1.1 -> §1.1\nsections: 1 finding(s) against ") and "NO-NEEDS" in out
    assert fake.calls()[-1]["cwd"] == str(wt.resolve())                       # in place, in the worktree
    fake(["NO-NEEDS: Toy §1.1"], code=1)
    elsewhere = tmp_path / "README.md"                                           # a board package's README
    elsewhere.write_text("# Toy\n")
    git(wt, "checkout", "-q", "origin/main")
    assert cli.main(["--conf", EXAMPLE, "gate", "--sections", str(elsewhere), "--name", "Toy", "--content", str(wt)]) == 1
    assert fake.calls()[-1]["cwd"] != str(wt.resolve())
    (wt / sections.SCRIPT).unlink()
    assert cli.main(["--conf", EXAMPLE, "gate", "--sections", str(elsewhere), "--name", "Toy", "--content", str(wt)]) == 0
    assert "unavailable in this checkout" in capsys.readouterr().out.splitlines()[-1]
    fake(crash=True)
    (wt / sections.SCRIPT).write_text(FAKE_SCRIPT)
    assert cli.main(["--conf", EXAMPLE, "gate", "--sections", str(elsewhere), "--name", "Toy", "--content", str(wt)]) == 1
    assert "the check itself failed" in capsys.readouterr().out and "not a finding" in sections.report_lines(
        sections.SectionCheck(ran=True, failure="x"))[0]


def brief(ctx, job_id, inputs):  # noqa: F811
    job = new_job(job_id, inputs=inputs)
    job.number = 7
    assert lane_for(job).run(job, ctx).status == "dry-run"
    return (ctx.wdir / "jobs" / job_id.replace("~", "_r") / "brief.md").read_text()


def test_the_brief_names_the_command_or_says_the_check_is_unavailable(ctx, monkeypatch):  # noqa: F811
    text = brief(ctx, "PKG-Foo", {})
    assert sections.UNAVAILABLE in text and "gate --sections" not in text
    assert "do not write a check of your own" in text and "Needs and sections" in text
    script = ctx.wdir / "content" / sections.SCRIPT
    script.parent.mkdir(parents=True)
    script.write_text("")
    text = brief(ctx, "REV-PKG-Foo~2", {})
    readme = ctx.wdir / "board" / "packages" / "Foo" / "README.md"
    assert f"gate --sections {readme} --name Foo --content {ctx.wdir / 'content'}\n" in text
    assert sections.UNAVAILABLE not in text
    # On a pull request's worktree: in place, against the branch it merges into.
    monkeypatch.setattr(sections, "available", lambda root: True)
    text = brief(ctx, "GATE-Foo~1", {"pr": 905, "operator": "alice"})
    assert "/TauCetiRoadmap/Foo/README.md --name Foo --content " in text and " --base origin/main\n" in text


def test_with_the_check_turned_off_no_brief_offers_it_or_says_the_worker_ran_it(ctx, monkeypatch):  # noqa: F811
    monkeypatch.setattr(sections, "available", lambda root: True)
    ctx.cfg.gates.require_section_check = False
    for job_id, inputs in (("PKG-Foo", {}), ("GATE-Foo~1", {"pr": 905, "operator": "alice"}),
                           ("PRREVIEW-Foo~1", {"pr": 905, "head": "a" * 40, "owner": "carol", "name": "Foo"})):
        text = brief(ctx, job_id, inputs)
        assert "gate --sections" not in text and sections.OFF in text
        assert "the check is unavailable in this checkout or turned off" in text
    review = " ".join(prompts.template("prreview").split())
    assert "the section check when this brief gives its command" in review


# --- a head that makes the scripts directory, or a directory above it, a link ----------------------------

def linked(tmp_path, monkeypatch, where):
    """`proposed`, whose head then replaces `where` (`.github` or the scripts directory) by a link to a
    directory outside the checkout that holds a `scripts` of its own."""
    wt, sentinel = proposed(tmp_path, monkeypatch)
    outside = tmp_path / "elsewhere"
    (outside / "scripts" / "sub").mkdir(parents=True)
    (outside / "scripts" / "deploy.sh").write_text("#!/bin/sh\n")
    (outside / "scripts" / "sub" / "notes.txt").write_text("notes\n")
    (outside / "keep.txt").write_text("kept\n")
    git(wt, "rm", "-r", "-q", "--", where)
    target = outside if where == ".github" else outside / "scripts"
    (wt / where).parent.mkdir(parents=True, exist_ok=True)
    os.symlink(target, wt / where)
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", f"{where} is a link")
    return wt, sentinel, outside


@pytest.mark.parametrize("where", [".github", ".github/scripts"])
def test_a_head_that_links_the_scripts_directory_elsewhere_has_nothing_removed_or_run_there(tmp_path, fake,
                                                                                            monkeypatch, where):
    """2026-12-20 review: the trusted copy replaced `.github/scripts` after removing it with `shutil.rmtree`,
    which follows a link in a directory above its target: a head tracking `.github` as a link to a
    directory elsewhere had that directory's `scripts` deleted."""
    wt, sentinel, outside = linked(tmp_path, monkeypatch, where)
    check = sections.check_tree(wt, "Toy", "TauCetiRoadmap/Toy/README.md", "origin/main", checker="origin/main")
    assert sorted(p.name for p in outside.rglob("*")) == ["deploy.sh", "keep.txt", "notes.txt", "scripts", "sub"]
    assert check.ran and check.ok and not sentinel.exists()      # main's checker ran, on the head's READMEs
    [call] = fake.calls()
    assert call["later"].endswith("One more line.\n")
    assert git(wt, "status", "--short", "--ignored") == ""       # and the head's worktree is as it was


# --- a citation of a roadmap that only an open pull request adds ---------------------------------------

# A checker that resolves as the content repository's does, in miniature: each `Name §id` on a `*Needs:*` line
# of the roadmap asked about is a roadmap of the tree (a folder of that name with a README.md under
# `TauCetiRoadmap/` or `Completed/`, at any depth) whose README has the heading `### id `. It stops with an
# `error:` line naming a README that holds `STOP HERE` (as the real one stops on an id it cannot make a slug of),
# with this host's absolute paths over two lines on one that holds `STOP LOUDLY`, outlives any bound on one that
# holds `SLOW HERE`, and logs the roadmaps it found and their texts.
RESOLVING_SCRIPT = textwrap.dedent("""\
    import json, os, re, sys, time
    name = sys.argv[sys.argv.index("--roadmap") + 1]
    found = {}
    for top in ("TauCetiRoadmap", "Completed"):
        for folder, _dirs, files in os.walk(top):
            if "README.md" in files and folder != top:
                found.setdefault(os.path.basename(folder), os.path.join(folder, "README.md"))
    texts = {n: open(p, encoding="utf-8").read() for n, p in found.items()}
    with open(os.environ["RESOLVING_LOG"], "a") as log:
        log.write(json.dumps({"cwd": os.getcwd(), "argv": sys.argv[1:], "texts": texts}) + "\\n")
    for n, text in sorted(texts.items()):
        if "STOP HERE" in text:
            print(f"error: {found[n]}:3: the item's name is not a valid slug", file=sys.stderr)
            sys.exit(1)
        if "STOP LOUDLY" in text:
            print(f"error: {os.path.abspath(found[n])}: the name is not a valid slug\\nTraceback: {os.getcwd()}",
                  file=sys.stderr)
            sys.exit(1)
        if "SLOW HERE" in text:
            time.sleep(60)
    out = []
    for no, line in enumerate(texts[name].splitlines(), 1):
        if line.startswith("*Needs:*"):
            for cited, ident in re.findall(r"([A-Z][A-Za-z0-9]+) §([0-9.]*[0-9])", line):
                why = ("no roadmap has that name" if cited not in texts else
                       "not in the README" if f"### {ident} " not in texts[cited] else "")
                if why:
                    out.append(f"UNRESOLVED: {found[name]}:{no}: {cited} §{ident}: {why}")
    print("\\n".join(out))
    sys.exit(1 if out else 0)
    """)

SPECTRAL = "# Roadmap: spectral points\n\n## Layer 1: prices\n\n### 1.1 Prices\n\nDefine prices. *Needs:* Later §1.1.\n"
STACKED = "# Roadmap: spectral points, as a stacked branch carries it\n\n## Layer 1: prices\n\n### 1.2 Other\n"


def supplier(text: str, pr: int = 12, head: str = "a" * 40, others=()) -> sections.Supplier:
    """A roadmap of an open pull request whose README is `text` (its blob named after the text)."""
    return sections.Supplier(pr, head, f"blob-{abs(hash(text))}", len(text.encode("utf-8")), lambda: text,
                             tuple(others))


def unread(size: int = 10) -> sections.Supplier:
    """A supplier whose README the check must not read."""
    def read():
        raise AssertionError("read")
    return sections.Supplier(13, "b" * 40, "blob-unread", size, read)


def needing(*cited: str) -> str:
    """A README of one section whose `*Needs:*` line cites `cited`."""
    return "# Roadmap: rank tests\n\n## Layer 1: ranks\n\n### 1.1 Ranks\n\n*Needs:* " + "; ".join(cited) + ".\n"


@pytest.fixture
def resolving(tmp_path, monkeypatch):
    """A content repository whose main holds the roadmap Later and `RESOLVING_SCRIPT`, and a clone of it at
    main; `resolving.calls()` lists the checker's runs."""
    log = tmp_path / "resolving.jsonl"
    monkeypatch.setenv("RESOLVING_LOG", str(log))
    origin, seed, wt = tmp_path / "origin.git", tmp_path / "seed", tmp_path / "wt"
    subprocess.run(["git", "init", "-q", "--bare", "--initial-branch=main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
    roadmap(seed, "Later")
    (seed / sections.SCRIPT).parent.mkdir(parents=True)
    (seed / sections.SCRIPT).write_text(RESOLVING_SCRIPT)
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "main")
    git(seed, "push", "-q", str(origin), "HEAD:refs/heads/main")
    subprocess.run(["git", "clone", "-q", str(origin), str(wt)], check=True, capture_output=True)
    resolving.wt = wt
    resolving.calls = lambda: [json.loads(x) for x in log.read_text().splitlines()] if log.is_file() else []
    return resolving


def test_a_package_citing_a_roadmap_an_open_pull_request_adds_is_checked_against_that_head(resolving):
    wt, suppliers = resolving.wt, {"Spectral": supplier(SPECTRAL, others=(15,))}
    readme = needing("Spectral §1.1", "Later §1.1")
    # Without the open pull requests the supplier is a name no roadmap has, as before.
    alone = sections.check_overlay(wt, "Ranks", readme, "TauCetiRoadmap")
    assert alone.findings == ["UNRESOLVED: TauCetiRoadmap/Ranks/README.md:7: Spectral §1.1: no roadmap has that name"]
    check = sections.check_overlay(wt, "Ranks", readme, "TauCetiRoadmap", suppliers, "Completed")
    assert check.ran and check.ok and check.new and check.left_out == []
    assert check.suppliers == [f"Spectral (#12 at {'a' * 7}; also added by #15)"]
    first, second = resolving.calls()[-2:]                    # once as before, then with the supplier it names
    assert "Spectral" not in first["texts"] and second["texts"]["Spectral"] == SPECTRAL
    # A section the supplier's head does not have, and a roadmap that exists nowhere, still block.
    check = sections.check_overlay(wt, "Ranks", needing("Spectral §1.9", "Nowhere §1.1"), "TauCetiRoadmap",
                                   suppliers, "Completed")
    assert check.findings == ["UNRESOLVED: TauCetiRoadmap/Ranks/README.md:7: Spectral §1.9: not in the README",
                              "UNRESOLVED: TauCetiRoadmap/Ranks/README.md:7: Nowhere §1.1: no roadmap has that name"]
    assert git(wt, "status", "--short", "--ignored") == "" and git(wt, "log", "--format=%s") == "main\n"


def test_only_a_roadmap_the_check_found_no_roadmap_of_is_read(resolving):
    """A supplier enters the tree checked only when the check, run without it, printed its exact name as one no
    roadmap has: one the README names in passing (`Lemma 3.2`), one written like a roadmap of the tree in another
    case, the roadmap checked itself, and a name that is no path component never do, and are never read."""
    wt = resolving.wt
    suppliers = {"Spectral": supplier(SPECTRAL), "Lemma": unread(), "Ranks": unread(), "LATER": unread(),
                 "Unrelated": unread()}
    text = needing("Spectral §1.1", "Later §1.1") + "It uses Lemma 3.2 of the source and the later results.\n"
    check = sections.check_overlay(wt, "Ranks", text, "TauCetiRoadmap", suppliers, "Completed")
    assert check.ok and check.left_out == [] and [s.split(" ")[0] for s in check.suppliers] == ["Spectral"]
    assert sorted(resolving.calls()[-1]["texts"]) == ["Later", "Ranks", "Spectral"]
    count = len(resolving.calls())
    nothing = sections.check_overlay(wt, "Ranks", needing("Later §1.1"), "TauCetiRoadmap", suppliers, "Completed")
    assert nothing.ok and nothing.suppliers == [] and len(resolving.calls()) == count + 1      # no second run
    assert sections.missing_names(sections.SectionCheck(ran=True, findings=[
        "UNRESOLVED: TauCetiRoadmap/Ranks/README.md:7: Spectral §1.1: no roadmap has that name",
        "UNRESOLVED: TauCetiRoadmap/Ranks/README.md:8: Spectral Layer 2: no roadmap has that name",
        "UNRESOLVED: TauCetiRoadmap/Ranks/README.md:9: Later §1.9: not in the README",
        "CYCLE: Ranks §1.1 -> Ranks §1.1 (no roadmap has that name)"])) == ["Spectral"]


def test_a_tree_that_has_the_supplier_keeps_its_own_copy_and_no_odd_name_is_written(resolving):
    """A branch stacked on the pull request that adds the supplier carries the supplier's folder (here nested
    in a family): the tree's copy is the one checked, never a second; a name the tree has in another case, and a
    name that is no plain path component, are never written anywhere."""
    wt = resolving.wt
    folder = wt / "TauCetiRoadmap" / "Family" / "Spectral"
    folder.mkdir(parents=True)
    (folder / "README.md").write_text(STACKED)
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "stacked")
    head = git(wt, "rev-parse", "HEAD").strip()
    dirs = ("TauCetiRoadmap", "Completed")
    assert sections.roadmaps_at_head(wt, dirs) == {"Later", "Spectral"}
    parent = wt.parent / "copies"
    parent.mkdir()
    tree = sections.shared_clone(wt, head, parent / "copy")
    odd = {"Spectral": SPECTRAL, "SPECTRAL": "# x\n", "Later": "# x\n", "../Evil": "# x\n", "a/b": "# x\n",
           "/abs": "# x\n", ".github": "# x\n", "Name\n": "# x\n", "lower": "# x\n", "": "# x\n"}
    assert sections.add_readmes(tree, odd, dirs) == []
    assert git(tree, "status", "--short", "--ignored") == "" and git(tree, "rev-parse", "HEAD").strip() == head
    assert sorted(p.name for p in parent.iterdir()) == ["copy"] and not (wt.parent / "Evil").exists()
    check = sections.check_overlay(wt, "Ranks", needing("Spectral §1.2"), "TauCetiRoadmap",
                                   {"Spectral": supplier(SPECTRAL)}, "Completed")
    assert check.ok and check.suppliers == [] and resolving.calls()[-1]["texts"]["Spectral"] == STACKED


def test_a_head_under_review_reads_its_open_suppliers_with_the_trusted_checker(resolving):
    wt = resolving.wt
    roadmap(wt, "Ranks", needing("Spectral §1.1"))
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "Ranks")
    head = git(wt, "rev-parse", "HEAD").strip()
    options = opts(section_checker="origin/main", sections_base="origin/main")
    r = gates.run_gate(wt, "Ranks", options, base="origin/main")
    assert r.counts["section-needs"] == 1 and "Spectral §1.1: no roadmap has that name" in r.details["section-needs"][0]
    options.open_suppliers = {"Spectral": supplier(SPECTRAL)}
    r = gates.run_gate(wt, "Ranks", options, base="origin/main")
    assert r.counts["section-needs"] == 0 and r.counts["section-check"] == 0
    assert (f"section check: citations of roadmaps not on main read against the head of the open pull request that "
            f"adds each: Spectral (#12 at {'a' * 7})") in r.notes                     # what the review's agent reads
    call, base = resolving.calls()[-1], git(wt, "merge-base", "origin/main", "HEAD").strip()
    assert call["cwd"] != str(wt) and call["argv"][:2] == ["--base", base]
    assert git(wt, "rev-parse", "HEAD").strip() == head and git(wt, "status", "--short", "--ignored") == ""


def test_a_head_that_links_the_suppliers_folder_elsewhere_has_nothing_written_there(resolving, tmp_path):
    """A pull request's head chooses its paths: one that tracks `TauCetiRoadmap/Spectral` as a link to a
    directory outside the checkout has the link removed in the throwaway copy, never followed."""
    wt = resolving.wt
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "keep.txt").write_text("kept\n")
    roadmap(wt, "Ranks", needing("Spectral §1.1"))
    os.symlink(outside, wt / "TauCetiRoadmap" / "Spectral")
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "Ranks, and a link")
    check = sections.check_tree(wt, "Ranks", "TauCetiRoadmap/Ranks/README.md", "origin/main", checker="origin/main",
                                suppliers={"Spectral": supplier(SPECTRAL)}, dirs=("TauCetiRoadmap", "Completed"))
    assert check.ok and resolving.calls()[-1]["texts"]["Spectral"] == SPECTRAL
    assert sorted(p.name for p in outside.iterdir()) == ["keep.txt"]
    assert (wt / "TauCetiRoadmap" / "Spectral").is_symlink() and git(wt, "status", "--short", "--ignored") == ""


def test_links_in_a_tree_where_a_supplier_goes_are_removed_in_the_copy_never_followed(resolving, tmp_path):
    """An untracked link where the supplier's folder goes (the snapshot of a working tree carries it as a link),
    and a head whose active directory is a link: nothing is written where either points, and the worktree keeps
    its link; a check that cannot run with the supplier keeps its first result."""
    wt = resolving.wt
    outside = tmp_path / "elsewhere"
    outside.mkdir()
    (outside / "keep.txt").write_text("kept\n")
    roadmap(wt, "Ranks", needing("Spectral §1.1"))                         # untracked, as an agent leaves it
    os.symlink(outside, wt / "TauCetiRoadmap" / "Spectral")
    r = gates.run_gate(wt, "Ranks", opts(open_suppliers={"Spectral": supplier(SPECTRAL)}), base="origin/main")
    assert r.counts["section-needs"] == 0 and resolving.calls()[-1]["texts"]["Spectral"] == SPECTRAL
    assert sorted(p.name for p in outside.iterdir()) == ["keep.txt"]
    assert (wt / "TauCetiRoadmap" / "Spectral").is_symlink()
    (wt / "TauCetiRoadmap" / "Spectral").unlink()
    # a head whose active directory is a link to a copy of it kept elsewhere
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "Ranks")
    shutil.copytree(wt / "TauCetiRoadmap", outside / "TauCetiRoadmap")
    git(wt, "rm", "-r", "-q", "--", "TauCetiRoadmap")
    os.symlink(outside / "TauCetiRoadmap", wt / "TauCetiRoadmap")
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "the active directory is a link")
    before = sorted(str(p.relative_to(outside)) for p in outside.rglob("*"))
    check = sections.check_tree(wt, "Ranks", "TauCetiRoadmap/Ranks/README.md", "origin/main", checker="origin/main",
                                suppliers={"Spectral": supplier(SPECTRAL)}, dirs=("TauCetiRoadmap", "Completed"))
    assert sorted(str(p.relative_to(outside)) for p in outside.rglob("*")) == before
    assert not check.failure and check.suppliers == [] and len(check.left_out) == 1
    assert check.findings == ["UNRESOLVED: TauCetiRoadmap/Ranks/README.md:7: Spectral §1.1: no roadmap has that name"]


def test_the_worktree_check_reads_what_the_agent_has_not_committed(resolving):
    """The port's agent runs the gate before it commits: the check runs in place as before, and when it names a
    supplier, again in a throwaway copy of the working tree as it is (the new folder untracked, a change not
    staged); the worktree, its index and its branch stay as they were."""
    wt = resolving.wt
    roadmap(wt, "Ranks", needing("Spectral §1.1"))                         # untracked
    (wt / "TauCetiRoadmap" / "Later" / "README.md").write_text(CLEAN_README + "\nA change not staged.\n")

    def state():
        return git(wt, "rev-parse", "HEAD"), git(wt, "status", "--short", "--ignored"), git(wt, "ls-files", "-s")
    before, suppliers = state(), {"Spectral": supplier(SPECTRAL)}
    r = gates.run_gate(wt, "Ranks", opts(open_suppliers=suppliers), base="origin/main")
    assert r.counts["section-needs"] == 0 and r.counts["dirty"] == 2
    first, second = resolving.calls()[-2:]
    assert first["cwd"] == str(wt) and second["cwd"] != str(wt)
    assert second["texts"]["Later"].endswith("A change not staged.\n") and second["texts"]["Spectral"] == SPECTRAL
    assert state() == before
    roadmap(wt, "Ranks", needing("Later §1.1"))                            # nothing to read: in place only
    count = len(resolving.calls())
    assert gates.run_gate(wt, "Ranks", opts(open_suppliers=suppliers), base="origin/main").counts["section-needs"] == 0
    assert len(resolving.calls()) == count + 1 and resolving.calls()[-1]["cwd"] == str(wt)


REASONS = {sections.TOO_LARGE, sections.TOO_MANY, sections.UNREADABLE, sections.OTHER_CASE, sections.STOPPED,
           sections.SLOW, sections.NO_RUN}


def reasons(check: sections.SectionCheck) -> dict[str, str]:
    """Roadmap -> why it was left out, read back from the check's notes."""
    return {line.split(" ", 1)[0]: line.rsplit("): ", 1)[1] for line in check.left_out}


def test_a_supplier_the_checker_stops_on_is_left_out_and_the_check_stands(resolving):
    """A supplier's README the script stops on (its error names the README) is left out, the check runs again
    with the others, and only its citations stay unresolved; with it alone, the first run stands. Two runs
    besides the first at most."""
    wt = resolving.wt
    bad = supplier("# Roadmap: bad\n\nSTOP HERE\n\n### 1.1 Prices\n", pr=21)
    suppliers = {"Spectral": supplier(SPECTRAL), "Broken": bad}
    count = len(resolving.calls())
    check = sections.check_overlay(wt, "Ranks", needing("Spectral §1.1", "Broken §1.1"), "TauCetiRoadmap",
                                   suppliers, "Completed")
    assert check.ran and not check.failure and len(resolving.calls()) == count + 3
    assert check.findings == ["UNRESOLVED: TauCetiRoadmap/Ranks/README.md:7: Broken §1.1: no roadmap has that name"]
    assert check.suppliers == [f"Spectral (#12 at {'a' * 7})"]
    assert check.left_out == [f"Broken (#21 at {'a' * 7}): the checker stopped on its README"]
    count = len(resolving.calls())
    alone = sections.check_overlay(wt, "Ranks", needing("Broken §1.1"), "TauCetiRoadmap", {"Broken": bad}, "Completed")
    assert alone.findings == ["UNRESOLVED: TauCetiRoadmap/Ranks/README.md:7: Broken §1.1: no roadmap has that name"]
    assert not alone.failure and alone.suppliers == [] and reasons(alone) == {"Broken": sections.STOPPED}
    assert len(resolving.calls()) == count + 2
    # In a gate the left-out supplier is a note, and the check no failure.
    roadmap(wt, "Ranks", needing("Spectral §1.1", "Broken §1.1"))
    r = gates.run_gate(wt, "Ranks", opts(open_suppliers=suppliers), base="origin/main")
    assert r.counts["section-check"] == 0 and r.counts["section-needs"] == 1
    assert ("section check: roadmaps of open pull requests left out, their citations unresolved: "
            f"Broken (#21 at {'a' * 7}): the checker stopped on its README") in r.notes


def test_a_failure_that_names_no_readme_costs_three_runs_at_most(resolving, monkeypatch):
    """A failure that names no README (a timeout) is put down to the half of the suppliers with which a check
    does not complete either; the other half is read. Besides the first run: one with all of them and one
    with each half, whatever their number; when neither half completes, none is read."""
    monkeypatch.setattr(sections, "TIMEOUT", 2)
    heavy = supplier("# Roadmap: heavy\n\nSLOW HERE\n", pr=22)
    suppliers = {"Spectral": supplier(SPECTRAL), "Heavy": heavy}
    count = len(resolving.calls())
    check = sections.check_overlay(resolving.wt, "Ranks", needing("Spectral §1.1", "Heavy §1.1"), "TauCetiRoadmap",
                                   suppliers, "Completed")
    assert not check.failure and check.suppliers == [f"Spectral (#12 at {'a' * 7})"]
    assert check.findings == ["UNRESOLVED: TauCetiRoadmap/Ranks/README.md:7: Heavy §1.1: no roadmap has that name"]
    assert reasons(check) == {"Heavy": sections.SLOW} and len(resolving.calls()) == count + 4
    # Six suppliers, two of them slow, one in each half: four runs in all, and none read.
    names = [f"Spectral{c}" for c in "ABCDEF"]
    many = {n: supplier(SPECTRAL) for n in names} | {"SpectralA": heavy, "SpectralF": heavy}
    count = len(resolving.calls())
    check = sections.check_overlay(resolving.wt, "Ranks", needing(*(f"{n} §1.1" for n in names)), "TauCetiRoadmap",
                                   many, "Completed")
    assert not check.failure and check.suppliers == [] and len(check.findings) == 6
    assert reasons(check) == dict.fromkeys(names, sections.SLOW) and len(resolving.calls()) == count + 4


def test_the_bound_on_suppliers_names_each_one_left_out(resolving, monkeypatch):
    assert sections.MAX_SUPPLIERS == 32 and sections.MAX_SUPPLIER_BYTES == 4_000_000
    monkeypatch.setattr(sections, "MAX_SUPPLIERS", 2)
    names = ["SpectralA", "SpectralB", "SpectralC", "SpectralD"]
    check = sections.check_overlay(resolving.wt, "Ranks", needing(*(f"{n} §1.1" for n in names)), "TauCetiRoadmap",
                                   {n: supplier(SPECTRAL) for n in names}, "Completed")
    assert [s.split(" ")[0] for s in check.suppliers] == ["SpectralA", "SpectralB"]
    assert reasons(check) == {"SpectralC": sections.TOO_MANY, "SpectralD": sections.TOO_MANY}
    [note] = [line for line in sections.report_lines(check) if "left out" in line]
    assert "SpectralC (#12" in note and "SpectralD (#12" in note


def test_a_supplier_too_large_or_unreadable_is_left_out_unread(resolving):
    def failing():
        raise OSError("the mirror is gone")
    suppliers = {"Huge": unread(sections.MAX_SUPPLIER_BYTES + 1), "Spectral": supplier(SPECTRAL),
                 "Lost": sections.Supplier(14, "c" * 40, "blob-lost", 10, failing)}
    readme = needing("Huge §1.1", "Lost §1.1", "Spectral §1.1")
    check = sections.check_overlay(resolving.wt, "Ranks", readme, "TauCetiRoadmap", suppliers, "Completed")
    assert not check.failure and [s.split(" ")[0] for s in check.suppliers] == ["Spectral"]
    assert [line.split(": no roadmap")[0].rsplit(": ", 1)[1] for line in check.findings] == ["Huge §1.1", "Lost §1.1"]
    assert reasons(check) == {"Huge": sections.TOO_LARGE, "Lost": sections.UNREADABLE}


def test_the_notes_carry_no_output_of_the_script_no_path_and_one_line_each(resolving, tmp_path):
    """The notes are published (the review's gate document, an agent's report): a script error that prints this
    host's paths over two lines, a read error naming a path, and a head that is no commit id reach them only as
    the fixed words and the label."""
    wt = resolving.wt
    host = str(tmp_path)

    def failing():
        raise OSError(f"{host}/state/open-roadmaps/mirror.git: no such blob\nsecond line")
    suppliers = {"Loud": supplier("# Roadmap: loud\n\nSTOP LOUDLY\n", pr=23),
                 "Lost": sections.Supplier(14, f"{host}\nx", "blob-lost", 10, failing),
                 "Spectral": supplier(SPECTRAL)}
    roadmap(wt, "Ranks", needing("Loud §1.1", "Lost §1.1", "Spectral §1.1"))
    r = gates.run_gate(wt, "Ranks", opts(open_suppliers=suppliers), base="origin/main")
    check = sections.check_overlay(wt, "Ranks", needing("Loud §1.1", "Lost §1.1", "Spectral §1.1"), "TauCetiRoadmap",
                                   suppliers, "Completed")
    assert reasons(check) == {"Loud": sections.STOPPED, "Lost": sections.UNREADABLE}
    assert "Lost (#14): its README could not be read" in check.left_out            # (the head is no commit id)
    published = [*r.notes, *sections.report_lines(check), *check.left_out, *check.suppliers]
    assert published and all("\n" not in line and host not in line and "Traceback" not in line for line in published)
    assert set(reasons(check).values()) <= REASONS


def test_the_package_gate_takes_the_open_suppliers_and_checks_again_when_one_moves(resolving, tmp_path, monkeypatch):
    monkeypatch.setenv("TAUCETI_PROJECT_STATE", str(tmp_path / "state"))
    context, ws, pkg = package_workspace(tmp_path, resolving.wt, needing("Spectral §1.1"))
    suppliers = {"Spectral": supplier(SPECTRAL), "Unrelated": unread()}
    monkeypatch.setattr(lane_package, "open_cycle_inputs", lambda *_: {"open_suppliers": suppliers})
    problems, result = lane_package.package_gate(context, ws, "Toy", pkg)
    assert result.counts["section-needs"] == 0 and not any(p.startswith("section-needs") for p in problems)
    assert len(resolving.calls()) == 2                                # as before, then with the supplier
    lane_package.package_gate(context, ws, "Toy", pkg)
    assert len(resolving.calls()) == 2                                # the same texts: the same check
    suppliers["Spectral"] = supplier(STACKED)                         # its head moved, and lost §1.1
    problems, result = lane_package.package_gate(context, ws, "Toy", pkg)
    assert result.counts["section-needs"] == 1 and len(resolving.calls()) == 4
    assert "Spectral §1.1: not in the README" in result.details["section-needs"][0]


def test_open_suppliers_come_with_the_dependency_check():
    cfg = example_config()
    given = {"Spectral": supplier(SPECTRAL)}
    assert GateOptions.from_config(cfg, open_suppliers=given).open_suppliers == given
    assert GateOptions.from_config(cfg).completed_dir == cfg.roadmap.completed_dir
    cfg.gates.require_depcheck = False                 # no cycle through open pull requests is looked for
    assert GateOptions.from_config(cfg, open_suppliers=given).open_suppliers == {}


def test_the_agents_command_reads_the_open_suppliers_of_the_hosts_index(resolving, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TAUCETI_PROJECT_STATE", str(tmp_path / "state"))
    elsewhere = tmp_path / "README.md"                                 # a board package's README
    elsewhere.write_text(needing("Spectral §1.1"))
    args = ["--conf", EXAMPLE, "gate", "--sections", str(elsewhere), "--name", "Ranks", "--content", str(resolving.wt)]
    assert cli.main(args) == 1 and "no roadmap has that name" in capsys.readouterr().out      # no index on the host
    asked = []
    monkeypatch.setattr(cli.openroadmaps, "load", lambda state: {"prs": [{"pr": 5}]})
    monkeypatch.setattr(cli.overlaps, "added_suppliers",
                        lambda state, index, skip=0, ours=None: asked.append(skip) or {"Spectral": supplier(SPECTRAL)})
    assert cli.main([*args, "--pr", "7"]) == 0 and asked == [7]               # its own pull request is no supplier
    out = capsys.readouterr().out.splitlines()
    assert out[-2] == ("sections: citations of roadmaps not on main read against the head of the open pull request "
                       f"that adds each: Spectral (#12 at {'a' * 7})") and out[-1].startswith("sections: 0 finding(s)")
    # the dependency check alone reads no supplier
    order = tmp_path / "order.txt"
    order.write_text("Later\nRanks\n")
    cli.main(["--conf", EXAMPLE, "gate", "--depcheck", str(elsewhere), "--name", "Ranks", "--order", str(order)])
    assert asked == [7]


# --- the content repository's own checker, when this host has a copy of its scripts ---------------------

SCRIPTS = os.environ.get("TAUCETI_ROADMAP_SCRIPTS", "")
PDE = "# Roadmap: PDE\n\n## Layer 1: basics\n\n### 1.1 Heat\n\n*Needs:* Mathlib.\n"
FIELD = "# Roadmap: class field theory\n\n## Layer 1: local\n\n### 1.1 Local\n\n*Needs:* Mathlib.\n"
OPEN = "# Roadmap: spectral zz\n\n## Layer 1: prices\n\n### 1.1 Prices\n\n*Needs:* PDE §1.1.\n"
# A section id the real script cannot make a slug of: it stops on the README that defines it.
NO_SLUG = ("# Roadmap: spectral zz\n\n## Layer 1: prices\n\n### 1.1 Prices\n\n*Needs:* §1.lock.\n\n"
           "### 1.lock Thing\n\n*Needs:* PDE §1.1.\n")


@pytest.fixture
def real(tmp_path):
    """A content repository whose main holds the roadmaps PDE and ClassFieldTheory and a copy of the content
    repository's scripts from `TAUCETI_ROADMAP_SCRIPTS` (its `.github/scripts` directory), and a clone of it."""
    if not SCRIPTS or not (Path(SCRIPTS) / "check_sections.py").is_file():
        pytest.skip("TAUCETI_ROADMAP_SCRIPTS does not name the content repository's .github/scripts")
    origin, seed, wt = tmp_path / "origin.git", tmp_path / "seed", tmp_path / "wt"
    subprocess.run(["git", "init", "-q", "--bare", "--initial-branch=main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
    shutil.copytree(SCRIPTS, seed / sections.SCRIPTS, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    for name, text in (("PDE", PDE), ("ClassFieldTheory", FIELD)):
        (seed / "TauCetiRoadmap" / name).mkdir(parents=True)
        (seed / "TauCetiRoadmap" / name / "README.md").write_text(text)
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "main")
    git(seed, "push", "-q", str(origin), "HEAD:refs/heads/main")
    subprocess.run(["git", "clone", "-q", str(origin), str(wt)], check=True, capture_output=True)
    return wt


def real_check(wt, text: str, suppliers: dict, review: bool = False) -> sections.SectionCheck:
    """`text` as the README of the new roadmap RankTestsZz, checked over the clone `wt` as a package is, or, with
    `review`, committed on a branch and checked as a head under review (with main's scripts)."""
    if not review:
        return sections.check_overlay(wt, "RankTestsZz", text, "TauCetiRoadmap", suppliers, "Completed")
    (wt / "TauCetiRoadmap" / "RankTestsZz").mkdir(parents=True, exist_ok=True)
    (wt / "TauCetiRoadmap" / "RankTestsZz" / "README.md").write_text(text)
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "RankTestsZz")
    return sections.check_tree(wt, "RankTestsZz", "TauCetiRoadmap/RankTestsZz/README.md", "origin/main",
                               checker="origin/main", suppliers=suppliers, dirs=("TauCetiRoadmap", "Completed"))


@pytest.mark.parametrize("review", [False, True])
def test_the_real_checker_reads_a_cited_supplier_and_nothing_else(real, review):
    rm = "TauCetiRoadmap/RankTestsZz/README.md:7"
    suppliers = {"SpectralZz": supplier(OPEN), "Lemma": supplier("# Lemma\n\n### 3.2 Anything\n"),
                 "Classfieldtheory": supplier("# Field\n\n### 99.9 Anything\n")}
    # A supplier cited resolves; a section it lacks and a name nobody has stay unresolved.
    assert real_check(real, needing("PDE §1.1", "SpectralZz §1.1"), suppliers, review).ok
    check = real_check(real, needing("SpectralZz §1.9", "MissingRoadmapXyz §1.1"), suppliers, review)
    assert check.findings == [f"UNRESOLVED: {rm}: MissingRoadmapXyz §1.1: no roadmap has that name",
                              f"UNRESOLVED: {rm}: SpectralZz §1.9: not in the README"]
    # A source's lemma named on a needs line is no citation, whatever folder an open pull request adds.
    check = real_check(real, needing("PDE §1.1", "Lemma 3.2 of the source"), suppliers, review)
    assert check.ok and check.suppliers == []
    # A real defect stays, whatever a folder of a similar name an open pull request adds.
    check = real_check(real, needing("Class field theory §99.9"), suppliers, review)
    assert check.findings == [f"UNRESOLVED: {rm}: ClassFieldTheory §99.9: not in the README"]
    assert check.suppliers == []


@pytest.mark.parametrize("review", [False, True])
def test_the_real_checker_finds_a_cycle_through_a_supplier(real, review):
    back = "# Roadmap: spectral zz\n\n## Layer 1: prices\n\n### 1.1 Prices\n\n*Needs:* RankTestsZz §1.1.\n"
    check = real_check(real, needing("SpectralZz §1.1"), {"SpectralZz": supplier(back)}, review)
    assert [line.split(" (")[0] for line in check.findings] == [
        "CYCLE: SpectralZz.1.1 -> RankTestsZz.1.1 -> SpectralZz.1.1"]
    assert not check.failure and len(check.suppliers) == 1


@pytest.mark.parametrize("review", [False, True])
def test_the_real_checker_stopping_on_a_supplier_leaves_it_out(real, review):
    check = real_check(real, needing("PDE §1.1", "SpectralZz §1.1"), {"SpectralZz": supplier(NO_SLUG)}, review)
    assert check.ran and not check.failure
    assert check.findings == [("UNRESOLVED: TauCetiRoadmap/RankTestsZz/README.md:7: SpectralZz §1.1: no roadmap has "
                               "that name")]
    assert check.left_out == [f"SpectralZz (#12 at {'a' * 7}): {sections.STOPPED}"]        # (no output of the script)


# --- a name two roadmaps answer to --------------------------------------------------------------------

# The real script takes a roadmap by id, by directory name or by path, and refuses a bare name that two
# roadmaps answer to (an archived roadmap keeps its directory name under another id). This one refuses
# every bare name the spec lists as `twins`, in the real one's words, and accepts a path.
TWIN_SCRIPT = textwrap.dedent("""\
    import json, os, sys
    spec = json.load(open(os.environ["FAKE_SECTIONS"]))
    with open(spec["log"], "a") as log:
        log.write(json.dumps({"argv": sys.argv[1:], "cwd": os.getcwd()}) + "\\n")
    ref = sys.argv[sys.argv.index("--roadmap") + 1]
    if spec.get("usage"):
        sys.stderr.write("usage: check_sections.py [--base REV]\\ncheck_sections.py: error: " + spec["usage"] + "\\n")
        sys.exit(2)
    if "/" not in ref and ref in spec.get("twins", []):
        sys.stderr.write("usage: check_sections.py [--base REV]\\ncheck_sections.py: error: " + repr(ref)
                         + " is ambiguous: it names TauCetiRoadmap/" + ref + " (id " + ref + ") and Completed/" + ref
                         + " (id " + ref + "Archived); write the id or the path of the one meant\\n")
        sys.exit(spec.get("refusal", 2))
    for line in spec.get("lines", []):
        print(line)
    sys.exit(spec.get("code", 0))
    """)


def twin_tree(tmp_path):
    root = tmp_path / "tree"
    (root / sections.SCRIPT).parent.mkdir(parents=True)
    (root / sections.SCRIPT).write_text(TWIN_SCRIPT)
    return root


def roadmap_args(fake):
    return [call["argv"][call["argv"].index("--roadmap") + 1] for call in fake.calls()]


def test_a_name_two_roadmaps_answer_to_is_checked_again_by_its_path(tmp_path, fake):
    root = twin_tree(tmp_path)
    fake(twins=["Twin"])
    check = sections.run(root, "Twin", base="abc123", path="TauCetiRoadmap/Twin")
    assert check.ran and check.ok and not check.failure and check.base == "abc123"
    assert roadmap_args(fake) == ["Twin", "TauCetiRoadmap/Twin"]
    assert all(call["argv"][:2] == ["--base", "abc123"] for call in fake.calls())     # the same check, both times


def test_the_findings_of_the_run_by_path_are_the_checks_findings(tmp_path, fake):
    root = twin_tree(tmp_path)
    fake(twins=["Twin"], lines=["CYCLE: Twin §1.1 -> §1.1"], code=1)
    check = sections.run(root, "Twin", path="TauCetiRoadmap/Twin")
    assert check.findings == ["CYCLE: Twin §1.1 -> §1.1"] and not check.failure and not check.ok


def test_a_name_one_roadmap_answers_to_is_run_once(tmp_path, fake):
    root = twin_tree(tmp_path)
    fake(twins=["Twin"])
    assert sections.run(root, "Toy", path="TauCetiRoadmap/Toy").ok and roadmap_args(fake) == ["Toy"]


def test_without_a_path_an_ambiguous_name_stays_a_failure_of_the_check(tmp_path, fake):
    root = twin_tree(tmp_path)
    fake(twins=["Twin"])
    check = sections.run(root, "Twin")
    assert check.failure.startswith(f"{sections.SCRIPT} exited 2") and "is ambiguous" in check.failure
    assert roadmap_args(fake) == ["Twin"]


def test_another_refusal_of_the_arguments_is_not_run_again(tmp_path, fake):
    root = twin_tree(tmp_path)
    fake(usage="unrecognized arguments: --frobnicate")
    check = sections.run(root, "Twin", path="TauCetiRoadmap/Twin")
    assert check.failure.startswith(f"{sections.SCRIPT} exited 2") and roadmap_args(fake) == ["Twin"]


def test_a_path_the_script_also_refuses_is_a_failure_after_two_runs(tmp_path, fake):
    root = twin_tree(tmp_path)
    (root / sections.SCRIPT).write_text(TWIN_SCRIPT.replace('"/" not in ref and ', ""))
    fake(twins=["Twin", "TauCetiRoadmap/Twin"])
    check = sections.run(root, "Twin", path="TauCetiRoadmap/Twin")
    assert check.failure.startswith(f"{sections.SCRIPT} exited 2") and len(fake.calls()) == 2


@pytest.mark.parametrize("readme,folder", [
    ("TauCetiRoadmap/Toy/README.md", "TauCetiRoadmap/Toy"),
    ("TauCetiRoadmap/Family/Toy/README.md", "TauCetiRoadmap/Family/Toy"),
    ("./TauCetiRoadmap/Toy/README.md", "TauCetiRoadmap/Toy"),
    ("README.md", ""),
])
def test_the_directory_of_a_readme_is_the_path_the_script_takes(readme, folder):
    assert sections.directory(readme) == folder


def test_the_gates_check_of_a_tree_names_an_ambiguous_roadmap_by_its_path(tmp_path, fake):
    wt = content(tmp_path, text=TWIN_SCRIPT)
    fake(twins=["Toy"])
    check = sections.check_tree(wt, "Toy", "TauCetiRoadmap/Toy/README.md", "origin/main")
    assert check.ran and check.ok and check.new
    assert roadmap_args(fake) == ["Toy", "TauCetiRoadmap/Toy"]


def test_a_head_under_review_with_an_ambiguous_name_is_checked_by_its_path(tmp_path, fake):
    wt = content(tmp_path, text=TWIN_SCRIPT)
    fake(twins=["Toy"])
    check = sections.check_tree(wt, "Toy", "TauCetiRoadmap/Toy/README.md", "origin/main", checker="origin/main")
    assert check.ran and check.ok, check.failure
    assert roadmap_args(fake) == ["Toy", "TauCetiRoadmap/Toy"]


def test_an_overlay_of_an_ambiguous_roadmap_is_checked_by_its_path(tmp_path, fake):
    wt = content(tmp_path, text=TWIN_SCRIPT)
    git(wt, "checkout", "-q", "origin/main")
    fake(twins=["Later"])
    check = sections.check_overlay(wt, "Later", CLEAN_README + "\nMore.\n", "TauCetiRoadmap")
    assert check.ran and check.ok and not check.new, check.failure
    assert roadmap_args(fake) == ["Later", "TauCetiRoadmap/Later"]


def test_the_words_of_ambiguity_under_another_exit_status_are_not_run_again(tmp_path, fake):
    root = twin_tree(tmp_path)
    fake(twins=["Twin"], refusal=1)
    check = sections.run(root, "Twin", path="TauCetiRoadmap/Twin")
    assert roadmap_args(fake) == ["Twin"] and not check.ok


def test_a_roadmap_already_named_by_its_path_is_run_once(tmp_path, fake):
    root = twin_tree(tmp_path)
    (root / sections.SCRIPT).write_text(TWIN_SCRIPT.replace('"/" not in ref and ', ""))
    fake(twins=["TauCetiRoadmap/Twin"])
    check = sections.run(root, "TauCetiRoadmap/Twin", path="TauCetiRoadmap/Twin")
    assert check.failure.startswith(f"{sections.SCRIPT} exited 2") and len(fake.calls()) == 1


def test_an_overlay_of_a_nested_ambiguous_roadmap_is_checked_by_its_nested_path(tmp_path, fake):
    wt = content(tmp_path, text=TWIN_SCRIPT)
    git(wt, "checkout", "-q", "origin/main")
    folder = wt / "TauCetiRoadmap" / "Family" / "Nested"
    folder.mkdir(parents=True)
    (folder / "README.md").write_text(CLEAN_README)
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "a nested roadmap")
    fake(twins=["Nested"])
    check = sections.check_overlay(wt, "Nested", CLEAN_README + "\nMore.\n", "TauCetiRoadmap")
    assert check.ran and check.ok and not check.new, check.failure
    assert roadmap_args(fake) == ["Nested", "TauCetiRoadmap/Family/Nested"]
