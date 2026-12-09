# SPDX-License-Identifier: MIT

"""HTTP server: stores pushed walkthroughs and serves the viewer.

- /api/ is for agents and requires a bearer token on every request.
  - POST /api/docs creates a new document (rev 1) with an opaque server id.
  - PUT /api/docs/<id> pushes a new revision to an existing document (owner only).
  - GET /api/docs and GET /api/docs/<id> read stored documents (owner only).
  - DELETE /api/docs/<id> removes a document and retires its slug (owner only).
- Pages are public to whoever knows the slug: /<slug> is the viewer and
  /<slug>.json the document it shows. There is no listing and nothing links
  to a slug, so a page is found only by being told its address.

The server sets no cookies and has no browser-side state.
"""

from __future__ import annotations

import json
import re
import socket
import sys
import threading
from collections.abc import Sequence
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from .. import page
from ..config import DEFAULT_SWEEP_INTERVAL_SECONDS
from ..document.check import check_push
from .store import NotOwner, Store, valid_doc_id

MAX_PUSH_BYTES = 8 * 1024 * 1024
MAX_REPORTED_PROBLEMS = 20
SOCKET_TIMEOUT_SECONDS = 30
STATIC = page.STATIC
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
DOC_API_RE = re.compile(r"^/api/docs/([^/]+)$")
PAGE_RE = re.compile(r"^/([a-z]+)(\.json)?$")
STATIC_PREFIX = "/static/"
LOGGED_PATHS = {"/healthz", "/robots.txt", "/api/docs"}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    default_request_version = "HTTP/1.1"
    server_version = "sidecar"
    sys_version = ""
    timeout = SOCKET_TIMEOUT_SECONDS

    store: Store
    # Lowercased accepted Host names; the first is canonical. When empty,
    # any Host is accepted and no page URLs are returned.
    hostnames: tuple[str, ...]
    # Whether to tell browsers to insist on https for this host.
    hsts: bool
    # Whether the current request has a body that has not been read.
    body_pending = False

    # --- Plumbing ----------------------------------------------------------

    def parse_request(self) -> bool:
        ok = super().parse_request()
        self.body_pending = ok and (
            "Transfer-Encoding" in self.headers
            or self.headers.get("Content-Length", "0").strip() != "0"
        )
        return ok

    def reply(
        self,
        status: int,
        body: bytes | str = b"",
        content_type: str = "text/plain; charset=utf-8",
        headers: dict | None = None,
    ) -> None:
        if isinstance(body, str):
            body = body.encode()
        # An unread body would be parsed as the next request on the connection.
        if self.body_pending:
            self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        fixed = dict(SECURITY_HEADERS)
        if self.hsts:
            fixed["Strict-Transport-Security"] = "max-age=31536000"
        for name, value in {**fixed, **(headers or {})}.items():
            self.send_header(name, value)
        if self.close_connection:
            self.send_header("Connection", "close")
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

    def send_error(self, code, message=None, explain=None) -> None:
        """Report an error the standard handler found, such as a malformed
        request line or an unknown method. The standard page has none of the
        fixed headers and quotes the request."""
        self.log_error("code %d, message %s", code, message)
        self.close_connection = True
        self.reply(code, f"{HTTPStatus(code).phrase}\n")

    def loggable(self, target: str) -> bool:
        """Whether a request target cannot hold a slug. A slug grants access
        to its page, and it has the form of a document id, so it may be sent
        in place of one."""
        if target in LOGGED_PATHS:
            return True
        if target.startswith(STATIC_PREFIX):
            return target[len(STATIC_PREFIX) :] in STATIC
        m = DOC_API_RE.match(target)
        return m is not None and valid_doc_id(m.group(1)) and self.store.by_slug(m.group(1)) is None

    # Both hooks also run for malformed requests, before `path` and `command`
    # are set.
    def log_request(self, code="-", size="-") -> None:
        target = urlsplit(getattr(self, "path", None) or "").path
        if not self.loggable(target):
            target = "<page>"
        self.log_message('"%s %s" %s', getattr(self, "command", None) or "-", target, code)

    def log_error(self, format, *args) -> None:
        # The standard handler passes the raw request line here.
        code = args[0] if format.startswith("code ") and args else "-"
        self.log_message("request error %s", code)

    def host_allowed(self) -> bool:
        # Host names are case-insensitive, and browsers send them lowercased.
        return not self.hostnames or self.headers.get("Host", "").lower() in self.hostnames

    def public_url(self, slug: str) -> str | None:
        """Canonical page URL when `--hostname` is set, else None."""
        if not self.hostnames:
            return None
        scheme = "https" if self.hsts else "http"
        return f"{scheme}://{self.hostnames[0]}/{slug}"

    def _doc_reply(self, meta: dict) -> dict:
        reply = {**meta, "path": f"/{meta['slug']}"}
        if url := self.public_url(meta["slug"]):
            reply["url"] = url
        return reply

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

    def doc_id(self) -> str | None:
        m = DOC_API_RE.match(urlsplit(self.path).path)
        return m.group(1) if m and valid_doc_id(m.group(1)) else None

    @staticmethod
    def parse_rev(query: dict) -> tuple[bool, int | None]:
        rev = query.get("rev", [None])[0]
        if rev is None:
            return True, None
        if not rev.isdecimal() or len(rev) > 9:
            return False, None
        return True, int(rev)

    def read_push_payload(self) -> dict | None:
        try:
            # Chunked bodies are not decoded, and a proxy that sees both
            # framings may not agree on where the body ends.
            if "Transfer-Encoding" in self.headers:
                raise ValueError
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self.refuse(HTTPStatus.LENGTH_REQUIRED, "Content-Length required")
            return None
        if not 0 <= length <= MAX_PUSH_BYTES:
            self.refuse(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "body too large")
            return None
        body = self.rfile.read(length)
        self.body_pending = False
        try:
            payload = json.loads(body)
        except (ValueError, RecursionError):
            self.reply_json(HTTPStatus.BAD_REQUEST, {"error": "invalid JSON"})
            return None
        problems = check_push(payload)
        if problems:
            details = [p.as_dict() for p in problems[:MAX_REPORTED_PROBLEMS]]
            self.reply_json(
                HTTPStatus.UNPROCESSABLE_ENTITY, {"error": "invalid document", "details": details}
            )
            return None
        return payload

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
        if path.startswith(STATIC_PREFIX):
            name = path[len(STATIC_PREFIX) :]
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
                "meta": {
                    "rev": doc["meta"]["rev"],
                    "pushed_at": doc["meta"]["pushed_at"],
                    "expires_at": doc["meta"].get("expires_at"),
                    "revisions": self.store.revision_summaries(target),
                },
                "resolved": doc["resolved"],
            },
        )

    def get_api(self, path: str, query: dict) -> None:
        name = self.authorize(write=False)
        if name is None:
            return None
        if path == "/api/docs":
            docs = self.store.list(owner=name)
            if self.hostnames:
                docs = [{**doc, "url": self.public_url(doc["slug"])} for doc in docs]
            return self.reply_json(HTTPStatus.OK, {"docs": docs})
        target = self.doc_id()
        ok, rev = self.parse_rev(query)
        owner = self.store.owner(target) if target else None
        if owner != name:
            return self.reply_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        doc = self.store.get(target, rev) if ok else None
        if doc is None or (doc.get("meta") or {}).get("owner") != name:
            return self.reply_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        doc["revisions"] = self.store.revisions(target)
        self.reply_json(HTTPStatus.OK, doc)

    def do_POST(self) -> None:
        if not self.host_allowed():
            return self.refuse(HTTPStatus.MISDIRECTED_REQUEST, "unknown host")
        path = urlsplit(self.path).path
        if not path.startswith("/api/"):
            return self.not_found()
        name = self.authorize(write=True)
        if name is None:
            return None
        if path != "/api/docs":
            return self.refuse(HTTPStatus.METHOD_NOT_ALLOWED, "method not allowed")
        payload = self.read_push_payload()
        if payload is None:
            return None
        meta = self.store.create(payload, pushed_by=name, ttl=payload.get("ttl"))
        self.reply_json(HTTPStatus.CREATED, self._doc_reply(meta))

    def do_PUT(self) -> None:
        if not self.host_allowed():
            return self.refuse(HTTPStatus.MISDIRECTED_REQUEST, "unknown host")
        name = self.authorize(write=True)
        if name is None:
            return None
        target = self.doc_id()
        if target is None:
            return self.refuse(HTTPStatus.NOT_FOUND, "not found")
        # Checked again under the store's lock; this avoids reading the body.
        owner = self.store.owner(target)
        if owner is None:
            return self.refuse(HTTPStatus.NOT_FOUND, "not found")
        if owner != name:
            return self.refuse(HTTPStatus.FORBIDDEN, f"the document belongs to {owner}")
        payload = self.read_push_payload()
        if payload is None:
            return None
        try:
            meta = self.store.update(target, payload, pushed_by=name, ttl=payload.get("ttl"))
        except NotOwner as e:
            return self.reply_json(HTTPStatus.FORBIDDEN, {"error": str(e)})
        if meta is None:
            return self.reply_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        self.reply_json(HTTPStatus.CREATED, self._doc_reply(meta))

    def do_DELETE(self) -> None:
        if not self.host_allowed():
            return self.refuse(HTTPStatus.MISDIRECTED_REQUEST, "unknown host")
        name = self.authorize(write=True)
        if name is None:
            return None
        target = self.doc_id()
        try:
            deleted = target is not None and self.store.delete(target, deleted_by=name)
        except NotOwner as e:
            return self.reply_json(HTTPStatus.FORBIDDEN, {"error": str(e)})
        if not deleted:
            return self.reply_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        self.reply_json(HTTPStatus.OK, {"deleted": target})


