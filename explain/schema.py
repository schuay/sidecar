"""Validation of pushed walkthroughs.

A push comes from an agent that read arbitrary code, so the server treats it
as untrusted: only documents with the shape the viewer expects are stored,
with bounded sizes, and every link must be https.
"""

from __future__ import annotations

import re

SLUG_RE = re.compile(r"^[a-z][a-z0-9-]{0,63}$")
ROLES = {"core", "support", "mechanical", "test"}
STATUSES = {"verified", "unverified", "review"}
LEVELS = {"high", "medium", "low"}
LANGS = {"", "cpp", "js", "maglev"}
ROW_KINDS = {"ctx", "add", "del"}
MAX_ROWS = 20000
MAX_CAPTURES = 64
MAX_CAPTURE_BYTES = 512 * 1024


class Checker:
    def __init__(self):
        self.errors: list[str] = []
        self.rows = 0

    def fail(self, path: str, message: str) -> None:
        if len(self.errors) < 20:
            self.errors.append(f"{path}: {message}")

    def obj(self, value, path: str) -> dict:
        if isinstance(value, dict):
            return value
        self.fail(path, "expected an object")
        return {}

    def items(self, value, path: str, limit: int, least: int = 0) -> list:
        if not isinstance(value, list):
            self.fail(path, "expected a list")
            return []
        if not least <= len(value) <= limit:
            self.fail(path, f"expected {least} to {limit} items")
            return []
        return value

    def text(self, parent: dict, key: str, path: str, limit: int,
             required: bool = True) -> None:
        value = parent.get(key)
        if value is None and not required:
            return
        if not isinstance(value, str) or len(value) > limit:
            self.fail(f"{path}.{key}", f"expected text of at most {limit} chars")

    def integer(self, parent: dict, key: str, path: str,
                required: bool = True) -> None:
        value = parent.get(key)
        if value is None and not required:
            return
        if type(value) is not int or not 0 <= value < 10**9:
            self.fail(f"{path}.{key}", "expected a non-negative integer")

    def choice(self, parent: dict, key: str, path: str, allowed: set,
               required: bool = True) -> None:
        value = parent.get(key)
        if value is None and not required:
            return
        if not isinstance(value, str) or value not in allowed:
            self.fail(f"{path}.{key}", f"expected one of {sorted(allowed)}")

    def slug(self, parent: dict, key: str, path: str,
             required: bool = True) -> None:
        value = parent.get(key)
        if value is None and not required:
            return
        if not isinstance(value, str) or not SLUG_RE.match(value):
            self.fail(f"{path}.{key}", "expected a lowercase slug")

    def link(self, parent: dict, key: str, path: str,
             required: bool = True) -> None:
        value = parent.get(key)
        if value is None and not required:
            return
        ok = (isinstance(value, str) and len(value) <= 600
              and value.startswith("https://")
              and not re.search(r"[\s\"'<>\\]", value))
        if not ok:
            self.fail(f"{path}.{key}", "expected an https link")


def _check_pane(c: Checker, pane, path: str) -> None:
    pane = c.obj(pane, path)
    c.choice(pane, "kind", path, {"source", "capture"})
    c.choice(pane, "lang", path, LANGS)
    c.text(pane, "path", path, 300)
    c.text(pane, "label", path, 60, required=False)
    c.text(pane, "rev", path, 20, required=False)
    c.text(pane, "command", path, 600, required=False)
    c.link(pane, "link", path, required=pane.get("kind") == "source")
    for i, segment in enumerate(c.items(pane.get("segments"), f"{path}.segments", 12, 1)):
        where = f"{path}.segments[{i}]"
        segment = c.obj(segment, where)
        c.integer(segment, "start", where)
        c.integer(segment, "end", where)
        rows = c.items(segment.get("rows"), f"{where}.rows", 2000, 1)
        c.rows += len(rows)
        for j, row in enumerate(rows):
            row_path = f"{where}.rows[{j}]"
            row = c.obj(row, row_path)
            c.choice(row, "t", row_path, ROW_KINDS)
            c.text(row, "text", row_path, 2000)
            c.integer(row, "n", row_path, required=row.get("t") != "del")


def _check_figure(c: Checker, figure: dict, path: str) -> None:
    c.slug(figure, "id", path)
    c.text(figure, "title", path, 200, required=False)
    c.text(figure, "caption", path, 300, required=False)
    panes = c.items(figure.get("panes"), f"{path}.panes", 3, 1)
    for i, pane in enumerate(panes):
        _check_pane(c, pane, f"{path}.panes[{i}]")
    for i, note in enumerate(c.items(figure.get("notes", []), f"{path}.notes", 12)):
        where = f"{path}.notes[{i}]"
        note = c.obj(note, where)
        c.text(note, "text", where, 1000)
        c.choice(note, "status", where, STATUSES, required=False)
        for j, anchor in enumerate(c.items(note.get("anchors", []), f"{where}.anchors", 8)):
            anchor_path = f"{where}.anchors[{j}]"
            anchor = c.obj(anchor, anchor_path)
            c.integer(anchor, "start", anchor_path)
            c.integer(anchor, "end", anchor_path)
            pane = anchor.get("pane")
            if type(pane) is not int or not 0 <= pane < len(panes):
                c.fail(f"{anchor_path}.pane", "expected a pane index")


