"""The fingerprint-change record of a pull request (`fprecords`): the content repository's check read line by
line, run with the trusted branch's scripts on the merge of a pull request, and the record built, written and
pushed. The check is a stand-in (`fixtures/fingerprints/fake_check.py`) committed to a local content repository:
its transitions come from a JSON file, and it reads the record files as the real one does. Every repository
name and login here is invented."""

import hashlib
import json
import os
import re
import shutil
import subprocess
import time
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest

from tauceti_roadmap_worker import cli, fprecords, gitops, intake, replies
from tauceti_roadmap_worker.gh import GHError
from tauceti_roadmap_worker.paths import HERE

from .fakes import FakeBoard, example_config
from .test_prreview import ContentGH, created, node, review_job, verdict_file

FAKE = Path(__file__).parent / "fixtures" / "fingerprints" / "fake_check.py"
EXAMPLE = str(HERE / "tauceti-roadmap.toml.example")
REPO, FORK = "example-org/roadmaps", "alice-example/roadmaps"
ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@x"}
RECORDS = fprecords.RECORDS
LANDED = f"{RECORDS}/Landed-0a1b2c3d.toml"
LANDED_TEXT = ('[[section]]\nkey = "Beta.7"\nfrom_fp = "aaaaaaaaaaaa"\nto_fp = "bbbbbbbbbbbb"\nfp_rule = 1\n'
               'kind = "editorial"\n')
OWN = f"{RECORDS}/Alpha-11111111.toml"


# --- the check's output -------------------------------------------------------------------------------

# A real run, whole (a pull request that changes 318 units of 16 roadmaps; main 764637c, `--base HEAD^1`).
REAL = (Path(__file__).parent / "fixtures" / "fingerprints" / "check-7280.out").read_text(encoding="utf-8")


def test_the_checks_real_output_is_read_line_by_line():
    check = fprecords.parse(REAL, "", 1)
    assert check.completed and check.unparsed == [] and check.mismatches == [] and not check.early and not check.ok
    first = check.transitions[0]
    assert (first.file, first.line, first.key, first.roadmap, first.from_fp, first.to_fp, first.reason) == (
        "TauCetiRoadmap/AutomorphismsOfTheAffinePlane/README.md", 143, "AutomorphismsOfTheAffinePlane.2.1",
        "AutomorphismsOfTheAffinePlane", "7d56265c72ac", "6263198663e6", "own text")
    assert first.remark == "" and first.shared == () and first.state == fprecords.UNCLASSIFIED and first.tail == ""
    degree = next(t for t in check.transitions if t.key == "DegreeTheory.0.2")
    forcing = next(t for t in check.transitions if t.key == "Forcing.0.2")
    assert degree.reason == "layer introduction or Dependencies, own text, Lean signatures"
    assert forcing.remark == "“Define family-relative genericity” → “Genericity and the Rasiowa–Sikorski theorem”"
    assert len(check.transitions) == 134 and sum(check.hidden.values()) == 184
    assert check.hidden["DegreeTheory"] == 31 and check.hidden["Forcing"] == 30
    assert check.suggested == "goals/fingerprint-changes/AutomorphismsOfTheAffinePlane-818476b6.toml"
    assert len(check.roadmaps) == 16 and check.roadmaps["AutomorphismsOfTheAffinePlane"] == (
        "1b149d031f2710989d43e97604873711038c6fa0639baab6744693e3024692e1", 3)
    assert check.roadmaps["DegreeTheory"] == ("de1906d3c745abb1264a29e6c1408788d3ecc831b4a13745f1e2a089b46506f6", 41)
    assert check.entries[("PolynomialPartitioningAndIncidences.2.4", "3c8f740a2efa", "0ded6e8c753e")] == 1
    assert check.fp_rule == 1 and check.problems == [] and check.stale == []
    assert check.counts == {"sections": 318, "roadmaps": 16, "editorial": 0, "strengthened": 0, "unclassified": 318,
                            "problems": 0, "moved": 0}
    # A line this reader does not know is kept aside, never read as anything.
    assert fprecords.parse(REAL.replace("\n(10 s)", "\nSOMETHING NEW: x\n(10 s)"), "", 1).unparsed == ["SOMETHING NEW: x"]


DIGEST = "c" * 64
SHAPES = f"""\
UNCLASSIFIED: TauCetiRoadmap/Alpha/README.md:12: Alpha.A: fp 0123456789ab → ba9876543210 (own text); line 40 has the key too
UNCLASSIFIED: TauCetiRoadmap/Alpha/README.md:40: Alpha.A: fp 1123456789ab → ca9876543210 (opening material); the id now names another section, “A (old)” → “A; line 3”; lines 12, 51 have the key too
UNCLASSIFIED: TauCetiRoadmap/Beta/README.md:7: Beta.Layer2: fp 2123456789ab → da9876543210 ()
UNCLASSIFIED: … and 1 more section of Alpha
ERROR: goals/fingerprint-changes/Mine.toml: an entry this change adds classifies nothing in it: [[section]] Alpha.9 aaaaaaaaaaaa → bbbbbbbbbbbb
ERROR: goals/fingerprint-changes/Mine.toml: an entry this change adds classifies nothing in it: [[roadmap]] Beta digest {DIGEST}
ERROR: `Alpha.B` 3123456789ab → ea9876543210 is classified both editorial and strengthened, in goals/fingerprint-changes/Landed.toml, goals/fingerprint-changes/Mine.toml
ERROR: goals/fingerprint-changes/Mine.toml: the [[roadmap]] entry for Gamma says sections = 4; its digest is of 3
ERROR: goals/alpha.toml: `Alpha.A` is TauCetiRoadmap/Alpha/README.md:40 here; at abc it was line 12, a line with the same key that the change does not carry to this one

To record them, write a new file, such as goals/fingerprint-changes/Alpha-1234abcd.toml, with these entries, and replace each kind with "editorial" if what must be proved is unchanged, or "strengthened" if the section now requires more or lost a result it rested on:

[[roadmap]]
roadmap = "Alpha"
kind = "editorial or strengthened"
fp_rule = 1
sections = 3
digest = "{DIGEST}"

[[section]]
key = "Beta.Layer2"
from_fp = "2123456789ab"
to_fp = "da9876543210"
fp_rule = 1
kind = "editorial or strengthened"

or, as an entry for Beta:

[[roadmap]]
roadmap = "Beta"
kind = "editorial or strengthened"
fp_rule = 1
sections = 1
digest = "{DIGEST}"

A [[roadmap]] entry covers exactly the sections it was computed for: after adding [[section]] entries for some of them, run this again for the rest's.

check_fingerprint_changes: 5 sections of 2 roadmaps change fingerprint against abc: 1 editorial, 0 strengthened, 4 unclassified; 4 problems with the record files; 1 item that a goal moves to another line of its key.
(3 s)
"""


def test_every_line_the_check_prints_is_read():
    check = fprecords.parse(SHAPES, "", 1)
    assert check.completed and check.unparsed == []
    a, again, layer = check.transitions
    assert (a.key, a.line, a.reason, a.remark, a.shared) == ("Alpha.A", 12, "own text", "", (40,))
    assert again.remark == "“A (old)” → “A; line 3”" and again.shared == (12, 51) and again.reason == "opening material"
    assert layer.reason == "" and layer.key == "Beta.Layer2" and layer.roadmap == "Beta"
    assert check.hidden == {"Alpha": 1} and len(check.problems) == 5
    assert check.problems[2].startswith("`Alpha.B` 3123456789ab → ea9876543210 is classified both")
    assert check.stale == [(f"{RECORDS}/Mine.toml", "section", "Alpha.9", "aaaaaaaaaaaa", "bbbbbbbbbbbb"),
                           (f"{RECORDS}/Mine.toml", "roadmap", "Beta", DIGEST)]
    assert check.counts == {"sections": 5, "roadmaps": 2, "editorial": 1, "strengthened": 0, "unclassified": 4,
                            "problems": 4, "moved": 1}
    assert check.roadmaps == {"Alpha": (DIGEST, 3), "Beta": (DIGEST, 1)}
    assert check.suggested == f"{RECORDS}/Alpha-1234abcd.toml"
    # A line of a form the content repository never prints (a README's path with a line break in it, a key out of
    # the slug alphabet), or suggested entries that are not the transitions listed, refuse the whole output.
    for forged in (SHAPES.replace("TauCetiRoadmap/Beta/README.md:7", "TauCetiRoadmap/W:7"),
                   SHAPES.replace("Beta.Layer2: fp", "Beta.Lay er2: fp"),
                   SHAPES.replace('key = "Beta.Layer2"', 'key = "Beta.Layer3"'),
                   SHAPES.replace("sections = 3", "sections = 2"),
                   SHAPES.replace("(own text); line 40", "(own text)/README.md:1: x; line 40")):
        assert "of a form the content repository does not give it" in fprecords.parse(forged, "", 1).forged
    # The singular forms, and a run that finds nothing (exit 0).
    one = ("check_fingerprint_changes: 1 section of 1 roadmap change fingerprint against abc: 1 editorial, 0 strengthened, "
           "0 unclassified; 0 problems with the record files.\n(2 s)\n")
    assert fprecords.parse(one, "", 0).ok
    assert fprecords.parse(one.replace("0 problems", "1 problem"), "", 1).counts["problems"] == 1
    moved = one.replace("files.", "files; 2 items that a goal moves to another line of their key.")
    assert fprecords.parse(moved, "", 1).counts["moved"] == 2


def test_problems_with_the_record_files_stop_the_check_before_it_reads_any():
    early = ("ERROR: goals/fingerprint-changes/Mine.toml: [[section]] #1: choose its kind: \"editorial\" or \"strengthened\"\n"
             "ERROR: goals/fingerprint-changes/Landed.toml: the change edits a record file abc has; a record file is never "
             "changed once it has landed\n\ncheck_fingerprint_changes: 7 sections change fingerprint against abc; none is "
             "read as classified until the record files are fixed.\n(2 s)\n")
    check = fprecords.parse(early, "", 1)
    assert check.early and not check.ok and check.counts == {"sections": 7} and len(check.problems) == 2
    assert fprecords.counts_text(check) == ("7 transitions; the check stops at problems with the record files and reads "
                                            "none as classified")


CLEAN = ("check_fingerprint_changes: 0 sections of 0 roadmaps change fingerprint against abc: 0 editorial, 0 strengthened, "
         "0 unclassified; 0 problems with the record files.\n")


@pytest.mark.parametrize("output,errors,code,why", [
    ("", "Traceback (most recent call last):\n  ...\nKeyError: 'x'\n", 1, "exited 1: KeyError: 'x'"),     # a crash
    (CLEAN, "", 2, "exited 2"),                                                      # an exit status it never gives
    ("", "something went wrong\n", 1, "without its summary line"),                  # no summary, no error of its own
    (CLEAN, "", 1, "which its summary contradicts"),                                 # exit 1 for a clean run
    (REAL, "", 0, "which its summary contradicts"),                                  # exit 0 with 318 unclassified
    ("", "", -9, "exited -9"),                                                       # killed
])
def test_a_run_that_does_not_complete_is_a_failure_of_the_check_never_a_finding(output, errors, code, why):
    check = fprecords.parse(output, errors, code)
    assert check.failure.startswith(f"{fprecords.SCRIPT} ") and why in check.failure
    assert check.transitions == [] or not check.completed
    assert not check.completed and not check.ok


