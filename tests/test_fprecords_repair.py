"""The pull request's fingerprint-change record after a review's repair (`fprecords.repair_units`,
`repair_template`, `repair_kinds`; `PRReviewLane.follow_record`): the units the repair changed are listed, the
repair agent gives each its kind, and the worker writes the record from those kinds and the ones it carries. The
check is the stand-in of `test_fprecords`. Every repository name and login here is invented."""

import json
import subprocess
import tomllib
from types import SimpleNamespace

import pytest

from tauceti_roadmap_worker import config, fprecords
from tauceti_roadmap_worker.lanes import lane_for
from tauceti_roadmap_worker.lanes import prreview as lane_prreview
from tauceti_roadmap_worker.lanes.base import LaneError
from tauceti_roadmap_worker.paths import HERE

from .fakes import example_config
from .test_checkout import needs_git
from .test_fprecords import (  # noqa: F401 (fixture)
    OWN, bulk_kind, change, changes, content, digest_of, entry, fake, git, merged, write,
)
from .test_fprecords_classes import roadmap_entry
from .test_fprecords_outside import FOO_RECORD, RECORD_TEXT, plain_repair_agent, step_ws
from .test_prreview import CORRECTION, moving, pool_ctx, repair_agent, repair_setup, reviewed, reviewed_with
from .test_submission_recovery import hub, sh  # noqa: F401 (fixture)

README = "TauCetiRoadmap/Alpha/README.md"
EXAMPLE = HERE / "tauceti-roadmap.toml.example"


def moved(c, to="f" * 12):
    """The transition `c` after a repair changed its unit again: another fingerprint at the head."""
    return {**c, "to": to}


def repaired(root, head, text="# Alpha\n\nAlpha, revised and repaired.\n"):
    """A repair's commit on the head: the README of Alpha changed again."""
    git(root, "checkout", "-q", "--detach", head)
    write(root, README, text)
    git(root, "commit", "-q", "-am", "repair")
    return git(root, "rev-parse", "HEAD")


def filled(template: str, kinds: dict[str, str], notes: dict[str, str] | None = None) -> str:
    """The template with each key's entry given its kind (and note), as the agent fills it."""
    out, key = [], ""
    for line in template.splitlines():
        if line.startswith("key = "):
            key = line.split('"')[1]
        if line == 'kind = ""' and key in kinds:
            line = f'kind = "{kinds[key]}"'
            if notes and key in notes:
                line += f'\nnote = "{notes[key]}"'
        out.append(line)
    return "\n".join(out) + "\n"


# --- which units, which kinds -------------------------------------------------------------------------

