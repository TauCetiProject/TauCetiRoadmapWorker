"""A pull request's own fingerprint-change record is no change outside its roadmap folders: the predicate
(`fprecords.record_path`, `is_record_path`, `own_records_in`) and each place that asks it, the push gate, the
reviewer's outside check (and the red team's), carried acceptance and the review plan's tags-only folders, the
record of small repairs (`carry_minor`), a repair on a head that moved before or while it ran. Each place is shown
with the record alone and with another path beside it that still gets the old treatment, and a record file the
base has stays outside everywhere. Then the review step that reads the record's kinds, with its report present,
absent (`[prreview] fingerprint_report` off) and failed. Every repository name and login here is invented."""

import dataclasses
import re
import shlex
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from tauceti_roadmap_worker import config, fprecords, gates, intake, prompts
from tauceti_roadmap_worker.board import new_job
from tauceti_roadmap_worker.lanes import lane_for
from tauceti_roadmap_worker.lanes import base as lane_base
from tauceti_roadmap_worker.lanes import prreview as lane_prreview
from tauceti_roadmap_worker.lanes import redteam as lane_redteam
from tauceti_roadmap_worker.lanes.base import Workspace
from tauceti_roadmap_worker.paths import HERE, PROMPTS

from .fakes import example_config
from .test_checkout import needs_git
from .test_fprecords import LANDED_TEXT, change, changes, content, entry, fake  # noqa: F401 (fixture)
from .test_lane_dry_run import ctx as dry_ctx  # noqa: F401 (fixture)
from .test_prreview import (
    CORRECTION,
    FOO_DIR,
    FOO_PLAIN,
    TAGS,
    created,
    moving,
    pool_ctx,
    repair_setup,
    reviewed,
    reviewed_with,
    submitted_verdict,
    sync,
    tags_gh,
)
from .test_prreview import repair_agent as plain_repair_agent
from .test_sectiontags import tagged
from .test_submission_recovery import ROADMAP_BRANCH, hub, sh  # noqa: F401 (fixture)

RECORDS = fprecords.RECORDS
OWN = f"{RECORDS}/Clocks-11111111.toml"
LANDED = f"{RECORDS}/Landed-0a1b2c3d.toml"
FOO_RECORD = f"{RECORDS}/Foo-22222222.toml"
RECORD_TEXT = ('[[section]]\nkey = "Clocks.1.1"\nfrom_fp = "aaaaaaaaaaaa"\nto_fp = "bbbbbbbbbbbb"\nfp_rule = 1\n'
               'kind = "editorial"\n')


def git(cwd, *args):
    return subprocess.run(["git", "-C", str(cwd), "-c", "user.name=t", "-c", "user.email=t@t", *args], check=True,
                          capture_output=True, text=True).stdout


def commit(root: Path, files: dict, message: str) -> str:
    for rel, text in files.items():
        if text is None:
            git(root, "rm", "-q", rel)
            continue
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    git(root, "add", "-A")
    git(root, "commit", "-q", "--allow-empty", "-m", message)
    return git(root, "rev-parse", "HEAD").strip()


# --- the predicate ------------------------------------------------------------------------------------------

def raw(status: str, *paths: str, old: str = "100644", new: str = "100644") -> str:
    """One entry of `git diff --raw -z`."""
    return f":{old} {new} {'0' * 40} {'1' * 40} {status}\0" + "".join(f"{p}\0" for p in paths)


def test_a_record_is_a_regular_toml_directly_under_the_folder_under_a_name_the_check_takes_that_the_base_lacks():
    assert fprecords.record_path(OWN)
    for path in (fprecords.FOLDER_README, f"{RECORDS}/sub/Clocks.toml", f"{RECORDS}/Clocks.toml.orig",
                 f"{RECORDS}.toml", "goals/Clocks.toml", "TauCetiRoadmap/Clocks/README.md", f"x/{OWN}", f"{RECORDS}/",
                 f"{RECORDS}/not a name the check takes.toml", f"{RECORDS}/*.toml", f"{RECORDS}/-x.toml",
                 f"{RECORDS}/.toml", f"{RECORDS}/a\nb.toml", f"{RECORDS}/x'.toml"):
        assert not fprecords.record_path(path), path
    base = {fprecords.FOLDER_README, LANDED}
    assert fprecords.is_record_path(OWN, base) and not fprecords.is_record_path(LANDED, base)
    assert not fprecords.is_record_path("lakefile.toml", base)
    edited, gone = f"{RECORDS}/Clocks-edited.toml", f"{RECORDS}/Clocks-gone.toml"
    listing = "".join([
        raw("A", OWN, old="000000"), raw("M", edited), raw("D", gone, new="000000"),   # the pull request's own
        raw("M", LANDED), raw("D", LANDED, new="000000"),                              # the base's: never
        raw("R100", LANDED, f"{RECORDS}/Renamed.toml"),         # a rename or a copy names none, on either side
        raw("C080", OWN, f"{RECORDS}/Copy.toml"), raw("T", f"{RECORDS}/Typed.toml", new="120000"),
        raw("A", f"{RECORDS}/Link-1.toml", old="000000", new="120000"),                # a link: never
        raw("A", f"{RECORDS}/Sub-1.toml", old="000000", new="160000"),                 # a submodule: never
        raw("A", f"{RECORDS}/Exec-1.toml", old="000000", new="100755"),
        raw("A", f"{RECORDS}/sub/Deep.toml", old="000000"), raw("A", fprecords.FOLDER_README, old="000000"),
        raw("A", "lakefile.toml", old="000000")])
    assert fprecords.own_records_in(listing, base) == {OWN, edited, gone, f"{RECORDS}/Exec-1.toml"}


