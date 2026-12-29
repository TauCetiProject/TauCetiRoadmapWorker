"""The approval label and the content repository's `sections` check run (`deplabels.section_verdicts`): a red run is
from the last push, so the check is made again on the merge with main as it is, and only a merge that still fails
there loses the label. The scripts are stand-ins; every login and roadmap name here is invented."""

import time
from types import SimpleNamespace

import pytest

from tauceti_roadmap_worker import deplabels, fprecords, openroadmaps
from tauceti_roadmap_worker.gh import GHError

from .test_fprecords import OWN, changes, content, entry, fake, git  # noqa: F401 (fixture)
from .test_overlaps import DEPS, READY, build, named_writes, pytestmark  # noqa: F401 (needs git)

# Cites a roadmap by `Needs <Name>`: an error when the tree has no such folder.
SECTIONS = '''import pathlib, re, sys
if pathlib.Path("CRASH").exists():
    raise SystemExit("Traceback (most recent call last): no")
bad = [m for p in pathlib.Path("TauCetiRoadmap").glob("*/README.md") for m in re.findall(r"Needs (\\w+)", p.read_text())
       if not pathlib.Path("TauCetiRoadmap", m).is_dir()]
for name in bad:
    print(f"UNRESOLVED: x: {name} 1.1: no roadmap has that name")
print(f"check_sections: new: {len(bad)} UNRESOLVED; {len(bad)} errors.")
sys.exit(bool(bad))
'''
# What the fingerprint check prints when it stops at a record file it cannot use, before it counts anything.
EARLY = ("ERROR: goals/fingerprint-changes/Mine.toml: [[section]] #1: choose its kind: \"editorial\" or \"strengthened\"\n"
         "ERROR: goals/fingerprint-changes/Landed.toml: the change edits a record file abc has; a record file is never "
         "changed once it has landed\n\ncheck_fingerprint_changes: 7 sections change fingerprint against abc; none is "
         "read as classified until the record files are fixed.\n(2 s)\n")
MARKS = '''print("check_fingerprint_changes: 0 sections of 0 roadmaps change fingerprint against main: 0 editorial, "
      "0 strengthened, 0 unclassified; 0 problems with the record files.")
'''
MAIN = {"TauCetiRoadmap/Groups/README.md": "# Roadmap: groups\n", ".github/scripts/check_sections.py": SECTIONS,
        ".github/scripts/check_fingerprint_changes.py": MARKS}


def runs(*conclusions):
    """The check runs named `sections`, oldest first, and one of another name."""
    return [{"name": "sections", "conclusion": c, "completed_at": f"2026-12-0{i}T00:00:00Z"}
            for i, c in enumerate(conclusions, 1)] + [
           {"name": "build", "conclusion": "failure", "completed_at": "2026-12-09T00:00:00Z"}]


def with_checks(gh, checks, blip=False):
    """`gh` answering for the check runs of its pull requests' heads (`checks`: number -> `runs`)."""
    asked, real = [], gh.api
    of = {pr["headRefOid"]: checks[pr["number"]] for pr in gh.listed}

    def api(path, **kw):
        if "/check-runs?check_name=sections&" not in path:
            return real(path, **kw)
        asked.append(path)
        if blip:
            raise GHError("HTTP 502")
        return {"check_runs": of[path.split("/commits/")[1].split("/")[0]]}
    gh.api = api
    return asked


def world(tmp_path, monkeypatch, mains=(MAIN,)):
    def new(name, needs):
        return {f"TauCetiRoadmap/{name}/README.md": f"# Roadmap: {name}\n\nNeeds {needs}\n"}
    prs = [(81, "amy", 0, new("Kettle", "Teapot")),        # red, and still red: no such roadmap
           (82, "bea", 0, new("Saucer", "Groups")),        # red at its last push, resolved on main since
           (83, "cat", 0, new("Mug", "Teapot")),           # its newest run is green: not run here
           (84, "dot", 0, new("Jug", "Teapot"))]           # no run at all
    cfg, _index = build(tmp_path, monkeypatch, list(mains), prs)
    gh = build.gh
    for pr in gh.listed:
        pr["labels"]["nodes"] = [{"name": cfg.prreview.label}] + ([{"name": READY}] if pr["number"] == 81 else [])
    return cfg, gh, {81: runs("success", "failure"), 82: runs("failure"), 83: runs("failure", "success"), 84: []}


