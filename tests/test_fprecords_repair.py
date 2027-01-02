"""The pull request's fingerprint-change record after a review's repair (`fprecords.repair_units`,
`repair_template`, `repair_kinds`; `PRReviewLane.follow_record`): the units the repair changed are listed, the
repair agent gives each its kind, and the worker writes the record from those kinds and the ones it carries. The
check is the stand-in of `test_fprecords`. Every repository name and login here is invented."""

import dataclasses
import json
import subprocess
import tomllib
from collections import Counter
from pathlib import Path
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
from .test_submission_recovery import ROADMAP_BRANCH, hub, sh  # noqa: F401 (fixture)

README = "TauCetiRoadmap/Alpha/README.md"
TWO = f"{fprecords.RECORDS}/Alpha-22222222.toml"        # a second record file of the pull request's own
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
        # What the agent itself wrote is held apart, for the units it was asked about.
        assert kinds.own_notes == {("Alpha.1", cs[0]["from"], "f" * 12): "", ("Alpha.3", cs[2]["from"], "e" * 12): "",
                                   ("Alpha.4", after[3]["from"], after[3]["to"]): "a locator"}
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
    """Alpha.3 has no entry at the head reviewed: it is asked about with the two the repair changed."""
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
    assert [t.key for t in asked] == ["Alpha.1", "Alpha.2", "Alpha.3"] and same == {}
    template = fprecords.repair_template(7, insp, asked, before)
    assert template.count("# the pull request's record gave this unit no one kind before the repair") == 1
    asked = asked[:2]
    both = filled(fprecords.repair_template(7, insp, asked, before), {"Alpha.1": "editorial", "Alpha.2": "editorial"})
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
    insp = fprecords.Inspection(fp_rule=1, transitions=[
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
    insp.own_record = {"section": [{"key": "Alpha.2", "from_fp": a, "to_fp": c, "fp_rule": 1, "kind": "editorial"}],
                       "roadmap": [{**SET, "note": "the set"}]}
    asked, same = fprecords.repair_units(insp, README, before)
    # Every other unit without a kind is asked about, but not one whose entry the repair took away (below).
    others = [f"Alpha.{n}" for n in (6, 7, 8, 9, 9, 10, 11, 13)]
    assert [t.key for t in asked] == others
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
    assert [t.key for t in asked] == others and same == {}
    assert [t.key for t in fprecords.repair_withdrawn(insp, README, before, same)] == [
        "Alpha.1", "Alpha.2", "Alpha.3", "Alpha.4", "Alpha.5", "Alpha.12"]
    # A unit whose fingerprint at the head is another than the record classified is asked about, whatever the
    # record now says of it; it is not one whose kind was taken away with its change the same.
    insp = fprecords.Inspection(transitions=[left("Alpha.1", "", to=c), left("Alpha.3", to=c)])
    assert [t.key for t in fprecords.repair_units(insp, README, before)[0]] == ["Alpha.1", "Alpha.3"]
    assert fprecords.repair_withdrawn(insp, README, before, {}) == []


def test_the_units_the_check_reads_as_classified_and_the_worker_does_not():
    def read(key, state, said):
        return fprecords.Transition(key, "a" * 12, "b" * 12, file=README, state=state, read=said)
    none = fprecords.UNCLASSIFIED
    insp = fprecords.Inspection(transitions=[
        read("Alpha.1", none, "editorial"), read("Alpha.2", none, "strengthened"),
        read("Beta.1", none, fprecords.CLASSIFIED),     # some kind, which the worker cannot tell
        read("Alpha.3", none, none),                    # both read no kind
        read("Alpha.4", none, ""),                      # what the check reads is not known
        read("Alpha.5", "editorial", "editorial"), read("Alpha.6", "strengthened", fprecords.CLASSIFIED)])
    assert [t.key for t in fprecords.misread(insp)] == ["Alpha.1", "Alpha.2", "Beta.1"]
    assert fprecords.misread(fprecords.Inspection()) == []


def test_the_units_of_a_roadmap_the_check_lists_in_part_are_told_by_how_many_it_classifies():
    """Beta has thirteen units, of which the check lists ten as unclassified and says how many more are."""
    def misread(hidden, carried=()):
        ts = [fprecords.Transition(f"Beta.{n}", "a" * 12, "b" * 12, read=fprecords.UNCLASSIFIED if n <= 10 else "",
                                   state="editorial" if n in carried else fprecords.UNCLASSIFIED) for n in range(1, 14)]
        other = fprecords.Transition("Alpha.1", "a" * 12, "b" * 12)         # of a roadmap it hides nothing of
        listed = [dataclasses.replace(t) for t in ts[:10]]
        check = fprecords.FingerprintCheck(transitions=listed, hidden={"Beta": hidden})
        return [t.key for t in fprecords.misread(fprecords.Inspection(transitions=[other, *ts], check=check))]
    # One hidden: it classifies two. Which two is not told, so each not listed that the worker carries no kind for
    # is named, and never a listed or a carried one.
    assert misread(1) == ["Beta.11", "Beta.12", "Beta.13"]
    assert misread(1, carried=(12,)) == ["Beta.11", "Beta.13"]
    # As many as the worker carries a kind for, or none at all: the two agree.
    assert misread(1, carried=(12, 13)) == misread(2, carried=(13,)) == misread(3) == []


def test_the_entries_a_repair_left_with_nothing_to_classify():
    a, b = "a" * 12, "b" * 12
    stale = [(OWN, "section", "Alpha.1", a, b), (OWN, "roadmap", "Alpha", "d" * 64), (OWN, "section", "Beta.1", a, b),
             (TWO, "section", "Alpha.2", a, b)]
    insp = fprecords.Inspection(own=[OWN], check=fprecords.FingerprintCheck(stale=stale))
    before = [unit("Alpha.1", a, b), unit("Alpha.2", a, b, entry=SET), "not a unit"]
    assert fprecords.repair_stale(insp, before, []) == stale[:2]
    # Only an entry that classified a unit at the head reviewed: one the repair wrote or rewrote is not among them,
    # nor is one of which what was kept does not say so (no kind then, another change, no `entry`, an odd one).
    assert fprecords.repair_stale(insp, before[:1], []) == stale[:1]
    assert fprecords.repair_stale(insp, [before[0], unit("Alpha.2", a, b, entry={**SET, "digest": "e" * 64})], []) == stale[:1]
    assert fprecords.repair_stale(insp, before[1:], []) == [stale[1]]
    for kept in (unit("Alpha.1", a, b, fprecords.UNCLASSIFIED), unit("Alpha.1", a, "c" * 12), older(before[0]),
                 older(before[1]), unit("Alpha.1", a, b, entry="x"), unit("Alpha.1", a, 3), unit(["Alpha.1"], a, b),
                 unit("Alpha.1", [a], b), unit("Alpha.1", a, [b])):
        assert fprecords.repair_stale(insp, [kept], []) == []
    # (a kept unit whose key is no text is still one its roadmap's entry classified)
    assert fprecords.repair_stale(insp, [unit(["Alpha.1"], a, b, entry=SET)], []) == [stale[1]]
    # A unit the roadmap's entry classified is known by a [[section]] entry of its change too: a record written
    # again holds the set's entry in that form. (Not by one of a change it was not.)
    assert fprecords.repair_stale(insp, [unit("Alpha.1", a, b, entry=SET)], []) == stale[:2]
    assert fprecords.repair_stale(insp, [unit("Alpha.1", a, b, entry={**SET, "digest": 3})], []) == stale[:1]
    assert fprecords.repair_stale(insp, [unit("Alpha.1", a, "c" * 12, entry=SET)], []) == [stale[1]]
    # What was stale at the head reviewed is not the repair's doing; and without that list nothing is told apart.
    assert fprecords.repair_stale(insp, before, [list(stale[0]), ["x", 3]]) == [stale[1]]
    assert fprecords.repair_stale(insp, before, None) == []
    assert fprecords.repair_stale(insp, [], []) == [] and fprecords.repair_stale(insp, None, []) == []
    assert fprecords.repair_stale(insp, [unit("Beta.1", a, b)], []) == [stale[2]]
    assert fprecords.stale_of(insp) == [list(x) for x in stale[:3]]


def test_the_entries_the_new_text_of_the_record_does_not_hold():
    cs = changes("Alpha", 3)
    one, two, three = (entry(c, "editorial", "a note") for c in cs)
    bulk = roadmap_entry("Alpha", "editorial", 3, digest_of(cs), "the set")

    def left(old, new):
        return fprecords.left_out(tomllib.loads(old), new)
    assert left(one + two + bulk, one + two + bulk) == left("", one) == left("", None) == 0
    assert left(two + one, one + three + two) == 0                  # the order says nothing, nor what is new
    assert left(one + two, entry(moved(cs[0]), "editorial", "a note") + two) == 1               # replaced
    assert left(one, entry(cs[0], "strengthened", "a note")) == left(one, entry(cs[0], "editorial")) == 1
    assert left(one + bulk, one + two + three) == 1                 # the set's entry, written a unit at a time
    turned = "\n".join(["[[section]]", *reversed(one.split("\n")[1:7])]) + "\n"      # its fields in another order
    assert turned != one and tomllib.loads(turned) == tomllib.loads(one) and left(turned, one) == left(one, turned) == 0
    assert left(one + one, one) == 1 and left(one + one, one + one) == 0                        # held twice, then once
    assert left(one + two + bulk, None) == left(one + two + bulk, "") == left(one + two + bulk, "[[section") == 3
    # Type for type (`true` is not 1), and an empty note is no note, on either side; a note that is no text is one.
    plain = entry(cs[0], "editorial")
    noted = plain.replace('kind = "editorial"\n', 'kind = "editorial"\nnote = ""\n')
    assert noted != plain and left(noted, plain) == left(plain, noted) == left(noted, noted) == 0
    assert left(plain.replace("fp_rule = 1", "fp_rule = true"), plain) == 1
    assert left(plain, plain.replace("fp_rule = 1", "fp_rule = true")) == 1
    assert left(noted.replace('""', "0"), plain) == left(noted.replace('""', "false"), plain) == 1
    # A table that is no list of entries holds none, in the record or in the new text.
    assert fprecords.left_out({"section": "x", "roadmap": 3}, one) == 0
    assert left(one + bulk, "section = 3\n" + bulk) == 1


def test_a_section_entry_whose_key_is_no_text_names_no_unit():
    a, b = "a" * 12, "b" * 12
    insp = fprecords.Inspection(fp_rule=1, transitions=[fprecords.Transition("Alpha.1", a, b, file=README,
                                                                             said="editorial")])
    insp.own_record = {"section": [{"key": ["Alpha.1"], "from_fp": a, "to_fp": b, "fp_rule": 1, "kind": "editorial"}],
                       "roadmap": [{**SET, "note": "the set"}]}
    assert fprecords.repair_units(insp, README, [unit("Alpha.1", a, b, entry=SET)]) == (
        [], {("Alpha.1", a, b): ("editorial", "the set")})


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
    assert note(record, unit("Alpha.2", a, b), "editorial") == "one"                # of two entries, the one with a note
    both = {"section": [section("Alpha.2", note="one"), {**section("Alpha.2"), "kind": "strengthened"}]}
    assert note(both, unit("Alpha.2", a, b), "editorial") == ""                     # two kinds
    assert note(record, unit("Alpha.3", a, b), "editorial") == ""
    # The roadmap's entry gives its note to a unit it classified, never to one a [[section]] entry did.
    assert note(record, unit("Alpha.4", a, b, entry=SET), "editorial") == "the set"
    assert note(record, unit("Alpha.4", a, b, entry=SET), "strengthened") == ""
    assert note(record, unit("Alpha.4", a, b), "editorial") == ""
    assert note(record, unit("Alpha.1", a, b, entry=SET), "editorial") == "the set"
    # Where the record does not hold that entry any more, its one [[section]] entry for the change does: a record
    # written again has the set's entry in that form. The rewritten entry of the set gives nothing.
    was = {**SET, "sections": 8}
    assert note(record, unit("Alpha.4", a, b, entry=was), "editorial") == ""
    assert note(record, unit("Alpha.1", a, b, entry=was), "editorial") == "n" * 5000
    assert note(record, unit("Alpha.1", a, b, entry=was), "strengthened") == ""     # an entry of another kind
    assert note(record, unit("Alpha.1", a, c, entry=was), "editorial") == ""        # an entry for another change
    assert note(record, unit("Alpha.2", a, b, entry=was), "editorial") == "one"     # of two entries, the one with a note
    assert note(record, unit("Alpha.3", a, b, entry=was), "editorial") == ""        # a note that is no text
    assert note({"roadmap": [{**SET, "note": 3}]}, unit("Alpha.4", a, b, entry=SET), "editorial") == ""
    assert note({"roadmap": [{**SET, "note": "a"}, {**SET, "note": "b"}]}, unit("Alpha.1", a, b, entry=SET), "editorial") == "a"
    for odd in ({}, {"section": "x", "roadmap": 3}, {"roadmap": [SET, {**SET, "kind": "strengthened", "note": "a"}]}):
        assert note(odd, unit("Alpha.1", a, b), "editorial") == note(odd, unit("Alpha.1", a, b, entry=SET), "editorial") == ""
    # (an older build kept no `entry`: what classified the unit is not known)
    for odd in (None, "Alpha.1", {}, {"key": "Alpha.1"}, unit("Alpha.1", a, 3), older(unit("Alpha.1", a, b)),
                unit("Alpha.1", a, b, entry="x")):
        assert note(record, odd, "editorial") == ""


def test_the_roadmaps_entry_is_the_one_kept_only_while_it_is_unchanged():
    held = {**SET, "note": "the set"}
    assert fprecords.bulk_entry({"roadmap": ["x", {**SET, "roadmap": "Beta"}, held]}, SET) is held
    # The entry held twice is that entry (the first one's note); one under another digest is another entry.
    assert fprecords.bulk_entry({"roadmap": [held, {**held, "note": "again"}]}, SET) is held
    assert fprecords.bulk_entry({"roadmap": [{**held, "digest": "e" * 64}, held]}, SET) is held
    changed = [{**held, "digest": "e" * 64}, {**held, "sections": 8}, {**held, "kind": "strengthened"}, {**held, "fp_rule": 2},
               {**held, "fp_rule": True}, {**held, "roadmap": "Beta"}, {k: v for k, v in held.items() if k != "digest"}]
    for record in ({}, {"roadmap": []}, {"roadmap": "x"}, {"roadmap": [held, {**held, "kind": "strengthened"}]},
                   {"roadmap": [held, {**held, "sections": 8}]}, *({"roadmap": [e]} for e in changed)):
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


# The reasons the reply gives for a record that was left, word for word (RECORD_WHY).
WHY = {
    "earlier": ("the record gave kinds at the head reviewed that could not be confirmed there, and writing it again "
                "would drop them"),
    "notes": ("the record gives one change, or one roadmap's set of changes, two different notes, and writing it again "
              "would keep only one"),
    "unread": ("the check stops at an error in the record, and other kinds the record gives could not be confirmed, "
               "which writing it again would drop"),
    "agent": "the run that was to give the kinds did not finish",
    "touched": "the run that was to give the kinds changed the worktree",
    "kinds": "the kinds given could not be used",
    "refused": "the record could not be written",
    "misread": "the worker does not read the record as the check does",
    "moved": "the pull request moved while the repair ran, and the kinds given are for other changes",
    "waits": ("an entry that classifies nothing belongs to another roadmap, whose changes do not all have a kind yet: "
              "that roadmap's own round writes it"),
}


def left_line(why, number=7):
    """The reply's sentence on a record that was left, for the reason `why` (a key of WHY)."""
    return (f"After this repair the pull request's fingerprint record was not brought up to date ({WHY[why]}): "
            f"`tauceti-roadmap fingerprints --pr {number}` shows where it stands, and with `--kinds FILE` writes it.")


WITHDRAWN = (
    "Units of `TauCetiRoadmap/Alpha/` that the pull request's fingerprint record classified at the head reviewed, and "
    "whose change is the same now, have no kind in the record any more. The record is left as it is: "
    "`tauceti-roadmap fingerprints --pr 7` lists them.")


def test_the_sentences_that_give_no_count():
    assert {why: lane_prreview.record_left(7, words) for why, words in lane_prreview.RECORD_WHY.items()} == {
        why: left_line(why) for why in WHY}
    assert lane_prreview.record_withdrawn("TauCetiRoadmap/Alpha", 7) == WITHDRAWN
    assert lane_prreview.RECORD_SEVERAL.format(pr=7) == (
        "The pull request has several fingerprint record files of its own, so whether the record still matches after "
        "this repair was not checked here: `tauceti-roadmap fingerprints --pr 7` says.")
    assert lane_prreview.RECORD_UNCHECKED.format(pr=7) == (
        "Whether the pull request's fingerprint record still matches after this repair could not be checked here: "
        "`tauceti-roadmap fingerprints --pr 7` says.")


@pytest.mark.parametrize("case", ["none", "kept", "always", "no-write", "no-write-no-unlink", "no-search"])
def test_the_sentence_that_the_record_could_not_be_checked_takes_the_place_of_one_kept(tmp_path, monkeypatch, case):
    ws = SimpleNamespace(job_dir=tmp_path, extra={"pr": 7})
    said, earlier = tmp_path / lane_prreview.REPAIR_RECORD, "The record follows (x)."
    if case not in ("none", "always"):
        said.write_text(earlier + "\n")
    exists, unlink = Path.exists, Path.unlink

    def refuse(*a, **k):
        raise PermissionError("the job folder is read-only")
    with monkeypatch.context() as m:
        if case.startswith("no-write"):
            m.setattr(lane_prreview, "write_kept", refuse)
        if case == "no-write-no-unlink":
            m.setattr(Path, "unlink", lambda self, **k: refuse() if self == said else unlink(self, **k))
        if case == "no-search":
            m.setattr(Path, "exists", lambda self, **k: refuse() if self == said else exists(self, **k))
        lane_prreview.record_unchecked(ws, always=case == "always")
    unchecked = lane_prreview.RECORD_UNCHECKED.format(pr=7)
    assert lane_prreview.record_line(ws) == {"kept": unchecked, "always": unchecked,
                                             "no-write-no-unlink": earlier}.get(case, "")


def test_the_template_says_what_the_check_says_of_a_unit_and_what_becomes_of_a_note():
    t = fprecords.Transition("Alpha.1", "a" * 12, "b" * 12, file=README, line=5, remark="“Old” → “New: @x”")
    plain = fprecords.Transition("Alpha.2", "a" * 12, "b" * 12, file=README, line=9)
    text = fprecords.repair_template(7, fprecords.Inspection(head="h", base="m"), [t, plain], [])
    assert text.count("# the check says this id now names another section") == 1 and "New" not in text
    assert "keeps that entry's note unless a `note` line gives another" in text


# --- the lane: the record follows the repair -----------------------------------------------------------

def repair_ws(tmp_path, root, head, folder="Alpha"):
    """The review job of `folder` at `head`, its fingerprint report made and kept, and a board checkout."""
    job, ws, ctx = step_ws(tmp_path, root, head, folder)
    ctx.operator, ctx.model = "alice-example", "model-a"
    ws.extra.update(base_ref="main")
    subprocess.run(["git", "init", "-q", "-b", "main", str(ws.board)], check=True)
    write(ws.board, "README.md", "# board\n")
    git(ws.board, "add", "-A")
    git(ws.board, "commit", "-q", "-m", "board")
    lane = lane_for(job)
    assert lane.fingerprint_step(job, ctx, ws, "origin/main").startswith("\n   Then the fingerprint changes: ")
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
        "it left without a kind is classified (1 strengthened; the kinds are the repair agent's, each "
        "for the whole change from `main`); 1 earlier entry of the record is left out, replaced or classifying nothing.")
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
    assert lane_prreview.record_line(ws) == left_line({
        "empty": "kinds", "touched": "touched", "untracked": "touched", "commits": "touched", "limited": "agent",
        "failed": "agent", "raises": "agent", "long": "kinds", "lines": "kinds"}[case])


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
    assert lane_prreview.record_line(ws) == WITHDRAWN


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
        "it left without a kind are classified (1 editorial, 1 strengthened; the kinds are the repair agent's, "
        "each for the whole change from `main`); 1 unit the repair left alone keeps the kind the record gives it; "
        "2 earlier entries of the record are left out, replaced or classifying nothing.")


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
        f"The pull request's fingerprint record follows this repair (`{OWN}`): 1 earlier entry of the record is "
        "left out, replaced or classifying nothing.")
    assert lane_prreview.record_given(ws, tip) == ([], True)
    with merged(tmp_path, root, main, tip) as tree:
        assert fprecords.inspect(tree).ok
    # So does one that classified nothing at the head reviewed already.
    git(root, "reset", "-q", "--hard", new)
    kept = ws.job_dir / lane_prreview.FINGERPRINT_RECORD
    record = json.loads(kept.read_text())
    kept.write_text(json.dumps({**record, "stale": [[OWN, "section", "Alpha.1", cs[0]["from"], cs[0]["to"]]]}))
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD~1") == new
    assert tomllib.loads((root / OWN).read_text()) == tomllib.loads(entry(cs[1], "editorial", "a locator"))
    git(root, "reset", "-q", "--hard", new)
    # Where it cannot be removed, the reply says that the record was left.
    kept.write_text(json.dumps(record))
    real = fprecords.build
    monkeypatch.setattr(fprecords, "build", lambda *a, **k: dataclasses.replace(real(*a, **k), refused="no"))
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD") == new and lane_prreview.record_line(ws) == left_line("refused")