# --- a content repository ------------------------------------------------------------------------------

def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, env=ENV).stdout.strip()


def write(root, path, text):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text)


def change(key, line, **more):
    """A transition of the stand-in check (`fake_check.py`): its fingerprints are made of its key."""
    h = hashlib.sha1(key.encode()).hexdigest()
    return {"key": key, "from": h[:12], "to": h[12:24], "file": f"TauCetiRoadmap/{key.split('.')[0]}/README.md",
            "line": line, "reason": "own text", **more}


def changes(roadmap, count, start=1):
    return [change(f"{roadmap}.{i}", i) for i in range(start, start + count)]


def entry(c, kind, note=""):
    return (f'[[section]]\nkey = "{c["key"]}"\nfrom_fp = "{c["from"]}"\nto_fp = "{c["to"]}"\nfp_rule = 1\nkind = "{kind}"\n'
            + (f'note = "{note}"\n' if note else "") + "\n")


def digest_of(cs):
    """The digest the stand-in check prints for a set of transitions (the real check's formula)."""
    lines = sorted(f"{c['key']} {c['from']} {c['to']}\n" for c in cs)
    return hashlib.sha256(("fingerprint-rule 1\n" + "".join(lines)).encode()).hexdigest()


def bulk_kind(roadmap, cs, kind, note=""):
    """A kinds file's `[[roadmap]]` entry for the set `cs`, with the digest and count the check prints for it."""
    return (f'[[roadmap]]\nroadmap = "{roadmap}"\nsections = {len(cs)}\ndigest = "{digest_of(cs)}"\nkind = "{kind}"\n'
            + (f'note = "{note}"\n' if note else "") + "\n")


def content(tmp_path, own=None, head_files=None, main_script=True, landed=LANDED):
    """A content repository whose main holds the roadmaps Alpha and Beta, the record folder's README, a record
    file that has landed (`landed`) and, with `main_script`, the stand-in check; the branch `pr` revises Alpha's
    README and adds `own` and `head_files` (path -> text). (root, main, head)."""
    root = tmp_path / "content"
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    write(root, "TauCetiRoadmap/Alpha/README.md", "# Alpha\n\nAlpha.\n")
    write(root, "TauCetiRoadmap/Beta/README.md", "# Beta\n")
    write(root, fprecords.FOLDER_README, "# Fingerprint changes\n")
    write(root, landed, LANDED_TEXT)
    if main_script:
        write(root, fprecords.SCRIPT, FAKE.read_text())
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "main")
    main = git(root, "rev-parse", "HEAD")
    git(root, "checkout", "-q", "-b", "pr")
    write(root, "TauCetiRoadmap/Alpha/README.md", "# Alpha\n\nAlpha, revised.\n")
    for path, text in {**(own or {}), **(head_files or {})}.items():
        write(root, path, text)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "revise Alpha")
    head = git(root, "rev-parse", "HEAD")
    git(root, "checkout", "-q", "main")
    return root, main, head


@pytest.fixture
def fake(tmp_path, monkeypatch):
    """Says which transitions the stand-in check finds and how it ends; `calls()` lists its runs."""
    spec, log = tmp_path / "spec.json", tmp_path / "calls.jsonl"

    def set_(transitions=(), **more):
        spec.write_text(json.dumps({"log": str(log), "transitions": list(transitions), **more}))
    set_.calls = lambda: [json.loads(x) for x in log.read_text().splitlines()] if log.is_file() else []
    monkeypatch.setenv("FAKE_FINGERPRINTS", str(spec))
    set_()
    return set_


def merged(tmp_path, root, main, head, checker="main", **kw):
    return fprecords.MergedTree(root, checker, head=head, base=main, work=tmp_path / "work", **kw)


def inspected(tmp_path, root, main, head, **kw):
    with merged(tmp_path, root, main, head, **kw) as tree:
        return fprecords.inspect(tree)


# --- runs: the trusted scripts, the merge, failures ----------------------------------------------------

SENTINEL = "import os, pathlib\npathlib.Path(os.environ['FP_SENTINEL']).write_text('ran')\n"


def test_the_trusted_branchs_check_runs_never_the_one_the_head_carries(tmp_path, fake, monkeypatch):
    """The head carries a check of its own that would pass, and modules that would shadow the standard
    library's: none of them runs; main's check decides, in a throwaway clone, and the checkout is untouched."""
    sentinel = tmp_path / "sentinel"
    monkeypatch.setenv("FP_SENTINEL", str(sentinel))
    hostile = {fprecords.SCRIPT: SENTINEL + f"print({CLEAN!r})\n", ".github/scripts/json.py": SENTINEL,
               ".github/scripts/tomllib.py": SENTINEL}
    root, main, head = content(tmp_path, head_files=hostile)
    fake(changes("Alpha", 2))
    insp = inspected(tmp_path, root, main, head)
    assert not sentinel.exists()
    assert [t.key for t in insp.transitions] == ["Alpha.1", "Alpha.2"] and insp.check.counts["unclassified"] == 2
    calls = fake.calls()
    assert calls and all(c["argv"] == ["--base", main] and c["cwd"] != str(root) for c in calls)
    assert git(root, "status", "--short", "--ignored") == ""
    assert list((tmp_path / "work").iterdir()) == []                  # the throwaway tree is gone


def test_a_trusted_branch_without_the_check_runs_none_and_an_unknown_one_fails(tmp_path, fake, monkeypatch):
    sentinel = tmp_path / "sentinel"
    monkeypatch.setenv("FP_SENTINEL", str(sentinel))
    root, main, head = content(tmp_path, main_script=False, head_files={fprecords.SCRIPT: SENTINEL})
    insp = inspected(tmp_path, root, main, head)
    assert insp.unavailable == fprecords.unavailable_text("main") and not insp.completed
    assert fprecords.report_lines(7, insp)[0].endswith(insp.unavailable)
    unknown = inspected(tmp_path, root, main, head, checker="no-such-branch")
    assert unknown.failure.startswith(f"the trusted copy of {fprecords.SCRIPT} (no-such-branch) cannot be read")
    assert not sentinel.exists() and fake.calls() == []


def test_a_merge_that_conflicts_with_main_is_a_result_of_its_own(tmp_path, fake):
    root, _main, head = content(tmp_path)
    write(root, "TauCetiRoadmap/Alpha/README.md", "# Alpha\n\nAlpha, revised on main.\n")
    git(root, "commit", "-q", "-am", "main revises Alpha too")
    moved = git(root, "rev-parse", "HEAD")
    insp = inspected(tmp_path, root, moved, head)
    assert insp.conflict == "cannot be computed until the conflict with main is resolved" and not insp.failure
    assert fake.calls() == [] and not insp.completed
    assert fprecords.report_lines(7, insp) == [f"#7: head {head[:7]} into base {moved[:7]} (merged here): {insp.conflict}"]


def test_githubs_merge_commit_and_a_merge_made_here_are_checked_alike(tmp_path, fake):
    root, main, head = content(tmp_path)
    git(root, "checkout", "-q", "-b", "test-merge", "main")
    git(root, "merge", "-q", "--no-ff", "-m", "Merge", head)
    merge = git(root, "rev-parse", "HEAD")
    git(root, "checkout", "-q", "main")
    fake(changes("Alpha", 3))
    with fprecords.MergedTree(root, "main", merge=merge, work=tmp_path / "work") as tree:
        theirs = fprecords.inspect(tree)
    ours = inspected(tmp_path, root, main, head)
    assert (theirs.base, theirs.head, theirs.merge, ours.merge) == (main, head, merge, "")
    assert [t.transition for t in theirs.transitions] == [t.transition for t in ours.transitions]
    assert {c["argv"][1] for c in fake.calls()} == {main}               # against the merge's first parent
    assert fprecords.where_text(theirs) == f"head {head[:7]} into base {main[:7]} (GitHub's merge commit {merge[:7]})"


def test_a_crash_or_a_run_past_its_time_is_a_failure_of_the_check(tmp_path, fake, monkeypatch):
    root, main, head = content(tmp_path)
    fake(changes("Alpha", 1), crash=True)
    insp = inspected(tmp_path, root, main, head)
    assert "RuntimeError: boom" in insp.failure and insp.transitions == [] and not insp.completed
    assert "the check itself failed" in fprecords.report_lines(7, insp)[0] and "not a finding" in \
        fprecords.report_lines(7, insp)[0]
    monkeypatch.setattr(fprecords, "TIMEOUT", 1)
    fake(changes("Alpha", 1), sleep=60)
    started = time.monotonic()
    insp = inspected(tmp_path, root, main, head)
    assert insp.failure == f"{fprecords.SCRIPT} did not finish within 1 s" and time.monotonic() - started < 15


def test_every_transition_is_listed_though_the_check_lists_ten_a_roadmap(tmp_path, fake):
    """Ten a roadmap a run (and every one whose id now names another section): the transitions listed are
    classified in a scratch record of the throwaway tree, run after run, until none is hidden."""
    alpha = changes("Alpha", 25)
    alpha[20]["remark"] = "“Old” → “New”"
    root, main, head = content(tmp_path)
    fake([*alpha, change("Beta.1", 1)])
    insp = inspected(tmp_path, root, main, head)
    assert sorted(t.key for t in insp.transitions) == sorted([c["key"] for c in alpha] + ["Beta.1"])
    assert next(t for t in insp.transitions if t.key == "Alpha.21").remark == "“Old” → “New”"
    assert {t.state for t in insp.transitions} == {fprecords.UNCLASSIFIED} and insp.blocked == ""
    calls = fake.calls()
    assert len(calls) == 3                   # 11 listed (one past the ten), then 10, then the last 4
    scratch = f"{RECORDS}/{fprecords.LISTING_NAME}"
    assert calls[0]["records"] == [LANDED] and calls[1]["records"] == [LANDED, scratch]
    assert set(re.findall(r'kind = "([^"]+)"', calls[2]["texts"][scratch])) == {"editorial"}
    assert git(root, "status", "--short", "--ignored") == ""             # nothing of it outside the throwaway tree