# --- the push gate ------------------------------------------------------------------------------------------

def gate_repo(tmp_path, branch: dict, main_after: dict | None = None) -> Path:
    """A content repository whose main holds the roadmap Widgets, the record folder's README and a record file
    that has landed; the branch `roadmap/clocks`, checked out, adds the roadmap Clocks and writes `branch`
    (path -> text, None: removed). `main_after`: what main commits after the branch left it."""
    root = tmp_path / "content"
    root.mkdir(parents=True)
    git(root, "init", "-q", "-b", "main")
    commit(root, {"TauCetiRoadmap/Widgets/README.md": "# Roadmap: widgets\n", "TauCetiRoadmap/Widgets/Suggested.lean":
                  "import Mathlib\n", fprecords.FOLDER_README: "# Fingerprint changes\n", LANDED: LANDED_TEXT}, "main")
    git(root, "checkout", "-q", "-b", "roadmap/clocks")
    commit(root, {"TauCetiRoadmap/Clocks/README.md": "# Roadmap: clocks\n\n## Layer 1: Clocks\n",
                  "TauCetiRoadmap/Clocks/Suggested.lean": "import Mathlib\n",
                  "TauCetiRoadmap/Clocks/metadata.toml": 'topic = "math.GR"\n', **branch}, "clocks")
    if main_after:
        git(root, "checkout", "-q", "main")
        commit(root, main_after, "main moves on")
        git(root, "checkout", "-q", "roadmap/clocks")
    return root


def outside(root: Path) -> list[str]:
    result = gates.run_gate(root, "Clocks", gates.GateOptions(project_base="main"), base="main")
    assert "git" not in result.details, result.details
    return result.details.get("outside-folder", [])


@needs_git
def test_the_gate_takes_the_pull_requests_own_record_as_no_change_outside_the_folder(tmp_path):
    assert outside(gate_repo(tmp_path, {OWN: RECORD_TEXT})) == []
    # a name the check would not take stays outside, where the gate and the reviewer see it
    name = f"{RECORDS}/not a name the check takes.toml"
    assert outside(gate_repo(tmp_path / "odd", {name: RECORD_TEXT})) == [name]


@needs_git
@pytest.mark.parametrize("branch,main_after,flagged", [
    # a commit that adds the record AND changes another path outside: that path is still a hit
    ({OWN: RECORD_TEXT, "lakefile.toml": "x\n"}, None, ["lakefile.toml"]),
    ({LANDED: LANDED_TEXT + "# edited\n"}, None, [LANDED]),                 # a record file the base has, edited
    ({LANDED: None}, None, [LANDED]),                                       # ... removed
    ({LANDED: None, f"{RECORDS}/Renamed.toml": LANDED_TEXT}, None, [LANDED, f"{RECORDS}/Renamed.toml"]),  # renamed
    ({f"{RECORDS}/sub/Clocks.toml": RECORD_TEXT}, None, [f"{RECORDS}/sub/Clocks.toml"]),          # not directly there
    ({fprecords.FOLDER_README: "# Fingerprint changes\n\nmore\n"}, None, [fprecords.FOLDER_README]),
    ({OWN: RECORD_TEXT}, {OWN: "# main took the name since\n"}, [OWN]),    # the base has it now
])
def test_any_other_path_and_a_record_file_the_base_has_stay_outside(tmp_path, branch, main_after, flagged):
    assert outside(gate_repo(tmp_path, branch, main_after)) == flagged


@needs_git
def test_a_repairs_gate_takes_the_record_its_pull_request_added_before_as_its_own_too(tmp_path):
    """A repair's gate diffs against the head it repaired, which has the record already; the record is still the
    pull request's own against the branch it merges into (`sections_base`), and a record file of that branch is
    not."""
    root = gate_repo(tmp_path, {OWN: RECORD_TEXT})
    reviewed_head = git(root, "rev-parse", "HEAD").strip()
    commit(root, {OWN: RECORD_TEXT + 'note = "refreshed"\n', LANDED: LANDED_TEXT + "# edited\n",
                  "TauCetiRoadmap/Clocks/README.md": "# Roadmap: clocks\n\nrepaired\n"}, "a repair")
    opts = dataclasses.replace(gates.GateOptions(), sections_base="main", project_base="main")
    result = gates.run_gate(root, "Clocks", opts, base=reviewed_head)
    assert result.details.get("outside-folder") == [LANDED]
    # A caller that names no other base: the head it diffs against has the record, which then counts outside.
    result = gates.run_gate(root, "Clocks", gates.GateOptions(project_base="main"), base=reviewed_head)
    assert result.details.get("outside-folder") == [OWN, LANDED]