@needs_git
def test_the_units_a_repair_changed_are_asked_and_the_others_keep_their_kind(tmp_path, fake):  # noqa: F811
    """Alpha.1 has an entry of its own, Alpha.2 and Alpha.3 one for the roadmap's set. The repair changes
    Alpha.1, Alpha.3 and Alpha.4 (which the pull request had left alone): those three are asked of the agent,
    and Alpha.2, whose change is the one the record classified, keeps its kind."""
    cs = changes("Alpha", 3)
    own = {OWN: entry(cs[0], "strengthened", "the hypothesis on p is added")
           + roadmap_entry("Alpha", "editorial", 2, digest_of(cs[1:3]), "only wording")}
    root, main, head = content(tmp_path, own=own)
    fake(cs)
    with merged(tmp_path, root, main, head) as tree:
        first = fprecords.inspect(tree)
    assert [(t.key, t.state) for t in first.transitions] == [
        ("Alpha.1", "strengthened"), ("Alpha.2", "editorial"), ("Alpha.3", "editorial")]
    before = fprecords.units_of(first, README)
    assert before[0] == {"key": "Alpha.1", "from_fp": cs[0]["from"], "to_fp": cs[0]["to"], "state": "strengthened",
                         "note": "the hypothesis on p is added"}
    assert before[1]["note"] == before[2]["note"] == "only wording"
    assert fprecords.units_of(first, "TauCetiRoadmap/Beta/README.md") == []
    after = [moved(cs[0]), cs[1], moved(cs[2], "e" * 12), change("Alpha.4", 4)]
    new = repaired(root, head)
    fake(after)
    with merged(tmp_path, root, main, new) as tree:
        insp = fprecords.inspect(tree)
        assert [t.key for t in insp.unclassified] == ["Alpha.1", "Alpha.2", "Alpha.3", "Alpha.4"]
        asked, same = fprecords.repair_units(insp, README, before)
        assert [t.key for t in asked] == ["Alpha.1", "Alpha.3", "Alpha.4"]
        assert same == {("Alpha.2", cs[1]["from"], cs[1]["to"]): ("editorial", "only wording")}
        assert fprecords.repair_units(insp, "TauCetiRoadmap/Beta/README.md", before) == ([], {})
        assert fprecords.repair_units(insp, README, None) == (insp.unclassified, {})      # nothing kept: all are new
        template = fprecords.repair_template(7, insp, asked, before)
        assert f'head = "{new}"' in template and template.count("[[section]]") == 3 and template.count('kind = ""') == 3
        assert "# before the repair the record called this unit: strengthened" in template
        assert "# before the repair the record called this unit: editorial" in template
        assert "# before the repair this unit had no change for the pull request's record to classify" in template
        assert "hypothesis on p" not in template and "only wording" not in template      # no text of the pull request
        # As written, the template is refused: an empty kind is no kind.
        _kinds, errors = fprecords.repair_kinds(template, asked, same, before)
        assert len(errors) == 3 and all("kind is empty" in e for e in errors)
        text = filled(template, {"Alpha.1": "strengthened", "Alpha.3": "strengthened", "Alpha.4": "editorial"},
                      {"Alpha.4": "a locator"})
        kinds, errors = fprecords.repair_kinds(text, asked, same, before)
        assert errors == []
        # A kind that is the one the record gave before keeps that entry's note; another kind does not.
        assert kinds.transitions[("Alpha.1", cs[0]["from"], "f" * 12)][:2] == ("strengthened", "the hypothesis on p is added")
        assert kinds.transitions[("Alpha.3", cs[2]["from"], "e" * 12)][:2] == ("strengthened", "")
        assert kinds.transitions[("Alpha.2", cs[1]["from"], cs[1]["to"])][:2] == ("editorial", "only wording")
        rec = fprecords.build(tree, insp, kinds, partial=True)
    assert not rec.refused and rec.path == OWN and rec.remaining == []
    record = tomllib.loads(rec.text)
    assert "roadmap" not in record
    assert [(e["key"], e["to_fp"], e["kind"], e.get("note", "")) for e in record["section"]] == [
        ("Alpha.1", "f" * 12, "strengthened", "the hypothesis on p is added"),
        ("Alpha.2", cs[1]["to"], "editorial", "only wording"),
        ("Alpha.3", "e" * 12, "strengthened", ""),
        ("Alpha.4", after[3]["to"], "editorial", "a locator")]
    assert rec.check.counts["unclassified"] == 0 and rec.check.problems == []


@needs_git
def test_kinds_for_other_changes_or_for_too_few_are_refused(tmp_path, fake):  # noqa: F811
    """Alpha.3 has no entry at the head reviewed: the repair changes it too, and it stays as the review found it."""
    cs = changes("Alpha", 3)
    root, main, head = content(tmp_path, own={OWN: entry(cs[0], "editorial") + entry(cs[1], "editorial")})
    fake(cs)
    with merged(tmp_path, root, main, head) as tree:
        before = fprecords.units_of(fprecords.inspect(tree), README)
    assert [u["state"] for u in before] == ["editorial", "editorial", "unclassified"]
    new = repaired(root, head)
    fake([moved(cs[0]), moved(cs[1], "e" * 12), moved(cs[2], "d" * 12)])
    with merged(tmp_path, root, main, new) as tree:
        insp = fprecords.inspect(tree)
    asked, same = fprecords.repair_units(insp, README, before)
    assert [t.key for t in asked] == ["Alpha.1", "Alpha.2"] and same == {}
    template = fprecords.repair_template(7, insp, asked, before)
    both = filled(template, {"Alpha.1": "editorial", "Alpha.2": "editorial"})
    assert fprecords.repair_kinds(both, asked, same, before)[1] == []
    # An entry for a change that was not asked about (here: the stale one), an entry left out, a roadmap's entry.
    stale = both + entry(cs[0], "editorial")
    assert fprecords.repair_kinds(stale, asked, same, before)[1] == [
        f"the kinds file, line {stale.splitlines().index('[[section]]', 12) + 1}: 'Alpha.1' {cs[0]['from']} → "
        f"{cs[0]['to']} is not a change the repair was asked about"]
    one = both[:both.index("[[section]]", both.index("[[section]]") + 1)]
    assert fprecords.repair_kinds(one, asked, same, before)[1] == [
        f"the kinds file: no entry for 'Alpha.2' {cs[1]['from']} → {'e' * 12}"]
    bulk = both + bulk_kind("Alpha", cs[:2], "editorial")
    assert fprecords.repair_kinds(bulk, asked, same, before)[1][0].startswith(
        "the kinds file: it gives [[roadmap]] entries (Alpha)")