def test_the_states_come_from_the_own_record_and_its_stale_entries_are_reported(tmp_path, fake):
    cs = [*changes("Alpha", 3), change("Beta.1", 1), change("Beta.2", 2)]
    gone = change("Alpha.9", 9)
    own = {OWN: entry(cs[0], "editorial") + entry(cs[1], "strengthened") + entry(gone, "editorial")
           + f'[[roadmap]]\nroadmap = "Beta"\nkind = "editorial"\nfp_rule = 1\nsections = 2\ndigest = "{digest_of(cs[3:])}"\n'}
    root, main, head = content(tmp_path, own=own)
    fake([*cs, change("Beta.7", 7, **{"from": "aaaaaaaaaaaa", "to": "bbbbbbbbbbbb"})])     # main's record classifies it
    insp = inspected(tmp_path, root, main, head)
    assert insp.own == [OWN] and insp.by_main == 1
    assert {t.key: t.state for t in insp.transitions} == {"Alpha.1": "editorial", "Alpha.2": "strengthened",
                                                          "Alpha.3": "unclassified", "Beta.1": "editorial",
                                                          "Beta.2": "editorial"}
    assert insp.check.counts["unclassified"] == 1 and insp.notes == []
    lines = fprecords.report_lines(7, insp)
    assert lines[1] == ("fingerprints: 6 transitions of 2 roadmaps: 4 editorial, 1 strengthened, 1 unclassified; "
                        "1 problem(s) with the record files")
    assert lines[2] == f"own record file: {OWN}" and "Alpha: 3 transitions (1 editorial, 1 strengthened, 1 unclassified)" in lines
    assert f"stale entry: {OWN}: an entry this change adds classifies nothing in it: [[section]] Alpha.9 " \
           f"{gone['from']} → {gone['to']}" in lines
    assert "classified by record files main has: 1" in lines
    assert lines[-1] == "not everything is classified: 1 unclassified, 1 problem(s)"


# --- the record ---------------------------------------------------------------------------------------

def kinds_of(text):
    kinds, errors = fprecords.read_kinds(text)
    assert errors == []
    return kinds


def test_the_record_carries_kinds_drops_stale_entries_and_supplied_kinds_win(tmp_path, fake):
    cs = [*changes("Alpha", 3), change("Beta.1", 1)]
    gone = change("Alpha.9", 9)
    own = {OWN: entry(cs[0], "editorial", "a citation renumbered") + entry(cs[1], "strengthened") + entry(gone, "editorial")}
    root, main, head = content(tmp_path, own=own)
    fake(cs)
    kinds = kinds_of(f'head = "{head}"\n' + entry(cs[1], "editorial", "reworded") + bulk_kind("Beta", cs[3:], "strengthened"))
    with merged(tmp_path, root, main, head) as tree:
        insp = fprecords.inspect(tree)
        rec = fprecords.build(tree, insp, kinds, note="by hand", partial=True)
        again = fprecords.build(tree, insp, kinds, note="by hand", partial=True)
        whole = fprecords.build(tree, insp, kinds, note="by hand")
    assert rec.path == OWN and not rec.refused and not rec.remove and again.text == rec.text      # deterministic
    data = tomllib.loads(rec.text)
    assert [(e["key"], e["kind"], e.get("note")) for e in data["section"]] == [
        ("Alpha.1", "editorial", "a citation renumbered"), ("Alpha.2", "editorial", "reworded"),
        ("Beta.1", "strengthened", "by hand")]
    assert all(e["fp_rule"] == 1 and (e["from_fp"], e["to_fp"]) for e in data["section"]) and "roadmap" not in data
    assert [t.key for t in rec.remaining] == ["Alpha.3"]                    # nobody classified it: no kind written
    assert rec.dropped == [f"[[section]] Alpha.9 {gone['from']} → {gone['to']}: classifies no transition of the merge "
                           "that main's record files leave open"]
    assert rec.check.counts["unclassified"] == 1 and rec.check.problems == [] and fprecords.PLACEHOLDER not in rec.text
    assert rec.diff().startswith(f"--- a/{OWN}\n+++ b/{OWN}\n")
    assert whole.refused.startswith("1 transition nobody classified would stay unclassified; nothing written")


def test_a_roadmap_entry_of_the_own_record_carries_while_its_digest_still_matches(tmp_path, fake):
    beta = changes("Beta", 2)
    own = {OWN: f'[[roadmap]]\nroadmap = "Beta"\nkind = "strengthened"\nfp_rule = 1\nsections = 2\n'
                f'digest = "{digest_of(beta)}"\nnote = "lost a result"\n'}
    root, main, head = content(tmp_path, own=own)
    fake(beta)
    with merged(tmp_path, root, main, head) as tree:
        insp = fprecords.inspect(tree)
        expanded = fprecords.build(tree, insp)
        kept = fprecords.build(tree, insp, roadmap_entries="Beta")
    assert {t.state for t in insp.transitions} == {"strengthened"} and insp.check.ok
    assert [(e["key"], e["kind"], e["note"]) for e in tomllib.loads(expanded.text)["section"]] == [
        ("Beta.1", "strengthened", "lost a result"), ("Beta.2", "strengthened", "lost a result")]
    assert tomllib.loads(kept.text) == tomllib.loads(own[OWN]) and kept.diff() == ""       # asked for: as it was
    # The pull request alters one more section of Beta: the entry's digest no longer matches, and nothing carries.
    fake([*beta, change("Beta.3", 3)])
    with merged(tmp_path, root, main, head) as tree:
        insp = fprecords.inspect(tree)
        rec = fprecords.build(tree, insp, partial=True)
    assert {t.state for t in insp.transitions} == {fprecords.UNCLASSIFIED}
    assert rec.refused == "no transition is classified; nothing written"
    assert rec.dropped == ["[[roadmap]] Beta: its digest no longer matches the roadmap's transitions (the check "
                           "printed no such digest for them)"]


def test_a_roadmap_entry_only_when_asked_and_when_what_it_covers_has_one_kind(tmp_path, fake):
    alpha, beta = changes("Alpha", 4), changes("Beta", 2)
    root, main, head = content(tmp_path)
    fake([*alpha, *beta])
    kinds = kinds_of(f'head = "{head[:7]}"\n' + entry(alpha[0], "strengthened", "needs more")
                     + bulk_kind("Alpha", alpha[1:], "editorial") + entry(beta[0], "editorial"))
    with merged(tmp_path, root, main, head) as tree:
        insp = fprecords.inspect(tree)
        bulk = fprecords.build(tree, insp, kinds, roadmap_entries="*", partial=True)
        plain = fprecords.build(tree, insp, kinds, partial=True)
    data = tomllib.loads(bulk.text)
    assert [(e["key"], e["kind"]) for e in data["section"]] == [("Alpha.1", "strengthened"), ("Beta.1", "editorial")]
    # the digest is the one the check printed with the [[section]] entries in place: Alpha's other three
    assert data["roadmap"] == [{"roadmap": "Alpha", "kind": "editorial", "fp_rule": 1, "sections": 3,
                                "digest": digest_of(alpha[1:])}]
    assert bulk.roadmaps == ["Alpha"] and [t.key for t in bulk.remaining] == ["Beta.2"]
    # Beta's one transition no [[section]] names has no kind: no [[roadmap]] entry, which would classify it
    assert bulk.notes == ["Beta: no [[roadmap]] entry: the 1 transitions no [[section]] entry names are 1 unclassified; "
                          "written as [[section]] entries"]
    assert bulk.check.counts == {**bulk.check.counts, "editorial": 4, "strengthened": 1, "unclassified": 1}
    assert bulk.check.problems == []
    # not asked: [[section]] entries only
    assert "roadmap" not in tomllib.loads(plain.text) and plain.sections == 5


def test_the_placeholder_is_never_written_and_a_pasted_suggestion_is_rewritten(tmp_path, fake):
    with pytest.raises(ValueError):
        fprecords.render([{"key": "Alpha.1", "from_fp": "a" * 12, "to_fp": "b" * 12, "fp_rule": 1,
                           "kind": fprecords.PLACEHOLDER}], [])
    _kinds, errors = fprecords.read_kinds(entry(change("Alpha.1", 1), fprecords.PLACEHOLDER))
    assert errors == ["the kinds file, line 6: kind 'editorial or strengthened' is neither \"editorial\" nor "
                      "\"strengthened\""]
    cs = changes("Alpha", 2)
    root, main, head = content(tmp_path, own={OWN: entry(cs[0], fprecords.PLACEHOLDER) + entry(cs[1], fprecords.PLACEHOLDER)})
    fake(cs)
    with merged(tmp_path, root, main, head) as tree:
        insp = fprecords.inspect(tree)
        nothing = fprecords.build(tree, insp, partial=True)
        rec = fprecords.build(tree, insp, kinds_of(bulk_kind("Alpha", cs, "editorial")))
    assert insp.check.early and {t.state for t in insp.transitions} == {fprecords.UNCLASSIFIED}
    assert nothing.refused == "no transition is classified; nothing written"
    assert not rec.refused and fprecords.PLACEHOLDER not in rec.text and rec.check.ok
    assert len(rec.dropped) == 2 and rec.dropped[0].endswith("its kind 'editorial or strengthened' is neither of the two")


def test_several_own_record_files_are_left_to_a_person(tmp_path, fake):
    cs = changes("Alpha", 2)
    two = f"{RECORDS}/Alpha-22222222.toml"
    root, main, head = content(tmp_path, own={OWN: entry(cs[0], "editorial"), two: entry(cs[1], "editorial")})
    fake(cs)
    with merged(tmp_path, root, main, head) as tree:
        insp = fprecords.inspect(tree)
        rec = fprecords.build(tree, insp, kinds_of(bulk_kind("Alpha", cs, "editorial")))
    assert insp.own == [OWN, two] and rec.text == "" and rec.check is None
    assert rec.refused.startswith(f"the pull request has 2 record files of its own ({OWN}, {two})")
    assert f"own record files: {OWN}, {two} (several: the worker writes none of them)" in fprecords.report_lines(7, insp)


def test_a_record_file_main_has_is_never_edited(tmp_path, fake):
    cs = changes("Alpha", 1)
    # the head edits the file that has landed: nothing can be listed, and nothing is written
    root, main, head = content(tmp_path, head_files={LANDED: LANDED_TEXT + "# edited\n"})
    fake(cs)
    with merged(tmp_path, root, main, head) as tree:
        insp = fprecords.inspect(tree)
        rec = fprecords.build(tree, insp, kinds_of(entry(cs[0], "editorial")))
    assert "the change edits a record file" in insp.blocked and rec.refused == insp.blocked and rec.text == ""


def test_a_suggested_name_main_already_has_is_not_written(tmp_path, fake):
    cs = changes("Alpha", 1)
    taken = f"{RECORDS}/Alpha-{digest_of(cs)[:8]}.toml"
    root, main, head = content(tmp_path, landed=taken)
    fake(cs)
    with merged(tmp_path, root, main, head) as tree:
        insp = fprecords.inspect(tree)
        rec = fprecords.build(tree, insp, kinds_of(entry(cs[0], "editorial")))
    assert insp.suggested == taken and rec.refused == f"{taken} is a record file main has; it is never edited"