@needs_git
def test_the_lanes_read_the_own_record_of_a_span_against_the_base_and_take_none_when_git_cannot_say(tmp_path):
    root = gate_repo(tmp_path, {OWN: RECORD_TEXT})
    added = git(root, "rev-parse", "HEAD").strip()
    edited = commit(root, {OWN: RECORD_TEXT + 'note = "x"\n', "TauCetiRoadmap/Clocks/README.md": "# Clocks\n"}, "edit")

    def own(*listing, tip=edited):
        return lane_base.own_record_files(root, "main", tip, *listing, project="main")
    assert own("diff", "--raw", "-z", "-M", "main...HEAD") == {OWN}
    assert own("diff", "--raw", "-z", "-M", added, edited) == {OWN}             # edited after it was added
    assert own("log", "--format=", "--raw", "-z", "-M", "--no-merges", f"{added}..{edited}", "--not", "main") == {OWN}
    # main lands a record of its own and the branch merges main: that file is the base's, not the pull request's
    git(root, "checkout", "-q", "main")
    commit(root, {f"{RECORDS}/Other-33333333.toml": RECORD_TEXT}, "another pull request lands")
    git(root, "checkout", "-q", "roadmap/clocks")
    git(root, "merge", "-q", "--no-edit", "main")
    merged = git(root, "rev-parse", "HEAD").strip()
    assert own("diff", "--raw", "-z", "-M", edited, merged, tip=merged) == set()
    assert own("diff", "--raw", "-z", "-M", "no-such-commit", merged, tip=merged) == set()
    assert lane_base.own_record_files(root, "no-such-branch", merged, "diff", "--raw", "-z", "main...HEAD",
                                      project="main") == set()
    assert lane_base.own_record_files(root, "main", merged, "diff", "--raw", "-z", "main...HEAD",
                                      project="no-such-branch") == set()            # the project branch unread


# --- the reviewer's outside check -----------------------------------------------------------------------------

def push_files(tmp_path, rh, files: dict, refs=(ROADMAP_BRANCH,), name="other") -> str:
    """A commit that writes `files` on the pull request's branch, pushed to each of `refs`."""
    other = tmp_path / name
    if not other.exists():
        sh(tmp_path, "clone", "-q", "-b", ROADMAP_BRANCH, str(rh.content), str(other))
    sh(other, "pull", "-q", "origin", ROADMAP_BRANCH)
    for rel, text in files.items():
        (other / rel).parent.mkdir(parents=True, exist_ok=True)
        (other / rel).write_text(text)
    sh(other, "add", "-A")
    sh(other, "commit", "-q", "-m", "a change of the branch")
    for ref in refs:
        sh(other, "push", "-q", "-f", "origin", f"HEAD:refs/heads/{ref}")
    return sh(other, "rev-parse", "HEAD")


def prepared(rh, job, ctx):
    job.inputs["head"] = rh.head(905)
    lane = lane_for(job)
    ws = lane.prepare(job, ctx)
    return lane, ws, {**lane.common_values(job, ctx, ws), **lane.values(job, ctx, ws)}


def listed(values) -> str:
    return subprocess.run(shlex.split(values["OUTSIDE_CHECK"]), capture_output=True, text=True, check=True).stdout


@needs_git
def test_the_reviewers_outside_check_leaves_the_own_record_out_and_the_brief_names_it(hub, monkeypatch, tmp_path):  # noqa: F811
    rh, _head, job = repair_setup(hub, monkeypatch, tmp_path)
    push_files(tmp_path, rh, {FOO_RECORD: RECORD_TEXT, "lakefile.toml": "x\n"})
    ctx = pool_ctx(rh)
    _lane, ws, values = prepared(rh, job, ctx)
    assert ws.extra["records"] == [FOO_RECORD]
    assert values["OUTSIDE_CHECK"].endswith(f"':(exclude,literal)TauCetiRoadmap/Foo' ':(exclude,literal){FOO_RECORD}'")
    shown = listed(values)
    assert "lakefile.toml" in shown and "fingerprint-changes" not in shown     # the other path is still listed
    files = " ".join(values["FILES"].split())
    names = ws.scratch / lane_prreview.OWN_RECORDS
    assert ("The pull request also adds a file under `goals/fingerprint-changes/`, its fingerprint-change record "
            "(the kind of each change it makes to the fingerprint of a unit its base has), named in "
            f"`{names}` (data): it is its own, not a change outside the folder, and the outside check below leaves "
            "it out. You never write or edit it.") in files and FOO_RECORD not in files      # its name is data
    assert f'- "{FOO_RECORD}"' in names.read_text()
    text = prompts.render("prreview", values)
    assert "fingerprint-change record" in text and f"':(exclude,literal){FOO_RECORD}'" in text


