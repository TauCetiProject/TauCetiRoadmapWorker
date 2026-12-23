"""Pure parts of the lanes: output validation, sampling, synopsis and body composition, ranking."""

import json

from tauceti_roadmap_worker import gates, mergeorder
from tauceti_roadmap_worker.board import new_job
from tauceti_roadmap_worker.lanes import lane_for
from tauceti_roadmap_worker.lanes.design import designs_today, record_design, validate_plan
from tauceti_roadmap_worker.lanes.fix import ArtefactFixLane, RedTeamFixLane
from tauceti_roadmap_worker.lanes.port import compose_body, extract_synopsis, pr_number_from_report
from tauceti_roadmap_worker.lanes.redteam import report_problems
from tauceti_roadmap_worker.lanes.review import sample_items, seeded_sample, verdict_problems
from tauceti_roadmap_worker.lanes.target import parse_triage, triage_problems
from tauceti_roadmap_worker.worker import rank


def test_lane_registry():
    assert isinstance(lane_for(new_job("FIX-RT-Foo~1")), RedTeamFixLane)
    assert isinstance(lane_for(new_job("FIX-PKG-Foo~2")), ArtefactFixLane)
    assert lane_for(new_job("RT-Foo~1a")).prompt == "redteam"


def test_triage_header():
    text = "Verdict: part-ii\nName: FooPartII\nBase: Foo\nOwner: none\n\n## Scope\n"
    assert parse_triage(text) == {"verdict": "part-ii", "name": "FooPartII", "base": "Foo", "owner": "", "into": ""}
    assert triage_problems(text) == []
    assert triage_problems("Verdict: maybe\n")[0].startswith("target.md: Verdict")
    assert "names its Owner" in triage_problems("Verdict: duplicate\nName: none\n")[0]


def plan(**over):
    data = {"roadmap": "Foo", "layers": [{"key": "1", "targets": [
        {"id": "1.1", "kind": "definition", "statement": "s", "locator": {"source": "A", "where": "Thm 1"},
         "prerequisites": ["mathlib:Nat.card", "roadmap:Bar §2.1"], "tests": [{}, {}, {}]},
        {"id": "1.2", "kind": "theorem", "statement": "t", "prerequisites": ["target:1.1"]}]}],
        "gaps": [{"title": "no source yet", "neededBy": ["1.2"]}]}
    data.update(over)
    return data


def test_validate_plan():
    assert validate_plan(plan(), "Foo") == []
    bad = plan()
    bad["layers"][0]["targets"][0]["tests"] = [{}]
    bad["layers"][0]["targets"][1]["prerequisites"] = ["target:9.9", "Mathlib Nat.card"]
    bad["gaps"] = []
    problems = validate_plan(bad, "Foo")
    # One Check, or none, is fine: Checks are sanity checks, with no quota.
    assert not any("tests" in p for p in problems)
    bad["layers"][0]["targets"][0]["tests"] = "three"
    assert "plan.json: target 1.1: `tests` must be a list" in validate_plan(bad, "Foo")
    del bad["layers"][0]["targets"][0]["tests"]
    assert not any("tests" in p for p in validate_plan(bad, "Foo"))
    assert any("no locator and no recorded gap" in p for p in problems)
    assert any("unknown target:9.9" in p for p in problems)
    assert any("is not mathlib:/tauceti:/roadmap:/target:" in p for p in problems)
    assert validate_plan({"roadmap": "Bar"}, "Foo") == ["plan.json: roadmap must be 'Foo'", "plan.json: no layers"]


def test_design_cap_ledger(tmp_path):
    assert designs_today(tmp_path, "alice") == 0
    record_design(tmp_path, "alice", "DESIGN-A")
    record_design(tmp_path, "Alice", "DESIGN-B")
    record_design(tmp_path, "bob", "DESIGN-C")
    assert designs_today(tmp_path, "alice") == 2 and designs_today(tmp_path, "bob") == 1
    assert designs_today(tmp_path, "alice", today="1999-01-01") == 0


def test_seeded_sample_is_reproducible_and_in_order():
    readme = "\n".join(f"**Target {i}.** text" for i in range(40)) + "\n**Checks.**\n- x\n"
    items = sample_items(readme)
    assert len(items) == 40 and "Checks" not in items
    a, b = seeded_sample(items, 15, "REV-PKG-Foo"), seeded_sample(items, 15, "REV-PKG-Foo")
    assert a == b and len(a) == 15 and a == sorted(a, key=items.index)
    assert seeded_sample(items, 15, "REV-PKG-Foo~2") != a
    assert seeded_sample(items[:5], 15, "x") == items[:5]
    assert sample_items("### 1.1 First\n### 1.2 Second\n") == ["1.1 First", "1.2 Second"]


