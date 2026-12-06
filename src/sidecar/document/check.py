# Copyright 2026 The sidecar developers
# SPDX-License-Identifier: MIT

"""Checks on documents, from cheap to thorough.

- check_source: the document and its capture files. No repository, no
  network; fast enough to run after every edit.
- check_repo: also resolves every reference against a checkout or local root,
  and checks the result against what the server accepts.
- check_push: what the server accepts.

Errors make a document unusable. Warnings point at things that read badly
or break easily; the document still builds.
"""

from __future__ import annotations

import difflib
import itertools
import re
from pathlib import Path

from ..errors import Problem
from .resolve import ResolveError, capture_path, diagnose
from .schema import (
    COMMIT_HASH,
    MAX_CAPTURE_BYTES,
    MAX_CAPTURES,
    MAX_ROWS,
    PUSH,
    RESOLVED,
    SOURCE,
    STORED,
    has_diff,
    max_panes,
    validate,
    walk_blocks,
    walk_panes,
)

# Budgets for elements whose layout needs them short: notes sit beside the
# code, parts in the navigation rail. Exceeding one is a warning. Prose has
# no budget; the schema caps its size.
BUDGETS = {
    "part": 160,
    "note": 240,
    "risk": 400,
    "notes per figure": 7,
}
# Element ids of the page around the document.
RESERVED_IDS = {"rail", "root"}
_CAPTION_MD_RE = re.compile(r"`[^`]+`|\*\*[^*]+\*\*")
_FENCE_RE = re.compile(r"(?m)^\s*```")
_HEADING_RE = re.compile(r"(?m)^\s*#{1,6}\s+\S")
_TABLE_SEP_RE = re.compile(r"(?m)^\s*\|?(?:\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?\s*$")
_LIST_LINE_RE = re.compile(r"(?m)^\s*(?:[-*]|\d+\.)\s+\S")
_CODE_SPAN_RE = re.compile(r"`[^`]+`")
_BOLD_SPAN_RE = re.compile(r"\*\*(?:[^*]|\*(?!\*))+\*\*")
_MAGLEV_LINE_RE = re.compile(r"(?:\bφ[ᶠᴵ]|^\s*\d+:\s+\w+\s*\[n\d+|^\s*\d+:\s+JumpLoop\b)")
_ASM_LINE_RE = re.compile(
    r"^\s*(?:0x(?:\u2026|[0-9a-fA-F]+)\s+)?[0-9a-fA-F]+\s+[0-9a-fA-F]{8}\s+[a-zA-Z]"
)


def errors(problems: list[Problem]) -> list[Problem]:
    return [p for p in problems if p.severity == "error"]


def _at(prefix: str, path: str) -> str:
    return f"{prefix}.{path}" if prefix else path


def capture_names(doc: dict) -> set[str]:
    """Return the capture files a valid source document references."""
    return {pane["file"] for _, pane in walk_panes(doc) if pane["kind"] == "capture"}