@needs_git
def test_a_record_file_the_base_has_is_listed_as_any_other_change(hub, monkeypatch, tmp_path):  # noqa: F811
    rh, _head, job = repair_setup(hub, monkeypatch, tmp_path)
    push_files(tmp_path, rh, {FOO_RECORD: RECORD_TEXT}, refs=(ROADMAP_BRANCH, "main"))      # it has landed on main
    push_files(tmp_path, rh, {FOO_RECORD: RECORD_TEXT + "# edited\n"})
    ctx = pool_ctx(rh)
    _lane, ws, values = prepared(rh, job, ctx)
    assert ws.extra["records"] == [] and "fingerprint-change record" not in values["FILES"]
    assert values["OUTSIDE_CHECK"].endswith("-- . ':(exclude,literal)TauCetiRoadmap/Foo'")
    assert FOO_RECORD in listed(values)


@needs_git
def test_the_change_set_names_the_own_record_apart_from_the_files_changed_outside(tmp_path):
    root = gate_repo(tmp_path, {})
    previous = git(root, "rev-parse", "HEAD").strip()
    head = commit(root, {OWN: RECORD_TEXT, "lakefile.toml": "x\n", "TauCetiRoadmap/Clocks/README.md": "# Clocks\n"}, "c")
    text, _lines = lane_prreview.change_set(root, previous, head, "TauCetiRoadmap/Clocks", 100, records=[OWN])
    tail = text.split("## Files changed outside the folder\n\n", 1)[1]
    assert tail == ("- `lakefile.toml`\n\nThe pull request's fingerprint-change record, its own and no change outside "
                    f"the folder, changed too: `{OWN}`.\n")
    plain, _lines = lane_prreview.change_set(root, previous, head, "TauCetiRoadmap/Clocks", 100)
    assert plain.split("## Files changed outside the folder\n\n", 1)[1] == f"- `{OWN}`\n- `lakefile.toml`\n"


@needs_git
def test_the_red_teams_outside_check_leaves_the_own_record_out_and_its_policy_names_it(tmp_path):
    root = gate_repo(tmp_path, {OWN: RECORD_TEXT, "lakefile.toml": "x\n"})
    git(root, "update-ref", "refs/remotes/origin/main", "main")
    cfg = example_config()
    job = new_job("RT-Clocks~1a", inputs={"pr": 5})
    ws = Workspace(job_dir=tmp_path / "job", scratch=tmp_path / "scratch", board=tmp_path / "board",
                   content=root, workdir=root, report=tmp_path / "report.md", branch="b",
                   extra={"pr": 5, "head": "c" * 40, "folder": root / "TauCetiRoadmap" / "Clocks"})
    ctx = SimpleNamespace(cfg=cfg, agent="claude")
    values = lane_redteam.RedTeamLane().values(job, ctx, ws)
    assert values["OUTSIDE_CHECK"].endswith(f"':(exclude,literal)TauCetiRoadmap/Clocks' ':(exclude,literal){OWN}'")
    assert values["OUTSIDE_RECORD"] == (", and its fingerprint-change record (one file under "
                                        "`goals/fingerprint-changes/`), which that command leaves out")
    shown = listed(values)
    assert "lakefile.toml" in shown and "fingerprint-changes" not in shown
    text = prompts.render("redteam", {**{k: f"<{k}>" for k in prompts.placeholders("redteam")}, **values})
    assert ("shows what the pull request\n   changes), and its fingerprint-change record (one file under "
            "`goals/fingerprint-changes/`), which that command leaves out; no pull-request numbers") in text
    # Without a record of its own, the policy reads as it did.
    plain = gate_repo(tmp_path / "plain", {"lakefile.toml": "x\n"})
    git(plain, "update-ref", "refs/remotes/origin/main", "main")
    values = lane_redteam.RedTeamLane().values(job, ctx, dataclasses.replace(ws, workdir=plain))
    assert values["OUTSIDE_RECORD"] == "" and values["OUTSIDE_CHECK"].endswith(
        "-- . ':(exclude,literal)TauCetiRoadmap/Clocks'")


# --- carried acceptance and the review plan -----------------------------------------------------------------

MERGE_BASE = "d" * 40


class CompareGH:
    """GitHub for `folder_change_lines`: the pull request's base branch (`pulls/N`: main), the comparison of two
    commits (`files`), the merge base of the later one with main (`MERGE_BASE`), and the folders' entries
    (`prbatch.folder_entries`): at the later commit the files listed (a file with a `mode` field has that mode,
    every other a regular file's), at main and at the merge base the record folder's README and the files of
    `base` (path -> mode)."""

    def __init__(self, files, base=None):
        self.files = files
        self.base = {fprecords.FOLDER_README: 0o100644, LANDED: 0o100644} if base is None else base

    def api(self, path, paginate=False):
        if re.fullmatch(r"repos/[^/]+/[^/]+/pulls/\d+", path):
            return {"number": 7, "base": {"ref": "main"}}
        if "/compare/main..." in path:
            return {"merge_base_commit": {"sha": MERGE_BASE}}
        return {"files": [{k: v for k, v in f.items() if k != "mode"} for f in self.files]}

    def graphql(self, query, **variables):
        asked = re.findall(r'(m\d+): object\(expression: "([^":]+):([^"]*)"\)', query)

        def entries(rev, folder):
            if rev in ("main", MERGE_BASE):
                return [{"name": path.rpartition("/")[2], "mode": mode} for path, mode in self.base.items()
                        if path.rpartition("/")[0] == folder]
            return [{"name": f["filename"].rpartition("/")[2], "mode": f.get("mode", 0o100644)} for f in self.files
                    if f["filename"].rpartition("/")[0] == folder]
        return {"repository": {alias: {"entries": entries(rev, folder)} for alias, rev, folder in asked}}