@needs_git
@pytest.mark.parametrize("limited", [True, False])
def test_a_unit_no_record_classified_is_worded_as_one(tmp_path, fake, monkeypatch, limited):  # noqa: F811
    """The pull request had no record: the unit the repair changes and the one that was unclassified at the head
    reviewed are both asked about."""
    cs = changes("Alpha", 2)
    root, _main, head = content(tmp_path)
    fake([cs[1]])
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    new = repaired(root, head)
    fake(cs)
    kinds_agent(lane, monkeypatch, ws, {"Alpha.1": "editorial", "Alpha.2": "strengthened"},
                result=SimpleNamespace(limited=limited, exit_code=0))
    lane.follow_record(job, ctx, ws, head)
    if limited:
        assert git(root, "rev-parse", "HEAD") == new and lane_prreview.record_line(ws) == left_line("agent")
        return
    [path] = git(root, "diff", "--name-only", new, "HEAD").split()
    assert path.startswith(fprecords.RECORDS + "/") and lane_prreview.record_line(ws) == (
        f"The pull request's fingerprint record follows this repair (`{path}`): 2 units of `TauCetiRoadmap/Alpha/` "
        "it left without a kind are classified (1 editorial, 1 strengthened; the kinds are the repair agent's, each "
        "for the whole change from `main`).")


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
    assert f"({WHY['refused']})" in lane_prreview.record_line(ws)
    # Why is kept in the job folder, and the round's log says only that it is there.
    why = {"refused": "the check did not read the kinds written", "errors": "an entry names no change",
           "problems": "an entry this change adds classifies nothing in it", "remaining": "units stay unclassified"}.get(case)
    if why:
        assert (ws.job_dir / lane_prreview.REPAIR_ERRORS).read_text() == why + "\n"
        assert not any(why in x for x in ws.extra["notes"]) and why not in (ws.job_dir / "requests.log").read_text()


@needs_git
@pytest.mark.parametrize("case", ["two-at-the-review", "second-classifies", "second-repeats"])
def test_with_several_records_of_its_own_the_record_is_left(tmp_path, fake, monkeypatch, case):  # noqa: F811
    """The worker reads kinds from one record file and the check from all: whatever the check makes of the two files,
    the reply says that the record was not checked, and counts nothing."""
    cs = changes("Alpha", 2)
    if case == "two-at-the-review":     # and the repair changes a unit the pull request had left alone
        own, added = {OWN: entry(cs[0], "editorial"), TWO: entry(cs[0], "editorial")}, None
        at_review, after, unclassified = [cs[0]], cs, 1
    else:
        own, at_review = {OWN: entry(cs[0], "editorial", "a") + entry(cs[1], "strengthened", "b")}, cs
        if case == "second-classifies":     # the repair gives the change it made its kind itself, in a file of its own
            added, after = entry(moved(cs[0]), "strengthened", "the hypothesis on p is added"), [moved(cs[0]), cs[1]]
        else:                               # no fingerprint moves, and the second file says what the first says
            added, after = entry(cs[0], "editorial", "a"), cs
        unclassified = 0
    root, main, head = content(tmp_path, own=own)
    fake(at_review)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    write(root, README, "# Alpha\n\nAlpha, revised and repaired.\n")
    if added:
        write(root, TWO, added)
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "repair")
    new = git(root, "rev-parse", "HEAD")
    fake(after)
    monkeypatch.setattr(lane, "run_agent", lambda *a, **k: pytest.fail("an agent ran"))
    lane.follow_record(job, ctx, ws, head)
    with merged(tmp_path, root, main, new) as tree:
        assert fprecords.inspect(tree).check.counts["unclassified"] == unclassified
    assert git(root, "rev-parse", "HEAD") == new and git(root, "status", "--short") == ""
    assert lane_prreview.record_line(ws) == lane_prreview.RECORD_SEVERAL.format(pr=7)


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


def gone(old, new):
    """How many entries of the record text `old` the text `new` lacks."""
    def held(text):
        record = tomllib.loads(text)
        return Counter(json.dumps([table, e], sort_keys=True) for table in ("section", "roadmap") for e in record.get(table, []))
    return (held(old) - held(new)).total()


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
        "kind the record gives it; 1 earlier entry of the record is left out, replaced or classifying nothing. "
        "1 other unit of `TauCetiRoadmap/Alpha/` has no kind in it: "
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
    assert lane_prreview.record_line(ws) == WITHDRAWN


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
    root, _main, _new, text, ws = entry_rewritten(tmp_path, fake, monkeypatch, also=True)
    assert gone(text, (root / OWN).read_text()) == 2        # the rewritten one, and the earlier one of Alpha.1
    assert "; 2 earlier entries of the record are left out, replaced or classifying nothing. " in lane_prreview.record_line(ws)