def check_references(doc: dict, resolved: bool, prefix: str = "") -> list[Problem]:
    """Check what the schema cannot express: anchor layer dependencies, unique
    ids, links between parts of the document, anchor pane indexes, and
    capture-backed `verified` claims. Assumes a valid shape."""
    problems = []

    def error(path, message, hint=""):
        problems.append(Problem("error", _at(prefix, path), message, hint))

    anchor = doc.get("anchor") or {}
    if not resolved and "commit" not in anchor:
        for layer in ("base", "gerrit"):
            if layer in anchor:
                error(f"anchor.{layer}", f"{layer} requires anchor.commit", "set anchor.commit")

    ids: dict[str, str] = {}
    figure_has_capture: dict[str, bool] = {}

    def claim(value, path):
        if value in RESERVED_IDS:
            error(path, f"id {value!r} is used by the page itself", "choose another id")
        elif value in ids:
            error(path, f"id {value!r} is also used at {ids[value]}", "ids must be unique")
        else:
            ids[value] = path

    captures = doc.get("captures", {}) if not resolved else {}

    def has_command_capture(pane: dict) -> bool:
        if pane["kind"] != "capture":
            return False
        if resolved:
            return bool(pane.get("command"))
        return bool(captures.get(pane["file"], {}).get("command"))

    for i, section in enumerate(doc["sections"]):
        claim(section["id"], f"sections[{i}].id")
    blocks = list(walk_blocks(doc))
    for path, block in blocks:
        if block["type"] == "figure":
            claim(block["id"], f"{path}.id")
            figure_has_capture[block["id"]] = any(
                has_command_capture(pane) for pane in block["panes"]
            )

    def target(value, path) -> bool:
        if value not in ids:
            close = difflib.get_close_matches(value, list(ids), n=1)
            hint = f"did you mean {close[0]!r}?" if close else ""
            error(path, f"no section or figure with id {value!r}", hint)
            return False
        return True

    for i, part in enumerate(doc.get("parts", [])):
        target(part["to"], f"parts[{i}].to")

    if not resolved:
        entries = doc.get("captures", {})
        for path, pane in walk_panes(doc):
            if pane["kind"] == "capture" and pane["file"] not in entries:
                error(
                    f"{path}.file",
                    f"{pane['file']} has no entry in 'captures'",
                    "record it with `sidecar capture`, or add {} for a file you wrote",
                )
        shown = capture_names(doc)
        for name in entries:
            if name not in shown:
                error(f"captures[{name!r}]", "not shown by any pane", "remove it")

    def see_captured(item: dict, path: str) -> bool:
        """Check an item's `see` link; return whether it names a figure with
        a capture pane."""
        return (
            "see" in item
            and target(item["see"], path)
            and figure_has_capture.get(item["see"], False)
        )

    def unverified(path: str) -> None:
        error(
            path,
            "verified requires an anchor in a command-backed capture pane, or 'see' naming a figure with one",
            "show the run that backs the claim (with 'command'), or use 'unverified' / 'review'",
        )

    rows = 0
    for path, block in blocks:
        if block["type"] == "metrics":
            for i, item in enumerate(block["items"]):
                see_path = f"{path}.items[{i}].see"
                if target(item["see"], see_path) and not figure_has_capture.get(item["see"], False):
                    error(
                        see_path,
                        "metric requires a figure with a command-backed capture pane",
                        "point 'see' at the figure showing the captured run",
                    )
        if block["type"] == "risks":
            for i, item in enumerate(block["items"]):
                captured = see_captured(item, f"{path}.items[{i}].see")
                if item.get("status") == "verified" and not captured:
                    unverified(f"{path}.items[{i}].status")
        if block["type"] == "table":
            ncols = len(block["columns"])
            if "see" in block:
                target(block["see"], f"{path}.see")
            for i, row in enumerate(block["rows"]):
                if len(row["cells"]) != ncols:
                    error(
                        f"{path}.rows[{i}].cells",
                        f"expected {ncols} cells to match columns, found {len(row['cells'])}",
                    )
                if "see" in row:
                    target(row["see"], f"{path}.rows[{i}].see")
        if block["type"] != "figure":
            continue
        panes = block["panes"]
        if block.get("compare"):
            if len(panes) != 2:
                error(
                    f"{path}.compare",
                    f"compare requires 2 panes, found {len(panes)}",
                    "use two panes to diff before and after, or drop compare",
                )
            elif any(p["kind"] == "diagram" for p in panes):
                error(
                    f"{path}.compare",
                    "compare applies only to source or capture panes",
                    "remove compare or use two code/capture panes",
                )
        if len(panes) > max_panes(block):
            layout = block.get("layout", "columns")
            error(
                f"{path}.panes",
                f"{len(panes)} panes; a {layout} figure takes at most {max_panes(block)}",
                "split the figure, or set its layout to 'stack'" if layout == "columns" else "",
            )
        # Validate diagram panes (either single nodes/edges or stepped frames).
        # Each entry is either None (non-diagram), a set of node ids (static),
        # or a list of node-id sets (one per frame).
        diagram_nodes: list[set[str] | list[set[str]] | None] = []
        for i, pane in enumerate(panes):
            if pane["kind"] != "diagram":
                diagram_nodes.append(None)
                continue
            has_nodes = "nodes" in pane
            has_frames = "frames" in pane
            if has_nodes == has_frames:
                error(
                    f"{path}.panes[{i}]",
                    "diagram must define either 'nodes' or 'frames'",
                    "use 'nodes' for a static diagram or 'frames' (2-6) for a stepped diagram",
                )
                diagram_nodes.append(set())
                continue
            if has_frames and "edges" in pane:
                error(
                    f"{path}.panes[{i}].edges",
                    "top-level 'edges' cannot be combined with 'frames'",
                    "put 'edges' inside each frame",
                )

            def check_graph(graph: dict, gpath: str) -> set[str]:
                seen_nodes: set[str] = set()
                for j, node in enumerate(graph["nodes"]):
                    nid = node["id"]
                    if nid in seen_nodes:
                        error(f"{gpath}.nodes[{j}].id", f"duplicate node id {nid!r}")
                    seen_nodes.add(nid)
                for j, edge in enumerate(graph.get("edges", [])):
                    for end in ("from", "to"):
                        if edge[end] not in seen_nodes:
                            error(f"{gpath}.edges[{j}].{end}", f"unknown node {edge[end]!r}")
                return seen_nodes

            if has_frames:
                diagram_nodes.append(
                    [
                        check_graph(frame, f"{path}.panes[{i}].frames[{f}]")
                        for f, frame in enumerate(pane["frames"])
                    ]
                )
            else:
                diagram_nodes.append(check_graph(pane, f"{path}.panes[{i}]"))
        # The line numbers each resolved pane shows. A segment's numbered rows
        # must be exactly its lines, so that the viewer can trust the numbers.
        shown: list[set[int]] = []
        if resolved:
            for i, pane in enumerate(panes):
                if pane["kind"] == "diagram":
                    shown.append(set())
                    continue
                numbers: set[int] = set()
                for j, segment in enumerate(pane["segments"]):
                    rows += len(segment["rows"])
                    found = [row["n"] for row in segment["rows"] if "n" in row]
                    # Compared without building the range: `end` is untrusted.
                    consecutive = all(b == a + 1 for a, b in itertools.pairwise(found))
                    if not (
                        found
                        and consecutive
                        and found[0] == segment["start"]
                        and found[-1] == segment["end"]
                    ):
                        error(
                            f"{path}.panes[{i}].segments[{j}]",
                            "rows do not number the lines from start to end",
                        )
                    numbers.update(found)
                    for row in segment["rows"]:
                        if "style" in row and not _runs_fit(row["style"], len(row["text"])):
                            error(
                                f"{path}.panes[{i}].segments[{j}]",
                                f"line {row.get('n')}: colored runs overlap or leave the text",
                            )
                    if "gap_before" in segment:
                        gap_path = f"{path}.panes[{i}].segments[{j}].gap_before"
                        gap_rows = segment["gap_before"]
                        rows += len(gap_rows)
                        if j == 0:
                            error(gap_path, "first segment cannot have gap_before")
                        else:
                            gap_start = pane["segments"][j - 1]["end"] + 1
                            gap_end = segment["start"] - 1
                            gap_nums = [row["n"] for row in gap_rows if "n" in row]
                            gap_ok = (
                                gap_nums
                                and all(b == a + 1 for a, b in itertools.pairwise(gap_nums))
                                and gap_nums[0] == gap_start
                                and gap_nums[-1] == gap_end
                            )
                            if not gap_ok:
                                error(gap_path, "rows do not fill the gap between segments")
                        for row in gap_rows:
                            if "style" in row and not _runs_fit(row["style"], len(row["text"])):
                                error(
                                    gap_path,
                                    f"line {row.get('n')}: colored runs overlap or leave the text",
                                )
                shown.append(numbers)
        for i, note in enumerate(block.get("notes", [])):
            note_anchors = note.get("anchors", [])
            bad_pane = False
            has_capture_anchor = False
            # An anchor without a pane index finds its pane when resolved; the
            # resolved form is checked again.
            pane_unknown = any("pane" not in a for a in note_anchors)
            if note.get("see") == block["id"]:
                error(
                    f"{path}.notes[{i}].see",
                    "names the note's own figure",
                    "anchor the pane instead",
                )
            captured = see_captured(note, f"{path}.notes[{i}].see")
            for j, note_anchor in enumerate(note_anchors):
                where = f"{path}.notes[{i}].anchors[{j}]"
                is_node = "node" in note_anchor
                has_frame = "frame" in note_anchor
                if has_frame and not is_node:
                    error(f"{where}.frame", "frame applies only to diagram node anchors")
                    continue
                if resolved:
                    has_span = "start" in note_anchor and "end" in note_anchor
                    if is_node == has_span or (
                        not is_node and ("start" in note_anchor) != ("end" in note_anchor)
                    ):
                        error(where, "anchor must specify either 'node' or 'start' and 'end'")
                        continue
                else:
                    has_from = "from" in note_anchor
                    if is_node and (has_from or "to" in note_anchor):
                        error(where, "node anchor cannot also set 'from' or 'to'")
                        continue
                    if not is_node and not has_from:
                        error(where, "anchor must specify 'from' or 'node'")
                        continue
                if "pane" not in note_anchor:
                    continue
                pidx = note_anchor["pane"]
                if pidx >= len(panes):
                    error(
                        f"{where}.pane",
                        f"no pane {pidx}; the figure has {len(panes)}",
                    )
                    bad_pane = True
                else:
                    target_pane = panes[pidx]
                    if is_node:
                        if target_pane["kind"] != "diagram":
                            error(f"{where}.node", "node anchors apply only to diagram panes")
                        else:
                            dnodes = diagram_nodes[pidx]
                            if isinstance(dnodes, list):
                                fidx = note_anchor.get("frame", 0)
                                if not 0 <= fidx < len(dnodes):
                                    error(
                                        f"{where}.frame",
                                        f"no frame {fidx}; pane {pidx} has {len(dnodes)} frames",
                                    )
                                elif note_anchor["node"] not in dnodes[fidx]:
                                    error(
                                        f"{where}.node",
                                        f"unknown node {note_anchor['node']!r} in pane {pidx} frame {fidx}",
                                    )
                            elif has_frame:
                                error(
                                    f"{where}.frame",
                                    f"pane {pidx} is not a framed diagram",
                                )
                            elif dnodes is not None and note_anchor["node"] not in dnodes:
                                error(
                                    f"{where}.node",
                                    f"unknown node {note_anchor['node']!r} in pane {pidx}",
                                )
                    elif target_pane["kind"] == "diagram":
                        error(where, "line anchors cannot target a diagram pane; use 'node'")
                    else:
                        if has_command_capture(target_pane):
                            has_capture_anchor = True
                        if resolved and note_anchor["start"] > note_anchor["end"]:
                            error(where, "start is after end")
                        elif (
                            resolved
                            and not {note_anchor["start"], note_anchor["end"]} <= shown[pidx]
                        ):
                            error(where, "the pane does not show these lines")
            evidence = has_capture_anchor or captured
            if note.get("status") == "verified" and not (evidence or bad_pane or pane_unknown):
                unverified(f"{path}.notes[{i}].status")
    if rows > MAX_ROWS:
        error("sections", f"{rows} code rows; at most {MAX_ROWS} are accepted")
    return problems