def test_a_red_section_check_is_made_again_on_the_merge_with_main(tmp_path, monkeypatch):
    cfg, gh, checks = world(tmp_path, monkeypatch)
    with_checks(gh, checks)
    seen, real = [], deplabels.section_verdict
    monkeypatch.setattr(deplabels, "section_verdict", lambda *a: seen.append(a[2]) or real(*a))
    out = deplabels.run(SimpleNamespace(cfg=cfg, gh=gh), DEPS, READY)
    assert sorted(seen) == [81, 82]
    assert named_writes(gh, READY) == [("DELETE", 81), ("POST", 82), ("POST", 83), ("POST", 84)]
    assert f"#81: {READY} removed (its section check fails on main (1 errors))" in out


@pytest.mark.parametrize("case", ["unread", "crash", "late", "off"])
def test_no_answer_and_no_setting(tmp_path, monkeypatch, case):
    mains = (MAIN, {"CRASH": "x"}) if case == "crash" else (MAIN,)
    cfg, gh, checks = world(tmp_path, monkeypatch, mains)
    asked = with_checks(gh, checks, blip=case == "unread")
    if case == "late":
        monkeypatch.setattr(deplabels, "CHECK_BUDGET", 0)
    if case == "off":
        cfg.prreview.approval_check = ""
    out = deplabels.run(SimpleNamespace(cfg=cfg, gh=gh), DEPS, READY)
    every = [("POST", 82), ("POST", 83), ("POST", 84)]      # (81 carries the label already)
    assert named_writes(gh, READY) == (every if case in ("unread", "off") else every[1:])
    if case == "unread":
        assert "sections check not read, so it holds nothing back: #81, #82, #83, #84" in out
    elif case == "off":
        assert asked == []
    else:
        why = {"crash": "its section check did not complete", "late": "its section check was not reached in this run"}[case]
        assert f"#81: {READY} left as it is ({why})" in out and f"#82: {READY} left as it is ({why})" in out


def test_a_record_behind_the_head_holds_the_label_back(tmp_path, monkeypatch, fake):  # noqa: F811
    cs = changes("Alpha", 2)
    root, _main, head = content(tmp_path, own={OWN: entry(cs[0], "editorial")})
    git(root, "checkout", "-q", "main")
    (root / ".github/scripts/check_sections.py").write_text('print("check_sections: new: 0 errors.")\n')
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "the section check")
    git(root, "update-ref", openroadmaps.pr_ref(7), head)
    monkeypatch.setattr(openroadmaps, "mirror", lambda state: root)
    work = tmp_path / "work"

    def verdict():
        return deplabels.section_verdict(tmp_path, "main", 7, work, time.monotonic() + 60)
    fake(cs)
    assert verdict() == (False, "its fingerprint record fails on main (1 changes unclassified, 0 problems with the "
                                "record)")
    fake(cs[:1])
    assert verdict() == (True, "")
    counts = {"unclassified": 0, "problems": 0, "moved": 1}
    monkeypatch.setattr(fprecords.MergedTree, "run",
                        lambda self: fprecords.FingerprintCheck(ran=True, returncode=1, counts=counts))
    assert verdict()[1].endswith("0 problems with the record, 1 items a goal moves to another line of their key)")
    monkeypatch.setattr(fprecords.MergedTree, "run", lambda self: fprecords.parse(EARLY, "", 1))
    assert verdict() == (False, "its fingerprint record cannot be read on main: the check stopped at an error in it")