@needs_git
@pytest.mark.parametrize("case", ["kind-rewritten", "twice", "both-kinds"])
def test_the_reply_counts_what_the_two_texts_of_the_record_differ_by(tmp_path, fake, monkeypatch, case):  # noqa: F811
    """The repair changes the text of Alpha.1, and the record at its head holds: the set's entry under another kind;
    the set's entry twice, as the review found it; two entries that give the change of Alpha.2 both kinds."""
    cs = changes("Alpha", 3)
    bulk, first = roadmap_entry("Alpha", "editorial", 3, digest_of(cs), "wording"), "strengthened"
    if case == "both-kinds":
        cs, first = cs[:2], "editorial"
        own = entry(cs[0], "editorial") + entry(cs[1], "editorial", "wording")
        text = own + entry(cs[1], "strengthened", "the review's finding")
        rest, count, other = [], 3, "1 other unit of `TauCetiRoadmap/Alpha/` has"
    elif case == "twice":
        own = text = bulk * 2
        rest, count, other = [("Alpha.2", "editorial", "wording"), ("Alpha.3", "editorial", "wording")], 2, ""
    else:
        own, text = bulk, roadmap_entry("Alpha", "strengthened", 3, digest_of(cs), "the bound is sharper")
        rest, count, other = [], 1, "2 other units of `TauCetiRoadmap/Alpha/` have"
    root, _main, head = content(tmp_path, own={OWN: own})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    assert kept_states(ws) == ["editorial"] * len(cs)
    new = with_record(root, text)
    fake([moved(cs[0]), *cs[1:]])
    kinds_agent(lane, monkeypatch, ws, {"Alpha.1": first})
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD~1") == new and entries(root) == [("Alpha.1", first, ""), *rest]
    assert gone(text, (root / OWN).read_text()) == count
    assert lane_prreview.record_line(ws) == (
        f"The pull request's fingerprint record follows this repair (`{OWN}`): 1 unit of `TauCetiRoadmap/Alpha/` it "
        f"left without a kind is classified (1 {first}; the kinds are the repair agent's, each for the whole change from "
        "`main`); " + ("2 units the repair left alone keep the kind the record gives them; " if rest else "")
        + f"{count} earlier entr{'y' if count == 1 else 'ies'} of the record {'is' if count == 1 else 'are'} left out, "
        "replaced or classifying nothing."
        + (f" {other} no kind in it: `tauceti-roadmap fingerprints --pr 7` lists {'it' if other[0] == '1' else 'them'}."
           if other else ""))


def reading(tmp_path, root, main, head):
    """What the check reads of the merge of `head`: the units editorial, strengthened and unclassified, and the
    problems with the record."""
    with merged(tmp_path, root, main, head) as tree:
        counts = fprecords.inspect(tree).check.counts
    return tuple(counts.get(k, 0) for k in ("editorial", "strengthened", "unclassified", "problems"))


@needs_git
@pytest.mark.parametrize("case", ["other-folder", "other-folder-hidden", "both-kinds", "repairs-kind", "repairs-set",
                                  "one-carried"])
def test_no_record_is_written_that_takes_away_a_kind_the_check_reads(tmp_path, fake, monkeypatch, case):  # noqa: F811
    """The check reads a [[roadmap]] entry the worker does not carry, since a [[section]] entry of its roadmap
    classifies nothing or one change has both kinds. Written again, the record would lose it, and its units their
    kind: the record stays as the repair left it, and the reply says why."""
    cs, beta = changes("Alpha", 3), changes("Beta", 2)
    beta_set = roadmap_entry("Beta", "strengthened", 2, digest_of(beta), "the bound of Beta is sharper")
    sharper = roadmap_entry("Alpha", "strengthened", 2, digest_of(cs[1:3]), "the bound is sharper")
    if case == "other-folder":          # an entry of Beta classified nothing at the head reviewed already
        units, after = [cs[0], *beta], [moved(cs[0]), *beta]
        own = text = entry(cs[0], "editorial") + entry(change("Beta.9", 9), "editorial", "by the author") + beta_set
        read = (0, 2, 1, 2)
    elif case == "other-folder-hidden":     # eleven changes of Beta have both kinds, more than the check lists: which
        beta = changes("Beta", 13)          # of the others it reads through the set's entry it does not tell
        units, after = [cs[0], *beta], [moved(cs[0]), *beta]
        own = text = (entry(cs[0], "editorial") + "".join(entry(c, k) for c in beta[:11] for k in fprecords.KINDS)
                      + roadmap_entry("Beta", "strengthened", 2, digest_of(beta[11:]), "the bound of Beta is sharper"))
        read = (0, 2, 12, 12)
    elif case == "both-kinds":          # the repair gives the change of Alpha.2 its other kind too
        units, after = [*cs[:2], *beta], [moved(cs[0]), cs[1], *beta]
        own = entry(cs[0], "editorial") + entry(cs[1], "editorial", "wording") + beta_set
        text, read = own + entry(cs[1], "strengthened", "the review's finding"), (0, 2, 2, 2)
    elif case == "repairs-kind":        # it puts Alpha.1 back and has the set's entry say the other kind
        units, after = [*cs, beta[0]], [*cs[1:], beta[0]]
        one, other = entry(cs[0], "strengthened", "the hypothesis on p is added"), entry(beta[0], "editorial")
        own = one + roadmap_entry("Alpha", "editorial", 2, digest_of(cs[1:3]), "wording") + other
        text, read = one + sharper + other, (1, 2, 0, 1)
    elif case == "repairs-set":         # it puts Alpha.1 back, and writes the entry of the set that is left and one
        units, after = [*cs, beta[0]], [*cs[1:], beta[0]]           # for the earlier change of Alpha.1
        other = entry(beta[0], "editorial")
        own = roadmap_entry("Alpha", "editorial", 3, digest_of(cs), "wording") + other
        text, read = entry(cs[0], "strengthened", "the review's finding") + sharper + other, (1, 2, 0, 1)
    else:                               # it adds an entry for a change Alpha.1 does not have: Alpha.2 is carried
        units = after = cs[:2]
        own = roadmap_entry("Alpha", "editorial", 2, digest_of(units), "wording")
        text, read = own + entry(moved(cs[0], "9" * 12), "strengthened", "the review's finding"), (2, 0, 0, 1)
    root, main, head = content(tmp_path, own={OWN: own})
    fake(units)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    assert set(kept_states(ws)) <= set(fprecords.KINDS)
    new = with_record(root, text)
    fake(after)
    assert reading(tmp_path, root, main, new) == read
    # Told before any kind is asked for: no agent runs, in the cases where the repair changed a unit either.
    monkeypatch.setattr(lane, "run_agent", lambda *a, **k: pytest.fail("an agent ran"))
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD") == new and git(root, "status", "--short") == ""
    assert (root / OWN).read_text() == text and reading(tmp_path, root, main, "HEAD") == read
    assert lane_prreview.record_line(ws) == left_line("misread")
    assert not (ws.job_dir / lane_prreview.REPAIR_GIVEN).exists()


@needs_git
@pytest.mark.parametrize("case", ["same-change", "changed"])
def test_a_unit_the_check_classifies_is_neither_asked_about_nor_said_to_have_no_kind(
        tmp_path, fake, monkeypatch, case):  # noqa: F811
    """The check reads every unit through the set's entry, and the worker carries that entry no longer beside entries
    of its roadmap that classify nothing: the repair adds one a unit and moves no fingerprint, or it changes Alpha.1,
    rewrites the set's entry for it and leaves an entry for the change Alpha.1 had."""
    cs = changes("Alpha", 2)
    own = roadmap_entry("Alpha", "editorial", 2, digest_of(cs), "wording")
    root, main, head = content(tmp_path, own={OWN: own})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    assert kept_states(ws) == ["editorial", "editorial"]
    if case == "same-change":
        after, read = cs, (2, 0, 0, 2)
        text = own + "".join(entry(moved(c, "9" * 12), "strengthened", "the review's finding") for c in cs)
    else:
        after, read = [moved(cs[0]), cs[1]], (0, 2, 0, 1)
        text = roadmap_entry("Alpha", "strengthened", 2, digest_of(after), "sharper") + entry(cs[0], "editorial")
    new = with_record(root, text)
    fake(after)
    monkeypatch.setattr(lane, "run_agent", lambda *a, **k: pytest.fail("an agent ran"))
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD") == new and git(root, "status", "--short") == ""
    assert (root / OWN).read_text() == text and reading(tmp_path, root, main, new) == read
    assert lane_prreview.record_line(ws) == lane_prreview.RECORD_UNCHECKED.format(pr=7)


@needs_git
def test_units_the_check_reads_through_one_of_two_set_entries_are_not_said_to_have_no_kind(
        tmp_path, fake, monkeypatch):  # noqa: F811
    """The repair moves no fingerprint and adds a second entry for the roadmap, of the other kind and another digest,
    and an entry for Alpha.9, which has no change. The check reads both units through the first entry; the record says
    two kinds of them, so the worker knows only that they are classified, and carries neither."""
    cs = changes("Alpha", 2)
    own = roadmap_entry("Alpha", "editorial", 2, digest_of(cs), "wording")
    root, main, head = content(tmp_path, own={OWN: own})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    assert kept_states(ws) == ["editorial", "editorial"]
    text = (own + roadmap_entry("Alpha", "strengthened", 2, "0" * 64, "sharper")
            + entry(change("Alpha.9", 9), "strengthened", "the review's finding"))
    new = with_record(root, text)
    with merged(tmp_path, root, main, new) as tree:
        insp = fprecords.inspect(tree)
    assert (insp.check.counts["editorial"], insp.check.counts["unclassified"]) == (2, 0)
    assert [(t.state, t.read) for t in insp.transitions] == [(fprecords.UNCLASSIFIED, fprecords.CLASSIFIED)] * 2
    monkeypatch.setattr(lane, "run_agent", lambda *a, **k: pytest.fail("an agent ran"))
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD") == new and (root / OWN).read_text() == text
    assert lane_prreview.record_line(ws) == lane_prreview.RECORD_UNCHECKED.format(pr=7)


@needs_git
def test_carried_units_alone_have_the_record_written_again(tmp_path, fake, monkeypatch):  # noqa: F811
    """The repair moves no fingerprint and adds a [[section]] entry for Alpha.9, which has no change. The worker
    carries the set's entry no longer and both its units one by one; nothing is asked, and no entry is one the repair
    left with nothing to classify: the record is written again for the carried units alone."""
    cs = changes("Alpha", 2)
    bulk = roadmap_entry("Alpha", "editorial", 2, digest_of(cs), "wording")
    root, main, head = content(tmp_path, own={OWN: bulk})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    assert kept_states(ws) == ["editorial", "editorial"]
    new = with_record(root, bulk + entry(change("Alpha.9", 9), "strengthened", "the review's finding"))
    monkeypatch.setattr(lane, "run_agent", lambda *a, **k: pytest.fail("an agent ran"))
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD~1") == new and reading(tmp_path, root, main, new) == (2, 0, 0, 1)
    assert entries(root) == [("Alpha.1", "editorial", "wording"), ("Alpha.2", "editorial", "wording")]
    assert reading(tmp_path, root, main, "HEAD") == (2, 0, 0, 0)
    assert lane_prreview.record_line(ws) == (
        f"The pull request's fingerprint record follows this repair (`{OWN}`): 2 units the repair left alone keep the "
        "kind the record gives them; 2 earlier entries of the record are left out, replaced or classifying nothing.")


@needs_git
def test_the_entry_of_a_unit_put_back_goes_as_the_unit_without_a_kind_gets_one(tmp_path, fake, monkeypatch):  # noqa: F811
    """Alpha.2 has no kind, as the review found it, and the repair puts Alpha.1 back as the base has it:
    the agent is asked about Alpha.2 alone, and the entry of Alpha.1 is dropped."""
    cs = changes("Alpha", 2)
    text = entry(cs[0], "editorial")
    root, main, head = content(tmp_path, own={OWN: text})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    assert kept_states(ws) == ["editorial", "unclassified"]
    new = repaired(root, head)
    fake(cs[1:])
    kinds_agent(lane, monkeypatch, ws, {"Alpha.2": "strengthened"})
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD~1") == new and entries(root) == [("Alpha.2", "strengthened", "")]
    assert reading(tmp_path, root, main, new) == (0, 0, 1, 1) and reading(tmp_path, root, main, "HEAD") == (0, 1, 0, 0)


@needs_git
@pytest.mark.parametrize("case", ["missing", "stale", "left-over"])
def test_a_record_the_review_found_behind_is_written_though_the_repair_changed_nothing(
        tmp_path, fake, monkeypatch, case):  # noqa: F811
    """No repair commit. The record has no file, or its entry is for an earlier text, or its one
    entry has nothing left to classify: the record alone is written, and removed in the last case."""
    cs = changes("Alpha", 1)
    earlier = entry(moved(cs[0], "e" * 12), "strengthened", "the finite rank is dropped")
    root, main, head = content(tmp_path, own={} if case == "missing" else {OWN: earlier})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    if case == "left-over":
        fake()
        kept = ws.job_dir / lane_prreview.FINGERPRINT_RECORD
        kept.write_text(json.dumps({**json.loads(kept.read_text()), "units": []}))
    briefs = []
    kinds_agent(lane, monkeypatch, ws, {"Alpha.1": "strengthened"}, briefs)
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD~1") == head and git(root, "status", "--short") == ""
    [path] = git(root, "diff", "--name-only", head, "HEAD").split()
    assert path.startswith(fprecords.RECORDS + "/") and len(briefs) == (case != "left-over")
    if case == "left-over":
        assert not (root / OWN).exists()
    assert reading(tmp_path, root, main, "HEAD") == (0, int(case != "left-over"), 0, 0)
    assert "follows this repair" in lane_prreview.record_line(ws)


