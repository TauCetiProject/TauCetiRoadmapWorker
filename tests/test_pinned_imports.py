"""The approval label and the imports of an open roadmap pull request against the library pins of its merge
(`pinnedimports`): the import forms of Lean's header, comments, the package map, a module that became a
directory, a pin bump judged by its own manifest, an unreadable module list, the cache of module lists,
and `roadmaps stale-imports`. Local repositories stand in for the content repository (as in
test_overlaps) and for the pinned libraries."""

import json
import subprocess
from types import SimpleNamespace

import pytest

from tauceti_roadmap_worker import cli, deplabels, gitops, pinnedimports

from .test_overlaps import CONF, DEPS, MAIN, READY, build, commit, git, named_writes, roadmap

pytestmark = pytest.mark.skipif(subprocess.run(["git", "--version"], capture_output=True, check=False).returncode != 0,
                                reason="needs git")

TEACUP = "TauCeti/Topology/Teacup.lean"
# The library before and after its pin moves: Teacup becomes a directory, then gains a Spout.
TAUCETI = [{"TauCeti.lean": "", TEACUP: "", "TauCeti/Topology/Saucer.lean": ""},
           {TEACUP: None, "TauCeti/Topology/Teacup/Basic.lean": "", "TauCeti/Topology/Teacup/Handle.lean": ""},
           {"TauCeti/Topology/Teacup/Spout.lean": ""}]
MATHLIB = [{"Mathlib.lean": "", "Mathlib/Data/Spoon.lean": ""}]
PACKAGES = {"TauCeti": "TauCeti", "Mathlib": "mathlib"}


def library(tmp_path, name, versions):
    """A repository standing in for a pinned library, one commit per version (path -> text, None deletes):
    (its file:// URL, the commits)."""
    repo = tmp_path / name
    repo.mkdir()
    git(repo, "init", "-q", "-b", "main")
    return f"file://{repo}", [commit(repo, files, f"{name} {i}") for i, files in enumerate(versions)]


def manifest(**packages):
    """A lake-manifest.json pinning each package (name -> (url, rev))."""
    return json.dumps({"version": "1.3.0", "packagesDir": ".lake/packages", "name": "TauCetiRoadmap",
                       "packages": [{"url": url, "type": "git", "subDir": None, "scope": "", "rev": rev, "name": name,
                                     "manifestFile": "lake-manifest.json", "inputRev": "main", "inherited": False}
                                    for name, (url, rev) in packages.items()]}, indent=2) + "\n"


def suggested(*imports, body="theorem t : True := trivial\n"):
    return {"Suggested.lean": "module\n\n" + "".join(f"public import {m}\n" for m in imports) + "\n" + body}


@pytest.fixture
def libraries(tmp_path, monkeypatch):
    """The two libraries (TauCeti's three versions, mathlib's one), fetched over file:// here."""
    monkeypatch.setattr(pinnedimports, "TRANSPORTS", ("https", "file"))
    libs = tmp_path / "libs"
    libs.mkdir()
    tauceti, mathlib = library(libs, "TauCeti", TAUCETI), library(libs, "mathlib4", MATHLIB)
    return SimpleNamespace(tauceti=tauceti, mathlib=mathlib, dir=libs,
                           pins=lambda v: manifest(TauCeti=(tauceti[0], tauceti[1][v]),
                                                   mathlib=(mathlib[0], mathlib[1][0])))


def fetches(monkeypatch) -> list:
    """Record the fetches of module lists (`git fetch --filter=blob:none`), letting them run."""
    seen, real = [], gitops.git

    def spy(cwd, *args, **kwargs):
        if "fetch" in args and "--filter=blob:none" in args:
            seen.append(args[-1])
        return real(cwd, *args, **kwargs)
    monkeypatch.setattr(gitops, "git", spy)
    return seen


# --- pure ------------------------------------------------------------------------------------------

