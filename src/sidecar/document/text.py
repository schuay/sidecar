# SPDX-License-Identifier: MIT

"""Plain-text rendering of a resolved walkthrough, for reading one without a
browser."""

from __future__ import annotations

import re

from ..errors import SidecarError
from .schema import SCHEMA_VERSION, walk_blocks

MARKS = {"add": "+", "del": "-", "ctx": " "}
CONTROL_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")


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
            layout = ", stacked" if block.get("layout") == "stack" else ""
            out.append(f"{indent}figure #{block['id']}{title} ({notes} notes{layout})")
            for i, pane in enumerate(block["panes"]):
                label = f" [{pane['label']}]" if "label" in pane else ""
                if pane["kind"] == "diagram":
                    if "frames" in pane:
                        out.append(
                            f"{indent}  pane {i}{label}: diagram ({len(pane['frames'])} frames)"
                        )
                    else:
                        nodes = len(pane["nodes"])
                        edges = len(pane.get("edges", []))
                        out.append(
                            f"{indent}  pane {i}{label}: diagram ({nodes} nodes, {edges} edges)"
                        )
                    continue
                segments = pane["segments"]
                spans = ", ".join(f"{s['start']}-{s['end']}" for s in segments)
                rows = sum(len(s["rows"]) for s in segments)
                out.append(f"{indent}  pane {i}{label}: {pane['path']}  {spans}  ({rows} lines)")
        elif kind == "metrics":
            out.append(f"{indent}metrics ({len(block.get('items', []))} items)")
        elif kind == "aside":
            out.append(f"{indent}aside: {block['title']}")
            _summary_blocks(block.get("blocks", []), out, indent + "  ")
        elif kind == "risks":
            out.append(f"{indent}risks ({len(block.get('items', []))} items)")
        elif kind == "table":
            title = f": {block['title']}" if "title" in block else ""
            cols = len(block.get("columns", []))
            rows = len(block.get("rows", []))
            out.append(f"{indent}table{title} ({cols} cols, {rows} rows)")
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
        raise SidecarError(f"unsupported walkthrough version: {version}")
    if section and figure:
        raise SidecarError("cannot pass both --section and --figure")
    if summary:
        if section or figure:
            raise SidecarError("cannot combine --summary with --section or --figure")
        return _render_summary(resolved)
    if figure:
        for _, block in walk_blocks(resolved):
            if block["type"] == "figure" and block["id"] == figure:
                out: list[str] = []
                _figure(block, out, code, "")
                return CONTROL_RE.sub("?", "\n".join(out)) + "\n"
        raise SidecarError(f"no figure with id {figure!r}")
    if section:
        for sec in resolved["sections"]:
            if sec["id"] == section:
                out = [f"== {sec['kicker']}: {sec['title']}  #{sec['id']}"]
                _blocks(sec["blocks"], out, code, "")
                return CONTROL_RE.sub("?", "\n".join(out)) + "\n"
        raise SidecarError(f"no section with id {section!r}")

    out = []
    anchor = resolved.get("anchor") or {}
    subtitle = "  ".join(
        filter(None, [anchor.get("label"), anchor.get("component"), anchor.get("owner")])
    )
    out.append(f"{resolved['title']}")
    if subtitle:
        out.append(subtitle)
    out.append("")
    for name, text in resolved["summary"].items():
        out.append(f"{name.capitalize()}: {text}")
    files = resolved.get("files") or []
    if files:
        out.append("")
        out.append("Files")
        for entry in files:
            role = entry.get("role", "")
            size = f"+{entry['added']} -{entry['removed']}"
            out.append(f"  {role:<10} {entry['path']}  {size}  {entry.get('note', '')}".rstrip())
            for mark in entry.get("outline", {}).get("marks", []):
                lines = str(mark["start"])
                if mark["end"] > mark["start"]:
                    lines += f"-{mark['end']}"
                out.append(f"  {'':<10}   {lines:<11} {mark['text']}")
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
        elif kind == "metrics":
            out.append("")
            for item in block["items"]:
                detail = f"  ({item['detail']})" if "detail" in item else ""
                out.append(
                    f"{indent}[metric] {item['label']}: {item['value']}{detail}  -> #{item['see']}"
                )
        elif kind == "risks":
            out.append("")
            for item in block["items"]:
                status = f" ({item['status']})" if "status" in item else ""
                see = f"  -> #{item['see']}" if "see" in item else ""
                out.append(f"{indent}[{item['level']}]{status} {item['title']}{see}")
                out.append(f"{indent}  {item['md']}")
        elif kind == "table":
            out.append("")
            _table(block, out, indent)
        elif kind == "skim":
            out.append("")
            for item in block["items"]:
                out.append(f"{indent}skim {item['path']}: {item['md']}")
        # Unknown block types are skipped: consumers ignore what they do not know.