@needs_git
@pytest.mark.parametrize("settled", [True, False])
def test_a_stale_entry_of_another_folder_goes_once_its_changes_have_their_kinds(tmp_path, fake, monkeypatch, settled):  # noqa: F811
    """No repair commit, and in one record Alpha.1 and Beta.1 each have an entry for an earlier text. With a current
    entry each too, the first folder's round drops both; while Beta.1 has none, Alpha's round leaves the record, says
    so, and settles nothing."""
    alpha, beta = change("Alpha.1", 1), change("Beta.1", 1)
    current = entry(alpha, "editorial", "a locator") + (entry(beta, "strengthened", "sharper") if settled else "")
    text = current + entry(moved(alpha, "e" * 12), "editorial") + entry(moved(beta, "e" * 12), "editorial", "Beta's")
    root, main, head = content(tmp_path, own={OWN: text})
    fake([alpha, beta])
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    assert reading(tmp_path, root, main, head) == (1, int(settled), int(not settled), 2)
    monkeypatch.setattr(lane, "run_agent", lambda *a, **k: pytest.fail("an agent ran"))
    lane.follow_record(job, ctx, ws, head)
    tip = git(root, "rev-parse", "HEAD")
    if settled:
        assert git(root, "rev-parse", "HEAD~1") == head and tomllib.loads((root / OWN).read_text()) == tomllib.loads(current)
        assert reading(tmp_path, root, main, tip) == (1, 1, 0, 0) and not lane.record_failed(ws, tip)
    else:
        assert tip == head and (root / OWN).read_text() == text
        assert lane_prreview.record_line(ws) == left_line("waits") and lane.record_failed(ws, tip)


@needs_git
@pytest.mark.parametrize("case", ["set", "own-set", "old-digest", "with-a-section", "two-kinds", "count",
                                  "true-count", "hidden", "own-part", "own-part-count", "own-hidden", "own-mixed",
                                  "own-no-rule", "own-true-rule", "own-bulk-twice", "own-section-twice",
                                  "own-two-notes", "own-second-note",
                                  "own-section-second-note", "own-section-first-note", "own-section-two-notes",
                                  "own-list-key", "own-list-fp", "own-list-kind", "own-read-second-note",
                                  "own-read-two-notes"])
def test_a_record_the_check_stops_at_loses_no_kind_when_it_is_written_again(tmp_path, fake, monkeypatch, case):  # noqa: F811
    """A [[section]] entry has the check's placeholder for a kind, so the check reads nothing as classified. The kind
    and note of a [[roadmap]] entry are kept where its digest and count are of what the [[section]] entries leave of
    its roadmap and no entry of that digest gives another kind; else the record is left as it is, and no kind asked
    for."""
    placeholder, sharper = fprecords.PLACEHOLDER, ("strengthened", "sharper")
    alpha, beta = changes("Alpha", 2 if case.startswith("own-") and case != "own-set" else 1), changes("Beta", 2)
    first, rest = entry(alpha[0], placeholder), [("Beta.1", *sharper), ("Beta.2", *sharper)]

    def bulk(name, cs, count=None, kind="strengthened"):
        return roadmap_entry(name, kind, len(cs) if count is None else count, digest_of(cs), "sharper")

    twice, bare, noted = entry(alpha[0], "strengthened"), entry(alpha[-1], "strengthened"), entry(alpha[-1], *sharper)
    text, kept = {
        "set": (first + bulk("Beta", beta), rest),
        "own-set": (entry(beta[0], placeholder) + bulk("Alpha", alpha), [("Alpha.1", *sharper)]),
        "old-digest": (first + bulk("Beta", alpha), None),
        "with-a-section": (first + entry(beta[0], "editorial") + bulk("Beta", beta[1:]),
                           [("Beta.1", "editorial", ""), rest[1]]),
        "two-kinds": (first + bulk("Beta", beta, kind="editorial") + bulk("Beta", beta, 3), None),
        "count": (first + bulk("Beta", beta, 3), None),
        "true-count": (first + entry(beta[0], "editorial") + bulk("Beta", beta[1:], "true"), None),
        "hidden": (first + entry(beta[0], placeholder) + bulk("Beta", beta), None),
        "own-part": (first + bulk("Alpha", alpha[1:]), [("Alpha.2", *sharper)]),
        "own-part-count": (first + bulk("Alpha", alpha[1:], 2), None),
        "own-hidden": (first + bulk("Alpha", alpha), None),
        "own-mixed": (first + entry(alpha[-1], "editorial") + bulk("Alpha", alpha[:1]), None),
        "own-no-rule": (first + twice.replace("fp_rule = 1\n", "") + bulk("Alpha", alpha), None),
        "own-bulk-twice": (bulk("Alpha", alpha) + bulk("Alpha", alpha, kind=placeholder).replace("sharper", ""), None),
        "own-section-twice": (first + entry(alpha[0], *sharper), None),
        "own-two-notes": (first + bulk("Alpha", alpha[1:]) + bulk("Alpha", alpha[1:]).replace("sharper", "other"), None),
        "own-second-note": (first + bulk("Alpha", alpha[1:]).replace("sharper", "") + bulk("Alpha", alpha[1:]),
                            [("Alpha.2", *sharper)]),
        "own-section-second-note": (first + bare + noted, [("Alpha.2", *sharper)]),
        "own-section-first-note": (first + noted + bare, [("Alpha.2", *sharper)]),
        "own-section-two-notes": (first + noted + noted.replace("sharper", "other"), None),
        "own-list-key": (first + noted + bare.replace('key = "Alpha.2"', "key = []"), [("Alpha.2", *sharper)]),
        "own-list-fp": (first + noted + bare.replace(f'to_fp = "{alpha[-1]["to"]}"', "to_fp = []"),
                        [("Alpha.2", *sharper)]),
        "own-list-kind": (first + noted + bare.replace('kind = "strengthened"', "kind = []"), None),
        # (no placeholder: the check reads the record, and Alpha.1 has no entry)
        "own-read-second-note": (bare + noted, [("Alpha.2", *sharper)]),
        "own-read-two-notes": (noted + noted.replace("sharper", "other"), None),
        "own-true-rule": (first + twice.replace("fp_rule = 1", "fp_rule = true") + bulk("Alpha", alpha), None)}[case]
    if case.startswith("own-"):
        beta = beta[:1] if case == "own-set" else []
    root, main, head = content(tmp_path, own={OWN: text})
    fake([*alpha, *beta])
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    briefs = []
    kinds_agent(lane, monkeypatch, ws, {"Alpha.1": "editorial"}, briefs)
    lane.follow_record(job, ctx, ws, head)
    tip = git(root, "rev-parse", "HEAD")
    if kept is None:
        assert tip == head and (root / OWN).read_text() == text and not briefs
        assert lane_prreview.record_line(ws) == left_line("notes" if "two-notes" in case else "unread")
        assert lane.record_failed(ws, tip)
        return
    asked = [("Alpha.1", "editorial", "")] if case != "own-set" else []
    assert git(root, "rev-parse", "HEAD~1") == head and len(briefs) == len(asked)
    assert sorted(entries(root)) == sorted([*asked, *kept])
    assert reading(tmp_path, root, main, tip)[2:] == ((1, 0) if case == "own-set" else (0, 0))


@needs_git
@pytest.mark.parametrize("table", ["section", "roadmap"])
@pytest.mark.parametrize("notes, kept", [(["", "sharper"], "sharper"), (["sharper", ""], "sharper"),
                                         (["sharper", "sharper"], "sharper"), (["sharper", "other"], None),
                                         (["sharper", "other rule"], "sharper")])
def test_a_unit_the_repair_edits_keeps_the_one_note_of_its_entries(tmp_path, fake, monkeypatch, table, notes, kept):  # noqa: F811
    """Two entries classified Alpha.1 as strengthened; the repair edits its text, and the agent says so again."""
    was = change("Alpha.1", 1)
    text = [entry(was, "strengthened", n) if table == "section"
            else roadmap_entry("Alpha", "strengthened", 1, digest_of([was]), n) for n in notes]
    if notes[1] == "other rule":
        text[1] = text[1].replace("fp_rule = 1", "fp_rule = 2")
    root, _main, head = content(tmp_path, own={OWN: "".join(text)})
    fake([was])
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    new = repaired(root, head)
    fake([{**was, "to": "e" * 12}])
    briefs = []
    kinds_agent(lane, monkeypatch, ws, {"Alpha.1": "strengthened"}, briefs)
    lane.follow_record(job, ctx, ws, head)
    if kept is None:
        assert git(root, "rev-parse", "HEAD") == new and not briefs
        assert lane_prreview.record_line(ws) == left_line("notes")
    else:
        assert git(root, "rev-parse", "HEAD~1") == new and entries(root) == [("Alpha.1", "strengthened", kept)]


@needs_git
@pytest.mark.parametrize("said", fprecords.KINDS)
@pytest.mark.parametrize("case, edited, kept", [
    ("set", 2, {3}), ("set", 3, {2}), ("set-filled", 2, {3}), ("set-first-note", 2, {3}), ("set-second-note", 2, {3}),
    ("set-other-kind", 2, {3}), ("set-old-section", 2, {3}), ("sections", 2, {3}), ("read-other-kind", 2, {1, 3}),
    ("read-other-rule", 2, {1, 3}), ("set-two-notes", 2, "notes"), ("whole", 2, "earlier"), ("whole", 1, "earlier"),
    ("whole-twice", 2, "earlier"), ("section-twice", 1, "earlier"), ("section-dropped", 1, set()),
    ("read-count", 2, "earlier"), ("read-old-section", 2, "earlier"), ("no-answer", 2, "earlier")])
def test_a_repair_that_edits_one_unit_takes_no_kind_or_note_from_the_record(
        tmp_path, fake, monkeypatch, case, edited, kept, said):  # noqa: F811
    """The record calls units of Alpha strengthened, with a note, in [[roadmap]] or [[section]] entries, and the repair
    edits the text of one unit alone (`edited`). In most cases a [[section]] entry of Alpha.1 has the check's
    placeholder for a kind, so that the check stopped at the head reviewed; in those named "read-" it did not. The
    units `kept` are not asked about and keep both kind and note, and the edited one keeps its note when the agent
    says strengthened again; or the record is left as it is, for the reason `kept`, and no kind is asked for."""
    cs = changes("Alpha", 3)
    old = {**cs[2], "to": "d" * 12}                     # an earlier text of Alpha.3

    def bulk(some, note="sharper", kind="strengthened", count=None):
        return roadmap_entry("Alpha", kind, count or len(some), digest_of(some), note)

    first, rest = entry(cs[0], fprecords.PLACEHOLDER), bulk(cs[1:])
    text = {
        "set": first + rest, "set-filled": first + rest, "no-answer": first + rest,
        "set-first-note": first + rest + bulk(cs[1:], ""), "set-second-note": first + bulk(cs[1:], "") + rest,
        "set-two-notes": first + rest + bulk(cs[1:], "other"),
        "set-other-kind": first + rest + bulk(cs[:1], "", "editorial"),         # (its digest is of no current set)
        "set-old-section": first + rest + entry(old, "editorial"),
        "sections": first + entry(cs[1], "strengthened", "sharper") + entry(cs[2], "strengthened", "sharper"),
        "whole": first + bulk(cs), "whole-twice": bulk(cs) + bulk(cs, "", fprecords.PLACEHOLDER),
        "section-twice": first + entry(cs[0], "strengthened", "sharper"),
        "section-dropped": first + entry(cs[0], "strengthened", "sharper"),
        "read-other-kind": bulk(cs) + bulk(cs[:1], "", "editorial"),
        "read-other-rule": bulk(cs) + entry(cs[2], "editorial").replace("fp_rule = 1", "fp_rule = 2"),
        "read-count": bulk(cs, count=4), "read-old-section": bulk(cs) + entry(old, "editorial")}[case]
    root, main, head = content(tmp_path, own={OWN: text})
    fake(cs)
    if case == "no-answer":         # the review's run that is to print the sets does not end
        def early_sets(*a, **k):
            raise fprecords.TreeProblem("no sets")
        with monkeypatch.context() as m:
            m.setattr(fprecords, "early_sets", early_sets)
            lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    else:
        lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    if case == "set-filled":            # the repair gives the placeholder a kind itself
        text = text.replace(fprecords.PLACEHOLDER, "editorial")
    elif case == "section-dropped":     # the repair takes the entry that had a kind away
        text = first
    new = with_record(root, text)
    fake([{**c, "to": "e" * 12} if n == edited else c for n, c in enumerate(cs, 1)])
    briefs = []
    kinds_agent(lane, monkeypatch, ws, {f"Alpha.{n}": said for n in (1, 2, 3)}, briefs)
    lane.follow_record(job, ctx, ws, head)
    if isinstance(kept, str):
        assert git(root, "rev-parse", "HEAD") == new and (root / OWN).read_text() == text and not briefs
        assert lane_prreview.record_line(ws) == left_line(kept) and lane.record_failed(ws, new)
        return
    assert git(root, "rev-parse", "HEAD~1") == new and len(briefs) == 1
    note = "sharper" if said == "strengthened" and case != "section-dropped" else ""
    written = {n: (f"Alpha.{n}", "strengthened", "sharper") if n in kept
               else (f"Alpha.{n}", said, note if n == edited else "") for n in (1, 2, 3)}
    if case == "set-filled":
        written[1] = ("Alpha.1", "editorial", "")
    assert entries(root) == [written[n] for n in (1, 2, 3)]
    assert reading(tmp_path, root, main, "HEAD")[2:] == (0, 0)
    asked = json.loads((ws.job_dir / lane_prreview.REPAIR_GIVEN).read_text())["given"]
    assert [u["key"] for u in asked] == [f"Alpha.{n}" for n in (1, 2, 3)
                                         if n not in kept and (n, case) != (1, "set-filled")]


@needs_git
def test_a_stale_entry_goes_though_the_folder_reviewed_is_new(tmp_path, fake, monkeypatch):  # noqa: F811
    """The pull request adds Alpha, and its record holds what is left of a change of Beta it took back."""
    root, _main, head = content(tmp_path, own={OWN: entry(change("Beta.1", 1), "editorial")})
    fake()
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    monkeypatch.setattr(lane_prreview, "on_branch", lambda *a: False)
    monkeypatch.setattr(lane, "run_agent", lambda *a, **k: pytest.fail("an agent ran"))
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD~1") == head and not (root / OWN).exists()
    assert "follows this repair" in lane_prreview.record_line(ws)