def test_sample_items_prefers_the_subsections_to_stray_bold_lines():
    # A README in the brief's shape: targets in `### k.n` subsections, bold on the Summary, the Checks
    # and a consumer's name. The consumer must not become the whole sample.
    readme = ("# Roadmap: foo\n\n**Summary.** Builds foo.\n\n## Layer 1: bar\n\n### 1.1 First\n\nDefine `x`.\n\n"
              "**Checks.**\n- x\n\n### 1.2 Second\n\nProve `y`.\n\n## Downstream consumers\n\n"
              "**PadicHodgeRegulators** consumes §1.2.\n")
    assert sample_items(readme) == ["1.1 First", "1.2 Second"]


def test_verdict_problems():
    ok = {"review": {"status": "accepted", "reviewer": "independent-review-REV-PKG-Foo", "blocking": 0}}
    assert verdict_problems(ok, "REV-PKG-Foo") == []
    assert verdict_problems(ok, "REV-PKG-Foo~2") == ["verdict file: reviewer must be independent-review-REV-PKG-Foo~2"]
    bad = {"review": {"status": "accepted", "reviewer": "independent-review-X", "blocking": 2}}
    assert "accepted with blocking findings" in verdict_problems(bad, "X")[0]


REPORT = """# Port report

Branch roadmap/foo at abc1234.

## Draft pull request body

Title: Foo: roadmap

This roadmap develops the theory of foo objects over an arbitrary base, from the definitions in Mathlib to the
classification theorem, with the conventions pinned by computed examples.

Roadmap folder `TauCetiRoadmap/Foo` (...)

## Removed from the Lean
"""


def test_extract_synopsis_and_body():
    syn = extract_synopsis(REPORT)
    assert syn.startswith("This roadmap develops") and "\n" not in syn
    gate = gates.GateResult("Foo", counts={"build": 0, "readme-ids-missing": 0,
                                           "set_option": 0, "sorry-data": 0, "depcheck": 0, "outside-folder": 0})
    body = compose_body("Foo", syn, "TauCetiRoadmap", "Dependencies ... none.", gate, "codex", "m", "PORT-Foo")
    assert "succeeds with `sorry` as the only warning" in body and "codex (m)" in body
    assert "Check labels" not in body
    marker = body.split("<!-- tauceti-roadmap-pr ")[1].split(" -->")[0]
    assert json.loads(marker) == {"roadmap": "Foo", "job": "PORT-Foo"}
    assert pr_number_from_report(REPORT + "\n\nPull request: #912 (roadmap/foo at abc1234)\n") == 912
    assert pr_number_from_report(REPORT) == 0


def test_redteam_report_header():
    good = "# Red-team review of #912 Foo at abc1234 (pass a (codex))\n**Verdict:** changes needed\n"
    assert report_problems(good, 912, "Foo", "abc1234", "a (codex)") == []
    assert len(report_problems("# something else\n", 912, "Foo", "abc1234", "a (codex)")) == 2


def test_rank_prefers_human_targets_then_delivery_then_age():
    """Imports never starve the roadmaps humans filed: their jobs come first, then by stage closest to
    delivery (GATE, PORT, FIX-RT, RT, FIX-PKG, REV-PKG, PKG, FIX-DESIGN, REV-DESIGN, DESIGN, TARGET), then
    the oldest issue."""
    imported = {"explorer": {"job": "pkg-7"}}
    jobs = [new_job("DESIGN-Zeta", inputs={"target": "TARGET-ZetaTarget"}), new_job("REV-PKG-Beta", inputs=imported),
            new_job("GATE-Alpha~1", inputs=imported), new_job("REV-PKG-Alpha", inputs={"origin": "target:12"}),
            new_job("RT-Gamma~1a", inputs=imported), new_job("FIX-RT-Gamma~1", inputs=imported),
            new_job("TARGET-ZetaTarget"), new_job("PKG-Delta")]
    for n, j in enumerate(jobs, 1):
        j.number = n
    order = [j.id for j in rank(jobs)]
    assert order == ["REV-PKG-Alpha", "DESIGN-Zeta", "TARGET-ZetaTarget",           # filed by humans
                     "GATE-Alpha~1", "FIX-RT-Gamma~1", "RT-Gamma~1a", "REV-PKG-Beta", "PKG-Delta"]   # imports, unknown
    # Configurable: a stage order of the project's own, and no human-first level.
    flat = [j.id for j in rank(jobs, priority=["TARGET", "DESIGN"], human_first=False)]
    assert flat[:2] == ["TARGET-ZetaTarget", "DESIGN-Zeta"] and flat[2] == "REV-PKG-Beta"   # unlisted: by age