def _runs_fit(runs: list[dict], length: int) -> bool:
    """Whether colored runs are ascending, disjoint and within the text."""
    end = 0
    for run in runs:
        if not end <= run["start"] < run["end"] <= length:
            return False
        end = run["end"]
    return True


def check_shape(spec, doc, resolved: bool, prefix: str = "") -> list[Problem]:
    """Check a document against a schema, then its internal references."""
    problems: list[Problem] = []
    validate(spec, doc, prefix, problems)
    if not problems:
        problems += check_references(doc, resolved, prefix)
    return problems


def _check_captures(doc: dict, base: Path) -> list[Problem]:
    problems = []
    names = set()
    for path, pane in walk_panes(doc):
        if pane["kind"] != "capture":
            continue
        name, where = pane["file"], f"{path}.file"
        try:
            target = capture_path(base, name)
        except ResolveError as e:
            problems.append(Problem("error", where, e.detail))
            continue
        if not target.is_file():
            problems.append(Problem("error", where, "capture file not found", str(target)))
            continue
        data = target.read_bytes()
        if len(data) > MAX_CAPTURE_BYTES:
            problems.append(
                Problem(
                    "error",
                    where,
                    f"{len(data)} bytes; at most {MAX_CAPTURE_BYTES} are accepted",
                    "capture only the part you show",
                )
            )
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            problems.append(Problem("error", where, "not UTF-8 text"))
        names.add(name)
    if len(names) > MAX_CAPTURES:
        problems.append(
            Problem("error", "sections", f"{len(names)} capture files; at most {MAX_CAPTURES}")
        )
    return problems


