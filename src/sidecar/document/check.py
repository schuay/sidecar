# SPDX-License-Identifier: MIT

"""Checks on documents that need no repository.

- check_source: the document and its capture files; fast enough to run after
  every edit.
- check_shape, check_resolved_style: a resolved document.
- check_push: what the server accepts.
- check_stored: what `pull` writes to disk.

Nothing here resolves a reference, so the server can use these without git.

Errors make a document unusable. Warnings point at things that read badly
or break easily; the document still builds.
"""

from __future__ import annotations

import difflib
import itertools
import re
from pathlib import Path

from ..errors import Problem, ResolveError
from . import langs
from .paths import capture_path
from .schema import (
    BUDGETS,
    COMMIT_HASH,
    MAX_CAPTURE_BYTES,
    MAX_CAPTURES,
    MAX_ROWS,
    OLD_SOURCE,
    PUSH,
    SOURCE,
    STORED,
    has_diff,
    max_panes,
    validate,
    walk_blocks,
    walk_panes,
)

# Element ids of the page around the document.
RESERVED_IDS = {"rail", "root"}
_CAPTION_MD_RE = re.compile(r"`[^`]+`|\*\*[^*]+\*\*")
_FENCE_RE = re.compile(r"(?m)^\s*```")
_HEADING_RE = re.compile(r"(?m)^\s*#{1,6}\s+\S")
_TABLE_SEP_RE = re.compile(r"(?m)^\s*\|?(?:\s*:?-+:?\s*\|)+\s*:?-+:?\s*\|?\s*$")
_LIST_LINE_RE = re.compile(r"(?m)^\s*(?:[-*]|\d+\.)\s+\S")
_CODE_SPAN_RE = re.compile(r"`[^`]+`")
_BOLD_SPAN_RE = re.compile(r"\*\*(?:[^*]|\*(?!\*))+\*\*")


def errors(problems: list[Problem]) -> list[Problem]:
    return [p for p in problems if p.severity == "error"]


def _at(prefix: str, path: str) -> str:
    return f"{prefix}.{path}" if prefix else path


def capture_names(doc: dict) -> set[str]:
    """Return the capture files a valid source document references."""
    return {pane["file"] for _, pane in walk_panes(doc) if pane["kind"] == "capture"}


class _References:
    """What the reference checks of one document share: the problems found,
    the ids claimed, and which figures show the output of a command."""

    def __init__(self, doc: dict, resolved: bool, prefix: str):
        self.resolved = resolved
        self.prefix = prefix
        self.problems: list[Problem] = []
        # Section and figure ids, with where each was claimed.
        self.ids: dict[str, str] = {}
        # Whether the figure with an id has a command-backed capture pane.
        self.captured: dict[str, bool] = {}
        self._entries = {} if resolved else doc.get("captures", {})

    def error(self, path: str, message: str, hint: str = "") -> None:
        self.problems.append(Problem("error", _at(self.prefix, path), message, hint))

    def has_command(self, pane: dict) -> bool:
        """Whether a pane shows the output of a recorded command."""
        if pane["kind"] != "capture":
            return False
        if self.resolved:
            return bool(pane.get("command"))
        return bool(self._entries.get(pane["file"], {}).get("command"))

    def claim(self, value: str, path: str) -> None:
        if value in RESERVED_IDS:
            self.error(path, f"id {value!r} is used by the page itself", "choose another id")
        elif value in self.ids:
            self.error(
                path, f"id {value!r} is also used at {self.ids[value]}", "ids must be unique"
            )
        else:
            self.ids[value] = path

    def target(self, value: str, path: str) -> bool:
        """Check a link to a section or figure id."""
        if value in self.ids:
            return True
        close = difflib.get_close_matches(value, list(self.ids), n=1)
        hint = f"did you mean {close[0]!r}?" if close else ""
        self.error(path, f"no section or figure with id {value!r}", hint)
        return False

    def see_captured(self, item: dict, path: str) -> bool:
        """Check an item's `see` link; return whether it names a figure with
        a command-backed capture pane."""
        return (
            "see" in item
            and self.target(item["see"], path)
            and self.captured.get(item["see"], False)
        )

    def unverified(self, path: str) -> None:
        self.error(
            path,
            "verified requires an anchor in a command-backed capture pane, or 'see' naming a figure with one",
            "show the run that backs the claim (with 'command'), or use 'unverified' / 'review'",
        )


