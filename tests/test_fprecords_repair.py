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
    FAKE, OWN, bulk_kind, change, changes, content, digest_of, entry, fake, git, merged, write,
)
from .test_fprecords_classes import roadmap_entry
from .test_fprecords_outside import FOO_RECORD, RECORD_TEXT, plain_repair_agent, step_ws
from .test_prreview import (
    CORRECTION, REPAIR_LINE, moving, pool_ctx, repair_agent, repair_setup, reviewed, reviewed_with,
)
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
                         "note": "the hypothesis on p is added", "entry": None}
    assert before[1]["note"] == before[2]["note"] == "only wording"
    # The two that have their kind from the roadmap's entry keep which entry that was.
    assert before[1]["entry"] == before[2]["entry"] == {
        "roadmap": "Alpha", "kind": "editorial", "fp_rule": 1, "sections": 2, "digest": digest_of(cs[1:3])}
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


def unit(key, a, b, state="editorial", note="", entry=None):
    """A unit as `units_of` keeps it (`entry` None: a `[[section]]` entry of its own classified it, or nothing)."""
    return {"key": key, "from_fp": a, "to_fp": b, "state": state, "note": note, "entry": entry}


def older(kept):
    """The kept unit as an older build kept it: without `entry`."""
    return {k: v for k, v in kept.items() if k != "entry"}


# A `[[roadmap]]` entry as `units_of` keeps it for a unit it classified.
SET = {"roadmap": "Alpha", "kind": "editorial", "fp_rule": 1, "sections": 9, "digest": "d" * 64}


def test_a_kind_is_carried_only_for_the_same_change_while_the_record_still_gives_it():
    a, b, c = "a" * 12, "b" * 12, "c" * 12

    def left(key, said="editorial", to=b, frm=a, **more):
        return fprecords.Transition(key, frm, to, file=README, said=said, **more)
    before = [*(unit(f"Alpha.{n}", a, b, entry=SET) for n in (1, 2, 3, 4, 5, 7, 8)), unit("Alpha.8", a, c, entry=SET),
              unit("Alpha.6", a, b, fprecords.UNCLASSIFIED), unit("Alpha.12", a, b, note="its own"),
              *(unit(f"Alpha.{n}", a, b, entry=SET) for n in (9, 10)), older(unit("Alpha.13", a, b))]
    insp = fprecords.Inspection(transitions=[
        left("Alpha.1"),                                # the same change, and the record still holds the set's entry
        left("Alpha.2"),                                # a [[section]] entry of the record has its key now
        left("Alpha.3", ""),                            # the record says nothing of it any more
        left("Alpha.4", "strengthened"),                # the record gives it another kind
        left("Alpha.5", fprecords.BOTH),
        left("Alpha.6"),                                # nothing classified it at the head reviewed
        left("Alpha.7", frm=c),                         # its fingerprint on the base moved
        left("Alpha.8"),                                # the review kept two units under the key
        left("Alpha.9", to=c), left("Alpha.9", to=b),   # a key the merge has twice
        left("Alpha.10", shared=(40,)),                 # a key its README gives two sections
        left("Alpha.11"),                               # a unit the pull request had left as the base has it
        left("Alpha.12"),                               # a [[section]] entry classified it, which the repair removed
        left("Alpha.13"),                               # an older build kept it: what classified it is not known
        left("Beta.1")])
    insp.transitions[-1].file = "TauCetiRoadmap/Beta/README.md"
    insp.own_record = {"section": [{"key": "Alpha.2", "from_fp": a, "to_fp": c, "kind": "editorial", "note": "a note"}],
                       "roadmap": [{**SET, "note": "the set"}]}
    asked, same = fprecords.repair_units(insp, README, before)
    assert [t.key for t in asked] == ["Alpha.11"]
    assert same == {("Alpha.1", a, b): ("editorial", "the set")}
    # Those whose change is the same, that had a kind and are not carried: the repair took it from them. A key that
    # names several units (Alpha.9, Alpha.10) and a unit kept without `entry` (Alpha.13) are not counted.
    assert [t.key for t in fprecords.repair_withdrawn(insp, README, before, same)] == [
        "Alpha.2", "Alpha.3", "Alpha.4", "Alpha.5", "Alpha.12"]
    assert fprecords.repair_withdrawn(insp, "TauCetiRoadmap/Beta/README.md", before, {}) == []
    assert fprecords.repair_withdrawn(insp, README, None, {}) == []
    assert fprecords.repair_withdrawn(insp, README, ["x", {"key": "Alpha.1"}], {}) == []
    # A note that is not text is not carried; an entry the repair rewrote for another set carries nothing.
    insp.own_record["roadmap"] = [{**SET, "note": 3}]
    assert fprecords.repair_units(insp, README, before)[1] == {("Alpha.1", a, b): ("editorial", "")}
    insp.own_record["roadmap"] = [{**SET, "sections": 1, "digest": "e" * 64, "note": "a smaller set"}]
    asked, same = fprecords.repair_units(insp, README, before)
    assert [t.key for t in asked] == ["Alpha.11"] and same == {}
    assert [t.key for t in fprecords.repair_withdrawn(insp, README, before, same)] == [
        "Alpha.1", "Alpha.2", "Alpha.3", "Alpha.4", "Alpha.5", "Alpha.12"]
    # A unit whose fingerprint at the head is another than the record classified is asked about, whatever the
    # record now says of it.
    insp = fprecords.Inspection(transitions=[left("Alpha.1", "", to=c), left("Alpha.3", to=c)])
    assert [t.key for t in fprecords.repair_units(insp, README, before)[0]] == ["Alpha.1", "Alpha.3"]


