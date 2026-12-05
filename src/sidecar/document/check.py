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
        # Validate diagram panes (unique node ids and valid edges).
        diagram_nodes: list[set[str]] = []
        for i, pane in enumerate(panes):
            if pane["kind"] != "diagram":
                diagram_nodes.append(set())
                continue
            seen_nodes: set[str] = set()
            for j, node in enumerate(pane["nodes"]):
                nid = node["id"]
                if nid in seen_nodes:
                    error(f"{path}.panes[{i}].nodes[{j}].id", f"duplicate node id {nid!r}")
                seen_nodes.add(nid)
            for j, edge in enumerate(pane.get("edges", [])):
                for end in ("from", "to"):
                    if edge[end] not in seen_nodes:
                        error(
                            f"{path}.panes[{i}].edges[{j}].{end}",
                            f"unknown node {edge[end]!r}",
                        )
            diagram_nodes.append(seen_nodes)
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
                        elif note_anchor["node"] not in diagram_nodes[pidx]:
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

    diff = has_diff(doc.get("anchor") or {})

    placeholder("title", doc["title"])
    placeholder("lede", doc["lede"])
    for i, part in enumerate(doc.get("parts", [])):
        budget(f"parts[{i}].text", part["text"], "part")
    for i, section in enumerate(doc["sections"]):
        placeholder(f"sections[{i}].title", section["title"])

    for path, block in walk_blocks(doc):
        kind = block["type"]
        if kind == "prose":
            placeholder(f"{path}.md", block["md"])
        elif kind == "figure":
            fig_ctx = f"#{block['id']}"
            for i, pane in enumerate(block["panes"]):
                if pane["kind"] == "source" and pane.get("removed") and not diff:
                    warn(
                        f"{path}.panes[{i}].removed",
                        "removed has no effect without a diff base",
                        "set anchor.base or anchor.gerrit, or drop removed",
                        f"{fig_ctx}, {pane['path']}",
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
                if "see" not in item:
                    warn(f"{path}.items[{i}]", "no evidence link", "set see to a figure id")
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
    return _check_capture_set(stored["source"], stored["captures"])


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
