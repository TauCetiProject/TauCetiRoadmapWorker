"""A gate round of a pull request that adds or edits several roadmap folders. What the pull request held in
its other roadmap folders (those the intake reviews) when the round began is not the round's doing and no
change outside its folder, as the review lane's repair takes it, except under "add", where another roadmap's
folder is held to the additive rule; what the round itself changes there is refused; the gate command the
round's agent is given reads both the same way (`--round-head`). Every roadmap name here is invented."""

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from tauceti_roadmap_worker import cli, gates
from tauceti_roadmap_worker.board import new_job
from tauceti_roadmap_worker.lanes import base as base_lane
from tauceti_roadmap_worker.lanes import gate as gate_lane

from .fakes import FakeBoard, example_config
from .test_checkout import needs_git
from .test_cli import EXAMPLE
from .test_gate_scanners import CLEAN_LEAN, CLEAN_README

ACTIVE = "TauCetiRoadmap"
OWN, OLD = f"{ACTIVE}/Sundials", f"{ACTIVE}/Clocks"


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@example.org",
                           "-c", "commit.gpgsign=false", *args], check=True, capture_output=True, text=True).stdout


def commit(root: Path, files: dict, message: str) -> str:
    for rel, text in files.items():
        if text is None:
            git(root, "rm", "-q", rel)
            continue
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message)
    return git(root, "rev-parse", "HEAD").strip()


def lane_ctx(cfg, tmp_path):
    return SimpleNamespace(cfg=cfg, agent="claude", model="m", worker_id="w", operator="op", state=tmp_path / "state",
                           wdir=tmp_path / "wdir", dry_run=False, gh=None, board=FakeBoard(), conf="",
                           cli=lambda *a: "tauceti-roadmap " + " ".join(a))


def workspace(root: Path, **extra) -> base_lane.Workspace:
    return base_lane.Workspace(job_dir=root / "job", scratch=root / "scratch", board=root / "board",
                               content=root / "content", workdir=root, report=root / "report.md", branch="b",
                               extra=dict(extra))


# What the pull request of `pull` changes beside the Sundials and Clocks roadmaps: none of it is a roadmap folder
# the intake reviews (a completed roadmap, a roadmap it deletes, one whose metadata alone changes, a folder not
# named like a roadmap, a note).
ELSEWHERE = ["Completed/Hourglasses/README.md", f"{ACTIVE}/Gone/README.md", f"{ACTIVE}/Meta/metadata.toml",
             f"{ACTIVE}/not a roadmap/README.md", "docs/note.md"]


@pytest.fixture
def pull(tmp_path):
    """A repository whose `main` holds four roadmaps and a note, and a branch (checked out) that adds the
    Sundials roadmap, revises Clocks and changes each path of `ELSEWHERE`: (the root, the branch's head)."""
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    commit(root, {f"{OLD}/README.md": "# Clocks\n\n### 1.1 Hands\n", f"{OLD}/Suggested.lean": "-- none\n",
                  "Completed/Hourglasses/README.md": "# Hourglasses\n", f"{ACTIVE}/Gone/README.md": "# Gone\n",
                  f"{ACTIVE}/Meta/README.md": "# Meta\n", f"{ACTIVE}/Meta/metadata.toml": 'topic = "a"\n',
                  "docs/note.md": "a\n"}, "main")
    git(root, "checkout", "-q", "-b", "pull")
    head = commit(root, {f"{OWN}/README.md": "# Sundials\n", f"{OWN}/Suggested.lean": "-- none\n",
                         f"{OWN}/metadata.toml": 'topic = "t"\n', f"{OLD}/README.md": "# Clocks\n\n### 1.1 Two hands\n",
                         "Completed/Hourglasses/README.md": "# Hourglasses\n\nMore.\n", f"{ACTIVE}/Gone/README.md": None,
                         f"{ACTIVE}/Meta/metadata.toml": 'topic = "b"\n',
                         f"{ACTIVE}/not a roadmap/README.md": "# No\n", "docs/note.md": "b\n"}, "the pull request")
    return root, head


