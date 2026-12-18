"""Citations of other roadmaps in the statements of dependency of a README (`*Needs:*` lines, `### Dependencies`
subsections) in a form the content repository's reader drops (`depgraph.sign_problems`): a list after a singular
or bare opener, whose ids with no sign of their own the reader drops whenever the citing README has a section of
that number. The lanes refuse a new README for them in full and a changed one for what the change answers for;
`tauceti-roadmap signs` prints them. A private shorthand for another roadmap (`base 4.7`, `1.2 there`) is a note,
never a refusal (`depgraph.sign_notes`). Every roadmap name here is invented."""

import re
import subprocess
from types import SimpleNamespace

import pytest

from tauceti_roadmap_worker import cli, depgraph, gates
from tauceti_roadmap_worker.board import new_job
from tauceti_roadmap_worker.lanes import base, fix, package, port
from tauceti_roadmap_worker.lanes import gate as gate_lane
from tauceti_roadmap_worker.paths import HERE

from .fakes import example_config

OWN = "CogTrains"
NAMES = {OWN, "SpectralWidgets", "LatticeGadgets", "LatticeGadgetsPartII"}
EXAMPLE = str(HERE / "tauceti-roadmap.toml.example")


def readme(*needs: str, deps: str = "", prose: str = "") -> str:
    """A README of CogTrains whose own sections include 3.3 and 3.4, with one target per `*Needs:*` line."""
    targets = "\n\n".join(f"### 3.{5 + k} Target\n\nProve it. *Needs:* {line}" for k, line in enumerate(needs))
    return ("# Roadmap: cog trains\n\n**Summary.** Cog trains, after SpectralWidgets §2.1, 2.2.\n\n"
            "## Layer 3: Trains\n\n### 3.3 Gears\n\nDefine a gear." + (f" {prose}" if prose else "")
            + "\n\n### 3.4 Trains\n\nDefine a train.\n\n" + targets
            + "\n\n### Dependencies\n\n" + (deps or "This layer rests on Layer 2.") + "\n")


def problems(text: str, before: str | None = None) -> list[str]:
    return depgraph.sign_problems(text, OWN, NAMES, before)


def notes(text: str) -> list[str]:
    return depgraph.sign_notes(text, OWN, NAMES)


def at(text: str, needle: str) -> int:
    """The line of `text` that holds `needle`."""
    return text[:text.index(needle)].count("\n") + 1


def lists(found: list[str]) -> list[tuple[str, str]]:
    """(the quoted citation, its corrected form) of each problem."""
    return [(re.findall(r'"([^"]*)"', p)[0], re.findall(r'"([^"]*)"', p)[-1]) for p in found]


def corrected(text: str) -> str:
    """`text` with every reported citation replaced by its corrected form."""
    for f in sorted(depgraph._list_findings(text, OWN, NAMES), key=lambda f: -f["start"]):
        text = text[:f["start"]] + f["form"] + text[f["end"]:]
    return text


# --- the forms -----------------------------------------------------------------------------------------------

def test_a_plural_opener_and_a_signed_id_are_read_in_full():
    text = readme("SpectralWidgets §§1.3, 7.1 and 8.1.", "SpectralWidgets §§2.1–2.4.", "LatticeGadgets Layers 2, 3.",
                  "LatticeGadgets §3.3.", "SpectralWidgets Layer 2 and LatticeGadgets §1.2, §1.4.",
                  "LatticeGadgetsPartII §§4.1 and 4.2, and [SpectralWidgets](../SpectralWidgets/README.md) §2.6.")
    assert problems(text) == []


def test_a_range_is_covered_by_the_sign_of_its_start():
    # every id carries a sign of its own, and the end of a range is read with its start: read in full
    needs = "7.1, 7.2, 6.1; SpectralWidgets §1.3, §2.2, §§4.1–4.3, §5.1, §7.1, §7.2."
    deps = "This layer rests on Layer 2 and SpectralWidgets §1.3, §2.2, §§4.1–4.3, §5.1, §7.1 and §7.2."
    assert problems(readme(needs, deps=deps)) == []
    # one sign before a range, the range's end being a section of this roadmap too
    assert problems(readme("SpectralWidgets §3.3–3.4.", "LatticeGadgets 2.1–2.4.",
                           deps="LatticeGadgets §3.1–3.4.")) == []
    # the reader never drops a layer read after `Layer`
    assert problems(readme("`SpectralWidgets` Layer 2, 3.", "LatticeGadgets Layer 3 and 4.")) == []