def test_an_own_record_left_with_nothing_to_classify_is_removed(tmp_path, fake):
    root, main, head = content(tmp_path, own={OWN: entry(change("Alpha.1", 1), "editorial")})
    fake([])                                         # the pull request no longer changes a fingerprint
    with merged(tmp_path, root, main, head) as tree:
        insp = fprecords.inspect(tree)
        rec = fprecords.build(tree, insp)
    assert rec.remove and rec.path == OWN and rec.files == {OWN: None} and rec.check.ok
    assert rec.diff().startswith(f"--- a/{OWN}\n+++ /dev/null\n")


def test_a_note_is_written_as_toml_text():
    text = fprecords.render([{"key": "Alpha.1", "from_fp": "a" * 12, "to_fp": "b" * 12, "fp_rule": 1,
                              "kind": "editorial", "note": 'a "quoted" word,\na tab\t, a backslash \\ and \x7f'}], [])
    assert tomllib.loads(text)["section"][0]["note"] == 'a "quoted" word,\na tab\t, a backslash \\ and \x7f'


# --- the kinds file -----------------------------------------------------------------------------------

def test_the_kinds_file_is_checked_and_each_error_names_its_line():
    text = """\
note = "stray"

[[section]]
key = "Alpha.1"
from_fp = "aaaaaaaaaaaa"
to_fp = "bbbbbbbbbbbb"
kind = "editorial"

[[section]]
key = "Alpha.2"
kind = "maybe"
weight = 2

[[roadmap]]
kind = "editorial"

[[section]]
key = "Alpha.1"
from_fp = "aaaaaaaaaaaa"
to_fp = "bbbbbbbbbbbb"
kind = "strengthened"

[[roadmap]]
roadmap = "Beta"
kind = ""

[extra]
x = 1
"""
    kinds, errors = fprecords.read_kinds(text, "kinds.toml")
    sets = ("[[roadmap]] gives one kind to a set of changes: give `sections` and `digest` as the check prints them for "
            "that roadmap's changes that no [[section]] entry of the file names (`fingerprints --pr N --template FILE` "
            "writes them)")
    assert errors == [
        "kinds.toml, line 27: unknown key `extra`: a kinds file holds `head` and [[section]] and [[roadmap]] entries "
        "only",
        "kinds.toml, line 1: unknown key `note`: a kinds file holds `head` and [[section]] and [[roadmap]] entries "
        "only",
        "kinds.toml, line 12: unknown key `weight` in [[section]] (it takes fp_rule, from_fp, key, kind, to_fp and "
        "note)",
        "kinds.toml, line 10: [[section]] names one change: give `from_fp` and `to_fp` beside `key`, as the report "
        "prints them",
        "kinds.toml, line 11: kind 'maybe' is neither \"editorial\" nor \"strengthened\"",
        "kinds.toml, line 17: `Alpha.1 aaaaaaaaaaaa bbbbbbbbbbbb` is named twice (also on line 3)",
        "kinds.toml, line 14: [[roadmap]] needs `roadmap`, a roadmap id",
        f"kinds.toml, line 14: {sets}",
        f"kinds.toml, line 23: {sets}",
        "kinds.toml, line 25: kind is empty: write \"editorial\" or \"strengthened\""]
    assert kinds.transitions == {("Alpha.1", "a" * 12, "b" * 12): ("editorial", "", 3)} and kinds.roadmaps == {}
    assert fprecords.read_kinds("[[section]\n")[1][0].startswith("the kinds file does not parse: ")
    gone, there = change("Alpha.7", 7), change("Alpha.1", 1)
    kinds = kinds_of('head = "0123456"\n' + entry(gone, "editorial") + bulk_kind("Gamma", [change("Gamma.1", 1)],
                                                                                  "strengthened") + entry(there, "editorial"))
    found = [fprecords.Transition("Alpha.1", there["from"], there["to"], fp_rule=1)]
    assert fprecords.kinds_errors(kinds, found) == [
        f"the kinds file, line 2: `Alpha.7` {gone['from']} → {gone['to']} is not a change of this pull request as it "
        "stands (its head or main moved since the report, or a record file main has classifies it): read the report "
        "again",
        "the kinds file, line 9: roadmap `Gamma` has no transition of this pull request to classify"]


# --- the command: a pull request fetched, reported, recorded, pushed -------------------------------------

class PullsGH:
    """GitHub as `fprecords` reads it: a pull request by REST, its state by GraphQL. It writes nothing."""

    def __init__(self, pulls, status):
        self.pulls, self.status, self.dry_run = pulls, status, False

    def api(self, path, paginate=False):
        m = re.fullmatch(rf"repos/{REPO}/pulls/(\d+)", path)
        if m and int(m[1]) in self.pulls:
            return self.pulls[int(m[1])]
        raise GHError(f"GET {path}: HTTP 404")

    def graphql(self, query, **variables):
        return {"repository": {f"p{n}": self.status.get(int(n)) for n in re.findall(r"p(\d+): pullRequest", query)}}

    def write(self, *args, **kwargs):
        raise AssertionError("the command writes nothing on GitHub")


def hosted(tmp_path, monkeypatch, root, main, head, *, author="alice-example", operator="alice-example", merge=True,
           branch_at=None, jobs=()):
    """The content repository served from local bare repositories: `origin` with refs/pull/7/head (and, with
    `merge`, refs/pull/7/merge, as GitHub makes it), and the fork holding the pull request's branch (at `branch_at`,
    by default its head). A context as the command builds it. (ctx, fork)."""
    if merge:
        git(root, "checkout", "-q", "-b", "github-merge", main)
        git(root, "merge", "-q", "--no-ff", "-m", f"Merge {head} into {main}", head)
        merged_at = git(root, "rev-parse", "HEAD")
        git(root, "checkout", "-q", "main")
    origin, fork = tmp_path / "origin.git", tmp_path / "fork.git"
    subprocess.run(["git", "clone", "-q", "--bare", str(root), str(origin)], check=True)
    git(origin, "update-ref", "refs/pull/7/head", head)
    if merge:
        git(origin, "update-ref", "refs/pull/7/merge", merged_at)
    subprocess.run(["git", "clone", "-q", "--bare", str(root), str(fork)], check=True)
    git(fork, "update-ref", "refs/heads/fix-records", branch_at or head)
    monkeypatch.setattr(gitops, "url", lambda repo: str({REPO: origin, FORK: fork}[repo]))
    monkeypatch.setenv("TAUCETI_PROJECT_STATE", str(tmp_path / "state"))
    cfg = example_config()
    cfg.repositories.content = REPO
    cfg.roadmap.pool = ["alice-example", "bob-example"]
    pr = {"number": 7, "state": "open", "user": {"login": author}, "base": {"ref": "main"},
          "head": {"sha": head, "ref": "fix-records", "repo": {"full_name": FORK}}}
    status = {"state": "OPEN", "headRefOid": head, "headRefName": "fix-records", "headRepository": {"nameWithOwner": FORK},
              "isInMergeQueue": False, "reviewDecision": None, "latestReviews": {"nodes": []}}
    ctx = SimpleNamespace(cfg=cfg, gh=PullsGH({7: pr}, {7: status}), board=FakeBoard(jobs=list(jobs)), operator=operator,
                          dry_run=False)
    return ctx, fork


KINDS = entry(change("Alpha.1", 1), "editorial") + entry(change("Alpha.2", 2), "strengthened")


def test_the_report_names_each_transition_with_its_state_and_exits_by_the_check(tmp_path, fake, monkeypatch, capsys):
    cs = changes("Alpha", 2)
    root, main, head = content(tmp_path, own={OWN: entry(cs[0], "editorial")})
    ctx, _fork = hosted(tmp_path, monkeypatch, root, main, head)
    fake(cs)
    lines = []
    assert fprecords.report(ctx, 7, out=lines.append) == 1
    assert lines[0].startswith(f"#7: head {head[:7]} into base {main[:7]} (GitHub's merge commit ")
    assert lines[2:6] == [f"own record file: {OWN}", "Alpha: 2 transitions (1 editorial, 1 unclassified)",
                          f"  editorial    Alpha.1  {cs[0]['from']} → {cs[0]['to']}  TauCetiRoadmap/Alpha/README.md:1 (own text)",
                          f"  unclassified Alpha.2  {cs[1]['from']} → {cs[1]['to']}  TauCetiRoadmap/Alpha/README.md:2 (own text)"]
    assert lines[-1] == "not everything is classified: 1 unclassified, 0 problem(s)"
    lines.clear()
    assert fprecords.report(ctx, 7, as_json=True, out=lines.append) == 1
    data = json.loads(lines[0])
    assert data["pr"] == 7 and data["own"] == [OWN] and not data["classified"]
    assert [(t["key"], t["state"]) for t in data["transitions"]] == [("Alpha.1", "editorial"), ("Alpha.2", "unclassified")]
    fake(cs[:1])                                                         # everything classified
    assert fprecords.report(ctx, 7, out=lines.append) == 0 and lines[-1] == "everything is classified"
    # the command, with the context it builds
    monkeypatch.setattr(cli, "_bot_context", lambda args, cfg, dry: ctx)
    assert cli.main(["--conf", EXAMPLE, "fingerprints", "--pr", "7"]) == 0
    assert capsys.readouterr().out.splitlines()[-1] == "everything is classified"
    fake(cs, crash=True)
    assert cli.main(["--conf", EXAMPLE, "fingerprints", "--pr", "7"]) == 2
    for wrong in (["fingerprints"], ["fingerprints", "--pr", "7", "--prs", "7,8"], ["fingerprints", "--prs", "7", "--kinds", "k"],
                  ["fingerprints", "--pr", "7", "--yes"], ["fingerprints", "--pr", "7", "--kinds", "k", "--json"],
                  ["fingerprints", "--prs", "7,x"], ["fingerprints", "--pr", "7", "--template", "t", "--kinds", "k"],
                  ["fingerprints", "--prs", "7,8", "--template", "t"], ["fingerprints", "--pr", "7", "--template", "t",
                                                                        "--yes"]):
        assert cli.main(["--conf", EXAMPLE, *wrong]) == 2


def test_the_sweep_says_one_line_a_pull_request(tmp_path, fake, monkeypatch):
    root, main, head = content(tmp_path)
    ctx, _fork = hosted(tmp_path, monkeypatch, root, main, head)
    fake(changes("Alpha", 2))
    lines = []
    assert fprecords.sweep(ctx, [7, 8], out=lines.append) == 2           # #8 cannot be read
    merge = git(tmp_path / "origin.git", "rev-parse", "refs/pull/7/merge")
    assert lines == [f"#7: against {main[:7]} (GitHub's merge commit {merge[:7]}): 2 transitions of 1 roadmaps: "
                     "0 editorial, 0 strengthened, 2 unclassified; 0 problem(s) with the record files; own record file: "
                     "none", f"#8: not checked: GHError: GET repos/{REPO}/pulls/8: HTTP 404"]
    lines.clear()
    assert fprecords.sweep(ctx, [7], as_json=True, out=lines.append) == 1
    [row] = json.loads(lines[0])
    assert row["pr"] == 7 and row["counts"]["unclassified"] == 2 and row["own"] == [] and not row["classified"]