@needs_git
def test_the_other_folders_are_those_the_intake_reviews_at_the_commit_the_round_took(pull, tmp_path):
    root, head = pull
    cfg = example_config()
    assert gate_lane.other_roadmap_folders(cfg, root, head, OWN, "main") == [OLD]
    assert gate_lane.other_roadmap_folders(cfg, root, head, OLD, "main") == [OWN]
    # a folder the round itself starts on is none of them: the commit it took decides
    commit(root, {f"{ACTIVE}/Sandglasses/README.md": "# Sandglasses\n"}, "the round's own")
    assert gate_lane.other_roadmap_folders(cfg, root, head, OWN, "main") == [OLD]
    assert gate_lane.other_roadmap_folders(cfg, root, "HEAD", OWN, "main") == [OLD, f"{ACTIVE}/Sandglasses"]
    # git that cannot say gives None, and the patterns are then none, as without the commit
    assert gate_lane.other_roadmap_folders(cfg, root, head, OWN, "no-such-branch") is None
    assert gate_lane.other_roadmap_folders(cfg, tmp_path / "absent", head, OWN, "main") is None
    assert gate_lane.carried_patterns(cfg, root, head, OWN, "main") == [rf"^{OLD}/"]
    for commit_, base in ((head, "no-such-branch"), ("", "main"), ("0" * 40, "main")):
        assert gate_lane.carried_patterns(cfg, root, commit_, OWN, base) == []


@needs_git
def test_the_folders_are_read_from_the_merge_base_as_the_intake_reads_them(tmp_path):
    root = tmp_path / "repo"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    cfg = example_config()
    cfg.roadmap.completed_dir = f"{ACTIVE}/Archive"
    optics, done = f"{ACTIVE}/Optics", f"{ACTIVE}/Archive/Hourglasses"
    commit(root, {f"{OLD}/README.md": "# Clocks\n", f"{OLD}/Suggested.lean": "-- none\n",
                  f"{ACTIVE}/Lamps/README.md": "# Lamps\n", f"{optics}/README.md": "# Optics\n",
                  f"{optics}/Lenses/README.md": "# Lenses\n", f"{done}/README.md": "# Hourglasses\n"}, "main")
    git(root, "checkout", "-q", "-b", "pull")
    head = commit(root, {f"{OWN}/README.md": "# Sundials\n", f"{OLD}/Suggested.lean": "-- one\n",
                         f"{optics}/README.md": "# Optics\n\nMore.\n", f"{done}/README.md": "# Hourglasses\n\nMore.\n"},
                  "the pull request")
    git(root, "checkout", "-q", "main")
    commit(root, {f"{ACTIVE}/Lamps/README.md": "# Lamps\n\nMore.\n"}, "main moves on")
    git(root, "checkout", "-q", "pull")
    # Clocks changes in its Lean file alone (its README is the merge base's); what main changed since the branch
    # left it, a completed roadmap and the index of a family are none of the pull request's roadmap folders
    assert gate_lane.other_roadmap_folders(cfg, root, head, OWN, "main") == [OLD]
    # a roadmap with roadmaps below it that the configuration names as one in its own right is
    cfg.prreview.parent_roadmaps = ["Optics"]
    assert gate_lane.other_roadmap_folders(cfg, root, head, OWN, "main") == [OLD, optics]
    # a pull request stacked on another is read against the branch below it: a roadmap that branch adds is one of
    # its folders where it changes that roadmap's Lean file
    git(root, "checkout", "-q", "-b", "stacked")
    top = commit(root, {f"{ACTIVE}/Gnomons/README.md": "# Gnomons\n", f"{OWN}/Suggested.lean": "-- one\n"}, "stacked")
    assert gate_lane.other_roadmap_folders(cfg, root, top, f"{ACTIVE}/Gnomons", "pull") == [OWN]


def test_another_folder_is_allowed_whole_and_a_family_in_its_index_files_alone():
    family, member, other = f"{ACTIVE}/Timekeeping", f"{ACTIVE}/Timekeeping/Sundials", f"{ACTIVE}/Optics/Lenses"
    patterns = gate_lane.other_folder_patterns(member, [OLD, other], ACTIVE)
    assert patterns == [rf"^{OLD}/", rf"^{other}/", rf"^{family}/[^/]+$", rf"^{ACTIVE}/Optics/[^/]+$"]
    changed = [f"{OLD}/README.md", f"{OLD}/Suggested.lean", f"{other}/README.md", f"{family}/README.md",
               f"{family}/STATUS.md", f"{ACTIVE}/Optics/PROGRESS.md", f"{family}/Hourglasses/README.md",
               f"{member}/README.md", f"{ACTIVE}/ClocksAndWatches/README.md", f"{ACTIVE}/README.md", "docs/note.md"]
    # (the member's own paths are inside the folder; the family's other member, a folder of a like name, a file of
    # the roadmap directory itself and the note stay outside)
    outside = [f"{family}/Hourglasses/README.md", f"{ACTIVE}/ClocksAndWatches/README.md", f"{ACTIVE}/README.md",
               "docs/note.md"]
    assert gates.outside_folder(changed, member, patterns) == outside
    assert gates.outside_folder(changed, member, []) == [p for p in changed if p != f"{member}/README.md"]
    # a roadmap that the round's own folder lies in is allowed in its own files alone; nothing is listed twice
    assert gate_lane.other_folder_patterns(member, [family], ACTIVE) == [rf"^{family}/[^/]+$"]
    assert gate_lane.other_folder_patterns(OWN, [], ACTIVE) == []
    # the families are the folders between the roadmap directory and the roadmap, whatever that directory's depth
    assert gate_lane.other_folder_patterns("a/b/Sundials", [], "a/b") == []
    assert gate_lane.other_folder_patterns("a/b/Timekeeping/Sundials", [], "a/b") == [r"^a/b/Timekeeping/[^/]+$"]
    assert gate_lane.other_folder_patterns("elsewhere/Timekeeping/Sundials", [], ACTIVE) == []


