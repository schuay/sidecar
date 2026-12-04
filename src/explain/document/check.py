# Copyright 2026 The explain developers
# SPDX-License-Identifier: MIT

"""Checks on documents, from cheap to thorough.

- check_source: the document and its capture files. No repository, no
  network; fast enough to run after every edit.
- check_repo: also resolves every reference against a checkout, and checks
  the result against what the server accepts.
- check_push: what the server accepts.

Errors make a document unusable. Warnings point at things that read badly
or break easily; the document still builds.
"""

from __future__ import annotations

import difflib
import re
from pathlib import Path

from .resolve import ResolveError, capture_path, diagnose, iter_panes
from .schema import (
    MAX_CAPTURE_BYTES,
    MAX_CAPTURES,
    MAX_ROWS,
    PUSH,
    RESOLVED,
    SOURCE,
    Problem,
    validate,
)

# Verbosity budgets, in characters or counts. Exceeding one is a warning:
# walkthroughs read best when each piece is short.
BUDGETS = {
    "lede": 400,
    "part": 160,
    "prose": 600,
    "note": 240,
    "risk": 400,
    "notes per figure": 7,
}
CAPTURE_PART_RE = re.compile(r"^[A-Za-z0-9._-]+$")


def errors(problems: list[Problem]) -> list[Problem]:
    return [p for p in problems if p.severity == "error"]


def _at(prefix: str, path: str) -> str:
    return f"{prefix}.{path}" if prefix else path


def walk_blocks(doc: dict):
    """Yield (path, block) for every block, including those in asides."""

    def walk(blocks, path):
        for i, block in enumerate(blocks):
            where = f"{path}[{i}]"
            yield where, block
            if block["type"] == "aside":
                yield from walk(block["blocks"], f"{where}.blocks")

    for i, section in enumerate(doc["sections"]):
        yield from walk(section["blocks"], f"sections[{i}].blocks")


def valid_capture_name(name: str) -> bool:
    """A capture file name is a relative path inside the document folder."""
    if not isinstance(name, str) or not 0 < len(name) <= 200:
        return False
    parts = name.split("/")
    return all(CAPTURE_PART_RE.match(p) and p not in (".", "..") for p in parts)


