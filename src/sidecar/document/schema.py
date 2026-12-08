# SPDX-License-Identifier: MIT

"""The shape of a walkthrough document, declared once.

Two forms share most of it: the source form an author writes, which refers to
code by landmarks, and the resolved form consumers render, which carries the
text. The client check, the server check and the JSON Schema export are all
derived from the specs built here.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

from ..errors import Problem

SCHEMA_VERSION = 1

DOC_ID_RE = re.compile(r"^[a-z0-9]{8,24}$")


ROLES = ("core", "support", "mechanical", "test")
STATUSES = ("verified", "unverified", "review")
LEVELS = ("high", "medium", "low")
METRIC_TONES = ("good", "bad", "neutral")
TABLE_TONES = ("default", "good", "bad", "warn", "muted")
MAX_TABLE_COLS = 8
MAX_TABLE_ROWS = 40
DIAGRAM_DIRECTIONS = ("TB", "LR")
DIAGRAM_TONES = ("default", "accent", "good", "warn", "muted")
DIAGRAM_EDGE_STYLES = ("solid", "dashed")
MAX_DIAGRAM_NODES = 16
MAX_DIAGRAM_EDGES = 24
MAX_DIAGRAM_FRAMES = 6
LANGS = ("", "cpp", "js", "ts", "py", "rs", "go", "sh", "asm", "maglev", "ir", "diff")
MAX_INT = 10**9 - 1
# Terminal colors a capture may show, and the weights; see ansi.py.
ANSI_COLORS = ("black", "red", "green", "yellow", "blue", "magenta", "cyan", "white")
STYLES = (*ANSI_COLORS, "bold", "dim")
# How a figure places its panes: side by side, or one under another with
# each pane's notes beside it. Columns run out of width; a stack does not.
LAYOUTS = ("columns", "stack")
MAX_PANES = {"columns": 3, "stack": 8}
# The most texts a landmark list holds, and the longest text.
MAX_LANDMARK_STEPS = 8
MAX_LANDMARK_TEXT = 300
MAX_RANGES = 12
MAX_GAP_CONTEXT = 40
# A file's outline in the change map: marks beside a condensed diff. A label
# has one line beside the code, so its text is short.
MAX_MARKS = 12
MAX_MARK_TEXT = 80
# The page's opening: what the change does, why, and how, a line each.
SUMMARY_FIELDS = ("what", "why", "how")
MAX_SUMMARY_TEXT = 300
MAX_ROWS = 20000
MAX_CAPTURES = 64
MAX_CAPTURE_BYTES = 512 * 1024
# The shell line that reproduces a capture, as the resolved form shows it.
MAX_COMMAND = 2000
# Sizes that layout needs kept small: notes sit beside the code, and a
# diagram scrolls past its ranks. Exceeding one is a warning. Prose has no
# budget; its limit caps it.
BUDGETS = {
    "summary line": 200,
    "note": 240,
    "risk": 400,
    "notes per figure": 7,
    "lines per pane": 80,
    "marks per file": 8,
    "lines per outline": 60,
    "ranks top to bottom": 5,
    "ranks left to right": 4,
    "ranks left to right beside a pane": 3,
}


@dataclass(frozen=True)
class Const:
    """An exact JSON scalar value (e.g. schema version)."""

    value: int | str


@dataclass(frozen=True)
class Text:
    limit: int


@dataclass(frozen=True)
class Int:
    minimum: int = 0


@dataclass(frozen=True)
class Bool:
    pass


@dataclass(frozen=True)
class Choice:
    options: tuple[str, ...]


@dataclass(frozen=True)
class Pattern:
    """Text that `regex` matches in full. The regex is exported to JSON
    Schema, so it must mean the same in ECMAScript."""

    regex: re.Pattern
    limit: int
    expected: str
    hint: str = ""


@dataclass(frozen=True)
class Landmark:
    """A line number, text that the line must contain, or a list of texts
    searched one after another (see landmarks.py)."""


@dataclass(frozen=True)
class Any:
    """Any JSON value. For data the server stores but never interprets."""


@dataclass(frozen=True)
class Items:
    item: object
    limit: int
    least: int = 0


@dataclass(frozen=True)
class Map:
    """An object with free-form keys."""

    value: object
    limit: int
    key: object = Text(300)


@dataclass(frozen=True)
class Obj:
    required: dict = field(default_factory=dict)
    optional: dict = field(default_factory=dict)

    @property
    def fields(self) -> dict:
        return {**self.required, **self.optional}


@dataclass(frozen=True)
class Tagged:
    """One of several objects, told apart by the value of `key`."""

    key: str
    variants: dict


# A section or figure id: a DOM id and link target.
ID = Pattern(
    re.compile(r"^[a-z][a-z0-9-]{0,63}$"), 64, "an id of lowercase letters, digits and dashes"
)
NODE_ID = Pattern(
    re.compile(r"^[A-Za-z][A-Za-z0-9_-]{0,31}$"),
    32,
    "a node id of letters, digits, '_' and '-'",
)
LINK = Pattern(re.compile("^https://[^\\s\"'<>\\\\]*$"), 600, "an https link")
# Passed to git: no leading '-' (an option), no whitespace or ':', no '..'
# (a range).
GIT_REV = Pattern(
    re.compile(r"^(?!.*\.\.)[A-Za-z0-9][A-Za-z0-9._/^~@{}-]{0,63}$"), 64, "a git revision"
)
# Text a line must contain, or with a leading '^' start with: one line, at
# most 300 characters besides the '^', and not '^' alone.
LANDMARK_TEXT = Pattern(
    re.compile(rf"^(?!\^$)\^?[^\n\r]{{1,{MAX_LANDMARK_TEXT}}}$"),
    MAX_LANDMARK_TEXT + 1,
    "text to find",
)
# A full SHA-1 or SHA-256 commit hash, as git prints it.
COMMIT_HASH = Pattern(
    re.compile(r"^[0-9a-f]{40}(?:[0-9a-f]{24})?$"),
    64,
    "a full commit hash",
    "pin it with `git rev-parse`",
)
# Relative, without '.' or '..' parts, empty parts, backslash or NUL.
SOURCE_PATH = Pattern(
    re.compile(r"^(?!(?:.*/)?\.\.?(?:/|$))[^/\\\x00]+(?:/[^/\\\x00]+)*$"),
    300,
    "a relative path without '..'",
    "set anchor.root or pass --root for files outside the folder",
)
# `pull` writes these names to disk. No part may start with a dot: names like
# .git/config would let a pushed document configure tools that later run in
# that folder.
CAPTURE_DIR = "captures"
CAPTURE_NAME = Pattern(
    re.compile(rf"^{CAPTURE_DIR}(?:/[A-Za-z0-9_-][A-Za-z0-9._-]{{0,99}})+$"),
    200,
    f"{CAPTURE_DIR}/<name>",
    "letters, digits, '.', '_', '-'; no part may start with '.'",
)
HOST = Pattern(re.compile(r"^(?!.*\.\.)[A-Za-z0-9.-]+(?::[0-9]{1,5})?$"), 200, "a host name")
GERRIT_PROJECT = Pattern(
    re.compile(r"^(?!(?:.*/)?\.\.?(?:/|$))[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*$"),
    200,
    "a Gerrit project name",
)


# How a capture file was made: the argument list and the directory it ran
# in. An entry without a command is a file the author wrote, such as the
# example a run takes as input.
CAPTURE_ENTRY = Obj({}, {"command": Items(Text(1000), 64, 1), "cwd": Text(300)})


def _diagram_pane() -> Obj:
    node = Obj(
        {"id": NODE_ID, "label": Text(80)},
        {"sub": Text(120), "tone": Choice(DIAGRAM_TONES), "group": Text(40)},
    )
    edge = Obj(
        {"from": NODE_ID, "to": NODE_ID},
        {"label": Text(60), "style": Choice(DIAGRAM_EDGE_STYLES)},
    )
    frame = Obj(
        {"nodes": Items(node, MAX_DIAGRAM_NODES, 1)},
        {
            "label": Text(40),
            "direction": Choice(DIAGRAM_DIRECTIONS),
            "edges": Items(edge, MAX_DIAGRAM_EDGES),
        },
    )
    return Obj(
        {},
        {
            "label": Text(60),
            "direction": Choice(DIAGRAM_DIRECTIONS),
            "nodes": Items(node, MAX_DIAGRAM_NODES, 1),
            "edges": Items(edge, MAX_DIAGRAM_EDGES),
            "frames": Items(frame, MAX_DIAGRAM_FRAMES, 2),
        },
    )


def _segments(limit: int) -> Items:
    """The lines a resolved pane shows: runs of rows, in file order."""
    # Colored runs of a captured line, as offsets into its text.
    style = Items(Obj({"start": Int(), "end": Int(), "style": Items(Choice(STYLES), 2, 1)}), 200)
    row = Tagged(
        "t",
        {
            "ctx": Obj({"n": Int(), "text": Text(2000)}, {"style": style}),
            "add": Obj({"n": Int(), "text": Text(2000)}, {"style": style}),
            "del": Obj({"text": Text(2000)}, {"n": Int(), "style": style}),
        },
    )
    segment = Obj(
        {
            "start": Int(),
            "end": Int(),
            "rows": Items(row, 2000, 1),
        },
        {
            # Optional collapsed lines filling a small gap before this segment.
            "gap_before": Items(row, MAX_GAP_CONTEXT, 1),
        },
    )
    return Items(segment, limit, 1)


def _outline(resolved: bool) -> Obj | Items:
    """A file's marks: a region of lines, or one line, and what it does."""
    if resolved:
        mark = Obj({"start": Int(), "end": Int(), "text": Text(MAX_MARK_TEXT)})
        return Obj(
            {
                "lang": Choice(LANGS),
                # A long region shows its first and last lines only.
                "segments": _segments(2 * MAX_MARKS),
                "marks": Items(mark, MAX_MARKS, 1),
            },
            {"rev": Text(20)},
        )
    mark = Obj({"from": Landmark(), "text": Text(MAX_MARK_TEXT)}, {"to": Landmark()})
    return Items(mark, MAX_MARKS, 1)