def test_own_ids_library_names_and_unknown_names_are_never_read():
    text = readme("3.3, 3.4 and Layer 2; Mathlib `Finset.sum_comm` 1.2, 1.3.",
                  "`TauCeti.Cogs.mesh_card` 2.1, 2.2, then SpectralWidgets §2.1.",
                  "GearboxTheory §2.1, 2.2 (no roadmap of that name).")
    assert problems(text) == []
    # a citation of the README's own roadmap is no citation of another
    assert problems(readme("CogTrains §3.3, 3.4.")) == []


def test_a_list_after_a_singular_or_bare_opener_is_caught():
    text = readme("SpectralWidgets 1.3, 7.1, 7.2.", "SpectralWidgets §2.5, and 3.4.",
                  "LatticeGadgets Layer 1 and §§3.1, 3.3.", "`LatticeGadgetsPartII` §2.1, 2.2–2.4.")
    found = problems(text)
    assert found[0] == (
        f'line {at(text, "SpectralWidgets 1.3")}: "SpectralWidgets 1.3, 7.1, 7.2": a list after a bare opener '
        "(no sign); the reader is not sure that an id after the first with no sign of its own (7.1 and 7.2) is "
        "SpectralWidgets's, and drops it whenever this roadmap has a section of that number. "
        'Write "SpectralWidgets §§1.3, 7.1, 7.2"')
    assert lists(found) == [("SpectralWidgets 1.3, 7.1, 7.2", "SpectralWidgets §§1.3, 7.1, 7.2"),
                            ("SpectralWidgets §2.5, and 3.4", "SpectralWidgets §§2.5, and 3.4"),
                            ("LatticeGadgets Layer 1 and §§3.1, 3.3",
                             "LatticeGadgets Layer 1 and LatticeGadgets §§3.1, 3.3"),
                            ("`LatticeGadgetsPartII` §2.1, 2.2–2.4", "`LatticeGadgetsPartII` §§2.1, 2.2–2.4")]
    assert "(2.2)" in found[3]                       # the range's end is no loose id
    # reported whether or not this README has the id, and the message says when it has
    assert "is also a section" not in found[0]
    assert found[1].endswith("; 3.4 is also a section of this roadmap: the reader drops it. Write \"SpectralWidgets "
                             "§§2.5, and 3.4\" (or, if 3.4 is meant as this roadmap's own, list it before any other "
                             "roadmap's name on the line)")
    assert "; 3.3 is also a section of this roadmap: the reader drops it." in found[2]


def test_lists_are_read_as_the_reader_reads_them():
    # an aside may run over a line break; an id with letters goes on with a list after a sign; a bare id may
    # end in a letter; ids of one prefix go on with each other; a later `§§` does not change how the list opened
    text = readme("SpectralWidgets 1.2 (the bound for cogs,\n  and its sharp form), 1.3.",
                  "SpectralWidgets §4.13 (cones), §§3.6 and SW.2.", "LatticeGadgets 1B and 6A.",
                  "LatticeGadgets C1.5, C3 and C4.1–C4.2.", "LatticeGadgetsPartII §2.1, §§3.1, 3.2.")
    assert [(quote.split()[0], loose) for quote, loose in
            [(re.findall(r'"([^"]*)"', p)[0], re.search(r"own \(([^)]*)\)", p).group(1)) for p in problems(text)]] == [
        ("SpectralWidgets", "1.3"), ("SpectralWidgets", "SW.2"), ("LatticeGadgets", "6A"),
        ("LatticeGadgets", "C3 and C4.1"), ("LatticeGadgetsPartII", "3.2")]
    # a roadmap named in words, or in code font with the package's prefix, is that roadmap
    named = readme("Spectral widgets §2.5, 3.4.", "`TauCetiRoadmap.LatticeGadgets` §1.1, 1.2.")
    assert lists(problems(named)) == [("Spectral widgets §2.5, 3.4", "Spectral widgets §§2.5, 3.4"),
                                      ("`TauCetiRoadmap.LatticeGadgets` §1.1, 1.2",
                                       "`TauCetiRoadmap.LatticeGadgets` §§1.1, 1.2")]
    # an id said to be this roadmap's own, a year or a count, and a lower-case word are no ids of the list
    assert problems(readme("SpectralWidgets §2.1 and 3.4 of this roadmap.", "SpectralWidgets 2.1, 2024.",
                           "LatticeGadgets 1.2 and 3 more.")) == []


