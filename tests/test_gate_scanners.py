import json
import re
import shutil
import textwrap
from pathlib import Path

import pytest

from tauceti_roadmap_worker import gates, overlaps, sectiontags
from tauceti_roadmap_worker.gates import GateOptions, scan_folder

from .fakes import example_config
from .test_sectiontags import tagged

CLEAN_README = textwrap.dedent("""\
    # Roadmap: toy groups

    **Summary.** Builds `Toy.order` over Mathlib's `Group` and proves `Toy.order_one`.

    ## Layer 1: orders

    ### 1.1 The order

    Define `Toy.order` as the cardinality of the carrier. Prove `Toy.order_one` (Author, *Example Book*, Thm I.2.1, p. 23).
    The value is `Nat.card G` written in a code span, and `f $ x` in code is fine.

    **Checks.**
    - the trivial group has order one (*order-trivial*);

    ### Dependencies

    Mathlib `Nat.card`.
    """)

CLEAN_LEAN = textwrap.dedent("""\
    import Mathlib

    /-! # Toy: representative target signatures

    The roadmap is README.md. We never write set_option here. -/

    namespace TauCetiRoadmap.Toy

    /-! ## Layer 1: orders -/

    /-- The order of a group. -/
    noncomputable def Toy.order (G : Type*) [Group G] : ℕ := Nat.card G

    -- a comment that mentions sorry and set_option
    theorem Toy.order_one : Toy.order PUnit = 1 := sorry

    example : Toy.order PUnit = 1 := by simp [Toy.order] -- order-trivial

    end TauCetiRoadmap.Toy
    """)


def opts(**kw):
    return GateOptions(content_repo="TauCetiProject/TauCetiRoadmap", **kw)


def test_clean_fixture_passes():
    r = scan_folder("Toy", CLEAN_README, CLEAN_LEAN, opts())
    assert r.ok, r.details
    assert r.exit_code == 0 and r.summary().endswith("OK")


def test_blob_links():
    pinned = "see https://github.com/TauCetiProject/TauCetiRoadmap/blob/0123abc/TauCetiRoadmap/X/README.md"
    floating = "see https://github.com/TauCetiProject/TauCetiRoadmap/blob/main/README.md"
    assert len(gates.scan_blob_links(pinned, "TauCetiProject/TauCetiRoadmap")) == 1
    assert gates.scan_blob_links(floating, "TauCetiProject/TauCetiRoadmap") == []


def test_process_residue_and_pr_numbers():
    text = "Layer 2 (removed).\nThe explorer's packet says so far nothing.\nAs in pull request #812 and (#813).\n"
    residue = gates.scan_process_residue(text)
    assert [h.line for h in residue] == [1, 2, 2]
    assert len(gates.scan_pr_numbers(text)) == 2
    assert gates.scan_process_residue("Analytic continuation of L(s, χ).") == []
    # Packets of representations are mathematics; the explorer's packets are process.
    assert gates.scan_process_residue("Arthur packets, the tempered packet of φ and wave-packets of Eisenstein series.") == []
    assert len(gates.scan_process_residue("made from the sources packet; see packets/Alpha.json")) == 2


def test_latex_only_outside_code():
    text = "Prose with $x^2$ and \\(y\\).\n\n```text\n$ok$ \\(ok\\)\n```\n\nCode `f $ x` and `x_{i}`.\n\n    $indented code$\n"
    hits = gates.scan_latex(text)
    assert [h.line for h in hits] == [1, 1, 1]          # two $ and one \( on line 1, nothing in code
    assert gates.scan_tex_residue("bad x_{i} here\n`fine x_{i}`") and not gates.scan_tex_residue("`fine x_{i}`")
    # a list item's continuation is prose, not an indented code block
    assert gates.scan_latex("- item\n    continued with $x$\n")


def test_set_option_counts_code_only():
    lean = "/-- never set_option -/\n-- set_option in a comment\nset_option maxHeartbeats 400000 in\ntheorem t : True := trivial\n"
    hits = gates.scan_set_option(lean)
    assert [h.line for h in hits] == [3]
    assert gates.scan_set_option("/- nested /- set_option -/ still comment -/\n") == []


GATE_SH_SORRY_DATA = r"^(noncomputable )?(def|abbrev|instance)[^:]*:=\s*sorry"


def test_sorry_data_catches_typed_and_multiline_definitions():
    lean = textwrap.dedent("""\
        def a : ℕ := sorry
        noncomputable def b (x : ℕ) :
            ℕ :=
          sorry
        abbrev c := sorry
        instance : Inhabited PUnit := sorry
        def d : ℕ := 3
        theorem e : 1 = 1 := sorry
        def f (n : ℕ) : ℕ := if n = 0 then 0 else by sorry
        """)
    hits = gates.scan_sorry_data(lean)
    assert [h.line for h in hits] == [1, 2, 5, 6, 9]
    # the ported gate.sh regex missed every typed definition: this is why the scanner is per declaration
    assert re.search(GATE_SH_SORRY_DATA, "def a : ℕ := sorry") is None


def test_sorry_examples_and_lean_residue():
    lean = "example : 1 + 1 = 2 := by sorry\nexample : 1 + 1 = 2 := rfl\nlemma x : True := trivial\n#eval 1\ndef P : Prop := sorry\n"
    assert [h.line for h in gates.scan_sorry_examples(lean)] == [1]
    assert [h.line for h in gates.scan_lean_residue(lean)] == [3, 3, 4, 5]   # `lemma` and a `True` placeholder


def test_a_file_that_imports_nothing_and_the_note_for_a_bare_import_mathlib():
    assert gates.scan_no_imports("theorem t : True := trivial\n") and gates.scan_no_imports("-- import Mathlib\n")
    for lean in ("import Mathlib\n", "import Mathlib.Data.Nat.Basic\n", "import TauCeti.Foo\n",
                 "module\n\nmeta import Mathlib.Tactic.Ring\n", "public meta import Mathlib.Tactic.Ring\n",
                 "import all Mathlib.Data.Nat.Basic\n"):
        assert gates.scan_no_imports(lean) == [], lean
    assert gates.whole_mathlib_notes("import Mathlib.Data.Nat.Basic\nimport TauCeti.Foo\n") == []
    assert gates.whole_mathlib_notes("-- import Mathlib\nimport Mathlib\n") == [
        "Suggested.lean line 2, about form: `import Mathlib` imports all of Mathlib; the aim is the Mathlib modules the "
        "file needs (`#min_imports` gives a starting list). Never a finding."]
    assert gates.GATE_RULES["no-imports"] == "Suggested.lean has an import line"     # read as a heading


def test_a_dropped_name_that_is_a_component_of_an_imported_module_is_not_a_hit():
    header = "import Mathlib.Data.Nat.Basic\nimport TauCeti.Combinatorics.Wobble.Basic\n"
    lean = CLEAN_LEAN.replace("import Mathlib\n", header)
    dropped = opts(dropped_names=["Wobble"])
    r = scan_folder("Toy", CLEAN_README, lean, dropped)
    assert r.counts["dropped"] == 0 and r.counts["imports"] == 0
    blanked = gates.without_import_header(lean)
    assert blanked.split("\n")[:2] == ["", ""] and blanked.count("\n") == lean.count("\n")    # line numbers kept
    # The same name cited in the code below the header is a hit, on its line.
    cited = lean.replace("-- a comment that mentions sorry and set_option\n", "/-- After Wobble. -/\n")
    hits = scan_folder("Toy", CLEAN_README, cited, dropped).details["dropped"]
    assert [h.line for h in hits] == [cited.split("\n").index("/-- After Wobble. -/") + 1]


def test_configured_patterns_and_private_paths():
    text = "We cite DroppedRoadmap here.\nSee /home/someone/notes.\nAnchor forbidden-anchor-1."
    assert len(gates.scan_dropped_names(text, ["DroppedRoadmap"])) == 1
    assert gates.scan_dropped_names("DroppedRoadmapPartII", ["DroppedRoadmap"]) == []
    assert len(gates.scan_forbidden(text, [r"forbidden-anchor-\d"])) == 1
    assert [h.line for h in gates.scan_private_paths(text)] == [2]