def check_references(doc: dict, resolved: bool, prefix: str = "") -> list[Problem]:
    """Check what the schema cannot express: anchor layer dependencies, unique
    ids, links between parts of the document, anchor pane indexes, and
    capture-backed `verified` claims. Assumes a valid shape."""
    refs = _References(doc, resolved, prefix)
    if not resolved:
        _check_anchor_layers(doc, refs)
    for i, section in enumerate(doc["sections"]):
        refs.claim(section["id"], f"sections[{i}].id")
    blocks = list(walk_blocks(doc))
    # Links may point forward, so every figure is known before any is checked.
    for path, block in blocks:
        if block["type"] == "figure":
            refs.claim(block["id"], f"{path}.id")
            refs.captured[block["id"]] = any(refs.has_command(p) for p in block["panes"])
    if not resolved:
        _check_capture_entries(doc, refs)
    rows = 0
    for path, block in blocks:
        kind = block["type"]
        if kind == "metrics":
            _check_metrics(block, path, refs)
        elif kind == "risks":
            _check_risks(block, path, refs)
        elif kind == "table":
            _check_table(block, path, refs)
        elif kind == "figure":
            rows += _check_figure(block, path, refs)
    if resolved:
        for i, entry in enumerate(doc.get("files", [])):
            if "outline" in entry:
                rows += _check_outline(entry["outline"], f"files[{i}].outline", refs)
    if rows > MAX_ROWS:
        refs.error("sections", f"{rows} code rows; at most {MAX_ROWS} are accepted")
    return refs.problems


def _check_anchor_layers(doc: dict, refs: _References) -> None:
    anchor = doc.get("anchor") or {}
    if "commit" in anchor:
        return
    for layer in ("base", "gerrit"):
        if layer in anchor:
            refs.error(f"anchor.{layer}", f"{layer} requires anchor.commit", "set anchor.commit")


def _check_capture_entries(doc: dict, refs: _References) -> None:
    """Capture panes and the entries of `captures` must name the same files."""
    entries = doc.get("captures", {})
    for path, pane in walk_panes(doc):
        if pane["kind"] == "capture" and pane["file"] not in entries:
            refs.error(
                f"{path}.file",
                f"{pane['file']} has no entry in 'captures'",
                "record it with `sidecar capture`, or add {} for a file you wrote",
            )
    shown = capture_names(doc)
    for name in entries:
        if name not in shown:
            refs.error(f"captures[{name!r}]", "not shown by any pane", "remove it")


def _check_metrics(block: dict, path: str, refs: _References) -> None:
    for i, item in enumerate(block["items"]):
        see_path = f"{path}.items[{i}].see"
        if refs.target(item["see"], see_path) and not refs.captured.get(item["see"], False):
            refs.error(
                see_path,
                "metric requires a figure with a command-backed capture pane",
                "point 'see' at the figure showing the captured run",
            )


def _check_risks(block: dict, path: str, refs: _References) -> None:
    for i, item in enumerate(block["items"]):
        captured = refs.see_captured(item, f"{path}.items[{i}].see")
        if item.get("status") == "verified" and not captured:
            refs.unverified(f"{path}.items[{i}].status")


def _check_table(block: dict, path: str, refs: _References) -> None:
    ncols = len(block["columns"])
    if "see" in block:
        refs.target(block["see"], f"{path}.see")
    for i, row in enumerate(block["rows"]):
        if len(row["cells"]) != ncols:
            refs.error(
                f"{path}.rows[{i}].cells",
                f"expected {ncols} cells to match columns, found {len(row['cells'])}",
            )
        if "see" in row:
            refs.target(row["see"], f"{path}.rows[{i}].see")


def _check_outline(outline: dict, path: str, refs: _References) -> int:
    """Check a resolved file's outline: its rows as those of a pane, and
    that each mark names lines it shows. Returns how many rows it has."""
    shown, rows = _check_rows({"kind": "source", **outline}, path, refs)
    for i, mark in enumerate(outline["marks"]):
        if mark["start"] > mark["end"] or not {mark["start"], mark["end"]} <= shown:
            refs.error(f"{path}.marks[{i}]", "does not name lines the outline shows")
    return rows


def _check_figure(block: dict, path: str, refs: _References) -> int:
    """Check a figure's panes and notes. Returns how many code rows it has."""
    panes = block["panes"]
    _check_layout(block, path, refs)
    # Per pane: None for code, the node ids of a diagram, or those of each
    # of its frames.
    nodes = [
        _check_diagram(pane, f"{path}.panes[{i}]", refs) if pane["kind"] == "diagram" else None
        for i, pane in enumerate(panes)
    ]
    # Per pane of a resolved figure: the line numbers it shows.
    shown: list[set[int]] = []
    rows = 0
    if refs.resolved:
        for i, pane in enumerate(panes):
            numbers, count = _check_rows(pane, f"{path}.panes[{i}]", refs)
            shown.append(numbers)
            rows += count
    for i, note in enumerate(block.get("notes", [])):
        _check_note(note, f"{path}.notes[{i}]", block, nodes, shown, refs)
    return rows