def test_a_hyphenated_id_is_one_when_the_cited_roadmap_defines_it():
    text = readme("SpectralWidgets C−1.1–C−1.3 and C1.9.")
    assert problems(text) == []                       # without the cited README, `C` is no id: nothing read
    found = depgraph.sign_problems(text, OWN, NAMES, defines=lambda name, ident: ident in ("C-1.1", "C-1.3"))
    assert lists(found) == [("SpectralWidgets C−1.1–C−1.3 and C1.9", "SpectralWidgets §§C−1.1–C−1.3 and C1.9")]
    assert depgraph.sign_problems(text, OWN, NAMES, defines=lambda name, ident: False) == []
    # ids with a plain hyphen, answered as the reader answers from the cited README: the letters before the
    # hyphen are no id of it, so `OI-B29–OI-B41` is a range of two ids and the list goes on
    cited = "# Roadmap: widgets\n\n### OI-B29 One\n\nText.\n\n### OI-B41 Two\n\nText.\n\n### OI-B83 Three\n"
    plain = readme("SpectralWidgets OI-B29–OI-B41 and OI-B83.")
    found = depgraph.sign_problems(plain, OWN, NAMES, defines=lambda name, ident: depgraph.citereader.defines_section(
        cited, ident))
    assert lists(found) == [("SpectralWidgets OI-B29–OI-B41 and OI-B83", "SpectralWidgets §§OI-B29–OI-B41 and OI-B83")]
    assert not depgraph.citereader.defines_section(cited, "OI") and depgraph.citereader.defines_section(cited, "OI-B41")


def test_the_statements_are_those_the_reader_takes():
    # a `*Prerequisites:*` label; a needs paragraph runs past its first sentence, and stops at the next label
    text = readme("1.1. Its bound also uses SpectralWidgets §2.5, 3.4.",
                  "1.1. *Lean:* `LatticeGadgets` 1.2, 1.3 name the file.",
                  prose="*Prerequisites:* LatticeGadgets §2.1, 2.2.")
    assert lists(problems(text)) == [("LatticeGadgets §2.1, 2.2", "LatticeGadgets §§2.1, 2.2"),
                                     ("SpectralWidgets §2.5, 3.4", "SpectralWidgets §§2.5, 3.4")]
    # a heading that says more than `Dependencies` heads no statement
    other = readme("LatticeGadgets §1.1.", deps="It rests on SpectralWidgets §2.1, 2.2.")
    assert len(problems(other)) == 1
    assert problems(other.replace("### Dependencies", "### Dependencies and order")) == []


def test_an_aside_between_ids_hides_no_list():
    text = readme("SpectralWidgets §1.2 (`cog_mesh`) and 1.3 (`cog_train`), with Mathlib `Finset.card`.")
    assert lists(problems(text)) == [("SpectralWidgets §1.2 (`cog_mesh`) and 1.3",
                                      "SpectralWidgets §§1.2 (`cog_mesh`) and 1.3")]
    # an aside that holds ids is no list of the roadmap's: the list ends before it
    assert problems(readme("SpectralWidgets §1.2 (for n = 2, 3) and Mathlib `Finset.card`.")) == []


def test_a_corrected_form_keeps_what_the_citation_holds():
    # brackets, the words before the first id, the asides after each run and the name as written stay; a run
    # after the first opens with the roadmap's name
    cases = [("SpectralWidgets (§1.9, 2.49) and more.", "SpectralWidgets (§§1.9, 2.49) and more."),
             ("SpectralWidgets (its Conventions and §2.1, 2.2).", "SpectralWidgets (its Conventions and §§2.1, 2.2)."),
             ("SpectralWidgets §1.2 (see x), 1.3 (the bound) and Layer 4 (all of it) and §5.1, 5.2.",
              ("SpectralWidgets §§1.2 (see x), 1.3 (the bound) and SpectralWidgets Layer 4 (all of it) and "
               "SpectralWidgets §§5.1, 5.2.")),
             ("**SpectralWidgets** §1.1, 1.2.", "**SpectralWidgets** §§1.1, 1.2."),
             ("`TauCetiRoadmap.SpectralWidgets` §1.1, 1.2.", "`TauCetiRoadmap.SpectralWidgets` §§1.1, 1.2.")]
    for written, wanted in cases:
        assert corrected(readme(written)) == readme(wanted), written
        assert problems(readme(wanted)) == []
    # a name written in words, its first word one letter long
    words = depgraph._list_findings(readme("L gadgets of cogs §2.1, 3.4."), OWN, NAMES | {"LGadgetsOfCogs"})
    assert [f["form"] for f in words] == ["L gadgets of cogs §§2.1, 3.4"]


def test_a_dependencies_paragraph_is_read():
    deps = ("This layer rests on SpectralWidgets §2.1, 2.2 and on LatticeGadgets Layer 2.\n"
            "LatticeGadgets supplies base 4.9. Its 3.3 rests on 1.2 there.\n\n"
            "- LatticeGadgetsPartII §§1.1 and 1.2: the bound.")
    text = readme("SpectralWidgets §§3.1, 3.2.", deps=deps)
    assert lists(problems(text)) == [("SpectralWidgets §2.1, 2.2", "SpectralWidgets §§2.1, 2.2")]
    assert problems(text)[0].startswith(f"line {at(text, 'This layer rests')}: ")
    assert [n.split('"')[1] for n in notes(text)] == ["base 4.9"]
    # a Dependencies subsection runs to the next heading of its level, a deeper heading inside it included
    nested = readme("LatticeGadgets §1.1.", deps="#### Cogs\n\nIt rests on SpectralWidgets §2.1, 2.2.")
    assert len(problems(nested)) == 1
    # a heading of consumers is no Dependencies section
    consumers = text.replace("### Dependencies", "### Dependencies of the downstream consumers")
    assert problems(consumers) == [] and notes(consumers) == []