class SidecarServer(ThreadingHTTPServer):
    """ThreadingHTTPServer with an optional background retention sweeper."""

    def __init__(self, address, handler, store: Store, sweep_interval: float):
        # Set before binding: a failed bind calls server_close().
        self._sweep_stop = threading.Event()
        self._sweep_thread: threading.Thread | None = None
        if ":" in address[0]:
            self.address_family = socket.AF_INET6
        super().__init__(address, handler)
        self.daemon_threads = True
        self._store = store
        if sweep_interval > 0:
            self._sweep_thread = threading.Thread(
                target=self._sweep_loop, args=(sweep_interval,), daemon=True
            )
            self._sweep_thread.start()

    def _sweep_loop(self, interval: float) -> None:
        while not self._sweep_stop.wait(interval):
            try:
                self._store.sweep()
            except (OSError, ValueError) as e:
                print(f"sweep error: {e}", file=sys.stderr)

    def _stop_sweeper(self) -> None:
        self._sweep_stop.set()
        if self._sweep_thread is not None and self._sweep_thread.is_alive():
            self._sweep_thread.join(timeout=2)

    def shutdown(self) -> None:
        self._sweep_stop.set()
        super().shutdown()
        self._stop_sweeper()

    def server_close(self) -> None:
        self._stop_sweeper()
        super().server_close()


def make_server(
    store: Store,
    host: str,
    port: int,
    hostnames: Sequence[str] = (),
    hsts: bool = True,
    sweep_interval: float = DEFAULT_SWEEP_INTERVAL_SECONDS,
) -> SidecarServer:
    handler = type(
        "BoundHandler",
        (Handler,),
        {
            "store": store,
            "hostnames": tuple(name.lower() for name in hostnames),
            "hsts": hsts,
        },
    )
    return SidecarServer((host, port), handler, store, sweep_interval)
