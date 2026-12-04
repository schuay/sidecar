"""Command line: build, push and pull walkthroughs; run and administer the
server."""

from __future__ import annotations

import argparse
import getpass
import json
import os
import sys
from pathlib import Path

from . import client, page
from .resolve import ResolveError, resolve
from .server import make_server
from .store import Store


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


def cmd_serve(args) -> int:
    store = Store(args.data)
    if not store.has_password():
        print("warning: no reader password set; browsers cannot sign in "
              "(run `explain password`)", file=sys.stderr)
    server = make_server(store, args.host, args.port,
                         secure_cookies=not args.insecure_cookies,
                         hostname=args.hostname)
    print(f"serving on {args.host}:{args.port}, data in {args.data}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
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


def cmd_password(args) -> int:
    if sys.stdin.isatty():
        password = getpass.getpass("New reader password: ")
        if password != getpass.getpass("Repeat: "):
            print("passwords differ", file=sys.stderr)
            return 1
    else:
        password = sys.stdin.readline().rstrip("\n")
    if len(password) < 12:
        print("use at least 12 characters", file=sys.stderr)
        return 1
    Store(args.data).set_password(password)
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="explain", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    def data_arg(p):
        p.add_argument("--data", type=Path,
                       default=Path(os.environ.get("EXPLAIN_DATA", "data")),
                       help="server data directory (default: $EXPLAIN_DATA or ./data)")

    p = sub.add_parser("build", help="write a self-contained page")
    p.add_argument("document", type=Path)
    p.add_argument("-o", "--output", type=Path, default=Path("dist/index.html"))
    p.add_argument("--repo", help="checkout that has the change's commit")
    p.set_defaults(run=cmd_build)

    p = sub.add_parser("push", help="resolve and store on the server")
    p.add_argument("document", type=Path)
    p.add_argument("--server", help="base URL (default: $EXPLAIN_SERVER)")
    p.add_argument("--repo", help="checkout that has the change's commit")
    p.add_argument("--id", help="<project>/<change> (default: from the document)")
    p.set_defaults(run=cmd_push)

    p = sub.add_parser("pull", help="fetch a stored document for editing")
    p.add_argument("id", help="<project>/<change>")
    p.add_argument("directory", type=Path)
    p.add_argument("--server", help="base URL (default: $EXPLAIN_SERVER)")
    p.add_argument("--rev", type=int)
    p.set_defaults(run=cmd_pull)

    p = sub.add_parser("serve", help="run the server")
    data_arg(p)
    p.add_argument("--host", default="0.0.0.0")
    p.add_argument("--port", type=int, default=8080)
    p.add_argument("--hostname", default=os.environ.get("EXPLAIN_HOSTNAME"),
                   help="refuse requests for any other Host "
                        "(default: $EXPLAIN_HOSTNAME, else no check)")
    p.add_argument("--insecure-cookies", action="store_true",
                   help="send the session cookie over plain http (local testing)")
    p.set_defaults(run=cmd_serve)

    p = sub.add_parser("token", help="manage agent tokens")
    data_arg(p)
    p.add_argument("action", choices=["add", "list", "revoke"])
    p.add_argument("name", nargs="?")
    p.add_argument("--read-only", action="store_true")
    p.set_defaults(run=cmd_token)

    p = sub.add_parser("password", help="set the reader password")
    data_arg(p)
    p.set_defaults(run=cmd_password)

    args = parser.parse_args()
    if args.command == "token" and args.action != "list" and not args.name:
        parser.error("token add/revoke need a name")
    try:
        return args.run(args)
    except (ResolveError, client.ClientError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