@needs_git
def test_the_push_gate_takes_the_other_roadmap_and_nothing_else_the_pull_request_changes(pull):
    root, head = pull
    cfg = example_config()

    def outside(patterns: list[str]) -> list[str]:
        opts = gates.GateOptions.from_config(cfg)
        opts.outside_folder_allow.extend(patterns)
        return sorted(gates.run_gate(root, "Sundials", opts, base="main").details.get("outside-folder", []))

    assert outside([]) == sorted([*ELSEWHERE, f"{OLD}/README.md"])
    assert outside(gate_lane.carried_patterns(cfg, root, head, OWN, "main")) == sorted(ELSEWHERE)


@needs_git
def test_what_the_round_itself_changes_in_another_folder_is_refused(pull):
    root, head = pull
    carried = gate_lane.other_folder_patterns(OWN, [OLD], ACTIVE)
    assert gate_lane.round_strays(root, head, OWN, carried) == []                 # nothing changed yet
    commit(root, {f"{OWN}/README.md": "# Sundials\n\n### 1.1 Gnomon\n", "docs/note.md": "c\n"}, "its own folder")
    assert gate_lane.round_strays(root, head, OWN, carried) == []                 # (the note is the push gate's)
    # the other folder put back as main has it is the round's change all the same
    commit(root, {f"{OLD}/README.md": "# Clocks\n\n### 1.1 Hands\n"}, "another folder, restored")
    problems = gate_lane.round_strays(root, head, OWN, carried)
    assert len(problems) == 1 and problems[0].startswith(f"outside-folder=1: this round changed {OLD}/README.md: ")
    # more than three are counted, three named; a file added or removed there counts as well
    commit(root, {f"{OLD}/Suggested.lean": None, **{f"{OLD}/n{k}.md": "x\n" for k in range(3)}}, "more")
    many = gate_lane.round_strays(root, head, OWN, carried)[0]
    assert many.startswith("outside-folder=5: this round changed ") and many.count(f"{OLD}/") == 3
    # nothing carried, nothing to refuse; a commit the checkout does not hold refuses the round
    assert gate_lane.round_strays(root, head, OWN, []) == []
    refused = gate_lane.round_strays(root, "0" * 40, OWN, carried)
    assert refused == ["outside-folder: what this round changed could not be listed, and the pull request holds "
                       "other roadmap folders that the round may not change"]


@needs_git
def test_a_round_that_merges_or_rewrites_the_branch_is_refused_in_words_of_its_own(pull):
    root, head = pull
    carried = gate_lane.other_folder_patterns(OWN, [OLD], ACTIVE)
    git(root, "checkout", "-q", "main")
    commit(root, {f"{OLD}/Suggested.lean": "-- corrected\n"}, "main moves on")
    git(root, "checkout", "-q", "pull")
    git(root, "merge", "-q", "--no-edit", "main")
    # main's correction is not the round's change of the other folder, and nothing tells the round to undo it
    refused = gate_lane.round_strays(root, head, OWN, carried)
    assert len(refused) == 1 and refused[0].startswith("outside-folder: this round merged a branch")
    assert "restore" not in refused[0] and f"{OLD}/" not in refused[0]
    assert gate_lane.round_stray_hits(root, head, OWN, carried) == [refused[0][len("outside-folder: "):]]
    assert gate_lane.round_strays(root, head, OWN, []) == []          # nothing carried: the push gate's, as before
    # the commit the round took is no longer below the checkout
    git(root, "reset", "-q", "--hard", head)
    assert gate_lane.round_strays(root, head, OWN, carried) == []
    git(root, "commit", "-q", "--amend", "-m", "rewritten")
    assert gate_lane.round_strays(root, head, OWN, carried) == refused