def test_kinds_without_yes_prints_the_record_and_its_diff_and_writes_nothing(tmp_path, fake, monkeypatch):
    cs = changes("Alpha", 2)
    root, main, head = content(tmp_path, own={OWN: entry(cs[0], "strengthened")})
    ctx, fork = hosted(tmp_path, monkeypatch, root, main, head)
    fake(cs)
    lines = []
    assert fprecords.record(ctx, 7, KINDS, out=lines.append) == 0
    assert lines[0] == f"#7: record {OWN}: 2 [[section]] entries"
    text = lines[lines.index("--- the record ---") + 1]
    assert [e["kind"] for e in tomllib.loads(text)["section"]] == ["editorial", "strengthened"]
    diff = lines[lines.index("--- its diff against the present file ---") + 1]
    assert diff.startswith(f"--- a/{OWN}\n+++ b/{OWN}\n") and '+key = "Alpha.2"' in diff
    assert lines[-1] == ("with this record the check says: 2 transitions of 1 roadmaps: 1 editorial, 1 strengthened, "
                         "0 unclassified; 0 problem(s) with the record files")
    assert git(fork, "rev-parse", "refs/heads/fix-records") == head
    # a kinds file that names what the pull request does not change: exit 2, nothing printed of a record
    lines.clear()
    gone = change("Alpha.7", 7)
    assert fprecords.record(ctx, 7, entry(gone, "editorial"), out=lines.append) == 2
    assert lines == [f"the kinds file, line 1: `Alpha.7` {gone['from']} → {gone['to']} is not a change of this pull "
                     "request as it stands (its head or main moved since the report, or a record file main has "
                     "classifies it): read the report again"]


def test_yes_commits_the_record_checks_its_merge_again_and_pushes_with_a_lease(tmp_path, fake, monkeypatch):
    cs = changes("Alpha", 2)
    root, main, head = content(tmp_path)
    ctx, fork = hosted(tmp_path, monkeypatch, root, main, head)
    fake(cs)
    lines = []
    assert fprecords.record(ctx, 7, KINDS, write=True, out=lines.append) == 0
    new = git(fork, "rev-parse", "refs/heads/fix-records")
    path = f"{RECORDS}/Alpha-{digest_of(cs)[:8]}.toml"
    assert lines[-1] == (f"#7: pushed {new[:7]} on {FORK}:fix-records ({path}); the check of its merge says: 2 transitions "
                         "of 1 roadmaps: 1 editorial, 1 strengthened, 0 unclassified; 0 problem(s) with the record files")
    assert git(fork, "rev-parse", f"{new}^") == head and git(fork, "diff", "--name-only", head, new) == path
    assert git(fork, "log", "-1", "--format=%s|%an", new) == "Record the fingerprint changes|alice-example"
    assert [e["kind"] for e in tomllib.loads(git(fork, "show", f"{new}:{path}"))["section"]] == ["editorial", "strengthened"]
    assert git(fork, "show", f"{new}:{LANDED}") + "\n" == LANDED_TEXT            # the record file main has, untouched
    last = fake.calls()[-1]                                                     # the check of the new commit's merge
    assert last["argv"] == ["--base", main] and sorted(last["records"]) == sorted([path, LANDED])
    assert list((tmp_path / "state" / "fingerprints" / "worktrees").iterdir()) == []


def test_a_branch_that_moved_is_run_again_never_forced(tmp_path, fake, monkeypatch):
    cs = changes("Alpha", 2)
    root, main, head = content(tmp_path)
    git(root, "checkout", "-q", "pr")
    write(root, "TauCetiRoadmap/Beta/README.md", "# Beta\n\nMoved meanwhile.\n")
    git(root, "commit", "-q", "-am", "a later commit")
    later = git(root, "rev-parse", "HEAD")
    git(root, "checkout", "-q", "main")
    ctx, fork = hosted(tmp_path, monkeypatch, root, main, head, branch_at=later)
    fake(cs)
    lines = []
    assert fprecords.record(ctx, 7, KINDS, write=True, out=lines.append) == 1
    assert lines[-1].startswith(f"#7: not pushed: the pull request moved from {head[:7]} to {later[:7]}")
    assert lines[-1].endswith("; run the command again") and git(fork, "rev-parse", "refs/heads/fix-records") == later


def test_the_worker_pushes_only_where_its_fix_jobs_do(tmp_path, fake, monkeypatch):
    cfg = example_config()
    cfg.roadmap.pool = ["alice-example", "bob-example"]
    status = {"state": "OPEN", "headRefOid": "h" * 40, "headRefName": "b", "headRepository": {"nameWithOwner": FORK},
              "latestReviews": {"nodes": []}}
    assert fprecords.push_refusal(cfg, "alice-example", "alice-example", status, "h" * 40) == ""     # its own
    assert fprecords.push_refusal(cfg, "alice-example", "bob-example", status, "h" * 40) == ""       # within the pool
    assert fprecords.push_refusal(cfg, "carol-outside", "carol-outside", status, "h" * 40) == ""     # its own, outside
    for operator, author in (("alice-example", "carol-outside"), ("carol-outside", "alice-example")):
        assert fprecords.push_refusal(cfg, operator, author, status, "h" * 40).startswith(f"its author {author} is not")
    approved = {**status, "reviewDecision": "APPROVED"}
    assert fprecords.push_refusal(cfg, "alice-example", "bob-example", approved, "h" * 40).startswith(
        "a human approval stands")
    assert fprecords.push_refusal(cfg, "alice-example", "bob-example", {**status, "isInMergeQueue": True},
                                  "h" * 40).startswith("it is in the merge queue")
    # the command refuses before it fetches anything, and skips a pull request a round is reading
    root, main, head = content(tmp_path)
    ctx, fork = hosted(tmp_path, monkeypatch, root, main, head, author="carol-outside")
    lines = []
    assert fprecords.record(ctx, 7, KINDS, write=True, out=lines.append) == 1
    assert lines[0].startswith("#7: refused: its author carol-outside is not this operator (alice-example)")
    assert fake.calls() == [] and not (tmp_path / "state" / "fingerprints").exists()
    busy = review_job(40, 1, 7, head, "claimed", name="Alpha", owner="alice-example", folder="Alpha")
    ctx.board, ctx.gh.pulls[7]["user"]["login"] = FakeBoard(jobs=[busy]), "alice-example"
    lines.clear()
    assert fprecords.record(ctx, 7, KINDS, write=True, out=lines.append) == 1
    assert lines == ["#7: skipped: PRREVIEW-Alpha~1 is claimed (run again once it is over)"]
    assert git(fork, "rev-parse", "refs/heads/fix-records") == head


# --- the AI review's acceptance across a commit that touches only the record -----------------------------

def sync_reviews(gh, jobs, **over):
    cfg = example_config()
    cfg.repositories.content = REPO
    cfg.prreview.enabled = True
    cfg.prreview.text_per_run = 0             # the checks of accepted heads' text: their own tests
    for key, value in over.items():
        setattr(cfg.prreview, key, value)
    fake = FakeBoard(jobs=list(jobs))
    return intake.sync_pr_reviews(SimpleNamespace(cfg=cfg, gh=gh, board=fake, operator="board-bot", dry_run=False)), fake


def record_commits(tmp_path):
    """A real pull request branch: H0 a roadmap folder, H1 a small repair of it, H2 a commit that adds the pull
    request's own record file and nothing else. (heads, the folder's git tree at each)."""
    repo = tmp_path / "branch"
    subprocess.run(["git", "init", "-q", "-b", "main", str(repo)], check=True)
    heads = []
    for path, text in (("TauCetiRoadmap/Foo/README.md", "# Foo\n\n### 1.1 Bound\n"),
                       ("TauCetiRoadmap/Foo/README.md", "# Foo\n\n### 1.1 A bound\n"),
                       (f"{RECORDS}/Foo-0a1b2c3d.toml", entry(change("Foo.1.1", 3), "editorial"))):
        write(repo, path, text)
        git(repo, "add", "-A")
        git(repo, "commit", "-q", "-m", path)
        heads.append(git(repo, "rev-parse", "HEAD"))
    return heads, {(h, "TauCetiRoadmap/Foo"): git(repo, "rev-parse", f"{h}:TauCetiRoadmap/Foo") for h in heads}


def test_a_commit_that_touches_only_the_own_record_keeps_the_acceptance(tmp_path):
    """A commit whose changed paths all lie under goals/fingerprint-changes/ leaves the roadmap folders byte for byte
    as reviewed: `[prreview] carry_unchanged` (on by default) keeps the label and files no review, as for any head that
    only moved; the record's own file is no roadmap folder of the pull request."""
    (h0, h1, h2), trees = record_commits(tmp_path)
    assert trees[(h1, "TauCetiRoadmap/Foo")] == trees[(h2, "TauCetiRoadmap/Foo")]
    paths = ("TauCetiRoadmap/Foo/README.md", (f"{RECORDS}/Foo-0a1b2c3d.toml", "ADDED"))
    job = review_job(41, 1, 905, h1, "done", owner="alice-example", folder="Foo")
    gh = ContentGH([node(905, h2, author="alice-example", paths=paths, labels=["ai-found-no-errors"])],
                   files=verdict_file(job, "accepted", h1), trees=trees)
    out, board = sync_reviews(gh, [job])
    assert out == [f"#905: ai-found-no-errors kept (the roadmap folders at {h2[:7]} are those of {h1[:7]}, whose "
                   "acceptance stands: the head only moved, no review filed)"]
    assert gh.writes == [] and created(board) == []
    assert intake.review_plan({"files": [{"path": p, "change": "modified"} if isinstance(p, str) else
                                         {"path": p[0], "change": "added"} for p in paths]}, example_config(), set()) \
        == ({"Foo": "modified"}, "")
    # A label the move took off is put back, with no review.
    gh = ContentGH([node(905, h2, author="alice-example", paths=paths)], files=verdict_file(job, "accepted", h1),
                   trees=trees)
    out, board = sync_reviews(gh, [job])
    assert gh.writes == [("POST", f"repos/{REPO}/issues/905/labels", {"labels": ["ai-found-no-errors"]})]
    assert created(board) == []
    # The acceptance of h1 was itself carried from h0 by small repairs (`carry_accept`): it still carries to h2.
    first = review_job(40, 1, 905, h0, "done", owner="alice-example", folder="Foo")
    carried = {905: [{"id": 1, "body": "Applied the P3 repairs.\n\n" + replies.carried_marker(h0, h1, "w1"),
                      "user": {"login": "alice-example"}}]}
    small = {(h0, h1): [{"filename": "TauCetiRoadmap/Foo/README.md", "additions": 1, "deletions": 1}]}
    gh = ContentGH([node(905, h2, author="alice-example", paths=paths, labels=["ai-found-no-errors"])],
                   files=verdict_file(first, "accepted", h0), comments=carried, compares=small, trees=trees)
    out, board = sync_reviews(gh, [first], carry_accept=True)
    assert out[0].startswith("#905: ai-found-no-errors kept") and gh.writes == [] and created(board) == []
    # Off (`carry_unchanged = false`), the head's own reviews alone count: the label goes and the folder is reviewed.
    gh = ContentGH([node(905, h2, author="alice-example", paths=paths, labels=["ai-found-no-errors"])],
                   files=verdict_file(job, "accepted", h1), trees=trees)
    out, board = sync_reviews(gh, [job], carry_unchanged=False, carry_unchanged_folders=False)
    assert out[0] == "#905: ai-found-no-errors removed (head moved)" and created(board) == [("PRREVIEW-Foo~2", "Foo")]