def _pane(resolved: bool) -> Tagged:
    diagram = _diagram_pane()
    if resolved:
        body = {"path": Text(300), "lang": Choice(LANGS), "segments": _segments(MAX_RANGES)}
        optional = {"label": Text(60), "command": Text(MAX_COMMAND)}
        return Tagged(
            "kind",
            {
                "source": Obj(body, {**optional, "link": LINK, "rev": Text(20)}),
                "capture": Obj(body, optional),
                "diagram": diagram,
            },
        )
    ranges = Items(Items(Landmark(), 2, 1), MAX_RANGES, 1)
    shared = {"label": Text(60), "lang": Choice(LANGS)}
    return Tagged(
        "kind",
        {
            "source": Obj(
                {"path": SOURCE_PATH, "ranges": ranges},
                {**shared, "removed": Bool(), "rev": GIT_REV},
            ),
            "capture": Obj({"file": CAPTURE_NAME, "ranges": ranges}, shared),
            "diagram": diagram,
        },
    )


def _blocks(resolved: bool, nested: bool = False) -> Items:
    anchor = (
        Obj({"pane": Int()}, {"start": Int(), "end": Int(), "node": NODE_ID, "frame": Int()})
        if resolved
        else Obj(
            {},
            {"pane": Int(), "from": Landmark(), "to": Landmark(), "node": NODE_ID, "frame": Int()},
        )
    )
    note = Obj(
        {"text": Text(1000)},
        {"status": Choice(STATUSES), "anchors": Items(anchor, 8), "see": ID},
    )
    metric_optional = {"detail": Text(160), "tone": Choice(METRIC_TONES)}
    if not resolved:
        metric_optional["match"] = Text(120)
    variants = {
        "prose": Obj({"md": Text(5000)}),
        "figure": Obj(
            {"id": ID, "panes": Items(_pane(resolved), max(MAX_PANES.values()), 1)},
            {
                "title": Text(200),
                "caption": Text(300),
                "layout": Choice(LAYOUTS),
                "compare": Bool(),
                "notes": Items(note, 12),
            },
        ),
        "metrics": Obj(
            {
                "items": Items(
                    Obj({"label": Text(80), "value": Text(40), "see": ID}, metric_optional),
                    8,
                    1,
                )
            }
        ),
        "risks": Obj(
            {
                "items": Items(
                    Obj(
                        {"level": Choice(LEVELS), "title": Text(200), "md": Text(2000)},
                        {"status": Choice(STATUSES), "see": ID},
                    ),
                    20,
                )
            }
        ),
        "table": Obj(
            {
                "columns": Items(Text(60), MAX_TABLE_COLS, 2),
                "rows": Items(
                    Obj(
                        {"cells": Items(Text(300), MAX_TABLE_COLS, 1)},
                        {"tone": Choice(TABLE_TONES), "see": ID},
                    ),
                    MAX_TABLE_ROWS,
                    1,
                ),
            },
            {"title": Text(200), "caption": Text(300), "see": ID},
        ),
        "skim": Obj({"items": Items(Obj({"path": Text(300), "md": Text(1000)}), 100)}),
    }
    if not nested:
        variants["aside"] = Obj({"title": Text(200), "blocks": _blocks(resolved, nested=True)})
    return Items(Tagged("type", variants), 60)