@needs_git
def test_a_family_members_round_may_change_its_own_folder_and_not_the_index_above_it(pull):
    root, _head = pull
    family, member = f"{ACTIVE}/Timekeeping", f"{ACTIVE}/Timekeeping/Sundials"
    head = commit(root, {f"{family}/README.md": "# Timekeeping\n", f"{family}/STATUS.md": "s\n",
                         f"{member}/README.md": "# Sundials\n"}, "a family")
    cfg = example_config()
    carried = gate_lane.carried_patterns(cfg, root, head, member, "main")
    assert rf"^{family}/[^/]+$" in carried and rf"^{OLD}/" in carried
    commit(root, {f"{member}/README.md": "# Sundials\n\n### 1.1 Gnomon\n"}, "the member's own")
    assert gate_lane.round_strays(root, head, member, carried) == []
    commit(root, {f"{family}/STATUS.md": "t\n"}, "the index")
    assert gate_lane.round_strays(root, head, member, carried)[0].startswith(
        f"outside-folder=1: this round changed {family}/STATUS.md: ")
    # a round of a roadmap with members below it keeps what it had: a member's folder lies in its own
    below = gate_lane.other_folder_patterns(family, [member], ACTIVE)
    assert below == [rf"^{member}/"] and gate_lane.round_strays(root, head, family, below) == []


@needs_git
@pytest.mark.parametrize("mode, allowed", [("contract", [r"^TauCetiRoadmap/Clocks/"]), ("add", [])])
def test_a_gate_round_allows_the_other_folders_except_under_add(pull, tmp_path, monkeypatch, mode, allowed):
    root, head = pull
    seen = []
    monkeypatch.setattr(base_lane.Lane, "check", lambda self, job, ctx, ws: [])
    monkeypatch.setattr(gate_lane, "answer_problems", lambda ws, report: [])
    monkeypatch.setattr(gate_lane, "load_order", lambda path: ["Sundials"])
    monkeypatch.setattr(gate_lane, "order_path", lambda *a: tmp_path / "ORDER.txt")
    for name, value in (("sibling_readmes", []), ("merged_for", set()), ("open_cycle_inputs", {})):
        monkeypatch.setattr(gate_lane, name, lambda *a, value=value: value)
    monkeypatch.setattr(gate_lane, "fetch_pr_base", lambda ctx, ws: "main")
    monkeypatch.setattr(gate_lane, "pr_base", lambda ctx, ws: "main")
    monkeypatch.setattr(gate_lane, "worktree_sign_problems", lambda *a: [])

    def gate_problems(ctx, ws, name, folder, opts, base=""):
        seen.append((base, [p for p in opts.outside_folder_allow if "Clocks" in p]))
        return ["scan=1: a finding of the push gate"] * (len(seen) == 2), None
    monkeypatch.setattr(gate_lane, "gate_problems", gate_problems)
    cfg = example_config()
    cfg.roadmap.supplier_gaps = "add"                  # (the pull request's own mode decides, `pr_mode`)
    ws = workspace(root, prs=[], pr_mode=mode, head=head, folder="Sundials", pr=5)
    job = new_job("GATE-Sundials~1", inputs={"pr": 5})
    assert gate_lane.GateLane().check(job, lane_ctx(cfg, tmp_path), ws) == []
    assert seen == [("main", allowed)]
    # the agent's gate command names the commit the round took, so that it reads the same
    assert "--round-head " + head in gate_lane.GateLane().values(job, lane_ctx(cfg, tmp_path), ws)["GATE"]
    # the round's own change to the other folder is a problem of the check where that folder was allowed, listed
    # with the push gate's, and is left to the push gate where it was not
    commit(root, {f"{OLD}/README.md": "# Clocks\n\n### 1.1 Three hands\n"}, "another folder")
    problems = gate_lane.GateLane().check(job, lane_ctx(cfg, tmp_path), ws)
    assert [p.split(":")[0] for p in problems] == (["outside-folder=1", "scan=1"] if allowed else ["scan=1"])
    assert len(seen) == 2
    # without the commit it took the round is left to the push gate, as before
    seen.clear()
    assert gate_lane.GateLane().check(job, lane_ctx(cfg, tmp_path), workspace(root, prs=[], pr_mode=mode)) == []
    assert seen == [("main", [])]


