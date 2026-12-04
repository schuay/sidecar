# Copyright 2026 The explain developers
# SPDX-License-Identifier: MIT

"""Plain-text rendering of a resolved walkthrough, for reviewing one without
a browser and as the schema-independence test."""

from __future__ import annotations

import re

from ..errors import ExplainError
from .schema import SCHEMA_VERSION

MARKS = {"add": "+", "del": "-", "ctx": " "}
CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


def _find_figure(blocks: list, target_id: str) -> dict | None:
    for block in blocks:
        kind = block.get("type")
        if kind == "figure" and block.get("id") == target_id:
            return block
        if kind == "aside":
            found = _find_figure(block.get("blocks", []), target_id)
            if found is not None:
                return found
    return None


def _render_summary(resolved: dict) -> str:
    out: list[str] = [resolved["title"]]
    anchor = resolved.get("anchor") or {}
    subtitle = "  ".join(
        filter(None, [anchor.get("label"), anchor.get("component"), anchor.get("owner")])
    )
    if subtitle:
        out.append(subtitle)
    for section in resolved["sections"]:
        out.append("")
        out.append(f"== {section['kicker']}: {section['title']}  #{section['id']}")
        _summary_blocks(section["blocks"], out, "  ")
    return CONTROL_RE.sub("?", "\n".join(out)) + "\n"


def _summary_blocks(blocks: list, out: list[str], indent: str) -> None:
    for block in blocks:
        kind = block.get("type")
        if kind == "figure":
            title = f": {block['title']}" if "title" in block else ""
            notes = len(block.get("notes", []))
            out.append(f"{indent}figure #{block['id']}{title} ({notes} notes)")
            for i, pane in enumerate(block["panes"]):
                segments = pane["segments"]
                spans = ", ".join(f"{s['start']}-{s['end']}" for s in segments)
                rows = sum(len(s["rows"]) for s in segments)
                label = f" [{pane['label']}]" if "label" in pane else ""
                out.append(f"{indent}  pane {i}{label}: {pane['path']}  {spans}  ({rows} lines)")
        elif kind == "aside":
            out.append(f"{indent}aside: {block['title']}")
            _summary_blocks(block.get("blocks", []), out, indent + "  ")
        elif kind == "risks":
            out.append(f"{indent}risks ({len(block.get('items', []))} items)")
        elif kind == "skim":
            out.append(f"{indent}skim ({len(block.get('items', []))} files)")


def render(
    resolved: dict,
    code: bool = True,
    *,
    section: str | None = None,
    figure: str | None = None,
    summary: bool = False,
) -> str:
    """Return the walkthrough as text in reading order.

    Without `code`, panes show only their location. `section` or `figure`
    limits output to one target id. `summary` lists resolved line spans and
    counts per pane."""
    version = resolved.get("version")
    if version is not None and version != SCHEMA_VERSION:
        raise ValueError(f"unsupported walkthrough version: {version}")
    if section and figure:
        raise ExplainError("cannot pass both --section and --figure")
    if summary:
        if section or figure:
            raise ExplainError("cannot combine --summary with --section or --figure")
        return _render_summary(resolved)
    if figure:
        for sec in resolved["sections"]:
            found = _find_figure(sec["blocks"], figure)
            if found is not None:
                out: list[str] = []
                _figure(found, out, code, "")
                return CONTROL_RE.sub("?", "\n".join(out)) + "\n"
        raise ExplainError(f"no figure with id {figure!r}")
    if section:
        for sec in resolved["sections"]:
            if sec["id"] == section:
                out = [f"== {sec['kicker']}: {sec['title']}  #{sec['id']}"]
                _blocks(sec["blocks"], out, code, "")
                return CONTROL_RE.sub("?", "\n".join(out)) + "\n"
        raise ExplainError(f"no section with id {section!r}")

    out = []
    anchor = resolved.get("anchor") or {}
    subtitle = "  ".join(
        filter(None, [anchor.get("label"), anchor.get("component"), anchor.get("owner")])
    )
    out.append(f"{resolved['title']}")
    if subtitle:
        out.append(subtitle)
    out.append("")
    out.append(resolved["lede"])
    for part in resolved.get("parts", []):
        out.append(f"  {part['n']}. {part['title']}: {part['text']}  -> #{part['to']}")
    files = resolved.get("files") or []
    if files:
        out.append("")
        out.append("Files")
        for entry in files:
            role = entry.get("role", "")
            size = f"+{entry['added']} -{entry['removed']}"
            out.append(f"  {role:<10} {entry['path']}  {size}  {entry.get('note', '')}".rstrip())
    for sec in resolved["sections"]:
        out.append("")
        out.append(f"== {sec['kicker']}: {sec['title']}  #{sec['id']}")
        _blocks(sec["blocks"], out, code, "")
    # Document text may come from elsewhere (`pull`); keep terminal control
    # sequences in it from reaching the terminal.
    return CONTROL_RE.sub("?", "\n".join(out)) + "\n"


