"""Reads of a checked-out tree: every site in the lanes and the gate that reads a file below a tree (a pull
request's head, another pull request's snapshot, a lane's worktree) asks `gates.tree_file` for it and reads it
no other way; the helper opens each component without following a link, reads only a regular file of
bounded size, and decodes as `Path.read_text` does; the lanes that accept or push refuse a head whose
README.md or Suggested.lean is not a regular file."""

import contextlib
import os
import pathlib
import signal
from types import SimpleNamespace

import pytest

from tauceti_roadmap_worker import (additions, gates, gitops, librarymain, libsearch, openroadmaps, overlaps,
                                    signatures)
from tauceti_roadmap_worker.board import new_job
from tauceti_roadmap_worker.lanes import Context, LaneError, lane_for
from tauceti_roadmap_worker.lanes import base as lane_base
from tauceti_roadmap_worker.lanes import fix as lane_fix
from tauceti_roadmap_worker.lanes import gate as lane_gate
from tauceti_roadmap_worker.lanes import package as lane_package
from tauceti_roadmap_worker.lanes import port as lane_port
from tauceti_roadmap_worker.lanes import prreview as lane_prreview
from tauceti_roadmap_worker.lanes.base import Workspace
from tauceti_roadmap_worker.lanes.lake import LakeSetup

from .fakes import FakeBoard, example_config
from .test_lane_dry_run import ctx as dry_ctx  # noqa: F401 (fixture)
from .test_lane_dry_run import fake_git

H1 = "1" * 40
README = "# Roadmap: foo\n\n## Layer 1: orders\n\n### 1.1 The order\n\nProve it.\n\n## References\n\n- A book.\n"
LEAN = "import Mathlib\n\ntheorem foo_one : True := sorry\n"
REFUSED = " (the worker reads only regular files of the tree, of at most 16 MiB, never through a symbolic link)"


class Blocked(AssertionError):
    """A read that blocked. Not an `OSError`: no helper that catches those can turn it into a refusal."""


@contextlib.contextmanager
def fails_after(seconds: int):
    """A read that would block (a FIFO opened for reading) fails the test instead of hanging it."""
    def stop(signum, frame):
        raise Blocked("the read blocked")
    previous = signal.signal(signal.SIGALRM, stop)
    signal.alarm(seconds)
    try:
        yield
    finally:
        signal.alarm(0)
        signal.signal(signal.SIGALRM, previous)


@pytest.fixture
def tree(tmp_path, monkeypatch):
    """A head of regular files (the roadmap Foo), a lane's other trees, and two spies: every `Path.read_text`
    or `Path.read_bytes` of a file of the head (`plain`), and every path `gates.tree_file` is asked for
    (`asked`)."""
    monkeypatch.setenv("TAUCETI_PROJECT_STATE", str(tmp_path / "state"))
    head = tmp_path / "head"
    folder = head / "TauCetiRoadmap" / "Foo"
    folder.mkdir(parents=True)
    (folder / "README.md").write_text(README)
    (folder / "Suggested.lean").write_text(LEAN)
    (folder / "metadata.toml").write_text('topic = "math.GR"\n')
    (folder / "sources.toml").write_text('[[source]]\nid = "book"\n')
    board, content, job_dir = tmp_path / "board", tmp_path / "content", tmp_path / "job"
    for d in (board, content, job_dir / "scratch"):
        d.mkdir(parents=True)
    ws = Workspace(job_dir=job_dir, scratch=job_dir / "scratch", board=board, content=content, workdir=head,
                   report=board / "r.md", branch="b",
                   extra={"readme": folder / "README.md", "lean": folder / "Suggested.lean",
                          "leans": [folder / "Suggested.lean"], "folder": folder, "rel_folder": "TauCetiRoadmap/Foo",
                          "pr": 905, "head": H1, "base": "0" * 40, "prs": [], "branch": "roadmap/foo"})
    ctx = Context(cfg=example_config(), gh=None, board=FakeBoard(), claims=None, worker_id="alice-1",
                  operator="alice", agent="codex", model="m")
    plain, asked = [], []
    real_text, real_bytes, real_tree_file = pathlib.Path.read_text, pathlib.Path.read_bytes, gates.tree_file

    def below(path) -> bool:
        path = pathlib.Path(path)
        return path.is_relative_to(head) and ".git" not in path.relative_to(head).parts

    def read_text(self, *args, **kwargs):
        if below(self):
            plain.append(self)
        return real_text(self, *args, **kwargs)

    def read_bytes(self):
        if below(self):
            plain.append(self)
        return real_bytes(self)

    def tree_file(root, path):
        asked.append(pathlib.Path(path))
        return real_tree_file(root, path)
    monkeypatch.setattr(pathlib.Path, "read_text", read_text)
    monkeypatch.setattr(pathlib.Path, "read_bytes", read_bytes)
    monkeypatch.setattr(gates, "tree_file", tree_file)
    return SimpleNamespace(head=head, folder=folder, ws=ws, ctx=ctx, plain=plain, asked=asked, tmp=tmp_path)