def test_merge_order_plan_with_stacks_and_external():
    prs = [{"pr": 901, "name": "Alpha"}, {"pr": 902, "name": "Bravo"}, {"pr": 903, "name": "Charlie"}]
    readmes = {"Alpha": "", "Bravo": "*Needs:* Alpha §1.\n", "Charlie": ""}
    paras = mergeorder.plan(prs, readmes, ["Alpha", "Bravo", "Charlie"], set(), stacks={903: 902},
                            external={"903": {"Other": [77, "someone"]}}, mutual={(903, 78)})
    assert "#901 (Alpha) → **this pull request** (#902)." in paras[902]
    assert "#902 (Bravo) → **this pull request** (#903)." in paras[903]        # stacked on #902
    assert "#77 (Other, someone)" in paras[903]
    assert "can merge as soon as it is approved" in paras[901]


def test_a_house_shaped_readme_samples_its_subsections():
    """Regression: a README in the house shape (`### k.n` subsections, a bold consumer name under
    Downstream consumers) gave a seeded sample of that one name instead of its targets."""
    layers = "\n\n".join(f"## Layer {k}: Topic {k}\n\n" + "\n\n".join(
        f"### {k}.{n} Target {k}.{n}\n\nDefine it.\n\n**Checks.**\n\n- a value" for n in range(1, 8))
        + "\n\n### Examples\n\n### Dependencies" for k in range(1, 8))
    readme = ("# Roadmap: x\n\n**Summary.** S.\n\n## Scope and ownership\n\n**ColemanIntegration** supplies it.\n\n"
              + layers + "\n\n### 3.0a A lettered target\n\n## Downstream consumers\n\n**PadicHodgeRegulators** consumes it.\n")
    items = sample_items(readme)
    assert len(items) == 50 and items[0] == "1.1 Target 1.1" and "3.0a A lettered target" in items
    assert not any("Regulators" in i or "ColemanIntegration" in i for i in items)
    sample = seeded_sample(items, 15, "REV-PKG-ColemanIntegrationPartII")
    assert len(sample) == 15 and all(s[0].isdigit() for s in sample)
    assert sample == seeded_sample(items, 15, "REV-PKG-ColemanIntegrationPartII")      # same seeding rule


def test_the_port_says_what_the_package_went_through(tmp_path):
    """Regression (TauCetiRoadmap #1351): a port after two red-team rounds on the job board still said
    that red-team passes would follow on the draft."""
    from tauceti_roadmap_worker.lanes.port import assistance_paragraph, model_names, rounds_on_board

    from .fakes import example_config
    reports = tmp_path / "reports"
    reports.mkdir()
    for name in ("REV-PKG-QWittVectors.md", "REV-PKG-QWittVectors~2.md", "RT-QWittVectors~1a.md", "RT-QWittVectors~1b.md",
                 "RT-QWittVectors~2a.md", "FIX-RT-QWittVectors~2.md", "REV-DESIGN-QWittVectors~3.md", "RT-Other~4a.md"):
        (reports / name).write_text("x")
    assert rounds_on_board(reports, "QWittVectors") == (2, 2)
    assert model_names(example_config()) == "Fable and Astra"
    board_text = assistance_paragraph("codex", "gpt-6.1-sol", (2, 2), "Fable and Astra")
    assert board_text == ("AI assistance: codex (gpt-6.1-sol) ported the package after 2 independent review rounds and "
                          "2 red-team rounds on the job board (Fable and Astra); this draft awaits human review.")
    assert "1 independent review round and 1 red-team round" in assistance_paragraph("codex", "m", (1, 1))
    legacy = assistance_paragraph("codex", "gpt-6.1-sol", None)
    assert "author-side red-team passes by different agents follow on this draft" in legacy


