"""The worker's copy of the content repository's citation reader (`citereader`).

The comparison with the reader itself runs when `TAUCETI_ROADMAP_READER` names the reader's file (the content
repository's `.github/scripts/gen_umbrella.py`) and is skipped otherwise: every copied constant has the reader's
value, and every copied function and method the reader's code, docstrings and comments aside. A change of the
reader must be mirrored in the copy. Every roadmap name here is invented."""

import ast
import importlib.util
import os
import re
import sys
from pathlib import Path

import pytest

from tauceti_roadmap_worker import citereader

COPY = Path(citereader.__file__)
READER = os.environ.get("TAUCETI_ROADMAP_READER", "")
# the functions and methods copied as the reader has them (a class of the copy holds only what is copied of it)
COPIED = ("has_digit", "prefix", "name_alternation", "cite_pattern", "cited_id", "Cite", "_line_of", "_accept",
          "of_name", "_continue", "extra_patterns", "opener", "_bare_ok", "present_names", "read_citations",
          "plain_names", "words_table", "named_in_words", "drop_ambiguous", "definitions", "fenced_lines",
          "blank_fences", "_masked", "needs_spans", "Readme.ordered_ids", "Roadmap.heading_rows",
          "Roadmap.dependency_subsections")
# the module's own names, which the reader does not have
OWN_NAMES = {"CONSUMER_VERBS"}


def code(path: Path) -> dict[str, str]:
    """Each top-level function and class, and each method as `Class.method`, of the file at `path`, as an AST dump
    without docstrings (comments are no part of an AST)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)) and node.body and isinstance(node.body[0], ast.Expr) \
                and isinstance(node.body[0].value, ast.Constant) and isinstance(node.body[0].value.value, str):
            node.body = node.body[1:] or [ast.Pass()]
    out = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            out[node.name] = ast.dump(node)
        if isinstance(node, ast.ClassDef):
            out.update({f"{node.name}.{sub.name}": ast.dump(sub) for sub in node.body
                        if isinstance(sub, ast.FunctionDef)})
    return out


@pytest.fixture(scope="module")
def reader():
    if not READER:
        pytest.skip("TAUCETI_ROADMAP_READER does not name the content repository's gen_umbrella.py")
    path = Path(READER)
    sys.path.insert(0, str(path.parent))
    keep = sys.dont_write_bytecode
    sys.dont_write_bytecode = True               # nothing is written into the content checkout
    try:
        spec = importlib.util.spec_from_file_location("reader_under_comparison", path)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = keep
        sys.path.remove(str(path.parent))
    return path, module


def value(v):
    return ("pattern", v.pattern, v.flags) if isinstance(v, re.Pattern) else v


def test_the_copied_syntax_is_the_readers(reader):
    _path, module = reader
    names = [n for n in vars(citereader) if n.isupper() and n not in OWN_NAMES]
    missing = [n for n in names if not hasattr(module, n)]
    differ = [n for n in names if hasattr(module, n) and value(getattr(citereader, n)) != value(getattr(module, n))]
    assert (missing, differ) == ([], [])
    assert list(citereader.CONSUMER_VERBS) == list(module.ASIDE_CUES["consumer verb"])


def test_the_copied_functions_are_the_readers(reader):
    path, _module = reader
    ours, theirs = code(COPY), code(path)
    assert [n for n in COPIED if n not in theirs] == []
    assert [n for n in COPIED if ours.get(n) != theirs[n]] == []


# --- the copy on its own --------------------------------------------------------------------------------------

def test_the_copy_reads_lists_ranges_and_signs():
    text = "*Needs:* Widgets §1.2, 1.3, §§2.1–2.4 and Layer 3, 4.\n"
    cites = citereader.read_citations(text, {"Widgets", "Gears"}, "Gears")
    assert [(c.id, c.kind, c.form) for c in cites] == [
        ("1.2", "section", "base"), ("1.3", "section", "list/implicit/§"), ("2.1", "section", "list/explicit/§"),
        ("2.4", "section", "list/range/§"), ("3", "layer", "list/explicit/§"), ("4", "layer", "list/implicit/§")]
    assert [c.id for c in cites if citereader.droppable(c)] == ["1.3"]
    assert [c.id for c in citereader.drop_ambiguous(cites, {"1.3"})] == ["1.2", "2.1", "2.4", "3", "4"]


def test_the_copy_finds_the_statements_and_the_own_ids():
    text = ("# Roadmap: gears\n\n### 1.3 Gears\n\nText. *Needs:* Widgets §1.2, 1.3.\nMore.\n\nAfter.\n\n"
            "### Dependencies\n\n#### Inner\n\nWidgets §2.1.\n\n## Next\n\n```\n*Needs:* x\n```\n")
    spans = [text[a:b] for a, b in citereader.statement_spans(text)]
    assert spans[0] == " Widgets §1.2, 1.3.\nMore."
    assert spans[1].startswith("\n#### Inner") and spans[1].rstrip().endswith("Widgets §2.1.") and len(spans) == 2
    assert citereader.own_ids(text) == {"1.3"}


def test_a_section_is_defined_only_by_an_id_with_a_digit():
    readme = "# Roadmap: widgets\n\n### OI-B29 One\n\n- **2.4** Two\n"
    assert [citereader.defines_section(readme, i) for i in ("OI-B29", "OI", "B29", "2.4", "2.5")] == \
        [True, False, True, True, False]
