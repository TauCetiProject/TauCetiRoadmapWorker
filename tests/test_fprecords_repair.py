"""The pull request's fingerprint-change record after a review's repair (`fprecords.repair_units`,
`repair_template`, `repair_kinds`; `PRReviewLane.follow_record`): the units the repair changed are listed, the
repair agent gives each its kind, and the worker writes the record from those kinds and the ones it carries. The
check is the stand-in of `test_fprecords`. Every repository name and login here is invented."""

import dataclasses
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
        assert fprecords.repair_kinds(text, asked, same, before)[0].transitions[("Alpha.1", cs[0]["from"], "f" * 12)][1] == ""
        kinds, errors = fprecords.repair_kinds(text, asked, same, before, record=insp.own_record)
        assert errors == []
        # A kind that is the one the record gave before keeps that entry's note, as the record has it now;
        # another kind does not.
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


def unit(key, a, b, state="editorial", note=""):
    return {"key": key, "from_fp": a, "to_fp": b, "state": state, "note": note}


def test_a_kind_is_carried_only_for_the_same_change_while_the_record_still_gives_it():
    a, b, c = "a" * 12, "b" * 12, "c" * 12

    def left(key, said="editorial", to=b, frm=a, **more):
        return fprecords.Transition(key, frm, to, file=README, said=said, **more)
    before = [unit("Alpha.1", a, b), unit("Alpha.2", a, b, "strengthened", "a note"), unit("Alpha.3", a, b),
              unit("Alpha.4", a, b), unit("Alpha.5", a, b), unit("Alpha.6", a, b, fprecords.UNCLASSIFIED),
              unit("Alpha.7", a, b), unit("Alpha.8", a, b), unit("Alpha.8", a, c)]
    insp = fprecords.Inspection(transitions=[
        left("Alpha.1"),                                # the same change, and the record still says editorial
        left("Alpha.2", "strengthened"),
        left("Alpha.3", ""),                            # the repair removed its entry
        left("Alpha.4", "strengthened"),                # the repair gave its set another kind
        left("Alpha.5", fprecords.BOTH),
        left("Alpha.6"),                                # nothing classified it at the head reviewed
        left("Alpha.7", frm=c),                         # its fingerprint on the base moved
        left("Alpha.8"),                                # the review kept two units under the key
        left("Alpha.9", to=c), left("Alpha.9", to=b),   # a key the merge has twice
        left("Alpha.10", shared=(40,)),                 # a key its README gives two sections
        left("Alpha.11"),                               # a unit the pull request had left as the base has it
        left("Beta.1")])
    insp.transitions[-1].file = "TauCetiRoadmap/Beta/README.md"
    insp.own_record = {"section": [{"key": "Alpha.2", "from_fp": a, "to_fp": b, "kind": "strengthened", "note": "a note"}],
                       "roadmap": [{"roadmap": "Alpha", "kind": "editorial"}]}
    asked, same = fprecords.repair_units(insp, README, before)
    assert [t.key for t in asked] == ["Alpha.11"]
    assert same == {("Alpha.1", a, b): ("editorial", ""), ("Alpha.2", a, b): ("strengthened", "a note")}
    # A unit whose fingerprint at the head is another than the record classified is asked about, whatever the
    # record now says of it.
    insp = fprecords.Inspection(transitions=[left("Alpha.1", "", to=c), left("Alpha.3", to=c)])
    assert [t.key for t in fprecords.repair_units(insp, README, before)[0]] == ["Alpha.1", "Alpha.3"]