def no_report(*args, **kwargs):
    return "", {}


def fake_elaborate(command, lean, out_dir, cwd, timeout=0, text=None):
    """`signatures.elaborate` without Lean: it reads the file itself when it is given no text, as the real one."""
    text = lean.read_text(encoding="utf-8") if text is None else text
    return signatures.Transcript([], [], "not elaborated in a test")


# The sites: each runs one read of the lanes or the gate on the tree. The call may fail after its reads (the
# tree is synthetic): what is checked is the reads.
def site_gate(t, mp):
    gates.run_gate(t.head, "Foo", gates.GateOptions())


def site_repaired_readme(t, mp):
    lane_prreview.repaired_readme(t.ws)


def site_order_for_review(t, mp):
    mp.setattr(lane_prreview, "gate_order_file", lambda cfg, ws, name: t.tmp / "order.txt")
    lane_prreview.PRReviewLane().order_for_review(t.ctx, t.ws, "Foo")


def site_review_values(t, mp):
    job = new_job("PRREVIEW-Foo~1", inputs={"pr": 905, "head": H1, "owner": "carol", "name": "Foo"})
    lane_prreview.PRReviewLane().values(job, t.ctx, t.ws)


def site_review_citations(t, mp):
    job = new_job("PRREVIEW-Foo~1", inputs={"pr": 905, "head": H1, "owner": "carol", "name": "Foo"})
    lane_prreview.PRReviewLane().citation_problems(job, t.ctx, t.ws, "report")


def site_gate_round_order(t, mp):
    job = new_job("GATE-Foo~1", inputs={"pr": 905, "operator": "alice"})
    t.ws.extra["folder"] = "Foo"
    mp.setattr(lane_base.Lane, "check", lambda self, job, ctx, ws: [])
    mp.setattr(lane_gate, "answer_problems", lambda ws, report: [])
    mp.setattr(lane_gate.GateLane, "settling", lambda self, ws: [])
    mp.setattr(lane_gate, "order_path", lambda *a: t.tmp / "order.txt")
    lane_gate.GateLane().check(job, t.ctx, t.ws)


def site_sign_problems(t, mp):
    lane_base.readme_sign_problems(t.ctx, t.ws, "Foo", t.folder / "README.md")


def site_tools(t, mp):
    mp.setattr(openroadmaps, "load", lambda state: {"prs": [], "at": "now"})
    mp.setattr(openroadmaps, "resolve", lambda *a, **k: ([], [], ""))
    mp.setattr(overlaps, "report", no_report)
    mp.setattr(libsearch, "search", lambda text: ([], ""))
    lane_base.Lane().prepare_tools(new_job("PKG-Foo"), t.ctx, t.ws)


def site_library_matches(t, mp):
    mp.setattr(libsearch, "search", lambda text: ([], ""))
    lane_base.Lane().prepare_library_matches(new_job("PKG-Foo"), t.ctx, t.ws, t.folder / "Suggested.lean")