def test_every_form_of_an_import_in_code_counts_and_none_in_a_comment():
    lean = ("module\n\n"
            "/- Mentioned only:\nimport TauCeti.Commented.Out\n  /- nested -/ import TauCeti.Still.Commented -/\n"
            "import TauCeti.Plain\npublic import Mathlib.Data.Spoon\nmeta import TauCeti.Meta.Only\n"
            "public meta import TauCeti.Public.Meta\nimport all TauCeti.All.Of.It\nmeta import all TauCeti.Meta.All\n"
            "  import TauCeti.Indented -- import TauCeti.After.A.Comment\nimport TauCeti.«Quoted».Name\n"
            "-- import TauCeti.Line.Comment\nimport TauCeti.Plain\n\n"
            "/-- A docstring: import TauCeti.In.A.Docstring -/\ntheorem t : True := trivial\n")
    assert pinnedimports.imported_modules(lean) == [
        "TauCeti.Plain", "Mathlib.Data.Spoon", "TauCeti.Meta.Only", "TauCeti.Public.Meta", "TauCeti.All.Of.It",
        "TauCeti.Meta.All", "TauCeti.Indented", "TauCeti.«Quoted».Name"]
    assert pinnedimports.module_path("TauCeti.«Quoted».Name") == "TauCeti/Quoted/Name.lean"
    assert pinnedimports.module_path("Mathlib") == "Mathlib.lean"


def test_only_the_packages_of_the_map_are_checked_and_the_manifest_names_their_pins():
    lean = ("import Mathlib.Data.Spoon\nimport TauCeti.Topology.Teacup\nimport TauCetiRoadmap.Kettle.Extras\n"
            "import Batteries.Data.Cup\nimport Lean.Elab\n")
    assert pinnedimports.pinned_imports(lean, PACKAGES) == ["Mathlib.Data.Spoon", "TauCeti.Topology.Teacup"]
    assert pinnedimports.pinned_imports(lean, {"Batteries": "batteries"}) == ["Batteries.Data.Cup"]
    assert pinnedimports.pinned_imports(lean, {}) == []
    text = manifest(TauCeti=("https://example.org/tauceti", "a" * 40), batteries=("https://example.org/b", "b" * 40))
    pinned = pinnedimports.pins(text, {**PACKAGES, "Batteries": "batteries"})
    assert pinned == {"TauCeti": pinnedimports.Pin("TauCeti", "https://example.org/tauceti", "a" * 40),
                      "Batteries": pinnedimports.Pin("batteries", "https://example.org/b", "b" * 40)}
    # mathlib is not pinned there: no root for it. Text that is no manifest raises.
    for bad in ("not json", "[]", '{"packages": 3}'):
        with pytest.raises(ValueError):
            pinnedimports.pins(bad, PACKAGES)


def test_a_module_that_became_a_directory_is_said_so_and_the_reason_counts_the_rest():
    pin = pinnedimports.Pin("TauCeti", "https://example.org/tauceti", "c0ffee" + "0" * 34)
    modules = frozenset({"TauCeti/Topology/Teacup/Basic.lean", "TauCeti/Topology/Teacup/Handle.lean",
                         "TauCeti/Topology/Teacup/Glaze/Blue.lean", "TauCeti/Topology/Saucer.lean"})
    found = pinnedimports.missing({"A/Kettle/Suggested.lean": ["TauCeti.Topology.Teacup", "TauCeti.Topology.Saucer",
                                                               "TauCeti.Topology.Mug", "Mathlib.Data.Spoon"]},
                                  {"TauCeti": pin}, {"TauCeti": modules})
    assert [(m.module, m.detail) for m in found] == [
        ("TauCeti.Topology.Teacup", "became a directory with Basic.lean, Glaze/, Handle.lean"),
        ("TauCeti.Topology.Mug", "absent")]                    # Mathlib has no module list here: not judged
    assert pinnedimports.reason(found) == ("A/Kettle/Suggested.lean imports TauCeti.Topology.Teacup, which TauCeti at "
                                           "c0ffee0 does not have (and 1 more)")
    assert pinnedimports.reason(found[1:]).endswith("does not have")
    many = frozenset(f"T/Big/F{i:02}.lean" for i in range(13))
    assert pinnedimports.detail("T/Big.lean", many).endswith("F09.lean and 3 more")