@needs_git
def test_a_unit_that_shares_its_key_gets_neither_kind_nor_note_of_the_other(tmp_path, fake, monkeypatch):  # noqa: F811
    """Two units of Alpha have one key. The pull request changed the first, with a note; the repair changes the
    second, whose text on the base is another."""
    first = change("Alpha.A1", 3)
    second = {**change("Alpha.A1", 9), "from": "d" * 12, "to": "e" * 12}
    root, main, head = content(tmp_path, own={OWN: entry(first, "editorial", "the group identity")})
    fake([first])
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    before, _stale = lane.kept_units(ws)
    new = repaired(root, head)
    fake([first, second])
    with merged(tmp_path, root, main, new) as tree:
        insp = fprecords.inspect(tree)
    asked, same = fprecords.repair_units(insp, README, before)
    assert [t.transition for t in asked] == [("Alpha.A1", "d" * 12, "e" * 12)] and same == {}
    template = fprecords.repair_template(7, insp, asked, before)
    assert "called this unit: " not in template and "its key names several units" in template
    kinds_agent(lane, monkeypatch, ws, {"Alpha.A1": "editorial"})
    lane.follow_record(job, ctx, ws, head)
    assert sorted(entries(root)) == [("Alpha.A1", "editorial", ""), ("Alpha.A1", "editorial", "the group identity")]
    # Kinds kept for a carry are read the same way; the same text on the base twice tells nothing either.
    given = [{"key": "Alpha.A1", "from_fp": "d" * 12, "to_fp": "e" * 12, "kind": "editorial", "note": ""}]
    assert fprecords.kept_kinds(given, asked, {}, before, insp.own_record).transitions[asked[0].transition][1] == ""
    asked[0].from_fp = first["from"]
    assert fprecords.told_apart(insp, before) == []


def test_a_deferred_finding_about_the_record_stands_and_the_brief_says_which_to_raise_again():
    kind = {"id": "D01", "severity": "", "title": "`strengthened` for a rewording", "raised": "j",
            "where": "goals/fingerprint-changes/A.toml"}
    other = {**kind, "id": "D02", "title": "a lemma", "where": "TauCetiRoadmap/Beta"}
    review = "# Review\n\n## Deferred findings\n\n- D01 — stands\n"
    assert lane_prreview.new_deferred(review, "", "k", [kind]) == []        # (written after those that stand)
    assert lane_prreview.deferred_entries([kind]) == [kind]
    text = lane_prreview.deferred_text([kind, other], True)
    assert text.endswith(lane_prreview.DEFERRED_RECORD) and "raise it again" in text and "wrong stands" in text
    assert lane_prreview.DEFERRED_RECORD not in lane_prreview.deferred_text([kind, other])
    assert lane_prreview.DEFERRED_RECORD not in lane_prreview.deferred_text([other], True)


@needs_git
def test_a_unit_given_the_kind_of_a_rewritten_entry_gets_no_note_from_it(tmp_path, fake, monkeypatch):  # noqa: F811
    """The repair rewrites the kind and the note of Alpha.1's entry and changes its text too: the entry is not the one
    that classified the unit, whatever kind the agent now gives."""
    cs = changes("Alpha", 1)
    root, _main, head = content(tmp_path, own={OWN: entry(cs[0], "editorial", "a locator")})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    with_record(root, entry(cs[0], "strengthened", "the bound is sharper"))
    fake([moved(cs[0])])
    kinds_agent(lane, monkeypatch, ws, {"Alpha.1": "strengthened"})
    lane.follow_record(job, ctx, ws, head)
    assert entries(root) == [("Alpha.1", "strengthened", "")]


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
    """Two entries classified nothing at the head reviewed already, one of them of another folder whose change has
    no kind yet. With nothing else to do they stay, and the reply says so; when the record is written
    again they go, and the reply counts them with the one
    of the unit classified again."""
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
    assert git(root, "rev-parse", "HEAD") == new and (root / OWN).read_text() == text
    assert lane_prreview.record_line(ws) == left_line("waits")
    fake([moved(cs[0]), beta])
    kinds_agent(lane, monkeypatch, ws, {"Alpha.1": "editorial"})
    lane.follow_record(job, ctx, ws, head)
    assert entries(root) == [("Alpha.1", "editorial", "")] and gone(text, (root / OWN).read_text()) == 3
    assert lane_prreview.record_line(ws).endswith(
        "for the whole change from `main`); 3 earlier entries of the record are left out, replaced or classifying nothing.")


@needs_git
def test_the_sentence_on_a_record_left_counts_nothing(tmp_path, fake, monkeypatch):  # noqa: F811
    """The check reads the set's entry (Alpha.2 and Alpha.3 are what is left of the changes), and the worker, which
    carries nothing beside an entry that classifies nothing, does not: a count would say what the check does not."""
    cs = changes("Alpha", 3)
    text = entry(cs[0], "strengthened") + roadmap_entry("Alpha", "editorial", 2, digest_of(cs[1:3]), "wording")
    root, main, head = content(tmp_path, own={OWN: text})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    new = repaired(root, head)
    fake(cs[1:])                        # the repair put Alpha.1 back as the base has it
    with merged(tmp_path, root, main, new) as tree:
        insp = fprecords.inspect(tree)
    assert insp.check.counts["unclassified"] == 0 and [t.key for t in insp.unclassified] == ["Alpha.2", "Alpha.3"]
    real = fprecords.build
    monkeypatch.setattr(fprecords, "build", lambda *a, **k: dataclasses.replace(real(*a, **k), refused="no"))
    monkeypatch.setattr(lane, "run_agent", lambda *a, **k: pytest.fail("an agent ran"))
    lane.follow_record(job, ctx, ws, head)
    assert git(root, "rev-parse", "HEAD") == new and lane_prreview.record_line(ws) == left_line("refused")


@needs_git
@pytest.mark.parametrize("case", ["unlink", "sentence", "kinds", "rev-parse", "diff", "reset", "reset-refused"])
def test_nothing_of_the_step_fails_the_repair(tmp_path, fake, monkeypatch, case):  # noqa: F811
    """A file of the job folder that cannot be removed or written, a git command that runs past its time or cannot be
    run: the step returns, and the worktree is at the repair's commit or at the record's on top of it. The sentence of
    an earlier attempt speaks no more, but where it is itself the file that cannot be removed: then it stays."""
    cs = changes("Alpha", 1)
    root, _main, head = content(tmp_path, own={OWN: entry(cs[0], "editorial")})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    new = repaired(root, head)
    fake([moved(cs[0])])
    kinds_agent(lane, monkeypatch, ws, {"Alpha.1": "editorial"})
    said, runs = ws.job_dir / lane_prreview.REPAIR_RECORD, len(fake.calls())
    said.write_text("The sentence of an earlier attempt.\n")
    command = case.removesuffix("-refused")
    unlink, write_kept, run_git, stopped = Path.unlink, lane_prreview.write_kept, lane_prreview.gitops.git, []

    def no_unlink(self, missing_ok=False):
        if self == said:
            raise PermissionError("the job folder is read-only")
        return unlink(self, missing_ok=missing_ok)

    def no_write(path, text):
        if path.name == {"sentence": lane_prreview.REPAIR_RECORD, "kinds": lane_prreview.REPAIR_GIVEN}[case]:
            raise PermissionError("the job folder is read-only")
        return write_kept(path, text)

    def slow_git(cwd, *args, **kw):
        if not stopped and cwd == root and args[0] == command:  # (the first command of that name in the worktree)
            stopped.append(args)
            if case != command:
                raise PermissionError("git cannot be run")
            raise subprocess.TimeoutExpired(["git", *args], 1)
        return run_git(cwd, *args, **kw)
    with monkeypatch.context() as m:
        if case == "unlink":
            m.setattr(Path, "unlink", no_unlink)
        elif case in ("sentence", "kinds"):
            m.setattr(lane_prreview, "write_kept", no_write)
        else:
            m.setattr(lane_prreview.gitops, "git", slow_git)
        lane.follow_record(job, ctx, ws, head)
    tip, line = git(root, "rev-parse", "HEAD"), lane_prreview.record_line(ws)
    if case in ("unlink", "rev-parse", "diff"):
        assert tip == new and len(fake.calls()) == runs                 # the check did not run
        assert line == {"unlink": "The sentence of an earlier attempt.", "rev-parse": "",
                        "diff": lane_prreview.RECORD_UNCHECKED.format(pr=7)}[case]
    else:
        assert git(root, "rev-parse", "HEAD~1") == new and git(root, "diff", "--name-only", new, tip) == OWN
        follows = f"The pull request's fingerprint record follows this repair (`{OWN}`): 1 unit "
        assert line == "" if case == "sentence" else line.startswith(follows)
        assert lane_prreview.record_given(ws, tip)[1] == (command == "reset")
    if stopped:
        assert stopped[0][:2] == {"rev-parse": ("rev-parse", "HEAD"), "diff": ("diff", "--name-only"),
                                  "reset": ("reset", "-q")}[command]
    assert git(root, "status", "--short") == ""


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
    assert git(root, "rev-parse", "HEAD") == new and f"({WHY['kinds']})" in said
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
    assert f"({WHY['touched']})" in lane_prreview.record_line(ws)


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
        lane_prreview.RECORD_UNCHECKED.format(pr=7) if case == "broken" else WITHDRAWN)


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


def test_a_unit_without_a_note_of_the_agents_gets_the_one_the_record_it_is_written_on_has():
    a, b, c = "a" * 12, "b" * 12, "c" * 12
    one, two = ("Alpha.1", a, c), ("Alpha.2", a, c)
    before = [unit("Alpha.1", a, b, note="as the review read it"), unit("Alpha.2", a, b, entry=SET)]
    record = {"section": [{"key": "Alpha.1", "from_fp": a, "to_fp": b, "kind": "editorial", "note": "as it is now"}],
              "roadmap": [{**SET, "note": "the set"}]}

    def noted(want, before, record, kind="editorial", note=""):
        kinds = fprecords.Kinds(transitions={one: (kind, note, 4), two: ("editorial", "", 9)})
        fprecords.record_notes(kinds, want, before, record)
        return kinds.transitions[one], kinds.transitions[two]
    bare = ("editorial", "", 4), ("editorial", "", 9)
    assert noted({one, two}, before, record) == (("editorial", "as it is now", 4), ("editorial", "the set", 9))
    assert noted({one}, before, record) == (("editorial", "as it is now", 4), bare[1])      # those asked about alone
    assert noted({one}, before, record, note="the agent's")[0] == ("editorial", "the agent's", 4)
    assert noted({one}, before, record, kind="strengthened")[0] == ("strengthened", "", 4)      # another kind
    # The entry is gone from the record, nothing was kept, or the key named two units then: never the note kept.
    for was, now in ((before, {}), (before, None), (None, record), (["x", {"key": "Alpha.1"}], record)):
        assert noted({one, two}, was, now) == bare
    assert noted({one}, [*before, unit("Alpha.1", a, c)], record) == bare
    # The kinds kept for a carry: the same, and what the agent wrote is kept apart as it was given.
    given = [{"key": t[0], "from_fp": a, "to_fp": c, "kind": "editorial", "note": note}
             for t, note in ((one, ""), (two, "the agent's"))]
    asked, same = [SimpleNamespace(transition=t) for t in (one, two)], {("Alpha.3", a, b): ("editorial", "a locator")}
    for now, note in ((record, "as it is now"), ({}, "")):
        kinds = fprecords.kept_kinds(given, asked, same, before, now)
        assert kinds.transitions == {one: ("editorial", note, 0), two: ("editorial", "the agent's", 0),
                                     ("Alpha.3", a, b): ("editorial", "a locator", 0)}
        assert kinds.own_notes == {one: "", two: "the agent's"}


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
    assert lane_prreview.record_line(ws) == left_line("moved")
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


FOO_README = "TauCetiRoadmap/Foo/README.md"


def readme_steps(commits=1):
    """A repair of Foo's README in `commits` commits: (message, path -> text) each."""
    return [(f"Foo: review repairs ({n + 1})", {FOO_README: "# Foo\n\nFor every odd prime p.\n" + "More.\n" * n})
            for n in range(commits)]


def whole_agent(monkeypatch, set_, after, labels, steps, limited=False):
    """The repair agent (it makes the commits `steps`, and from then on the check finds `after`) and its further run,
    which calls each unit editorial or, with `limited`, meets a usage limit."""
    def run_agent(self, ctx, ws, brief, label="", model=""):
        labels.append(label)
        if label == "repair-kinds":
            path = ws.scratch / lane_prreview.REPAIR_KINDS
            path.write_text(path.read_text().replace('kind = ""', 'kind = "editorial"'))
            return SimpleNamespace(exit_code=0, limited=limited, seconds=1.0, timed_out=False)
        for message, files in steps:
            for path, text in files.items():
                write(ws.workdir, path, text)
            sh(ws.workdir, "add", "-A")
            sh(ws.workdir, "commit", "-q", "-m", message)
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
    whole_agent(monkeypatch, fake, [FOO, CLOCKS] if move else [FOO], labels, readme_steps(commits))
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