def site_library_main(t, mp):
    """The lead on the library past the pin, which reads the head's manifest for the pin as well."""
    package = t.ctx.cfg.repositories.library.rsplit("/", 1)[-1]
    (t.head / "lake-manifest.json").write_text('{"packages": [{"name": "%s", "rev": "%s"}]}' % (package, H1))
    t.ctx.gh = object()
    mp.setattr(librarymain, "report", lambda *a, **k: ("", 0))
    lane_base.Lane().prepare_library_main(t.ctx, t.ws, t.folder / "README.md", t.folder / "Suggested.lean")
    assert t.head / "lake-manifest.json" in t.asked


def site_overlaps(t, mp):
    mp.setattr(overlaps, "report", no_report)
    lane_base.Lane().prepare_overlaps(new_job("PKG-Foo"), t.ctx, t.ws, {"prs": []}, t.folder / "README.md")


def site_signatures(t, mp):
    t.ws.extra["lake"] = LakeSetup(packages=t.tmp)
    mp.setattr(signatures, "elaborate", fake_elaborate)
    lane_base.Lane().prepare_signatures(new_job("PKG-Foo"), t.ctx, t.ws)


def site_elaboration(t, mp):
    t.ws.extra["lake"] = LakeSetup(packages=t.tmp)
    mp.setattr(gates, "build_problems", lambda *a, **k: [])
    lane_package.elaboration_problems(t.ctx, t.ws, t.folder / "Suggested.lean", where=t.head)


def site_redteam_sections(t, mp):
    t.ctx.cfg.redteam.sharded = True
    mp.setattr(lane_base.Lane, "briefs", lambda self, job, ctx, ws, values: [])
    lane_for(new_job("RT-Foo~1a", inputs={"pr": 905})).briefs(new_job("RT-Foo~1a", inputs={"pr": 905}), t.ctx, t.ws, {})


def site_redteam_citations(t, mp):
    job = new_job("RT-Foo~1a", inputs={"pr": 905})
    lane_for(job).citation_problems(job, t.ctx, t.ws, "report")


def site_redteam_unread(t, mp):
    job = new_job("RT-Foo~1a", inputs={"pr": 905})
    assert lane_for(job).unread_problems(job, t.ctx, t.ws) == []


def site_fix_order(t, mp):
    job = new_job("FIX-RT-Foo~1", inputs={"pr": 905, "operator": "alice", "reviews": ["RT-Foo~1a"]})
    mp.setattr(lane_base.Lane, "check", lambda self, job, ctx, ws: [])
    mp.setattr(lane_fix, "unanswered_gaps", lambda *a: [])
    mp.setattr(gitops, "git", lambda cwd, *args, **kw: "2" * 40 + "\n" if args[:1] == ("rev-parse",) else "")
    mp.setattr(lane_fix, "repair_order_file", lambda *a, **k: t.tmp / "order.txt")
    lane_for(job).check(job, t.ctx, t.ws)


def site_port_gate(t, mp):
    mp.setattr(lane_port, "repair_order_file", lambda *a, **k: t.tmp / "order.txt")
    lane_port.PortLane().gate(new_job("PORT-Foo"), t.ctx, t.ws)


def site_port_records(t, mp):
    mp.setattr(lane_base.Lane, "check", lambda self, job, ctx, ws: [])
    mp.setattr(gitops, "git", lambda cwd, *args, **kw: "2" * 40 + "\n" if args[:1] == ("rev-parse",) else "")
    mp.setattr(lane_port.PortLane, "gate", lambda self, job, ctx, ws: gates.GateResult("Foo"))
    mp.setattr(lane_port.PortLane, "adding", lambda self, job, ctx, ws: True)
    mp.setattr(lane_port, "worktree_sign_problems", lambda *a: [])
    mp.setattr(additions, "read_records", lambda pkg: ([], []))
    lane_port.PortLane().check(new_job("PORT-Foo"), t.ctx, t.ws)


def site_port_finish(t, mp):
    t.ctx.dry_run = True
    lane_port.PortLane().finish(new_job("PORT-Foo"), t.ctx, t.ws)


