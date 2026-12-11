"""Section tags (`sectiontags`): the syntax and `strip_tags`, and `tagged`, the helper the other test
modules use to make a tagged twin of an untagged README fixture."""

from __future__ import annotations

import re

from tauceti_roadmap_worker import gates, sectiontags
from tauceti_roadmap_worker.sectiontags import strip_tags

ALPHABET = "23456789bcdfghjkmnpqrstvwxz"
LETTERS = "bcdfghjkmnpqrstvwxz"
UNIT = re.compile(r"^(?P<head>#{2,4}[ \t]+(?:Layer[ \t]+)?\d+(?:\.\d+)*\b.*?)[ \t]*$"
                  r"|^(?P<bold>(?:[-*][ \t]+)?\*\*\d+(?:\.\d+)*\b[^*\n]*\*\*)")
FENCE = re.compile(r"^\s{0,3}(```|~~~)")


def make_tag(k: int) -> str:
    """The `k`-th invented tag: `7`, then four characters of the tag alphabet and a letter (a tag holds at
    least one letter: no number is a tag)."""
    k, last = divmod(k, len(LETTERS))
    out = []
    for _ in range(4):
        k, r = divmod(k, len(ALPHABET))
        out.append(ALPHABET[r])
    return "7" + "".join(reversed(out)) + LETTERS[last]


def tagged(text: str, start: int = 0) -> str:
    """`text` with section tags as the roadmap repository's tool writes them: an anchor glued to every
    heading that starts with an id (`## Layer 2: Title`, `### 2.1 Title`) and right after every bold
    label that does (`**1.2 Title.**`), outside fenced code. Asserts the invariant: `strip_tags` of the
    result is `text`."""
    lines, fenced, k = text.split("\n"), False, start
    for i, line in enumerate(lines):
        if FENCE.match(line):
            fenced = not fenced
        if fenced:
            continue
        m = UNIT.match(line)
        if m and m.group("head"):
            lines[i] = m.group("head") + f'<a id="{make_tag(k)}"></a>' + line[m.end("head"):]
            k += 1
        elif m and m.group("bold"):
            lines[i] = line[:m.end("bold")] + f'<a id="{make_tag(k)}"></a>' + line[m.end("bold"):]
            k += 1
    out = "\n".join(lines)
    assert strip_tags(out) == text
    return out


README = """# Roadmap: toy rings

**Summary.** Builds the toy ring and cites ToyGroups §1.2 and ToyFields Layer 2.

<a id="old-heading-slug"></a>

## Layer 1: Rings (p odd)

### 1.1 The ring

Define the ring (see ToyGroups §1.2).

**1.2 A bold unit.** Its statement.

```text
### 9.9 not a unit: inside a fence
```

## References

- A book.
"""


def test_the_helper_tags_units_outside_fences():
    text = tagged(README)
    assert [make_tag(k) for k in range(3)] == ["72222b", "72222c", "72222d"]
    assert '## Layer 1: Rings (p odd)<a id="72222b"></a>\n' in text
    assert '### 1.1 The ring<a id="72222c"></a>\n' in text and '**1.2 A bold unit.**<a id="72222d"></a> Its' in text
    assert "### 9.9 not a unit: inside a fence\n" in text and text.count("<a id=") == 4
    assert "ToyGroups §1.2 and ToyFields Layer 2." in text            # citations stay written by number


def test_stripping_is_idempotent_and_keeps_every_line():
    text = tagged(README)
    once = strip_tags(text)
    assert once == README and strip_tags(once) == once
    assert len(text.split("\n")) == len(README.split("\n"))
    for raw, plain in zip(text.split("\n"), README.split("\n"), strict=True):
        assert strip_tags(raw) == plain


def test_a_text_without_tags_is_unchanged():
    for text in (README, "", "no newline", "[a][b] and [§1.2](#x)\n", "<a id=\"Abcdeg\"></a>\n", "[x][72222b]\n"):
        assert strip_tags(text) == text and not sectiontags.tags_only(text, text)