def test_the_entries_a_repair_left_with_nothing_to_classify():
    a, b = "a" * 12, "b" * 12
    stale = [(OWN, "section", "Alpha.1", a, b), (OWN, "roadmap", "Alpha", "d" * 64), (OWN, "section", "Beta.1", a, b),
             ("goals/fingerprint-changes/Other-22222222.toml", "section", "Alpha.2", a, b)]
    insp = fprecords.Inspection(own=[OWN], check=fprecords.FingerprintCheck(stale=stale))
    before = [unit("Alpha.1", a, b), "not a unit"]
    assert fprecords.repair_stale(insp, README, before, []) == stale[:2]
    # What was stale at the head reviewed is not the repair's doing; and without that list nothing is told apart.
    assert fprecords.repair_stale(insp, README, before, [list(stale[0]), ["x", 3]]) == [stale[1]]
    assert fprecords.repair_stale(insp, README, before, None) == []
    assert fprecords.repair_stale(insp, README, [], []) == [] and fprecords.repair_stale(insp, README, None, []) == []
    # The roadmap is also known by a unit it has now.
    insp.transitions = [fprecords.Transition("Beta.2", a, b, file="TauCetiRoadmap/Beta/README.md")]
    assert fprecords.repair_stale(insp, "TauCetiRoadmap/Beta/README.md", [], []) == [stale[2]]
    # An entry of a unit that is classified again is written anew, not removed; so is its roadmap's entry.
    assert fprecords.repair_stale(insp, README, before, [], [("Alpha.1", a, "c" * 12)]) == []
    assert fprecords.repair_stale(insp, README, before, [], [("Alpha.3", a, b)]) == [stale[0]]
    assert fprecords.stale_of(insp) == [list(x) for x in stale[:3]]


def test_the_note_that_goes_back_into_the_record_is_read_from_the_record():
    record = {"section": [{"key": "Alpha.1", "from_fp": "a", "to_fp": "b", "kind": "editorial", "note": "n" * 5000},
                          {"key": "Alpha.2", "kind": "editorial", "note": "one"}, {"key": "Alpha.2", "kind": "editorial"},
                          {"key": "Alpha.3", "kind": "editorial", "note": 3}, "x"],
              "roadmap": [{"roadmap": "Alpha", "kind": "strengthened", "note": "the set"}]}
    assert fprecords.earlier_note(record, "Alpha.1", "editorial") == "n" * 5000
    assert fprecords.earlier_note(record, "Alpha.1", "strengthened") == ""          # an entry of another kind
    assert fprecords.earlier_note(record, "Alpha.2", "editorial") == ""             # two entries have the key
    assert fprecords.earlier_note(record, "Alpha.3", "editorial") == ""
    assert fprecords.earlier_note(record, "Alpha.4", "strengthened") == "the set"   # its roadmap's entry
    assert fprecords.earlier_note(record, "Alpha.4", "editorial") == fprecords.earlier_note(record, "Beta.1", "editorial") == ""
    for odd in ({}, {"section": "x", "roadmap": 3}, {"roadmap": [{"roadmap": "Alpha", "kind": "editorial", "note": "a"}] * 2}):
        assert fprecords.earlier_note(odd, "Alpha.1", "editorial") == ""


def test_the_template_says_what_the_check_says_of_a_unit_and_what_becomes_of_a_note():
    t = fprecords.Transition("Alpha.1", "a" * 12, "b" * 12, file=README, line=5, remark="“Old” → “New: @x”")
    plain = fprecords.Transition("Alpha.2", "a" * 12, "b" * 12, file=README, line=9)
    text = fprecords.repair_template(7, fprecords.Inspection(head="h", base="m"), [t, plain], [])
    assert text.count("# the check says this id now names another section") == 1 and "New" not in text
    assert "keeps that entry's note unless a `note` line gives another" in text


# --- the lane: the record follows the repair -----------------------------------------------------------