def test_fenced_blocks_are_skipped():
    fence = "```text\n*Needs:* SpectralWidgets §2.5, 3.4 and LatticeGadgets base 4.7\n```"
    assert problems(readme("SpectralWidgets §§2.1, 2.2.", deps=fence)) == []
    assert problems(readme("SpectralWidgets §§2.1, 2.2.") + "\n" + fence + "\n") == []
    assert notes(readme("SpectralWidgets §§2.1, 2.2.", deps=fence)) == []


# --- shorthands: notes, never problems -----------------------------------------------------------------------

def test_a_shorthand_is_a_note_never_a_problem():
    text = readme("LatticeGadgets §1.1 and base 4.7.", "SpectralWidgets §2.1; 1.2 there.",
                  prose="We call LatticeGadgets the base: base 4.7 and 1.2 there are its sections.")
    assert problems(text) == [] and depgraph.sign_refusal(problems(text)) == []
    assert notes(text) == [
        (f'line {at(text, "base 4.7.")}: "base 4.7": a shorthand the reader reads as this roadmap\'s own id (4.7): '
         "name the roadmap in full if this is another roadmap's section"),
        (f'line {at(text, "1.2 there.")}: "1.2 there": a shorthand the reader reads as this roadmap\'s own id '
         "(1.2): name the roadmap in full if this is another roadmap's section")]
    # a note guesses no roadmap
    assert not any(name in n for n in notes(text) for name in ("LatticeGadgets", "SpectralWidgets", "presumably"))
    # no other roadmap in the sentence, a source's locator, own ids that open with `Base`: no note
    assert notes(readme("3.3 and base 4.7.", "SpectralWidgets §2.1 and [KL07] Lemma 1.2 there.")) == []
    assert notes(readme("LatticeGadgets §1.1 and base 4.7.").replace("### 3.3 Gears", "### Base 4.7 Gears")) == []
    # in a Part II, `base` is the roadmap it extends, named or not in the sentence; a list after it is read whole
    part = depgraph.sign_notes(readme("1.2; base 4.7, 5.2 and Layer 3."), "CogTrainsPartII",
                               NAMES | {"CogTrainsPartII"})
    assert [n.split('"')[1] for n in part] == ["base 4.7, 5.2 and Layer 3"]
    # `there` after a list the reader reads is that citation's
    assert notes(readme("SpectralWidgets §§2.1 and 2.4 there.")) == []


@pytest.mark.parametrize("line", [
    "*Needs:* SpectralWidgets §1.2; in 2.3 there is a second use.",
    "### Dependencies\n\nLayer 1 uses SpectralWidgets §2.1, while in Layer 2 there is no outside input.",
    "### Dependencies\n\n2.1 uses SpectralWidgets §3.1; for 2.2 there is no outside input.",
    "*Needs:* SpectralWidgets §2.1 (for a K3 there is a lattice).",
    "*Needs:* SpectralWidgets §2.1 (the family over the base X0(N)).",
    "*Needs:* 2.1 and the base 2.2 of this roadmap; SpectralWidgets §3.",
])
def test_ordinary_prose_is_neither_a_problem_nor_a_note(line):
    text = "# Roadmap: cog trains\n\n## Layer 2: Cogs\n\n### 2.1 Cogs\n\nText. " + line + "\n"
    assert problems(text) == [] and depgraph.sign_refusal(problems(text)) == [] and notes(text) == []


# --- a changed README ----------------------------------------------------------------------------------------

NEEDS = "*Needs:* SpectralWidgets §2.5, and 3.4."
LAYERS = ("# Roadmap: cogs\n\n## Layer 1: A\n\n### 1.1 A\n\nText. *Needs:* SpectralWidgets §2.5, and 3.4.\n\n"
          "### 1.2 B\n\nText. *Needs:* 1.1.\n\n## Layer 2: C\n\n### 2.1 C\n\nText. *Needs:* 1.2.\n")


def changed(text: str, before: str) -> list[str]:
    return [p.split('"')[1] for p in depgraph.sign_problems(text, "Gears", NAMES, before)]


