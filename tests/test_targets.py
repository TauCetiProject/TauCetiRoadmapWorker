"""`targets file-many`: a list of targets filed once each; and the measure `targets file` shares with it. GitHub faked."""

import json

from tauceti_roadmap_worker import cli, targets
from tauceti_roadmap_worker.board import new_job

from .fakes import FakeBoard, bot_context, example_config


class GH:
    def __init__(self, issues=()):
        self.issues, self.writes = list(issues), []

    def api(self, path, paginate=False):
        assert "kind:target" in path and "state=all" in path
        return self.issues

    def write(self, method, path, payload=None):
        self.writes.append(payload)
        return {"number": 40 + len(self.writes)}


def test_a_toml_list_files_each_target_once(tmp_path):
    path = tmp_path / "targets.toml"
    path.write_text('[[target]]\nname = "QuadraticFormsLocal"\nstatement = "Quadratic forms over local fields."\n'
                    'why = "A supplier."\nsources = "Serre, Ch. IV"\n\n'
                    '[[target]]\ntitle = "phantom supplier: Hecke operators"\nstatement = "Hecke operators."\nwhy = "x"\n\n'
                    '[[target]]\nname = "Existing"\nstatement = "s"\nwhy = "w"\n\n'
                    '[[target]]\nname = "Filed"\nstatement = "s"\nwhy = "w"\n\n'
                    '[[target]]\nstatement = "no why"\n\n'
                    '[[target]]\nname = "QuadraticFormsLocal"\nstatement = "again"\nwhy = "w"\n')
    filed = {"number": 9, "title": "[Target] Filed", "body": "### Suggested name\n\nFiled\n"}
    gh = GH([filed])
    ctx = bot_context(gh=gh, board=FakeBoard(jobs=[new_job("DESIGN-Existing")]))
    entries = targets.read_list(path)
    assert targets.file_many(ctx, entries) == [
        "QuadraticFormsLocal: would file '[Target] QuadraticFormsLocal' (dry run; pass --yes)",
        "PhantomSupplierHeckeOperators: would file '[Target] phantom supplier: Hecke operators' (dry run; pass --yes)",
        "Existing: already on the board (DESIGN-Existing); skipped",
        "Filed: already on the board (#9); skipped",
        "entry 5: needs a statement, a why and a usable name; skipped",
        "QuadraticFormsLocal: already on the board (this list); skipped"]
    assert gh.writes == []
    out = targets.file_many(ctx, entries, yes=True)
    assert out[:2] == ["QuadraticFormsLocal: filed #41 '[Target] QuadraticFormsLocal'",
                       "PhantomSupplierHeckeOperators: filed #42 '[Target] phantom supplier: Hecke operators'"]
    first = gh.writes[0]
    assert first["labels"] == ["roadmap-job", "kind:target"] and "### Known sources\n\nSerre, Ch. IV" in first["body"]


def test_a_jsonl_list(tmp_path):
    path = tmp_path / "targets.jsonl"
    path.write_text("# phantom suppliers\n" + json.dumps({"name": "Alpha", "statement": "s", "why": "w"}) + "\n\n")
    assert targets.read_list(path) == [{"name": "Alpha", "statement": "s", "why": "w"}]


def test_a_body_over_the_limit_is_reported_and_not_filed():
    gh = GH()
    ctx = bot_context(gh=gh, board=FakeBoard(jobs=[]))
    entries = [{"name": "TooLong", "statement": "s" * targets.BODY_LIMIT, "why": "w"},
               {"name": "Fits", "statement": "s", "why": "w"}]
    for yes in (False, True):
        out = targets.file_many(ctx, entries, yes=yes)
        assert out[0].startswith("TooLong: the issue body would be ") and out[0].endswith("; skipped")
    assert out[1] == "Fits: filed #41 '[Target] Fits'" and len(gh.writes) == 1
    # A body GitHub would take, but that leaves no room for the record `board sync` adds, is not filed either.
    near = [{"name": "Near", "statement": "s" * (targets.BODY_LIMIT - 800), "why": "w"}]
    assert targets.file_many(ctx, near, yes=True)[0].endswith("it can take in with the target's record; shorten it or "
                                                             "split the target; skipped") and len(gh.writes) == 1


def cli_filing(monkeypatch, gh):
    """`targets file` as the command line runs it, with GitHub faked by `gh` and anyone a filer."""
    cfg = example_config()
    cfg.board.target_filers = []
    monkeypatch.setattr(cli, "_load", lambda args: cfg)
    monkeypatch.setattr(cli, "_bot_context", lambda args, c, dry: bot_context(cfg=c, gh=gh, board=FakeBoard(jobs=[])))
    monkeypatch.setattr(cli, "GH", lambda **kwargs: gh)
    monkeypatch.setattr(cli, "_board", lambda c, g: FakeBoard(jobs=[]))
    return cfg


def test_targets_file_refuses_a_form_over_the_bound_as_file_many_does(monkeypatch, capsys):
    class Filing(GH):
        def write(self, method, path, payload=None):
            return {**super().write(method, path, payload), "html_url": "https://github.com/example/board/issues/41"}
    gh = Filing()
    cfg = cli_filing(monkeypatch, gh)
    # The bound: 64,534 characters of issue body as `board sync` writes it (with the record, 65,536).
    room = 64_534 - len(targets.issue_payload(cfg, {"statement": "", "why": "w", "name": "Edge"})["body"])
    over = {"name": "Edge", "statement": "s" * (room + 1), "why": "w"}
    argv = ["targets", "file", "--name", "Edge", "--why", "w", "--statement"]
    assert cli.main(argv + [over["statement"]]) == 0
    refused = targets.file_many(bot_context(cfg=cfg, gh=GH(), board=FakeBoard(jobs=[])), [over])
    assert capsys.readouterr().out == refused[0] + "\n" and gh.writes == []
    assert refused[0].endswith("over the 64536 it can take in with the target's record; shorten it or split the target; "
                               "skipped")
    assert cli.main(argv + ["s" * room]) == 0
    assert capsys.readouterr().out == "https://github.com/example/board/issues/41\n"
    [payload] = gh.writes
    assert len(payload["body"]) == 64_534 and payload["labels"] == ["roadmap-job", "kind:target"]


def test_file_many_measures_the_body_with_its_comment_marks_written_out():
    gh = GH()
    ctx = bot_context(gh=gh, board=FakeBoard(jobs=[]))
    arrows = [{"name": "Arrows", "statement": "-->" * 13_334, "why": "w"}]        # 40,002 characters, 80,004 written out
    assert len(targets.issue_payload(ctx.cfg, arrows[0])["body"]) < 64_534
    for yes in (False, True):
        [line] = targets.file_many(ctx, arrows, yes=yes)
        assert int(line.split("would be ", 1)[1].split(" ", 1)[0]) > 80_000 and line.endswith("; skipped")
    assert gh.writes == []