def repair_ws(tmp_path, root, head):
    """The review job of Alpha at `head`, its fingerprint report made and kept, and a board checkout."""
    job, ws, ctx = step_ws(tmp_path, root, head)
    ctx.operator, ctx.model = "alice-example", "model-a"
    ws.extra.update(base_ref="main")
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
    briefs, board_at = [], git(ws.board, "rev-parse", "HEAD")

    def on_the_board():                 # what the further run does to the board checkout is undone
        write(ws.board, "README.md", "# board, changed by the kinds run\n")
        git(ws.board, "commit", "-q", "-am", "a commit of the kinds run")
        write(ws.board, "left-by-the-kinds-run.md", "scratch\n")
    kinds_agent(lane, monkeypatch, ws, {"Alpha.1": "strengthened"}, briefs, also=on_the_board)
    ctx.cfg.prreview.repair_models = {"model-a": "model-b"}
    lane.follow_record(job, ctx, ws, head)
    assert git(ws.board, "rev-parse", "HEAD") == board_at and (ws.board / "README.md").read_text() == "# board\n"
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
        "whose text the repair changed is classified (1 strengthened; the kinds are the repair agent's, each "
        "for the whole change from `main`).")
    # One run, on the repair's model, whose brief names the kinds file, the base and the unit's files.
    [(label, model, brief)] = briefs
    assert (label, model) == ("repair-kinds", "model-b")
    assert f"`{ws.scratch / lane_prreview.REPAIR_KINDS}` lists the 1 such unit:" in brief
    assert f"`git show {git(root, 'rev-parse', 'main')}:{README}`" in brief and f"at `{new[:7]}`" in brief
    assert f"one plain line of at most {fprecords.REPAIR_NOTE} characters" in brief
    assert (ws.job_dir / "brief-repair-kinds.md").read_text() == brief
    assert list((ws.job_dir / "fingerprint-repair").iterdir()) == []