def test_mechanical_agreement():
    readme = "Prove `Toy.order_one` and `Toy.order_mul` and Mathlib's `Nat.card_eq`. Check (*order-trivial*), (*order-two*)."
    assert gates.readme_identifiers_missing(readme, CLEAN_LEAN) == ["Toy.order_mul"]
    empty = "/-! ## Layer 1: a -/\n\n/-! ## Layer 2: b -/\ntheorem t : True := trivial\n"
    assert [h.text for h in gates.empty_lean_sections(empty)] == ["Layer 1: a"]
    assert gates.round_labels("label continuation-2 and gate3") and not gates.round_labels("analytic continuation")


def test_a_completed_item_names_the_library_declarations_that_realise_it():
    # A roadmap keeps its completed items and names, on an `*In Tau Ceti:*` line, the pinned Tau Ceti's
    # declarations that realise each one (prompts/sections/record.md). Those names share a namespace with
    # Suggested.lean's declarations, so read as claims about Suggested.lean they were counted as missing.
    item = ("### 1.2 Orders multiply\n\nProve that the order of a product of finite groups is the product of the "
            "orders (Author, *Example Book*, Thm I.2.4, p. 25).\n")
    realised = item + "*In Tau Ceti:* `Toy.order_prod`, `Toy.order_mul_comm`.\n"
    readme = CLEAN_README.replace("### Dependencies", realised + "\n### Dependencies")
    assert gates.readme_identifiers_missing(readme, CLEAN_LEAN) == []
    assert scan_folder("Toy", readme, CLEAN_LEAN, opts()).ok
    for label in ("**In Tau Ceti:**", "_In Tau Ceti_:", "Prove it. *In Tau Ceti:*"):
        line = realised.replace("*In Tau Ceti:*", label)
        assert gates.readme_identifiers_missing(CLEAN_README + line, CLEAN_LEAN) == [], label
    # The same name in an API bullet is still a claim that Suggested.lean declares it.
    bullet = readme + "\n- `Toy.order_prod` is multiplicative.\n"
    assert gates.readme_identifiers_missing(bullet, CLEAN_LEAN) == ["Toy.order_prod"]
    assert gates.readme_identifiers_missing(item + "In Tau Ceti we have `Toy.order_prod`.\n", CLEAN_LEAN) == \
        ["Toy.order_prod"]


def test_no_gate_asks_for_lean_counterparts_of_checks_or_counts_declarations():
    """Suggested.lean states the headline theorems: README Checks stay prose, and a file that states
    one theorem, or nothing at all, passes."""
    readme = CLEAN_README.replace("(*order-trivial*);", "(*order-trivial*);\n- the group of order two (*order-two*);")
    r = scan_folder("Toy", readme, CLEAN_LEAN, opts())
    assert r.ok, r.details
    assert "check-labels-missing" not in r.counts and "check-labels-missing" not in gates.GATE_RULES
    assert "never by adding a declaration" in gates.GATE_RULES["readme-ids-missing"]
    headline = CLEAN_LEAN.replace(
        "example : Toy.order PUnit = 1 := by simp [Toy.order] -- order-trivial\n", "")
    assert scan_folder("Toy", readme, headline, opts()).ok
    empty = textwrap.dedent("""\
        import Mathlib

        /-! # Toy: target signatures

        The roadmap is README.md. No headline theorem is statable at the pins. -/

        namespace TauCetiRoadmap.Toy

        end TauCetiRoadmap.Toy
        """)
    prose = "# Roadmap: toy groups\n\n**Summary.** Builds the order of a group.\n"
    assert scan_folder("Toy", prose, empty, opts()).ok


def test_dirty_fixture_fails_with_counts():
    readme = CLEAN_README + "\nSee pull request #900 and $x$.\n"
    lean = CLEAN_LEAN.replace("import Mathlib\n", "set_option autoImplicit true\n")
    lean += "def bad : ℕ := sorry\n"
    r = scan_folder("Toy", readme, lean, opts())
    assert not r.ok and r.exit_code == 1
    for key in ("prnum", "latex", "no-imports", "set_option", "sorry-data"):
        assert r.counts[key] >= 1, key
    assert "FAIL" in r.summary()


def test_line_cap_and_outside_folder():
    assert gates.scan_lean_length("x\n" * 11, 10) and not gates.scan_lean_length("x\n" * 10, 10)
    changed = ["TauCetiRoadmap/Toy/README.md", "README.md", "TauCetiRoadmap/Other/README.md"]
    assert gates.outside_folder(changed, "TauCetiRoadmap/Toy", []) == ["README.md", "TauCetiRoadmap/Other/README.md"]
    assert gates.outside_folder(changed, "TauCetiRoadmap/Toy", [r"^README\.md$"]) == ["TauCetiRoadmap/Other/README.md"]


def test_build_output():
    ok = "warning: ./TauCetiRoadmap/Toy/Suggested.lean:3:8: declaration uses 'sorry'\nBuild completed successfully.\n"
    assert gates.build_output_problems(ok, 0) == []
    bad = "warning: Suggested.lean:4:0: unused variable `x`\n"
    assert gates.build_output_problems(bad, 0) == ["warning: Suggested.lean:4:0: unused variable `x`"]
    assert gates.build_output_problems("error: Suggested.lean:1:0: unknown identifier\n", 1)[0] == "build exited 1"


LONG_PATH = "/home/chris/.local/state/tauceti/projects/TauCetiRoadmap/workers/chris-4/board/packages/" \
            "QSeriesPartitionsAndMockModularForms/Suggested.lean"
OBJECT_FILE_ERROR = (f"{LONG_PATH}:1:0: error: object file '/home/chris/.local/state/tauceti/projects/TauCetiRoadmap/"
                     "workers/chris-4/content/.lake/packages/TauCeti/.lake/build/lib/lean/TauCeti/Combinatorics/Enumerative/"
                     "Partition/Conjugate.olean' of module TauCeti.Combinatorics.Enumerative.Partition.Conjugate does not exist")


def test_elaboration_errors_are_kept_whole_and_warnings_drop_out_when_an_error_is_present():
    """Regression (2026-10-21, chris-4, FIX-RT-QSeriesPartitionsAndMockModularForms~2): the first error
    was cut at 200 characters, mid-path, and buried under eleven linter warnings."""
    out = (OBJECT_FILE_ERROR + "\n"
           "warning: TauCetiRoadmap/QSeriesPartitionsAndMockModularForms/Suggested.lean:122:70: this tactic is never executed\n"
           "warning: TauCetiRoadmap/QSeriesPartitionsAndMockModularForms/Suggested.lean:735:36: Variable name `hτ` is not "
           "explicitly referenced.\nHint: The binding can be removed (if unused) or named `_` (if used implicitly).\n")
    problems = gates.build_output_problems(out, 1)
    assert problems == ["build exited 1", OBJECT_FILE_ERROR]       # whole, over 200 characters, and no warning
    assert len(OBJECT_FILE_ERROR) > 200
    # Without an error the warnings stay, each with its continuation lines; `sorry` is never one.
    warnings_only = out.split("\n", 1)[1] + "warning: Suggested.lean:3:8: declaration uses 'sorry'\nBuild completed successfully.\n"
    problems = gates.build_output_problems(warnings_only, 0)
    assert len(problems) == 2 and problems[0].endswith("this tactic is never executed")
    assert problems[1].endswith("explicitly referenced.\n    Hint: The binding can be removed (if unused) or named `_` (if used implicitly).")
    # A goal is part of its error, and a message is capped at 1000 characters, never a line at 200.
    goal = "Suggested.lean:12:4: error: unsolved goals\nx : ℕ\n⊢ x = x\nerror: Lean exited with code 1\n"
    assert gates.build_output_problems(goal, 1)[1] == "Suggested.lean:12:4: error: unsolved goals\n    x : ℕ\n    ⊢ x = x"
    huge = "Suggested.lean:1:0: error: " + "y" * 2000 + "\n"
    assert len(gates.build_output_problems(huge, 1)[1]) == 1000
    # The cap is on the number of diagnostics; the first error of every file survives it.
    many = "".join(f"A.lean:{k}:0: error: e{k}\n" for k in range(1, 60)) + "B.lean:7:0: error: first of B\n"
    problems = gates.build_output_problems(many, 1)
    assert len(problems) == 1 + gates.MAX_DIAGNOSTICS + 1 and "B.lean:7:0: error: first of B" in problems
    assert problems[-1] == "… and 20 more errors not shown"