def site_errata_manifest(t, mp):
    job = new_job("ERRATA-Foo")
    lane = lane_for(job)
    assert lane.manifest_file(job, t.ctx, t.ws) == t.folder / "sources.toml"
    lane.prepare_sources(job, t.ctx, t.ws)


def site_errata(t, mp):
    lane_for(new_job("ERRATA-Foo")).sources_text(new_job("ERRATA-Foo"), t.ctx, t.ws)


# Each site, with the files of the roadmap it reads.
SITES = [(site_gate, ["README.md", "Suggested.lean", "metadata.toml"]), (site_repaired_readme, ["README.md"]),
         (site_order_for_review, ["README.md", "Suggested.lean"]), (site_review_values, ["README.md"]),
         (site_review_citations, ["README.md"]), (site_gate_round_order, ["README.md", "Suggested.lean"]),
         (site_sign_problems, ["README.md"]), (site_tools, ["README.md", "Suggested.lean"]),
         (site_library_matches, ["Suggested.lean"]), (site_library_main, ["README.md", "Suggested.lean"]),
         (site_overlaps, ["README.md"]),
         (site_signatures, ["Suggested.lean"]), (site_elaboration, ["Suggested.lean"]),
         (site_redteam_sections, ["README.md"]), (site_redteam_citations, ["README.md"]),
         (site_redteam_unread, ["README.md", "Suggested.lean"]), (site_fix_order, ["README.md", "Suggested.lean"]),
         (site_port_gate, ["README.md", "Suggested.lean"]), (site_port_records, ["README.md"]),
         (site_port_finish, ["README.md"]), (site_errata, ["README.md"]),
         (site_errata_manifest, ["sources.toml"])]


@pytest.mark.parametrize("site,wanted", SITES, ids=[s.__name__.removeprefix("site_") for s, _w in SITES])
def test_every_site_reads_the_tree_through_the_helper(tree, monkeypatch, site, wanted):
    """Each site asks `gates.tree_file` for each file of the roadmap it reads, and reads no file of the head
    any other way: a site put back to `read_text` or `read_bytes` fails here."""
    with contextlib.suppress(Exception):     # (the synthetic tree stops some sites after their reads)
        site(tree, monkeypatch)
    assert tree.plain == []
    assert set(wanted) <= {p.name for p in tree.asked if p.parent == tree.folder}, tree.asked


# --- the helper ---------------------------------------------------------------------------------------

def test_the_text_of_a_tree_file_is_read_as_read_text_reads_it(tmp_path):
    """Line endings are those of `Path.read_text` (CR LF and a lone CR become LF); an undecodable byte is
    replaced, or raises under `errors="strict"`."""
    path = tmp_path / "README.md"
    path.write_bytes(b"\xef\xbb\xbfa\r\nb\rc\nd\xff\r\n")
    assert gates.tree_text(tmp_path, path) == (path.read_text(encoding="utf-8", errors="replace"), "")
    assert gates.tree_text(tmp_path, path)[0] == "﻿a\nb\nc\nd�\n"
    with pytest.raises(UnicodeDecodeError):
        gates.tree_text(tmp_path, path, errors="strict")


def test_the_helper_opens_each_component_without_following_a_link_at_any_moment(tmp_path, monkeypatch):
    """A folder turned into a link before it is opened is refused; one turned into a link after it was opened
    does not matter: the file read is the one below the folder that was opened, never the link's target."""
    root, outside = tmp_path / "head", tmp_path / "outside"
    (root / "Foo").mkdir(parents=True)
    (root / "Foo" / "README.md").write_text("mine\n")
    outside.mkdir()
    (outside / "README.md").write_text("q7x3\n")
    real_open = os.open

    def swap():
        (root / "Foo").rename(root / "Foo-real")
        (root / "Foo").symlink_to(outside, target_is_directory=True)

    def swap_after(path, flags, *args, dir_fd=None, **kwargs):
        fd = real_open(path, flags, *args, dir_fd=dir_fd, **kwargs)
        if path == "Foo" and not (root / "Foo").is_symlink():
            swap()
        return fd
    monkeypatch.setattr(os, "open", swap_after)
    assert gates.tree_file(root, root / "Foo" / "README.md") == (b"mine\n", "")
    monkeypatch.setattr(os, "open", real_open)
    assert gates.tree_file(root, root / "Foo" / "README.md") == (
        None, "'Foo/README.md' is not read: 'Foo' is a symbolic link" + REFUSED)