# --- the lane: the record follows the repair -----------------------------------------------------------

def repair_ws(tmp_path, root, head):
    """The review job of Alpha at `head`, its fingerprint report made and kept, and a board checkout."""
    job, ws, ctx = step_ws(tmp_path, root, head)
    ctx.operator, ctx.model = "alice-example", "model-a"
    ws.extra.update(on_base=True, base_ref="main")
    subprocess.run(["git", "init", "-q", "-b", "main", str(ws.board)], check=True)
    write(ws.board, "README.md", "# board\n")
    git(ws.board, "add", "-A")
    git(ws.board, "commit", "-q", "-m", "board")
    lane = lane_for(job)
    assert lane.fingerprint_step(job, ctx, ws, "origin/main").startswith("\n   Then the fingerprint changes: `")
    git(root, "checkout", "-q", "--detach", head)           # the job's worktree is at the head reviewed
    return lane, job, ws, ctx


def kinds_agent(lane, monkeypatch, ws, kinds=None, briefs=None, also=None, result=None):
    """The repair agent's further run: it fills the kinds file in (`kinds`: key -> kind), or does `also`."""
    def run_agent(ctx, ws_, brief, label="", model=""):
        if briefs is not None:
            briefs.append((label, model, brief))
        path = ws.scratch / lane_prreview.REPAIR_KINDS
        if kinds is not None:
            path.write_text(filled(path.read_text(), kinds))
        if also:
            also()
        return result or SimpleNamespace(limited=False, exit_code=0)
    monkeypatch.setattr(lane, "run_agent", run_agent)


@needs_git
def test_the_record_follows_a_repair_with_the_agents_kind(tmp_path, fake, monkeypatch):  # noqa: F811
    cs = changes("Alpha", 1)
    root, _main, head = content(tmp_path, own={OWN: entry(cs[0], "strengthened", "the hypothesis on p is added")})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    kept = json.loads((ws.job_dir / lane_prreview.FINGERPRINT_RECORD).read_text())
    assert kept["units"] == [{"key": "Alpha.1", "from_fp": cs[0]["from"], "to_fp": cs[0]["to"], "state": "strengthened",
                              "note": "the hypothesis on p is added"}]
    new = repaired(root, head)
    fake([moved(cs[0])])
    briefs = []
    kinds_agent(lane, monkeypatch, ws, {"Alpha.1": "strengthened"}, briefs)
    ctx.cfg.prreview.repair_models = {"model-a": "model-b"}
    lane.follow_record(job, ctx, ws, head)
    tip = git(root, "rev-parse", "HEAD")
    assert tip != new and git(root, "rev-parse", "HEAD~1") == new
    assert git(root, "diff", "--name-only", new, tip) == OWN and git(root, "status", "--short") == ""
    assert git(root, "log", "-1", "--format=%s") == lane_prreview.RECORD_MESSAGE
    record = tomllib.loads((root / OWN).read_text())
    assert [(e["key"], e["from_fp"], e["to_fp"], e["kind"], e["note"]) for e in record["section"]] == [
        ("Alpha.1", cs[0]["from"], "f" * 12, "strengthened", "the hypothesis on p is added")]
    said = (ws.job_dir / lane_prreview.REPAIR_RECORD).read_text().strip()
    assert said == lane_prreview.record_line(ws) == (
        f"The pull request's fingerprint record follows this repair (`{OWN}`): 1 unit of `TauCetiRoadmap/Alpha/` "
        "whose text the repair changed is classified again (1 strengthened; the kinds are the repair agent's, each "
        "for the whole change from `main`).")
    # One run, on the repair's model, whose brief names the kinds file, the base and the unit's files.
    [(label, model, brief)] = briefs
    assert (label, model) == ("repair-kinds", "model-b")
    assert f"`{ws.scratch / lane_prreview.REPAIR_KINDS}` lists the 1 such unit:" in brief
    assert f"`git show {git(root, 'rev-parse', 'main')}:{README}`" in brief and f"at `{new[:7]}`" in brief
    assert (ws.job_dir / "brief-repair-kinds.md").read_text() == brief
    assert list((ws.job_dir / "fingerprint-repair").iterdir()) == []