def _check_layout(block: dict, path: str, refs: _References) -> None:
    panes = block["panes"]
    if block.get("compare"):
        if len(panes) != 2:
            refs.error(
                f"{path}.compare",
                f"compare requires 2 panes, found {len(panes)}",
                "use two panes to diff before and after, or drop compare",
            )
        elif any(p["kind"] == "diagram" for p in panes):
            refs.error(
                f"{path}.compare",
                "compare applies only to source or capture panes",
                "remove compare or use two code/capture panes",
            )
    if len(panes) > max_panes(block):
        layout = block.get("layout", "columns")
        refs.error(
            f"{path}.panes",
            f"{len(panes)} panes; a {layout} figure takes at most {max_panes(block)}",
            "split the figure, or set its layout to 'stack'" if layout == "columns" else "",
        )


def _check_diagram(pane: dict, path: str, refs: _References) -> set[str] | list[set[str]]:
    """Check a diagram pane, which is one graph or several frames. Returns
    its node ids, per frame if it has frames."""
    if ("nodes" in pane) == ("frames" in pane):
        refs.error(
            path,
            "diagram must define either 'nodes' or 'frames'",
            "use 'nodes' for a static diagram or 'frames' (2-6) for a stepped diagram",
        )
        return set()
    if "frames" not in pane:
        return _check_graph(pane, path, refs)
    if "edges" in pane:
        refs.error(
            f"{path}.edges",
            "top-level 'edges' cannot be combined with 'frames'",
            "put 'edges' inside each frame",
        )
    return [
        _check_graph(frame, f"{path}.frames[{f}]", refs) for f, frame in enumerate(pane["frames"])
    ]


def _check_graph(graph: dict, path: str, refs: _References) -> set[str]:
    nodes: set[str] = set()
    for j, node in enumerate(graph["nodes"]):
        if node["id"] in nodes:
            refs.error(f"{path}.nodes[{j}].id", f"duplicate node id {node['id']!r}")
        nodes.add(node["id"])
    for j, edge in enumerate(graph.get("edges", [])):
        for end in ("from", "to"):
            if edge[end] not in nodes:
                refs.error(f"{path}.edges[{j}].{end}", f"unknown node {edge[end]!r}")
    return nodes


def _numbers(rows: list[dict], first: int, last: int) -> bool:
    """Whether the numbered rows are exactly the lines `first` to `last`."""
    found = [row["n"] for row in rows if "n" in row]
    # Compared without building the range: the bounds are untrusted.
    return (
        bool(found)
        and found[0] == first
        and found[-1] == last
        and all(b == a + 1 for a, b in itertools.pairwise(found))
    )


def _check_runs(rows: list[dict], path: str, refs: _References) -> None:
    for row in rows:
        if "style" in row and not _runs_fit(row["style"], len(row["text"])):
            refs.error(path, f"line {row.get('n')}: colored runs overlap or leave the text")


def _check_rows(pane: dict, path: str, refs: _References) -> tuple[set[int], int]:
    """Check the rows of a resolved pane. A segment's numbered rows must be
    exactly its lines, so that the viewer can trust the numbers. Returns the
    line numbers the pane shows and how many rows it has."""
    if pane["kind"] == "diagram":
        return set(), 0
    shown: set[int] = set()
    count = 0
    segments = pane["segments"]
    for j, segment in enumerate(segments):
        where = f"{path}.segments[{j}]"
        count += len(segment["rows"])
        if not _numbers(segment["rows"], segment["start"], segment["end"]):
            refs.error(where, "rows do not number the lines from start to end")
        shown.update(row["n"] for row in segment["rows"] if "n" in row)
        _check_runs(segment["rows"], where, refs)
        if "gap_before" not in segment:
            continue
        gap = segment["gap_before"]
        count += len(gap)
        if j == 0:
            refs.error(f"{where}.gap_before", "first segment cannot have gap_before")
        elif not _numbers(gap, segments[j - 1]["end"] + 1, segment["start"] - 1):
            refs.error(f"{where}.gap_before", "rows do not fill the gap between segments")
        _check_runs(gap, f"{where}.gap_before", refs)
    return shown, count