def test_a_changed_readme_answers_only_for_what_its_change_did():
    assert changed(LAYERS, LAYERS) == []                                  # the backlog blocks nothing
    assert changed(LAYERS, "") == ["SpectralWidgets §2.5, and 3.4"]       # nothing before: a new README
    # the sentences around an untouched needs line reworded, the blank line above it removed
    old = "\n".join(["### 1.1 Gears", "", "Define a gear with teeth.", "", NEEDS, "It has a pitch.", "",
                     "The pitch is positive.", "", "### 1.2 Trains", "", "Text."])
    new = "\n".join(["### 1.1 Gears", "", "Define a gear with n teeth.", NEEDS, "It has a pitch p.", "",
                     "The pitch p is positive.", "", "### 1.2 Trains", "", "Text."])
    assert changed(new, old) == []
    # a section moved whole past others; an unrelated edit; a blank line removed elsewhere
    sections = [f"### 1.{k} T{k}\n\nText {k} with words.\n\n*Needs:* 1.{k - 1}.\n" for k in range(2, 9)]
    gears = ["### 1.1 Gears", "", "Define a gear.", "", NEEDS, ""]
    moved_from = "\n".join(["# R", "", "## Layer 1", "", *gears, *sections])
    moved_to = "\n".join(["# R", "", "## Layer 1", "", *sections, *gears])
    assert changed(moved_to, moved_from) == []
    assert changed(moved_from.replace("Text 5 with words.", "Text 5 with more words."), moved_from) == []
    assert changed(LAYERS.replace("\n\n### 1.2 B", "\n### 1.2 B"), LAYERS) == []
    # an untouched line between two edited ones, with like lines around it
    old = "\n".join(["", "- one", "- two", NEEDS, "", "**Next**. text", "", "end"])
    new = "\n".join(["x", "- one!", "- two!", NEEDS, "y", "**Next**. text!", "", "end!"])
    assert changed(new, old) == []


def test_a_change_answers_for_what_it_makes_the_reader_drop_or_writes_anew():
    # a section the change adds makes the reader drop an id of an untouched line
    added = LAYERS + "\n## Layer 3: D\n\n### 3.4 D\n\nText. *Needs:* 2.1.\n"
    assert changed(added, LAYERS) == ["SpectralWidgets §2.5, and 3.4"]
    # a new citation; the same sentence written once more (both are reported: which one is new is not known)
    assert changed(LAYERS.replace("*Needs:* 1.2.", "*Needs:* LatticeGadgets 1.3, 7.1."), LAYERS) == \
        ["LatticeGadgets 1.3, 7.1"]
    twice = LAYERS.replace("### 1.2 B\n\nText. *Needs:* 1.1.",
                           "### 1.2 B\n\nText. *Needs:* SpectralWidgets §2.5, and 3.4.")
    assert changed(twice, LAYERS) == ["SpectralWidgets §2.5, and 3.4"] * 2
    # an old citation edited in place
    assert changed(LAYERS.replace("§2.5, and 3.4", "§2.5, and 3.6"), LAYERS) == ["SpectralWidgets §2.5, and 3.6"]


def test_the_refusal_states_the_rule_and_each_line_with_its_corrected_form():
    text = readme("SpectralWidgets §2.5, and 3.4.", "LatticeGadgets 1.1, 1.2.")
    refusal = depgraph.sign_refusal(problems(text))
    assert refusal[0].startswith("README.md: 2 citations of other roadmaps on its supplier lines are written in a form "
                                 "the content repository's reader drops or will drop. The rule: on a `*Needs:*` line "
                                 "and in a Dependencies paragraph, a section of another roadmap is written with that "
                                 "roadmap's full name and a sign")
    assert "an id of this roadmap's own is written without a roadmap's name" in refusal[0]
    assert refusal[0].endswith("Each is listed with the form to write")
    assert refusal[1].startswith(f'README.md line {at(text, "§2.5")}: "SpectralWidgets §2.5, and 3.4": ')
    assert refusal[1].endswith('Write "SpectralWidgets §§2.5, and 3.4" (or, if 3.4 is meant as this roadmap\'s own, '
                               "list it before any other roadmap's name on the line)")
    assert refusal[2].endswith('Write "LatticeGadgets §§1.1, 1.2"')
    assert depgraph.sign_refusal(problems(readme("LatticeGadgets §1.1."))) == []


# --- where it runs -------------------------------------------------------------------------------------------

def git(cwd, *args) -> str:
    return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.org", *args], cwd=cwd, check=True,
                          capture_output=True, text=True).stdout