README_CHANGE = {"filename": "TauCetiRoadmap/Foo/README.md", "status": "modified", "additions": 2, "deletions": 1}
RECORD_ADDED = {"filename": FOO_RECORD, "status": "added", "additions": 6, "deletions": 0}


def lines_between(*files, base=None, number=7):
    ctx = SimpleNamespace(gh=CompareGH(list(files), base=base), cfg=example_config())
    return intake.folder_change_lines(ctx, "example-org/roadmaps", "a" * 40, "b" * 40, ["Foo"], "TauCetiRoadmap",
                                      number)


def test_the_lines_carried_across_a_span_leave_the_record_it_adds_out():
    assert lines_between(README_CHANGE, RECORD_ADDED) == 3
    assert lines_between(RECORD_ADDED) == 0


@pytest.mark.parametrize("other", [
    {"filename": "lakefile.toml", "status": "modified", "additions": 1},                  # another path outside
    {**RECORD_ADDED, "status": "modified"},              # a record file the earlier head had: whose, GitHub's
    {**RECORD_ADDED, "status": "removed"},               # listing cannot say, so it counts outside
    {**RECORD_ADDED, "status": "renamed", "previous_filename": f"{RECORDS}/Landed-0a1b2c3d.toml"},
    {**RECORD_ADDED, "status": "copied", "previous_filename": f"{RECORDS}/Landed-0a1b2c3d.toml"},
    {**RECORD_ADDED, "filename": f"{RECORDS}/sub/Foo.toml"},
    {**RECORD_ADDED, "filename": fprecords.FOLDER_README},
])
def test_a_span_with_any_other_change_outside_carries_nothing(other):
    assert lines_between(README_CHANGE, RECORD_ADDED, other) is None


def test_a_folder_changed_in_its_section_tags_alone_beside_the_own_record_is_not_reviewed():
    out, fake_board = sync(tags_gh(tagged(FOO_PLAIN), paths=(f"{FOO_DIR}/README.md", (FOO_RECORD, "ADDED"))), **TAGS)
    assert out == ["#12: tags only: 1 roadmap folder"] and fake_board.created == []


@pytest.mark.parametrize("record", [(FOO_RECORD, "MODIFIED"), (FOO_RECORD, "RENAMED"), (FOO_RECORD, "DELETED"),
                                    (f"{RECORDS}/sub/Foo.toml", "ADDED")])
def test_tags_beside_another_change_outside_are_reviewed_and_nothing_is_read(record):
    for paths in ((f"{FOO_DIR}/README.md", (FOO_RECORD, "ADDED"), ("lakefile.toml", "MODIFIED")),
                  (f"{FOO_DIR}/README.md", record)):
        gh = tags_gh(tagged(FOO_PLAIN), paths=paths)
        out, fake_board = sync(gh, **TAGS)
        assert created(fake_board) == [("PRREVIEW-Foo~1", "Foo")] and gh.base_reads == 0 and gh.layout_queries == 0


# --- the record of small repairs, and a repair on a head that moved -----------------------------------------

def repair_agent(monkeypatch, files: dict):
    """The repair agent: it rewrites Foo's README, writes `files` beside it, and commits."""
    def run_agent(self, ctx, ws, brief, label="", model=""):
        (ws.workdir / "TauCetiRoadmap" / "Foo" / "README.md").write_text("# Foo\n\nFor every odd prime p.\n")
        for rel, text in files.items():
            (ws.workdir / rel).parent.mkdir(parents=True, exist_ok=True)
            (ws.workdir / rel).write_text(text)
        sh(ws.workdir, "add", "-A")
        sh(ws.workdir, "commit", "-q", "-m", "Foo: small corrections")
        (ws.job_dir / lane_prreview.REPAIR_REPORT).write_text(
            "## H01 (AI review PRREVIEW-Foo~2) — applied\nThe page is given.\n")
        return SimpleNamespace(exit_code=0, limited=False, seconds=1.0, timed_out=False)
    monkeypatch.setattr(lane_prreview.PRReviewLane, "run_agent", run_agent)


@needs_git
@pytest.mark.parametrize("files,outside_too", [({FOO_RECORD: RECORD_TEXT}, False),
                                               ({FOO_RECORD: RECORD_TEXT, "lakefile.toml": "x\n"}, True)])
def test_small_corrections_pushed_with_the_own_record_settle_the_folder(hub, monkeypatch, tmp_path, files,  # noqa: F811
                                                                         outside_too):
    rh, head, job = repair_setup(hub, monkeypatch, tmp_path)
    repair_agent(monkeypatch, files)
    ctx = pool_ctx(rh)
    ctx.cfg.prreview.carry_minor = True
    lane = lane_for(job)
    ws = reviewed_with(lane, job, ctx, head, CORRECTION, 0, status="accepted")
    result = lane.deliver(job, ctx, ws)
    new = rh.head(905)
    assert result.status == "submitted" and new != head, result.detail
    carried = submitted_verdict(lane, job, ctx, ws)["carried"]
    assert carried == {"from": head, "head": new, "findings": 1, "lines": carried["lines"], "folders": ["Foo"],
                       "corrections": True, **({"outside": True} if outside_too else {})}