def _check_note(
    note: dict, path: str, block: dict, nodes: list, shown: list[set[int]], refs: _References
) -> None:
    panes = block["panes"]
    anchors = note.get("anchors", [])
    if note.get("see") == block["id"]:
        refs.error(f"{path}.see", "names the note's own figure", "anchor the pane instead")
    evidence = refs.see_captured(note, f"{path}.see")
    # A wrong pane index is reported once. An anchor without one finds its
    # pane when resolved, and the resolved form is checked again.
    undecided = any("pane" not in anchor for anchor in anchors)
    for j, anchor in enumerate(anchors):
        where = f"{path}.anchors[{j}]"
        if not _check_anchor_fields(anchor, where, refs) or "pane" not in anchor:
            continue
        index = anchor["pane"]
        if index >= len(panes):
            refs.error(f"{where}.pane", f"no pane {index}; the figure has {len(panes)}")
            undecided = True
            continue
        pane = panes[index]
        if "node" in anchor:
            _check_node_anchor(anchor, where, pane, nodes[index], refs)
        elif pane["kind"] == "diagram":
            refs.error(where, "line anchors cannot target a diagram pane; use 'node'")
        else:
            evidence = evidence or refs.has_command(pane)
            if refs.resolved and anchor["start"] > anchor["end"]:
                refs.error(where, "start is after end")
            elif refs.resolved and not {anchor["start"], anchor["end"]} <= shown[index]:
                refs.error(where, "the pane does not show these lines")
    if note.get("status") == "verified" and not (evidence or undecided):
        refs.unverified(f"{path}.status")


def _check_anchor_fields(anchor: dict, where: str, refs: _References) -> bool:
    """Check that an anchor names either a node or lines. The schema allows
    the fields of both."""
    is_node = "node" in anchor
    if "frame" in anchor and not is_node:
        refs.error(f"{where}.frame", "frame applies only to diagram node anchors")
        return False
    if refs.resolved:
        has_start, has_end = "start" in anchor, "end" in anchor
        if is_node == (has_start and has_end) or (not is_node and has_start != has_end):
            refs.error(where, "anchor must specify either 'node' or 'start' and 'end'")
            return False
    elif is_node and ("from" in anchor or "to" in anchor):
        refs.error(where, "node anchor cannot also set 'from' or 'to'")
        return False
    elif not is_node and "from" not in anchor:
        refs.error(where, "anchor must specify 'from' or 'node'")
        return False
    return True


def _check_node_anchor(
    anchor: dict, where: str, pane: dict, nodes: set[str] | list[set[str]] | None, refs: _References
) -> None:
    index, node = anchor["pane"], anchor["node"]
    if pane["kind"] != "diagram":
        refs.error(f"{where}.node", "node anchors apply only to diagram panes")
    elif isinstance(nodes, list):
        frame = anchor.get("frame", 0)
        if not 0 <= frame < len(nodes):
            refs.error(f"{where}.frame", f"no frame {frame}; pane {index} has {len(nodes)} frames")
        elif node not in nodes[frame]:
            refs.error(f"{where}.node", f"unknown node {node!r} in pane {index} frame {frame}")
    elif "frame" in anchor:
        refs.error(f"{where}.frame", f"pane {index} is not a framed diagram")
    elif node not in nodes:
        refs.error(f"{where}.node", f"unknown node {node!r} in pane {index}")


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
    for name, text in doc["summary"].items():
        placeholder(f"summary.{name}", text)
        markdown(f"summary.{name}", text)
        budget(f"summary.{name}", text, "summary line")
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
                        wide = BUDGETS[
                            "ranks left to right beside a pane"
                            if is_multi_col
                            else "ranks left to right"
                        ]
                        if gdir == "TB" and depth > BUDGETS["ranks top to bottom"]:
                            warn(
                                f"{gpath}.direction",
                                f"TB diagram{tag} is {depth} ranks tall and may scroll vertically",
                                f"condense into at most {BUDGETS['ranks top to bottom']} ranks, "
                                "or split the figure",
                                fig_ctx,
                            )
                        elif gdir == "LR" and depth > wide:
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


def check_resolved_style(resolved: dict) -> list[Problem]:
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
            guess = langs.by_content([row["text"] for row in rows])
            if guess:
                lang, what = guess
                warn(
                    f"{path}.panes[{i}].lang",
                    f"capture looks like {what} without syntax highlighting",
                    f"set lang: '{lang}'",
                    f"{fig_ctx}, {pane['path']}",
                )
    return problems


def check_source(doc, base: Path) -> list[Problem]:
    """Check a source document and its capture files, without a repository."""
    problems = check_shape(SOURCE, doc, resolved=False)
    if errors(problems):
        return problems
    return problems + _check_captures(doc, base) + _check_style(doc)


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
    problems = check_shape(OLD_SOURCE, stored["source"], resolved=False, prefix="source")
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