def subjects_of(rh, head):
    """The subjects of the commits the pull request gained since `head`, the last one first."""
    return sh(rh.content, "log", "--format=%s", f"{head}..{rh.head(905)}").splitlines()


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
def test_with_no_readable_kinds_kept_every_commit_is_carried_as_it_is(hub, fake, monkeypatch, tmp_path, case):  # noqa: F811
    """The step wrote a record, and what it kept is lost or of an earlier form: its commit goes along, beside the
    record file the branch gained, and the sentence of the head before the carry gives way."""
    rh, head, job, ctx, lane, ws, _labels = whole_repair(hub, fake, monkeypatch, tmp_path, commits=2)
    real, calls = lane_prreview.PRReviewLane.follow_record, []

    def follow_record(self, job_, ctx_, ws_, since, given=None):
        calls.append(given)
        real(self, job_, ctx_, ws_, since, given)
        path = ws_.job_dir / lane_prreview.REPAIR_GIVEN
        kept = json.loads(path.read_text())
        if case == "missing":
            path.unlink()
        else:                           # (an earlier form of the file was the list of the kinds alone)
            path.write_text("" if case == "empty" else json.dumps(kept["given"]))
    monkeypatch.setattr(lane_prreview.PRReviewLane, "follow_record", follow_record)
    result = lane.deliver(job, ctx, ws)
    assert result.status == "submitted", result.detail
    new, files, said = pushed(rh)
    assert calls == [None]              # no kind is known to write the record again from
    assert subjects_of(rh, head) == [lane_prreview.RECORD_MESSAGE, "Foo: review repairs (2)", "Foo: review repairs (1)",
                                     "a change made meanwhile"]
    assert len(files) == 2 and FOO_RECORD in files and files_of(rh, new) == [f for f in files if f != FOO_RECORD]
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
    assert subjects_of(rh, head) == [lane_prreview.RECORD_MESSAGE, "Foo: review repairs (2)", "Foo: review repairs (1)",
                                     "a change made meanwhile"]
    assert sh(rh.content, "show", f"{new}:TauCetiRoadmap/Foo/README.md") == "# Foo\n\nFor every odd prime p.\nMore."
    record = tomllib.loads(sh(rh.content, "show", f"{new}:{FOO_RECORD}"))
    assert [e["key"] for e in record["section"]] == ["Clocks.1.1", "Foo.1"]
    assert len(said) == 1 and said[0].startswith(f"The pull request's fingerprint record follows this repair (`{FOO_RECORD}`)")


FOO_OLD = {**FOO, "to": "b" * 12}       # the change of Foo.1 at the head reviewed, where FOO is that of the repair
FOO_TWO = {**change("Foo.2", 5), "from": "d" * 12, "to": "e" * 12}
BAR = ("TauCetiRoadmap/Bar/README.md", "# Bar\n\nChanged meanwhile.\n")


def recorded_repair(hub, fake, monkeypatch, tmp_path, record, units, after, steps, move, limited=False):  # noqa: F811
    """A review of Foo ready to be delivered at a head whose record is `record` and whose changes are `units`, those of
    Foo all editorial there. The repair makes the commits `steps` (then the check finds `after`), and meanwhile the
    branch gains `move` (a path and its text). As `whole_repair` returns it."""
    with_the_check(hub, tmp_path)
    work = tmp_path / "author-record"
    sh(tmp_path, "clone", "-q", "-b", ROADMAP_BRANCH, str(hub.content), str(work))
    write(work, FOO_RECORD, record)
    sh(work, "add", "-A")
    sh(work, "commit", "-q", "-m", "the record")
    sh(work, "push", "-q", "origin", f"HEAD:refs/heads/{ROADMAP_BRANCH}")
    rh, head, job = repair_setup(hub, monkeypatch, tmp_path)
    fake(units)
    labels = []
    whole_agent(monkeypatch, fake, after, labels, steps, limited)
    moving(monkeypatch, tmp_path, rh, *move)
    ctx = pool_ctx(rh)
    lane = lane_for(job)
    ws = reviewed(lane, job, ctx, head)
    assert kept_states(ws) == ["editorial"] * sum(u["file"] == FOO_README for u in units)
    return rh, head, job, ctx, lane, ws, labels


def checked(rh, tmp_path):
    """The check's reading of the merge of the head pushed."""
    main, new = sh(rh.content, "rev-parse", "refs/heads/main"), rh.head(905)
    with fprecords.MergedTree(rh.content, "main", head=new, base=main, work=tmp_path / "pushed") as tree:
        return fprecords.inspect(tree)


@needs_git
@pytest.mark.parametrize("case", ["entry-left-out", "set-as-sections"])
def test_a_record_that_was_left_is_said_to_be_unchecked_once_the_repair_is_carried(
        hub, fake, monkeypatch, tmp_path, case):  # noqa: F811
    """The kinds run met a usage limit, and another folder's repair wrote the record again meanwhile, without an entry
    that classified nothing or with the set's entry as one entry a unit. The reply speaks of the head pushed, and
    both commits of the repair are there."""
    if case == "entry-left-out":
        units, after, written = [FOO_OLD], [FOO], entry(FOO_OLD, "editorial")
        record = written + entry({**change("Foo.9", 9), "from": "1" * 12, "to": "2" * 12}, "editorial")
    else:
        units, after = [FOO_OLD, FOO_TWO], [FOO, FOO_TWO]
        record = roadmap_entry("Foo", "editorial", 2, digest_of(units), "wording")
        written = entry(FOO_OLD, "editorial", "wording") + entry(FOO_TWO, "editorial", "wording")
    rh, head, job, ctx, lane, ws, labels = recorded_repair(
        hub, fake, monkeypatch, tmp_path, record, units, after, readme_steps(2), (FOO_RECORD, written), limited=True)
    result = lane.deliver(job, ctx, ws)
    assert result.status == "submitted", result.detail
    new, files, said = pushed(rh)
    assert labels.count("repair-kinds") == 1 and said == [lane_prreview.RECORD_UNCHECKED.format(pr=905)]
    assert subjects_of(rh, head) == ["Foo: review repairs (2)", "Foo: review repairs (1)", "a change made meanwhile"]
    assert files == [FOO_RECORD] and sh(rh.content, "show", f"{new}:{FOO_RECORD}") == written.strip()


@needs_git
def test_a_carry_with_nothing_kept_and_nothing_said_keeps_every_commit_and_says_nothing(
        hub, fake, monkeypatch, tmp_path):  # noqa: F811
    record = entry(FOO_OLD, "editorial")
    rh, head, job, ctx, lane, ws, labels = recorded_repair(
        hub, fake, monkeypatch, tmp_path, record, [FOO_OLD], [FOO_OLD], readme_steps(2), BAR)
    result = lane.deliver(job, ctx, ws)
    assert result.status == "submitted", result.detail
    new, _files, said = pushed(rh)
    assert labels == ["repair"] and said == []
    assert not (ws.job_dir / lane_prreview.REPAIR_GIVEN).exists()
    assert subjects_of(rh, head) == ["Foo: review repairs (2)", "Foo: review repairs (1)", "a change made meanwhile"]
    assert sh(rh.content, "show", f"{new}:{FOO_README}") == "# Foo\n\nFor every odd prime p.\nMore."


@needs_git
def test_a_carry_keeps_a_commit_of_the_repair_that_looks_like_the_records(hub, fake, monkeypatch, tmp_path):  # noqa: F811
    """The repair brings the record up to date itself, in a commit named as the worker names its own."""
    record = entry(FOO, "strengthened", "the hypothesis on p is added")
    steps = [*readme_steps(), (lane_prreview.RECORD_MESSAGE, {FOO_RECORD: record})]
    rh, head, job, ctx, lane, ws, labels = recorded_repair(
        hub, fake, monkeypatch, tmp_path, entry(FOO_OLD, "editorial"), [FOO_OLD], [FOO], steps, BAR)
    result = lane.deliver(job, ctx, ws)
    assert result.status == "submitted", result.detail
    new, files, said = pushed(rh)
    assert labels == ["repair"] and said == []          # the step had nothing to do, and nothing to say
    assert subjects_of(rh, head) == [lane_prreview.RECORD_MESSAGE, "Foo: review repairs (1)", "a change made meanwhile"]
    assert files == [FOO_RECORD] and sh(rh.content, "show", f"{new}:{FOO_RECORD}") == record.strip()
    assert checked(rh, tmp_path).ok


@needs_git
def test_a_unit_put_back_leaves_no_entry_on_a_head_that_wrote_the_sets_entry_a_unit_at_a_time(
        hub, fake, monkeypatch, tmp_path):  # noqa: F811
    """Foo.1 and Foo.2 have their kind from the roadmap's entry, and the repair puts Foo.1 back as the base has it.
    Another folder's repair wrote the set's entry as one entry a unit meanwhile: on that head the entry of Foo.1
    classifies nothing, and is left out as the set's entry was on the head before."""
    units = [FOO_OLD, FOO_TWO]
    written = [entry(c, "editorial", "wording") for c in units]
    rh, head, job, ctx, lane, ws, labels = recorded_repair(
        hub, fake, monkeypatch, tmp_path, roadmap_entry("Foo", "editorial", 2, digest_of(units), "wording"), units,
        [FOO_TWO], readme_steps(), (FOO_RECORD, "".join(written)))
    result = lane.deliver(job, ctx, ws)
    assert result.status == "submitted", result.detail
    new, files, said = pushed(rh)
    assert labels == ["repair"] and files == [FOO_RECORD]
    assert subjects_of(rh, head) == [lane_prreview.RECORD_MESSAGE, "Foo: review repairs (1)", "a change made meanwhile"]
    assert tomllib.loads(sh(rh.content, "show", f"{new}:{FOO_RECORD}")) == tomllib.loads(written[1])
    assert said == [f"The pull request's fingerprint record follows this repair (`{FOO_RECORD}`): 1 earlier entry of the "
                    "record is left out, replaced or classifying nothing."]
    assert checked(rh, tmp_path).ok


@needs_git
def test_a_kind_the_move_took_away_is_not_said_to_be_the_repairs_doing(hub, fake, monkeypatch, tmp_path):  # noqa: F811
    """The repair puts Foo.1 back as the base has it and touches no record; meanwhile another commit empties the
    record. On the carried head Foo.2 has no kind, by that commit: the reply says so and names nobody."""
    units, emptied = [FOO_OLD, FOO_TWO], "# the entries are being written again\n"
    rh, head, job, ctx, lane, ws, labels = recorded_repair(
        hub, fake, monkeypatch, tmp_path, "".join(entry(c, "editorial") for c in units), units, [FOO_TWO],
        readme_steps(), (FOO_RECORD, emptied))
    result = lane.deliver(job, ctx, ws)
    assert result.status == "submitted", result.detail
    new, _files, said = pushed(rh)
    assert labels == ["repair"] and subjects_of(rh, head) == ["Foo: review repairs (1)", "a change made meanwhile"]
    assert files_of(rh, new) == [FOO_README] and files_of(rh, f"{new}~1") == [FOO_RECORD]
    assert sh(rh.content, "show", f"{new}:{FOO_RECORD}") == emptied.strip()
    assert [t.key for t in checked(rh, tmp_path).unclassified] == ["Foo.2"]
    assert said == [
        "Units of `TauCetiRoadmap/Foo/` that the pull request's fingerprint record classified at the head reviewed, "
        "and whose change is the same now, have no kind in the record any more. The record is left as it is: "
        "`tauceti-roadmap fingerprints --pr 905` lists them."]


@needs_git
@pytest.mark.parametrize("case", ["note-changed", "note-removed", "entry-removed"])
def test_a_note_is_read_from_the_record_of_the_head_the_repair_is_carried_onto(
        hub, fake, monkeypatch, tmp_path, case):  # noqa: F811
    """The agent gives Foo.1 the kind the record called it, and no note; another commit changes the note of the
    earlier entry meanwhile, or removes it, or the entry."""
    old = "the hypothesis is reworded"
    note = "the hypothesis is reworded, for odd p" if case == "note-changed" else ""
    meanwhile = entry(FOO_OLD, "editorial", note)
    if case == "entry-removed":
        meanwhile = "# the entries are being written again\n"
    rh, head, job, ctx, lane, ws, labels = recorded_repair(
        hub, fake, monkeypatch, tmp_path, entry(FOO_OLD, "editorial", old), [FOO_OLD], [FOO], readme_steps(),
        (FOO_RECORD, meanwhile))
    real, calls = lane_prreview.PRReviewLane.follow_record, []

    def follow_record(self, job_, ctx_, ws_, since, given=None):
        real(self, job_, ctx_, ws_, since, given)
        kept = json.loads((ws_.job_dir / lane_prreview.REPAIR_GIVEN).read_text())["given"]
        calls.append((given, kept, tomllib.loads((ws_.workdir / FOO_RECORD).read_text())["section"][0].get("note", "")))
    monkeypatch.setattr(lane_prreview.PRReviewLane, "follow_record", follow_record)
    result = lane.deliver(job, ctx, ws)
    assert result.status == "submitted", result.detail
    # On the head reviewed the entry has the note of the record there; what is kept is that the agent gave none.
    kept = [{"key": "Foo.1", "from_fp": "a" * 12, "to_fp": "c" * 12, "kind": "editorial", "note": ""}]
    assert calls == [(None, kept, old), (kept, kept, note)] and labels.count("repair-kinds") == 1
    new, _files, said = pushed(rh)
    assert subjects_of(rh, head) == [lane_prreview.RECORD_MESSAGE, "Foo: review repairs (1)", "a change made meanwhile"]
    assert tomllib.loads(sh(rh.content, "show", f"{new}:{FOO_RECORD}")) == tomllib.loads(entry(FOO, "editorial", note))
    [line] = said
    assert line.startswith(f"The pull request's fingerprint record follows this repair (`{FOO_RECORD}`)")
    assert checked(rh, tmp_path).ok