def test_the_entries_a_repair_left_with_nothing_to_classify():
    a, b = "a" * 12, "b" * 12
    stale = [(OWN, "section", "Alpha.1", a, b), (OWN, "roadmap", "Alpha", "d" * 64), (OWN, "section", "Beta.1", a, b),
             ("goals/fingerprint-changes/Other-22222222.toml", "section", "Alpha.2", a, b)]
    insp = fprecords.Inspection(own=[OWN], check=fprecords.FingerprintCheck(stale=stale))
    before = [unit("Alpha.1", a, b), unit("Alpha.2", a, b, entry=SET), "not a unit"]
    assert fprecords.repair_stale(insp, README, before, []) == stale[:2]
    # Only an entry that classified a unit at the head reviewed: one the repair wrote or rewrote is not among them,
    # nor is one of which what was kept does not say so (no kind then, another change, no `entry`, an odd one).
    assert fprecords.repair_stale(insp, README, before[:1], []) == stale[:1]
    assert fprecords.repair_stale(insp, README, [before[0], unit("Alpha.2", a, b, entry={**SET, "digest": "e" * 64})],
                                  []) == stale[:1]
    assert fprecords.repair_stale(insp, README, before[1:], []) == [stale[1]]
    for kept in (unit("Alpha.1", a, b, fprecords.UNCLASSIFIED), unit("Alpha.1", a, "c" * 12), older(before[0]),
                 older(before[1]), unit("Alpha.1", a, b, entry="x"), unit("Alpha.1", a, b, entry={**SET, "digest": 3})):
        assert fprecords.repair_stale(insp, README, [kept], []) == []
    # What was stale at the head reviewed is not the repair's doing; and without that list nothing is told apart.
    assert fprecords.repair_stale(insp, README, before, [list(stale[0]), ["x", 3]]) == [stale[1]]
    assert fprecords.repair_stale(insp, README, before, None) == []
    assert fprecords.repair_stale(insp, README, [], []) == [] and fprecords.repair_stale(insp, README, None, []) == []
    # Another roadmap's units: its own entry alone, and nothing without them.
    beta = "TauCetiRoadmap/Beta/README.md"
    insp.transitions = [fprecords.Transition("Beta.2", a, b, file=beta)]
    assert fprecords.repair_stale(insp, beta, [unit("Beta.1", a, b)], []) == [stale[2]]
    assert fprecords.repair_stale(insp, beta, [], []) == []
    # An entry of a unit that is classified again is written anew, not removed; so is the roadmap's entry that
    # classified such a unit (here Alpha.2), and it alone.
    one, two = ("Alpha.1", a, "c" * 12), ("Alpha.2", a, "c" * 12)
    assert fprecords.repair_stale(insp, README, before, [], [one]) == [stale[1]]
    assert fprecords.repair_stale(insp, README, before, [], [two]) == [stale[0]]
    assert fprecords.repair_stale(insp, README, before, [], [one, two]) == []
    assert fprecords.repair_stale(insp, README, before, [], [("Alpha.3", a, b)]) == stale[:2]
    assert fprecords.stale_of(insp) == [list(x) for x in stale[:3]]
    # What a rewrite leaves out is more: every own entry, of whatever roadmap and whenever it became stale, apart
    # from those written anew.
    left = fprecords.stale_entries
    assert left(insp) == left(insp, (), before) == stale[:3]
    assert left(insp, [one], before) == stale[1:3]                  # the section entry of a unit classified again
    assert left(insp, [("Alpha.3", a, b)], before) == stale[:3]     # of another unit
    assert left(insp, [("Beta.1", a, "c" * 12)], before) == stale[:2]
    assert left(insp, [two], before) == [stale[0], stale[2]]        # the set's entry, which classified Alpha.2
    # A set's entry of the same roadmap under another digest, or of which nothing kept says that it classified the unit.
    for kept in ([unit("Alpha.2", a, b, entry={**SET, "digest": "e" * 64})], [unit("Alpha.2", a, b)],
                 [older(before[1])], [unit("Alpha.2", a, b, entry={**SET, "digest": 3})],
                 [unit("Alpha.2", a, b, entry="x"), "x", {}, {"key": 3}], [], None, "x"):
        assert left(insp, [two], kept) == stale[:3]
    assert left(insp, [two]) == stale[:3]


def test_the_note_that_goes_back_into_the_record_is_read_from_the_record():
    """Of the entry that classified the unit at the head reviewed, and of no other."""
    a, b, c = "a" * 12, "b" * 12, "c" * 12

    def section(key, **more):
        return {"key": key, "from_fp": a, "to_fp": b, "kind": "editorial", **more}
    record = {"section": [section("Alpha.1", note="n" * 5000), section("Alpha.2", note="one"), section("Alpha.2"),
                          section("Alpha.3", note=3), "x"],
              "roadmap": [{**SET, "note": "the set"}]}
    note = fprecords.earlier_note
    assert note(record, unit("Alpha.1", a, b), "editorial") == "n" * 5000
    assert note(record, unit("Alpha.1", a, b), "strengthened") == ""                # an entry of another kind
    assert note(record, unit("Alpha.1", a, c), "editorial") == ""                   # an entry for another change
    assert note(record, unit("Alpha.1", c, b), "editorial") == ""
    assert note(record, unit("Alpha.2", a, b), "editorial") == ""                   # two entries name the change
    assert note(record, unit("Alpha.3", a, b), "editorial") == ""
    # The roadmap's entry gives its note to a unit it classified, never to one a [[section]] entry did.
    assert note(record, unit("Alpha.4", a, b, entry=SET), "editorial") == "the set"
    assert note(record, unit("Alpha.4", a, b, entry=SET), "strengthened") == ""
    assert note(record, unit("Alpha.4", a, b), "editorial") == ""
    assert note(record, unit("Alpha.1", a, b, entry=SET), "editorial") == "the set"
    assert note(record, unit("Alpha.1", a, b, entry={**SET, "sections": 8}), "editorial") == ""
    assert note({"roadmap": [{**SET, "note": 3}]}, unit("Alpha.4", a, b, entry=SET), "editorial") == ""
    for odd in ({}, {"section": "x", "roadmap": 3}, {"roadmap": [{**SET, "note": "a"}] * 2}):
        assert note(odd, unit("Alpha.1", a, b), "editorial") == note(odd, unit("Alpha.1", a, b, entry=SET), "editorial") == ""
    # (an older build kept no `entry`: what classified the unit is not known)
    for odd in (None, "Alpha.1", {}, {"key": "Alpha.1"}, unit("Alpha.1", a, 3), older(unit("Alpha.1", a, b)),
                unit("Alpha.1", a, b, entry="x")):
        assert note(record, odd, "editorial") == ""