NEEDED = "import Mathlib.Data.Nat.Basic\nimport Mathlib.GroupTheory.OrderOfElement\n"


def test_the_imports_are_the_mathlib_modules_needed_and_the_tauceti_modules_used():
    """The rule: the Mathlib modules the file needs rather than all of Mathlib, and the individual `TauCeti.*`
    modules it uses; each once, nothing else, nothing below the header. A bare `import Mathlib` passes, with a
    note about form."""
    needed = CLEAN_LEAN.replace("import Mathlib\n", NEEDED)
    assert gates.scan_lean_imports(needed) == []
    assert gates.scan_lean_imports("") == []           # no import at all is `no-imports`' finding
    assert gates.scan_lean_imports("-- import TauCeti.Foo\n/-! import Mathlib.Data.Nat.Basic -/\nimport Mathlib\n") == []
    assert gates.scan_lean_imports("public import Mathlib.Data.Nat.Basic\n") == []
    with_tauceti = needed.replace(NEEDED, NEEDED + "import TauCeti.Combinatorics.Enumerative.Partition.Conjugate\n"
                                                   "import TauCeti.NumberTheory.ModularForms.Eta\n")
    assert gates.scan_lean_imports(with_tauceti) == []
    assert gates.tauceti_imports(with_tauceti) == ["TauCeti.Combinatorics.Enumerative.Partition.Conjugate",
                                                   "TauCeti.NumberTheory.ModularForms.Eta"]
    assert gates.tauceti_imports(needed) == []
    r = scan_folder("Toy", CLEAN_README, with_tauceti, opts())
    assert r.ok and r.counts["imports"] == 0 and r.notes == []
    # A bare `import Mathlib`, alone or beside Mathlib modules, passes: one note about form, never a count.
    for lean in (CLEAN_LEAN, CLEAN_LEAN.replace("import Mathlib\n", "import Mathlib\n" + NEEDED),
                 with_tauceti.replace(NEEDED, "import Mathlib\n")):
        assert gates.scan_lean_imports(lean) == []
        r = scan_folder("Toy", CLEAN_README, lean, opts())
        assert r.ok and r.counts["imports"] == 0 and r.notes == gates.whole_mathlib_notes(lean) != []
    assert "note" not in scan_folder("Toy", CLEAN_README, CLEAN_LEAN, opts()).summary() and \
        scan_folder("Toy", CLEAN_README, CLEAN_LEAN, opts()).to_dict()["notes"][0].startswith("Suggested.lean line 1, ")
    # A roadmap module, another package, a duplicate, an import below the header: refused. The order of the two
    # libraries' modules is not checked (Lean does not care).
    roadmap = needed.replace(NEEDED, NEEDED + "import TauCetiRoadmap.Other.Suggested\n")
    hits = gates.scan_lean_imports(roadmap)
    assert [h.line for h in hits] == [1]
    assert hits[0].text == ("Suggested.lean imports: the Mathlib modules it needs and the `TauCeti.*` modules it "
                            "uses, each once and all in the header, nothing else; found: `import Mathlib.Data.Nat.Basic` "
                            "(line 1), `import Mathlib.GroupTheory.OrderOfElement` (line 2), "
                            "`import TauCetiRoadmap.Other.Suggested` (line 3)")
    other = needed.replace(NEEDED, NEEDED + "import Batteries.Data.List.Basic\n")
    assert len(gates.scan_lean_imports(other)) == 1
    assert len(gates.scan_lean_imports("import Mathlib.Data.Nat.Basic\nimport Mathlib.Data.Nat.Basic\n")) == 1
    assert len(gates.scan_lean_imports("import Mathlib\nimport TauCeti.A\nimport TauCeti.A\n")) == 1
    assert gates.scan_lean_imports("import TauCeti.A\nimport Mathlib.Data.Nat.Basic\n") == []
    inside = needed.replace("-- a comment that mentions sorry and set_option\n", "import Mathlib.Tactic\n")
    hits = gates.scan_lean_imports(inside)
    assert len(hits) == 1 and hits[0].text.endswith("`import Mathlib.Tactic` (line 15, after the header)")
    for lean, count in ((needed, 0), (with_tauceti, 0), (CLEAN_LEAN, 0), (roadmap, 1), (other, 1), (inside, 1)):
        assert scan_folder("Toy", CLEAN_README, lean, opts()).counts["imports"] == count
    assert not scan_folder("Toy", CLEAN_README, roadmap, opts()).ok
    assert gates.lean_imports(needed)[:1] == [(1, "Mathlib.Data.Nat.Basic", "import Mathlib.Data.Nat.Basic")]


def test_every_form_of_an_import_line_is_read_and_a_module_header_keeps_the_probe_after_its_imports(tmp_path):
    header = ("module\n\npublic import Mathlib.Data.Nat.Basic\nmeta import Mathlib.Tactic.Ring\n"
              "public meta import TauCeti.Wobble.Basic\nimport all TauCeti.Wobble.Extra\n")
    lean = CLEAN_LEAN.replace("import Mathlib\n", header)
    assert gates.lean_imports(lean)[:4] == [
        (3, "Mathlib.Data.Nat.Basic", "public import Mathlib.Data.Nat.Basic"),
        (4, "Mathlib.Tactic.Ring", "meta import Mathlib.Tactic.Ring"),
        (5, "TauCeti.Wobble.Basic", "public meta import TauCeti.Wobble.Basic"),
        (6, "TauCeti.Wobble.Extra", "import all TauCeti.Wobble.Extra")]
    assert gates.tauceti_imports(lean) == ["TauCeti.Wobble.Basic", "TauCeti.Wobble.Extra"]
    assert gates.scan_no_imports(lean) == [] and gates.scan_lean_imports(lean) == []
    assert gates.header_last_line(lean) == 6
    r = scan_folder("Toy", CLEAN_README, lean, opts())
    assert r.counts["imports"] == 0 and r.counts["no-imports"] == 0 and r.notes == []
    # The existence check reads each form.
    tauceti = tmp_path / "TauCeti"
    (tauceti / "Wobble").mkdir(parents=True)
    (tauceti / "Wobble" / "Basic.lean").write_text("-- x\n")
    assert [h.text for h in gates.scan_lean_imports(lean, tauceti)] == [
        "Suggested.lean imports: TauCeti module TauCeti.Wobble.Extra does not exist at the pinned Tau Ceti"]
    assert gates.foreign_imports(lean, tauceti) == ["TauCeti.Wobble.Extra"]
    # A `meta import` or `import all` below the header is late; a `public meta import` of a roadmap is refused.
    for late in ("meta import Mathlib.Tactic.Ring", "import all Mathlib.Data.Nat.Basic"):
        below = lean.replace("-- a comment that mentions sorry and set_option\n", late + "\n")
        hits = gates.scan_lean_imports(below)
        assert len(hits) == 1 and hits[0].text.endswith(f"`{late}` (line 19, after the header)"), late
    assert len(gates.scan_lean_imports("public meta import TauCetiRoadmap.Other.Suggested\n")) == 1
    # The padding probe's option goes after the header's last import line, whatever its form ...
    probe, probed = gates.padding_probe_text(lean)
    lines = probe.split("\n")
    assert lines[:7] == header.split("\n")[:6] + ["set_option maxHeartbeats 40000"]
    assert probed == {21: "Toy.order_one"} and lines[20].startswith("theorem Toy.order_one")
    # ... and after the `module` line of a header with no import line, never before it.
    probe, probed = gates.padding_probe_text("module\n\ntheorem t : 1 = 1 := sorry\n")
    assert probe.split("\n")[:2] == ["module", "set_option maxHeartbeats 40000"] and probed == {4: "t"}
    assert gates.header_last_line("theorem t : 1 = 1 := sorry\n") == 0