@needs_git
@pytest.mark.parametrize("case", ["empty", "touched", "limited", "raises"])
def test_a_record_that_cannot_follow_is_left_and_the_reply_says_so(tmp_path, fake, monkeypatch, case):  # noqa: F811
    cs = changes("Alpha", 1)
    text = entry(cs[0], "editorial")
    root, _main, head = content(tmp_path, own={OWN: text})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    new = repaired(root, head)
    fake([moved(cs[0])])

    def touch():
        write(root, README, "# Alpha\n\nAlpha, changed by the kinds run.\n")

    def boom():
        raise LaneError("the session changed model")
    kinds_agent(lane, monkeypatch, ws, kinds=None if case == "empty" else {"Alpha.1": "editorial"},
                also={"touched": touch, "raises": boom}.get(case),
                result=SimpleNamespace(limited=True, exit_code=0) if case == "limited" else None)
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD") == new and git(root, "status", "--short") == ""
    assert (root / OWN).read_text() == text
    why = lane_prreview.RECORD_WHY[{"empty": "kinds", "touched": "touched", "limited": "agent", "raises": "agent"}[case]]
    assert lane_prreview.record_line(ws) == (
        "This repair changed 1 unit of `TauCetiRoadmap/Alpha/` whose change the pull request's fingerprint record "
        f"classified, and the record was not brought up to date ({why}): "
        "`tauceti-roadmap fingerprints --pr 7 --kinds FILE` does it.")


@needs_git
def test_a_repair_that_changes_no_classified_unit_runs_no_agent_and_says_nothing(tmp_path, fake, monkeypatch):  # noqa: F811
    cs = changes("Alpha", 1)
    root, _main, head = content(tmp_path, own={OWN: entry(cs[0], "editorial")})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    briefs = []
    kinds_agent(lane, monkeypatch, ws, {}, briefs)
    # No repair commit: nothing is read.
    (ws.job_dir / lane_prreview.REPAIR_RECORD).write_text("a line an earlier attempt left\n")
    lane.follow_record(job, ctx, ws, head)
    assert lane_prreview.record_line(ws) == "" and fake.calls()[-1]["argv"]          # (the report's runs only)
    runs = len(fake.calls())
    # A repair whose change leaves every fingerprint as it was: the check runs, no agent does, nothing is said.
    new = repaired(root, head)
    lane.follow_record(job, ctx, ws, head)
    assert len(fake.calls()) > runs and briefs == [] and lane_prreview.record_line(ws) == ""
    assert git(root, "rev-parse", "HEAD") == new
    # Off, or without the units the review keeps, or for a roadmap the base does not have: not even the check.
    runs = len(fake.calls())
    fake([moved(cs[0])])
    ctx.cfg.prreview.repair_record = False
    lane.follow_record(job, ctx, ws, head)
    ctx.cfg.prreview.repair_record = True
    ws.extra["on_base"] = False
    lane.follow_record(job, ctx, ws, head)
    ws.extra["on_base"] = True
    kept = ws.job_dir / lane_prreview.FINGERPRINT_RECORD
    record = json.loads(kept.read_text())
    kept.write_text(json.dumps({k: v for k, v in record.items() if k != "units"}))
    lane.follow_record(job, ctx, ws, head)
    assert len(fake.calls()) == runs and briefs == [] and lane_prreview.record_line(ws) == ""


# --- the hook in the repair, and the setting -----------------------------------------------------------