@needs_git
@pytest.mark.parametrize("case", ["empty", "touched", "untracked", "limited", "failed", "raises", "long", "lines"])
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

    def leave():                        # a file of its own, beside the tracked ones
        write(root, "TauCetiRoadmap/Alpha/notes-of-the-kinds-run.md", "scratch\n")

    def boom():
        raise LaneError("the session changed model")

    def note(text):                     # a note that is not one plain line of the length allowed
        def give():
            path = ws.scratch / lane_prreview.REPAIR_KINDS
            path.write_text(path.read_text().replace('kind = "editorial"', 'kind = "editorial"\nnote = ' + json.dumps(text)))
        return give
    kinds_agent(lane, monkeypatch, ws, kinds=None if case == "empty" else {"Alpha.1": "editorial"},
                also={"touched": touch, "untracked": leave, "raises": boom,
                      "long": note("z" * (fprecords.REPAIR_NOTE + 1)), "lines": note("one line\nand another")}.get(case),
                result=SimpleNamespace(limited=case == "limited", exit_code=3 if case == "failed" else 0))
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD") == new and git(root, "status", "--short") == ""
    assert (root / OWN).read_text() == text
    assert not (ws.job_dir / lane_prreview.REPAIR_GIVEN).exists()
    why = lane_prreview.RECORD_WHY[{"empty": "kinds", "touched": "touched", "untracked": "touched", "limited": "agent",
                                    "failed": "agent", "raises": "agent", "long": "kinds", "lines": "kinds"}[case]]
    assert lane_prreview.record_line(ws) == (
        "After this repair 1 unit of `TauCetiRoadmap/Alpha/` has no kind in the pull request's fingerprint record, "
        f"and the record was not brought up to date ({why}): "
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
    # Off (either setting), in a dry run, for a roadmap the base branch does not have, or where the content
    # repository has no check: not even the check runs, and nothing is said.
    runs = len(fake.calls())
    fake([moved(cs[0])])
    kept = ws.job_dir / lane_prreview.FINGERPRINT_RECORD
    record = json.loads(kept.read_text())
    for off in ("repair_record", "fingerprint_report"):
        setattr(ctx.cfg.prreview, off, False)
        lane.follow_record(job, ctx, ws, head)
        setattr(ctx.cfg.prreview, off, True)
    ctx.dry_run = True
    lane.follow_record(job, ctx, ws, head)
    ctx.dry_run = False
    with monkeypatch.context() as m:
        m.setattr(lane_prreview, "on_branch", lambda wt, ref, folder: False)
        lane.follow_record(job, ctx, ws, head)
    kept.write_text(json.dumps({"head": head, "base": record["base"], "keep": True,
                                "why": lane_prreview.FINGERPRINT_WHY["unavailable"]}))
    lane.follow_record(job, ctx, ws, head)
    assert len(fake.calls()) == runs and briefs == [] and lane_prreview.record_line(ws) == ""
    # Without the units of the head reviewed (the review's check did not run to its end, or what is kept is of
    # another head), what the repair did to the record cannot be told: the reply says so, and no check runs.
    for text in (json.dumps({k: v for k, v in record.items() if k != "units"}), json.dumps({**record, "head": "0" * 40}),
                 "not JSON", None):
        kept.unlink(missing_ok=True)
        if text is not None:
            kept.write_text(text)
        lane.follow_record(job, ctx, ws, head)
        assert lane_prreview.record_line(ws) == lane_prreview.RECORD_UNCHECKED.format(pr=7)
        assert git(root, "rev-parse", "HEAD") == new and git(root, "status", "--short") == ""
    assert len(fake.calls()) == runs and briefs == []


@needs_git
def test_an_error_nobody_expected_leaves_the_repair_and_the_reply_says_the_record_was_not_checked(
        tmp_path, fake, monkeypatch):  # noqa: F811
    cs = changes("Alpha", 1)
    text = entry(cs[0], "editorial")
    root, _main, head = content(tmp_path, own={OWN: text})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    new = repaired(root, head)

    def boom(*a, **k):
        write(root, README, "# Alpha\n\nHalf-written when it failed.\n")
        raise RuntimeError("no such thing")
    monkeypatch.setattr(lane, "record_after_repair", boom)
    lane.follow_record(job, ctx, ws, head)
    assert lane_prreview.record_line(ws) == lane_prreview.RECORD_UNCHECKED.format(pr=7)
    assert git(root, "rev-parse", "HEAD") == new and git(root, "status", "--short") == "" and (root / OWN).read_text() == text


@needs_git
@pytest.mark.parametrize("removed", ["section", "roadmap"])
def test_an_entry_the_repair_itself_removed_is_not_written_back(tmp_path, fake, monkeypatch, removed):  # noqa: F811
    """The review found a kind the text does not bear out, and the repair removed the entry: the units are as
    the repair left them, whatever the record called them at the head reviewed."""
    cs = changes("Alpha", 2)
    one = entry(cs[0], "editorial", "wording")
    text = one + (entry(cs[1], "editorial", "only a citation") if removed == "section" else "")
    if removed == "roadmap":
        one, text = "", roadmap_entry("Alpha", "editorial", 2, digest_of(cs), "only citations")
    root, _main, head = content(tmp_path, own={OWN: text})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    assert [u["state"] for u in json.loads((ws.job_dir / lane_prreview.FINGERPRINT_RECORD).read_text())["units"]] == [
        "editorial", "editorial"]
    write(root, README, "# Alpha\n\nAlpha, revised and repaired.\n")
    if one:
        write(root, OWN, one)
    else:
        git(root, "rm", "-q", OWN)
    git(root, "commit", "-q", "-am", "repair")
    new = git(root, "rev-parse", "HEAD")
    fake(cs)                            # no fingerprint moves
    monkeypatch.setattr(lane, "run_agent", lambda *a, **k: pytest.fail("an agent ran"))
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD") == new and git(root, "status", "--short") == ""
    assert ((root / OWN).read_text() if one else (root / OWN).exists()) == (one or False)
    assert lane_prreview.record_line(ws) == ""


@needs_git
def test_a_note_of_the_record_is_carried_whole(tmp_path, fake, monkeypatch):  # noqa: F811
    cs = changes("Alpha", 3)
    long_a, long_b = "a" * 700, "b" * 700
    own = {OWN: entry(cs[0], "strengthened", long_a) + roadmap_entry("Alpha", "editorial", 2, digest_of(cs[1:3]), long_b)}
    root, _main, head = content(tmp_path, own=own)
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    repaired(root, head)
    fake([moved(cs[0]), moved(cs[1], "e" * 12), cs[2]])
    kinds_agent(lane, monkeypatch, ws, {"Alpha.1": "strengthened", "Alpha.2": "editorial"})
    lane.follow_record(job, ctx, ws, head)
    record = tomllib.loads((root / OWN).read_text())
    assert [(e["key"], e["kind"], e["note"]) for e in record["section"]] == [
        ("Alpha.1", "strengthened", long_a), ("Alpha.2", "editorial", long_b), ("Alpha.3", "editorial", long_b)]
    assert lane_prreview.record_line(ws) == (
        f"The pull request's fingerprint record follows this repair (`{OWN}`): 2 units of `TauCetiRoadmap/Alpha/` "
        "whose text the repair changed are classified (1 editorial, 1 strengthened; the kinds are the repair agent's, "
        "each for the whole change from `main`); 1 unit the repair left alone keeps the kind the record gives it.")


@needs_git
def test_an_entry_the_repair_left_with_nothing_to_classify_is_removed_with_no_further_run(
        tmp_path, fake, monkeypatch):  # noqa: F811
    cs = changes("Alpha", 2)
    root, main, head = content(tmp_path, own={OWN: entry(cs[0], "editorial") + entry(cs[1], "editorial", "a locator")})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    assert json.loads((ws.job_dir / lane_prreview.FINGERPRINT_RECORD).read_text())["stale"] == []
    new = repaired(root, head)
    fake([cs[1]])                       # the repair put Alpha.1 back as the base has it: no change of it is left
    monkeypatch.setattr(lane, "run_agent", lambda *a, **k: pytest.fail("an agent ran"))
    lane.follow_record(job, ctx, ws, head)
    tip = git(root, "rev-parse", "HEAD")
    assert git(root, "rev-parse", "HEAD~1") == new and git(root, "diff", "--name-only", new, tip) == OWN
    assert tomllib.loads((root / OWN).read_text()) == tomllib.loads(entry(cs[1], "editorial", "a locator"))
    assert lane_prreview.record_line(ws) == (
        f"The pull request's fingerprint record follows this repair (`{OWN}`): 1 entry that classifies nothing any "
        "more is removed.")
    assert lane_prreview.record_given(ws, tip) == ([], True)
    with merged(tmp_path, root, main, tip) as tree:
        assert fprecords.inspect(tree).ok
    # An entry that classified nothing at the head reviewed already is not this repair's: it stays.
    git(root, "reset", "-q", "--hard", new)
    kept = ws.job_dir / lane_prreview.FINGERPRINT_RECORD
    record = json.loads(kept.read_text())
    kept.write_text(json.dumps({**record, "stale": [[OWN, "section", "Alpha.1", cs[0]["from"], cs[0]["to"]]]}))
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD") == new and lane_prreview.record_line(ws) == ""
    # Where it cannot be removed, the reply says what is left.
    kept.write_text(json.dumps(record))
    real = fprecords.build
    monkeypatch.setattr(fprecords, "build", lambda *a, **k: dataclasses.replace(real(*a, **k), refused="no"))
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD") == new and lane_prreview.record_line(ws) == (
        "After this repair 1 entry of the pull request's fingerprint record for `TauCetiRoadmap/Alpha/` classifies "
        f"nothing, and the record was not brought up to date ({lane_prreview.RECORD_WHY['refused']}): "
        "`tauceti-roadmap fingerprints --pr 7` lists it.")