@pytest.fixture
def lane(tmp_path, monkeypatch):
    """A context and a workspace whose board's merge order names the invented roadmaps."""
    monkeypatch.setenv("TAUCETI_PROJECT_STATE", str(tmp_path / "state"))
    cfg = example_config()
    ctx = SimpleNamespace(cfg=cfg, state=tmp_path / "state", dry_run=False, gh=None,
                          cli=lambda *args: "tauceti-roadmap " + " ".join(args))
    ws = base.Workspace(job_dir=tmp_path / "job", scratch=tmp_path / "scratch", board=tmp_path / "board",
                        content=tmp_path / "content", workdir=tmp_path / "work", report=tmp_path / "report.md",
                        branch="b")
    order = base.order_path(cfg, ws.board, ws.content)
    order.parent.mkdir(parents=True, exist_ok=True)
    order.write_text("SpectralWidgets\nLatticeGadgets\nCogTrains\n", encoding="utf-8")
    ws.extra["open_index"] = {"main_roadmaps": ["LatticeGadgetsPartII"], "prs": []}
    return ctx, ws


def worktree(ws, folder: str, text: str) -> str:
    """A git worktree at `ws.workdir` whose head holds `text` as the README of `folder`; returns the head."""
    path = ws.workdir / "TauCetiRoadmap" / folder
    path.mkdir(parents=True, exist_ok=True)
    git(ws.workdir, "init", "-q")
    (path / "README.md").write_text(text, encoding="utf-8")
    git(ws.workdir, "add", "-A")
    git(ws.workdir, "commit", "-q", "-m", "head")
    return git(ws.workdir, "rev-parse", "HEAD").strip()


def agent(ws, folder: str, text: str) -> None:
    """What the agent commits: `text` as the README of `folder`."""
    path = ws.workdir / "TauCetiRoadmap" / folder
    path.mkdir(parents=True, exist_ok=True)
    (path / "README.md").write_text(text, encoding="utf-8")
    git(ws.workdir, "add", "-A")
    git(ws.workdir, "commit", "-q", "-m", "the agent's repair")


OLD = readme("SpectralWidgets §2.5, and 3.4.")
NEW = readme("SpectralWidgets §2.5, and 3.4.", "LatticeGadgets 1.3, 7.1.")


def test_the_roadmaps_a_lane_reads_are_the_order_main_and_the_open_pull_requests(lane):
    ctx, ws = lane
    ws.extra["prs"] = [{"name": "Family/GearTrains"}]
    assert base.known_roadmaps(ctx, ws) == NAMES | {"GearTrains"}


def test_the_definitions_a_lane_reads_are_the_cited_readmes(lane):
    ctx, ws = lane
    widgets = ws.content / "TauCetiRoadmap" / "SpectralWidgets"
    widgets.mkdir(parents=True)
    (widgets / "README.md").write_text("# Roadmap: widgets\n\n### OI-B29 One\n\n### OI-B41 Two\n\n### OI-B83 Three\n",
                                       encoding="utf-8")
    defines = base.roadmap_definitions(ctx, ws)
    assert defines("SpectralWidgets", "OI-B29") and not defines("SpectralWidgets", "OI")
    assert not defines("LatticeGadgets", "1.1")                      # no README of it here
    pkg = ws.package(ctx.cfg, OWN)
    pkg.mkdir(parents=True)
    (pkg / "README.md").write_text(readme("SpectralWidgets OI-B29–OI-B41 and OI-B83."), encoding="utf-8")
    found = base.readme_sign_problems(ctx, ws, OWN, pkg / "README.md")
    assert len(found) == 2 and '"SpectralWidgets OI-B29–OI-B41 and OI-B83"' in found[1] and "(OI-B83)" in found[1]


def test_a_new_package_readme_is_refused_for_every_citation(lane, monkeypatch):
    ctx, ws = lane
    job = new_job(f"PKG-{OWN}")
    pkg = ws.package(ctx.cfg, OWN)
    pkg.mkdir(parents=True)
    (pkg / "README.md").write_text(NEW, encoding="utf-8")
    ws.report.write_text("# Report\n", encoding="utf-8")
    monkeypatch.setattr(package, "package_scan", lambda ctx, ws, name, pkg: [])
    found = package.PackageLane().check(job, ctx, ws)
    assert found == depgraph.sign_refusal(problems(NEW)) and len(found) == 3
    assert found[1].startswith(f'README.md line {at(NEW, "§2.5")}: ')