def document_spec(resolved: bool, old: bool = False) -> Obj:
    """The source or the resolved form. With `old`, the form of a document
    stored before `summary` replaced `lede`, which may carry either."""
    about = {"component": Text(60), "owner": Text(100)}
    role = {"role": Choice(ROLES), "note": Text(300), "outline": _outline(resolved)}
    if resolved:
        anchor_spec = Obj(
            {},
            {"commit": Text(64), "base": Text(64), "label": Text(120), "link": LINK, **about},
        )
        files = Items(
            Obj({"path": Text(300), "added": Int(), "removed": Int()}, {**role, "link": LINK}),
            500,
        )
    else:
        gerrit = Obj(
            {
                "host": HOST,
                "project": GERRIT_PROJECT,
                "number": Int(minimum=1),
                "patchset": Int(minimum=1),
            }
        )
        anchor_spec = Obj(
            {},
            {
                "root": Text(1000),
                "commit": GIT_REV,
                "base": GIT_REV,
                "gerrit": gerrit,
                **about,
            },
        )
        files = Map(Obj({}, role), 500)
    captures = Map(CAPTURE_ENTRY, MAX_CAPTURES, CAPTURE_NAME)
    section = Obj(
        {
            "id": ID,
            "kicker": Text(40),
            "title": Text(200),
            "blocks": _blocks(resolved),
        }
    )
    summary = {"summary": Obj({name: Text(MAX_SUMMARY_TEXT) for name in SUMMARY_FIELDS})}
    return Obj(
        {
            "version": Const(SCHEMA_VERSION),
            "title": Text(200),
            **({} if old else summary),
            "sections": Items(section, 40, 1),
        },
        {
            **({**summary, "lede": Text(1000)} if old else {}),
            "anchor": anchor_spec,
            # No longer shown; accepted so that older documents still load.
            # TODO: remove after 2026-12-31.
            "parts": Any(),
            "files": files,
            **({} if resolved else {"captures": captures}),
        },
    )