def test_a_carried_record_across_a_push_that_also_adds_the_record_carries(tmp_path):
    """A reply that records small repairs pushed TOGETHER with the pull request's own record file (`from` h0, `head`
    h2) carries the acceptance of h0: the record the span adds is no file outside the roadmap folders, and its lines
    do not count (`intake.folder_change_lines`). Another file outside them in the same span still carries nothing."""
    (h0, _h1, h2), trees = record_commits(tmp_path)
    first = review_job(40, 1, 905, h0, "done", owner="alice-example", folder="Foo")
    carried = {905: [{"id": 1, "body": replies.carried_marker(h0, h2, "w1"), "user": {"login": "alice-example"}}]}
    readme = {"filename": "TauCetiRoadmap/Foo/README.md", "status": "modified", "additions": 1, "deletions": 1}
    record = {"filename": f"{RECORDS}/Foo-0a1b2c3d.toml", "status": "added", "additions": 6, "deletions": 0}
    for files, kept in (([readme, record], True),
                        ([readme, record, {"filename": "lakefile.toml", "status": "modified", "additions": 1}], False)):
        gh = ContentGH([node(905, h2, author="alice-example", labels=["ai-found-no-errors"],
                             paths=("TauCetiRoadmap/Foo/README.md", (f"{RECORDS}/Foo-0a1b2c3d.toml", "ADDED")))],
                       files=verdict_file(first, "accepted", h0), comments=carried, compares={(h0, h2): files},
                       trees=trees, bases={h2: h0}, pulls={905: {"number": 905, "state": "open", "draft": False,
                                                                  "head": {"sha": h2}, "base": {"ref": "main"},
                                                                  "user": {"login": "alice-example"},
                                                                  "labels": [{"name": "ai-found-no-errors"}]}})
        out, board = sync_reviews(gh, [first], carry_accept=True)
        if kept:
            assert out[0].startswith("#905: ai-found-no-errors kept") and gh.writes == [] and created(board) == []
        else:
            assert out[0] == "#905: ai-found-no-errors removed (head moved)"
            assert created(board) == [("PRREVIEW-Foo~2", "Foo")]


# --- the review of 2026-12-20: what a pull request's tree can steer, and kinds nobody gave ------------------
#
# Each test below reproduces one finding of that review (F1 to F14) and fails on the code it reviewed.

def recommit(root, change_tree, message="the pull request's tree"):
    """`change_tree(root)` on the branch `pr`, committed; the new head (main checked out again)."""
    git(root, "checkout", "-q", "pr")
    change_tree(root)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", message)
    head = git(root, "rev-parse", "HEAD")
    git(root, "checkout", "-q", "main")
    return head


def elsewhere(tmp_path):
    """A directory outside every tree, holding a `scripts` folder and a file, as an operator's project might."""
    outside = tmp_path / "operators-project"
    (outside / "scripts" / "sub").mkdir(parents=True)
    (outside / "scripts" / "deploy.sh").write_text("#!/bin/sh\n")
    (outside / "scripts" / "sub" / "notes.txt").write_text("notes\n")
    (outside / "keep.txt").write_text("kept\n")
    return outside


def contents(directory):
    return sorted(p.relative_to(directory).as_posix() for p in directory.rglob("*"))


@pytest.mark.parametrize("merge", [True, False])
def test_f1_a_head_that_links_github_elsewhere_has_nothing_removed_there(tmp_path, fake, monkeypatch, merge):
    """F1: the scripts directory of the throwaway tree was removed with `shutil.rmtree`, which follows a link above
    it: `.github` a link to a directory elsewhere had that directory's `scripts` deleted, by the plain report (GitHub's
    merge commit) and the sweep (a merge made here), whoever the pull request's author."""
    outside = elsewhere(tmp_path)
    before = contents(outside)
    root, main, head = content(tmp_path)

    def link(r):
        shutil.rmtree(r / ".github")
        os.symlink(outside, r / ".github")
    head = recommit(root, link)
    ctx, _fork = hosted(tmp_path, monkeypatch, root, main, head, author="mallory-example", merge=merge)
    fake(changes("Alpha", 2))
    lines = []
    assert fprecords.report(ctx, 7, out=lines.append) == 1 and contents(outside) == before
    assert lines[1].startswith("fingerprints: 2 transitions") and fake.calls()          # main's check ran
    assert fprecords.sweep(ctx, [7], out=lines.append) == 1 and contents(outside) == before


def test_f2_an_own_record_that_is_a_link_is_neither_read_nor_written(tmp_path, fake, monkeypatch):
    """F2(a): the own record a link to a file elsewhere: the preview printed that file's text as the diff's lines, and
    `--yes` wrote the record into it. Now every entry point says what it found and touches nothing."""
    victim = tmp_path / "outside" / "victim.txt"
    victim.parent.mkdir()
    victim.write_text("PRECIOUS\n")
    root, main, head = content(tmp_path)
    head = recommit(root, lambda r: (r / RECORDS).mkdir(exist_ok=True) or os.symlink(victim, r / OWN))
    ctx, fork = hosted(tmp_path, monkeypatch, root, main, head, merge=False)
    fake(changes("Alpha", 2))
    said = (f"'{OWN}' is a symbolic link in the pull request's tree, not a record file: nothing is read or written "
            "through it, and what it should be is a person's decision")
    for run in (lambda out: fprecords.report(ctx, 7, out=out), lambda out: fprecords.record(ctx, 7, KINDS, out=out),
                lambda out: fprecords.record(ctx, 7, KINDS, write=True, out=out)):
        lines = []
        assert run(lines.append) == 1 and lines == [
            f"#7: head {head[:7]} into base {main[:7]} (merged here): {said}",
            f"note: links of the pull request's tree that leave it were removed before the check ran: '{OWN}'"]
    assert victim.read_text() == "PRECIOUS\n" and git(fork, "rev-parse", "refs/heads/fix-records") == head
    assert not any("PRECIOUS" in json.dumps(c) for c in fake.calls())


@pytest.mark.parametrize("target", ["dangling", "directory", "inside"])
def test_f2_a_link_of_any_kind_as_own_record_is_refused_not_raised(tmp_path, fake, target):
    """F2(c): a dangling link or a link to a directory raised out of `inspect`; a link to a file of the tree was read."""
    root, main, head = content(tmp_path)
    to = {"dangling": "/nonexistent/x", "directory": "/", "inside": "../../TauCetiRoadmap/Beta/README.md"}[target]
    head = recommit(root, lambda r: (r / RECORDS).mkdir(exist_ok=True) or os.symlink(to, r / OWN))
    fake(changes("Alpha", 2))
    insp = inspected(tmp_path, root, main, head)
    assert insp.blocked.startswith(f"'{OWN}' is a symbolic link in the pull request's tree") and fake.calls() == []


def test_f2_a_records_folder_that_is_a_link_gets_no_scratch_or_record_written_through_it(tmp_path, fake, monkeypatch):
    """F2(b): the records folder a link to a directory elsewhere: the plain report wrote the listing's scratch record
    there during its runs, and `--yes` left the record there."""
    outside = tmp_path / "outside-empty"
    outside.mkdir()
    root, main, head = content(tmp_path, landed="elsewhere/Landed.toml")

    def link(r):
        shutil.rmtree(r / RECORDS)
        os.symlink(outside, r / RECORDS)
    head = recommit(root, link)
    ctx, fork = hosted(tmp_path, monkeypatch, root, main, head, merge=False)
    fake(changes("Alpha", 12))                               # more than ten: the listing writes its scratch record
    kinds = bulk_kind("Alpha", changes("Alpha", 12), "editorial")
    for run in (lambda out: fprecords.report(ctx, 7, out=out), lambda out: fprecords.record(ctx, 7, kinds, out=out),
                lambda out: fprecords.record(ctx, 7, kinds, write=True, out=out)):
        lines = []
        assert run(lines.append) == 1 and lines[0].endswith(
            f"'{RECORDS}' is a symbolic link in the pull request's tree, not a folder: nothing is read or written "
            "through it, and what it should be is a person's decision")
        assert list(outside.iterdir()) == []
    assert fake.calls() == [] and git(fork, "rev-parse", "refs/heads/fix-records") == head


def test_f2_links_that_leave_the_tree_are_removed_before_the_check_reads_it(tmp_path, fake):
    """F2, by class: the check reads the tree's files where they stand; a README the pull request made a link to a
    file of the host would be read, and parts of it printed. Such links are removed first, and said; a link inside the
    tree stays."""
    secret = tmp_path / "host-file.md"
    secret.write_text("# host\n")

    def links(r):
        os.symlink(secret, r / "TauCetiRoadmap" / "Beta" / "Host.md")
        os.symlink("README.md", r / "TauCetiRoadmap" / "Beta" / "Same.md")
    root, main, head = content(tmp_path)
    head = recommit(root, links)
    fake(changes("Alpha", 1), look=["TauCetiRoadmap/Beta/Host.md", "TauCetiRoadmap/Beta/Same.md"])
    insp = inspected(tmp_path, root, main, head)
    assert fake.calls()[0]["look"] == {"TauCetiRoadmap/Beta/Host.md": [False, False],
                                       "TauCetiRoadmap/Beta/Same.md": [True, True]}
    assert insp.notes == ["links of the pull request's tree that leave it were removed before the check ran: "
                          "'TauCetiRoadmap/Beta/Host.md'"]


def test_f2_paths_are_written_and_read_only_inside_the_tree(tmp_path):
    tree, outside = tmp_path / "tree", tmp_path / "outside"
    (tree / "goals").mkdir(parents=True)
    outside.mkdir()
    os.symlink(outside, tree / "goals" / "fingerprint-changes")
    for bad in (f"{RECORDS}/A.toml", "../x", "/etc/x", "goals/./x"):
        with pytest.raises(fprecords.UnsafePath):
            fprecords.write_inside(tree, bad, b"x")
    assert list(outside.iterdir()) == []
    (tree / "goals" / "fingerprint-changes").unlink()
    fprecords.write_inside(tree, f"{RECORDS}/A.toml", b"[[section]]\n")
    assert fprecords.read_inside(tree, f"{RECORDS}/A.toml") == b"[[section]]\n"
    os.symlink(outside / "victim", tree / RECORDS / "B.toml")
    with pytest.raises(fprecords.UnsafePath, match="is a symbolic link"):
        fprecords.read_inside(tree, f"{RECORDS}/B.toml")
    assert fprecords.read_inside(tree, f"{RECORDS}/C.toml") is None