# --- the approval label ----------------------------------------------------------------------------

def test_the_approval_label_needs_the_imports_the_pins_of_its_merge_have(tmp_path, monkeypatch, libraries):
    old, new = libraries.tauceti[1][1], libraries.tauceti[1][2]
    stale = suggested("TauCeti.Topology.Teacup", "Mathlib.Data.Spoon", "Mathlib.Data.Fork")
    cfg, _index = build(tmp_path, monkeypatch, [{**MAIN, "lake-manifest.json": libraries.pins(1)}],
                        [(801, "ola", 0, roadmap("Kettle", "", stale)),
                         (802, "pim", 0, roadmap("Saucer", "", suggested("TauCeti.Topology.Teacup.Basic",
                                                                         "Mathlib.Data.Spoon", "Batteries.Data.Cup"))),
                         # A pin bump: its import exists only at its own new pin.
                         (803, "quin", 0, {"lake-manifest.json": libraries.pins(2),
                                           **roadmap("Teapot", "", suggested("TauCeti.Topology.Teacup.Spout"))}),
                         (804, "rue", 0, roadmap("Mug", "", stale)), (805, "sol", 0, roadmap("Cup", "", stale)),
                         (806, "tam", 0, roadmap("Jug", "", stale))])
    cfg.roadmap.pool = ["Quin"]            # the author of the pin bump is of the pool (logins in any case)
    accept, gh = cfg.prreview.label, build.gh
    labels = {801: [accept, READY], 802: [accept], 803: [accept], 804: [READY], 805: [accept, READY], 806: [accept]}
    for pr in gh.listed:
        pr["labels"]["nodes"] = [{"name": x} for x in labels[pr["number"]]]
        pr["isDraft"] = pr["number"] == 805
    checked, real = [], pinnedimports.check
    monkeypatch.setattr(pinnedimports, "check", lambda state, index, pr, *rest: checked.append(pr["pr"])
                        or real(state, index, pr, *rest))
    seen = fetches(monkeypatch)
    out = deplabels.run(SimpleNamespace(cfg=cfg, gh=gh), DEPS, READY)
    # Removed where it stands, with the reason, and not added; the pin bump follows its own pins.
    assert named_writes(gh, READY) == [("DELETE", 801), ("DELETE", 804), ("DELETE", 805), ("POST", 802), ("POST", 803)]
    assert (f"#801: {READY} removed (TauCetiRoadmap/Kettle/Suggested.lean imports TauCeti.Topology.Teacup, which "
            f"TauCeti at {old[:7]} does not have (and 1 more))") in out
    assert f"#804: {READY} removed (it does not carry {accept})" in out and f"#805: {READY} removed (it is a draft)" in out
    assert not [line for line in out if line.startswith("#806")]
    # Only what reaches the question to GitHub is checked, and a missing import spares the question.
    assert sorted(checked) == [801, 802, 803, 806] and gh.merge_asked == [[802, 803]]
    # Each pin is fetched once a run, whatever the number of pull requests that need it.
    assert sorted(seen) == sorted([old, new, libraries.mathlib[1][0]])
    kept = sorted(p.name for p in (cfg.state_dir() / "library-modules").glob("*.txt"))
    assert len(kept) == 3 and any(p.startswith("TauCeti-") and p.endswith(f"-{new}.txt") for p in kept)
    assert not list((cfg.state_dir() / "library-modules").glob(".fetch-*"))       # the scratch repositories went
    # The next run reads the lists kept: no fetch, the libraries' repositories gone, the same verdicts.
    (libraries.dir / "TauCeti").rename(libraries.dir / "gone")
    gh.writes.clear()
    seen.clear()
    again = deplabels.run(SimpleNamespace(cfg=cfg, gh=gh), DEPS, READY)
    assert seen == [] and named_writes(gh, READY) == [("DELETE", 801), ("DELETE", 804), ("DELETE", 805),
                                                      ("POST", 802), ("POST", 803)]
    assert not [line for line in again if "not checked" in line]


