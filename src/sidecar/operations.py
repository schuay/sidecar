# SPDX-License-Identifier: MIT

"""The client operations, with plain arguments and results.

The command line is a thin layer over these functions; other front ends,
such as an MCP server, can call them the same way. Failures raise
SidecarError subclasses; problems that do not stop an operation are
returned as warnings."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import re
import shutil
from pathlib import Path
from urllib.parse import urlsplit

from . import client, config, page
from .client import ClientError
from .document import capture as capture_
from .document import compose, scaffold, text
from .document.check import (
    check_resolved_style,
    check_shape,
    check_source,
    check_stored,
    errors,
)
from .document.gerrit import parse_change_url
from .document.paths import capture_path
from .document.resolve import collect_captures, diagnose, pane_lines
from .document.schema import (
    BUDGETS,
    DIAGRAM_DIRECTIONS,
    DIAGRAM_EDGE_STYLES,
    DIAGRAM_TONES,
    DOC_ID_RE,
    LANGS,
    LAYOUTS,
    LEVELS,
    MAX_DIAGRAM_EDGES,
    MAX_DIAGRAM_FRAMES,
    MAX_DIAGRAM_NODES,
    MAX_PANES,
    MAX_RANGES,
    MAX_TABLE_COLS,
    MAX_TABLE_ROWS,
    METRIC_TONES,
    RESOLVED,
    ROLES,
    SCHEMA_VERSION,
    SOURCE,
    STATUSES,
    TABLE_TONES,
    json_schema,
    validate,
)
from .document.source import SourceContext
from .errors import CheckFailed, DocumentError, Problem, ResolveError, SidecarError

PACKAGE = Path(__file__).resolve().parent
GUIDE = PACKAGE / "guide"
PLUGIN = PACKAGE / "antigravity"
DOCUMENT_NAME = "walkthrough.json"
DURATION_RE = re.compile(r"^([1-9][0-9]*)([smhd]?)$")
DURATION_UNITS = {"": 1, "s": 1, "m": 60, "h": 3600, "d": 86400}
MAX_TTL_SECONDS = 10**9 - 1


def parse_duration(value: str, *, allow_none: bool = False) -> int | None:
    """Parse a positive duration such as '600', '10m', '24h', or '7d' into
    seconds. With `allow_none`, 'none' and 'unlimited' return None."""
    cleaned = value.strip().lower()
    if allow_none and cleaned in ("none", "unlimited"):
        return None
    m = DURATION_RE.match(cleaned)
    if not m:
        hint = "use e.g. 10m, 24h, 7d" + (", or 'none'" if allow_none else "")
        raise SidecarError(f"bad duration {value!r}", hint)
    seconds = int(m.group(1)) * DURATION_UNITS[m.group(2)]
    if seconds > MAX_TTL_SECONDS:
        raise SidecarError(f"duration too large: {value!r}")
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
            problems += check_resolved_style(resolved)
    return problems, (None if errors(problems) else resolved)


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


def install_plugin(directory: Path | None = None, vendor_from: list[str] | None = None) -> Path:
    """Write the Antigravity plugin: its manifests, skill and backend, the
    viewer files the backend serves, this command line under lib/, and the
    pages folder. Returns the plugin folder. Installing again updates it. The
    result is the same for every user, so it can also be shared as it is.

    With `vendor_from`, the vendored libraries are not written. The backend
    serves them from the first of these paths that exists where it runs, for
    a place that provides them itself and takes no copies."""
    target = Path(directory) if directory else config.plugin_dir()
    shutil.copytree(PLUGIN, target, dirs_exist_ok=True)
    sidecar = target / "sidecars" / config.PLUGIN_SIDECAR
    static, lib = sidecar / "static", target / "lib"
    for generated in (static, lib):
        if generated.exists():
            shutil.rmtree(generated)
    static.mkdir()
    for name, body in page.plugin_files(vendor=not vendor_from).items():
        (static / name).write_text(body, encoding="utf-8")
    # The command line an agent runs, so that the plugin needs no separate
    # install and both are of one version. It carries no viewer files: the
    # commands that need them (build, watch, plugin) are not for this copy.
    shutil.copytree(
        PACKAGE,
        lib / PACKAGE.name,
        ignore=shutil.ignore_patterns("__pycache__", "ui", "host", PLUGIN.name),
    )
    if vendor_from:
        manifest = json.loads((sidecar / "sidecar.json").read_text(encoding="utf-8"))
        manifest["args"] += vendor_from
        manifest["sandbox"]["read_only_paths"] += vendor_from
        (sidecar / "sidecar.json").write_text(
            json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
        )
    config.pages_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
    return target


def open_page(target: str | Path, repo: str | None = None) -> tuple[str, list[Problem]]:
    """Store a walkthrough in the pages folder: a document is resolved here,
    the address of a served page is fetched. Returns the link that opens it
    in the Antigravity plugin, and warnings. The link depends only on where
    the walkthrough is, so opening it again updates the open page."""
    if str(target).startswith(("http://", "https://")):
        # A fragment only selects a note on the page.
        key = str(target).split("#")[0]
        resolved, warnings = client.get_page(key), []
        # The page lands on this machine, so the server is not relied on.
        problems = check_shape(RESOLVED, resolved, resolved=True)
        if problems:
            raise ClientError(
                "the server returned an unusable document: " + "; ".join(map(str, problems[:5]))
            )
    else:
        key = str(Path(target).resolve())
        _, _, resolved, warnings = prepare(Path(target), repo)
    # A hash, so that the name of a fetched page does not give away its address.
    doc_id = hashlib.sha256(key.encode()).hexdigest()[:16]
    pages = config.pages_dir()
    try:
        pages.mkdir(parents=True, exist_ok=True, mode=0o700)
        # Replaced in one step: the plugin may read at any time.
        partial = pages / f"{doc_id}.partial"
        partial.write_text(json.dumps(resolved, ensure_ascii=False), encoding="utf-8")
        partial.replace(pages / f"{doc_id}.json")
    except OSError as e:
        hint = (
            "the folder is not writable; retry outside a read-only sandbox"
            if e.errno in (errno.EROFS, errno.EACCES, errno.EPERM)
            else ""
        )
        raise SidecarError(f"cannot write {pages}: {e.strerror or e}", hint) from None
    link = f"sidecar://{config.PLUGIN_NAME}/{config.PLUGIN_SIDECAR}/?doc={doc_id}"
    return link, warnings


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
    coordinates = parse_change_url(change_url) if change_url else {}
    coordinates.update({k: v for k, v in (gerrit or {}).items() if v is not None})
    target = Path(directory) / DOCUMENT_NAME
    if target.exists() and not force:
        raise SidecarError(f"{target} exists", "pass --force to replace it")
    doc = scaffold.scaffold(repo, commit, coordinates, base=base, snapshot=snapshot, root=root)
    save(target, doc)
    return target


def save(path: Path, doc: dict) -> None:
    """Write a document the way `init` lays it out."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def pane(
    path: Path,
    file: str,
    lines: str,
    *,
    capture: bool = False,
    rev: str | None = None,
    label: str | None = None,
    figure: str | None = None,
    repo: str | None = None,
) -> dict:
    """Build a pane that shows `lines` (e.g. '820-830,935') of `file`, a
    source path or, with `capture`, a capture file. Its landmarks are text
    wherever text names the line. With `figure`, the pane is also appended
    to that figure in the document."""
    doc, base = load(path)
    spec: dict = (
        {"kind": "capture", "file": capture_.capture_file(file)}
        if capture
        else {"kind": "source", "path": file}
    )
    if rev:
        spec["rev"] = rev
    try:
        context = SourceContext(doc.get("anchor", {}), base, repo)
        text_lines = pane_lines(context, base, spec, "pane")
    except ResolveError as e:
        raise SidecarError(e.detail, e.hint) from None
    result = {**spec, "ranges": compose.ranges_for(text_lines, compose.parse_lines(lines))}
    if label:
        result["label"] = label
    if figure:
        doc = editable(path)
        compose.add_pane(doc, figure, result)
        save_checked(path, doc)
    return result


