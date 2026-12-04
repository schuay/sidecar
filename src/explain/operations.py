# Copyright 2026 The explain developers
# SPDX-License-Identifier: MIT

"""The client operations, with plain arguments and results.

The command line is a thin layer over these functions; other front ends,
such as an MCP server, can call them the same way. Failures raise
ExplainError subclasses; problems that do not stop an operation are
returned as warnings."""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import client, page
from .client import ClientError
from .document import capture as capture_
from .document import scaffold, text
from .document.check import (
    capture_names,
    check_repo,
    check_shape,
    check_source,
    valid_capture_name,
)
from .document.resolve import capture_path, collect_captures
from .document.schema import (
    DOC_ID_RE,
    MAX_CAPTURE_BYTES,
    MAX_CAPTURES,
    RESOLVED,
    SCHEMA_VERSION,
    SOURCE,
    Any,
    Map,
    Obj,
    Problem,
    Text,
    json_schema,
    validate,
)
from .errors import CheckFailed, DocumentError, ExplainError

GUIDE = Path(__file__).resolve().parent / "guide"
DOCUMENT_NAME = "walkthrough.json"
DURATION_RE = re.compile(r"^([1-9][0-9]*)([smhd]?)$")
DURATION_UNITS = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}
MAX_TTL_SECONDS = 10**9 - 1

# What `pull` expects from the server; the source is checked separately.
PULLED = Obj(
    {"meta": Any(), "source": Any(), "captures": Map(Text(MAX_CAPTURE_BYTES), MAX_CAPTURES)},
    {"resolved": Any(), "revisions": Any()},
)


def parse_duration(value: str, *, allow_none: bool = False) -> int | None:
    """Parse a positive duration such as '600', '10m', '24h', or '7d' into
    seconds. With `allow_none`, 'none' and 'unlimited' return None."""
    cleaned = value.strip().lower()
    if allow_none and cleaned in ("none", "unlimited"):
        return None
    m = DURATION_RE.match(cleaned)
    if not m:
        hint = "use e.g. 10m, 24h, 7d" + (", or 'none'" if allow_none else "")
        raise ExplainError(f"bad duration {value!r}", hint)
    seconds = int(m.group(1)) * DURATION_UNITS[m.group(2)]
    if seconds > MAX_TTL_SECONDS:
        raise ExplainError(f"duration too large: {value!r}")
    return seconds


def load(path: Path) -> tuple[dict, Path]:
    """Read a document. Returns it with the folder its capture files are
    relative to."""
    path = Path(path).resolve()
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        raise DocumentError(f"{path}: no such file") from None
    except (OSError, UnicodeDecodeError) as e:
        raise DocumentError(f"{path}: {e}") from None
    try:
        doc = json.loads(raw)
    except json.JSONDecodeError as e:
        raise DocumentError(f"{path}:{e.lineno}:{e.colno}: {e.msg}") from None
    return doc, path.parent


def check(
    path: Path, resolve: bool = False, repo: str | None = None, commit: str | None = None
) -> list[Problem]:
    """Check a document. Without `resolve`, only the document and its capture
    files are read. With it, every reference is resolved against `repo` (by
    default `anchor.root`, or the document folder for local files), at
    `commit` if given."""
    doc, base = load(path)
    if not resolve:
        return check_source(doc, base)
    problems, _ = check_repo(doc, base, repo, commit)
    return problems


def prepare(path: Path, repo: str | None = None) -> tuple[dict, Path, dict, list[Problem]]:
    """Load, check and resolve a document. Returns the document, its folder,
    the resolved document and any warnings; raises CheckFailed on errors."""
    doc, base = load(path)
    problems, resolved = check_repo(doc, base, repo)
    if resolved is None:
        raise CheckFailed(problems)
    return doc, base, resolved, problems


def resolve(path: Path, repo: str | None = None) -> tuple[dict, list[Problem]]:
    """Load, check and resolve a document into its self-contained interchange
    form. Returns the resolved document and any warnings."""
    _, _, resolved, warnings = prepare(path, repo)
    return resolved, warnings


def build(path: Path, output: Path, repo: str | None = None) -> list[Problem]:
    """Write a self-contained page. Returns warnings."""
    _, _, resolved, warnings = prepare(path, repo)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(page.standalone(resolved), encoding="utf-8")
    return warnings


def show(
    path: Path,
    repo: str | None = None,
    code: bool = True,
    *,
    section: str | None = None,
    figure: str | None = None,
    summary: bool = False,
) -> tuple[str, list[Problem]]:
    """Return the walkthrough as text, and warnings."""
    _, _, resolved, warnings = prepare(path, repo)
    return text.render(resolved, code, section=section, figure=figure, summary=summary), warnings