@needs_git
@pytest.mark.parametrize("limited", [True, False])
def test_a_unit_no_record_classified_is_worded_as_one(tmp_path, fake, monkeypatch, limited):  # noqa: F811
    """The pull request had no record and needed none; the repair changes a unit, and one that was unclassified
    at the head reviewed stays so."""
    cs = changes("Alpha", 2)
    root, _main, head = content(tmp_path)
    fake([cs[1]])
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    new = repaired(root, head)
    fake(cs)
    kinds_agent(lane, monkeypatch, ws, {"Alpha.1": "editorial"},
                result=SimpleNamespace(limited=limited, exit_code=0))
    lane.follow_record(job, ctx, ws, head)
    if limited:
        assert git(root, "rev-parse", "HEAD") == new and lane_prreview.record_line(ws).startswith(
            "After this repair 1 unit of `TauCetiRoadmap/Alpha/` has no kind in the pull request's fingerprint record, and")
        return
    [path] = git(root, "diff", "--name-only", new, "HEAD").split()
    assert path.startswith(fprecords.RECORDS + "/") and lane_prreview.record_line(ws) == (
        f"The pull request's fingerprint record follows this repair (`{path}`): 1 unit of `TauCetiRoadmap/Alpha/` "
        "whose text the repair changed is classified (1 editorial; the kinds are the repair agent's, each for the "
        "whole change from `main`). 1 other unit of `TauCetiRoadmap/Alpha/` has no kind in it: "
        "`tauceti-roadmap fingerprints --pr 7` lists it.")


