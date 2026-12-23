"""Render a lane brief from `prompts/<lane>.md`.

A brief may include shared sections with a line `<!-- include: sections/<name>.md -->` (one level:
sections do not include others) and uses placeholders `__NAME__`. Rendering substitutes every
placeholder in one pass over the template, so text inserted as a value (a target's wording, a
reviewer's comment) is never scanned for placeholders or includes, and refuses to render when a
placeholder of the template has no value.

A brief is rendered in a mode, `[roadmap] supplier_gaps` ("contract" by default). In another mode an
include takes the section's variant for that mode, `sections/<name>.<mode>.md`, when there is one,
and a line `<!-- include when <mode>: sections/<name>.md -->` includes the section (its variant
first) in that mode only. In the default mode such a line goes with the blank line after it, and
every include reads the section it names: a brief in the default mode reads no variant and no
mode-only section.
"""

from __future__ import annotations

import re
from pathlib import Path

from .paths import PROMPTS

INCLUDE = re.compile(r"^<!-- include: (sections/[A-Za-z0-9_.-]+\.md) -->$", re.M)
# A section included in one mode only, with the blank line after it (gone in every other mode).
INCLUDE_WHEN = re.compile(r"^<!-- include when ([a-z]+): (sections/[A-Za-z0-9_.-]+\.md) -->\n(?:\n)?", re.M)
DEFAULT_MODE = "contract"
PLACEHOLDER = re.compile(r"__([A-Z][A-Z0-9_]*)__")
LANES = ("target", "design", "package", "review", "fix", "port", "redteam", "gate", "errata", "prreview",
         "report")
# Every brief: one per lane, the red-team lane's section pass ([redteam] sharded), and the brief the
# board pins on a pull request under review for a browser model.
BRIEFS = LANES + ("redteam-section", "review-web")


class PromptError(Exception):
    pass


# A worker renders from the snapshot it took at startup (build.snapshot), never from an install
# that may be replaced under it while it runs.
_ROOT: Path | None = None


def use(root: Path | None) -> None:
    global _ROOT
    _ROOT = Path(root) if root else None


def root_dir(root: Path | None = None) -> Path:
    return Path(root) if root else (_ROOT or PROMPTS)


def section_path(root: Path, name: str, mode: str = DEFAULT_MODE) -> Path:
    """The file an include of `name` (`sections/<x>.md`) reads in `mode`: its variant
    `sections/<x>.<mode>.md` when the mode is not the default and the variant exists, else itself."""
    if mode and mode != DEFAULT_MODE:
        variant = root / (name[:-len(".md")] + f".{mode}.md")
        if variant.is_file():
            return variant
    return root / name


def expand(text: str, root: Path | None = None, mode: str = DEFAULT_MODE) -> str:
    root = root_dir(root)

    def read(name: str) -> str:
        path = section_path(root, name, mode)
        if not path.is_file():
            raise PromptError(f"missing section {name}")
        return path.read_text(encoding="utf-8").rstrip("\n")

    def when(m: re.Match) -> str:
        return read(m.group(2)) + "\n\n" if m.group(1) == (mode or DEFAULT_MODE) else ""
    return INCLUDE.sub(lambda m: read(m.group(1)), INCLUDE_WHEN.sub(when, text))


def template(lane: str, root: Path | None = None, mode: str = DEFAULT_MODE) -> str:
    root = root_dir(root)
    path = root / f"{lane}.md"
    if not path.is_file():
        raise PromptError(f"no brief for lane {lane!r} at {path}")
    return expand(path.read_text(encoding="utf-8"), root, mode)


def placeholders(lane: str, root: Path | None = None, mode: str = DEFAULT_MODE) -> set[str]:
    return set(PLACEHOLDER.findall(template(lane, root, mode)))


def render(lane: str, values: dict[str, str], root: Path | None = None, mode: str = DEFAULT_MODE) -> str:
    text = template(lane, root, mode)
    missing = sorted(set(PLACEHOLDER.findall(text)) - set(values))
    if missing:
        raise PromptError(f"brief {lane}: no value for {', '.join('__' + m + '__' for m in missing)}")
    rendered = PLACEHOLDER.sub(lambda m: str(values[m.group(1)]), text)
    return re.sub(r"\n{3,}", "\n\n", rendered).rstrip() + "\n"


QUOTE_LIMIT = 20000     # characters of an untrusted text a brief or a scratch document quotes


def quote_untrusted(text: str, limit: int | None = QUOTE_LIMIT, whole: str = "") -> str:
    """Untrusted text for a fenced ```text block: it cannot close the fence, and it is bounded (`limit`
    characters; None: whole). A text cut short says so; `whole` names where the whole of it is."""
    text = (text or "").replace("```", "ˋˋˋ").replace("~~~", "∼∼∼")
    if limit is None or len(text) <= limit:
        return text
    return text[:limit] + (f"\n[... cut at {limit:,} characters: the whole text is in {whole}]" if whole
                           else "\n[... truncated]")


def bullet_list(items: list[str], empty: str = "none") -> str:
    return "\n".join(f"- {i}" for i in items) if items else empty
