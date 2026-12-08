"""Stable section tags in roadmap READMEs: their syntax, and the text without them.

A structural unit of a roadmap README (a `### 3.2 Title` section, a `## Layer 3: Title` layer, a bold
label `**1.2 Title.**`) may carry a permanent tag: a digit from 2 to 9, then five of
`23456789bcdfghjkmnpqrstvwxz`, at least one of them a letter, so that no number is a tag (no vowel, no
`0`, `1` or `l`, lower case, since GitHub lowercases anchor ids). The tag is an anchor, exactly
`<a id="TAG"></a>`, on the line that defines the unit: glued to the last character of a heading's text,
or right after the closing `**` of a bold label. Citations are written by number, as before; nothing
else in a README is a tag.

`strip_tags` takes the anchors out and changes nothing else: what is left is the README as it would be
written without tags, character for character, line for line. The worker's parsers read that text, so
that a tagged README and its untagged twin give the same results; what writes a README back, or shows
a diff or a file to a model, reads the file as it is.

The syntax and `strip_tags` are a copy of the roadmap repository's (`.github/scripts/gen_umbrella.py`,
used by `.github/scripts/section_tags.py`), since this package has no dependencies: they must stay
equal to it. A tag is assigned and checked by that repository's tool, never by the worker.
"""

from __future__ import annotations

import re

# --- the roadmap repository's syntax: keep equal to `gen_umbrella.py` ------------------------------------
SECTION_TAG_PATTERN = r"[2-9](?=[2-9]{0,4}[bcdfghjkmnpqrstvwxz])[2-9bcdfghjkmnpqrstvwxz]{5}"
SECTION_TAG = re.compile(SECTION_TAG_PATTERN)           # a bare tag, for `fullmatch`
TAG_ANCHOR = re.compile(r'<a id="(' + SECTION_TAG_PATTERN + r')"></a>')


def strip_tags(text: str) -> str:
    """The README `text` without its section tags: every anchor of the tag syntax removed, nothing else
    changed. An anchor lies within one line, so every line keeps its number."""
    return TAG_ANCHOR.sub("", text)
# --- end of the copy ------------------------------------------------------------------------------------


def is_tag_anchor(html: str) -> bool:
    """Whether `html` is exactly the anchor of a section tag, `<a id="7k2qxm"></a>` (surrounding white
    space aside). An anchor whose id is not of the tag's syntax (`<a id="old-heading-slug"></a>`, the
    kept id of a renamed heading, or a number) is not one."""
    return TAG_ANCHOR.fullmatch((html or "").strip()) is not None


def tags(text: str) -> list[str]:
    """The tags of the anchors in `text`, in order (the units it tags)."""
    return TAG_ANCHOR.findall(text or "")


def has_tags(text: str) -> bool:
    """Whether `text` carries the anchor of a section tag."""
    return TAG_ANCHOR.search(text or "") is not None


def keeps_tags(old: str, new: str) -> bool:
    """Whether `new` still carries every tag `old` carries (on whatever line): tags are permanent, so a
    version that drops one is a change to review, never a change of tags alone."""
    return set(tags(old)) <= set(tags(new))


def tags_only(old: str, new: str) -> bool:
    """Whether `new` differs from `old` in its section tags and in nothing else: the two texts differ,
    they are equal once the anchors are taken out (`strip_tags`), and `new` keeps every tag of `old`
    (`keeps_tags`). Adding a tag, or one moved with its unit, is so; removing a tag is not."""
    return old != new and strip_tags(old) == strip_tags(new) and keeps_tags(old, new)