@needs_git
def test_the_note_of_a_sets_entry_is_kept_on_a_head_that_wrote_it_a_unit_at_a_time(
        hub, fake, monkeypatch, tmp_path):  # noqa: F811
    """Foo.1 and Foo.2 have their kind and note from the roadmap's entry; the agent gives Foo.1 that kind again and no
    note. Another folder's repair wrote the set's entry as one entry a unit meanwhile: on that head the note of Foo.1
    is in the entry for its earlier change."""
    units = [FOO_OLD, FOO_TWO]
    written = entry(FOO_OLD, "editorial", "wording, as moved") + entry(FOO_TWO, "editorial", "wording")
    rh, head, job, ctx, lane, ws, labels = recorded_repair(
        hub, fake, monkeypatch, tmp_path, roadmap_entry("Foo", "editorial", 2, digest_of(units), "wording"), units,
        [FOO, FOO_TWO], readme_steps(), (FOO_RECORD, written))
    real, notes = lane_prreview.PRReviewLane.follow_record, []

    def follow_record(self, job_, ctx_, ws_, since, given=None):
        real(self, job_, ctx_, ws_, since, given)
        held = tomllib.loads((ws_.workdir / FOO_RECORD).read_text())["section"]
        notes.append((given is None, [(e["key"], e["to_fp"][:1], e.get("note", "")) for e in held]))
    monkeypatch.setattr(lane_prreview.PRReviewLane, "follow_record", follow_record)
    result = lane.deliver(job, ctx, ws)
    assert result.status == "submitted", result.detail
    assert labels.count("repair-kinds") == 1
    assert subjects_of(rh, head) == [lane_prreview.RECORD_MESSAGE, "Foo: review repairs (1)", "a change made meanwhile"]
    # (the note as the record of each head has it)
    assert notes == [(True, [("Foo.1", "c", "wording"), ("Foo.2", "e", "wording")]),
                     (False, [("Foo.1", "c", "wording, as moved"), ("Foo.2", "e", "wording")])]
    assert checked(rh, tmp_path).ok


@needs_git
def test_a_carry_onto_a_record_the_worker_does_not_read_as_the_check_does_leaves_it(
        hub, fake, monkeypatch, tmp_path):  # noqa: F811
    """The first call writes the record. Meanwhile another commit adds an entry for a change Clocks does not have
    beside the entry of that roadmap, which the check still reads and the worker carries no longer: on the carried
    head the record is left as that commit has it, and the reply says why."""
    record = entry(FOO_OLD, "editorial") + roadmap_entry("Clocks", "editorial", 1, digest_of([CLOCKS]), "ticks")
    meanwhile = record + entry(change("Clocks.9", 9), "editorial")
    rh, head, job, ctx, lane, ws, labels = recorded_repair(
        hub, fake, monkeypatch, tmp_path, record, [FOO_OLD, CLOCKS], [FOO, CLOCKS], readme_steps(),
        (FOO_RECORD, meanwhile))
    real, lines = lane_prreview.PRReviewLane.follow_record, []

    def follow_record(self, job_, ctx_, ws_, since, given=None):
        real(self, job_, ctx_, ws_, since, given)
        lines.append((given is None, lane_prreview.record_line(ws_)))
    monkeypatch.setattr(lane_prreview.PRReviewLane, "follow_record", follow_record)
    result = lane.deliver(job, ctx, ws)
    assert result.status == "submitted", result.detail
    new, _files, said = pushed(rh)
    (first, line), again = lines
    assert first and line.startswith("The pull request's fingerprint record follows this repair")
    assert again == (False, left_line("misread", 905)) and said == [left_line("misread", 905)]
    assert labels.count("repair-kinds") == 1
    assert subjects_of(rh, head) == ["Foo: review repairs (1)", "a change made meanwhile"]
    assert sh(rh.content, "show", f"{new}:{FOO_RECORD}") == meanwhile.strip()
    insp = checked(rh, tmp_path)
    assert [(t.key, t.read) for t in fprecords.misread(insp)] == [("Clocks.1.1", "editorial")]
    assert (insp.check.counts["editorial"], insp.check.counts["unclassified"]) == (1, 1)       # (Foo.1 has no kind yet)


@needs_git
@pytest.mark.parametrize("case", ["off", "off-sentence-lost", "job-folder"])
def test_a_carry_whose_record_step_does_not_run_says_the_record_was_not_checked(
        hub, fake, monkeypatch, tmp_path, case):  # noqa: F811
    """The step wrote the record and said so. At the carry it is turned off (the worker was stopped in between, and
    the sentence may be lost), or its job folder fails: the record's commit is left behind and none is made, so the
    head pushed has no kind for Foo.1, and the earlier sentence does not speak for it."""
    rh, head, job, ctx, lane, ws, labels = whole_repair(hub, fake, monkeypatch, tmp_path)
    said_file, errors = ws.job_dir / lane_prreview.REPAIR_RECORD, ws.job_dir / lane_prreview.REPAIR_ERRORS
    real, unlink, calls = lane_prreview.PRReviewLane.follow_record, Path.unlink, []

    def no_unlink(self, missing_ok=False):
        if self == errors:
            raise PermissionError("the job folder is read-only")
        return unlink(self, missing_ok=missing_ok)

    def follow_record(self, job_, ctx_, ws_, since, given=None):
        calls.append((given is None, lane_prreview.record_line(ws_)[:52]))
        if len(calls) == 2 and case != "job-folder":
            raise KeyboardInterrupt     # the worker is stopped as the record is to be written on the moved head
        with monkeypatch.context() as m:
            if len(calls) == 2:
                m.setattr(Path, "unlink", no_unlink)
            real(self, job_, ctx_, ws_, since, given)
    monkeypatch.setattr(lane_prreview.PRReviewLane, "follow_record", follow_record)
    if case == "job-folder":
        result = lane.deliver(job, ctx, ws)
    else:
        with pytest.raises(KeyboardInterrupt):
            lane.deliver(job, ctx, ws)
        if case == "off-sentence-lost":
            said_file.unlink()
        again = pool_ctx(rh)
        again.cfg.prreview.repair_record = False
        result = lane_for(job).run(job, again)
    assert result.status == "submitted", result.detail
    follows = "The pull request's fingerprint record follows this repair"[:52]
    assert calls[:2] == [(True, ""), (False, follows)] and len(calls) == (2 if case == "job-folder" else 3)
    new, files, said = pushed(rh)
    assert labels.count("repair-kinds") == 1 and files == [FOO_RECORD]
    assert subjects_of(rh, head) == ["Foo: review repairs (1)", "a change made meanwhile"]
    assert sh(rh.content, "show", f"{new}:{FOO_RECORD}") == RECORD_TEXT.strip()
    assert said == [lane_prreview.RECORD_UNCHECKED.format(pr=905)]


@needs_git
def test_a_kept_file_that_takes_the_repairs_only_commit_for_the_records_drops_nothing(
        hub, fake, monkeypatch, tmp_path):  # noqa: F811
    rh, head, job, ctx, lane, ws, _labels = whole_repair(hub, fake, monkeypatch, tmp_path)
    calls = []

    def follow_record(self, job_, ctx_, ws_, since, given=None):
        calls.append(given)
        tip = sh(ws_.workdir, "rev-parse", "HEAD")
        assert sh(ws_.workdir, "rev-parse", "HEAD~1") == since
        (ws_.job_dir / lane_prreview.REPAIR_GIVEN).write_text(json.dumps({"given": [], "tips": {tip: True}}))
    monkeypatch.setattr(lane_prreview.PRReviewLane, "follow_record", follow_record)
    result = lane.deliver(job, ctx, ws)
    assert result.status == "submitted", result.detail
    assert calls == [None] and subjects_of(rh, head) == ["Foo: review repairs (1)", "a change made meanwhile"]
    assert pushed(rh)[2] == []


def record_only(hub, fake, monkeypatch, tmp_path, move=None, limited=False):  # noqa: F811
    """A review of Foo that found its one change, FOO, without a kind, and a repair that makes no commit; with
    `move` (a path and its text) the branch gains a commit meanwhile. As `whole_repair` returns it."""
    with_the_check(hub, tmp_path)
    rh, head, job = repair_setup(hub, monkeypatch, tmp_path)
    fake([FOO])
    labels = []
    whole_agent(monkeypatch, fake, [FOO, CLOCKS] if move and move[0] == FOO_RECORD else [FOO], labels, [], limited)
    if move:
        moving(monkeypatch, tmp_path, rh, *move)
    ctx = pool_ctx(rh)
    lane = lane_for(job)
    ws = reviewed(lane, job, ctx, head)
    assert kept_states(ws) == ["unclassified"]
    return rh, head, job, ctx, lane, ws, labels


@needs_git
@pytest.mark.parametrize("limited", [False, True])
def test_a_record_only_repair_says_and_settles_what_became_of_the_record(hub, fake, monkeypatch, tmp_path, limited):  # noqa: F811
    rh, head, job, ctx, lane, ws, labels = record_only(hub, fake, monkeypatch, tmp_path, limited=limited)
    ctx.cfg.prreview.carry_minor = True
    monkeypatch.setattr(lane_prreview, "minor_findings", lambda report: 1)      # (every finding of it is P3)
    result = lane.deliver(job, ctx, ws)
    assert result.status == "submitted", result.detail
    _new, files, said = pushed(rh)
    assert labels.count("repair-kinds") == 1 and len(said) == 1
    reply = next(c["body"] for c in rh.comments[905] if "fingerprint record" in c["body"])
    carried = json.loads(lane.verdict_file(job, ctx, ws).read_text())["review"].get("carried")
    if limited:
        assert subjects_of(rh, head) == [] and files == [] and carried is None
        assert said == [lane_prreview.record_left(905, lane_prreview.RECORD_WHY["agent"])]
        assert "no change made" in reply and "no change needed" not in reply + result.detail
        assert "no further review" not in reply + result.detail
    else:
        assert subjects_of(rh, head) == [lane_prreview.RECORD_MESSAGE] and len(files) == 1
        assert "follows this repair" in said[0] and carried["head"] == rh.head(905)


@needs_git
@pytest.mark.parametrize("case", ["same-file", "other-folder", "twice"])
def test_a_record_only_repair_is_written_again_on_a_head_that_moved(hub, fake, monkeypatch, tmp_path, case):  # noqa: F811
    move = BAR if case == "other-folder" else (FOO_RECORD, RECORD_TEXT)
    rh, head, job, ctx, lane, ws, labels = record_only(hub, fake, monkeypatch, tmp_path, move=move)
    if case == "twice":                 # the branch moves again after the first carry
        real, carries = lane_prreview.PRReviewLane.carry, []

        def carry(self, *a):
            out = real(self, *a)
            carries.append(out[0])
            if len(carries) == 1:
                other = tmp_path / "other"
                write(other, *BAR)
                sh(other, "add", "-A")
                sh(other, "commit", "-q", "-m", "another change made meanwhile")
                sh(other, "push", "-q", "origin", f"HEAD:refs/heads/{ROADMAP_BRANCH}")
            return out
        monkeypatch.setattr(lane_prreview.PRReviewLane, "carry", carry)
    result = lane.deliver(job, ctx, ws)
    assert result.status == "submitted" and "repaired at" in result.detail, result.detail
    new, files, said = pushed(rh)
    assert labels.count("repair-kinds") == 1 and len(files) == 1
    assert subjects_of(rh, head) == [lane_prreview.RECORD_MESSAGE] + ["another change made meanwhile"] * (
        case == "twice") + ["a change made meanwhile"]
    record = tomllib.loads(sh(rh.content, "show", f"{new}:{files[0]}"))
    assert [e["key"] for e in record["section"]] == ([] if case == "other-folder" else ["Clocks.1.1"]) + ["Foo.1"]
    assert len(said) == 1 and "follows this repair" in said[0]


# --- what the review found of the record is the check's own reading ----------------------------------------------

def corrected(hub, fake, monkeypatch, tmp_path, records, units, after, steps):  # noqa: F811
    """An acceptance of Foo with one small correction, delivered: the pull request has the record files `records`
    (their texts, in the order the check reads the files) and the changes `units`; the repair makes the commits
    `steps`, and the check then finds `after`. (what the verdict records as settled, what the reply says of the
    record, the result's line, whether the review found the record behind, the texts of the record files at the pull
    request's head, whether the check passes there)."""
    with_the_check(hub, tmp_path)
    work = tmp_path / "author-record"
    sh(tmp_path, "clone", "-q", "-b", ROADMAP_BRANCH, str(hub.content), str(work))
    for n, text in enumerate(records, 1):
        write(work, f"{fprecords.RECORDS}/Foo-{n}.toml", text)
    sh(work, "add", "-A")
    sh(work, "commit", "-q", "-m", "the records")
    sh(work, "push", "-q", "origin", f"HEAD:refs/heads/{ROADMAP_BRANCH}")
    rh, head, job = repair_setup(hub, monkeypatch, tmp_path)
    fake(units)
    labels = []
    whole_agent(monkeypatch, fake, after, labels, steps)
    ctx = pool_ctx(rh)
    ctx.cfg.prreview.carry_minor = True
    lane = lane_for(job)
    ws = reviewed_with(lane, job, ctx, head, CORRECTION, 0, status="accepted")
    result = lane.deliver(job, ctx, ws)
    assert result.status == "submitted" and "repair-kinds" not in labels, result.detail
    carried = json.loads(lane.verdict_file(job, ctx, ws).read_text())["review"].get("carried")
    new, files, said = pushed(rh)
    assert carried is None or carried["head"] == new
    texts = [sh(rh.content, "show", f"{new}:{f}") for f in files]
    return bool(carried), said, result.detail, lane.record_behind(ws), texts, checked(rh, tmp_path).check.ok