def test_no_lane_fails_on_a_bare_import_mathlib():
    # Every lane decides by the counts: the gate lane, the port, the package and its fix take the problems of
    # `lanes.base.scan_problems`; the reviewer's `gate.md` lists the failing counts; the reply's sentence reads
    # `ok`. A note is none of these.
    from tauceti_roadmap_worker import replies
    from tauceti_roadmap_worker.lanes.base import scan_problems
    r = scan_folder("Toy", CLEAN_README, CLEAN_LEAN, opts())
    assert r.notes and r.ok and r.exit_code == 0 and scan_problems(r) == []
    assert replies.validation_sentence("1111111", r).endswith("every automatic check passed.")


def test_a_mathlib_module_must_exist_at_the_pinned_mathlib_when_its_sources_are_at_hand(tmp_path):
    checkout = tmp_path / "content"
    sources = checkout / ".lake" / "packages" / "mathlib" / "Mathlib"
    (sources / "Data" / "Nat").mkdir(parents=True)
    (sources / "Data" / "Nat" / "Basic.lean").write_text("-- x\n")
    # An empty or half-made clone is not at hand: without `Mathlib/Init.lean` nothing is reported missing.
    assert gates.mathlib_sources(checkout) is None
    (sources / "Init.lean").mkdir()                                       # a directory of that name does not count
    assert gates.mathlib_sources(checkout) is None
    (sources / "Init.lean").rmdir()
    (sources / "Init.lean").write_text("-- x\n")
    assert gates.mathlib_sources(checkout) == sources
    assert gates.mathlib_sources(tmp_path / "nowhere") is None and gates.mathlib_sources(None) is None
    lean = "import Mathlib\nimport Mathlib.Data.Nat.Basic\nimport Mathlib.Data.Nope\n"
    assert [(h.line, h.text) for h in gates.scan_lean_imports(lean, mathlib=sources)] == [
        (3, "Suggested.lean imports: Mathlib module Mathlib.Data.Nope does not exist at the pinned Mathlib")]
    assert gates.scan_lean_imports(lean) == []                            # without the sources: accepted
    assert gates.mathlib_module_exists("Mathlib", sources) and not gates.mathlib_module_exists("Mathlib.", sources)
    # A directory with the module's name and no `.lean` file is no module; `«»` around a component is read away.
    assert not gates.mathlib_module_exists("Mathlib.Data.Nat", sources)
    assert [h.line for h in gates.scan_lean_imports("import Mathlib.Data.Nat\n", mathlib=sources)] == [1]
    assert gates.mathlib_module_exists("Mathlib.«Data».Nat.«Basic»", sources)
    assert gates.scan_lean_imports("import Mathlib.«Data».Nat.Basic\n", mathlib=sources) == []
    assert gates.module_components("TauCeti.«Wob.ble».X") == ["TauCeti", "Wob.ble", "X"]
    (sources / "Data" / "Wob.ble.lean").write_text("-- x\n")
    assert gates.mathlib_module_exists("Mathlib.Data.«Wob.ble»", sources)
    assert scan_folder("Toy", CLEAN_README, lean, opts(mathlib_sources=sources)).counts["imports"] == 1
    assert GateOptions.from_config(example_config(), mathlib=sources).mathlib_sources == sources
    # The full gate finds them in the worktree it runs in, as it finds Tau Ceti's.
    folder = checkout / "TauCetiRoadmap" / "Toy"
    folder.mkdir(parents=True)
    (folder / "README.md").write_text(CLEAN_README)
    (folder / "Suggested.lean").write_text(CLEAN_LEAN.replace("import Mathlib\n", "import Mathlib.Data.Nope\n"))
    r = gates.run_gate(checkout, "Toy", opts())
    assert r.details["imports"][0].text.endswith("Mathlib.Data.Nope does not exist at the pinned Mathlib")


def test_a_tauceti_module_must_exist_at_the_pinned_tau_ceti_when_its_sources_are_at_hand(tmp_path):
    checkout = tmp_path / "content"
    sources = checkout / ".lake" / "packages" / "TauCeti" / "TauCeti"
    (sources / "Combinatorics" / "Enumerative" / "Partition").mkdir(parents=True)
    (sources / "Combinatorics" / "Enumerative" / "Partition" / "Conjugate.lean").write_text("-- x\n")
    assert gates.tauceti_sources(checkout) == sources
    assert gates.tauceti_sources(tmp_path / "nowhere") is None and gates.tauceti_sources(None) is None
    lean = "import Mathlib\nimport TauCeti.Combinatorics.Enumerative.Partition.Conjugate\nimport TauCeti.Nope.Missing\n"
    hits = gates.scan_lean_imports(lean, sources)
    assert [(h.line, h.text) for h in hits] == [
        (3, "Suggested.lean imports: TauCeti module TauCeti.Nope.Missing does not exist at the pinned Tau Ceti")]
    assert gates.scan_lean_imports(lean, None) == []                     # without the sources: accepted
    assert gates.scan_lean_imports("import Mathlib\nimport TauCeti.Combinatorics.Enumerative.Partition.Conjugate\n", sources) == []
    assert not gates.tauceti_module_exists("TauCeti.", sources) and gates.tauceti_module_exists("TauCeti.Anything", None)
    # A directory with the module's name and no `.lean` file is reported missing.
    assert [h.text for h in gates.scan_lean_imports("import TauCeti.Combinatorics.Enumerative.Partition\n", sources)] == [
        "Suggested.lean imports: TauCeti module TauCeti.Combinatorics.Enumerative.Partition does not exist at the "
        "pinned Tau Ceti"]
    assert gates.tauceti_module_exists("TauCeti.Combinatorics.«Enumerative».Partition.Conjugate", sources)
    assert scan_folder("Toy", CLEAN_README, lean, opts(tauceti_sources=sources)).counts["imports"] == 1
    assert scan_folder("Toy", CLEAN_README, lean, opts()).counts["imports"] == 0
    assert GateOptions.from_config(example_config(), tauceti=sources).tauceti_sources == sources


def test_a_missing_object_file_is_explained_only_for_an_import_that_is_neither_mathlib_nor_tau_ceti(tmp_path):
    problems = ["build exited 1", OBJECT_FILE_ERROR]
    tauceti = "import Mathlib\nimport TauCeti.Combinatorics.Enumerative.Partition.Conjugate\n"
    foreign = "import Mathlib\nimport TauCetiRoadmap.Other.Suggested\n"
    assert gates.explain_build_problems(foreign, problems) == problems + [gates.IMPORT_EXPLANATION]
    assert gates.explain_build_problems(tauceti, problems) == problems       # a Tau Ceti module: the build makes it
    assert gates.explain_build_problems("import Mathlib\n", problems) == problems        # a real missing olean
    other = ["build exited 1", "Suggested.lean:4:0: error: unknown identifier `foo`"]
    assert gates.explain_build_problems(foreign, other) == other                        # not an import's error
    assert gates.explain_build_problems(foreign, []) == []
    # With the pinned sources at hand a Tau Ceti module that does not exist there is foreign too.
    sources = tmp_path / "TauCeti"
    sources.mkdir()
    assert gates.explain_build_problems(tauceti, problems, sources) == problems + [gates.IMPORT_EXPLANATION]
    assert gates.foreign_imports(tauceti, sources) == ["TauCeti.Combinatorics.Enumerative.Partition.Conjugate"]
    assert gates.foreign_imports(tauceti) == [] and gates.foreign_imports(foreign) == ["TauCetiRoadmap.Other.Suggested"]
    # A Mathlib module is no foreign import (the rule asks for them); one missing from the pinned Mathlib is.
    needed = "import Mathlib.Data.Nat.Basic\nimport Mathlib.Data.Nope\n"
    assert gates.foreign_imports(needed) == [] and gates.explain_build_problems(needed, problems) == problems
    mathlib = tmp_path / "Mathlib"
    (mathlib / "Data" / "Nat").mkdir(parents=True)
    (mathlib / "Data" / "Nat" / "Basic.lean").write_text("-- x\n")
    assert gates.foreign_imports(needed, None, mathlib) == ["Mathlib.Data.Nope"]
    assert gates.explain_build_problems(needed, problems, None, mathlib) == problems + [gates.IMPORT_EXPLANATION]