def test_the_roadmaps_entry_is_the_one_kept_only_while_it_is_unchanged():
    held = {**SET, "note": "the set"}
    assert fprecords.bulk_entry({"roadmap": ["x", {**SET, "roadmap": "Beta"}, held]}, SET) is held
    changed = [{**held, "digest": "e" * 64}, {**held, "sections": 8}, {**held, "kind": "strengthened"}, {**held, "fp_rule": 2},
               {**held, "fp_rule": True}, {**held, "roadmap": "Beta"}, {k: v for k, v in held.items() if k != "digest"}]
    for record in ({}, {"roadmap": []}, {"roadmap": "x"}, {"roadmap": [held, held]},
                   {"roadmap": [held, {**held, "digest": "e" * 64}]}, *({"roadmap": [e]} for e in changed)):
        assert fprecords.bulk_entry(record, SET) is None
    # What was kept names no entry: none, or one that is not of its form (a truth value is no count).
    for was in (None, "Alpha", {}, {**SET, "digest": 3}, {**SET, "sections": True}, {**SET, "fp_rule": True},
                {**SET, "kind": None}, {k: v for k, v in SET.items() if k != "sections"}):
        assert fprecords.bulk_entry({"roadmap": [held]}, was) is None
    one = {**SET, "sections": 1}
    assert fprecords.bulk_entry({"roadmap": [{**one, "sections": True}]}, one) is None


@needs_git
def test_a_unit_is_kept_with_the_roadmaps_entry_only_where_that_entry_classified_it(tmp_path, fake):  # noqa: F811
    cs = [*changes("Alpha", 3), change("Alpha.4", 4)]
    cs[3]["file"] = "TauCetiRoadmap/Beta/README.md"
    own = {OWN: entry(cs[0], "editorial", "of its own") + roadmap_entry("Alpha", "editorial", 2, digest_of(cs[1:3]), "the set")}
    root, main, head = content(tmp_path, own=own)
    fake(cs[:3])
    with merged(tmp_path, root, main, head) as tree:
        units = fprecords.units_of(fprecords.inspect(tree), README)
    the_set = {**SET, "sections": 2, "digest": digest_of(cs[1:3])}
    assert [(u["key"], u["state"], u["note"], u["entry"]) for u in units] == [
        ("Alpha.1", "editorial", "of its own", None), ("Alpha.2", "editorial", "the set", the_set),
        ("Alpha.3", "editorial", "the set", the_set)]
    # The entry of the set does not match any more (one unit more): the record still says its kind of these units,
    # and it classifies none.
    fake([*cs[:3], change("Alpha.5", 5)])
    with merged(tmp_path, root, main, head) as tree:
        units = fprecords.units_of(fprecords.inspect(tree), README)
    assert [(u["key"], u["state"], u["entry"]) for u in units] == [
        ("Alpha.1", "editorial", None), *((f"Alpha.{n}", "unclassified", None) for n in (2, 3, 5))]


def test_the_sentences_on_a_record_that_was_left_and_on_kinds_the_repair_took_away():
    left, folder = lane_prreview.record_left, "TauCetiRoadmap/Alpha"
    one = "After this repair 1 unit of `TauCetiRoadmap/Alpha/` has no kind in the pull request's fingerprint record"
    three = "After this repair 3 units of `TauCetiRoadmap/Alpha/` have no kind in the pull request's fingerprint record"
    end = ", and the record was not brought up to date (why): `tauceti-roadmap fingerprints --pr 7"
    assert left(folder, 7, 1, 0, "why") == left(folder, 7, 0, 0, "why", 1) == f"{one}{end} --kinds FILE` does it."
    assert left(folder, 7, 1, 0, "why", 2) == left(folder, 7, 3, 0, "why") == f"{three}{end} --kinds FILE` does it."
    assert left(folder, 7, 1, 1, "why", 2) == f"{three} and 1 entry of that record classifies nothing{end} --kinds FILE` does it."
    assert left(folder, 7, 0, 2, "why", 1) == f"{one} and 2 entries of that record classify nothing{end} --kinds FILE` does it."
    # No unit is without a kind: the entries may be of any folder, and none is named.
    assert left(folder, 7, 0, 1, "why") == (
        f"After this repair 1 entry of the pull request's fingerprint record classifies nothing{end}` lists it.")
    assert left(folder, 7, 0, 2, "why") == (
        f"After this repair 2 entries of the pull request's fingerprint record classify nothing{end}` lists them.")
    assert lane_prreview.record_withdrawn(folder, 7, 1) == WITHDRAWN_ONE
    assert lane_prreview.record_withdrawn(folder, 7, 2) == WITHDRAWN_TWO


WITHDRAWN_ONE = (
    "After this repair 1 unit of `TauCetiRoadmap/Alpha/` that the pull request's fingerprint record classified has no "
    "kind in it: the repair changed the record itself, which is left as the repair has it. "
    "`tauceti-roadmap fingerprints --pr 7` lists it.")