@needs_git
def test_the_repair_runs_the_record_step_before_its_push_and_its_reply_carries_the_line(hub, monkeypatch, tmp_path):  # noqa: F811
    rh, head, job = repair_setup(hub, monkeypatch, tmp_path)
    repair_agent(monkeypatch, [], report="## H01 (AI review PRREVIEW-Foo~2) — applied\nThe page is given.\n")
    ctx = pool_ctx(rh)
    ctx.cfg.prreview.carry_minor = True
    lane = lane_for(job)
    calls = []

    def follow(job_, ctx_, ws_, since, given=None):
        calls.append((since, rh.head(905)))
        (ws_.job_dir / lane_prreview.REPAIR_RECORD).write_text("The pull request's fingerprint record follows (x).\n")
    monkeypatch.setattr(lane, "follow_record", follow)
    ws = reviewed_with(lane, job, ctx, head, CORRECTION, 0, status="accepted")
    result = lane.deliver(job, ctx, ws)
    assert result.status == "submitted" and rh.head(905) != head, result.detail
    assert calls == [(head, head)]                     # once, after the repair's checks and before anything is pushed
    assert sum("The pull request's fingerprint record follows (x)." in c["body"] for c in rh.comments[905]) == 1


# --- a repair that is carried onto a head that moved ---------------------------------------------------------
#
# The folders of one pull request are reviewed in parallel, and each repair may write the record. The commit
# that wrote it is not carried onto a head that moved (it would not apply on a record the move rewrote, and the
# repair would be thrown away with it): the record is written again there from the kinds kept, with no further run.

def test_kinds_kept_are_used_only_for_exactly_the_changes_asked_about():
    a, b = ("Alpha.1", "a" * 12, "b" * 12), ("Alpha.2", "c" * 12, "d" * 12)
    unit = {"key": a[0], "from_fp": a[1], "to_fp": a[2], "kind": "strengthened", "note": "the bound is sharper"}
    asked, same = [SimpleNamespace(transition=a)], {b: ("editorial", "a locator")}
    kinds = fprecords.kept_kinds([unit], asked, same)
    assert kinds.transitions == {a: ("strengthened", "the bound is sharper", 0), b: ("editorial", "a locator", 0)}
    assert kinds.head == "" and not kinds.roadmaps
    assert fprecords.kept_kinds([], [], same).transitions == {b: ("editorial", "a locator", 0)}
    for given in ([], [unit, unit], [{**unit, "to_fp": "e" * 12}], [{**unit, "kind": ""}], [{**unit, "kind": "minor"}],
                  [{**unit, "note": 3}], [unit, {**unit, "key": "Alpha.3"}], ["Alpha.1"], None, "x"):
        assert fprecords.kept_kinds(given, asked, same) is None
    assert fprecords.kept_kinds([unit], [], same) is None


@needs_git
def test_the_record_is_written_again_from_the_kinds_kept_with_no_further_run(tmp_path, fake, monkeypatch):  # noqa: F811
    cs = changes("Alpha", 1)
    root, _main, head = content(tmp_path, own={OWN: entry(cs[0], "editorial", "a locator")})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    new = repaired(root, head)
    fake([moved(cs[0])])
    kinds_agent(lane, monkeypatch, ws, {"Alpha.1": "strengthened"})
    lane.follow_record(job, ctx, ws, head)
    tip, text = git(root, "rev-parse", "HEAD"), (root / OWN).read_text()
    given = [{"key": "Alpha.1", "from_fp": cs[0]["from"], "to_fp": "f" * 12, "kind": "strengthened", "note": ""}]
    assert json.loads((ws.job_dir / lane_prreview.REPAIR_GIVEN).read_text()) == {"commit": tip, "given": given}
    assert lane_prreview.record_given(ws, tip) == given
    assert lane_prreview.record_given(ws, new) is None and lane_prreview.record_given(ws, "") is None
    said = lane_prreview.record_line(ws)
    # On the head the repair was carried onto (here the repair's own commit again), with the kinds kept.
    monkeypatch.setattr(lane, "run_agent", lambda *a, **k: pytest.fail("the agent ran again"))
    git(root, "reset", "-q", "--hard", new)
    lane.follow_record(job, ctx, ws, head, given)
    again = git(root, "rev-parse", "HEAD")
    assert again != new and git(root, "rev-parse", "HEAD~1") == new and git(root, "diff", "--name-only", new, again) == OWN
    assert (root / OWN).read_text() == text and lane_prreview.record_line(ws) == said
    assert lane_prreview.record_given(ws, again) == given       # (the same commit as `tip` when made in the same second)
    # Kinds kept for another change are not used: the record is left, and the reply says why.
    git(root, "reset", "-q", "--hard", new)
    lane.follow_record(job, ctx, ws, head, [{**given[0], "to_fp": "e" * 12}])
    assert git(root, "rev-parse", "HEAD") == new and git(root, "status", "--short") == ""
    assert not (ws.job_dir / lane_prreview.REPAIR_GIVEN).exists()
    assert lane_prreview.record_line(ws) == (
        "This repair changed 1 unit of `TauCetiRoadmap/Alpha/` whose change the pull request's fingerprint record "
        f"classified, and the record was not brought up to date ({lane_prreview.RECORD_WHY['moved']}): "
        "`tauceti-roadmap fingerprints --pr 7 --kinds FILE` does it.")