def moved_with(tmp_path, rh, files: dict):
    """The pull request's branch gains one commit that writes `files`, after the review and before its repair."""
    push_files(tmp_path, rh, files, name="mover")


@needs_git
def test_a_repair_goes_on_over_a_head_that_only_gained_the_own_record(hub, monkeypatch, tmp_path):  # noqa: F811
    rh, head, job = repair_setup(hub, monkeypatch, tmp_path)
    plain_repair_agent(monkeypatch, [])
    ctx = pool_ctx(rh)
    lane = lane_for(job)
    ws = reviewed(lane, job, ctx, head)
    moved_with(tmp_path, rh, {FOO_RECORD: RECORD_TEXT})             # the author records the kinds meanwhile
    result = lane.deliver(job, ctx, ws)
    new = rh.head(905)
    onto = sh(rh.content, "rev-parse", f"{new}^")
    assert result.status == "submitted", result.detail
    assert onto != head and sh(rh.content, "rev-parse", f"{onto}^") == head
    assert f"repaired at {new[:7]} on top of {onto[:7]} and answered the review" in result.detail
    assert sh(rh.content, "show", f"{new}:{FOO_RECORD}") == RECORD_TEXT.strip()


@needs_git
@pytest.mark.parametrize("files", [{FOO_RECORD: RECORD_TEXT, "lake-manifest.json": "{}\n"},
                                   {f"{RECORDS}/README.md": "# Fingerprint changes\n"},
                                   {f"{RECORDS}/sub/Foo.toml": RECORD_TEXT}])
def test_no_repair_is_made_over_a_head_that_gained_the_record_and_another_change_outside(
        hub, monkeypatch, tmp_path, files):  # noqa: F811
    rh, head, job = repair_setup(hub, monkeypatch, tmp_path)
    monkeypatch.setattr(lane_prreview.PRReviewLane, "run_agent", lambda *a, **k: pytest.fail("the repair agent ran"))
    ctx = pool_ctx(rh)
    lane = lane_for(job)
    ws = reviewed(lane, job, ctx, head)
    moved_with(tmp_path, rh, files)
    result = lane.deliver(job, ctx, ws)
    moved = rh.head(905)
    assert (f"; repair not pushed: the pull request moved from {head[:7]} to {moved[:7]} before the repair started; "
            "no repair was made") in result.detail


@needs_git
def test_no_repair_is_made_over_a_head_that_edited_a_record_file_the_base_has(hub, monkeypatch, tmp_path):  # noqa: F811
    rh, _head, job = repair_setup(hub, monkeypatch, tmp_path)
    push_files(tmp_path, rh, {FOO_RECORD: RECORD_TEXT}, refs=(ROADMAP_BRANCH, "main"))      # it has landed on main
    job.inputs["head"] = head = rh.head(905)
    monkeypatch.setattr(lane_prreview.PRReviewLane, "run_agent", lambda *a, **k: pytest.fail("the repair agent ran"))
    ctx = pool_ctx(rh)
    lane = lane_for(job)
    ws = reviewed(lane, job, ctx, head)
    moved_with(tmp_path, rh, {FOO_RECORD: RECORD_TEXT + "# edited\n"})
    result = lane.deliver(job, ctx, ws)
    assert f"to {rh.head(905)[:7]} before the repair started; no repair was made" in result.detail


@needs_git
def test_a_repair_is_carried_onto_a_head_that_gained_the_own_record_while_it_ran(hub, monkeypatch, tmp_path):  # noqa: F811
    rh, head, job = repair_setup(hub, monkeypatch, tmp_path)
    plain_repair_agent(monkeypatch, [])
    moving(monkeypatch, tmp_path, rh, FOO_RECORD, RECORD_TEXT)
    ctx = pool_ctx(rh)
    lane = lane_for(job)
    result = lane.deliver(job, ctx, reviewed(lane, job, ctx, head))
    new = rh.head(905)
    onto = sh(rh.content, "rev-parse", f"{new}^")
    assert result.status == "submitted", result.detail
    assert onto != head and sh(rh.content, "rev-parse", f"{onto}^") == head
    assert sh(rh.content, "diff", "--name-only", onto, new).split() == ["TauCetiRoadmap/Foo/README.md"]
    assert f"repaired at {new[:7]} on top of {onto[:7]} and answered the review" in result.detail