WITHDRAWN_TWO = (
    "After this repair 2 units of `TauCetiRoadmap/Alpha/` that the pull request's fingerprint record classified have no "
    "kind in it: the repair changed the record itself, which is left as the repair has it. "
    "`tauceti-roadmap fingerprints --pr 7` lists them.")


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
                              "note": "the hypothesis on p is added", "entry": None}]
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
@pytest.mark.parametrize("case", ["empty", "touched", "untracked", "commits", "limited", "failed", "raises", "long",
                                  "lines"])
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

    def commits():                      # a commit of its own, which leaves the worktree clean
        touch()
        git(root, "commit", "-q", "-am", "a commit of the kinds run")

    def boom():
        raise LaneError("the session changed model")

    def note(text):                     # a note that is not one plain line of the length allowed
        def give():
            path = ws.scratch / lane_prreview.REPAIR_KINDS
            path.write_text(path.read_text().replace('kind = "editorial"', 'kind = "editorial"\nnote = ' + json.dumps(text)))
        return give
    kinds_agent(lane, monkeypatch, ws, kinds=None if case == "empty" else {"Alpha.1": "editorial"},
                also={"touched": touch, "untracked": leave, "commits": commits, "raises": boom,
                      "long": note("z" * (fprecords.REPAIR_NOTE + 1)), "lines": note("one line\nand another")}.get(case),
                result=SimpleNamespace(limited=case == "limited", exit_code=3 if case == "failed" else 0))
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD") == new and git(root, "status", "--short") == ""
    assert (root / OWN).read_text() == text
    assert not (ws.job_dir / lane_prreview.REPAIR_GIVEN).exists()
    why = lane_prreview.RECORD_WHY[{"empty": "kinds", "touched": "touched", "untracked": "touched", "commits": "touched",
                                    "limited": "agent", "failed": "agent", "raises": "agent", "long": "kinds", "lines": "kinds"}[case]]
    assert lane_prreview.record_line(ws) == (
        "After this repair 1 unit of `TauCetiRoadmap/Alpha/` has no kind in the pull request's fingerprint record "
        "and 1 entry of that record classifies nothing, "    # (the entry of the unit the repair changed)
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
    the repair left them, whatever the record called them at the head reviewed, and the reply says so."""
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
    assert lane_prreview.record_line(ws) == (WITHDRAWN_ONE if removed == "section" else WITHDRAWN_TWO)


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
        "After this repair 1 entry of the pull request's fingerprint record classifies "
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
            "After this repair 2 units of `TauCetiRoadmap/Alpha/` have no kind in the pull request's fingerprint record, and")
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
    # Why is kept in the job folder, and the round's log says only that it is there.
    why = {"refused": "the check did not read the kinds written", "errors": "an entry names no change",
           "problems": "an entry this change adds classifies nothing in it", "remaining": "units stay unclassified"}.get(case)
    if why:
        assert (ws.job_dir / lane_prreview.REPAIR_ERRORS).read_text() == why + "\n"
        assert not any(why in x for x in ws.extra["notes"]) and why not in (ws.job_dir / "requests.log").read_text()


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


# --- what the repair did to the record itself, and what the reply counts --------------------------------------

def entries(root):
    """The `[[section]]` entries of the record in the worktree: (key, kind, note)."""
    record = tomllib.loads((root / OWN).read_text())
    return [(e["key"], e["kind"], e.get("note", "")) for e in record.get("section", [])]


def with_record(root, text):
    """A repair's commit that rewords the README (no fingerprint need move) and leaves the record as `text`
    (None: without the file)."""
    write(root, README, "# Alpha\n\nAlpha, revised and repaired.\n")
    if text is None:
        (root / OWN).unlink()
    else:
        write(root, OWN, text)
    git(root, "commit", "-q", "-am", "repair")
    return git(root, "rev-parse", "HEAD")


def kept_states(ws):
    kept = json.loads((ws.job_dir / lane_prreview.FINGERPRINT_RECORD).read_text())
    return [u["state"] for u in kept["units"]]


@needs_git
def test_a_section_entry_the_repair_removed_does_not_come_back_through_the_roadmaps_entry(tmp_path, fake, monkeypatch):  # noqa: F811
    """The repair removes the entry of Alpha.2; the roadmap's entry, of the same kind, was for Alpha.3 alone. Alpha.3,
    whose entry stands, keeps its kind; Alpha.2 stays without one, and the reply counts it."""
    cs = changes("Alpha", 3)
    bulk = roadmap_entry("Alpha", "editorial", 1, digest_of(cs[2:3]), "wording")
    left = entry(cs[0], "strengthened", "the hypothesis on p is added")
    root, main, head = content(tmp_path, own={OWN: left + entry(cs[1], "editorial", "only a citation") + bulk})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    assert kept_states(ws) == ["strengthened", "editorial", "editorial"]
    new = with_record(root, left + bulk)
    monkeypatch.setattr(lane, "run_agent", lambda *a, **k: pytest.fail("an agent ran"))
    lane.follow_record(job, ctx, ws, head)
    tip = git(root, "rev-parse", "HEAD")
    assert git(root, "rev-parse", "HEAD~1") == new and git(root, "diff", "--name-only", new, tip) == OWN
    assert entries(root) == [("Alpha.1", "strengthened", "the hypothesis on p is added"), ("Alpha.3", "editorial", "wording")]
    assert "roadmap" not in tomllib.loads((root / OWN).read_text())
    assert lane_prreview.record_line(ws) == (
        f"The pull request's fingerprint record follows this repair (`{OWN}`): 1 unit the repair left alone keeps the "
        "kind the record gives it. 1 other unit of `TauCetiRoadmap/Alpha/` has no kind in it: "
        "`tauceti-roadmap fingerprints --pr 7` lists it.")
    with merged(tmp_path, root, main, tip) as tree:
        assert [t.key for t in fprecords.inspect(tree).unclassified] == ["Alpha.2"]


def entry_rewritten(tmp_path, fake, monkeypatch, also=False):  # noqa: F811
    """The step after a repair that has the roadmap's entry, which was for Alpha.2 and Alpha.3, speak of Alpha.3
    alone (the check reads it as matching nothing) and, with `also`, changes the text of Alpha.1. (the repository,
    main, the repair's commit, its record's text, the workspace)."""
    cs = changes("Alpha", 3)
    left = entry(cs[0], "strengthened", "the hypothesis on p is added")
    root, main, head = content(tmp_path, own={OWN: left + roadmap_entry("Alpha", "editorial", 2, digest_of(cs[1:3]),
                                                                        "wording")})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    assert kept_states(ws) == ["strengthened", "editorial", "editorial"]
    text = left + roadmap_entry("Alpha", "editorial", 1, digest_of(cs[2:3]), "wording of Alpha.3")
    new = with_record(root, text)
    if also:
        fake([moved(cs[0]), *cs[1:]])
        kinds_agent(lane, monkeypatch, ws, {"Alpha.1": "strengthened"})
    else:
        monkeypatch.setattr(lane, "run_agent", lambda *a, **k: pytest.fail("an agent ran"))
    lane.follow_record(job, ctx, ws, head)
    return root, main, new, text, ws


@needs_git
def test_a_roadmap_entry_the_repair_rewrote_for_fewer_units_is_not_widened_again(tmp_path, fake, monkeypatch):  # noqa: F811
    root, _main, new, text, ws = entry_rewritten(tmp_path, fake, monkeypatch)
    assert git(root, "rev-parse", "HEAD") == new and (root / OWN).read_text() == text
    assert lane_prreview.record_line(ws) == WITHDRAWN_TWO


@needs_git
def test_an_entry_the_repair_rewrote_is_left_out_when_the_record_is_written_again(tmp_path, fake, monkeypatch):  # noqa: F811
    root, main, new, _text, ws = entry_rewritten(tmp_path, fake, monkeypatch, also=True)
    assert git(root, "rev-parse", "HEAD~1") == new and "roadmap" not in tomllib.loads((root / OWN).read_text())
    assert entries(root) == [("Alpha.1", "strengthened", "the hypothesis on p is added")]
    assert lane_prreview.record_line(ws).endswith(
        " 2 other units of `TauCetiRoadmap/Alpha/` have no kind in it: `tauceti-roadmap fingerprints --pr 7` lists them.")
    with merged(tmp_path, root, main, git(root, "rev-parse", "HEAD")) as tree:
        assert [t.key for t in fprecords.inspect(tree).unclassified] == ["Alpha.2", "Alpha.3"]


@needs_git
def test_an_entry_the_repair_rewrote_is_counted_when_the_record_is_written_again(tmp_path, fake, monkeypatch):  # noqa: F811
    _root, _main, _new, _text, ws = entry_rewritten(tmp_path, fake, monkeypatch, also=True)
    assert "; 1 entry that classifies nothing any more is removed." in lane_prreview.record_line(ws)


@needs_git
def test_a_unit_whose_own_entry_is_gone_gets_no_note_from_the_roadmaps_entry(tmp_path, fake, monkeypatch):  # noqa: F811
    cs = changes("Alpha", 3)
    bulk = roadmap_entry("Alpha", "editorial", 2, digest_of(cs[1:3]), "wording of the two remarks")
    root, _main, head = content(tmp_path, own={OWN: entry(cs[0], "editorial", "a citation renumbered") + bulk})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    with_record(root, bulk)             # it changes the text of Alpha.1 and removes its entry
    fake([moved(cs[0]), *cs[1:]])
    kinds_agent(lane, monkeypatch, ws, {"Alpha.1": "editorial"})
    lane.follow_record(job, ctx, ws, head)
    assert entries(root) == [("Alpha.1", "editorial", ""), ("Alpha.2", "editorial", "wording of the two remarks"),
                             ("Alpha.3", "editorial", "wording of the two remarks")]


@needs_git
def test_the_reply_counts_every_entry_the_rewrite_leaves_out(tmp_path, fake, monkeypatch):  # noqa: F811
    """Two entries classified nothing at the head reviewed already, one of them another folder's. With nothing else
    to do they stay; when the record is written again they go, and the reply counts them."""
    cs, beta = changes("Alpha", 1), change("Beta.1", 1)
    stale = entry(change("Alpha.9", 9), "editorial", "kept by the author")
    other = roadmap_entry("Beta", "strengthened", 1, "d" * 64, "the bound of Beta is sharper")
    text = entry(cs[0], "editorial") + stale + other
    root, _main, head = content(tmp_path, own={OWN: text})
    fake([cs[0], beta])
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    kept = json.loads((ws.job_dir / lane_prreview.FINGERPRINT_RECORD).read_text())
    assert [s[2] for s in kept["stale"]] == ["Alpha.9", "Beta"]
    new = repaired(root, head)
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD") == new and (root / OWN).read_text() == text and lane_prreview.record_line(ws) == ""
    fake([moved(cs[0]), beta])
    kinds_agent(lane, monkeypatch, ws, {"Alpha.1": "editorial"})
    lane.follow_record(job, ctx, ws, head)

    def named(record):                  # what each entry speaks of
        record = tomllib.loads(record)
        return {*(e["key"] for e in record.get("section", [])), *(e["roadmap"] for e in record.get("roadmap", []))}
    gone = named(text) - named((root / OWN).read_text())
    assert gone == {"Alpha.9", "Beta"}
    assert lane_prreview.record_line(ws).endswith(
        f"for the whole change from `main`); {len(gone)} entries that classify nothing any more are removed.")


@needs_git
def test_the_sentence_on_a_record_left_counts_every_unit_without_a_kind(tmp_path, fake, monkeypatch):  # noqa: F811
    cs = changes("Alpha", 3)
    root, main, head = content(tmp_path, own={OWN: entry(cs[0], "editorial")})
    fake(cs)                            # Alpha.2 and Alpha.3 have no kind at the head reviewed
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    new = repaired(root, head)
    fake([moved(cs[0]), *cs[1:]])
    kinds_agent(lane, monkeypatch, ws, {"Alpha.1": "editorial"}, result=SimpleNamespace(limited=True, exit_code=0))
    lane.follow_record(job, ctx, ws, head)
    with merged(tmp_path, root, main, new) as tree:
        assert [t.key for t in fprecords.inspect(tree).unclassified] == ["Alpha.1", "Alpha.2", "Alpha.3"]
    assert lane_prreview.record_line(ws) == (
        "After this repair 3 units of `TauCetiRoadmap/Alpha/` have no kind in the pull request's fingerprint record "
        "and 1 entry of that record classifies nothing, "    # (the entry of the unit the repair changed)
        f"and the record was not brought up to date ({lane_prreview.RECORD_WHY['agent']}): "
        "`tauceti-roadmap fingerprints --pr 7 --kinds FILE` does it.")


@needs_git
def test_the_words_of_the_kinds_file_reach_no_log_line(tmp_path, fake, monkeypatch):  # noqa: F811
    cs = changes("Alpha", 1)
    root, _main, head = content(tmp_path, own={OWN: entry(cs[0], "editorial")})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    new = repaired(root, head)
    fake([moved(cs[0])])

    def give():                         # a key with a line break, a mention and a link
        path = ws.scratch / lane_prreview.REPAIR_KINDS
        path.write_text('"x`\\n2026-12-23T00:00:00Z repair pushed; @someone-example [see](https://example.invalid/x)" = 1\n'
                        + path.read_text())
    kinds_agent(lane, monkeypatch, ws, {"Alpha.1": "editorial"}, also=give)
    lane.follow_record(job, ctx, ws, head)
    said, log = lane_prreview.record_line(ws), (ws.job_dir / "requests.log").read_text()
    assert git(root, "rev-parse", "HEAD") == new and f"({lane_prreview.RECORD_WHY['kinds']})" in said
    notes = [n for n in ws.extra["notes"] if n.startswith("fingerprint record: ")]
    assert notes == [f"fingerprint record: the kinds file has 1 error(s), kept in {lane_prreview.REPAIR_ERRORS}",
                     f"fingerprint record: {said}"]
    for text in (*ws.extra["notes"], log, said):
        assert not any(x in text for x in ("someone-example", "example.invalid", "repair pushed"))
    errors = (ws.job_dir / lane_prreview.REPAIR_ERRORS).read_text()
    assert "@someone-example [see](https://example.invalid/x)" in errors
    # The next call starts without it.
    kinds_agent(lane, monkeypatch, ws, {"Alpha.1": "editorial"})
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD~1") == new and not (ws.job_dir / lane_prreview.REPAIR_ERRORS).exists()


@needs_git
def test_a_repository_the_kinds_run_leaves_in_the_worktree_is_removed(tmp_path, fake, monkeypatch):  # noqa: F811
    cs = changes("Alpha", 1)
    root, _main, head = content(tmp_path, own={OWN: entry(cs[0], "editorial")})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    new = repaired(root, head)
    fake([moved(cs[0])])
    sub = root / "TauCetiRoadmap" / "Alpha" / "checkout-of-the-kinds-run"

    def nest():
        subprocess.run(["git", "init", "-q", str(sub)], check=True)
        (sub / "x.txt").write_text("x\n")
    kinds_agent(lane, monkeypatch, ws, {"Alpha.1": "editorial"}, also=nest)
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD") == new and git(root, "status", "--short") == "" and not sub.exists()
    assert f"({lane_prreview.RECORD_WHY['touched']})" in lane_prreview.record_line(ws)


@needs_git
@pytest.mark.parametrize("case", ["broken", "deleted"])
def test_a_repair_that_damages_the_record_and_changes_no_unit_is_told(tmp_path, fake, monkeypatch, case):  # noqa: F811
    cs = changes("Alpha", 2)
    root, _main, head = content(tmp_path, own={OWN: entry(cs[0], "editorial", "a") + entry(cs[1], "strengthened", "b")})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    assert kept_states(ws) == ["editorial", "strengthened"]
    new = with_record(root, "[[section]\nkey = " if case == "broken" else None)
    monkeypatch.setattr(lane, "run_agent", lambda *a, **k: pytest.fail("an agent ran"))
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD") == new and git(root, "status", "--short") == ""
    assert lane_prreview.record_line(ws) == (
        lane_prreview.RECORD_UNCHECKED.format(pr=7) if case == "broken" else WITHDRAWN_TWO)


@needs_git
@pytest.mark.parametrize("changed", [True, False])
@pytest.mark.parametrize("why", ["own_mismatch", "incomplete"])
def test_a_record_the_worker_cannot_read_as_the_check_does_is_said_to_be_unchecked(
        tmp_path, fake, monkeypatch, why, changed):  # noqa: F811
    cs = changes("Alpha", 2)
    text = entry(cs[0], "editorial") + entry(cs[1], "editorial")
    root, main, head = content(tmp_path, own={OWN: text})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    new = repaired(root, head)
    # A count its entries do not bear out, or a line the reader does not know.
    fake([moved(cs[0]) if changed else cs[0], cs[1]],
         **({"shift": {"editorial": 1}} if why == "own_mismatch" else {"extra": "NOTICE: the summary below is reworded"}))
    with merged(tmp_path, root, main, new) as tree:
        insp = fprecords.inspect(tree)
    assert insp.completed and getattr(insp, why)
    monkeypatch.setattr(lane, "run_agent", lambda *a, **k: pytest.fail("an agent ran"))
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD") == new and (root / OWN).read_text() == text
    assert lane_prreview.record_line(ws) == lane_prreview.RECORD_UNCHECKED.format(pr=7)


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
        "After this repair 1 unit of `TauCetiRoadmap/Alpha/` has no kind in the pull request's fingerprint record "
        "and 1 entry of that record classifies nothing, "    # (the entry of the unit the repair changed)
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


@needs_git
def test_a_carried_call_with_nothing_to_say_removes_the_sentence_an_earlier_one_left(tmp_path, fake, monkeypatch):  # noqa: F811
    cs = changes("Alpha", 1)
    root, _main, head = content(tmp_path, own={OWN: entry(cs[0], "editorial")})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    new = repaired(root, head)          # on this head every unit has its kind
    (ws.job_dir / lane_prreview.REPAIR_RECORD).write_text("The pull request's fingerprint record follows (x).\n")
    monkeypatch.setattr(lane, "run_agent", lambda *a, **k: pytest.fail("an agent ran"))
    lane.follow_record(job, ctx, ws, head, [])
    assert git(root, "rev-parse", "HEAD") == new and lane_prreview.record_line(ws) == ""
    assert not (ws.job_dir / lane_prreview.REPAIR_RECORD).exists()
    assert lane_prreview.record_given(ws, new) == ([], False)


@needs_git
def test_a_records_commit_is_known_by_its_message_and_its_one_file(tmp_path):
    root, _main, head = content(tmp_path)
    git(root, "checkout", "-q", "--detach", head)

    def commit(message, *paths):
        for path in paths:
            write(root, path, f"# {message}, {git(root, 'rev-parse', 'HEAD')}\n")
        git(root, "add", "-A")
        git(root, "commit", "-q", "-m", message)
        return git(root, "rev-parse", "HEAD")
    message = lane_prreview.RECORD_MESSAGE
    assert lane_prreview.record_commit(root, commit(message, OWN))                      # the file added
    assert lane_prreview.record_commit(root, commit(message, OWN))                      # and edited
    assert not lane_prreview.record_commit(root, commit("Alpha: review repairs", OWN))
    assert not lane_prreview.record_commit(root, commit(message, OWN, README))
    assert not lane_prreview.record_commit(root, commit(message, README))
    assert not lane_prreview.record_commit(root, commit(message, fprecords.FOLDER_README))
    git(root, "rm", "-q", OWN)
    assert lane_prreview.record_commit(root, commit(message))                           # and removed
    assert not lane_prreview.record_commit(root, "0" * 40) and not lane_prreview.record_commit(root, "")


# --- the whole repair with the real step, through `prepare`, `deliver` and `carry` ---------------------------

def with_the_check(rh, tmp_path):
    """The content repository's main gains the stand-in check and the records folder."""
    seed = tmp_path / "main-with-the-check"
    sh(tmp_path, "clone", "-q", "-b", "main", str(rh.content), str(seed))
    write(seed, fprecords.SCRIPT, FAKE.read_text())
    write(seed, fprecords.FOLDER_README, "# Fingerprint changes\n")
    sh(seed, "add", "-A")
    sh(seed, "commit", "-q", "-m", "the fingerprint check")
    sh(seed, "push", "-q", "origin", "HEAD:refs/heads/main")


def whole_agent(monkeypatch, set_, after, labels, commits=1):
    """The repair agent (it rewrites Foo's README in `commits` commits, and from then on the check finds `after`)
    and its further run, which calls each unit editorial."""
    def run_agent(self, ctx, ws, brief, label="", model=""):
        labels.append(label)
        if label == "repair-kinds":
            path = ws.scratch / lane_prreview.REPAIR_KINDS
            path.write_text(path.read_text().replace('kind = ""', 'kind = "editorial"'))
        else:
            for n in range(commits):
                write(ws.workdir, "TauCetiRoadmap/Foo/README.md", "# Foo\n\nFor every odd prime p.\n" + "More.\n" * n)
                sh(ws.workdir, "commit", "-q", "-am", f"Foo: review repairs ({n + 1})")
            (ws.job_dir / lane_prreview.REPAIR_REPORT).write_text(REPAIR_LINE)
            set_(after)
        return SimpleNamespace(exit_code=0, limited=False, seconds=1.0, timed_out=False)
    monkeypatch.setattr(lane_prreview.PRReviewLane, "run_agent", run_agent)


# The unit the repair of Foo changes, and the one the other folder's record (RECORD_TEXT) classifies.
FOO = {**change("Foo.1", 3), "from": "a" * 12, "to": "c" * 12}
CLOCKS = {**change("Clocks.1.1", 3), "from": "a" * 12, "to": "b" * 12}


def whole_repair(hub, fake, monkeypatch, tmp_path, move=True, commits=1):  # noqa: F811
    """A review of Foo ready to be delivered, whose repair changes the unit FOO; with `move`, another folder's
    repair of the same head writes a record meanwhile. (the hub, the head, the job, its context, its lane, its
    workspace, the labels of the agent runs)."""
    with_the_check(hub, tmp_path)
    rh, head, job = repair_setup(hub, monkeypatch, tmp_path)
    fake([])                            # at the head reviewed no unit of the folder changes fingerprint
    labels = []
    whole_agent(monkeypatch, fake, [FOO, CLOCKS] if move else [FOO], labels, commits)
    if move:
        moving(monkeypatch, tmp_path, rh, FOO_RECORD, RECORD_TEXT)
    ctx = pool_ctx(rh)
    lane = lane_for(job)
    ws = reviewed(lane, job, ctx, head)
    kept = json.loads((ws.job_dir / lane_prreview.FINGERPRINT_RECORD).read_text())
    assert kept["units"] == [] and kept["stale"] == []
    return rh, head, job, ctx, lane, ws, labels


def pushed(rh):
    """(the pull request's head, the record files there, what the replies say of the record)."""
    new = rh.head(905)
    files = sh(rh.content, "ls-tree", "-r", "--name-only", new, "--", fprecords.RECORDS + "/").split()
    said = [line for c in rh.comments[905] for line in c["body"].splitlines() if "fingerprint record" in line]
    return new, files, said


def files_of(rh, sha):
    return sh(rh.content, "diff", "--name-only", f"{sha}~1", sha).split()


@needs_git
@pytest.mark.parametrize("case", ["plain", "moved", "moved-stopped"])
def test_the_whole_repair_with_the_real_step(hub, fake, monkeypatch, tmp_path, case):  # noqa: F811
    rh, head, job, ctx, lane, ws, labels = whole_repair(hub, fake, monkeypatch, tmp_path, move=case != "plain")
    if case == "moved-stopped":
        real, builds = fprecords.build, []

        def build(*a, **k):
            builds.append(1)
            if len(builds) == 2:        # the worker is stopped while the record is built again on the moved head
                raise KeyboardInterrupt
            return real(*a, **k)
        monkeypatch.setattr(fprecords, "build", build)
        with pytest.raises(KeyboardInterrupt):
            lane.deliver(job, ctx, ws)
        monkeypatch.setattr(fprecords, "build", real)
        result = lane_for(job).run(job, pool_ctx(rh))
    else:
        result = lane.deliver(job, ctx, ws)
    assert result.status == "submitted", result.detail
    new, files, said = pushed(rh)
    assert labels.count("repair-kinds") == 1
    [path] = files                      # one record file, on the moved head that head's, written again
    assert files_of(rh, new) == [path] and files_of(rh, f"{new}~1") == ["TauCetiRoadmap/Foo/README.md"]
    assert len(said) == 1 and said[0].startswith(f"The pull request's fingerprint record follows this repair (`{path}`): 1 unit")
    record = tomllib.loads(sh(rh.content, "show", f"{new}:{path}"))
    keys = [(e["key"], e["kind"]) for e in record["section"]]
    if case == "plain":
        assert sh(rh.content, "rev-parse", f"{new}~2") == head and keys == [("Foo.1", "editorial")]
    else:
        assert path == FOO_RECORD and files_of(rh, f"{new}~2") == [FOO_RECORD]
        assert sh(rh.content, "rev-parse", f"{new}~3") == head
        assert keys == [("Clocks.1.1", "editorial"), ("Foo.1", "editorial")]


@needs_git
@pytest.mark.parametrize("case", ["missing", "empty", "list"])
def test_a_records_commit_with_no_readable_kinds_kept_is_left_behind(hub, fake, monkeypatch, tmp_path, case):  # noqa: F811
    rh, _head, job, ctx, lane, ws, _labels = whole_repair(hub, fake, monkeypatch, tmp_path)
    real, calls = lane_prreview.PRReviewLane.follow_record, []

    def follow_record(self, job_, ctx_, ws_, since, given=None):
        calls.append(given)
        real(self, job_, ctx_, ws_, since, given)
        path = ws_.job_dir / lane_prreview.REPAIR_GIVEN
        kept = json.loads(path.read_text())
        assert lane_prreview.record_commit(ws_.workdir, sh(ws_.workdir, "rev-parse", "HEAD"))
        if case == "missing":
            path.unlink()
        else:                           # (an earlier form of the file was the list of the kinds alone)
            path.write_text("" if case == "empty" else json.dumps(kept["given"]))
    monkeypatch.setattr(lane_prreview.PRReviewLane, "follow_record", follow_record)
    result = lane.deliver(job, ctx, ws)
    assert result.status == "submitted", result.detail
    new, files, said = pushed(rh)
    assert calls == [None]              # no kind is known to write the record again from
    assert files == [FOO_RECORD] and sh(rh.content, "show", f"{new}:{FOO_RECORD}") == RECORD_TEXT.strip()
    assert files_of(rh, new) == ["TauCetiRoadmap/Foo/README.md"] and files_of(rh, f"{new}~1") == [FOO_RECORD]
    assert said == [lane_prreview.RECORD_UNCHECKED.format(pr=905)]


@needs_git
def test_a_carry_keeps_the_repairs_last_commit_where_the_record_had_not_been_written(hub, fake, monkeypatch, tmp_path):  # noqa: F811
    """The head the kinds are kept for is the repair's own last commit (an earlier record step could not write the
    record): every commit of the repair is carried, and the record is written from the kinds kept."""
    rh, head, job, ctx, lane, ws, labels = whole_repair(hub, fake, monkeypatch, tmp_path, commits=2)
    real, calls = lane_prreview.PRReviewLane.follow_record, []

    def follow_record(self, job_, ctx_, ws_, since, given=None):
        calls.append(given)
        real(self, job_, ctx_, ws_, since, given)
        if given is None:               # as a carry whose record step gave up leaves it
            sh(ws_.workdir, "reset", "-q", "--hard", "HEAD~1")
            path = ws_.job_dir / lane_prreview.REPAIR_GIVEN
            tips = {sh(ws_.workdir, "rev-parse", "HEAD"): False}
            path.write_text(json.dumps({**json.loads(path.read_text()), "tips": tips}))
    monkeypatch.setattr(lane_prreview.PRReviewLane, "follow_record", follow_record)
    result = lane.deliver(job, ctx, ws)
    assert result.status == "submitted", result.detail
    new, files, said = pushed(rh)
    assert calls == [None, [{"key": "Foo.1", "from_fp": "a" * 12, "to_fp": "c" * 12, "kind": "editorial", "note": ""}]]
    assert labels.count("repair-kinds") == 1 and files == [FOO_RECORD]
    subjects = sh(rh.content, "log", "--format=%s", f"{head}..{new}").splitlines()
    assert subjects == [lane_prreview.RECORD_MESSAGE, "Foo: review repairs (2)", "Foo: review repairs (1)",
                        "a change made meanwhile"]
    assert sh(rh.content, "show", f"{new}:TauCetiRoadmap/Foo/README.md") == "# Foo\n\nFor every odd prime p.\nMore."
    record = tomllib.loads(sh(rh.content, "show", f"{new}:{FOO_RECORD}"))
    assert [e["key"] for e in record["section"]] == ["Clocks.1.1", "Foo.1"]
    assert len(said) == 1 and said[0].startswith(f"The pull request's fingerprint record follows this repair (`{FOO_RECORD}`)")


def test_the_setting_is_on_by_default_and_takes_a_boolean():
    text = EXAMPLE.read_text(encoding="utf-8")
    assert config.PRReview().repair_record is True and example_config().prreview.repair_record is True
    off = config.parse(text.replace("statement_hygiene = true", "statement_hygiene = true\nrepair_record = false"), "x")
    assert off.prreview.repair_record is False and off.warnings == []
    with pytest.raises(config.ConfigError, match="prreview.repair_record: expected bool"):
        config.parse(text.replace("statement_hygiene = true", "statement_hygiene = true\nrepair_record = 1"), "x")
    guide = " ".join((HERE / "docs" / "OPERATORS.md").read_text(encoding="utf-8").split())
    assert "| `repair_record` | `true` |" in guide and "**The record follows a review's repair.**" in guide