def init(
    directory: Path,
    repo: str | None = None,
    commit: str | None = None,
    change_url: str | None = None,
    gerrit: dict | None = None,
    base: str | None = None,
    snapshot: bool = False,
    root: str | None = None,
    force: bool = False,
) -> Path:
    """Write a new v1 document into `directory`. Gerrit coordinates come from
    `change_url`; entries in `gerrit` override them."""
    coordinates = scaffold.parse_change_url(change_url) if change_url else {}
    coordinates.update({k: v for k, v in (gerrit or {}).items() if v is not None})
    target = Path(directory) / DOCUMENT_NAME
    if target.exists() and not force:
        raise ExplainError(f"{target} exists", "pass --force to replace it")
    doc = scaffold.scaffold(repo, commit, coordinates, base=base, snapshot=snapshot, root=root)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return target


def capture(directory: Path, name: str, argv: list[str], **options) -> dict:
    """Run a command and store its output next to the document. See
    document.capture.capture for the options and the result."""
    return capture_.capture(Path(directory), name, argv, **options)


def guide() -> str:
    return "\n".join(
        (GUIDE / name).read_text(encoding="utf-8") for name in ("authoring.md", "format.md")
    )


def schema(resolved: bool = False) -> dict:
    spec, title = (
        (RESOLVED, f"resolved walkthrough v{SCHEMA_VERSION}")
        if resolved
        else (SOURCE, f"walkthrough v{SCHEMA_VERSION}")
    )
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": title,
        **json_schema(spec),
    }


def valid_id(value: str) -> str:
    """Return `value` if it is a valid opaque server document id."""
    if not isinstance(value, str) or not DOC_ID_RE.match(value):
        raise ExplainError(f"bad document id {value!r}", "expected an id as printed by push / list")
    return value


def _strip_local_anchor(doc: dict) -> dict:
    anchor = doc.get("anchor")
    if not anchor or "root" not in anchor:
        return doc
    cleaned = {k: v for k, v in anchor.items() if k != "root"}
    if cleaned:
        return {**doc, "anchor": cleaned}
    return {k: v for k, v in doc.items() if k != "anchor"}


def push(
    path: Path,
    server: str,
    token: str,
    repo: str | None = None,
    *,
    doc_id: str | None = None,
    ttl: int | None = None,
) -> tuple[dict, list[Problem]]:
    """Check, resolve and store a document on the server.

    Without `doc_id`, creates a new document (rev 1) with a server-assigned
    opaque id and slug. With `doc_id`, pushes a new revision to that existing
    document (owner only). Optional `ttl` requests expiry in seconds; the
    server owns retention policy and clamping."""
    doc, base, resolved, warnings = prepare(path, repo)
    source = _strip_local_anchor(doc)
    payload: dict = {
        "source": source,
        "captures": collect_captures(doc, base),
        "resolved": resolved,
    }
    if ttl is not None:
        payload["ttl"] = ttl
    if doc_id is None:
        return client.post(server, token, payload), warnings
    return client.put(server, token, valid_id(doc_id), payload), warnings


def _check_pulled(stored) -> None:
    """Check a stored document before writing it to disk. The server checks
    pushes the same way, but the files land on this machine, so the client
    does not rely on that."""
    problems: list[Problem] = []
    validate(PULLED, stored, "", problems)
    if not problems:
        problems = check_shape(SOURCE, stored["source"], resolved=False, prefix="source")
    if not problems:
        referenced = capture_names(stored["source"])
        names = set(stored["captures"])
        bad = sorted(n for n in names if not valid_capture_name(n) or n not in referenced)
        if bad or names != referenced:
            problems.append(
                Problem("error", "captures", f"do not match the document: {sorted(names)}")
            )
    if problems:
        raise ClientError(
            "the server returned an unusable document: " + "; ".join(map(str, problems[:5]))
        )


def pull(server: str, token: str, doc_id: str, directory: Path, rev: int | None = None) -> dict:
    """Fetch a stored document and its captures into `directory`. Returns
    the revision's metadata."""
    stored = client.get(server, token, valid_id(doc_id), rev)
    _check_pulled(stored)
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    for name, content in stored["captures"].items():
        target = capture_path(directory, name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    (directory / DOCUMENT_NAME).write_text(
        json.dumps(stored["source"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return stored["meta"]


def list_documents(server: str, token: str) -> list[dict]:
    return client.list_docs(server, token)


def unpublish(server: str, token: str, doc_id: str) -> None:
    """Delete a document with all revisions. Its page address stops working
    and is not reused."""
    client.delete(server, token, valid_id(doc_id))