@needs_git
def test_a_carried_repair_leaves_the_records_commit_behind_and_writes_the_record_on_the_moved_head(
        hub, monkeypatch, tmp_path):  # noqa: F811
    rh, head, job = repair_setup(hub, monkeypatch, tmp_path)
    plain_repair_agent(monkeypatch, [])
    moving(monkeypatch, tmp_path, rh, FOO_RECORD, RECORD_TEXT)        # another folder's repair wrote the record meanwhile
    ctx = pool_ctx(rh)
    lane = lane_for(job)
    given = [{"key": "Foo.1", "from_fp": "a" * 12, "to_fp": "c" * 12, "kind": "editorial", "note": ""}]
    calls = []

    def follow(job_, ctx_, ws_, since, kept=None):
        wt = ws_.workdir
        found = (wt / FOO_RECORD).read_text() if (wt / FOO_RECORD).exists() else None
        calls.append((since, kept, sh(wt, "rev-parse", "HEAD"), found))
        (wt / FOO_RECORD).parent.mkdir(parents=True, exist_ok=True)
        (wt / FOO_RECORD).write_text((found or "") + f"# written by call {len(calls)}\n")
        sh(wt, "add", "-A")
        sh(wt, "commit", "-q", "-m", lane_prreview.RECORD_MESSAGE)
        (ws_.job_dir / lane_prreview.REPAIR_GIVEN).write_text(
            json.dumps({"commit": sh(wt, "rev-parse", "HEAD"), "given": given}))
        (ws_.job_dir / lane_prreview.REPAIR_RECORD).write_text(f"The record follows (call {len(calls)}).\n")
    monkeypatch.setattr(lane, "follow_record", follow)
    result = lane.deliver(job, ctx, reviewed(lane, job, ctx, head))
    assert result.status == "submitted", result.detail
    new = rh.head(905)
    repair, onto = sh(rh.content, "rev-parse", f"{new}~1"), sh(rh.content, "rev-parse", f"{new}~2")
    (since1, kept1, at1, found1), (since2, kept2, at2, found2) = calls
    # First after the repair's checks, on the head reviewed; then on the moved head, with the kinds kept, on top
    # of the repair alone: the first record commit was not carried, and the file there is the moved head's.
    assert (since1, kept1, found1) == (head, None, None) and sh(rh.content, "rev-parse", f"{onto}^") == head
    assert (since2, kept2, at2, found2) == (onto, given, repair, RECORD_TEXT)
    assert sh(rh.content, "diff", "--name-only", onto, repair).split() == ["TauCetiRoadmap/Foo/README.md"]
    assert sh(rh.content, "diff", "--name-only", repair, new).split() == [FOO_RECORD]
    assert sh(rh.content, "show", f"{new}:{FOO_RECORD}") == (RECORD_TEXT + "# written by call 2").strip()
    assert f"repaired at {new[:7]} on top of {onto[:7]} and answered the review" in result.detail
    bodies = [c["body"] for c in rh.comments[905]]
    assert sum("The record follows (call 2)." in b for b in bodies) == 1 and not any("(call 1)" in b for b in bodies)


def test_the_setting_is_on_by_default_and_takes_a_boolean():
    text = EXAMPLE.read_text(encoding="utf-8")
    assert config.PRReview().repair_record is True and example_config().prreview.repair_record is True
    off = config.parse(text.replace("statement_hygiene = true", "statement_hygiene = true\nrepair_record = false"), "x")
    assert off.prreview.repair_record is False and off.warnings == []
    with pytest.raises(config.ConfigError, match="prreview.repair_record: expected bool"):
        config.parse(text.replace("statement_hygiene = true", "statement_hygiene = true\nrepair_record = 1"), "x")
    guide = " ".join((HERE / "docs" / "OPERATORS.md").read_text(encoding="utf-8").split())
    assert "| `repair_record` | `true` |" in guide and "**The record follows a review's repair.**" in guide