def _check_blocks(c: Checker, blocks, path: str, depth: int = 0) -> None:
    for i, block in enumerate(c.items(blocks, path, 60)):
        where = f"{path}[{i}]"
        block = c.obj(block, where)
        kind = block.get("type")
        if kind == "prose":
            c.text(block, "md", where, 5000)
        elif kind == "figure":
            _check_figure(c, block, where)
        elif kind == "aside" and depth == 0:
            c.text(block, "title", where, 200)
            _check_blocks(c, block.get("blocks"), f"{where}.blocks", depth + 1)
        elif kind == "risks":
            for j, item in enumerate(c.items(block.get("items"), f"{where}.items", 20)):
                item_path = f"{where}.items[{j}]"
                item = c.obj(item, item_path)
                c.choice(item, "level", item_path, LEVELS)
                c.choice(item, "status", item_path, STATUSES, required=False)
                c.text(item, "title", item_path, 200)
                c.text(item, "md", item_path, 2000)
                c.slug(item, "see", item_path, required=False)
        elif kind == "skim":
            for j, item in enumerate(c.items(block.get("items"), f"{where}.items", 100)):
                item_path = f"{where}.items[{j}]"
                item = c.obj(item, item_path)
                c.text(item, "path", item_path, 300)
                c.text(item, "md", item_path, 1000)
        else:
            c.fail(f"{where}.type", f"unsupported block type {kind!r}")


def _check_resolved(c: Checker, doc) -> None:
    doc = c.obj(doc, "resolved")
    c.text(doc, "title", "resolved", 200)
    c.text(doc, "lede", "resolved", 1000)

    change = c.obj(doc.get("change"), "resolved.change")
    c.integer(change, "number", "resolved.change")
    c.integer(change, "patchset", "resolved.change")
    c.text(change, "component", "resolved.change", 60)
    c.text(change, "owner", "resolved.change", 100)
    c.link(change, "link", "resolved.change")
    if "repo" in change:
        c.fail("resolved.change.repo", "local paths must not be pushed")

    for i, part in enumerate(c.items(doc.get("parts", []), "resolved.parts", 6)):
        where = f"resolved.parts[{i}]"
        part = c.obj(part, where)
        c.text(part, "n", where, 4)
        c.text(part, "title", where, 100)
        c.text(part, "text", where, 400)
        c.slug(part, "to", where)

    for i, entry in enumerate(c.items(doc.get("files"), "resolved.files", 500)):
        where = f"resolved.files[{i}]"
        entry = c.obj(entry, where)
        c.text(entry, "path", where, 300)
        c.integer(entry, "added", where)
        c.integer(entry, "removed", where)
        c.choice(entry, "role", where, ROLES, required=False)
        c.text(entry, "note", where, 300, required=False)
        c.link(entry, "link", where)

    for i, section in enumerate(c.items(doc.get("sections"), "resolved.sections", 40, 1)):
        where = f"resolved.sections[{i}]"
        section = c.obj(section, where)
        c.slug(section, "id", where)
        c.text(section, "kicker", where, 40)
        c.text(section, "title", where, 200)
        _check_blocks(c, section.get("blocks"), f"{where}.blocks")

    if c.rows > MAX_ROWS:
        c.fail("resolved", f"more than {MAX_ROWS} code rows")


def validate_push(payload) -> list[str]:
    """Return the problems with a pushed payload; empty when acceptable."""
    c = Checker()
    payload = c.obj(payload, "payload")
    _check_resolved(c, payload.get("resolved"))

    c.obj(payload.get("source"), "source")
    captures = c.obj(payload.get("captures", {}), "captures")
    if len(captures) > MAX_CAPTURES:
        c.fail("captures", f"more than {MAX_CAPTURES} files")
    for name, text in captures.items():
        relative = (isinstance(name, str) and len(name) <= 200
                    and not name.startswith("/")
                    and ".." not in name.split("/") and "\\" not in name)
        if not relative:
            c.fail("captures", f"bad file name {name!r}")
        elif not isinstance(text, str) or len(text.encode()) > MAX_CAPTURE_BYTES:
            c.fail(f"captures[{name!r}]", "expected text within the size limit")
    return c.errors