def _table(block: dict, out: list[str], indent: str) -> None:
    title = f" {block['title']}" if "title" in block else ""
    see = f"  -> #{block['see']}" if "see" in block else ""
    if title or see:
        out.append(f"{indent}[table]{title}{see}")
    if "caption" in block:
        out.append(f"{indent}  {block['caption']}")
    columns = block["columns"]
    rows = block["rows"]
    widths = [
        max(len(col), *(len(row["cells"][i]) for row in rows)) for i, col in enumerate(columns)
    ]
    header = " | ".join(col.ljust(widths[i]) for i, col in enumerate(columns))
    sep = "-+-".join("-" * w for w in widths)
    out.append(f"{indent}{header}")
    out.append(f"{indent}{sep}")
    for row in rows:
        cells = " | ".join(cell.ljust(widths[i]) for i, cell in enumerate(row["cells"]))
        tone = f"  [{row['tone']}]" if row.get("tone") and row["tone"] != "default" else ""
        rsee = f"  -> #{row['see']}" if "see" in row else ""
        out.append(f"{indent}{cells}{tone}{rsee}".rstrip())


def _figure(block: dict, out: list[str], code: bool, indent: str) -> None:
    title = f": {block['title']}" if "title" in block else ""
    out.append(f"{indent}-- figure #{block['id']}{title}")
    if "caption" in block:
        out.append(f"{indent}   {block['caption']}")
    notes = block.get("notes", [])
    for i, pane in enumerate(block["panes"]):
        label = f" {pane['label']}" if "label" in pane else ""
        if pane["kind"] == "diagram":
            frames = pane.get("frames")
            suffix = f"diagram ({len(frames)} frames)" if frames else "diagram"
            out.append(f"{indent}   pane {i}:{label}  {suffix}")
            if code:
                graph_list = (
                    [(fidx, frame) for fidx, frame in enumerate(frames)]
                    if frames
                    else [(None, pane)]
                )
                for fidx, graph in graph_list:
                    if fidx is not None:
                        flabel = f": {graph['label']}" if "label" in graph else ""
                        out.append(f"{indent}   -- frame {fidx}{flabel}")
                    node_badges = _node_badges(notes, i, fidx)
                    for node in graph["nodes"]:
                        badge = node_badges.get(node["id"], "")
                        sub = f" — {node['sub']}" if "sub" in node else ""
                        out.append(f"{indent}   {badge:>4} [{node['id']}] {node['label']}{sub}")
                    for edge in graph.get("edges", []):
                        elabel = f" ({edge['label']})" if "label" in edge else ""
                        arrow = "-->" if edge.get("style") == "dashed" else "->"
                        out.append(f"{indent}        {edge['from']} {arrow} {edge['to']}{elabel}")
            continue
        segments = pane["segments"]
        where = f"{pane['path']}:{segments[0]['start']}-{segments[-1]['end']}"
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
            (
                (
                    f"pane {a['pane']}[{a['frame']}]:{a['node']}"
                    if "frame" in a
                    else f"pane {a['pane']}:{a['node']}"
                )
                if "node" in a
                else f"pane {a['pane']}:{a['start']}"
                + (f"-{a['end']}" if a["end"] != a["start"] else "")
            )
            for a in note.get("anchors", [])
        )
        see = f"  -> #{note['see']}" if "see" in note else ""
        out.append(f"{indent}   [{i}]{status} {note['text']}  @ {spans or 'no anchors'}{see}")


def _badges(notes: list, pane: int) -> dict[int, str]:
    """Return the note numbers to show in front of the lines of a pane."""
    badges: dict[int, list[str]] = {}
    for i, note in enumerate(notes, 1):
        for anchor in note.get("anchors", []):
            if anchor["pane"] == pane and "start" in anchor:
                badges.setdefault(anchor["start"], []).append(str(i))
    return {n: "[" + ",".join(numbers) + "]" for n, numbers in badges.items()}


def _node_badges(notes: list, pane: int, frame: int | None = None) -> dict[str, str]:
    """Return the note numbers to show in front of diagram nodes of a pane."""
    badges: dict[str, list[str]] = {}
    for i, note in enumerate(notes, 1):
        for anchor in note.get("anchors", []):
            if anchor["pane"] == pane and "node" in anchor and anchor.get("frame") == frame:
                badges.setdefault(anchor["node"], []).append(str(i))
    return {nid: "[" + ",".join(numbers) + "]" for nid, numbers in badges.items()}