def test_layer_ids():
    bad = ("## Layer 0 Discrete convexity\n\n### 0.1 Heights\n\n## Layer 1: valuations\n\n"
           "## Layer 2 Coefficients, Gauss values\n")
    hits = gates.scan_layer_ids(bad)
    assert [h.line for h in hits] == [1, 7], hits
    assert "'Layer 0 Discrete convexity'" in hits[0].text and "'Layer 2 Coefficients'" in hits[1].text
    good = ("### Part A — algebra\n\n### Part B: analysis\n\n### Stage 3 (optional)\n\n"
            "### Part A\n\n### Layer 4.5a: interlude\n")
    assert gates.scan_layer_ids(good) == []
    assert gates.scan_layer_ids("### L0A — sheaves\n\n### S1: the site\n") == []
    assert gates.scan_layer_ids("# Roadmap\n\nNo layers here.\n") == []
    assert gates.readme_layers(bad + "\n## Layer 1: valuations again\n") == [
        ("Layer 0 Discrete convexity", "Layer 0 Discrete convexity", 1), ("Layer 1", "Layer 1: valuations", 5),
        ("Layer 2 Coefficients", "Layer 2 Coefficients, Gauss values", 7)]
    assert gates.readme_layers("## Layer 3: rings (p odd)\n")[0][:2] == ("Layer 3", "Layer 3: rings")
    r = scan_folder("Toy", CLEAN_README.replace("## Layer 1: orders", "## Layer 1 orders"), CLEAN_LEAN, opts())
    assert r.counts["layer-ids"] == 1 and not r.ok, r.details


def test_the_scanners_read_a_tagged_readme_as_its_untagged_twin():
    # Rows 1, 11 and 12 of the readers' study: a layer heading with no title (`## Layer 2<a id=...></a>` was a
    # `layer-ids` hit), a title that keeps the anchor, the targets quoted in a brief's sample, every anchor
    # counted as residue.
    plain = (CLEAN_README.replace("Mathlib `Nat.card`.", "Mathlib `Nat.card`; OldGroups §1.2 (dropped).")
             + "\n## Layer 2\n\n### 2.1 Indices\n\nAs in ToyRings §3.1.\n\n**2.2 A bold target.** Its statement.\n")
    text = tagged(plain)
    assert text.count("<a id=") == 5 and '## Layer 2<a id="' in text
    options = opts(dropped_names=["OldGroups"], order=["Toy", "ToyRings"], sibling_readmes={"ToyRings": "# R\n"})
    a, b = scan_folder("Toy", plain, CLEAN_LEAN, options), scan_folder("Toy", text, CLEAN_LEAN, options)
    assert b.counts == a.counts and b.details == a.details              # the same hits, at the same lines
    assert a.counts["dropped"] == 1 and a.counts["residue"] == 0 and a.counts["layer-ids"] == 0
    assert gates.readme_layers(text) == gates.readme_layers(plain) == [("Layer 1", "Layer 1: orders", 5),
                                                                        ("Layer 2", "Layer 2", 19)]
    assert gates.readme_targets(text) == gates.readme_targets(plain) == ["1.1 The order", "2.1 Indices"]
    assert gates.scan_target_ids(text) == gates.scan_target_ids(plain) == []


def test_gate_runs_depcheck_when_order_given():
    readme = CLEAN_README + "\n*Needs:* Later §2.\n"
    sib = {"Later": "# Roadmap: later\n"}
    r = scan_folder("Toy", readme, CLEAN_LEAN, opts(order=["Toy", "Later"], sibling_readmes=sib))
    assert r.counts["depcheck"] == 1 and r.details["depcheck"][0].startswith("UPWARD: Toy")


# --- the anchor residue, repaired mechanically (explorer imports, the fix lane before its agent) -----

def test_github_slugs():
    assert gates.github_slug("Layer 0: Entire functions and quantitative prime estimates") == \
        "layer-0-entire-functions-and-quantitative-prime-estimates"
    # Mathematics in a heading: Greek letters stay (lower-cased), TeX braces, bars and operators go.
    assert gates.github_slug("0.11 Mertens's first theorem and Σ_{p | N} log p/p = O(log log N)") == \
        "011-mertenss-first-theorem-and-σ_p--n-log-pp--olog-log-n"
    assert gates.github_slug("6.43 The Gibbs states φ_{β,u}") == "643-the-gibbs-states-φ_βu"
    assert gates.github_slug("Foo — Bar") == "foo--bar"
    assert gates.github_slug("The `snake_case` lemma and *emphasis* and _also_") == \
        "the-snake_case-lemma-and-emphasis-and-also"
    assert gates.github_slug("x² and a₀ in [a link](https://example.org) &amp; more") == "x-and-a-in-a-link--more"


ANCHORED = textwrap.dedent("""\
    # Roadmap

    See [the estimate](#chebyshev-estimate-legacy), [layer 0](#layer-0-primes),
    [the remark](#remark-legacy) and [a missing one](#nowhere).

    <a id="layer-0-primes"></a>

    ## Layer 0: Primes

    <a id="chebyshev-estimate-legacy"></a>
    <a id="second-legacy-id"></a>

    ### 0.1 Chebyshev's estimate for θ(x)

    Text with \\[#I(κ)\\](#I(κ)/2) as mathematics, and `[code](#chebyshev-estimate-legacy)` in a span.

    <a id="remark-legacy"></a>

    A remark under 0.1, then an inline <a id="inline-legacy"></a> tag.

    ### <a id="dup-legacy"></a>0.1 Chebyshev's estimate for θ(x)

    [again][ref]

    [ref]: #dup-legacy
    """)


def test_strip_anchors_removes_the_tags_and_points_links_at_heading_slugs():
    fixed = gates.strip_anchors(ANCHORED)
    assert "<a " not in fixed.text and gates.scan_process_residue(fixed.text) == []
    assert fixed.removed == 6 and fixed.unresolved == ["nowhere"]
    first = "01-chebyshevs-estimate-for-θx"
    assert f"[the estimate](#{first})" in fixed.text
    assert "[layer 0](#layer-0-primes)" in fixed.text                     # the tag's id is already the slug
    assert f"[the remark](#{first})" in fixed.text                        # a tag before a paragraph: its section
    assert "[ref]: #01-chebyshevs-estimate-for-θx-1" in fixed.text        # the second heading of that name
    assert fixed.rewritten == 3
    # Nothing else changes: the mathematics, the code span, a link to no tag, the headings' text.
    assert "\\[#I(κ)\\](#I(κ)/2)" in fixed.text and "`[code](#chebyshev-estimate-legacy)`" in fixed.text
    assert "[a missing one](#nowhere)" in fixed.text
    assert "### 0.1 Chebyshev's estimate for θ(x)\n\n[again][ref]" in fixed.text
    assert "an inline tag." in fixed.text
    # A line that held only tags goes with the blank line after it.
    assert "## Layer 0: Primes\n\n### 0.1" in fixed.text and "\n\n\n" not in fixed.text
    assert fixed.summary() == ("6 anchor tags removed from README.md, 3 internal links pointed at heading slugs, "
                               "internal links to no heading: #nowhere")


def test_strip_anchors_leaves_a_readme_without_tags_alone():
    text = "# R\n\n[x](#nowhere)\n\n```\n<a id=\"in-code\">\n```\n"
    fixed = gates.strip_anchors(text)
    assert fixed.text == text and fixed.removed == 0 and fixed.rewritten == 0
    wrapped = gates.strip_anchors('A <a id="t">Theorem</a> named.\n')
    assert wrapped.text == "A Theorem named.\n" and wrapped.removed == 1