def _diagram_depth(pane: dict) -> int:
    """Longest simple directed path (in nodes) through a diagram pane."""
    adj: dict[str, list[str]] = {n["id"]: [] for n in pane["nodes"]}
    for edge in pane.get("edges", []):
        if edge["from"] in adj and edge["to"] in adj:
            adj[edge["from"]].append(edge["to"])

    def longest(node: str, seen: frozenset[str]) -> int:
        best = 1
        for nxt in adj[node]:
            if nxt not in seen:
                best = max(best, 1 + longest(nxt, seen | {nxt}))
        return best

    return max((longest(nid, frozenset({nid})) for nid in adj), default=0)


def _check_style(doc: dict) -> list[Problem]:
    problems = []

    def warn(path, message, hint="", context=""):
        problems.append(Problem("warning", path, message, hint, context))

    def budget(path, text, name, context=""):
        if len(text) > BUDGETS[name]:
            warn(
                path,
                f"{len(text)} characters; the budget is {BUDGETS[name]}",
                "shorten it",
                context,
            )

    def placeholder(path, text):
        if text.lstrip().upper().startswith("TODO"):
            warn(path, "placeholder text")

    def markdown(path, text, *, allow_lists=False, context=""):
        if _FENCE_RE.search(text):
            warn(
                path,
                "fenced code blocks are not rendered in markdown",
                "reference code via a source or capture pane instead",
                context,
            )
            return
        plain = _CODE_SPAN_RE.sub("", text)
        if "`" in plain:
            warn(path, "unclosed backtick will render literally", "balance code spans", context)
        if _HEADING_RE.search(plain):
            warn(
                path,
                "markdown headings are not rendered",
                "use a section or figure title instead",
                context,
            )
        if _TABLE_SEP_RE.search(plain):
            warn(
                path,
                "markdown tables are not rendered",
                "use a 'table' block instead",
                context,
            )
        if not allow_lists and _LIST_LINE_RE.search(plain):
            warn(
                path,
                "lists are only rendered in prose blocks",
                "write inline text or move the list to a prose block",
                context,
            )
        if "**" in _BOLD_SPAN_RE.sub("", plain):
            warn(path, "unmatched '**' will render literally", "balance bold markers", context)

    diff = has_diff(doc.get("anchor") or {})

    placeholder("title", doc["title"])
    placeholder("lede", doc["lede"])
    markdown("lede", doc["lede"])
    for i, part in enumerate(doc.get("parts", [])):
        budget(f"parts[{i}].text", part["text"], "part")
        markdown(f"parts[{i}].text", part["text"])
    for i, section in enumerate(doc["sections"]):
        placeholder(f"sections[{i}].title", section["title"])

    for path, block in walk_blocks(doc):
        kind = block["type"]
        if kind == "prose":
            placeholder(f"{path}.md", block["md"])
            markdown(f"{path}.md", block["md"], allow_lists=True)
        elif kind == "figure":
            fig_ctx = f"#{block['id']}"
            caption = block.get("caption", "")
            if caption and _CAPTION_MD_RE.search(caption):
                warn(
                    f"{path}.caption",
                    "captions are plain text, not markdown",
                    "remove backticks or ** markers",
                    fig_ctx,
                )
            for i, pane in enumerate(block["panes"]):
                if pane["kind"] == "source" and pane.get("removed") and not diff:
                    warn(
                        f"{path}.panes[{i}].removed",
                        "removed has no effect without a diff base",
                        "set anchor.base or anchor.gerrit, or drop removed",
                        f"{fig_ctx}, {pane['path']}",
                    )
                elif pane["kind"] == "diagram":
                    default_dir = pane.get("direction", "TB")
                    is_multi_col = (
                        block.get("layout", "columns") == "columns" and len(block["panes"]) >= 2
                    )
                    graphs = (
                        [
                            (f, frame, f"{path}.panes[{i}].frames[{f}]")
                            for f, frame in enumerate(pane["frames"])
                        ]
                        if "frames" in pane
                        else [(None, pane, f"{path}.panes[{i}]")]
                    )
                    for fidx, graph, gpath in graphs:
                        tag = f" frame {fidx}" if fidx is not None else ""
                        gdir = graph.get("direction", default_dir)
                        depth = _diagram_depth(graph)
                        if gdir == "TB" and depth >= 6:
                            warn(
                                f"{gpath}.direction",
                                f"TB diagram{tag} is {depth} ranks tall and may scroll vertically",
                                "condense into fewer stages (<=5 ranks) or split the figure",
                                fig_ctx,
                            )
                        elif gdir == "LR" and (depth >= 5 or (is_multi_col and depth >= 4)):
                            warn(
                                f"{gpath}.direction",
                                f"wide LR diagram{tag} ({depth} ranks) is hard to scan horizontally",
                                "prefer vertical direction 'TB' or condense stages",
                                fig_ctx,
                            )
                        edges = graph.get("edges", [])
                        if edges and len(graph["nodes"]) >= 3:
                            connected = {e["from"] for e in edges} | {e["to"] for e in edges}
                            isolated = [n["id"] for n in graph["nodes"] if n["id"] not in connected]
                            if isolated:
                                warn(
                                    f"{gpath}.nodes",
                                    f"diagram{tag} node(s) {', '.join(isolated)} have no edges",
                                    "connect them or drop unused nodes so layout stays predictable",
                                    fig_ctx,
                                )
            notes = block.get("notes", [])
            if len(notes) > BUDGETS["notes per figure"]:
                warn(
                    f"{path}.notes",
                    f"{len(notes)} notes; the budget is {BUDGETS['notes per figure']}",
                    "split the figure",
                    fig_ctx,
                )
            for i, note in enumerate(notes):
                budget(f"{path}.notes[{i}].text", note["text"], "note", fig_ctx)
                markdown(f"{path}.notes[{i}].text", note["text"], context=fig_ctx)
                if not note.get("anchors"):
                    warn(
                        f"{path}.notes[{i}]",
                        "no anchors",
                        "anchor it to the lines it explains",
                        fig_ctx,
                    )
        elif kind == "risks":
            for i, item in enumerate(block["items"]):
                budget(f"{path}.items[{i}].md", item["md"], "risk")
                markdown(f"{path}.items[{i}].md", item["md"])
                if "see" not in item:
                    warn(f"{path}.items[{i}]", "no evidence link", "set see to a figure id")
        elif kind == "table":
            caption = block.get("caption", "")
            if caption and _CAPTION_MD_RE.search(caption):
                warn(
                    f"{path}.caption",
                    "captions are plain text, not markdown",
                    "remove backticks or ** markers",
                )
            for i, row in enumerate(block["rows"]):
                for j, cell in enumerate(row["cells"]):
                    markdown(f"{path}.rows[{i}].cells[{j}]", cell)
        elif kind == "skim":
            for i, item in enumerate(block["items"]):
                markdown(f"{path}.items[{i}].md", item["md"])
    return problems


