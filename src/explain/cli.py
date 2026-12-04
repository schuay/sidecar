# Copyright 2026 The explain developers
# SPDX-License-Identifier: MIT

"""Command line: build, push and pull walkthroughs; run and administer the
server."""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import sys
from pathlib import Path

from . import client, page
from .document.resolve import ResolveError, resolve
from .server.app import make_server
from .server.store import Store


def cmd_build(args) -> int:
    document = args.document.resolve()
    resolved = resolve(json.loads(document.read_text()), document.parent, args.repo)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(page.standalone(resolved))
    print(f"wrote {args.output}")
    return 0


def _server_and_token(args) -> tuple[str, str]:
    server = args.server or os.environ.get("EXPLAIN_SERVER")
    token = os.environ.get("EXPLAIN_TOKEN")
    if not server:
        raise client.ClientError("no server: pass --server or set EXPLAIN_SERVER")
    if not token:
        raise client.ClientError("no token: set EXPLAIN_TOKEN")
    return server, token


def cmd_push(args) -> int:
    server, token = _server_and_token(args)
    meta = client.push(server, token, args.document, args.repo, args.id)
    print(f"{server.rstrip('/')}{meta['path']} (rev {meta['rev']})")
    return 0


def cmd_pull(args) -> int:
    server, token = _server_and_token(args)
    meta = client.pull(server, token, args.id, args.directory, args.rev)
    print(f"wrote {args.directory}/walkthrough.json (rev {meta['rev']})")
    return 0


def cmd_list(args) -> int:
    server, token = _server_and_token(args)
    for doc in client.list_docs(server, token):
        print(
            f"{doc['project']}/{doc['change']}\t{server.rstrip('/')}/{doc['slug']}"
            f"\trev {doc['rev']}\t{doc['title']}"
        )
    return 0


def cmd_unpublish(args) -> int:
    server, token = _server_and_token(args)
    client.unpublish(server, token, args.id)
    print(f"removed {args.id}")
    return 0


def cmd_serve(args) -> int:
    server = make_server(
        Store(args.data), args.host, args.port, hostname=args.hostname, hsts=not args.no_hsts
    )
    print(f"serving on {args.host}:{args.port}, data in {args.data}", flush=True)
    with contextlib.suppress(KeyboardInterrupt):
        server.serve_forever()
    return 0


def cmd_token(args) -> int:
    store = Store(args.data)
    if args.action == "add":
        token = store.add_token(args.name, "read" if args.read_only else "write")
        print(token)
    elif args.action == "revoke":
        if not store.revoke_token(args.name):
            print(f"no token named {args.name!r}", file=sys.stderr)
            return 1
    else:
        for name, entry in sorted(store.tokens().items()):
            print(f"{name}\t{entry['scope']}\t{entry['created']}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="explain", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    def data_arg(p):
        p.add_argument(
            "--data",
            type=Path,
            default=Path(os.environ.get("EXPLAIN_DATA", "data")),
            help="server data directory (default: $EXPLAIN_DATA or ./data)",
        )

    def server_arg(p):
        p.add_argument("--server", help="base URL (default: $EXPLAIN_SERVER)")

    p = sub.add_parser("build", help="write a self-contained page")
    p.add_argument("document", type=Path)
    p.add_argument("-o", "--output", type=Path, default=Path("dist/index.html"))
    p.add_argument("--repo", help="checkout that has the change's commit")
    p.set_defaults(run=cmd_build)

    p = sub.add_parser("push", help="resolve and store on the server")
    p.add_argument("document", type=Path)
    server_arg(p)
    p.add_argument("--repo", help="checkout that has the change's commit")
    p.add_argument("--id", help="<project>/<change> (default: from the document)")
    p.set_defaults(run=cmd_push)

    p = sub.add_parser("pull", help="fetch a stored document for editing")
    p.add_argument("id", help="<project>/<change>")
    p.add_argument("directory", type=Path)
    server_arg(p)
    p.add_argument("--rev", type=int)
    p.set_defaults(run=cmd_pull)

    p = sub.add_parser("list", help="list stored documents and their pages")
    server_arg(p)
    p.set_defaults(run=cmd_list)

    p = sub.add_parser("unpublish", help="delete a document and retire its page address")
    p.add_argument("id", help="<project>/<change>")
    server_arg(p)
    p.set_defaults(run=cmd_unpublish)

    p = sub.add_parser("serve", help="run the server")
    data_arg(p)
    # The server is meant to run in a container behind a proxy.
    p.add_argument("--host", default="0.0.0.0")  # noqa: S104
    p.add_argument("--port", type=int, default=8080)
    p.add_argument(
        "--hostname",
        default=os.environ.get("EXPLAIN_HOSTNAME"),
        help="refuse requests for any other Host (default: $EXPLAIN_HOSTNAME, else no check)",
    )
    p.add_argument(
        "--no-hsts", action="store_true", help="omit Strict-Transport-Security (plain http testing)"
    )
    p.set_defaults(run=cmd_serve)

    p = sub.add_parser("token", help="manage agent tokens")
    data_arg(p)
    p.add_argument("action", choices=["add", "list", "revoke"])
    p.add_argument("name", nargs="?")
    p.add_argument("--read-only", action="store_true")
    p.set_defaults(run=cmd_token)

    args = parser.parse_args()
    if args.command == "token" and args.action != "list" and not args.name:
        parser.error("token add/revoke need a name")
    try:
        return args.run(args)
    except (ResolveError, client.ClientError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