def test_an_anchor_tag_another_roadmap_links_to_is_kept():
    # A revision renames `## A2. Schemes` to `## Layer 2: Schemes`; Beta, on main, links to the old id.
    readme = ("# Alpha\n\n<a id=\"a2-schemes\"></a>\n\n## Layer 2: Schemes\n\nText.\n\n"
              "<a id=\"nobody-links-here\"></a>\n\n### 2.1 Points\n\n<a id=\"layer-3-maps\"></a>\n\n## Layer 3: Maps\n\n"
              "An inline <a id=\"a2-schemes\"></a> tag.\n\n```\n<a id=\"a2-schemes\"></a>\n```\n")
    others = [("main", "Beta", "See [Alpha A2](../Alpha/README.md#a2-schemes) and [maps](../Alpha/README.md#layer-3-maps)."),
              ("#7", "Gamma", "[points](../Alpha/README.md#Nobody-Links-Here-Either), [x](../Delta/README.md#nobody-links-here)"),
              ("main", "Alpha", "[self](../Alpha/README.md#nobody-links-here)")]
    linked = gates.linked_anchors("Alpha", others)
    assert linked == {"a2-schemes", "layer-3-maps", "nobody-links-here-either"}       # its own links do not count
    # A reference-style link names its target on a line of its own: it counts as the inline form does.
    by_reference = [("main", "Beta", "See [Alpha A2][alpha].\n\n[alpha]: ../Alpha/README.md#a2-schemes\n[x]: <../Alpha/README.md#In-Angles>\n")]
    assert gates.linked_anchors("Alpha", by_reference) == {"a2-schemes", "in-angles"}
    assert gates.kept_anchor_lines(readme, gates.linked_anchors("Alpha", by_reference)) == {2}
    pinned = [("main", "Beta", "[x]: https://github.com/someone/Fork/blob/5164eb00764fb2e/TauCetiRoadmap/Alpha/README.md#a2-schemes\n")]
    assert gates.linked_anchors("Alpha", pinned) == set()                 # the file at one commit: nothing to keep
    assert gates.kept_anchor_lines(readme, linked) == {2}
    # Residue still: the tag nobody links to, the tag whose id the heading has anyway, the inline tag, the fenced one.
    assert [h.line for h in gates.scan_process_residue(readme, linked)] == [9, 13, 17, 20]
    assert len(gates.scan_process_residue(readme)) == 5                               # without the links: every tag
    fixed = gates.strip_anchors(readme, linked)
    assert fixed.removed == 4 and "<a id=\"a2-schemes\"></a>\n\n## Layer 2: Schemes" in fixed.text
    assert "nobody-links-here" not in fixed.text and "<a id=\"layer-3-maps\">" not in fixed.text
    assert gates.strip_anchors(readme).removed == 5                                    # without the links: every tag
    opts = gates.GateOptions(open_readmes=others)
    assert [h.line for h in gates.scan_folder("Alpha", readme, "import Mathlib\n", opts).details["residue"]] == [9, 13, 17, 20]


TAGGED_ANCHORS = textwrap.dedent("""\
    # Roadmap: Alpha

    <a id="a2-schemes"></a>

    ## Layer 2: Schemes<a id="3bcdfg"></a>

    ### 2.1 Points<a id="4cdfgh"></a>

    **2.2 A bold unit.**<a id="5dfghj"></a> Its statement, as in Beta §1.9 and Layer 2.
    A stray <a id="stray"></a> anchor, and a [link](#3bcdfg) to a tag.
    """)


def test_a_section_tag_is_not_residue_and_the_kept_anchor_rule_is_unchanged():
    linked = frozenset({"a2-schemes"})
    # The section tags' anchors are not counted; the stray anchor is, and so is the kept anchor line when no
    # other roadmap links to it.
    assert [h.line for h in gates.scan_process_residue(TAGGED_ANCHORS, linked)] == [10]
    assert [h.line for h in gates.scan_process_residue(TAGGED_ANCHORS)] == [3, 10]
    # An anchor whose id is not of the tag's syntax stays residue wherever it stands, glued or not.
    for anchor in ('<a id="layer-2"></a>', '<a id="3BCDFG"></a>', '<a id="3bcdfg1"></a>', '<a id="3bcdf"></a>'):
        assert len(gates.scan_process_residue(f"## Layer 2: Schemes{anchor}\n")) == 1
    # The gate reads the README without its tags: the same counts as the untagged twin's.
    plain = sectiontags.strip_tags(TAGGED_ANCHORS)
    opts = gates.GateOptions(open_readmes=[("main", "Beta", "[x](../Alpha/README.md#a2-schemes)")])
    assert scan_folder("Alpha", TAGGED_ANCHORS, CLEAN_LEAN, opts).counts == scan_folder("Alpha", plain, CLEAN_LEAN, opts).counts
    assert scan_folder("Alpha", TAGGED_ANCHORS, CLEAN_LEAN, opts).counts["residue"] == 1


def test_strip_anchors_keeps_section_tags_and_links_to_a_tag():
    fixed = gates.strip_anchors(TAGGED_ANCHORS)
    assert fixed.removed == 2 and fixed.unresolved == []         # the kept-anchor line (nobody links) and the stray one
    assert fixed.text == TAGGED_ANCHORS.replace('<a id="a2-schemes"></a>\n\n', "").replace(' <a id="stray"></a>', "")
    assert "[link](#3bcdfg)" in fixed.text and fixed.rewritten == 0    # no tag pointed at a heading slug
    # with the link another roadmap makes, the old id stays too, and a README of section tags alone is untouched
    assert gates.strip_anchors(TAGGED_ANCHORS, frozenset({"a2-schemes"})).text == TAGGED_ANCHORS.replace(
        ' <a id="stray"></a>', "")
    only_tags = TAGGED_ANCHORS.replace('<a id="a2-schemes"></a>\n\n', "").replace(' <a id="stray"></a>', "")
    untouched = gates.strip_anchors(only_tags)
    assert untouched.text == only_tags and untouched.removed == 0


def test_an_old_anchor_beside_a_tag_anchor_is_repaired_as_before():
    # A legacy anchor on a line of anchors before a heading goes, and a link to it points at that heading, as it
    # did before section tags; the misplaced tag anchor beside it stays, and so does its line.
    readme = ("# Roadmap: Alpha\n\n[it](#sec-1) and [the tag](#7k2qxm).\n\n"
              '<a id="sec-1"></a><a id="7k2qxm"></a>\n## Layer 1: Rings\n\nText.\n')
    plain = readme.replace('<a id="7k2qxm"></a>', "")
    fixed, before = gates.strip_anchors(readme), gates.strip_anchors(plain)
    assert "[it](#layer-1-rings)" in fixed.text and "[it](#layer-1-rings)" in before.text
    assert fixed.text == ("# Roadmap: Alpha\n\n[it](#layer-1-rings) and [the tag](#7k2qxm).\n\n"
                          '<a id="7k2qxm"></a>\n## Layer 1: Rings\n\nText.\n')
    assert (fixed.removed, fixed.rewritten, fixed.unresolved) == (before.removed, before.rewritten, []) == (1, 1, [])
    # An old anchor on a line of its own, then a tag anchor on the next: the old one still marks the next heading.
    readme = '# Roadmap: Alpha\n\n<a id="sec-1"></a>\n<a id="7k2qxm"></a>\n\n## Layer 1: Rings\n\n[it](#sec-1)\n'
    fixed = gates.strip_anchors(readme)
    assert "[it](#layer-1-rings)" in fixed.text and '\n<a id="7k2qxm"></a>\n\n## Layer 1' in fixed.text


def test_target_ids():
    # Prefixed subsection ids (`### PA.0.12`, `### NR0.1`) make the target reader see nothing: each heading is reported.
    bad = ("# Roadmap\n\n## Layer PA.0: Foundations\n\n### PA.0.1 Resolvability\n\nText.\n\n### PA.0.2 Covers\n\n"
           "## Layer NR1: Hecke images\n\n### NR1.1 Selected images\n\n### Examples\n\n- one\n")
    hits = gates.scan_target_ids(bad)
    assert [h.line for h in hits] == [5, 9, 13], hits
    assert "'PA.0.1'" in hits[0].text and "### k.n Title" in hits[0].text
    # A layered README with no target heading at all is reported once, on its first layer line.
    empty = "# Roadmap\n\n## Scope\n\ntext\n\n## Layer 1: orders\n\nProse only.\n"
    hits = gates.scan_target_ids(empty)
    assert [h.line for h in hits] == [7] and "states no targets" in hits[0].text, hits
    # The required form passes, bold target names pass, and a README without layers is not checked.
    assert gates.scan_target_ids(CLEAN_README) == []
    assert gates.scan_target_ids("## Layer 1: x\n\n**The order.** Define it.\n") == []
    assert gates.scan_target_ids("# Roadmap\n\nNo layers here.\n") == []
    r = scan_folder("Toy", CLEAN_README.replace("### 1.1", "### T1.1"), CLEAN_LEAN, opts())
    assert r.counts["target-ids"] >= 1 and not r.ok, r.details