SOURCE = document_spec(resolved=False)
RESOLVED = document_spec(resolved=True)
# What is read back from a server, where older documents remain. A push
# takes the current form only.
OLD_SOURCE = document_spec(resolved=False, old=True)
OLD_RESOLVED = document_spec(resolved=True, old=True)
CAPTURES = Map(Text(MAX_CAPTURE_BYTES), MAX_CAPTURES, CAPTURE_NAME)
# What a client pushes; `source` is checked against SOURCE separately.
PUSH = Obj({"source": Any(), "resolved": RESOLVED}, {"captures": CAPTURES, "ttl": Int(minimum=1)})
# A stored revision as the API returns it.
STORED = Obj(
    {"meta": Any(), "source": Any(), "captures": CAPTURES},
    {"resolved": Any(), "revisions": Any()},
)


def max_panes(figure: dict) -> int:
    """How many panes a figure may have, which depends on its layout."""
    return MAX_PANES[figure.get("layout", "columns")]


def has_diff(anchor: dict) -> bool:
    """Whether an anchor compares two commits, so that lines are marked."""
    return bool(anchor.get("commit") and (anchor.get("base") or anchor.get("gerrit")))


def walk_blocks(doc: dict):
    """Yield (path, block) for every block of a source or resolved document,
    including those in asides."""

    def walk(blocks, path):
        for i, block in enumerate(blocks):
            where = f"{path}[{i}]"
            yield where, block
            if block["type"] == "aside":
                yield from walk(block["blocks"], f"{where}.blocks")

    for i, section in enumerate(doc["sections"]):
        yield from walk(section["blocks"], f"sections[{i}].blocks")