@needs_git
def test_a_repair_is_not_carried_onto_a_head_that_gained_the_record_and_another_change_outside(
        hub, monkeypatch, tmp_path):  # noqa: F811
    rh, head, job = repair_setup(hub, monkeypatch, tmp_path)
    plain_repair_agent(monkeypatch, [])
    inner = lane_prreview.PRReviewLane.run_agent

    def run_agent(self, ctx, ws, brief, label="", model=""):
        out = inner(self, ctx, ws, brief, label)
        if not (tmp_path / "mover").exists():
            moved_with(tmp_path, rh, {FOO_RECORD: RECORD_TEXT, "lake-manifest.json": "{}\n"})
        return out
    monkeypatch.setattr(lane_prreview.PRReviewLane, "run_agent", run_agent)
    ctx = pool_ctx(rh)
    lane = lane_for(job)
    result = lane.deliver(job, ctx, reviewed(lane, job, ctx, head))
    moved = rh.head(905)
    assert f"; repair not pushed: the pull request moved from {head[:7]} to {moved[:7]} while the fix ran" in result.detail
    assert sh(rh.content, "rev-parse", f"{moved}^") == head and len(rh.comments[905]) == 1


# --- the review reads the kinds -------------------------------------------------------------------------------

def step_ws(tmp_path, root, head, folder="Alpha"):
    git(root, "update-ref", "refs/remotes/origin/main", "main")
    job = new_job(f"PRREVIEW-{folder}~1", inputs={"pr": 7, "head": head, "owner": "carol-example", "name": folder,
                                                   "folder": folder})
    ws = Workspace(job_dir=tmp_path / "job", scratch=tmp_path / "scratch", board=tmp_path / "board", content=root,
                   workdir=root, report=tmp_path / "report.md", branch="b", extra={"pr": 7, "head": head})
    for d in (ws.job_dir, ws.scratch):
        d.mkdir(parents=True, exist_ok=True)
    ctx = SimpleNamespace(cfg=example_config(), dry_run=False, state=tmp_path / "state")
    return job, ws, ctx


def step_of(tmp_path, root, head, folder="Alpha"):
    job, ws, ctx = step_ws(tmp_path, root, head, folder)
    return lane_for(job).fingerprint_step(job, ctx, ws, "origin/main"), ws


def brief_with(step: str) -> str:
    values = {k: f"<{k}>" for k in prompts.placeholders("prreview")}
    return prompts.render("prreview", {**values, "FINGERPRINT_STEP": step})


OWN_ALPHA = f"{RECORDS}/Alpha-11111111.toml"


@needs_git
def test_the_review_gets_the_folders_kinds_and_a_step_that_reads_them(tmp_path, fake):  # noqa: F811
    cs = [*changes("Alpha", 3), change("Beta.1", 1)]
    cs[2]["remark"] = "“Old” → “New”"
    own = {OWN_ALPHA: entry(cs[0], "editorial", "a citation renumbered") + entry(cs[1], "strengthened")}
    root, _main, head = content(tmp_path, own=own)
    fake(cs)
    step, ws = step_of(tmp_path, root, head)
    report = ws.scratch / lane_prreview.FINGERPRINTS
    assert step == lane_prreview.FINGERPRINT_STEP.format(report=report, base="main", pr=7)
    text = report.read_text()
    assert text.startswith("# Fingerprint changes of pull request #7 (data)\n")
    assert f"The pull request's record file: `{OWN_ALPHA}`." in text and "## `TauCetiRoadmap/Alpha/`" in text
    rows = [line for line in text.splitlines() if line.startswith("- `")]
    assert rows == [
        f"- `Alpha.1`: the record says editorial; the check reads editorial: fp `{cs[0]['from']}` → `{cs[0]['to']}`, "
        'README line 1 (own text); note: "a citation renumbered"',
        f"- `Alpha.2`: the record says strengthened; the check reads strengthened: fp `{cs[1]['from']}` → "
        f"`{cs[1]['to']}`, README line 2 (own text)",
        f"- `Alpha.3`: the record says nothing; the check reads unclassified: fp `{cs[2]['from']}` → `{cs[2]['to']}`, "
        'README line 3 (own text); the id now names another section: "“Old” → “New”"']     # Beta's is not this folder's
    # The brief: step 6 ends with it, step 7 follows.
    brief = brief_with(step)
    assert (f"   not raised at all.\n   Then the fingerprint changes: `{report}` (data) is the worker's fingerprint "
            "report") in brief
    assert ("You never write or edit the record.\n7. **Headline theorems and padding.**") in brief
    words = " ".join(brief.split())
    assert "`tauceti-roadmap fingerprints --pr 7 --kinds FILE`" in words and "the kind is a finding (P2:" in words
    # One report a job: an attempt at the same head and base reads it from the job folder.
    runs = len(fake.calls())
    assert step_of(tmp_path, root, head)[0] == step and len(fake.calls()) == runs
    # Without a change of this folder's units: one line, and nothing to read.
    gamma, ws = step_of(tmp_path / "gamma", root, head, folder="Gamma")
    assert gamma == lane_prreview.FINGERPRINT_NONE.format(report=ws.scratch / lane_prreview.FINGERPRINTS)
    assert "finds no unit of\n   this folder whose fingerprint the pull request changes" in gamma
    assert "No unit of this folder changes fingerprint" in (ws.scratch / lane_prreview.FINGERPRINTS).read_text()