# --- roadmaps on the content repository's main are never upward suppliers ---------------------------

def content_clone(tmp_path):
    """A clone of a content repository whose main holds the roadmaps Later and, nested, Family/Deep,
    an archived one under Completed/, and a references folder; the clone adds Toy, which cites Later."""
    import subprocess
    env = {"GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@x"}

    def git(cwd, *args):
        subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, env={**__import__("os").environ, **env})
    origin, seed, wt = tmp_path / "origin.git", tmp_path / "seed", tmp_path / "wt"
    subprocess.run(["git", "init", "-q", "--bare", "--initial-branch=main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
    for rel in ("TauCetiRoadmap/Later/README.md", "TauCetiRoadmap/Family/README.md", "TauCetiRoadmap/Family/Deep/README.md",
                "Completed/Old/README.md", "TauCetiRoadmap/Later/references/README.md", "TauCetiRoadmap/README.md"):
        (seed / rel).parent.mkdir(parents=True, exist_ok=True)
        (seed / rel).write_text("# Roadmap\n")
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "main")
    git(seed, "push", "-q", str(origin), "HEAD:refs/heads/main")
    subprocess.run(["git", "clone", "-q", str(origin), str(wt)], check=True)
    toy = wt / "TauCetiRoadmap" / "Toy"
    toy.mkdir(parents=True)
    (toy / "README.md").write_text(CLEAN_README + "\n*Needs:* Later §2.\n")
    (toy / "Suggested.lean").write_text(CLEAN_LEAN)
    (toy / "metadata.toml").write_text('topic = "math.GR"\n')
    git(wt, "add", "-A")
    git(wt, "commit", "-q", "-m", "Toy")
    return wt


def test_the_gate_takes_a_roadmap_on_main_as_a_supplier_whatever_the_order_says(tmp_path):
    wt = content_clone(tmp_path)
    merged = gates.merged_roadmaps(wt, "TauCetiRoadmap", "Completed", "main")
    assert merged == {"Later", "Family", "Deep", "Old"}
    assert gates.merged_roadmaps(tmp_path, "TauCetiRoadmap", "Completed") == set()        # not a checkout
    sib = {"Later": "# Roadmap: later\n"}
    stale = opts(order=["Toy", "Later"], sibling_readmes=sib)
    assert gates.run_gate(wt, "Toy", stale).details["depcheck"][0].startswith("UPWARD: Toy (#1) -> Later (#2)")
    assert gates.run_gate(wt, "Toy", opts(order=["Toy", "Later"], sibling_readmes=sib, merged=merged)).counts["depcheck"] == 0
    cfg = example_config()
    assert GateOptions.from_config(cfg, order=["Toy"], merged=merged).merged == merged
    assert GateOptions.from_config(cfg).merged == set()


# --- a stacked pull request is gated against its own base ---------------------------------------------

def stacked_clone(tmp_path):
    """A content repository whose branch roadmap/parent adds the roadmap Parent and roadmap/child, on top
    of it, adds Child; a clone of the child branch that has not fetched roadmap/parent."""
    import os
    import subprocess
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@x"}

    def git(cwd, *args):
        return subprocess.run(["git", "-C", str(cwd), *args], check=True, capture_output=True, text=True, env=env).stdout

    def roadmap(root, name):
        folder = root / "TauCetiRoadmap" / name
        folder.mkdir(parents=True)
        (folder / "README.md").write_text(CLEAN_README)
        (folder / "Suggested.lean").write_text(CLEAN_LEAN)
        (folder / "metadata.toml").write_text('topic = "math.GR"\n')
    origin, seed, wt = tmp_path / "origin.git", tmp_path / "seed", tmp_path / "wt"
    subprocess.run(["git", "init", "-q", "--bare", "--initial-branch=main", str(origin)], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", str(seed)], check=True)
    roadmap(seed, "Other")
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "main")
    roadmap(seed, "Parent")
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "Parent")
    git(seed, "push", "-q", str(origin), "HEAD~1:refs/heads/main", "HEAD:refs/heads/roadmap/parent")
    roadmap(seed, "Child")
    git(seed, "add", "-A")
    git(seed, "commit", "-q", "-m", "Child")
    git(seed, "push", "-q", str(origin), "HEAD:refs/heads/roadmap/child")
    subprocess.run(["git", "clone", "-q", "-b", "roadmap/child", str(origin), str(wt)], check=True, capture_output=True)
    git(wt, "update-ref", "-d", "refs/remotes/origin/roadmap/parent")
    return wt


def test_a_stacked_pull_request_changes_only_its_own_folder_against_its_base(tmp_path, monkeypatch):
    from tauceti_roadmap_worker.lanes import Context
    from tauceti_roadmap_worker.lanes import base as lane_base
    from tauceti_roadmap_worker.lanes import gate as lane_gate
    from tauceti_roadmap_worker.lanes.base import Workspace

    from .fakes import FakeBoard
    monkeypatch.setenv("TAUCETI_PROJECT_STATE", str(tmp_path / "state"))
    wt = stacked_clone(tmp_path)
    against_main = gates.run_gate(wt, "Child", opts(), base="origin/main")
    assert against_main.counts["outside-folder"] == 3 and all(
        "TauCetiRoadmap/Parent/" in str(h) for h in against_main.details["outside-folder"])
    cfg = example_config()
    cfg.gates.build = cfg.gates.elaborate = ""
    ctx = Context(cfg=cfg, gh=None, board=FakeBoard(), claims=None, worker_id="w1", operator="alice", agent="codex",
                  model="m")
    ws = Workspace(job_dir=tmp_path / "job", scratch=tmp_path / "job" / "s", board=tmp_path / "board", content=wt,
                   workdir=wt, report=tmp_path / "r.md", branch="b", extra={"base_ref": "roadmap/parent"})
    assert lane_base.pr_base(ctx, ws) == "origin/roadmap/parent"
    problems, result = lane_gate.gate_problems(ctx, ws, "Child", "Child", opts())    # fetches the base first
    assert result.counts["outside-folder"] == 0 and not any(p.startswith("outside-folder") for p in problems)
    assert lane_base.pr_base(ctx, Workspace(**{**ws.__dict__, "extra": {}})) == "origin/main"


def test_a_nested_roadmaps_link_to_its_parent_readme_is_read_as_a_link_to_the_parent():
    # A roadmap below another linked `../README.md#m01-assets`; a revision of the parent renamed that heading, and
    # neither the removals check nor the gate's kept anchors saw the link, because it names no folder.
    child = ("See [M0.1](../README.md#m01-assets) and [the scope](./../README.md#scope).\n"
             "[ref]: ../README.md#by-reference\n"
             "[sib](../Sibling/README.md#s1) [self](README.md#x) [up](../../README.md#top)\n")
    folders = {"TauCetiRoadmap/Alpha", "TauCetiRoadmap/Alpha/Child", "TauCetiRoadmap/Alpha/Sibling"}
    named = overlaps.named_links(child, "TauCetiRoadmap/Alpha/Child", folders)
    assert "](../../Alpha/README.md#m01-assets)" in named and "](../../Alpha/README.md#scope)" in named
    assert "[ref]: ../../Alpha/README.md#by-reference" in named
    assert "(../Sibling/README.md#s1)" in named and "(README.md#x)" in named and "(../../README.md#top)" in named
    want = {"m01-assets", "scope", "by-reference"}
    assert gates.linked_anchors("Alpha", [("main", "Child", named)]) == want
    assert gates.linked_anchors("Alpha", [("main", "Child", child)]) == set()           # what was read before
    assert {c.id for c in overlaps.citations(named, {"Alpha"}, citer="Child") if c.kind == "anchor"} == want
    # a top-level roadmap's `../README.md` is the index of the roadmap directory, not a roadmap: left as it is
    assert overlaps.named_links(child, "TauCetiRoadmap/Alpha", folders) == child


# --- the gate reads no file of the tree through a symbolic link ----------------------------------------