def test_imports_that_could_not_be_checked_leave_the_approval_label_as_it_is(tmp_path, monkeypatch, libraries):
    rev = libraries.tauceti[1][1]
    unreachable = manifest(TauCeti=(f"file://{tmp_path}/nowhere", rev), mathlib=(libraries.mathlib[0],
                                                                                libraries.mathlib[1][0]))
    teacup = suggested("TauCeti.Topology.Teacup")
    cfg, _index = build(tmp_path, monkeypatch, [{**MAIN, "lake-manifest.json": unreachable}],
                        [(811, "ola", 0, roadmap("Kettle", "", teacup)), (812, "pim", 0, roadmap("Saucer", "", teacup)),
                         (813, "quin", 0, roadmap("Teapot", "", suggested("Mathlib.Data.Spoon", "Lean.Elab"))),
                         (814, "rue", 0, roadmap("Mug", "", teacup))])
    accept, gh = cfg.prreview.label, build.gh
    labels = {811: [accept, READY], 812: [accept], 813: [accept, READY], 814: [accept, READY]}
    for pr in gh.listed:
        pr["labels"]["nodes"] = [{"name": x} for x in labels[pr["number"]]]
    gh.merge = {814: {"mergeable": "CONFLICTING"}}
    seen = fetches(monkeypatch)
    out = deplabels.run(SimpleNamespace(cfg=cfg, gh=gh), DEPS, READY)
    # Neither dropped nor added on no answer; a definite answer from GitHub still counts (#814), and what
    # needs no unreadable list is judged (#813).
    assert named_writes(gh, READY) == [("DELETE", 814)]
    why = f"its imports were not checked: the modules of TauCeti at {rev[:7]} were not listed ("
    assert any(line.startswith(f"#811: {READY} left as it is ({why}") for line in out)
    assert any(line.startswith(f"#812: {READY} left as it is ({why}") for line in out)
    assert f"#814: {READY} removed (it conflicts with its base branch)" in out
    assert len(seen) == 2 and not list((cfg.state_dir() / "library-modules").glob("TauCeti-*"))  # tried once a run
    # A base branch without a manifest: no answer either.
    after = tmp_path / "after"
    after.mkdir()
    cfg, _index = build(after, monkeypatch, [MAIN], [(811, "ola", 0, roadmap("Kettle", "", teacup))],
                        labels={811: [accept, READY]})
    out = deplabels.run(SimpleNamespace(cfg=cfg, gh=build.gh), DEPS, READY)
    assert not build.gh.writes
    assert f"#811: {READY} left as it is (its imports were not checked: lake-manifest.json at main was not read)" in out