def check_references(doc: dict, resolved: bool, prefix: str = "") -> list[Problem]:
    """Check what the schema cannot express: unique ids, links between
    parts of the document, and anchor pane indexes. Assumes a valid shape."""
    problems = []

    def error(path, message, hint=""):
        problems.append(Problem("error", _at(prefix, path), message, hint))

    ids: dict[str, str] = {}

    def claim(value, path):
        if value in ids:
            error(path, f"id {value!r} is also used at {ids[value]}", "ids must be unique")
        else:
            ids[value] = path

    for i, section in enumerate(doc["sections"]):
        claim(section["id"], f"sections[{i}].id")
    blocks = list(walk_blocks(doc))
    for path, block in blocks:
        if block["type"] == "figure":
            claim(block["id"], f"{path}.id")

    def target(value, path):
        if value not in ids:
            close = difflib.get_close_matches(value, list(ids), n=1)
            hint = f"did you mean {close[0]!r}?" if close else ""
            error(path, f"no section or figure with id {value!r}", hint)

    for i, part in enumerate(doc.get("parts", [])):
        target(part["to"], f"parts[{i}].to")

    rows = 0
    for path, block in blocks:
        if block["type"] == "risks":
            for i, item in enumerate(block["items"]):
                if "see" in item:
                    target(item["see"], f"{path}.items[{i}].see")
        if block["type"] != "figure":
            continue
        panes = block["panes"]
        for i, note in enumerate(block.get("notes", [])):
            for j, anchor in enumerate(note.get("anchors", [])):
                where = f"{path}.notes[{i}].anchors[{j}]"
                if anchor["pane"] >= len(panes):
                    error(f"{where}.pane", f"no pane {anchor['pane']}; the figure has {len(panes)}")
                elif resolved and anchor["start"] > anchor["end"]:
                    error(where, "start is after end")
        if resolved:
            for i, pane in enumerate(panes):
                for j, segment in enumerate(pane["segments"]):
                    rows += len(segment["rows"])
                    if segment["start"] > segment["end"]:
                        error(f"{path}.panes[{i}].segments[{j}]", "start is after end")
    if rows > MAX_ROWS:
        error("sections", f"{rows} code rows; at most {MAX_ROWS} are accepted")
    return problems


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
    for path, pane in iter_panes(doc):
        if pane["kind"] != "capture":
            continue
        name, where = pane["file"], f"{path}.file"
        if not valid_capture_name(name):
            problems.append(
                Problem(
                    "error",
                    where,
                    "expected a relative path inside the document folder",
                    "letters, digits, '.', '_', '-' and '/'",
                )
            )
            continue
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

    def warn(path, message, hint=""):
        problems.append(Problem("warning", path, message, hint))

    def budget(path, text, name):
        if len(text) > BUDGETS[name]:
            warn(path, f"{len(text)} characters; the budget is {BUDGETS[name]}", "shorten it")

    def placeholder(path, text):
        if text.lstrip().upper().startswith("TODO"):
            warn(path, "placeholder text")

    placeholder("title", doc["title"])
    placeholder("lede", doc["lede"])
    budget("lede", doc["lede"], "lede")
    for i, part in enumerate(doc.get("parts", [])):
        budget(f"parts[{i}].text", part["text"], "part")
    for i, section in enumerate(doc["sections"]):
        placeholder(f"sections[{i}].title", section["title"])

    for path, block in walk_blocks(doc):
        kind = block["type"]
        if kind == "prose":
            placeholder(f"{path}.md", block["md"])
            budget(f"{path}.md", block["md"], "prose")
        elif kind == "figure":
            notes = block.get("notes", [])
            if len(notes) > BUDGETS["notes per figure"]:
                warn(
                    f"{path}.notes",
                    f"{len(notes)} notes; the budget is {BUDGETS['notes per figure']}",
                    "split the figure",
                )
            for i, note in enumerate(notes):
                budget(f"{path}.notes[{i}].text", note["text"], "note")
                if not note.get("anchors"):
                    warn(f"{path}.notes[{i}]", "no anchors", "anchor it to the lines it explains")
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
        doc = {**doc, "change": {**doc["change"], "commit": commit}}
    resolved, found = diagnose(doc, base, repo)
    problems += found
    if resolved is not None:
        problems += check_shape(RESOLVED, resolved, resolved=True)
    return problems, (None if errors(problems) else resolved)


def check_push(payload, key: tuple[str, str, str]) -> list[Problem]:
    """Check a payload pushed to the document `key`, (project, change,
    patchset). Returns errors only."""
    problems: list[Problem] = []
    validate(PUSH, payload, "", problems)
    if problems:
        return problems
    problems += check_references(payload["resolved"], resolved=True, prefix="resolved")
    source_problems = check_shape(SOURCE, payload["source"], resolved=False, prefix="source")
    problems += source_problems
    if source_problems:
        return problems
    if "repo" in payload["source"]["change"]:
        problems.append(Problem("error", "source.change.repo", "local paths must not be pushed"))
    # A document describes one patchset of one change.
    for form in ("source", "resolved"):
        change = payload[form]["change"]
        for field, expected in (("number", key[1]), ("patchset", key[2])):
            if str(change[field]) != expected:
                problems.append(
                    Problem(
                        "error",
                        f"{form}.change.{field}",
                        f"is {change[field]}, but the document is {'/'.join(key)}",
                    )
                )
    for name, text in payload.get("captures", {}).items():
        where = f"captures[{name!r}]"
        if not valid_capture_name(name):
            problems.append(Problem("error", where, "bad file name"))
        elif len(text.encode()) > MAX_CAPTURE_BYTES:
            problems.append(Problem("error", where, f"more than {MAX_CAPTURE_BYTES} bytes"))
    return problems