F1, F2 = FOO_OLD, FOO_TWO
F_OLD = {**F1, "to": "9" * 12}          # an earlier text of Foo.1
CHOOSE = fprecords.PLACEHOLDER
CORRECTED = readme_steps()              # a small correction, which changes no fingerprint


def foo_set(units, kind="editorial", count=None):
    return roadmap_entry("Foo", kind, count or len(units), digest_of(units))


BOTH = entry(F1, "editorial") + entry(F2, "strengthened")
MISCOUNTED = roadmap_entry("Clocks", "editorial", 2, digest_of([CLOCKS]))
# The texts of a pull request's record files, and its changes where they are not F1 and F2 alone.
COMPLETE = {
    "one-file": ([BOTH],), "sections": ([entry(F1, "editorial"), entry(F2, "strengthened")],), "twice": ([BOTH, BOTH],),
    "sets": ([foo_set([F1, F2]), foo_set([F1, F2])],), "section-then-set": ([entry(F1, "strengthened"), foo_set([F2])],),
    "set-then-section": ([foo_set([F2]), entry(F1, "strengthened")],),
    "three": ([entry(F1, "editorial"), entry(CLOCKS, "editorial"), foo_set([F2])], [F1, F2, CLOCKS]),
    "other-folder-open": ([entry(F1, "editorial"), entry(F2, "editorial")], [F1, F2, CLOCKS]),
    "other-folder-count": ([foo_set([F1, F2]), MISCOUNTED], [F1, F2, CLOCKS]),
    "other-folder-count-one-file": ([foo_set([F1, F2]) + MISCOUNTED], [F1, F2, CLOCKS])}
BEHIND = {
    "placeholder-last": ([BOTH, entry(F1, CHOOSE)],), "placeholder-first": ([entry(F1, CHOOSE), BOTH],),
    "set-placeholder-last": ([BOTH, foo_set([F1, F2], CHOOSE)],),
    "set-placeholder-first": ([foo_set([F1, F2], CHOOSE), BOTH],),
    "sets-placeholder-last": ([foo_set([F1, F2]), foo_set([F1, F2], CHOOSE)],),
    "three-placeholder-middle": ([BOTH, entry(F2, CHOOSE), entry(F1, "editorial")],),
    "open": ([entry(F1, "editorial"), entry(CLOCKS, "editorial")], [F1, F2, CLOCKS]),
    "two-kinds": ([BOTH, entry(F1, "strengthened")],), "stale": ([BOTH, entry(F_OLD, "editorial")],),
    "stale-set-first": ([foo_set([F1]), BOTH],), "count": ([entry(F1, "editorial"), foo_set([F2], count=2)],)}


@needs_git
@pytest.mark.parametrize("steps", [CORRECTED, []], ids=["corrected", "unchanged"])
@pytest.mark.parametrize("case", COMPLETE)
def test_a_small_correction_settles_a_folder_whose_record_the_check_reads_as_complete(
        hub, fake, monkeypatch, tmp_path, case, steps):  # noqa: F811
    """The check reads every record file and classifies each change of the folder, where the worker carries no kind
    (from several files, or from a set's entry while another roadmap's has a wrong count). The folder is settled at the
    head the repair left, as with one file, and the reply says at most that the record was not checked."""
    records, units = (*COMPLETE[case], [F1, F2])[:2]
    carried, said, detail, behind, texts, _ok = corrected(hub, fake, monkeypatch, tmp_path, records, units, units, steps)
    assert carried and not behind and texts == [x.strip() for x in records]
    assert "not brought up to date" not in detail and ("no further review" in detail)
    line = lane_prreview.RECORD_SEVERAL if len(records) > 1 else lane_prreview.RECORD_UNCHECKED
    assert said == ([] if not steps or case == "one-file" else [line.format(pr=905)])


@needs_git
@pytest.mark.parametrize("case", BEHIND)
def test_several_record_files_the_check_finds_behind_settle_nothing(hub, fake, monkeypatch, tmp_path, case):  # noqa: F811
    """The worker writes none of several files, so the reply says so and another review reads the head."""
    records, units = (*BEHIND[case], [F1, F2])[:2]
    carried, said, detail, behind, texts, ok = corrected(hub, fake, monkeypatch, tmp_path, records, units, units, [])
    assert not carried and behind and not ok and texts == [x.strip() for x in records]
    assert said == [lane_prreview.RECORD_SEVERAL.format(pr=905)] and "record not brought up to date" in detail


@needs_git
@pytest.mark.parametrize("put_back", [True, False])
def test_several_record_files_and_a_repair_that_moves_a_fingerprint(hub, fake, monkeypatch, tmp_path, put_back):  # noqa: F811
    """Foo.2 has no kind, and the repair puts it back as the base has it: nothing is behind any more. Or the record was
    complete and the repair changes Foo.2: as with one file, what the review found decides, and the reply says that the
    record was not checked."""
    records = [entry(F1, "editorial"), entry(CLOCKS if put_back else F2, "editorial")]
    units, after = ([F1, F2, CLOCKS], [F1, CLOCKS]) if put_back else ([F1, F2], [F1, moved(F2)])
    carried, said, _detail, behind, _texts, ok = corrected(
        hub, fake, monkeypatch, tmp_path, records, units, after, CORRECTED)
    assert carried and behind == ok == put_back
    assert said == ([] if put_back else [lane_prreview.RECORD_SEVERAL.format(pr=905)])


NOTED = entry(F1, "editorial", "a locator") + entry(F2, "strengthened", "sharper")
LEFT_OUT = {                            # what else a record holds that classifies both units; how many entries go
    "section": (entry(F_OLD, CHOOSE), 1), "set": (foo_set([F1, F2], CHOOSE), 1),
    "both-tables": (entry(F_OLD, CHOOSE) + foo_set([F_OLD], CHOOSE), 2),
    "stale-too": (entry(F_OLD, "editorial", "earlier") + foo_set([F1], CHOOSE), 2),
    "unknown-table": ('[[sections]]\nkey = "Foo.1"\n\n', 0), "unknown-field": ("", 1)}


@needs_git
@pytest.mark.parametrize("case, last, steps", [
    *((case, last, []) for case in LEFT_OUT for last in (False, True)), ("section", True, CORRECTED),
    ("set", False, CORRECTED)])
def test_what_the_check_stops_at_is_left_out_though_every_unit_has_its_kind(
        hub, fake, monkeypatch, tmp_path, case, last, steps):  # noqa: F811
    """Each unit has its kind from a [[section]] entry, and the check stops at something else in the record. It is
    written again without that, with no kind asked for, and the folder is settled."""
    other, gone_ = LEFT_OUT[case]
    record = NOTED + other if last else other + NOTED
    if case == "unknown-field":
        kind = 'kind = "strengthened"\n' if last else 'kind = "editorial"\n'
        record = NOTED.replace(kind, kind + 'why = "x"\n')
    carried, said, _detail, behind, texts, ok = corrected(
        hub, fake, monkeypatch, tmp_path, [record], [F1, F2], [F1, F2], steps)
    assert behind and carried and ok and [tomllib.loads(x) for x in texts] == [tomllib.loads(NOTED)]
    what = (f"{gone_} earlier entr{'y' if gone_ == 1 else 'ies'} of the record {'is' if gone_ == 1 else 'are'} left out, "
            "replaced or classifying nothing" if gone_ else "what the check stopped at in it is left out")
    assert said == [f"The pull request's fingerprint record follows this repair (`{fprecords.RECORDS}/Foo-1.toml`): {what}."]


@needs_git
@pytest.mark.parametrize("case", ["section", "set", "another-unit", "another-set", "another-open", "set-unread",
                                  "stale-waits", "nothing-left"])
def test_a_unit_put_back_leaves_no_record_the_check_stops_at_untold(tmp_path, fake, monkeypatch, case):  # noqa: F811
    """The record has the check's placeholder for Alpha.1, and the repair puts that unit back as the base has it, so no
    kind is left to ask for. The record is written again without the entry (removed where it has no other), or it is
    left as it is and the reply says why."""
    (one, two), (b1, b2) = changes("Alpha", 2), changes("Beta", 2)
    first, kept, sharper = entry(one, CHOOSE), entry(two, "strengthened", "sharper"), ("strengthened", "sharper")
    beta = roadmap_entry("Beta", "strengthened", 2, digest_of([b1, b2]), "sharper")
    text, others, left = {
        "section": (first, [], []), "set": (roadmap_entry("Alpha", CHOOSE, 1, digest_of([one])), [], []),
        "another-unit": (kept + first, [two], [("Alpha.2", *sharper)]),
        "another-set": (first + beta, [b1, b2], [("Beta.1", *sharper), ("Beta.2", *sharper)]),
        "another-open": (first + entry(b1, *sharper), [b1, b2], [("Beta.1", *sharper)]),
        "set-unread": (first + beta.replace("sections = 2", "sections = 3"), [b1, b2], "unread"),
        "stale-waits": (kept + first + entry(moved(b1, "e" * 12), "editorial", "Beta's"), [two, b1], "waits"),
        "nothing-left": (first, [b1], "refused")}[case]
    root, main, head = content(tmp_path, own={OWN: text})
    fake([one, *others])
    lane, job, ws, ctx = repair_ws(tmp_path, root, head)
    new = repaired(root, head)
    fake(others)
    monkeypatch.setattr(lane, "run_agent", lambda *a, **k: pytest.fail("an agent ran"))
    lane.follow_record(job, ctx, ws, head)
    tip = git(root, "rev-parse", "HEAD")
    assert lane.record_behind(ws)
    if isinstance(left, str):
        assert tip == new and (root / OWN).read_text() == text
        assert lane_prreview.record_line(ws) == left_line(left) and lane.record_failed(ws, tip)
        return
    assert git(root, "rev-parse", "HEAD~1") == new and not lane.record_failed(ws, tip)
    assert (entries(root) if left else (root / OWN).exists()) == (left or False)
    assert reading(tmp_path, root, main, tip) == (0, len(left), int(case == "another-open"), 0)
    assert "follows this repair" in lane_prreview.record_line(ws)


@needs_git
@pytest.mark.parametrize("case", ["repair-adds-a-placeholder", "repair-shows-a-stale-entry", "base-has-another-kind"])
def test_a_record_the_check_still_refuses_is_written_again_with_no_further_run(tmp_path, fake, monkeypatch, case):  # noqa: F811
    """No kind is to be asked for. The repair adds an entry with no kind itself; or it drops the one the check stopped
    at, which then reports an entry it had not read; or a record file of the base branch gives the folder's one change
    another kind than the pull request's own does."""
    landed = {**change("Beta.7", 7), "from": "a" * 12, "to": "b" * 12}        # (LANDED_TEXT: editorial)
    cs = [landed] if case == "base-has-another-kind" else changes("Alpha", 2)
    good = "".join(entry(c, "strengthened", "sharper") for c in cs)
    stale, choose = entry(moved(cs[0]), "editorial"), entry(moved(cs[0]), CHOOSE)
    root, main, head = content(tmp_path, own={OWN: good + stale + choose if "shows" in case else good})
    fake(cs)
    lane, job, ws, ctx = repair_ws(tmp_path, root, head, "Beta" if case == "base-has-another-kind" else "Alpha")
    assert lane.record_behind(ws) == (case != "repair-adds-a-placeholder")
    if case != "base-has-another-kind":
        with_record(root, good + (stale if "shows" in case else choose))
    monkeypatch.setattr(lane, "run_agent", lambda *a, **k: pytest.fail("an agent ran"))
    lane.follow_record(job, ctx, ws, head)
    assert "follows this repair" in lane_prreview.record_line(ws)
    if case == "base-has-another-kind":
        assert not (root / OWN).exists() and reading(tmp_path, root, main, "HEAD") == (1, 0, 0, 0)
    else:
        assert tomllib.loads((root / OWN).read_text()) == tomllib.loads(good)
        assert reading(tmp_path, root, main, "HEAD") == (0, 2, 0, 0)


@needs_git
def test_a_review_kept_without_the_checks_result_does_not_say_the_record_was_behind(tmp_path, fake):  # noqa: F811
    """What an older build kept of the head reviewed has the units, and not what the check made of the record."""
    root, _main, head = content(tmp_path)
    fake(changes("Alpha", 1))
    lane, _job, ws, _ctx = repair_ws(tmp_path, root, head)
    path = ws.job_dir / lane_prreview.FINGERPRINT_RECORD
    kept = json.loads(path.read_text())
    assert kept["behind"] is True and lane.record_behind(ws)
    for other in ({k: v for k, v in kept.items() if k != "behind"}, {**kept, "head": "0" * 40}, [], "behind"):
        path.write_text(json.dumps(other))
        assert not lane.record_behind(ws)
    path.unlink()
    assert not lane.record_behind(ws)


def test_the_setting_is_on_by_default_and_takes_a_boolean():
    text = EXAMPLE.read_text(encoding="utf-8")
    assert config.PRReview().repair_record is True and example_config().prreview.repair_record is True
    off = config.parse(text.replace("statement_hygiene = true", "statement_hygiene = true\nrepair_record = false"), "x")
    assert off.prreview.repair_record is False and off.warnings == []
    with pytest.raises(config.ConfigError, match="prreview.repair_record: expected bool"):
        config.parse(text.replace("statement_hygiene = true", "statement_hygiene = true\nrepair_record = 1"), "x")
    guide = " ".join((HERE / "docs" / "OPERATORS.md").read_text(encoding="utf-8").split())
    assert "| `repair_record` | `true` |" in guide and "**The record follows a review's repair.**" in guide