def _check_resolved_style(resolved: dict) -> list[Problem]:
    """Authoring hints that need the resolved text (noisy compare diffs,
    un-highlighted disassembly/Maglev captures)."""
    problems: list[Problem] = []

    def warn(path: str, message: str, hint: str = "", context: str = "") -> None:
        problems.append(Problem("warning", path, message, hint, context))

    for path, block in walk_blocks(resolved):
        if block["type"] != "figure":
            continue
        fig_ctx = f"#{block['id']}"
        panes = block["panes"]
        if block.get("compare") and len(panes) == 2:
            rows = [
                row
                for pane in panes
                if pane["kind"] != "diagram"
                for seg in pane["segments"]
                for row in seg["rows"]
            ]
            if len(rows) >= 6:
                changed = sum(1 for row in rows if row["t"] in ("add", "del"))
                if changed / len(rows) >= 0.75:
                    warn(
                        f"{path}.compare",
                        "most lines differ; compare diff adds noise",
                        "drop compare: true and link key lines with notes",
                        fig_ctx,
                    )
        if (
            block.get("layout", "columns") == "columns"
            and len(panes) >= 2
            and all(p["kind"] != "diagram" for p in panes)
        ):
            counts = [sum(len(seg["rows"]) for seg in p["segments"]) for p in panes]
            lo, hi = min(counts), max(counts)
            if hi >= 50 and lo <= 5 and hi / max(lo, 1) >= 10:
                warn(
                    f"{path}.panes",
                    f"lopsided side-by-side panes ({lo} vs {hi} lines)",
                    "narrow the longer pane or use layout: 'stack'",
                    fig_ctx,
                )
        for i, pane in enumerate(panes):
            if pane["kind"] != "capture" or pane.get("lang"):
                continue
            rows = [row for seg in pane["segments"] for row in seg["rows"]]
            if any("style" in row for row in rows):
                continue
            texts = [row["text"] for row in rows]
            if sum(1 for t in texts if _MAGLEV_LINE_RE.search(t)) >= 2:
                warn(
                    f"{path}.panes[{i}].lang",
                    "capture looks like Maglev IR without syntax highlighting",
                    "set lang: 'maglev'",
                    f"{fig_ctx}, {pane['path']}",
                )
            elif sum(1 for t in texts if _ASM_LINE_RE.search(t)) >= 2:
                warn(
                    f"{path}.panes[{i}].lang",
                    "capture looks like disassembly without syntax highlighting",
                    "set lang: 'asm'",
                    f"{fig_ctx}, {pane['path']}",
                )
    return problems