def capture(
    directory: Path, name: str, argv: list[str], *, figure: str | None = None, **options
) -> dict:
    """Run a command, store its output next to the document in `directory`,
    and record how it was made in the document's `captures`. With `figure`,
    a pane showing the output is appended to that figure. See
    document.capture.capture for the options and the result."""
    path = Path(directory) / DOCUMENT_NAME
    # Check what can fail before running the command, and read the document
    # again after it: a run can take minutes, and the author may edit it.
    doc = editable(path)
    if figure:
        compose.figure(doc, figure)
    result = capture_.capture(Path(directory), name, argv, **options)
    doc = editable(path)
    doc.setdefault("captures", {})[result["file"]] = result["entry"]
    if figure:
        compose.add_pane(doc, figure, result["pane"])
    save_checked(path, doc)
    return result


def save_checked(path: Path, doc: dict) -> None:
    """Save a document a tool changed, unless the change broke its shape."""
    problems: list[Problem] = []
    validate(SOURCE, doc, "", problems)
    if problems:
        raise CheckFailed(problems)
    save(path, doc)


def editable(path: Path) -> dict:
    """Read a document that a tool is about to change. Its shape must be
    valid; its references need not be, since it may be half written."""
    if not Path(path).is_file():
        raise DocumentError(f"{path}: no such file", "run `sidecar init` first")
    doc, _ = load(path)
    problems: list[Problem] = []
    validate(SOURCE, doc, "", problems)
    if problems:
        raise CheckFailed(problems)
    return doc


