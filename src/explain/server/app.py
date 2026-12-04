# Copyright 2026 The explain developers
# SPDX-License-Identifier: MIT

"""HTTP server: stores pushed walkthroughs and serves the viewer.

- /api/ is for agents and requires a bearer token on every request. Agents
  address a document by <project>/<change>/<patchset>. Any token can read;
  only the token that first pushed a document can push to it or delete it.
- Pages are public to whoever knows the slug: /<slug> is the viewer and
  /<slug>.json the document it shows. There is no listing and nothing links
  to a slug, so a page is found only by being told its address.

The server sets no cookies and has no browser-side state.
"""

from __future__ import annotations

import json
import re
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from .. import page
from ..document.check import check_push
from .store import Key, NotOwner, Store, valid_key

MAX_PUSH_BYTES = 8 * 1024 * 1024
MAX_REPORTED_PROBLEMS = 20
SOCKET_TIMEOUT_SECONDS = 30
STATIC = {
    "ui.css": ("text/css; charset=utf-8", page.ui_css),
    "host.css": ("text/css; charset=utf-8", page.host_css),
    "ui.js": ("text/javascript; charset=utf-8", page.ui_js),
    "host.js": ("text/javascript; charset=utf-8", page.host_js),
}
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; "
        "connect-src 'self'; img-src 'self'; form-action 'none'; "
        "base-uri 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    # Keeps the slug out of the Referer header of outgoing links.
    "Referrer-Policy": "no-referrer",
    "X-Robots-Tag": "noindex, nofollow, noarchive",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "no-store",
}
DOC_API_RE = re.compile(r"^/api/docs/([^/]+)/([^/]+)/([^/]+)$")
PAGE_RE = re.compile(r"^/([a-z]+)(\.json)?$")
LOGGED_PATHS = {"/healthz", "/robots.txt", "/api/docs"}
LOGGED_PREFIXES = ("/api/docs/", "/static/")


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "explain"
    sys_version = ""
    timeout = SOCKET_TIMEOUT_SECONDS

    store: Store
    # When set, requests for any other Host are refused.
    hostname: str | None
    # Whether to tell browsers to insist on https for this host.
    hsts: bool

    # --- Plumbing ----------------------------------------------------------

    def reply(
        self,
        status: int,
        body: bytes | str = b"",
        content_type: str = "text/plain; charset=utf-8",
        headers: dict | None = None,
    ) -> None:
        if isinstance(body, str):
            body = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        fixed = dict(SECURITY_HEADERS)
        if self.hsts:
            fixed["Strict-Transport-Security"] = "max-age=31536000"
        for name, value in {**fixed, **(headers or {})}.items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def reply_json(self, status: int, value) -> None:
        self.reply(status, json.dumps(value, ensure_ascii=False), "application/json; charset=utf-8")

    def not_found(self) -> None:
        self.reply(HTTPStatus.NOT_FOUND, "not found\n")

    def refuse(self, status: int, message: str) -> None:
        """Reply without reading the request body, then drop the connection."""
        self.close_connection = True
        self.reply_json(status, {"error": message})

    # A slug grants access to its page, so request targets are logged only for
    # routes that cannot hold one. Both hooks also run for malformed requests,
    # before `path` and `command` are set.
    def log_request(self, code="-", size="-") -> None:
        target = urlsplit(getattr(self, "path", None) or "").path
        if not (target in LOGGED_PATHS or target.startswith(LOGGED_PREFIXES)):
            target = "<page>"
        self.log_message('"%s %s" %s', getattr(self, "command", None) or "-", target, code)

    def log_error(self, format, *args) -> None:
        # The standard handler passes the raw request line here.
        code = args[0] if format.startswith("code ") and args else "-"
        self.log_message("request error %s", code)

    def host_allowed(self) -> bool:
        # Host names are case-insensitive, and browsers send them lowercased.
        return (
            self.hostname is None or self.headers.get("Host", "").lower() == self.hostname.lower()
        )

    def bearer(self) -> tuple[str, str] | None:
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            return None
        return self.store.check_token(token.strip())

    def authorize(self, write: bool) -> str | None:
        """Return the token name; reply and return None when not allowed."""
        auth = self.bearer()
        if auth is None:
            self.refuse(HTTPStatus.UNAUTHORIZED, "a token is required")
            return None
        if write and auth[1] != "write":
            self.refuse(HTTPStatus.FORBIDDEN, "a write token is required")
            return None
        return auth[0]

    def doc_key(self) -> Key | None:
        m = DOC_API_RE.match(urlsplit(self.path).path)
        return m.groups() if m and valid_key(m.groups()) else None

    @staticmethod
    def parse_rev(query: dict) -> tuple[bool, int | None]:
        rev = query.get("rev", [None])[0]
        if rev is None:
            return True, None
        if not rev.isdecimal() or len(rev) > 9:
            return False, None
        return True, int(rev)

    # --- Routing -----------------------------------------------------------

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        path, query = url.path, parse_qs(url.query)

        if path == "/healthz":
            return self.reply(HTTPStatus.OK, "ok\n")
        if not self.host_allowed():
            return self.refuse(HTTPStatus.MISDIRECTED_REQUEST, "unknown host")
        if path.startswith("/api/"):
            return self.get_api(path, query)
        if path == "/robots.txt":
            return self.reply(HTTPStatus.OK, "User-agent: *\nDisallow: /\n")
        if path.startswith("/static/"):
            name = path[len("/static/") :]
            if name not in STATIC:
                return self.not_found()
            content_type, load = STATIC[name]
            return self.reply(
                HTTPStatus.OK,
                load(),
                content_type,
                {"Cache-Control": "no-cache"},
            )
        self.get_page(path, query)

    do_HEAD = do_GET

    def get_page(self, path: str, query: dict) -> None:
        """Public access by slug."""
        m = PAGE_RE.match(path)
        target = self.store.by_slug(m.group(1)) if m else None
        if target is None:
            return self.not_found()
        if not m.group(2):
            return self.reply(HTTPStatus.OK, page.viewer_page(), "text/html; charset=utf-8")
        ok, rev = self.parse_rev(query)
        doc = self.store.get(target, rev) if ok else None
        if doc is None:
            return self.not_found()
        # Only what the viewer shows; who pushed and the agent-side document
        # stay behind the API.
        self.reply_json(
            HTTPStatus.OK,
            {
                "meta": {"rev": doc["meta"]["rev"], "pushed_at": doc["meta"]["pushed_at"]},
                "resolved": doc["resolved"],
            },
        )

    def get_api(self, path: str, query: dict) -> None:
        if self.authorize(write=False) is None:
            return None
        if path == "/api/docs":
            return self.reply_json(HTTPStatus.OK, {"docs": self.store.list()})
        key = self.doc_key()
        ok, rev = self.parse_rev(query)
        doc = self.store.get(key, rev) if key and ok else None
        if doc is None:
            return self.reply_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        doc["revisions"] = self.store.revisions(key)
        self.reply_json(HTTPStatus.OK, doc)

    def do_PUT(self) -> None:
        if not self.host_allowed():
            return self.refuse(HTTPStatus.MISDIRECTED_REQUEST, "unknown host")
        name = self.authorize(write=True)
        if name is None:
            return None
        key = self.doc_key()
        if key is None:
            return self.refuse(HTTPStatus.NOT_FOUND, "not found")
        # Checked again under the store's lock; this avoids reading the body.
        owner = self.store.owner(key)
        if owner not in (None, name):
            return self.refuse(HTTPStatus.FORBIDDEN, f"the document belongs to {owner}")
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            return self.refuse(HTTPStatus.LENGTH_REQUIRED, "Content-Length required")
        if not 0 <= length <= MAX_PUSH_BYTES:
            return self.refuse(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "body too large")
        try:
            payload = json.loads(self.rfile.read(length))
        except (ValueError, RecursionError):
            return self.reply_json(HTTPStatus.BAD_REQUEST, {"error": "invalid JSON"})
        problems = check_push(payload, key)
        if problems:
            details = [str(p) for p in problems[:MAX_REPORTED_PROBLEMS]]
            return self.reply_json(
                HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid document", "details": details}
            )
        try:
            meta = self.store.put(key, payload, pushed_by=name)
        except NotOwner as e:
            return self.reply_json(HTTPStatus.FORBIDDEN, {"error": str(e)})
        self.reply_json(HTTPStatus.CREATED, {**meta, "path": f"/{meta['slug']}"})

    def do_DELETE(self) -> None:
        if not self.host_allowed():
            return self.refuse(HTTPStatus.MISDIRECTED_REQUEST, "unknown host")
        name = self.authorize(write=True)
        if name is None:
            return None
        key = self.doc_key()
        try:
            deleted = key is not None and self.store.delete(key, deleted_by=name)
        except NotOwner as e:
            return self.reply_json(HTTPStatus.FORBIDDEN, {"error": str(e)})
        if not deleted:
            return self.reply_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        self.reply_json(HTTPStatus.OK, {"deleted": "/".join(key)})


def make_server(
    store: Store, host: str, port: int, hostname: str | None = None, hsts: bool = True
) -> ThreadingHTTPServer:
    handler = type(
        "BoundHandler",
        (Handler,),
        {
            "store": store,
            "hostname": hostname,
            "hsts": hsts,
        },
    )
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server