def test_the_helper_refuses_what_is_not_a_regular_file_of_bounded_size_inside_the_tree(tmp_path, monkeypatch):
    root = tmp_path / "head"
    root.mkdir()
    (root / "big.md").write_bytes(b"x" * 11)
    (root / "small.md").write_bytes(b"x" * 10)
    monkeypatch.setattr(gates, "TREE_READ_LIMIT", 10)
    assert gates.tree_file(root, root / "small.md") == (b"x" * 10, "")
    assert gates.tree_file(root, root / "big.md") == (None, "'big.md' is larger than 10 bytes: not read" + REFUSED)
    os.mkfifo(root / "pipe.md")
    with fails_after(10):
        assert gates.tree_file(root, root / "pipe.md") == (None, "'pipe.md' is not a regular file: not read" + REFUSED)
    assert gates.tree_file(root, tmp_path / "elsewhere.md") == (None, "a path outside the tree is not read" + REFUSED)
    assert gates.tree_file(root, root / ".." / "elsewhere.md")[1] == (
        "'../elsewhere.md' is not a path inside the tree: not read" + REFUSED)
    # a root reached through a link reads as any other: only what lies below the root is the tree's own
    (tmp_path / "via").symlink_to(root, target_is_directory=True)
    assert gates.tree_file(tmp_path / "via", tmp_path / "via" / "small.md") == (b"x" * 10, "")
    assert gates.tree_kind(tmp_path / "via", tmp_path / "via") == "dir"
    # `..` is refused by both, whether or not it leaves the tree
    assert gates.tree_kind(root, root / ".." / "head" / "small.md") == "other" == gates.tree_kind(root, root / "..")
    assert gates.tree_file(root, root / ".." / "head" / "small.md")[0] is None


def test_a_fifo_is_opened_without_blocking_and_refused(tmp_path, monkeypatch):
    """The last component is opened with `O_NONBLOCK` (a FIFO opened for reading then returns at once, with
    or without a writer) and refused on what `fstat` finds; a regular file is opened the same way."""
    root = tmp_path / "head"
    root.mkdir()
    os.mkfifo(root / "pipe.md")
    (root / "plain.md").write_text("x")
    flags, real_open = {}, os.open

    def spy(path, flag, *args, **kwargs):
        flags[path] = flag
        return real_open(path, flag, *args, **kwargs)
    monkeypatch.setattr(os, "open", spy)
    with fails_after(5):
        assert gates.tree_file(root, root / "pipe.md") == (None, "'pipe.md' is not a regular file: not read" + REFUSED)
        assert gates.tree_file(root, root / "plain.md") == (b"x", "")
    for name in ("pipe.md", "plain.md"):
        assert flags[name] & os.O_NONBLOCK and flags[name] & os.O_NOFOLLOW and not flags[name] & os.O_DIRECTORY


def test_whether_a_path_is_there_never_depends_on_what_a_link_points_at(tmp_path):
    """`tree_kind` answers alike for a link to a file, to a folder and to nothing; so do the metadata and
    stray-file checks that ask it."""
    root = tmp_path / "head"
    folder = root / "TauCetiRoadmap" / "Foo"
    folder.mkdir(parents=True)
    (tmp_path / "file").write_text("x")
    (tmp_path / "dir").mkdir()
    (tmp_path / "dir" / "README.md").write_text("x")
    answers = set()
    for target in (tmp_path / "file", tmp_path / "dir", tmp_path / "nothing"):
        for entry in ("metadata.toml", "Probe"):
            (folder / entry).unlink(missing_ok=True)
            (folder / entry).symlink_to(target)
        answers.add((gates.tree_kind(root, folder / "Probe"),
                     tuple(gates.metadata_problems(root, "TauCetiRoadmap", "TauCetiRoadmap/Foo")),
                     tuple(gates.stray_files(root, "TauCetiRoadmap/Foo", ["README.md", "Suggested.lean"]))))
    assert answers == {("link", ("'TauCetiRoadmap/Foo/metadata.toml' is a symbolic link: not read" + REFUSED,),
                        ("TauCetiRoadmap/Foo/Probe: not a roadmap file",
                         "TauCetiRoadmap/Foo/metadata.toml: not a roadmap file"))}


