"""The content repository's section check (`.github/scripts/check_sections.py`) as the gates and the
briefs run it: a fake script committed to a local content repository prints what each test asks for."""

import json
import os
import subprocess
import textwrap
import time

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


def content(tmp_path, script=True, sibling=False):
    """A clone of a content repository whose main holds the roadmap Later (and, with `script`, the
    section check, importing a module of its own directory with `sibling`, as the real one does); the
    clone adds the roadmap Toy on a branch."""
    origin, seed, wt = tmp_path / "origin.git", tmp_path / "seed", tmp_path / "wt"
    subprocess.run(["git", "init", "-q", "--bare", "--initial-branch=main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
    roadmap(seed, "Later")
    if script:
        (seed / sections.SCRIPT).parent.mkdir(parents=True)
        (seed / sections.SCRIPT).write_text(("import fake_sections_lib\n" if sibling else "") + FAKE_SCRIPT)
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