def _blocks(blocks: list, out: list[str], code: bool, indent: str) -> None:
    for block in blocks:
        kind = block.get("type")
        if kind == "prose":
            out.append("")
            out.extend(indent + line for line in block["md"].split("\n"))
        elif kind == "aside":
            out.append("")
            out.append(f"{indent}[aside, collapsed] {block['title']}")
            _blocks(block["blocks"], out, code, indent + "  | ")
        elif kind == "figure":
            out.append("")
            _figure(block, out, code, indent)
        elif kind == "risks":
            out.append("")
            for item in block["items"]:
                status = f" ({item['status']})" if "status" in item else ""
                see = f"  -> #{item['see']}" if "see" in item else ""
                out.append(f"{indent}[{item['level']}]{status} {item['title']}{see}")
                out.append(f"{indent}  {item['md']}")
        elif kind == "skim":
            out.append("")
            for item in block["items"]:
                out.append(f"{indent}skim {item['path']}: {item['md']}")
        # Unknown block types are ignored for forward compatibility (D3).


def _figure(block: dict, out: list[str], code: bool, indent: str) -> None:
    title = f": {block['title']}" if "title" in block else ""
    out.append(f"{indent}-- figure #{block['id']}{title}")
    if "caption" in block:
        out.append(f"{indent}   {block['caption']}")
    notes = block.get("notes", [])
    for i, pane in enumerate(block["panes"]):
        segments = pane["segments"]
        where = f"{pane['path']}:{segments[0]['start']}-{segments[-1]['end']}"
        label = f" {pane['label']}" if "label" in pane else ""
        origin = pane.get("rev") or ("captured" if pane["kind"] == "capture" else "local")
        out.append(f"{indent}   pane {i}:{label}  {where}  ({origin})")
        if not code:
            continue
        badges = _badges(notes, i)
        for j, segment in enumerate(segments):
            if j:
                skipped = segment["start"] - segments[j - 1]["end"] - 1
                out.append(f"{indent}        ... {skipped} lines")
            for row in segment["rows"]:
                n = row.get("n")
                number = f"{n:>5}" if n is not None else "     "
                badge = badges.get(n, "")
                out.append(f"{indent}   {badge:>4}{number} {MARKS[row['t']]} {row['text']}")
    for i, note in enumerate(notes, 1):
        status = f" ({note['status']})" if "status" in note else ""
        spans = ", ".join(
            f"pane {a['pane']}:{a['start']}" + (f"-{a['end']}" if a["end"] != a["start"] else "")
            for a in note.get("anchors", [])
        )
        out.append(f"{indent}   [{i}]{status} {note['text']}  @ {spans or 'no anchors'}")


def _badges(notes: list, pane: int) -> dict[int, str]:
    """Return the note numbers to show in front of the lines of a pane."""
    badges: dict[int, list[str]] = {}
    for i, note in enumerate(notes, 1):
        for anchor in note.get("anchors", []):
            if anchor["pane"] == pane:
                badges.setdefault(anchor["start"], []).append(str(i))
    return {n: "[" + ",".join(numbers) + "]" for n, numbers in badges.items()}
