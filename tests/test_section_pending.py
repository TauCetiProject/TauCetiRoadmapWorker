"""The section check with the heads of the open pull requests a description declares as its suppliers:
`PENDING:` lines never block, `--pending REV` is passed only to a script that takes it, the suppliers are
the open pull requests of the `<!-- depends-on -->` block, and a kept gate result names the heads it read.
2026-12: on TauCetiRoadmap #3776 and #7173, repairs reworded or dropped citations of roadmaps that exist
only in such pull requests until the check no longer saw them, and the supplier edges were lost."""

import subprocess

from tauceti_roadmap_worker import cli, gates, overlaps, prompts, sections
from tauceti_roadmap_worker.lanes import Context
from tauceti_roadmap_worker.lanes import base as lane_base
from tauceti_roadmap_worker.lanes import prreview as lane_prreview
from tauceti_roadmap_worker.lanes.base import Workspace

from .fakes import FakeBoard, example_config
from .test_section_check import EXAMPLE, FAKE_SCRIPT, content, fake, git, opts  # noqa: F401 - `fake`: the fixture

# The fake script, taking `--pending`: it also logs whether each REV passed resolves where it runs.
PENDING_SCRIPT = "# takes --pending REV\n" + FAKE_SCRIPT.replace(
    '"later": ',
    '"resolves": [subprocess.run(["git", "cat-file", "-e", r + "^{commit}"]).returncode == 0 '
    'for r in sys.argv[sys.argv.index("--pending") + 1::2]] if "--pending" in sys.argv else [], "later": ')


def supplier(wt, number=7):
    """A commit only an open pull request #`number` has, as `refs/pull/<number>/head` of the origin: a
    roadmap Supplier that is on no branch of the clone."""
    origin = git(wt, "remote", "get-url", "origin").strip()
    seed = wt.parent / f"supplier-{number}"
    subprocess.run(["git", "clone", "-q", origin, str(seed)], check=True, capture_output=True)
    (seed / "TauCetiRoadmap" / "Supplier").mkdir(parents=True)
    (seed / "TauCetiRoadmap" / "Supplier" / "README.md").write_text("# Supplier\n")
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "Supplier")
    git(seed, "push", "-q", origin, f"HEAD:refs/pull/{number}/head")
    return git(seed, "rev-parse", "HEAD").strip()


def taking_pending(wt):
    (wt / sections.SCRIPT).write_text(PENDING_SCRIPT)
    git(wt, "commit", "-q", "-am", "a script that takes --pending")
    git(wt, "push", "-q", "origin", "HEAD:refs/heads/main")
    git(wt, "fetch", "-q", "origin")


# --- reading the script's output --------------------------------------------------------------------

def test_pending_lines_never_block_and_are_listed_apart():
    out = ("PENDING: TauCetiRoadmap/Toy/README.md:12: Supplier §1.3: resolves to 1.3 in Supplier at 0123456789ab\n"
           "NO-NEEDS: Toy §1.3\nchecked 1 roadmap\n")
    check = sections.classify(out, "", 0, new=False)
    assert check.ok and check.findings == [] and check.other == ["NO-NEEDS: Toy §1.3"]
    assert check.pending == [out.splitlines()[0]]
    only = sections.classify(out.splitlines()[0] + "\n", "", 0, new=True)
    assert only.ok and only.pending and not only.failure and not only.findings
    cycle = "CYCLE: Toy §2.1 -> Supplier §1.3 -> Toy §2.1 (through pending Supplier at 0123456789ab)"
    through = sections.classify(cycle + "\n", "", 1, new=False)
    assert through.findings == [cycle] and through.pending == [] and not through.ok
    lines = sections.report_lines(only)
    assert lines[0].startswith("pending (a declared open supplier): PENDING: ") and lines[-1].startswith("sections: 0 ")
    r = gates.GateResult("Toy")
    gates.record_section_check(r, check)
    assert r.counts["section-needs"] == 0 and any(n.startswith("section check, pending (a declared open supplier): 1 ")
                                                  for n in r.notes)


# --- passing the suppliers' heads --------------------------------------------------------------------