SECRET = "Marker q7x3: compare PR #4242 of round 3.\n"         # text a scanner would quote, were it read
REFUSED = " (the worker reads only regular files of the tree, of at most 16 MiB, never through a symbolic link)"


def linked_tree(tmp_path):
    """A checkout holding the roadmaps Toy and Other (README.md, Suggested.lean, metadata.toml), and a
    folder outside it whose files carry `SECRET`."""
    root, outside = tmp_path / "wt", tmp_path / "outside"
    for name in ("Toy", "Other"):
        folder = root / "TauCetiRoadmap" / name
        folder.mkdir(parents=True)
        (folder / "README.md").write_text(CLEAN_README)
        (folder / "Suggested.lean").write_text(CLEAN_LEAN)
        (folder / "metadata.toml").write_text('topic = "math.GR"\n')
    outside.mkdir()
    (outside / "README.md").write_text(CLEAN_README + SECRET)
    (outside / "Suggested.lean").write_text(CLEAN_LEAN + "-- " + SECRET)
    return root, outside


def nothing_quoted(result) -> bool:
    text = json.dumps(result.to_dict())
    return "q7x3" not in text and "4242" not in text


def replace_with_link(path: Path, target: Path) -> None:
    path.unlink()
    path.symlink_to(target)


@pytest.mark.parametrize("place", ["file", "parent", "inside", "directory", "fifo"])
def test_the_gate_reads_no_roadmap_file_through_a_link_and_only_a_regular_file(tmp_path, place):
    """README.md and Suggested.lean are read only as regular files that no link leads to (a link at the
    file, at a folder above it inside the tree, or to a file inside the tree): otherwise the roadmap's file
    is missing, in fixed words that quote nothing of what the link points at, and nothing else runs."""
    import os
    root, outside = linked_tree(tmp_path)
    toy = root / "TauCetiRoadmap" / "Toy"
    if place == "file":
        replace_with_link(toy / "README.md", outside / "README.md")
        want = ["'TauCetiRoadmap/Toy/README.md' is a symbolic link: not read"]
    elif place == "parent":
        shutil.rmtree(toy)
        toy.symlink_to(outside, target_is_directory=True)
        want = [f"'TauCetiRoadmap/Toy/{f}' is not read: 'TauCetiRoadmap/Toy' is a symbolic link"
                for f in ("README.md", "Suggested.lean")]
    elif place == "inside":
        replace_with_link(toy / "Suggested.lean", Path("..", "Other", "Suggested.lean"))
        want = ["'TauCetiRoadmap/Toy/Suggested.lean' is a symbolic link: not read"]
    elif place == "directory":
        (toy / "README.md").unlink()
        (toy / "README.md").mkdir()
        want = ["'TauCetiRoadmap/Toy/README.md' is not a regular file: not read"]
    else:
        (toy / "Suggested.lean").unlink()
        os.mkfifo(toy / "Suggested.lean")                 # never opened: a reader would wait for a writer
        want = ["'TauCetiRoadmap/Toy/Suggested.lean' is not a regular file: not read"]
    from .test_tree_reads import fails_after
    with fails_after(20):                                 # (a FIFO opened for reading would block, not fail)
        r = gates.run_gate(root, "Toy", opts())
    assert r.counts == {"missing-files": len(want)}
    assert r.details["missing-files"] == [w + REFUSED for w in want]
    assert nothing_quoted(r)
    plain = gates.run_gate(linked_tree(tmp_path / "plain")[0], "Toy", opts())          # the same tree, no link:
    # (the two checks of the checkout around the tree depend on where the test's folder lies: in no
    # repository the comparison with the base fails, inside one with an uncommitted change it is dirty)
    assert [k for k, v in plain.counts.items() if v and k not in ("git", "dirty")] == []


def test_the_gate_reads_the_topic_file_and_the_folders_other_files_through_no_link(tmp_path):
    """The topic file and every file the source-material check reads: a link among them is a problem
    of its own, never read (the manifest check would quote a source's id)."""
    root, outside = linked_tree(tmp_path)
    toy = root / "TauCetiRoadmap" / "Toy"
    (outside / "metadata.toml").write_text('topic = "math.GR"\ncore = false\n')
    (outside / "sources.toml").write_text('[[source]]\nid = "q7x3"\ntext = "PR #4242"\n')
    replace_with_link(toy / "metadata.toml", outside / "metadata.toml")
    (toy / "sources.toml").symlink_to(outside / "sources.toml")
    (toy / "Notes").symlink_to(outside, target_is_directory=True)
    files = ["README.md", "Suggested.lean", "metadata.toml", "sources.toml"]
    r = gates.run_gate(root, "Toy", opts(roadmap_files=files))
    assert r.details["metadata"] == ["'TauCetiRoadmap/Toy/metadata.toml' is a symbolic link: not read" + REFUSED]
    assert r.details["source-material"] == [f"'TauCetiRoadmap/Toy/{f}' is a symbolic link: not read" + REFUSED
                                            for f in ("Notes", "metadata.toml", "sources.toml")]
    assert nothing_quoted(r)
    # the topic file of the directory above a nested roadmap, reached through a link above it
    family = root / "TauCetiRoadmap" / "Family"
    (family / "Toy").mkdir(parents=True)
    (family / "README.md").write_text(CLEAN_README)
    real = tmp_path / "elsewhere"
    real.mkdir()
    (real / "metadata.toml").write_text('topic = "math.GR"\ncore = false\n')
    (family / "Topic").symlink_to(real, target_is_directory=True)
    assert gates.core_problems(root, family / "Topic", "TauCetiRoadmap/Family") == [
        "'TauCetiRoadmap/Family/Topic/metadata.toml' is not read: 'TauCetiRoadmap/Family/Topic' is a symbolic link"
        + REFUSED]


def test_the_consumer_search_and_a_supplier_addition_read_no_link(tmp_path):
    """A Lean file reached through a link is no consumer of the roadmap; a supplier folder whose README
    is a link is no supplier addition, each of its paths a hit with why, and nothing of it is read."""
    root, outside = linked_tree(tmp_path)
    other = root / "TauCetiRoadmap" / "Other"
    (outside / "Uses.lean").write_text("import TauCetiRoadmap.Toy.Suggested\n")
    (other / "Uses.lean").symlink_to(outside / "Uses.lean")
    (other / "Real.lean").write_text("import TauCetiRoadmap.Toy.Suggested\n")
    (other / "Dir.lean").mkdir()
    assert gates.consumer_modules(root, "TauCetiRoadmap", "Toy") == ["TauCetiRoadmap.Other.Real"]
    replace_with_link(other / "README.md", outside / "README.md")
    hits, found = gates.supplier_additions(root, "HEAD", ["TauCetiRoadmap/Other/README.md"], "TauCetiRoadmap", "Toy")
    assert found == [] and hits == ["TauCetiRoadmap/Other/README.md: not a supplier addition "
                                    "('TauCetiRoadmap/Other/README.md' is a symbolic link: not read" + REFUSED + ")"]
    assert "q7x3" not in json.dumps(hits)


def test_a_changed_file_outside_the_folder_is_not_read_through_a_link(tmp_path):
    """The source-material check of the files a change touches outside the folder: a link among them is
    named, never read (the check would give the size of what it points at)."""
    import os
    import subprocess
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@x", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@x"}

    def git(*args):
        subprocess.run(["git", "-C", str(root), *args], check=True, capture_output=True, env=env)
    root, outside = linked_tree(tmp_path)
    git("init", "-q", "-b", "main")
    git("add", "-A")
    git("commit", "-q", "-m", "main")
    git("checkout", "-q", "-b", "change")
    (outside / "notes.txt").write_text("=== page 1 ===\n" + "x" * 40000)
    (root / "Shared").mkdir()
    (root / "Shared" / "notes.txt").symlink_to(outside / "notes.txt")
    git("add", "-A")
    git("commit", "-q", "-m", "change")
    r = gates.run_gate(root, "Toy", opts(), base="main")
    assert r.details["source-material"] == ["'Shared/notes.txt' is a symbolic link: not read" + REFUSED]
    assert r.details["outside-folder"] == ["Shared/notes.txt"]
