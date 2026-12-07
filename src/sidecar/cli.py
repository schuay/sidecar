# SPDX-License-Identifier: MIT

"""Command line. Client commands call sidecar.operations; `serve`, `gc`, and
`token` run and administer a server."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from pathlib import Path

from . import client, config, operations
from .document.check import check_push, errors
from .errors import CheckFailed, SidecarError
from .server.app import make_server
from .server.store import TOKEN_NAME_RE, Store
from .server.watch import make_watch_server


def _print_problems(problems, stream=None) -> None:
    for problem in problems:
        print(problem, file=stream or sys.stdout)


def _summary(problems) -> str:
    n_errors = len(errors(problems))
    n_warnings = len(problems) - n_errors
    if not problems:
        return "ok"
    return f"{n_errors} error(s), {n_warnings} warning(s)"


def cmd_check(args) -> int:
    problems = operations.check(
        args.document,
        resolve=args.resolve or args.repo is not None or args.commit is not None,
        repo=args.repo,
        commit=args.commit,
    )
    failed = bool(errors(problems)) or (args.strict and bool(problems))
    if args.json:
        print(
            json.dumps(
                {"ok": not failed, "problems": [p.as_dict() for p in problems]},
                ensure_ascii=False,
                indent=2,
            )
        )
    else:
        _print_problems(problems)
        sys.stdout.flush()
        print(_summary(problems), file=sys.stderr)
    return 1 if failed else 0


def cmd_init(args) -> int:
    gerrit = {
        "host": args.host,
        "project": args.project,
        "number": args.number,
        "patchset": args.patchset,
    }
    target = operations.init(
        args.directory,
        args.repo,
        args.commit,
        args.change,
        gerrit,
        base=args.base,
        snapshot=args.snapshot,
        root=args.root,
        force=args.force,
    )
    print(f"wrote {target}")
    return 0


def cmd_capture(args) -> int:
    result = operations.capture(
        args.dir,
        args.name,
        args.argv,
        figure=args.figure,
        cwd=args.cwd,
        timeout=args.timeout,
        mask_addresses=args.mask_addresses,
    )
    if not args.figure:
        print(json.dumps(result["pane"], ensure_ascii=False))
    added = f", added a pane to #{args.figure}" if args.figure else ""
    print(
        f"wrote {result['file']} ({result['lines']} lines){added}; "
        f"the command exited with status {result['exit_code']}",
        file=sys.stderr,
    )
    return 0


def cmd_pane(args) -> int:
    pane = operations.pane(
        args.document,
        args.file,
        args.lines,
        capture=args.capture,
        rev=args.rev,
        label=args.label,
        figure=args.figure,
        repo=args.repo,
    )
    if args.figure:
        print(f"added the pane to #{args.figure}", file=sys.stderr)
    else:
        print(json.dumps(pane, ensure_ascii=False))
    return 0


def cmd_resolve(args) -> int:
    resolved, warnings = operations.resolve(args.document, args.repo)
    _print_problems(warnings, sys.stderr)
    encoded = json.dumps(resolved, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(encoded, encoding="utf-8")
        print(f"wrote {args.output}")
    else:
        sys.stdout.write(encoded)
    return 0


def cmd_show(args) -> int:
    rendered, warnings = operations.show(
        args.document,
        args.repo,
        code=not args.outline,
        section=args.section,
        figure=args.figure,
        summary=args.summary,
    )
    _print_problems(warnings, sys.stderr)
    sys.stdout.write(rendered)
    return 0


def cmd_build(args) -> int:
    warnings = operations.build(args.document, args.output, args.repo)
    _print_problems(warnings, sys.stderr)
    print(f"wrote {args.output}")
    return 0


def cmd_plugin(args) -> int:
    target = operations.install_plugin(args.dir, args.vendor_from)
    print(f"installed {target}")
    print(f"enable or restart the {config.PLUGIN_NAME} plugin in Antigravity")
    return 0


def cmd_profile(args) -> int:
    token = None
    if args.token_stdin:
        token = sys.stdin.readline().strip()
        if not token:
            raise SidecarError("no token on standard input")
    path, cfg = operations.set_profile(args.name, args.url, token, args.default)
    profile = cfg.servers[args.name]
    notes = ["with a token" if profile.token else "without a token"]
    if cfg.default == args.name:
        notes.append("default")
    print(f"saved profile {args.name} ({', '.join(notes)}) in {path}")
    return 0


def cmd_open(args) -> int:
    link, warnings = operations.open_page(args.document, args.repo)
    _print_problems(warnings, sys.stderr)
    print(link)
    return 0


def cmd_watch(args) -> int:
    if args.host not in client.LOOPBACK:
        raise SidecarError("watch binds to loopback only", "use 127.0.0.1, localhost or ::1")
    server = make_watch_server(args.document, args.host, args.port, args.repo)
    actual_port = server.server_address[1]
    print(f"watching {args.document} at http://{args.host}:{actual_port}/", flush=True)
    try:
        with contextlib.suppress(KeyboardInterrupt):
            server.serve_forever()
    finally:
        server.server_close()
    return 0


def cmd_schema(args) -> int:
    print(json.dumps(operations.schema(args.resolved), indent=2))
    return 0


def cmd_guide(args) -> int:
    sys.stdout.write(operations.guide(brief=args.brief))
    return 0


def cmd_push(args) -> int:
    server, token = operations.connection(args.server)
    ttl = operations.parse_duration(args.ttl) if args.ttl is not None else None
    meta, warnings = operations.push(
        args.document, server, token, args.repo, doc_id=args.id, ttl=ttl
    )
    _print_problems(warnings, sys.stderr)
    extra = [f"id {meta['id']}", f"rev {meta['rev']}"]
    if meta.get("expires_at"):
        extra.append(f"expires {meta['expires_at']}")
    page_url = meta.get("url") or f"{server.rstrip('/')}{meta['path']}"
    print(f"{page_url} ({', '.join(extra)})")
    return 0


def cmd_pull(args) -> int:
    server, token = operations.connection(args.server)
    meta = operations.pull(server, token, args.id, args.directory, args.rev, args.force)
    print(f"wrote {args.directory / operations.DOCUMENT_NAME} (rev {meta['rev']})")
    return 0


def cmd_list(args) -> int:
    server, token = operations.connection(args.server)
    for doc in operations.list_documents(server, token):
        label = f" [{doc['label']}]" if doc.get("label") else ""
        exp = f"\texpires {doc['expires_at']}" if doc.get("expires_at") else ""
        page_url = doc.get("url") or f"{server.rstrip('/')}/{doc['slug']}"
        print(f"{doc['id']}\t{page_url}\trev {doc['rev']}{exp}\t{doc['title']}{label}")
    return 0


def cmd_unpublish(args) -> int:
    server, token = operations.connection(args.server)
    operations.unpublish(server, token, args.id)
    print(f"removed {args.id}")
    return 0


def _data_dir(args) -> Path:
    if args.data is not None and args.local:
        raise SidecarError("cannot combine --data and --local")
    return args.data or config.data_dir(args.local)


def cmd_serve(args) -> int:
    local = args.local
    if local:
        host = args.host or "127.0.0.1"
        if host not in client.LOOPBACK:
            raise SidecarError("--local binds to loopback only", "use 127.0.0.1, localhost or ::1")
        hsts = False
    else:
        host = args.host or "0.0.0.0"  # noqa: S104
        hsts = not args.no_hsts
    if args.default_ttl is not None:
        default_ttl = operations.parse_duration(args.default_ttl, allow_none=True)
    else:
        default_ttl = config.LOCAL_DEFAULT_TTL_SECONDS if local else None
    data_dir = _data_dir(args)
    max_ttl = (
        operations.parse_duration(args.max_ttl, allow_none=True)
        if args.max_ttl is not None
        else None
    )

    if args.sweep_interval < 0:
        raise SidecarError("--sweep-interval must be non-negative")
    store = Store(data_dir, default_ttl=default_ttl, max_ttl=max_ttl)
    token_path = None
    if local:
        _, token_path = store.ensure_local_token()
    server = make_server(
        store,
        host,
        args.port,
        hostnames=[name.strip() for name in (args.hostname or "").split(",") if name.strip()],
        hsts=hsts,
        sweep_interval=args.sweep_interval,
    )
    msg = f"serving on http://{host}:{args.port}, data in {data_dir}"
    if token_path is not None:
        msg += f", local token in {token_path}"
    print(msg, flush=True)
    try:
        with contextlib.suppress(KeyboardInterrupt):
            server.serve_forever()
    finally:
        server.server_close()
    return 0


def cmd_gc(args) -> int:
    removed = Store(_data_dir(args)).sweep()
    for doc_id in removed:
        print(f"removed {doc_id}")
    print(f"swept {len(removed)} expired document(s)", file=sys.stderr)
    return 0


def cmd_token(args) -> int:
    store = Store(_data_dir(args))
    if args.action == "add":
        try:
            token = store.add_token(args.name, "read" if args.read_only else "write")
        except ValueError as e:
            raise SidecarError(str(e)) from None
        print(token)
    elif args.action == "revoke":
        if not store.revoke_token(args.name):
            print(f"no token named {args.name!r}", file=sys.stderr)
            return 1
    else:
        for name, entry in sorted(store.tokens().items()):
            print(f"{name}\t{entry['scope']}\t{entry['created']}")
    return 0


def _resolve_admin_id(store: Store, ref: str) -> str:
    doc_id = store.resolve_id(ref)
    if doc_id is None:
        raise SidecarError(f"no document {ref!r}", "check `sidecar admin list`")
    return doc_id


def cmd_admin_list(args) -> int:
    store = Store(_data_dir(args))
    for doc in store.list():
        label = f" [{doc['label']}]" if doc.get("label") else ""
        exp = f"\texpires {doc['expires_at']}" if doc.get("expires_at") else ""
        print(
            f"{doc['id']}\t/{doc['slug']}\t{doc['owner']}\trev {doc['rev']}{exp}\t"
            f"{doc['title']}{label}"
        )
    return 0


def cmd_admin_pull(args) -> int:
    store = Store(_data_dir(args))
    doc_id = _resolve_admin_id(store, args.id)
    stored = store.get(doc_id, args.rev)
    if stored is None:
        raise SidecarError(f"no revision {args.rev} of {doc_id}")
    meta = operations.write_pulled(stored, args.directory, force=args.force)
    print(f"wrote {args.directory / operations.DOCUMENT_NAME} (rev {meta['rev']})")
    return 0


def cmd_admin_push(args) -> int:
    if args.owner is not None and not TOKEN_NAME_RE.match(args.owner):
        raise SidecarError("owner names are lowercase letters, digits, . _ -")
    store = Store(_data_dir(args))
    target_id = _resolve_admin_id(store, args.id) if args.id is not None else None
    ttl = operations.parse_duration(args.ttl) if args.ttl is not None else None
    payload, warnings = operations.build_payload(args.document, args.repo)
    problems = check_push(payload)
    if problems:
        raise CheckFailed(problems)
    if target_id is None:
        meta = store.create(payload, pushed_by=args.owner or "admin", ttl=ttl)
    else:
        meta = store.update(target_id, payload, pushed_by=args.owner, ttl=ttl, force=True)
        if meta is None:
            raise SidecarError(f"no document {target_id!r}", "check `sidecar admin list`")
    _print_problems(warnings, sys.stderr)
    extra = [f"id {meta['id']}", f"rev {meta['rev']}", f"owner {meta['owner']}"]
    if meta.get("expires_at"):
        extra.append(f"expires {meta['expires_at']}")
    print(f"/{meta['slug']} ({', '.join(extra)})")
    return 0


def cmd_admin_unpublish(args) -> int:
    store = Store(_data_dir(args))
    doc_id = _resolve_admin_id(store, args.id)
    if not store.delete(doc_id, force=True):
        raise SidecarError(f"no document {args.id!r}", "check `sidecar admin list`")
    print(f"removed {doc_id}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sidecar",
        description="Annotated walkthroughs of code and traces. `sidecar guide` explains how to "
        "write one.",
    )
    sub = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")

    def document(p):
        p.add_argument("document", type=Path, help="the walkthrough.json")

    def repo(p):
        p.add_argument(
            "--repo",
            "--root",
            dest="repo",
            help="git checkout or local root directory (default: anchor.root)",
        )

    def server(p):
        p.add_argument(
            "--server",
            help="server URL or profile name (default: $SIDECAR_SERVER or sidecar.toml)",
        )

    def data(p, local_help="the local server's data directory", *, suppress: bool = False):
        # The local server's directory moves only with $SIDECAR_DATA, which
        # clients read to find its token.
        default = argparse.SUPPRESS if suppress else None
        where = p.add_mutually_exclusive_group()
        where.add_argument(
            "--data",
            type=Path,
            default=default,
            help="server data directory (default: $SIDECAR_DATA, else ./data)",
        )
        where.add_argument(
            "--local",
            action="store_true",
            default=argparse.SUPPRESS if suppress else False,
            help=local_help,
        )

    p = sub.add_parser("check", help="check a document; fast without --resolve")
    document(p)
    p.add_argument(
        "--resolve",
        action="store_true",
        help="also resolve every reference (against anchor.root or the document folder)",
    )
    p.add_argument(
        "--repo",
        "--root",
        dest="repo",
        help="resolve in this checkout or directory instead; implies --resolve",
    )
    p.add_argument(
        "--commit", help="resolve at this commit, e.g. a newer patchset; implies --resolve"
    )
    p.add_argument("--strict", action="store_true", help="fail on warnings too")
    p.add_argument("--json", action="store_true", help="print the problems as JSON")
    p.set_defaults(run=cmd_check)

    p = sub.add_parser("init", help="start a new walkthrough document")
    p.add_argument("directory", type=Path, help="folder for the document and its captures")
    p.add_argument("--repo", help="git checkout to anchor at --commit (default: HEAD)")
    p.add_argument("--root", help="local directory for non-git file walkthroughs")
    p.add_argument("--commit", help="git commit to anchor (default: HEAD with --repo)")
    p.add_argument("--base", help="base commit for diff highlights and change map")
    p.add_argument(
        "--snapshot",
        action="store_true",
        help="anchor at commit without diff marks or a change map",
    )
    p.add_argument("--change", help="Gerrit URL: https://HOST/c/PROJECT/+/NUMBER/PATCHSET")
    p.add_argument("--host", help="Gerrit host; overrides --change")
    p.add_argument("--project", help="Gerrit project; overrides --change")
    p.add_argument("--number", type=int, help="change number; overrides --change")
    p.add_argument("--patchset", type=int, help="patchset; overrides --change")
    p.add_argument("--force", action="store_true", help="replace an existing document")
    p.set_defaults(run=cmd_init)

    p = sub.add_parser(
        "capture",
        help="run a command, store its output and record the command in the document: "
        "capture NAME [options] -- COMMAND...",
    )
    p.add_argument("name", help="file name under captures/")
    p.add_argument("--dir", type=Path, default=Path(), help="document folder (default: .)")
    p.add_argument("--cwd", type=Path, help="run the command here")
    p.add_argument("--figure", help="append a pane showing the output to this figure")
    p.add_argument("--timeout", type=float, default=600, help="seconds (default: 600)")
    p.add_argument(
        "--mask-addresses",
        action="store_true",
        help="replace hex addresses of 6+ digits with 0x…, for output that differs per run",
    )
    p.set_defaults(run=cmd_capture)

    p = sub.add_parser(
        "pane",
        help="build a pane for given lines, with landmarks chosen for you: pane DOC FILE 820-830,935",
    )
    document(p)
    p.add_argument("file", help="source path, or with --capture a capture name, as for capture")
    p.add_argument("lines", help="line spans in file order, e.g. 820-830,935")
    p.add_argument("--capture", action="store_true", help="FILE is a capture file")
    p.add_argument("--rev", help="read the source at this git revision instead of anchor.commit")
    p.add_argument("--label", help="pane label")
    p.add_argument("--figure", help="append the pane to this figure instead of printing it")
    repo(p)
    p.set_defaults(run=cmd_pane)

    p = sub.add_parser("resolve", help="print or write the resolved JSON interchange document")
    document(p)
    repo(p)
    p.add_argument("-o", "--output", type=Path, help="write JSON here instead of stdout")
    p.set_defaults(run=cmd_resolve)

    p = sub.add_parser("show", help="print the resolved walkthrough as text")
    document(p)
    repo(p)
    p.add_argument("--outline", action="store_true", help="omit code; show structure and notes")
    p.add_argument(
        "--summary", action="store_true", help="list resolved line spans and counts per pane"
    )
    p.add_argument("--section", help="show only the section with this id")
    p.add_argument("--figure", help="show only the figure with this id")
    p.set_defaults(run=cmd_show)

    p = sub.add_parser("build", help="write a self-contained page")
    document(p)
    repo(p)
    p.add_argument("-o", "--output", type=Path, default=Path("dist/index.html"))
    p.set_defaults(run=cmd_build)

    p = sub.add_parser("watch", help="serve a live-reloading local preview of a document")
    document(p)
    repo(p)
    p.add_argument("--host", default="127.0.0.1", help="loopback bind address (default: 127.0.0.1)")
    p.add_argument("--port", type=int, default=8080)
    p.set_defaults(run=cmd_watch)

    p = sub.add_parser("plugin", help="install or update the Antigravity plugin that shows pages")
    p.add_argument("--dir", type=Path, help="plugin folder (default: Antigravity's)")
    p.add_argument(
        "--vendor-from",
        action="append",
        metavar="PATH",
        help="do not bundle vendored libraries (dagre); the plugin reads them from PATH "
        "where it runs. Repeat to give alternatives.",
    )
    p.set_defaults(run=cmd_plugin)

    p = sub.add_parser(
        "open", help="prepare for the Antigravity plugin and print the link that opens the page"
    )
    p.add_argument("document", help="the walkthrough.json, or the address of a served page")
    repo(p)
    p.set_defaults(run=cmd_open)

    p = sub.add_parser("schema", help="print the document's JSON Schema")
    p.add_argument("--resolved", action="store_true", help="the resolved form instead")
    p.set_defaults(run=cmd_schema)

    p = sub.add_parser("guide", help="print how to write a walkthrough, and the format")
    p.add_argument(
        "--brief", action="store_true", help="compact schema, enums, and budgets cheatsheet"
    )
    p.set_defaults(run=cmd_guide)

    p = sub.add_parser("push", help="check, resolve and store on the server")
    document(p)
    repo(p)
    server(p)
    p.add_argument("--id", help="existing document id to push a new revision to")
    p.add_argument("--ttl", help="requested retention duration, e.g. 10m, 24h, 7d")
    p.set_defaults(run=cmd_push)

    p = sub.add_parser("pull", help="fetch a stored document and its captures for editing")
    p.add_argument("id", help="document id, as printed by push or list")
    p.add_argument("directory", type=Path)
    server(p)
    p.add_argument("--rev", type=int)
    p.add_argument("--force", action="store_true", help="replace an existing document")
    p.set_defaults(run=cmd_pull)

    p = sub.add_parser("profile", help="save a server and its token as a profile in sidecar.toml")
    p.add_argument("name", help="profile name, for --server")
    p.add_argument("url", help="server URL")
    p.add_argument(
        "--token-stdin",
        action="store_true",
        help="read the token from standard input, so that it is not on the command line",
    )
    p.add_argument("--default", action="store_true", help="use this profile when none is named")
    p.set_defaults(run=cmd_profile)

    p = sub.add_parser("list", help="list stored documents and their page addresses")
    server(p)
    p.set_defaults(run=cmd_list)

    p = sub.add_parser("unpublish", help="delete a document and retire its page address")
    p.add_argument("id", help="document id, as printed by push or list")
    server(p)
    p.set_defaults(run=cmd_unpublish)

    p = sub.add_parser("serve", help="run the server")
    data(p, "loopback-only local server with auto-managed token and 24h default TTL")
    p.add_argument("--host", help="bind address (default: 127.0.0.1 with --local, else 0.0.0.0)")
    p.add_argument("--port", type=int, default=8080)
    p.add_argument(
        "--hostname",
        default=os.environ.get("SIDECAR_HOSTNAME"),
        help="comma-separated Host names to accept; the first sets canonical page URLs (default: $SIDECAR_HOSTNAME, else no check)",
    )
    p.add_argument(
        "--no-hsts", action="store_true", help="omit Strict-Transport-Security (plain http testing)"
    )
    p.add_argument(
        "--default-ttl",
        help="default document retention, e.g. 24h, 7d, or 'none' (default: 24h with --local, else unlimited)",
    )
    p.add_argument("--max-ttl", help="maximum allowed document retention, e.g. 30d, or 'none'")
    p.add_argument(
        "--sweep-interval",
        type=float,
        default=config.DEFAULT_SWEEP_INTERVAL_SECONDS,
        help="seconds between expiry sweeps (0 disables automatic sweeping)",
    )
    p.set_defaults(run=cmd_serve)

    p = sub.add_parser("gc", help="sweep expired documents from a server data directory")
    data(p)
    p.set_defaults(run=cmd_gc)

    p = sub.add_parser("token", help="manage agent tokens")
    data(p)
    p.add_argument("action", choices=["add", "list", "revoke"])
    p.add_argument("name", nargs="?")
    p.add_argument("--read-only", action="store_true")
    p.set_defaults(run=cmd_token)

    p = sub.add_parser("admin", help="administer documents directly in a server data directory")
    data(p)
    admin_sub = p.add_subparsers(dest="admin_action", required=True, metavar="ACTION")

    ap = admin_sub.add_parser("list", help="list stored documents, slugs, and owners")
    data(ap, suppress=True)
    ap.set_defaults(run=cmd_admin_list)

    ap = admin_sub.add_parser("pull", help="extract a stored document and its captures for editing")
    ap.add_argument("id", help="document id or page slug")
    ap.add_argument("directory", type=Path)
    ap.add_argument("--rev", type=int)
    ap.add_argument("--force", action="store_true", help="replace an existing document")
    data(ap, suppress=True)
    ap.set_defaults(run=cmd_admin_pull)

    ap = admin_sub.add_parser("push", help="check, resolve, and store directly in the data dir")
    document(ap)
    repo(ap)
    ap.add_argument("--id", help="existing document id or page slug to push a new revision to")
    ap.add_argument(
        "--owner",
        help="owner name (default: 'admin' on create, existing owner on update)",
    )
    ap.add_argument("--ttl", help="retention duration, e.g. 10m, 24h, 7d")
    data(ap, suppress=True)
    ap.set_defaults(run=cmd_admin_push)

    ap = admin_sub.add_parser("unpublish", help="delete any document and retire its page address")
    ap.add_argument("id", help="document id or page slug")
    data(ap, suppress=True)
    ap.set_defaults(run=cmd_admin_unpublish)
    return parser


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    # A command to capture follows `--`; split it off so that its options are
    # never taken for ours.
    tail = None
    if "--" in argv:
        split = argv.index("--")
        argv, tail = argv[:split], argv[split + 1 :]

    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command == "capture":
        if not tail:
            parser.error("capture needs a command after --")
        args.argv = tail
    elif tail is not None:
        parser.error("unexpected arguments after --")
    if args.command == "token" and args.action != "list" and not args.name:
        parser.error("token add and revoke need a name")

    try:
        return args.run(args)
    except CheckFailed as e:
        _print_problems(e.problems, sys.stderr)
        print(f"error: {e}", file=sys.stderr)
        return 1
    except SidecarError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