def walk_panes(doc: dict):
    """Yield (path, pane) for every pane of a source or resolved document."""
    for path, block in walk_blocks(doc):
        if block["type"] == "figure":
            for j, pane in enumerate(block["panes"]):
                yield f"{path}.panes[{j}]", pane


# Fields that were replaced, and by what.
_REPLACED = {"lede": "replaced by summary: {what, why, how}, one sentence each"}


def _suggest(word: str, options) -> str:
    close = difflib.get_close_matches(word, list(options), n=1)
    return f"did you mean {close[0]!r}?" if close else ""


def validate(spec, value, path: str, problems: list[Problem]) -> None:
    """Append an error for everything in `value` that `spec` does not allow."""

    def fail(message: str, hint: str = "", where: str = path) -> None:
        problems.append(Problem("error", where, message, hint))

    match spec:
        case Any():
            pass
        case Const(expected):
            if type(value) is not type(expected) or value != expected:
                fail(f"expected {expected!r}")
        case Text(limit):
            if not isinstance(value, str):
                fail("expected text")
            elif len(value) > limit:
                fail(f"longer than {limit} characters")
        case Int(minimum):
            if type(value) is not int or not minimum <= value <= MAX_INT:
                desc = "a positive integer" if minimum >= 1 else "a non-negative integer"
                fail(f"expected {desc}")
        case Bool():
            if type(value) is not bool:
                fail("expected true or false")
        case Choice(options):
            if not isinstance(value, str) or value not in options:
                hint = _suggest(value, options) if isinstance(value, str) else ""
                fail(f"expected one of {', '.join(repr(o) for o in options)}", hint)
        case Pattern(regex, limit, expected, hint):
            if not isinstance(value, str) or len(value) > limit or not regex.fullmatch(value):
                fail(f"expected {expected}", hint)
        case Landmark():
            if type(value) is int:
                if not 0 < value <= MAX_INT:
                    fail("expected a line number or text to find")
            elif isinstance(value, list):
                if not 2 <= len(value) <= MAX_LANDMARK_STEPS:
                    fail(
                        f"expected 2 to {MAX_LANDMARK_STEPS} texts, found {len(value)}",
                        "a single text needs no list",
                    )
                for i, step in enumerate(value):
                    _validate_landmark_text(step, f"{path}[{i}]", problems, in_list=True)
            else:
                _validate_landmark_text(value, path, problems)
        case Items(item, limit, least):
            if not isinstance(value, list):
                fail("expected a list")
            elif not least <= len(value) <= limit:
                fail(f"expected {least} to {limit} items, found {len(value)}")
            else:
                for i, element in enumerate(value):
                    validate(item, element, f"{path}[{i}]", problems)
        case Map(value_spec, limit, key_spec):
            if not isinstance(value, dict):
                fail("expected an object")
            elif len(value) > limit:
                fail(f"more than {limit} entries")
            else:
                for key, element in value.items():
                    where = f"{path}[{key!r}]"
                    validate(key_spec, key, where, problems)
                    validate(value_spec, element, where, problems)
        case Obj():
            if not isinstance(value, dict):
                fail("expected an object")
                return
            _validate_fields(spec, value, path, problems)
        case Tagged(key, variants):
            if not isinstance(value, dict):
                fail("expected an object")
                return
            tag = value.get(key)
            if not isinstance(tag, str) or tag not in variants:
                hint = _suggest(tag, variants) if isinstance(tag, str) else ""
                options = ", ".join(repr(v) for v in variants)
                fail(f"expected one of {options}", hint, f"{_join(path, key)}")
                return
            rest = {k: v for k, v in value.items() if k != key}
            _validate_fields(variants[tag], rest, path, problems)