def test_a_pull_requests_own_pins_are_read_only_for_the_pool_and_only_for_their_commits(tmp_path, monkeypatch,
                                                                                         libraries):
    """A pull request that changes lake-manifest.json writes the pins it would be judged by: an author outside
    the pool, or a manifest that moves a package to another repository, gets no answer, nothing is fetched for
    it, and the label is left as it is."""
    spout = suggested("TauCeti.Topology.Teacup.Spout")
    elsewhere = manifest(TauCeti=(f"file://{tmp_path}/elsewhere", libraries.tauceti[1][2]),
                         mathlib=(libraries.mathlib[0], libraries.mathlib[1][0]))
    cfg, _index = build(tmp_path, monkeypatch, [{**MAIN, "lake-manifest.json": libraries.pins(1)}],
                        [(821, "mallory", 0, {"lake-manifest.json": libraries.pins(2), **roadmap("Teapot", "", spout)}),
                         (822, "quin", 0, {"lake-manifest.json": elsewhere, **roadmap("Kettle", "", spout)}),
                         (823, "quin", 0, {"lake-manifest.json": libraries.pins(2), **roadmap("Jug", "", spout)})])
    cfg.roadmap.pool = ["quin"]
    accept, gh = cfg.prreview.label, build.gh
    for pr in gh.listed:
        pr["labels"]["nodes"] = [{"name": x} for x in ([accept, READY] if pr["number"] == 822 else [accept])]
    seen = fetches(monkeypatch)
    out = deplabels.run(SimpleNamespace(cfg=cfg, gh=gh), DEPS, READY)
    assert named_writes(gh, READY) == [("POST", 823)]
    assert (f"#821: {READY} left as it is (its imports were not checked: it changes lake-manifest.json, and a pull "
            "request's own pins are read only for an author of the pool)") in out
    assert (f"#822: {READY} left as it is (its imports were not checked: it changes where TauCeti is fetched from)"
            ) in out
    assert seen == [libraries.tauceti[1][2]]                      # only the pool author's own commit was fetched


def test_a_pin_is_fetched_only_over_the_transports_allowed(tmp_path):
    pin = pinnedimports.Pin("TauCeti", f"file://{tmp_path}", "a" * 40)
    with pytest.raises(ValueError, match="is not fetched"):
        pinnedimports.module_list(tmp_path / "state", pin)
    with pytest.raises(ValueError, match="no commit"):
        pinnedimports.module_list(tmp_path / "state", pinnedimports.Pin("TauCeti", "https://example.org/t", "--x"))
    assert not (tmp_path / "state").exists()


def test_stale_imports_lists_every_missing_import_and_writes_nothing(tmp_path, monkeypatch, capsys, libraries):
    old = libraries.tauceti[1][1]
    _cfg, index = build(tmp_path, monkeypatch, [{**MAIN, "lake-manifest.json": libraries.pins(1)}],
                        [(821, "ola", 0, roadmap("Kettle", "", suggested("TauCeti.Topology.Teacup",
                                                                         "TauCeti.Topology.Mug"))),
                         (822, "pim", 0, {"lake-manifest.json": libraries.pins(2),
                                          **roadmap("Teapot", "", suggested("TauCeti.Topology.Teacup.Spout"))})])
    monkeypatch.setattr(cli, "GH", lambda *args, **kwargs: build.gh)
    assert cli.main(["--conf", CONF, "roadmaps", "stale-imports"]) == 0
    lines = capsys.readouterr().out.splitlines()
    kettle = "#821 ola TauCetiRoadmap/Kettle/Suggested.lean"
    assert lines == [
        f"{kettle}: TauCeti.Topology.Teacup: became a directory with Basic.lean, Handle.lean (TauCeti at {old[:7]})",
        f"{kettle}: TauCeti.Topology.Mug: absent (TauCeti at {old[:7]})",
        # the example configuration names no pool, so the pin bump's own manifest is not read
        ("#822: not checked (it changes lake-manifest.json, and a pull request's own pins are read only for an "
         "author of the pool)"),
        (f"2 missing imports in 1 of 2 open roadmap pull requests, 1 not checked (main {index['main'][:7]}; the "
         "pins of main, or of the head of a pull request that changes lake-manifest.json)")]
    assert not build.gh.writes
    assert cli.main(["--conf", CONF, "roadmaps", "stale-imports", "--pr", "822"]) == 0
    assert capsys.readouterr().out.splitlines()[-1].startswith(
        "0 missing imports in 0 of 1 open roadmap pull requests, 1 not checked")
    # with its author in the pool, the bump is judged by its own pins and lacks nothing
    found, why = pinnedimports.check(_cfg.state_dir(), index, next(p for p in index["prs"] if p["pr"] == 822),
                                     PACKAGES, pinnedimports.Libraries(_cfg.state_dir()), {"PIM"})
    assert (found, why) == ([], "")