def _brief_guide() -> str:
    def opts(values: tuple[str, ...]) -> str:
        return "|".join(v for v in values if v)

    return "\n".join(
        [
            f"# sidecar v{SCHEMA_VERSION} schema cheatsheet",
            "",
            "Workflow: init -> capture -> check --resolve --strict -> show --summary -> open | push [--id ID] [--ttl 24h]",
            "",
            "Top-level:",
            f"  required: version ({SCHEMA_VERSION}), title (<=200), lede (<=1000), sections (1..40)",
            "  optional: anchor {root?, commit?, base?, gerrit?{host,project,number,patchset}, component?, owner?}",
            f"            files (map by path): {{role?: {opts(ROLES)}, note?}}",
            "            captures (map 'captures/<name>'): {command?: [...], cwd?}",
            "  section:  {id, kicker (<=40), title, blocks (<=60)}   # ids: ^[a-z][a-z0-9-]{0,63}$, not rail/root",
            "",
            "Blocks (type):",
            "  prose:   {md}  # inline md (`code`, **bold**, *italic*, ^2, [txt](https://...)) + paragraphs/lists",
            f"  figure:  {{id, panes (1..{MAX_PANES['columns']} cols / 1..{MAX_PANES['stack']} stack), title?, caption?, layout?: {opts(LAYOUTS)}, compare?: bool, notes? (<=12)}}",
            "  aside:   {title, blocks}  # collapsed, cannot nest",
            f"  metrics: {{items (1..8): [{{label, value, see, detail?, tone?: {opts(METRIC_TONES)}, match?}}]}}  # see -> cmd capture",
            f"  table:   {{columns (2..{MAX_TABLE_COLS}), rows (1..{MAX_TABLE_ROWS}): [{{cells, tone?: {opts(TABLE_TONES)}, see?}}], title?, caption?, see?}}",
            f"  risks:   {{items (<=20): [{{level: {opts(LEVELS)}, title, md, status?: {opts(STATUSES)}, see?}}]}}",
            "  skim:    {items (<=100): [{path, md}]}",
            "",
            "Panes (kind):",
            f"  source:  {{path, ranges (1..{MAX_RANGES}), label?, lang?: {opts(LANGS)}, removed?: bool, rev?}}",
            "  capture: {file ('captures/<name>'), ranges, label?, lang?}",
            f"  diagram: {{nodes (1..{MAX_DIAGRAM_NODES}): [{{id, label, sub?, tone?: {opts(DIAGRAM_TONES)}, group?: str (cluster box label)}}], edges? (<= {MAX_DIAGRAM_EDGES}): [{{from, to, label?, style?: {opts(DIAGRAM_EDGE_STYLES)}}}], direction?: {opts(DIAGRAM_DIRECTIONS)}, label?}}",
            f"           or frames (2..{MAX_DIAGRAM_FRAMES}): [{{nodes, edges?, label?, direction?}}] (no top-level edges). Prefer direction 'TB' (<=5 ranks).",
            "  ranges:  [[start, end], ...] or [[start]]  # landmark: line int, text, '^prefix', or [text1, text2, ...]",
            "",
            "Notes:",
            f"  {{text, anchors?: [{{pane?, from, to?}} | {{pane?, node, frame?}}], status?: {opts(STATUSES)}, see?}}",
            "  verified requires an anchor in a command-backed capture or see -> figure with one.",
            "",
            "Budgets (warnings):",
            (
                f"  note <= {BUDGETS['note']} chars, "
                f"risk <= {BUDGETS['risk']} chars, notes/figure <= {BUDGETS['notes per figure']}, "
                "lines/pane <= 80, TB diagram <= 5 ranks, LR <= 3-4 ranks."
            ),
            "  title, caption, table columns, and diagram labels are plain text (no markdown).",
            "",
        ]
    )