@pytest.mark.parametrize("name", ["*", "*.toml", "-dash.toml", "a b.toml", "sub/A.toml"])
def test_f3_an_own_record_whose_name_the_check_refuses_is_never_given_to_git(tmp_path, fake, monkeypatch, name):
    """F3: an own record literally named `*` was removed with `git rm -- <name>`, a glob: the commit also removed the
    folder's README (and, with one on main, main's record), and was pushed when the README was all main had."""
    root, main, head = content(tmp_path, own={f"{RECORDS}/{name}": entry(change("Alpha.1", 1), "editorial")},
                               landed="elsewhere/Landed.toml")
    ctx, fork = hosted(tmp_path, monkeypatch, root, main, head, merge=False)
    fake([])
    lines = []
    assert fprecords.record(ctx, 7, "", write=True, out=lines.append) == 1
    assert lines[0].endswith(f"{f'{RECORDS}/{name}'!r} is not a name the check takes for a record file "
                             f"({RECORDS}/NAME.toml, NAME of letters, digits, `.`, `_` and `-`): nothing is read or "
                             "written under it, and a person renames it")
    assert git(fork, "rev-parse", "refs/heads/fix-records") == head


def test_f3_a_commit_that_changes_more_than_the_record_is_not_pushed(tmp_path, fake, monkeypatch):
    """F3, the guard: whatever else goes wrong, the pushed commit changes the record's one path and nothing else."""
    root, main, head = content(tmp_path)
    ctx, fork = hosted(tmp_path, monkeypatch, root, main, head, merge=False)
    fake(changes("Alpha", 2))
    write = fprecords.write_inside

    def and_more(tree, relative, data):
        write(tree, relative, data)
        if Path(tree).parent.parent.name == "worktrees":         # (in the worktree of the push alone)
            git(tree, "rm", "-q", "--", fprecords.FOLDER_README)
    monkeypatch.setattr(fprecords, "write_inside", and_more)
    lines = []
    assert fprecords.record(ctx, 7, KINDS, write=True, out=lines.append) == 1
    assert lines[-1].startswith("#7: not pushed: the commit changes [") and fprecords.FOLDER_README in lines[-1]
    assert git(fork, "rev-parse", "refs/heads/fix-records") == head


def test_f4_conflicting_entries_of_one_transition_classify_nothing(tmp_path, fake, monkeypatch):
    """F4(a): two entries of the own record for one transition, `strengthened` then `editorial`, which the check reads as
    unclassified (and a problem): the worker read `editorial`, carried it, and pushed it."""
    cs = changes("Alpha", 2)
    root, main, head = content(tmp_path, own={OWN: entry(cs[0], "strengthened") + entry(cs[0], "editorial")})
    ctx, fork = hosted(tmp_path, monkeypatch, root, main, head, merge=False)
    fake(cs)
    insp = inspected(tmp_path, root, main, head)
    assert {t.key: t.state for t in insp.transitions} == {"Alpha.1": "unclassified", "Alpha.2": "unclassified"}
    lines = []
    assert fprecords.record(ctx, 7, entry(cs[1], "strengthened"), write=True, out=lines.append) == 1
    assert (f"dropped: [[section]] Alpha.1 {cs[0]['from']} → {cs[0]['to']}: classified both editorial and strengthened "
            "in the record, which the check reads as unclassified") in lines
    assert git(fork, "rev-parse", "refs/heads/fix-records") == head
    beta = changes("Beta", 2)
    both = "".join(f'[[roadmap]]\nroadmap = "Beta"\nkind = "{k}"\nfp_rule = 1\nsections = 2\ndigest = "{digest_of(beta)}"\n\n'
                   for k in ("strengthened", "editorial"))
    root, main, head = content(tmp_path / "bulk", own={OWN: both})
    fake(beta)
    insp = inspected(tmp_path / "bulk", root, main, head)
    assert {t.state for t in insp.transitions} == {"unclassified"} and not fprecords.own_entries(insp).roadmaps


STALE = "an entry this change adds classifies nothing in it:"


def test_f4_a_roadmap_entry_counts_only_on_the_digest_the_check_prints(tmp_path, fake, monkeypatch):
    """F4(b): a `[[roadmap]]` entry counted as matching when the check printed no "classifies nothing" line for it; with
    that sentence reworded, an entry made for two sections of Beta classified the third, and the record pushed it."""
    beta = changes("Beta", 3)
    own = {OWN: f'[[roadmap]]\nroadmap = "Beta"\nkind = "editorial"\nfp_rule = 1\nsections = 2\n'
                f'digest = "{digest_of(beta[:2])}"\nnote = "two typos"\n'}
    root, main, head = content(tmp_path, own=own)
    write(root, fprecords.SCRIPT, FAKE.read_text().replace(STALE, "an entry that this change adds classifies nothing:"))
    git(root, "commit", "-q", "-am", "main rewords a message of the check")
    main = git(root, "rev-parse", "HEAD")
    ctx, fork = hosted(tmp_path, monkeypatch, root, main, head, merge=False)
    fake(beta)
    lines = []
    assert fprecords.report(ctx, 7, out=lines.append) == 1 and "Beta: 3 transitions (3 unclassified)" in lines
    lines.clear()
    assert fprecords.record(ctx, 7, "", write=True, out=lines.append) == 1
    # (the reworded line is read as another problem of the record: no [[roadmap]] entry is carried then)
    assert "dropped: [[roadmap]] Beta: not carried while the check reports problems with the record other than " \
           "entries that classify nothing" in lines
    assert git(fork, "rev-parse", "refs/heads/fix-records") == head


def test_f4_output_not_read_in_full_carries_no_roadmap_entry_and_writes_nothing(tmp_path, fake):
    """F4, the hand-back's claim made true: a line this reader does not know, or a count that does not cross-check,
    carries nothing from a `[[roadmap]]` entry and lets nothing be written."""
    beta = changes("Beta", 2)
    own = {OWN: f'[[roadmap]]\nroadmap = "Beta"\nkind = "editorial"\nfp_rule = 1\nsections = 2\n'
                f'digest = "{digest_of(beta)}"\n'}
    root, main, head = content(tmp_path, own=own)
    fake(beta, extra="NOTICE: the summary below is reworded")
    with merged(tmp_path, root, main, head) as tree:
        insp = fprecords.inspect(tree)
        rec = fprecords.build(tree, insp, kinds_of(bulk_kind("Beta", beta, "editorial")))
    assert insp.incomplete[0] == "the check printed lines this reader does not know: NOTICE: the summary below is reworded"
    assert {t.state for t in insp.transitions} == {"unclassified"} and rec.text == ""
    assert rec.refused.startswith("the check's output was not read in full or did not cross-check (the check printed "
                                  "lines this reader does not know")
    fake(beta, shift={"editorial": 1})                    # the check counts one editorial more than its entries give
    with merged(tmp_path, root, main, head) as tree:
        insp = fprecords.inspect(tree)
        rec = fprecords.build(tree, insp, kinds_of(entry(beta[0], "editorial")))
    assert insp.own_mismatch == ("the record's kinds are not carried: the check, with that record in place, counts 3 "
                                 "editorial and 0 strengthened, not 2 and 0") and rec.text == ""
    assert {t.state for t in insp.transitions} == {"unclassified"} and "nothing is written" in rec.refused


@pytest.mark.parametrize("name", ["Alphé-1.toml", 'q"uote.toml', "tab\there.toml", "new\nline.toml"])
def test_f5_names_git_would_quote_are_read_as_git_stores_them(tmp_path, fake, name):
    """F5: `ls-tree` without `-z` quoted these names, and reading the quoted name raised out of `inspect`. (A name
    with a character that is not printable is refused before that, as any such path of the folders the check reads.)"""
    root, main, head = content(tmp_path, own={f"{RECORDS}/{name}": entry(change("Alpha.1", 1), "editorial")})
    fake(changes("Alpha", 1))
    assert fprecords.record_files(root, head) >= {f"{RECORDS}/{name}"}
    insp = inspected(tmp_path, root, main, head)
    why = "is not a name the check takes for a record file" if name.isprintable() else \
        "holds a character that is not printable"
    assert insp.own == [f"{RECORDS}/{name}"] and why in insp.blocked


def test_f6_values_of_the_wrong_type_are_dropped_and_failures_are_status_2(tmp_path, fake, monkeypatch, capsys):
    """F6: `key = ["a"]`, `roadmap = {a = 1}` raised `TypeError` out of `own_entries`; any other exception ended the
    command with a traceback and status 1, and stopped the sweep at that pull request."""
    t = fprecords.Transition("Alpha.1", "a" * 12, "b" * 12)
    insp = fprecords.Inspection(transitions=[t], fp_rule=1, own_record={
        "section": [{"key": ["a"], "from_fp": "a", "to_fp": "b", "fp_rule": 1, "kind": "editorial"}, "not a table"],
        "roadmap": [{"roadmap": {"a": 1}, "kind": "editorial", "fp_rule": 1, "sections": 1, "digest": "x"},
                    {"roadmap": "Alpha", "kind": "editorial", "fp_rule": 1, "sections": True, "digest": "x"}]})
    own = fprecords.own_entries(insp)
    assert not own.sections and not own.roadmaps and len(own.dropped) == 4
    root, main, head = content(tmp_path)
    ctx, _fork = hosted(tmp_path, monkeypatch, root, main, head)
    fake(changes("Alpha", 1))
    monkeypatch.setattr(cli, "_bot_context", lambda args, cfg, dry: ctx)
    real = fprecords.open_tree

    def odd(ctx, number, **kw):
        if number == 7:
            raise ValueError("an odd value")
        return real(ctx, 7, **kw)
    monkeypatch.setattr(fprecords, "open_tree", odd)
    assert cli.main(["--conf", EXAMPLE, "fingerprints", "--pr", "7"]) == 2
    assert capsys.readouterr().err == "fingerprints: the command failed: ValueError: an odd value\n"
    lines = []
    assert fprecords.sweep(ctx, [7, 8], out=lines.append) == 2
    assert lines[0] == "#7: not checked: ValueError: an odd value" and lines[1].startswith("#8: against ")