def test_a_package_fix_is_refused_only_for_what_its_agent_changed(lane, monkeypatch):
    ctx, ws = lane
    job = new_job(f"FIX-PKG-{OWN}~2", inputs={"review": f"REV-PKG-{OWN}"})
    pkg = ws.package(ctx.cfg, OWN)
    pkg.mkdir(parents=True)
    (pkg / "README.md").write_text(OLD, encoding="utf-8")
    for name in ("scan_in_mode", "addition_problems", "elaboration_problems", "addition_elaboration_problems"):
        monkeypatch.setattr(fix, name, lambda *args: [])
    lane_ = fix.ArtefactFixLane()
    assert fix.pre_gate(lane_, job, ctx, ws) == "" and ws.extra["readme_before"] == OLD
    ws.report.write_text("## R01 (P2) — applied\n\nDone.\n", encoding="utf-8")
    assert lane_.check(job, ctx, ws) == []                       # the README's older citation blocks nothing
    (pkg / "README.md").write_text(NEW, encoding="utf-8")        # what the agent wrote
    assert lane_.check(job, ctx, ws) == depgraph.sign_refusal(problems(NEW, before=OLD))
    assert len(lane_.check(job, ctx, ws)) == 2


def test_a_gate_round_reads_the_readme_against_the_head_it_started_from(lane, monkeypatch):
    ctx, ws = lane
    folder = f"Family/{OWN}"                                     # a nested roadmap
    head = worktree(ws, folder, OLD)
    monkeypatch.setattr(base.Lane, "check", lambda self, job, ctx, ws: [])
    monkeypatch.setattr(gate_lane, "answer_problems", lambda ws, report: [])
    monkeypatch.setattr(gate_lane.GateLane, "settling", lambda self, ws: [])
    monkeypatch.setattr(gate_lane, "load_order", lambda path: [OWN])
    for name, value in (("sibling_readmes", {}), ("merged_for", set()), ("open_cycle_inputs", {})):
        monkeypatch.setattr(gate_lane, name, lambda *a, value=value: value)
    monkeypatch.setattr(gate_lane, "gate_problems", lambda ctx, ws, name, folder, opts, base="": ([], None))
    ws.extra.update(prs=[], head=head, folder=folder)
    job = new_job(f"GATE-{OWN}~1", inputs={"pr": 5})
    assert gate_lane.GateLane().check(job, ctx, ws) == []        # nothing changed yet
    agent(ws, folder, NEW)
    found = gate_lane.GateLane().check(job, ctx, ws)
    assert found == depgraph.sign_refusal(problems(NEW, before=OLD)) and '"LatticeGadgets 1.3, 7.1"' in found[1]
    ws.extra["head"] = "0123456789abcdef0123456789abcdef01234567"   # a start the worktree does not hold
    assert gate_lane.GateLane().check(job, ctx, ws) == []


def test_a_port_reads_a_new_roadmap_in_full(lane, monkeypatch):
    ctx, ws = lane
    git(ws.workdir.parent, "init", "-q", str(ws.workdir))
    (ws.workdir / "TauCetiRoadmap").mkdir(parents=True)
    (ws.workdir / "TauCetiRoadmap" / "README.md").write_text("# Roadmaps\n", encoding="utf-8")
    git(ws.workdir, "add", "-A")
    git(ws.workdir, "commit", "-q", "-m", "main")
    ws.extra["base"] = git(ws.workdir, "rev-parse", "HEAD").strip()
    agent(ws, OWN, OLD)                                          # the ported README, new on main
    ws.job_dir.mkdir(parents=True)
    ws.report.write_text("## Draft pull request body\n\n" + "The roadmap builds cog trains from widgets. " * 3 + "\n",
                         encoding="utf-8")
    monkeypatch.setattr(port.PortLane, "gate", lambda self, job, ctx, ws: gates.GateResult(OWN))
    found = port.PortLane().check(new_job(f"PORT-{OWN}"), ctx, ws)
    assert found == depgraph.sign_refusal(problems(OLD)) and '"SpectralWidgets §2.5, and 3.4"' in found[1]


def test_a_red_team_fix_reads_the_readme_against_the_pull_requests_head(lane, monkeypatch):
    ctx, ws = lane
    head = worktree(ws, OWN, OLD)
    agent(ws, OWN, NEW)
    ws.extra.update(head=head, prs=[], pr=7, branch="roadmap/cog-trains")
    ws.report.write_text("## R01 (P2) — applied\n\nDone.\n", encoding="utf-8")
    monkeypatch.setattr(fix, "repair_order_file", lambda *args, **kw: ws.board / "merge-order" / "ORDER.txt")
    monkeypatch.setattr(fix, "open_cycle_inputs", lambda ctx, ws: {})
    monkeypatch.setattr(fix.gates, "run_gate", lambda *args, **kw: gates.GateResult(OWN))
    monkeypatch.setattr(fix, "worktree_elaboration_problems", lambda ctx, ws, name: [])
    job = new_job(f"FIX-RT-{OWN}~1", inputs={"pr": 7, "reviews": []})
    found = fix.RedTeamFixLane().check(job, ctx, ws)
    assert found == depgraph.sign_refusal(problems(NEW, before=OLD)) and len(found) == 2