@needs_git
def test_the_gate_command_reads_a_round_as_its_check_does(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TAUCETI_PROJECT_STATE", str(tmp_path / "state"))
    root = tmp_path / "wt"
    root.mkdir()
    git(root, "init", "-q", "-b", "main")
    alpha = {f"{ACTIVE}/Alpha/README.md": CLEAN_README.replace("Toy", "Alpha"), f"{ACTIVE}/Alpha/Suggested.lean":
             CLEAN_LEAN.replace("Toy", "Alpha"), f"{ACTIVE}/Alpha/metadata.toml": 'topic = "math.GR"\n'}
    commit(root, alpha, "main")
    git(root, "checkout", "-q", "-b", "pull")
    head = commit(root, {f"{ACTIVE}/Toy/README.md": CLEAN_README + "\n*Needs:* Alpha §1.\n",
                         f"{ACTIVE}/Toy/Suggested.lean": CLEAN_LEAN, f"{ACTIVE}/Toy/metadata.toml": 'topic = "math.GR"\n',
                         f"{ACTIVE}/Alpha/README.md": alpha[f"{ACTIVE}/Alpha/README.md"] + "\nA remark.\n"},
                  "the pull request")
    (tmp_path / "ORDER.txt").write_text("Alpha\nToy\n", encoding="utf-8")
    args = ["--conf", EXAMPLE, "gate", str(root), "Toy", "--base", "main", "--order", str(tmp_path / "ORDER.txt")]

    def run(*more: str) -> tuple[int, str]:
        code = cli.main([*args, *more])
        return code, capsys.readouterr().out

    code, out = run()
    assert code == 1 and "outside-folder=1" in out and f"outside-folder: {ACTIVE}/Alpha/README.md" in out
    code, out = run("--round-head", head)
    assert code == 0 and "outside-folder=0" in out and " OK\n" in out
    assert run("--round-head", head, "--supplier-gaps", "add")[0] == 1          # held to the additive rule there
    # the round changes the other roadmap, then a note: each is listed, by the check it belongs to
    commit(root, {f"{ACTIVE}/Alpha/README.md": alpha[f"{ACTIVE}/Alpha/README.md"] + "\nAnother remark.\n",
                  f"{ACTIVE}/Alpha/Notes.lean": "-- a note\n"}, "two strays")
    code, out = run("--round-head", head)
    assert code == 1 and "outside-folder=2" in out
    for path in ("README.md", "Notes.lean"):
        assert f"outside-folder: {ACTIVE}/Alpha/{path} [changed by this round: " in out
    commit(root, {"docs/note.md": "n\n"}, "a note")
    code, out = run("--round-head", head)
    assert code == 1 and "outside-folder=3" in out and "outside-folder: docs/note.md" in out
    assert out.index("[changed by this round: ") < out.index("outside-folder: docs/note.md")     # the round's first
    # a round whose commits are not its own on top of the commit it took is one hit, in those words
    git(root, "reset", "-q", "--hard", head)
    git(root, "commit", "-q", "--amend", "-m", "rewritten")
    code, out = run("--round-head", head)
    assert code == 1 and "outside-folder=1" in out and "outside-folder: this round merged a branch" in out


@needs_git
def test_the_gate_command_takes_a_nested_roadmaps_folder_as_the_rounds_own(pull, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TAUCETI_PROJECT_STATE", str(tmp_path / "state"))
    root, _head = pull
    family, member = f"{ACTIVE}/Timekeeping", f"{ACTIVE}/Timekeeping/Sundials"
    head = commit(root, {f"{family}/README.md": "# Timekeeping\n", f"{family}/STATUS.md": "s\n",
                         f"{member}/README.md": "# Sundials\n"}, "a family")
    (tmp_path / "ORDER.txt").write_text("Sundials\n", encoding="utf-8")
    args = ["--conf", EXAMPLE, "gate", str(root), "Sundials", "--folder", "Timekeeping/Sundials", "--base", "main",
            "--order", str(tmp_path / "ORDER.txt"), "--round-head", head]
    commit(root, {f"{member}/README.md": "# Sundials\n\n### 1.1 Gnomon\n"}, "the member's own")
    cli.main(args)
    assert "changed by this round" not in capsys.readouterr().out
    commit(root, {f"{family}/STATUS.md": "t\n"}, "the index")
    assert cli.main(args) == 1
    assert f"outside-folder: {family}/STATUS.md [changed by this round: " in capsys.readouterr().out