def test_f7_a_record_the_branch_already_holds_is_not_pushed_again(tmp_path, fake, monkeypatch):
    """F7: the same `--kinds --yes` run twice: the second wrote the same text, committed nothing, and failed with exit 2."""
    root, main, head = content(tmp_path)
    ctx, fork = hosted(tmp_path, monkeypatch, root, main, head, merge=False)
    fake(changes("Alpha", 2))
    assert fprecords.record(ctx, 7, KINDS, write=True, out=[].append) == 0
    new = git(fork, "rev-parse", "refs/heads/fix-records")
    origin = tmp_path / "origin.git"
    git(origin, "fetch", "-q", str(fork), "refs/heads/fix-records")
    git(origin, "update-ref", "refs/pull/7/head", new)
    ctx.gh.pulls[7]["head"]["sha"] = ctx.gh.status[7]["headRefOid"] = new
    lines = []
    assert fprecords.record(ctx, 7, KINDS, write=True, out=lines.append) == 0
    path = f"{RECORDS}/Alpha-{digest_of(changes('Alpha', 2))[:8]}.toml"
    assert lines[-1] == f"#7: nothing to push: {path} on the branch already reads so"
    assert git(fork, "rev-parse", "refs/heads/fix-records") == new


def test_f8_kinds_work_on_a_blobless_checkout_when_both_sides_changed_a_file(tmp_path, fake, monkeypatch):
    """F8: the command's checkout is a blobless partial clone; a merge reads the merge base's copy of every file both
    sides changed, which no checkout had fetched: `--kinds` failed with "unable to read blob object" on every run."""
    lines40 = [f"line {i}\n" for i in range(1, 41)]
    root = tmp_path / "content"
    subprocess.run(["git", "init", "-q", "-b", "main", str(root)], check=True)
    write(root, "TauCetiRoadmap/Alpha/README.md", "# Alpha\n\n" + "".join(lines40))
    write(root, fprecords.FOLDER_README, "# Fingerprint changes\n")
    write(root, fprecords.SCRIPT, FAKE.read_text())
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "main")
    first = git(root, "rev-parse", "HEAD")
    git(root, "checkout", "-q", "-b", "pr")
    write(root, "TauCetiRoadmap/Alpha/README.md", "# Alpha\n\n" + "".join(["line 1, the pull request's\n", *lines40[1:]]))
    git(root, "commit", "-q", "-am", "the top")
    head = git(root, "rev-parse", "HEAD")
    git(root, "checkout", "-q", "main")
    write(root, "TauCetiRoadmap/Alpha/README.md", "# Alpha\n\n" + "".join([*lines40[:-1], "line 40, main's\n"]))
    git(root, "commit", "-q", "-am", "the bottom")
    main = git(root, "rev-parse", "HEAD")
    ctx, _fork = hosted(tmp_path, monkeypatch, root, main, head, merge=False)
    git(tmp_path / "origin.git", "config", "uploadpack.allowfilter", "true")
    git(tmp_path / "origin.git", "config", "uploadpack.allowanysha1inwant", "true")
    origin, fork = tmp_path / "origin.git", tmp_path / "fork.git"
    monkeypatch.setattr(gitops, "url", lambda repo: "file://" + str({REPO: origin, FORK: fork}[repo]))
    fake(changes("Alpha", 2))
    lines = []
    assert fprecords.record(ctx, 7, KINDS, out=lines.append) == 0
    assert lines[0] == f"#7: record {RECORDS}/Alpha-{digest_of(changes('Alpha', 2))[:8]}.toml: 2 [[section]] entries"
    state = tmp_path / "state" / "fingerprints" / "content"
    assert git(state, "config", "--get", "remote.origin.promisor") == "true" and first != main


def test_f9_githubs_merge_commit_of_an_older_main_is_not_used(tmp_path, fake, monkeypatch):
    """F9: GitHub's merge commit was used whatever its first parent: with main moved since, the report read the older
    main and missed the conflict `--kinds` then found."""
    root, main, head = content(tmp_path)
    ctx, _fork = hosted(tmp_path, monkeypatch, root, main, head)
    write(root, "TauCetiRoadmap/Alpha/README.md", "# Alpha\n\nAlpha, revised on main.\n")
    git(root, "commit", "-q", "-am", "main revises Alpha too")
    moved = git(root, "rev-parse", "HEAD")
    git(tmp_path / "origin.git", "fetch", "-q", str(root), "+refs/heads/main:refs/heads/main")
    fake(changes("Alpha", 2))
    lines = []
    assert fprecords.report(ctx, 7, out=lines.append) == 1
    assert lines == [f"#7: head {head[:7]} into base {moved[:7]} (merged here): cannot be computed until the conflict "
                     "with main is resolved"]


def test_f10_a_run_reads_its_own_named_refs_never_fetch_head(tmp_path, fake, monkeypatch):
    """F10: the head and the merge were read from FETCH_HEAD, which a second run in the same checkout moves."""
    root, main, head = content(tmp_path)
    ctx, _fork = hosted(tmp_path, monkeypatch, root, main, head)
    real = gitops.git

    def meddling(cwd, *args, **kw):
        out = real(cwd, *args, **kw)
        if args[:1] == ("fetch",):          # another run's fetch lands in FETCH_HEAD meanwhile
            (Path(cwd) / ".git" / "FETCH_HEAD").write_text(f"{main}\t\tanother run\n")
        return out
    monkeypatch.setattr(gitops, "git", meddling)
    checkout = fprecords.content_checkout(ctx.cfg)
    got_head, merge, base = fprecords.fetch_pull(checkout, 7, "main")
    assert (got_head, base) == (head, main) and git(checkout, "rev-parse", f"{merge}^2") == head
    assert git(checkout, "rev-parse", "refs/fprecords/7/head") == head


def test_f11_a_problem_of_the_pull_request_is_status_1_and_said_as_its_own(tmp_path, fake, monkeypatch):
    """F11: a pull request that edits a record file main has was status 2 in the report (1 in the sweep), and the
    check's own `error:` (a goal of the pull request that does not resolve) was called a failure of the check itself."""
    root, main, head = content(tmp_path, head_files={LANDED: LANDED_TEXT + "# edited\n"})
    ctx, _fork = hosted(tmp_path, monkeypatch, root, main, head, merge=False)
    fake(changes("Alpha", 1))
    lines = []
    assert fprecords.report(ctx, 7, out=lines.append) == 1 and fprecords.sweep(ctx, [7], out=lines.append) == 1
    fake(changes("Alpha", 1), own_error="root Alpha: TauCetiRoadmap/Alpha/README.md defines no section or layer '9'")
    lines.clear()
    assert fprecords.report(ctx, 7, out=lines.append) == 1
    assert lines == [f"#7: head {head[:7]} into base {main[:7]} (merged here): the check stops with an error of its own: "
                     "\"root Alpha: TauCetiRoadmap/Alpha/README.md defines no section or layer '9'\""]
    assert fprecords.parse("", "error: x\n", 1).error == "x"


def test_f12_a_kinds_entry_names_one_transition_of_a_key(tmp_path, fake):
    """F12: a key can have two transitions; each entry of a kinds file names one, as the check's own suggested entries
    do (with `from_fp`, `to_fp`, `fp_rule`)."""
    a, b = change("Alpha.A", 12), {**change("Alpha.A", 40), "from": "1" * 12, "to": "2" * 12}
    root, main, head = content(tmp_path)
    fake([a, b])
    kinds = kinds_of(f'[[section]]\nkey = "Alpha.A"\nfrom_fp = "{b["from"]}"\nto_fp = "{b["to"]}"\nfp_rule = 1\n'
                     f'kind = "strengthened"\n\n[[section]]\nkey = "Alpha.A"\nfrom_fp = "{a["from"]}"\n'
                     f'to_fp = "{a["to"]}"\nkind = "editorial"\n')
    with merged(tmp_path, root, main, head) as tree:
        insp = fprecords.inspect(tree)
        assert fprecords.kinds_errors(kinds, insp.transitions) == []
        rec = fprecords.build(tree, insp, kinds)
    assert [(e["from_fp"], e["kind"]) for e in tomllib.loads(rec.text)["section"]] == [
        (b["from"], "strengthened"), (a["from"], "editorial")] and rec.check.ok
    pasted = (f'[[section]]\nkey = "Alpha.A"\nfrom_fp = "{a["from"]}"\nto_fp = "{a["to"]}"\nfp_rule = 1\n'
              f'kind = "{fprecords.PLACEHOLDER}"\n')
    assert fprecords.read_kinds(pasted)[1] == ["the kinds file, line 6: kind 'editorial or strengthened' is neither "
                                               "\"editorial\" nor \"strengthened\""]
    wrong = kinds_of(f'[[section]]\nkey = "Alpha.A"\nfrom_fp = "{a["from"]}"\nto_fp = "{"3" * 12}"\nkind = "editorial"\n'
                     f'\n[[section]]\nkey = "Alpha.A"\nfrom_fp = "{a["from"]}"\nto_fp = "{a["to"]}"\nfp_rule = 2\n'
                     'kind = "editorial"\n')
    assert fprecords.kinds_errors(wrong, insp.transitions) == [
        f"the kinds file, line 1: `Alpha.A` {a['from']} → {'3' * 12} is not a change of this pull request as it stands "
        "(its head or main moved since the report, or a record file main has classifies it): read the report again",
        "the kinds file, line 11: fp_rule 2 is not the check's rule (1) for `Alpha.A`"]


def test_f13_throwaway_trees_older_than_a_day_are_pruned(tmp_path, monkeypatch):
    """F13: `trees/` was never pruned: a run killed in the middle left its tree there for good."""
    monkeypatch.setenv("TAUCETI_PROJECT_STATE", str(tmp_path / "state"))
    cfg = example_config()
    trees = fprecords.workdir(cfg) / "trees"
    (trees / "fingerprint-check-old" / "content").mkdir(parents=True)
    (trees / "fingerprint-check-new").mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "kept").write_text("kept")
    os.symlink(outside, trees / "a-link")
    day = time.time() - fprecords.TREES_AGE - 60
    for name in ("fingerprint-check-old", "a-link"):
        os.utime(trees / name, (day, day), follow_symlinks=False)
    assert fprecords.prune_trees(cfg) == ["a-link", "fingerprint-check-old"]
    assert sorted(p.name for p in trees.iterdir()) == ["fingerprint-check-new"] and (outside / "kept").exists()


def test_f14_a_note_that_is_not_text_is_dropped_and_the_kind_carried(tmp_path, fake):
    """F14: a carried `note = 5` was written as it was, and the check then refused the record."""
    cs = changes("Alpha", 1)
    root, main, head = content(tmp_path, own={OWN: entry(cs[0], "editorial").replace('kind = "editorial"\n',
                                                                                      'kind = "editorial"\nnote = 5\n')})
    fake(cs)
    with merged(tmp_path, root, main, head) as tree:
        insp = fprecords.inspect(tree)
        rec = fprecords.build(tree, insp)
    assert tomllib.loads(rec.text)["section"] == [{"key": "Alpha.1", "from_fp": cs[0]["from"], "to_fp": cs[0]["to"],
                                                    "fp_rule": 1, "kind": "editorial"}]
    assert rec.dropped == [f"[[section]] Alpha.1 {cs[0]['from']} → {cs[0]['to']}: its note is not text: the kind is "
                           "carried, the note is not"] and not rec.refused and rec.check.ok