# --- the lanes that accept or push --------------------------------------------------------------------

@pytest.mark.parametrize("how", ["link", "missing"])
def test_a_gate_round_stops_before_its_agent_at_a_head_whose_readme_is_not_a_regular_file(
        dry_ctx, monkeypatch, tmp_path, how):  # noqa: F811
    outside = tmp_path / "elsewhere.md"
    outside.write_text("# Roadmap: q7x3\n")

    def git(cwd, *args, **kwargs):
        out = fake_git(cwd, *args, **kwargs)
        if args[:1] == ("checkout",) and "-B" in args:
            readme = pathlib.Path(cwd) / "TauCetiRoadmap" / "Foo" / "README.md"
            readme.unlink()
            if how == "link":
                readme.symlink_to(outside)
        return out
    monkeypatch.setattr(gitops, "git", git)
    job = new_job("GATE-Foo~1", inputs={"pr": 905, "operator": "alice"})
    with pytest.raises(LaneError, match="README.md` at its head as a regular file"):
        lane_for(job).prepare(job, dry_ctx)


@pytest.mark.parametrize("unread", ["README.md", "Suggested.lean"])
def test_a_gate_round_refuses_a_head_whose_roadmap_file_is_a_link(dry_ctx, tmp_path, unread):  # noqa: F811
    """The gate of a gate round (and of the fix and port lanes, through `scan_problems`): a roadmap file that
    is a link is a problem the round cannot pass, and nothing else ran."""
    wt = tmp_path / "wt"
    folder = wt / "TauCetiRoadmap" / "Foo"
    folder.mkdir(parents=True)
    (folder / "README.md").write_text(README)
    (folder / "Suggested.lean").write_text(LEAN)
    (tmp_path / "elsewhere").write_text("q7x3\n")
    (folder / unread).unlink()
    (folder / unread).symlink_to(tmp_path / "elsewhere")
    ws = Workspace(job_dir=tmp_path / "job", scratch=tmp_path / "job" / "s", board=tmp_path / "board",
                   content=tmp_path / "content", workdir=wt, report=tmp_path / "board" / "r.md", branch="b")
    problems, result = lane_gate.gate_problems(dry_ctx, ws, "Foo", "Foo", gates.GateOptions(), base="origin/main")
    assert [k for k, v in result.counts.items() if v] == ["missing-files"]
    assert problems[0] == f"missing-files=1: 'TauCetiRoadmap/Foo/{unread}' is a symbolic link: not read" + REFUSED
    assert not any("q7x3" in p for p in problems)


@pytest.mark.parametrize("unread,how", [("README.md", "link"), ("Suggested.lean", "link"),
                                        ("Suggested.lean", "missing")])
def test_a_red_team_pass_with_no_finding_is_refused_at_a_head_whose_roadmap_file_was_not_read(tree, unread, how):
    job = new_job("RT-Foo~1a", inputs={"pr": 905})
    (tree.folder / unread).unlink()
    if how == "link":
        (tree.tmp / "elsewhere").write_text("q7x3\n")
        (tree.folder / unread).symlink_to(tree.tmp / "elsewhere")
    [problem] = lane_for(job).unread_problems(job, tree.ctx, tree.ws)
    assert f"TauCetiRoadmap/Foo/{unread}" in problem and "a pass with no finding is not possible" in problem
    assert "q7x3" not in problem