def _validate_landmark_text(
    value, path: str, problems: list[Problem], in_list: bool = False
) -> None:
    if isinstance(value, str) and ("\n" in value or "\r" in value):
        problems.append(
            Problem(
                "error",
                path,
                "landmark must not span multiple lines",
                "match text within a single line",
            )
        )
    elif not (isinstance(value, str) and LANDMARK_TEXT.regex.fullmatch(value)):
        expected = "text to find" if in_list else "a line number or text to find"
        problems.append(Problem("error", path, f"expected {expected}"))


def _join(path: str, key: str) -> str:
    return f"{path}.{key}" if path else key


def _validate_fields(spec: Obj, value: dict, path: str, problems: list[Problem]) -> None:
    fields = spec.fields
    for key in spec.required:
        if key not in value:
            problems.append(Problem("error", _join(path, key), "missing"))
    for key, element in value.items():
        if key in fields:
            validate(fields[key], element, _join(path, key), problems)
        else:
            hint = _suggest(key, fields) or _REPLACED.get(key, "")
            problems.append(Problem("error", _join(path, key), "unknown field", hint))


def json_schema(spec) -> dict:
    """Return the JSON Schema equivalent of a spec."""
    match spec:
        case Any():
            return {}
        case Const(expected):
            return {"const": expected}
        case Text(limit):
            return {"type": "string", "maxLength": limit}
        case Int(minimum):
            return {"type": "integer", "minimum": minimum, "maximum": MAX_INT}
        case Bool():
            return {"type": "boolean"}
        case Choice(options):
            return {"enum": list(options)}
        case Pattern(regex, limit):
            return {"type": "string", "maxLength": limit, "pattern": regex.pattern}
        case Landmark():
            text = json_schema(LANDMARK_TEXT)
            return {
                "anyOf": [
                    {"type": "integer", "minimum": 1, "maximum": MAX_INT},
                    text,
                    {
                        "type": "array",
                        "items": text,
                        "minItems": 2,
                        "maxItems": MAX_LANDMARK_STEPS,
                    },
                ]
            }
        case Items(item, limit, least):
            return {
                "type": "array",
                "items": json_schema(item),
                "minItems": least,
                "maxItems": limit,
            }
        case Map(value_spec, limit, key_spec):
            return {
                "type": "object",
                "propertyNames": json_schema(key_spec),
                "additionalProperties": json_schema(value_spec),
                "maxProperties": limit,
            }
        case Obj():
            return _object_schema(spec, {})
        case Tagged(key, variants):
            return {
                "oneOf": [
                    _object_schema(variant, {key: {"const": tag}})
                    for tag, variant in variants.items()
                ]
            }
    raise TypeError(f"not a spec: {spec!r}")


def outline(spec, named: tuple = ()) -> str:
    """Return a spec in a compact one-line notation, for a cheatsheet.
    `named` pairs specs with names: such a spec is shown by its name instead
    of being spelled out. Fields that take any value are left out."""
    for known, name in named:
        if spec is known:
            return name
    match spec:
        case Any():
            return "any"
        case Const(expected):
            return repr(expected)
        case Text(limit):
            return f"str<={limit}"
        case Int():
            return "int"
        case Bool():
            return "bool"
        case Choice(options):
            return "|".join(option for option in options if option)
        case Pattern(_, _, expected):
            return expected
        case Landmark():
            return "landmark"
        case Items(item, limit, least):
            count = f"{least}..{limit}" if least else f"<={limit}"
            return f"[{outline(item, named)}] ({count})"
        case Map(value_spec, limit, key_spec):
            return f"{{{outline(key_spec, named)}: {outline(value_spec, named)}}} (<={limit})"
        case Obj():
            fields = [
                f"{key}{'' if key in spec.required else '?'}: {outline(value, named)}"
                for key, value in spec.fields.items()
                if not isinstance(value, Any)
            ]
            return "{" + ", ".join(fields) + "}"
        case Tagged(key, variants):
            return " | ".join(f"{{{key}: {tag!r}, ...}}" for tag in variants)
    raise TypeError(f"not a spec: {spec!r}")


def _object_schema(spec: Obj, extra: dict) -> dict:
    properties = {**extra, **{k: json_schema(v) for k, v in spec.fields.items()}}
    return {
        "type": "object",
        "properties": properties,
        "required": [*extra, *spec.required],
        "additionalProperties": False,
    }