@needs_git
@pytest.mark.parametrize("case", ["refused", "errors", "no-path", "no-check", "incomplete", "early", "problems",
                                  "remaining", "two-files"])
def test_a_record_the_check_does_not_confirm_is_not_committed(tmp_path, fake, monkeypatch, case):  # noqa: F811
    cs = changes("Alpha", 1)
    text = entry(cs[0], "editorial")
    root, _main, head = content(tmp_path, own={OWN: text})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    new = repaired(root, head)
    fake([moved(cs[0])])
    kinds_agent(lane, monkeypatch, ws, {"Alpha.1": "editorial"})
    real, inside = fprecords.build, fprecords.write_inside

    def build(tree, insp, kinds=None, **kw):
        rec = real(tree, insp, kinds, **kw)
        assert not rec.refused and rec.check.completed and not rec.check.problems and not rec.remaining
        if case == "refused":
            rec.refused = "the check did not read the kinds written"
        elif case == "errors":
            rec.errors = ["an entry names no change"]
        elif case == "no-path":
            rec.path = ""
        elif case == "no-check":
            rec.check = None
        elif case == "incomplete":
            rec.check.failure = "it was cut at the deadline"
        elif case == "early":
            rec.check.early = True
        elif case == "problems":
            rec.check.problems = ["an entry this change adds classifies nothing in it"]
        elif case == "remaining":
            rec.remaining = list(insp.transitions)
        return rec

    def write_too(wt, path, data):      # a commit that would hold another file than the record
        inside(wt, path, data)
        write(wt, README, "# Alpha\n\nAnother file in the record's commit.\n")
        git(wt, "add", "-A")
    monkeypatch.setattr(fprecords, "build", build)
    if case == "two-files":
        monkeypatch.setattr(fprecords, "write_inside", write_too)
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD") == new and git(root, "status", "--short") == ""
    assert (root / OWN).read_text() == text and not (ws.job_dir / lane_prreview.REPAIR_GIVEN).exists()
    assert f"({lane_prreview.RECORD_WHY['refused']})" in lane_prreview.record_line(ws)


@needs_git
def test_with_several_records_of_its_own_the_record_is_left(tmp_path, fake, monkeypatch):  # noqa: F811
    cs = changes("Alpha", 2)
    two = f"{fprecords.RECORDS}/Alpha-22222222.toml"
    root, _main, head = content(tmp_path, own={OWN: entry(cs[0], "editorial"), two: entry(cs[0], "editorial")})
    fake([cs[0]])
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    new = repaired(root, head)
    fake(cs)                            # the repair changes a unit the pull request had left alone
    monkeypatch.setattr(lane, "run_agent", lambda *a, **k: pytest.fail("an agent ran"))
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD") == new and f"({lane_prreview.RECORD_WHY['several']})" in lane_prreview.record_line(ws)


# --- the hook in the repair, and the setting -----------------------------------------------------------