def test_a_red_team_check_refuses_a_pass_with_no_finding_at_a_head_whose_readme_is_a_link(tree, monkeypatch):
    """The refusal comes from the lane's `check`, for a pass with no finding; one with a finding is not refused
    for it."""
    from tauceti_roadmap_worker.lanes import redteam as lane_redteam
    job = new_job("RT-Foo~1a", inputs={"pr": 905})
    (tree.folder / "README.md").unlink()
    (tree.tmp / "elsewhere").write_text("q7x3\n")
    (tree.folder / "README.md").symlink_to(tree.tmp / "elsewhere")
    monkeypatch.setattr(lane_base.Lane, "check", lambda self, job, ctx, ws: [])
    monkeypatch.setattr(lane_redteam, "report_problems", lambda *a: [])
    monkeypatch.setattr(lane_redteam.RedTeamLane, "provenance_problems", lambda self, *a, **k: [])
    monkeypatch.setattr(gitops, "changed_files", lambda wt: [])
    tree.ws.report.write_text("# Pass\n\nNothing found.\n")
    problems = lane_for(job).check(job, tree.ctx, tree.ws)
    assert any("a pass with no finding is not possible" in p for p in problems), problems
    tree.ws.report.write_text("# Pass\n\n## R01 (P1) — The README is not a regular file\n\nIt is a link.\n")
    assert not any("a pass with no finding" in p for p in lane_for(job).check(job, tree.ctx, tree.ws))


def test_the_operators_own_lake_checkout_is_read_as_it_is(tmp_path, monkeypatch):
    """`external_packages` reads the operator's own checkout following its links (`lake_pin(own=True)`): a pin
    file that is a link to the same text as the checkout's leaves the packages in use."""
    from tauceti_roadmap_worker.lanes import lake
    own, checkout = tmp_path / "own", tmp_path / "checkout"
    (own / ".lake" / "packages").mkdir(parents=True)
    checkout.mkdir()
    for root in (own, checkout):
        (root / "lake-manifest.json").write_text("{}\n")
    (checkout / "lean-toolchain").write_text("leanprover/lean4:v4.0.0\n")
    (tmp_path / "toolchain").write_text("leanprover/lean4:v4.0.0\n")
    (own / "lean-toolchain").symlink_to(tmp_path / "toolchain")
    monkeypatch.setenv(lake.EXTERNAL, str(own / ".lake" / "packages"))
    assert lake.external_packages(checkout) == ((own / ".lake" / "packages").resolve(), "")


def test_an_errata_round_takes_no_manifest_through_a_link(tree):
    """The roadmap's own `sources.toml` counts only as a regular file of the head: a link there is no manifest,
    whatever it points at, and the board's is the one read."""
    job = new_job("ERRATA-Foo")
    lane = lane_for(job)
    (tree.folder / "sources.toml").unlink()
    (tree.tmp / "elsewhere.toml").write_text('[[source]]\nid = "q7x3"\n')
    (tree.folder / "sources.toml").symlink_to(tree.tmp / "elsewhere.toml")
    assert lane.manifest_file(job, tree.ctx, tree.ws) == tree.ws.package(tree.ctx.cfg, "Foo") / "sources.toml"
    assert "sources.toml` at" not in str(tree.ws.extra.get("manifest"))


def test_the_pin_of_the_library_is_taken_from_no_manifest_through_a_link(tmp_path):
    """`librarymain.pinned_rev` reads a head's `lake-manifest.json` only as a regular file of that head: a link
    there pins nothing, whatever it points at."""
    (tmp_path / "elsewhere.json").write_text('{"packages": [{"name": "Lib", "rev": "%s"}]}' % H1)
    head = tmp_path / "head"
    head.mkdir()
    (head / "lake-manifest.json").symlink_to(tmp_path / "elsewhere.json")
    assert librarymain.pinned_rev(head, "Lib") == ""
    assert librarymain.pinned_rev(tmp_path, "Lib") == ""          # (no manifest there)
    (head / "lake-manifest.json").unlink()
    (head / "lake-manifest.json").write_text((tmp_path / "elsewhere.json").read_text())
    assert librarymain.pinned_rev(head, "lib") == H1