def guide(brief: bool = False) -> str:
    if brief:
        return _brief_guide()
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


def set_profile(
    name: str, url: str, token: str | None = None, default: bool = False
) -> tuple[Path, config.ClientConfig]:
    """Add or change a server profile in `sidecar.toml`. Without `token`, the
    profile keeps the one it has. With `default`, or as the first profile, it
    becomes the default. Returns the file and the new config."""
    # The file may not exist yet, also where $SIDECAR_CONFIG names it.
    exists = config.config_path().exists()
    cfg = config.load_client_config() if exists else config.ClientConfig()
    old = cfg.servers.get(name)
    profile = config.ServerProfile(url=url, token=token or (old.token if old else None))
    cfg = config.ClientConfig(
        default=name if default or not cfg.servers else cfg.default,
        servers={**cfg.servers, name: profile},
    )
    return config.save_client_config(cfg), cfg


def _profile_for_url(cfg: config.ClientConfig, url: str) -> config.ServerProfile | None:
    needle = config.normalize_url(url)
    matches = [
        (name, profile)
        for name, profile in cfg.servers.items()
        if config.normalize_url(profile.url) == needle and profile.token
    ]
    if not matches:
        return None
    if len({profile.token for _, profile in matches}) > 1:
        names = ", ".join(sorted(name for name, _ in matches))
        raise SidecarError(
            f"multiple profiles match {url}",
            f"pass --server <profile> ({names}) or set SIDECAR_TOKEN",
        )
    return matches[0][1]


def connection(server: str | None = None) -> tuple[str, str]:
    """Return the server URL and token for the server operations.

    `server` (or `$SIDECAR_SERVER`) may be a URL or a profile name from
    `sidecar.toml`; when omitted, the config's `default` profile is used.
    The token comes from `$SIDECAR_TOKEN`, else the matched profile's `token`,
    else (for loopback servers) the local server's token."""
    target = server or os.environ.get("SIDECAR_SERVER")
    env_token = os.environ.get("SIDECAR_TOKEN")

    if target and "://" in target:
        url = target
        profile_token = None
        if not env_token:
            profile = _profile_for_url(config.load_client_config(), url)
            profile_token = profile.token if profile else None
    else:
        cfg = config.load_client_config()
        if target:
            profile = cfg.servers.get(target)
            if profile is None:
                if cfg.servers:
                    hint = f"configured profiles: {', '.join(sorted(cfg.servers))}"
                else:
                    hint = f"pass an https:// URL or configure {config.config_path()}"
                raise SidecarError(f"unknown server profile {target!r}", hint)
        elif cfg.default is not None:
            profile = cfg.servers[cfg.default]
        else:
            if cfg.servers:
                names = ", ".join(sorted(cfg.servers))
                hint = (
                    f"pass --server <profile|url>, set SIDECAR_SERVER, or set 'default' in "
                    f"{config.config_path()} (configured: {names})"
                )
            else:
                hint = f"pass --server, set SIDECAR_SERVER, or configure {config.config_path()}"
            raise SidecarError("no server", hint)
        url = profile.url
        profile_token = profile.token

    token = env_token or profile_token or _local_token(url)
    if not token:
        raise SidecarError(
            "no token",
            f"set SIDECAR_TOKEN, add 'token' in {config.config_path()}, "
            "or run `sidecar serve --local`",
        )
    return url, token