@needs_git
def test_the_step_runs_under_the_example_configuration(hub, monkeypatch, tmp_path):  # noqa: F811
    """Nothing but the two settings turns the step on: a folder on the base branch is found to be there by the
    step itself, whether or not the review read it as a change of a merged roadmap."""
    rh, head, job = repair_setup(hub, monkeypatch, tmp_path)
    repair_agent(monkeypatch, [])
    ctx = pool_ctx(rh)
    lane = lane_for(job)
    calls = []

    def after(job_, ctx_, ws_, repaired_, folder, before, stale, given=None):
        calls.append((folder, before, stale, given))
        return "", "", []
    monkeypatch.setattr(lane, "record_after_repair", after)
    ws = reviewed(lane, job, ctx, head)
    assert not ctx.cfg.prreview.review_changes_of_merged and not ws.extra.get("on_base")
    assert ctx.cfg.prreview.repair_record and ctx.cfg.prreview.fingerprint_report
    (ws.job_dir / lane_prreview.FINGERPRINT_RECORD).write_text(json.dumps({"head": head, "base": "x", "units": []}))
    result = lane.deliver(job, ctx, ws)
    assert result.status == "submitted" and rh.head(905) != head, result.detail
    assert calls == [("TauCetiRoadmap/Foo", [], None, None)]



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
    assert json.loads((ws.job_dir / lane_prreview.REPAIR_GIVEN).read_text()) == {"given": given, "tips": {tip: True}}
    assert lane_prreview.record_given(ws, tip) == (given, True)
    assert lane_prreview.record_given(ws, new) == lane_prreview.record_given(ws, "") == (None, False)
    said = lane_prreview.record_line(ws)
    # A call with the kinds kept that is stopped before its end leaves both kept files as it found them: the
    # carry it belongs to runs again as it was.
    git(root, "reset", "-q", "--hard", new)
    with monkeypatch.context() as m:
        m.setattr(lane, "record_after_repair", lambda *a, **k: (_ for _ in ()).throw(KeyboardInterrupt()))
        with pytest.raises(KeyboardInterrupt):
            lane.follow_record(job, ctx, ws, head, given)
    assert lane_prreview.record_given(ws, tip) == (given, True) and lane_prreview.record_line(ws) == said
    assert not list(ws.job_dir.glob("*.tmp"))
    # On the head the repair was carried onto (here the repair's own commit again), with the kinds kept.
    monkeypatch.setattr(lane, "run_agent", lambda *a, **k: pytest.fail("the agent ran again"))
    git(root, "reset", "-q", "--hard", new)
    lane.follow_record(job, ctx, ws, head, given)
    again = git(root, "rev-parse", "HEAD")
    assert again != new and git(root, "rev-parse", "HEAD~1") == new and git(root, "diff", "--name-only", new, again) == OWN
    assert (root / OWN).read_text() == text and lane_prreview.record_line(ws) == said
    # (the same commit as `tip` when made in the same second) The heads named before stay named.
    assert lane_prreview.record_given(ws, again) == lane_prreview.record_given(ws, tip) == (given, True)
    # Kinds kept for another change are not used: the record is left, and the reply says why. The kinds stay
    # kept, for the head the worktree is left at: a later carry tries again, and carries no record commit.
    other = [{**given[0], "to_fp": "e" * 12}]
    git(root, "reset", "-q", "--hard", new)
    lane.follow_record(job, ctx, ws, head, other)
    assert git(root, "rev-parse", "HEAD") == new and git(root, "status", "--short") == ""
    assert lane_prreview.record_given(ws, new) == (other, False) and lane_prreview.record_given(ws, tip) == (other, True)
    assert lane_prreview.record_line(ws) == (
        "After this repair 1 unit of `TauCetiRoadmap/Alpha/` has no kind in the pull request's fingerprint record, "
        f"and the record was not brought up to date ({lane_prreview.RECORD_WHY['moved']}): "
        "`tauceti-roadmap fingerprints --pr 7 --kinds FILE` does it.")
    for kept in ("not JSON", json.dumps({"given": given}), json.dumps({"given": given, "tips": {tip: "yes"}}),
                 json.dumps({"given": "x", "tips": {tip: True}}), json.dumps([tip])):
        (ws.job_dir / lane_prreview.REPAIR_GIVEN).write_text(kept)
        assert lane_prreview.record_given(ws, tip) == (None, False)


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
            json.dumps({"given": given, "tips": {sh(wt, "rev-parse", "HEAD"): True}}))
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