def check_source(doc, base: Path) -> list[Problem]:
    """Check a source document and its capture files, without a repository."""
    problems = check_shape(SOURCE, doc, resolved=False)
    if errors(problems):
        return problems
    return problems + _check_captures(doc, base) + _check_style(doc)


def check_repo(
    doc, base: Path, repo: str | None = None, commit: str | None = None
) -> tuple[list[Problem], dict | None]:
    """Check a source document, resolve it, and check the result against
    what the server accepts. With `commit`, resolve against that commit
    instead of the document's, e.g. a newer patchset.

    Returns the problems and the resolved document, which is None if there
    were errors."""
    problems = check_source(doc, base)
    if errors(problems):
        return problems, None
    if commit:
        doc = {**doc, "anchor": {**(doc.get("anchor") or {}), "commit": commit}}
    resolved, found = diagnose(doc, base, repo)
    problems += found
    if resolved is not None:
        problems += check_shape(RESOLVED, resolved, resolved=True)
        if not errors(problems):
            problems += _check_resolved_style(resolved)
    return problems, (None if errors(problems) else resolved)


def check_push(payload) -> list[Problem]:
    """Check a payload pushed to the server. Returns errors only."""
    problems: list[Problem] = []
    validate(PUSH, payload, "", problems)
    if problems:
        return problems
    problems += check_references(payload["resolved"], resolved=True, prefix="resolved")
    source_problems = check_shape(SOURCE, payload["source"], resolved=False, prefix="source")
    problems += source_problems
    if source_problems:
        return problems
    if "root" in (payload["source"].get("anchor") or {}):
        problems.append(Problem("error", "source.anchor.root", "local paths must not be pushed"))
    problems += _check_pinned(payload["source"])
    return problems + _check_capture_set(payload["source"], payload.get("captures", {}))