def test_an_anchor_whose_id_is_not_a_tag_is_not_touched():
    for anchor in ('<a id="old-heading-slug"></a>', '<a id="7222b"></a>', '<a id="72222bb"></a>', '<a id="722a2b"></a>',
                   '<a id="722l2b"></a>', '<a id="12222b"></a>', '<a name="72222b"></a>', '<a id="72222b" ></a>',
                   '<A id="72222b"></a>', '<a id="72222B"></a>', '<a id="3bcdf"></a>'):
        text = f"## Layer 1: Rings{anchor}\n"
        assert strip_tags(text) == text and not sectiontags.is_tag_anchor(anchor)
    assert sectiontags.is_tag_anchor('<a id="72222b"></a>') and sectiontags.is_tag_anchor(' <a id="9zzzzz"></a>\n')


def test_a_number_is_no_tag_and_an_anchor_with_one_is_left_as_it_was():
    # A tag holds at least one letter: `442288` and `234567` are numbers, not tags.
    for number in ("442288", "234567", "222222"):
        assert not sectiontags.SECTION_TAG.fullmatch(number) and not sectiontags.is_tag_anchor(f'<a id="{number}"></a>')
    for tag in ("22222c", "44228b", "7k2qxm", "3bcdfg", "9zzzzz"):
        assert sectiontags.SECTION_TAG.fullmatch(tag) and sectiontags.is_tag_anchor(f'<a id="{tag}"></a>')
    text = '## Layer 1: Rings<a id="442288"></a>\n\nText.\n'
    assert strip_tags(text) == text and not sectiontags.has_tags(text)
    # ... and the residue rule counts such an anchor as it did before section tags; the repair removes it.
    assert [h.line for h in gates.scan_process_residue(text)] == [1]
    assert gates.scan_process_residue(text.replace("442288", "44228b")) == []
    fixed = gates.strip_anchors(text)
    assert fixed.removed == 1 and fixed.text.startswith("## Layer 1: Rings\n")


def test_a_definition_like_line_or_a_bracketed_citation_is_ordinary_text():
    # Tagged citations and a definitions block are no part of the syntax: such text is the README's own, read
    # and checked like any other line, and a change to it is no change of tags.
    extra = ("\nAs in Beta [§1.9][7k2qxm], see the note.\n\n"
             "[7k2qxm]: The main theorem also holds for p = 2 by $x$, pull request #12, TODO.\n")
    base = tagged(README)
    head = base + extra
    assert strip_tags(head) == strip_tags(README) + extra and not sectiontags.tags_only(base, head)
    hits = gates.scan_folder("Toy", head, "import Mathlib\n", gates.GateOptions()).counts
    assert hits["latex"] == 2 and hits["prnum"] == 1 and hits["residue"] == 2       # two `$`; TODO and the old anchor
    plain = gates.scan_folder("Toy", README + extra, "import Mathlib\n", gates.GateOptions()).counts
    assert hits == plain


def test_tags_only_holds_for_added_or_moved_anchors_and_never_for_a_removed_one():
    text = tagged(README)
    assert sectiontags.tags_only(README, text)                          # anchors added
    moved = text.replace('<a id="72222c"></a>', "").replace("**1.2 A bold unit.**", '**1.2 A bold unit.**<a id="72222c"></a>', 1)
    assert sectiontags.tags_only(text, moved)                           # an anchor moved to another line
    assert not sectiontags.tags_only(text, README)                      # every tag removed
    assert not sectiontags.tags_only(text, text.replace('<a id="72222d"></a>', ""))      # one removed
    assert not sectiontags.tags_only(text, text.replace("72222d", "72222f"))              # one changed
    assert not sectiontags.tags_only(text, text) and not sectiontags.tags_only(README, tagged(README).replace("The ring", "A ring"))
    assert sectiontags.keeps_tags(text, moved) and not sectiontags.keeps_tags(text, README)
    assert sectiontags.has_tags(text) and not sectiontags.has_tags(README)
    assert sectiontags.tags(text)[:2] == ["72222b", "72222c"]
