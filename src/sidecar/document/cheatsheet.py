# SPDX-License-Identifier: MIT

"""The format on one page, for `guide --brief`. Shapes and limits are
printed from the spec; only what a spec cannot say is written here."""

from __future__ import annotations

from . import schema
from .schema import BUDGETS, MAX_PANES, SCHEMA_VERSION, SOURCE, outline

_SECTION = SOURCE.required["sections"].item
_BLOCKS = _SECTION.required["blocks"].item
_FIGURE = _BLOCKS.variants["figure"]
_PANES = _FIGURE.required["panes"].item
_NOTE = _FIGURE.optional["notes"].item
_NODE = _PANES.variants["diagram"].optional["nodes"].item
_EDGE = _PANES.variants["diagram"].optional["edges"].item
# Specs shown by name: those with a line of their own, and patterns.
_NAMED = (
    (_SECTION, "section"),
    (_BLOCKS, "block"),
    (_BLOCKS.variants["aside"].required["blocks"].item, "block"),
    (_PANES, "pane"),
    (_NOTE, "note"),
    (_NODE, "node"),
    (_EDGE, "edge"),
    (schema.ID, "id"),
    (schema.NODE_ID, "node-id"),
    (schema.GIT_REV, "rev"),
    (schema.SOURCE_PATH, "path"),
    (schema.CAPTURE_NAME, "captures/<name>"),
    (schema.HOST, "host"),
    (schema.GERRIT_PROJECT, "project"),
)
# What the shape of a block or pane does not say.
_REMARKS = {
    "prose": "paragraphs and lists; inline `code`, **bold**, *italic*, ^2, [text](https://...)",
    "figure": f"at most {MAX_PANES['columns']} panes in columns; compare needs 2 code panes",
    "aside": "collapsed; holds no aside",
    "metrics": "see names a figure with a command-backed capture; match is text found in it",
    "source": "read at anchor.commit, or rev; a local file without either",
    "capture": "needs an entry in captures",
    "diagram": "either nodes, or frames with their own edges; prefer direction TB",
}


def _define(spec) -> str:
    """Spell out a spec that is otherwise shown by name."""
    return outline(spec, tuple(pair for pair in _NAMED if pair[0] is not spec))


def _variants(tagged: schema.Tagged) -> list[str]:
    lines = []
    for tag, variant in tagged.variants.items():
        remark = f"  # {_REMARKS[tag]}" if tag in _REMARKS else ""
        lines.append(f"  {tag}: {outline(variant, _NAMED)}{remark}")
    return lines


def render() -> str:
    budgets = ", ".join(f"{name} <= {limit}" for name, limit in BUDGETS.items())
    return "\n".join(
        [
            f"# sidecar v{SCHEMA_VERSION} schema cheatsheet",
            "",
            (
                "Workflow: init -> capture -> check --resolve --strict -> show --summary -> "
                "open | push [--id ID] [--ttl 24h]"
            ),
            "",
            (
                "Notation: name? is optional, str<=N a text of at most N characters, "
                "[x] (A..B) a list of A to B items, {key: x} (<=N) a map."
            ),
            "",
            f"document: {outline(SOURCE, _NAMED)}",
            f"section: {_define(_SECTION)}",
            "",
            f"block, by {_BLOCKS.key}:",
            *_variants(_BLOCKS),
            "",
            f"pane, by {_PANES.key}:",
            *_variants(_PANES),
            "",
            f"node: {_define(_NODE)}",
            f"edge: {_define(_EDGE)}",
            "",
            f"note: {_define(_NOTE)}",
            "  An anchor names lines (from, to) or a diagram node (node, frame); pane is found",
            "  if left out. verified needs an anchor in a command-backed capture, or see naming",
            "  a figure with one.",
            "landmark: a line number, text the line contains, '^prefix', or [text, text, ...]",
            "  searched one after another. A range is [start, end] or [start].",
            "",
            f"Budgets (warnings): {budgets}.",
            "title, caption, table columns and diagram labels are plain text, not markdown.",
            "",
        ]
    )