def test_a_model_id_that_ends_in_a_version_is_named_with_it():
    """A board that reviews on a model whose id ends in a version (`claude-opus-5-6`) had its ports say that
    the package was reviewed by "6 and Astra": the name was the id's last part."""
    import dataclasses

    from tauceti_roadmap_worker.lanes.port import model_name, model_names

    from .fakes import example_config
    assert [model_name(m) for m in ("fable", "gpt-6-astra", "gpt-6.1-sol", "claude-opus-5-6", "claude-fable-5-2", "opus")] == [
        "Fable", "Astra", "Sol", "Opus 5.6", "Fable 5.2", "Opus"]
    assert model_name("5-6") == "5-6" and model_name("") == ""          # nothing to name it by: the id as it is
    assert [model_name(m) for m in ("claude-opus-5-6[1m]", "claude-opus-4-5-20251101", "claude-3-5-sonnet-20241022")] == [
        "Opus 5.6", "Opus 4.5", "Sonnet"]                               # a variant and a snapshot date are no version
    cfg = example_config()
    lanes = dict(cfg.agents.lanes)
    lanes["review"] = dataclasses.replace(lanes["review"], claude_model="claude-opus-5-6")
    passes = [dataclasses.replace(p, model="claude-opus-5-6") if p.agent == "claude" else p for p in cfg.redteam.passes]
    cfg = dataclasses.replace(cfg, agents=dataclasses.replace(cfg.agents, lanes=lanes),
                              redteam=dataclasses.replace(cfg.redteam, passes=passes))
    assert model_names(cfg) == "Opus 5.6 and Astra"



def test_a_package_acceptance_lists_no_finding():
    from tauceti_roadmap_worker.lanes.review import verdict_problems
    ok = {"review": {"status": "accepted", "reviewer": "independent-review-X", "findings": 0, "blocking": 0}}
    notes = {"review": {"status": "accepted", "reviewer": "independent-review-X", "findings": 2, "blocking": 0}}
    assert verdict_problems(ok, "X", subject="package") == []
    assert any("lists no finding" in p for p in verdict_problems(notes, "X", subject="package"))
    assert verdict_problems(notes, "X", subject="design") == []     # a design acceptance may carry P3 notes


def test_padding_probe_replaces_theorem_sorries_and_reads_the_warnings():
    from tauceti_roadmap_worker import gates
    lean = "import Mathlib\n\n/-- doc -/\ntheorem foo : 1 + 1 = 2 := sorry\n\ndef bar : Nat := sorry\n\ntheorem baz (n : Nat) :\n    n = n :=\n  sorry\n"
    probe, probed = gates.padding_probe_text(lean)
    assert "set_option maxHeartbeats 40000" in probe.splitlines()[1]
    assert probe.count(gates.PROBE_TACTIC) == 2 and "def bar : Nat := sorry" in probe
    assert probed == {5: "foo", 9: "baz"}
    out = "x/Suggested.lean:9:8: warning: declaration uses 'sorry'\n"
    assert gates.padding_hits(out, probed) == ["foo (line 5)"]
    assert gates.padding_hits("x/Suggested.lean:5:8: error: unknown identifier\n", probed) == []


def test_maintainer_notes_reach_the_reviewer_from_the_boards_main(tmp_path):
    """A maintainer's notes for a roadmap's reviews are read from the board's main (the checkout may
    be a pull request's branch) into the scratch folder; without the file the brief says none."""
    from types import SimpleNamespace

    from tauceti_roadmap_worker import prompts
    from tauceti_roadmap_worker.gh import GHError
    from tauceti_roadmap_worker.lanes.review import maintainer_notes

    asked = []

    def raw_file(repo, path, ref=""):
        asked.append((repo, path))
        if "Foo" in path:
            return "- §2.1 cites Bar §3 for a statement Bar §3 does not make.\n"
        raise GHError("404 Not Found")

    cfg = SimpleNamespace(board=SimpleNamespace(packages_dir="packages"),
                          repositories=SimpleNamespace(packages_repo=lambda: "org/jobs"))
    ctx = SimpleNamespace(cfg=cfg, gh=SimpleNamespace(raw_file=raw_file))
    ws = SimpleNamespace(scratch=tmp_path / "scratch", board=tmp_path / "board")
    path = maintainer_notes(ctx, ws, "Foo")
    assert path == tmp_path / "scratch" / "maintainer-notes.md" and "Bar §3" in path.read_text()
    assert asked == [("org/jobs", "packages/Foo/reports/MAINTAINER-NOTES.md")]
    assert maintainer_notes(ctx, ws, "Baz") is None
    assert "NOTES" in prompts.placeholders("review")