def _local_token(server: str) -> str | None:
    if urlsplit(server).hostname not in client.LOOPBACK:
        return None
    path = config.data_dir(local=True) / config.LOCAL_TOKEN_FILE
    if not path.is_file():
        return None
    return path.read_text(encoding="utf-8").strip() or None


def valid_id(value: str) -> str:
    """Return `value` if it is a valid opaque server document id."""
    if not isinstance(value, str) or not DOC_ID_RE.match(value):
        raise SidecarError(f"bad document id {value!r}", "expected an id as printed by push / list")
    return value


def _strip_local_anchor(doc: dict) -> dict:
    anchor = doc.get("anchor")
    if not anchor or "root" not in anchor:
        return doc
    cleaned = {k: v for k, v in anchor.items() if k != "root"}
    if cleaned:
        return {**doc, "anchor": cleaned}
    return {k: v for k, v in doc.items() if k != "anchor"}


def build_payload(path: Path, repo: str | None = None) -> tuple[dict, list[Problem]]:
    """Check, resolve and assemble the push payload for a document."""
    doc, base, resolved, warnings = prepare(path, repo)
    payload: dict = {
        "source": _strip_local_anchor(doc),
        "captures": collect_captures(doc, base),
        "resolved": resolved,
    }
    return payload, warnings


def write_pulled(stored: dict, directory: Path, force: bool = False) -> dict:
    """Validate a stored revision and write its document and captures into
    `directory`. Returns the revision's metadata."""
    directory = Path(directory)
    target = directory / DOCUMENT_NAME
    if target.exists() and not force:
        raise SidecarError(f"{target} exists", "pass --force to replace it")
    # The server checks pushes the same way, but these files land on this
    # machine, so the client does not rely on that.
    problems = check_stored(stored)
    if problems:
        raise ClientError(
            "the server returned an unusable document: " + "; ".join(map(str, problems[:5]))
        )
    directory.mkdir(parents=True, exist_ok=True)
    for name, content in stored["captures"].items():
        capture = capture_path(directory, name)
        capture.parent.mkdir(parents=True, exist_ok=True)
        capture.write_text(content, encoding="utf-8")
    target.write_text(
        json.dumps(stored["source"], ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return stored["meta"]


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
    payload, warnings = build_payload(path, repo)
    if ttl is not None:
        payload["ttl"] = ttl
    if doc_id is None:
        return client.post(server, token, payload), warnings
    return client.put(server, token, valid_id(doc_id), payload), warnings


def pull(
    server: str,
    token: str,
    doc_id: str,
    directory: Path,
    rev: int | None = None,
    force: bool = False,
) -> dict:
    """Fetch a stored document and its captures into `directory`. Returns
    the revision's metadata."""
    target = Path(directory) / DOCUMENT_NAME
    if target.exists() and not force:
        raise SidecarError(f"{target} exists", "pass --force to replace it")
    stored = client.get(server, token, valid_id(doc_id), rev)
    return write_pulled(stored, directory, force=force)


def list_documents(server: str, token: str) -> list[dict]:
    return client.list_docs(server, token)


def unpublish(server: str, token: str, doc_id: str) -> None:
    """Delete a document with all revisions. Its page address stops working
    and is not reused."""
    client.delete(server, token, valid_id(doc_id))