@needs_git
def test_the_step_says_when_the_report_could_not_be_made_and_the_review_goes_on(tmp_path, fake, monkeypatch):  # noqa: F811
    root, _main, head = content(tmp_path)
    fake(changes("Alpha", 1), crash=True)
    step, ws = step_of(tmp_path, root, head)
    assert step == lane_prreview.FINGERPRINT_MISSING.format(why=lane_prreview.FINGERPRINT_WHY["failure"])
    assert "boom" not in step and "`## Not verifiable`" in step and "you never write or edit it." in step
    assert not (ws.job_dir / lane_prreview.FINGERPRINT_RECORD).exists()       # a failed check is made again
    brief = brief_with(step)
    assert "not raised at all.\n   Then the fingerprint changes: the worker's fingerprint report could not be made" in brief
    # A trusted branch without the check, and a merge that conflicts: said, and kept for the job.
    plain, _m, plain_head = content(tmp_path / "plain", main_script=False)
    unavailable, ws = step_of(tmp_path / "plain", plain, plain_head)
    assert unavailable == lane_prreview.FINGERPRINT_MISSING.format(why=lane_prreview.FINGERPRINT_WHY["unavailable"])
    assert (ws.job_dir / lane_prreview.FINGERPRINT_RECORD).exists()
    runs = len(fake.calls())
    commit(root, {"TauCetiRoadmap/Alpha/README.md": "# Alpha\n\nAlpha, revised on main.\n"}, "main revises Alpha too")
    conflict, ws = step_of(tmp_path / "conflict", root, head)
    assert conflict == lane_prreview.FINGERPRINT_MISSING.format(why=lane_prreview.FINGERPRINT_WHY["conflict"])
    assert len(fake.calls()) == runs and (ws.job_dir / lane_prreview.FINGERPRINT_RECORD).exists()
    # Whatever goes wrong in it, the step is the one line.
    monkeypatch.setattr(fprecords, "inspect", lambda tree, deadline=None: (_ for _ in ()).throw(KeyError("odd")))
    assert step_of(tmp_path / "again", root, head)[0] == lane_prreview.FINGERPRINT_MISSING.format(
        why=lane_prreview.FINGERPRINT_WHY["error"])


@needs_git
def test_with_the_switch_off_there_is_no_report_and_no_step(tmp_path, fake):  # noqa: F811
    root, _main, head = content(tmp_path)
    fake(changes("Alpha", 1))
    job, ws, ctx = step_ws(tmp_path, root, head)
    ctx.cfg.prreview.fingerprint_report = False
    assert lane_for(job).fingerprint_step(job, ctx, ws, "origin/main") == "" and fake.calls() == []
    assert not (ws.scratch / lane_prreview.FINGERPRINTS).exists()
    brief = brief_with("")
    assert "   not raised at all.\n7. **Headline theorems and padding.**" in brief and "fingerprint report" not in brief


def test_the_switch_is_on_by_default_and_read_from_the_board_configuration():
    assert config.PRReview().fingerprint_report is True and example_config().prreview.fingerprint_report is True
    text = (HERE / "tauceti-roadmap.toml.example").read_text()
    off = config.parse(text.replace("statement_hygiene = true", "statement_hygiene = true\nfingerprint_report = false"),
                       "conf.toml")
    assert off.prreview.fingerprint_report is False and off.warnings == []
    with pytest.raises(config.ConfigError, match="prreview.fingerprint_report: expected bool"):
        config.parse(text.replace("statement_hygiene = true", "statement_hygiene = true\nfingerprint_report = 1"), "x")


def test_without_the_report_and_the_record_the_briefs_read_as_their_templates_without_the_slots(tmp_path):
    """The two slots, empty (no report: the switch off; no record of the pull request's own), leave the review's and
    the red team's briefs as they read without them, byte for byte."""
    root = tmp_path / "prompts"
    shutil.copytree(PROMPTS, root)
    for path in root.rglob("*.md"):
        text = path.read_text(encoding="utf-8")
        path.write_text(text.replace("__FINGERPRINT_STEP__", "").replace("__OUTSIDE_RECORD__", ""), encoding="utf-8")
    for lane, slot in (("prreview", "FINGERPRINT_STEP"), ("redteam", "OUTSIDE_RECORD")):
        assert slot in prompts.placeholders(lane) and slot not in prompts.placeholders(lane, root)
        values = {k: f"<{k}>" for k in prompts.placeholders(lane)}
        assert prompts.render(lane, {**values, slot: ""}) == prompts.render(lane, values, root=root), lane


def test_the_brief_gives_no_step_with_the_switch_off_whatever_the_workspace_holds(dry_ctx):  # noqa: F811
    job = new_job("PRREVIEW-Foo~1", inputs={"pr": 905, "head": "abc1234" + "0" * 33, "owner": "carol", "name": "Foo"})
    job.number = 7
    lane = lane_for(job)
    ws = lane.prepare(job, dry_ctx)
    on = lane.values(job, dry_ctx, ws)["FINGERPRINT_STEP"]
    assert on == lane_prreview.FINGERPRINT_MISSING.format(why="not computed in a dry run")
    dry_ctx.cfg.prreview.fingerprint_report = False
    assert lane.values(job, dry_ctx, ws)["FINGERPRINT_STEP"] == ""