def test_an_older_script_runs_as_before_and_the_suppliers_left_out_are_said(tmp_path, fake):  # noqa: F811
    wt = content(tmp_path)
    sha = supplier(wt)
    fake(["UNRESOLVED: Toy §1.2 cites Supplier §1.3"])
    r = gates.run_gate(wt, "Toy", opts(sections_pending=(sha,)), base="origin/main")
    assert fake.calls()[-1]["argv"] == ["--base", git(wt, "merge-base", "origin/main", "HEAD").strip(), "--roadmap", "Toy"]
    assert r.counts["section-needs"] == 1
    assert any("1 declared open supplier(s) not considered" in n and "--pending" in n for n in r.notes)
    check = sections.check_tree(wt, "Toy", "TauCetiRoadmap/Toy/README.md", "origin/main", pending=(sha,))
    assert check.pending_ignored == 1 and any("not considered" in x for x in sections.report_lines(check))
    assert sections.check_tree(wt, "Toy", "TauCetiRoadmap/Toy/README.md", "origin/main").pending_ignored == 0


def test_a_script_taking_the_option_gets_each_head_and_the_trusted_clone_resolves_it(tmp_path, fake):  # noqa: F811
    wt = content(tmp_path)
    sha = supplier(wt)
    taking_pending(wt)
    assert lane_base.fetch_supplier_heads(wt, [7, 8]) == {7: sha}          # #8 has no head: left out
    assert git(wt, "rev-parse", "refs/remotes/pull/7").strip() == sha
    assert git(wt, "status", "--short") == "" and "Supplier" not in git(wt, "ls-files")    # data only
    fake(["PENDING: TauCetiRoadmap/Toy/README.md:3: Supplier §1.3: resolves to 1.3 in Supplier at " + sha[:12]], code=0)
    r = gates.run_gate(wt, "Toy", opts(section_checker="origin/main", sections_pending=(sha,)), base="origin/main")
    [call] = fake.calls()
    assert call["argv"][-2:] == ["--pending", sha] and call["resolves"] == [True]
    assert call["cwd"] != str(wt)                                              # the trusted copy, in a shared clone
    assert r.ok and r.counts["section-needs"] == 0 and not any("not considered" in n for n in r.notes)
    # in place, and over a clone of the content checkout (a package): the heads resolve there too
    sections.check_tree(wt, "Toy", "TauCetiRoadmap/Toy/README.md", "origin/main", pending=(sha,))
    sections.check_overlay(wt, "Toy", "# Toy\n", "TauCetiRoadmap", pending=(sha,))
    assert [c["resolves"] for c in fake.calls()[1:]] == [[True], [True]]


def test_a_trusted_checker_without_the_option_is_not_given_it_whatever_the_tree_carries(tmp_path, fake):  # noqa: F811
    wt = content(tmp_path)
    sha = supplier(wt)
    (wt / sections.SCRIPT).write_text(PENDING_SCRIPT)       # the head's copy takes it; main's does not
    git(wt, "commit", "-q", "-am", "the head's own script")
    check = sections.check_tree(wt, "Toy", "TauCetiRoadmap/Toy/README.md", "origin/main", checker="origin/main",
                                pending=(sha,))
    assert "--pending" not in fake.calls()[-1]["argv"] and check.pending_ignored == 1


def test_the_agents_command_passes_the_heads_through(tmp_path, fake, capsys, monkeypatch):  # noqa: F811
    monkeypatch.setenv("TAUCETI_PROJECT_STATE", str(tmp_path / "state"))
    wt = content(tmp_path)
    sha = supplier(wt)
    taking_pending(wt)
    lane_base.fetch_supplier_heads(wt, [7])
    fake(["PENDING: TauCetiRoadmap/Toy/README.md:3: Supplier §1.3: resolves to 1.3 in Supplier at " + sha[:12]], code=0)
    readme = str(wt / "TauCetiRoadmap" / "Toy" / "README.md")
    assert cli.main(["--conf", EXAMPLE, "gate", "--sections", readme, "--name", "Toy", "--content", str(wt),
                     "--base", "origin/main", "--pending", sha]) == 0
    assert fake.calls()[-1]["argv"][-2:] == ["--pending", sha] and fake.calls()[-1]["resolves"] == [True]
    assert "pending (a declared open supplier): PENDING:" in capsys.readouterr().out


# --- which suppliers -----------------------------------------------------------------------------------

BODY = """This PR adds the roadmap Toy. It depends on #40 too (prose: not a supplier of the block).

<!-- depends-on -->
**Depends on:**
- [ ] #11 OpenSupplier
- [x] #12 MergedSupplier
- [ ] #13 ClosedSupplier
- [ ] #abc NotANumber
- [ ] PlannedRoadmap (no pull request yet)
- [ ] #14 UnreadSupplier
- [ ] #900 Itself
- [ ] #11 OpenSupplier
<!-- /depends-on -->
"""