@needs_git
def test_a_carry_that_is_stopped_inside_the_record_step_is_carried_again_as_it_was(hub, monkeypatch, tmp_path):  # noqa: F811
    """The worker stops while the record is written again on the moved head. The kinds are still kept for the
    head the job's record names, so the next attempt leaves the first record commit behind again and the repair
    is pushed."""
    rh, head, job = repair_setup(hub, monkeypatch, tmp_path)
    plain_repair_agent(monkeypatch, [])
    moving(monkeypatch, tmp_path, rh, FOO_RECORD, RECORD_TEXT)        # another folder's repair wrote the record meanwhile
    ctx = pool_ctx(rh)
    lane = lane_for(job)
    given = [{"key": "Foo.1", "from_fp": "a" * 12, "to_fp": "c" * 12, "kind": "editorial", "note": ""}]
    calls = []

    def follow(self, job_, ctx_, ws_, since, kept=None):
        wt, kinds = ws_.workdir, ws_.job_dir / lane_prreview.REPAIR_GIVEN
        calls.append((since, kept, sh(wt, "rev-parse", "HEAD")))
        if len(calls) == 2:
            raise KeyboardInterrupt     # (as the real step: it has replaced neither kept file yet)
        found = (wt / FOO_RECORD).read_text() if (wt / FOO_RECORD).exists() else ""
        (wt / FOO_RECORD).parent.mkdir(parents=True, exist_ok=True)
        (wt / FOO_RECORD).write_text(found + f"# written by call {len(calls)}\n")
        sh(wt, "add", "-A")
        sh(wt, "commit", "-q", "-m", lane_prreview.RECORD_MESSAGE)
        tips = json.loads(kinds.read_text())["tips"] if kept is not None else {}
        kinds.write_text(json.dumps({"given": given, "tips": {**tips, sh(wt, "rev-parse", "HEAD"): True}}))
        (ws_.job_dir / lane_prreview.REPAIR_RECORD).write_text(f"The record follows (call {len(calls)}).\n")
    monkeypatch.setattr(lane_prreview.PRReviewLane, "follow_record", follow)
    with pytest.raises(KeyboardInterrupt):
        lane.deliver(job, ctx, reviewed(lane, job, ctx, head))
    first, moved_to = lane_prreview.repaired_head(ctx, job), rh.head(905)
    assert first and moved_to != head and len(calls) == 2
    monkeypatch.setattr(lane_prreview.PRReviewLane, "run_agent", lambda *a, **k: pytest.fail("the agent ran again"))
    ctx = pool_ctx(rh)
    result = lane_for(job).run(job, ctx)
    assert result.status == "submitted", result.detail
    new = rh.head(905)
    repair = sh(rh.content, "rev-parse", f"{new}~1")
    assert sh(rh.content, "rev-parse", f"{new}~2") == moved_to
    # The third call is the second again: on the moved head, with the kinds kept, on top of the repair alone.
    assert calls[1][:2] == calls[2][:2] == (moved_to, given) and calls[2][2] == repair
    assert sh(rh.content, "diff", "--name-only", moved_to, repair).split() == ["TauCetiRoadmap/Foo/README.md"]
    assert sh(rh.content, "show", f"{new}:{FOO_RECORD}") == (RECORD_TEXT + "# written by call 3").strip()
    bodies = [c["body"] for c in rh.comments[905]]
    assert sum("The record follows (call 3)." in b for b in bodies) == 1 and not any("(call 1)" in b for b in bodies)


def test_the_setting_is_on_by_default_and_takes_a_boolean():
    text = EXAMPLE.read_text(encoding="utf-8")
    assert config.PRReview().repair_record is True and example_config().prreview.repair_record is True
    off = config.parse(text.replace("statement_hygiene = true", "statement_hygiene = true\nrepair_record = false"), "x")
    assert off.prreview.repair_record is False and off.warnings == []
    with pytest.raises(config.ConfigError, match="prreview.repair_record: expected bool"):
        config.parse(text.replace("statement_hygiene = true", "statement_hygiene = true\nrepair_record = 1"), "x")
    guide = " ".join((HERE / "docs" / "OPERATORS.md").read_text(encoding="utf-8").split())
    assert "| `repair_record` | `true` |" in guide and "**The record follows a review's repair.**" in guide