def test_a_review_repair_reads_the_readme_against_the_head_reviewed(lane):
    ctx, ws = lane
    folder = f"Family/{OWN}"
    head = worktree(ws, folder, OLD)
    # the worker merges the base branch first: its merge commit is where the repair starts
    (ws.workdir / "TauCetiRoadmap" / "Other.md").write_text("base\n", encoding="utf-8")
    git(ws.workdir, "add", "-A")
    git(ws.workdir, "commit", "-q", "-m", "merge of the base branch")
    merged = git(ws.workdir, "rev-parse", "HEAD").strip()
    agent(ws, folder, NEW)
    for since in (merged, head):                                 # `merged or head`, as `run_repair` passes it
        found = base.worktree_sign_problems(ctx, ws, OWN, folder, since)
        assert found == depgraph.sign_refusal(problems(NEW, before=OLD)) and len(found) == 2
    # a roadmap the reviewed head does not hold is read in full
    agent(ws, "Family/GearTrains", NEW.replace("cog trains", "gear trains"))
    assert len(base.worktree_sign_problems(ctx, ws, "GearTrains", "Family/GearTrains", head)) == 3
    assert base.worktree_sign_problems(ctx, ws, OWN, folder, "") == []


# --- the operator's command ----------------------------------------------------------------------------------

def test_the_signs_command_prints_problems_and_notes_and_exits_by_the_problems(tmp_path, capsys, monkeypatch):
    names = tmp_path / "names.txt"
    names.write_text("# the roadmaps\nSpectralWidgets\nLatticeGadgets\nCogTrains\n", encoding="utf-8")
    folder = tmp_path / OWN
    folder.mkdir()
    path = folder / "README.md"
    path.write_text(readme("SpectralWidgets §2.5, and 3.4.", "CogTrains §3.3, 3.4.", "LatticeGadgets §1.1; base 4.7."),
                    encoding="utf-8")
    assert cli.main(["signs", str(path), "--names", str(names)]) == 1        # its own name from its folder
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith(f'{path}: line {at(path.read_text(), "§2.5")}: "SpectralWidgets §2.5, and 3.4": ')
    assert out[1].startswith("signs: 1 problem(s); the rule: on a `*Needs:*` line")
    assert out[2] == "signs: 1 note(s), not problems: places where a shorthand may stand for another roadmap"
    assert out[3].startswith(f'{path}: line {at(path.read_text(), "base 4.7")}: "base 4.7": a shorthand')
    assert cli.main(["signs", str(path), "--names", str(names), "--own", "LatticeGadgets"]) == 1
    assert capsys.readouterr().out.count('"CogTrains §3.3, 3.4"') == 1   # read as another roadmap's citation
    path.write_text(readme("SpectralWidgets §§2.5 and 3.4.", "LatticeGadgets §1.1; base 4.7."), encoding="utf-8")
    assert cli.main(["signs", str(path), "--names", str(names)]) == 0       # a note alone fails nothing
    assert capsys.readouterr().out.startswith("signs: 0 problem(s)\nsigns: 1 note(s)")
    # a file that cannot be read has a status of its own
    for args in ([str(tmp_path / "Missing" / "README.md"), "--names", str(names)], [str(folder), "--names", str(names)],
                 [str(path), "--names", str(tmp_path / "missing.txt")]):
        assert cli.main(["signs", *args]) == cli.SIGNS_UNREADABLE == 4
        assert capsys.readouterr().err.startswith("signs: cannot read ")
    # without --names, the host's index names the roadmaps; with none there, the command says what to do
    monkeypatch.setenv("TAUCETI_PROJECT_STATE", str(tmp_path / "state"))
    with pytest.raises(SystemExit, match="give --names FILE"):
        cli.main(["--conf", EXAMPLE, "signs", str(path)])


def test_the_signs_command_reads_the_cited_readmes_of_its_tree(tmp_path, capsys):
    tree = tmp_path / "content"
    widgets = "# Roadmap: widgets\n\n### OI-B29 One\n\n### OI-B41 Two\n\n### OI-B83 Three\n"
    for name, text in (("SpectralWidgets", widgets), (OWN, readme("SpectralWidgets OI-B29–OI-B41 and OI-B83."))):
        (tree / "TauCetiRoadmap" / "Family" / name).mkdir(parents=True)
        (tree / "TauCetiRoadmap" / "Family" / name / "README.md").write_text(text, encoding="utf-8")
    names = tmp_path / "names.txt"
    names.write_text("SpectralWidgets\nCogTrains\n", encoding="utf-8")
    path = tree / "TauCetiRoadmap" / "Family" / OWN / "README.md"
    assert cli.main(["signs", str(path), "--names", str(names)]) == 1
    assert '"SpectralWidgets OI-B29–OI-B41 and OI-B83"' in capsys.readouterr().out