def test_the_suppliers_are_the_open_pull_requests_of_the_depends_on_block():
    numbers = overlaps.declared_suppliers(BODY, own=900)
    assert numbers == [11, 12, 13, 14]
    pulls = {11: {"state": "open", "merged": False}, 12: {"state": "closed", "merged": True},
             13: {"state": "closed", "merged": False}, 14: None}
    assert lane_base.open_suppliers(numbers, pulls) == [11]
    assert overlaps.declared_suppliers("Depends on #40.", own=900) == []
    many = list(range(1, 50))
    assert len(lane_base.open_suppliers(many, {n: {"state": "open"} for n in many})) == lane_base.PENDING_SUPPLIERS


class FakeGH:
    def __init__(self, pulls):
        self.pulls, self.paths = pulls, []

    def api(self, path, **kw):
        self.paths.append(path)
        return self.pulls[int(path.rsplit("/", 1)[1])]


def test_a_round_reads_the_suppliers_once_and_fetches_only_the_open_ones(tmp_path):
    wt = content(tmp_path)
    sha = supplier(wt, 11)
    supplier(wt, 13)
    cfg = example_config()
    gh = FakeGH({900: {"body": BODY}, 11: {"state": "open"}, 12: {"state": "closed", "merged": True},
                 13: {"state": "closed"}, 14: {"state": "open"}})          # #14 open, but GitHub has no head for it
    ctx = Context(cfg=cfg, gh=gh, board=FakeBoard(), claims=None, worker_id="w1", operator="alice", agent="codex",
                  model="m")
    ws = Workspace(job_dir=tmp_path / "job", scratch=tmp_path / "job" / "s", board=tmp_path / "board", content=wt,
                   workdir=wt, report=tmp_path / "r.md", branch="b")
    ws.extra["pr"] = 900
    assert lane_base.pending_suppliers(ctx, ws) == (sha,) and ws.extra["sections_pending_prs"] == {11: sha}
    assert "refs/remotes/pull/13" not in git(wt, "for-each-ref", "--format=%(refname)")
    calls = len(gh.paths)
    assert lane_base.pending_suppliers(ctx, ws) == (sha,) and len(gh.paths) == calls       # once a round
    off = Workspace(job_dir=tmp_path / "job2", scratch=tmp_path / "job2" / "s", board=tmp_path / "board", content=wt,
                    workdir=wt, report=tmp_path / "r.md", branch="b")
    assert lane_base.pending_suppliers(ctx, off) == ()                       # no pull request: none


# --- the kept gate result ------------------------------------------------------------------------------

def test_a_kept_result_is_reused_only_with_the_same_supplier_heads(tmp_path):
    record, head, a, b = tmp_path / "gate.json", "1" * 40, "a" * 40, "b" * 40
    result = gates.GateResult("Toy", counts={"section-needs": 0})
    lane_prreview.save_gate(record, head, result, section_check=True, pending=(a,))
    assert lane_prreview.load_gate(record, head, section_check=True, pending=(a,)) is not None
    assert lane_prreview.load_gate(record, head, section_check=True, pending=(b,)) is None       # the supplier moved
    assert lane_prreview.load_gate(record, head, section_check=True, pending=()) is None         # it merged
    assert lane_prreview.load_gate(record, head, section_check=True) is not None                 # not asked
    assert lane_prreview.load_gate(record, head, pending=(b,)) is not None                       # no section check
    lane_prreview.save_gate(record, head, result, section_check=True)                           # none declared
    assert lane_prreview.load_gate(record, head, section_check=True, pending=()) is not None
    assert lane_prreview.load_gate(record, head, section_check=True, pending=(a,)) is None       # one declared since


def test_a_repair_brief_says_an_unresolved_citation_is_not_reworded_away():
    line = lane_base.repair_line("section-needs=1: UNRESOLVED: Toy §1.2 cites Supplier §1.3")
    assert "never by rewording, dropping or restating the citation" in line
    assert lane_base.repair_line("section-needs=1: HELD: Toy §4.1") == "section-needs=1: HELD: Toy §4.1"


def test_the_briefs_say_a_pending_citation_stays_and_an_undeclared_supplier_is_declared():
    text = " ".join(prompts.template("prreview").split())
    assert "A `PENDING:` line" in text and "the citation stays a plain citation as written" in text
    assert "Never reword a citation, drop it, or restate the cited result locally" in text
    assert "the fix is the declaration, not the citation" in text
    for lane in ("gate", "fix", "port", "package", "redteam"):
        assert "Never reword a citation" in " ".join(prompts.template(lane).split())