def _check_pinned(source: dict) -> list[Problem]:
    """A pushed document names commits by hash: a ref such as HEAD would
    resolve to different code in each checkout that pulls it."""
    anchor = source.get("anchor") or {}
    revs = [(f"anchor.{key}", anchor[key]) for key in ("commit", "base") if key in anchor]
    revs += [(f"{path}.rev", pane["rev"]) for path, pane in walk_panes(source) if "rev" in pane]
    problems: list[Problem] = []
    for where, rev in revs:
        validate(COMMIT_HASH, rev, f"source.{where}", problems)
    return problems


def check_stored(stored) -> list[Problem]:
    """Check a stored revision returned by the server before `pull` writes it
    to disk. Returns errors only."""
    problems: list[Problem] = []
    validate(STORED, stored, "", problems)
    if problems:
        return problems
    problems = check_shape(SOURCE, stored["source"], resolved=False, prefix="source")
    if problems:
        return problems
    problems = _check_local_reads(stored["source"])
    return problems + _check_capture_set(stored["source"], stored["captures"])


def _check_local_reads(source: dict) -> list[Problem]:
    """A pane without a commit shows a file of the folder the document is
    resolved in, and a push publishes what it shows. A pulled document must
    not name a hidden file there, such as .env or .git/config."""
    if (source.get("anchor") or {}).get("commit"):
        return []
    problems = []
    for path, pane in walk_panes(source):
        if pane["kind"] != "source" or "rev" in pane:
            continue
        if any(part.startswith(".") for part in pane["path"].split("/")):
            problems.append(Problem("error", f"source.{path}.path", "reads a hidden local file"))
    return problems


def _check_capture_set(source: dict, captures: dict) -> list[Problem]:
    """Captures must be exactly the files the source document references."""
    problems = []
    referenced = capture_names(source)
    for name, text in captures.items():
        where = f"captures[{name!r}]"
        if name not in referenced:
            problems.append(Problem("error", where, "not referenced by the source document"))
        elif len(text.encode()) > MAX_CAPTURE_BYTES:
            problems.append(Problem("error", where, f"more than {MAX_CAPTURE_BYTES} bytes"))
    for name in sorted(referenced - captures.keys()):
        problems.append(Problem("error", f"captures[{name!r}]", "missing"))
    return problems
