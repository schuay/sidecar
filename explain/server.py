"""HTTP server: stores pushed walkthroughs and serves the viewer.

Two kinds of client, kept apart:

- Agents use /api/docs/ with a bearer token and address a document by
  <project>/<change>.
- Browsers sign in with the reader password, get a session cookie, and
  address a document by its random slug. A session can read, never write.

Without a session every page redirects to the sign-in page, whether or not
the address exists.
"""

from __future__ import annotations

import json
import re
import threading
import time
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, urlsplit

from . import page
from .schema import validate_push
from .store import SESSION_SECONDS, Store, valid_id

MAX_PUSH_BYTES = 8 * 1024 * 1024
MAX_FORM_BYTES = 4096
SOCKET_TIMEOUT_SECONDS = 30
STATIC = {
    "viewer.css": "text/css; charset=utf-8",
    "site.css": "text/css; charset=utf-8",
    "viewer.js": "text/javascript; charset=utf-8",
    "theme.js": "text/javascript; charset=utf-8",
}
SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; script-src 'self'; style-src 'self'; "
        "connect-src 'self'; img-src 'self'; form-action 'self'; "
        "base-uri 'none'; frame-ancestors 'none'"),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cross-Origin-Opener-Policy": "same-origin",
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cache-Control": "no-store",
}
DOC_API_RE = re.compile(r"^/api/docs/([^/]+)/([^/]+)$")
VIEW_API_RE = re.compile(r"^/api/view/([^/]+)$")
NEXT_RE = re.compile(r"^/[A-Za-z0-9._~/?=&%-]*$")


class LoginThrottle:
    """Delays sign-in attempts after failures, for all clients alike."""

    def __init__(self):
        self._lock = threading.Lock()
        self._failures = 0
        self._blocked_until = 0.0

    def blocked(self) -> bool:
        with self._lock:
            return time.monotonic() < self._blocked_until

    def record(self, ok: bool) -> None:
        with self._lock:
            if ok:
                self._failures = 0
                return
            self._failures += 1
            if self._failures >= 3:
                delay = min(2 ** (self._failures - 3), 300)
                self._blocked_until = time.monotonic() + delay


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "explain"
    sys_version = ""
    timeout = SOCKET_TIMEOUT_SECONDS

    store: Store
    throttle: LoginThrottle
    secure_cookies: bool
    # When set, requests for any other Host are refused.
    hostname: str | None

    # --- Plumbing ----------------------------------------------------------

    def reply(self, status: int, body: bytes | str = b"",
              content_type: str = "text/plain; charset=utf-8",
              headers: dict | None = None) -> None:
        if isinstance(body, str):
            body = body.encode()
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        fixed = dict(SECURITY_HEADERS)
        if self.secure_cookies:
            fixed["Strict-Transport-Security"] = "max-age=31536000"
        for name, value in {**fixed, **(headers or {})}.items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def reply_json(self, status: int, value) -> None:
        self.reply(status, json.dumps(value, ensure_ascii=False),
                   "application/json; charset=utf-8")

    def reply_html(self, status: int, text: str) -> None:
        self.reply(status, text, "text/html; charset=utf-8")

    def redirect(self, location: str, headers: dict | None = None) -> None:
        self.reply(HTTPStatus.SEE_OTHER, headers={"Location": location, **(headers or {})})

    def refuse(self, status: int, message: str) -> None:
        """Reply without reading the request body, then drop the connection."""
        self.close_connection = True
        self.reply_json(status, {"error": message})

    def read_body(self, limit: int) -> bytes | None:
        """Read the request body; reply and return None when unacceptable."""
        try:
            length = int(self.headers.get("Content-Length", ""))
        except ValueError:
            self.refuse(HTTPStatus.LENGTH_REQUIRED, "Content-Length required")
            return None
        if not 0 <= length <= limit:
            self.refuse(HTTPStatus.REQUEST_ENTITY_TOO_LARGE, "body too large")
            return None
        return self.rfile.read(length)

    def host_allowed(self) -> bool:
        return self.hostname is None or self.headers.get("Host") == self.hostname

    # --- Authentication ----------------------------------------------------

    def bearer(self) -> tuple[str, str] | None:
        scheme, _, token = self.headers.get("Authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            return None
        return self.store.check_token(token.strip())

    @property
    def cookie_name(self) -> str:
        # The __Host- prefix stops other subdomains from setting this cookie.
        return "__Host-explain" if self.secure_cookies else "explain"

    def session_token(self) -> str | None:
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", ""))
        except CookieError:
            return None
        return cookie[self.cookie_name].value if self.cookie_name in cookie else None

    def signed_in(self) -> bool:
        token = self.session_token()
        return bool(token) and self.store.check_session(token)

    def same_origin(self) -> bool:
        """Reject form posts sent from other sites."""
        origin = self.headers.get("Origin")
        if origin is None:
            return True
        return urlsplit(origin).netloc == self.headers.get("Host")

    def cookie_header(self, value: str, max_age: int) -> str:
        secure = "; Secure" if self.secure_cookies else ""
        return (f"{self.cookie_name}={value}; Path=/; Max-Age={max_age}; "
                f"HttpOnly; SameSite=Lax{secure}")

    # --- Routing -----------------------------------------------------------

    def do_GET(self) -> None:
        url = urlsplit(self.path)
        path, query = url.path, parse_qs(url.query)

        if path == "/healthz":
            return self.reply(HTTPStatus.OK, "ok\n")
        if not self.host_allowed():
            return self.refuse(HTTPStatus.MISDIRECTED_REQUEST, "unknown host")
        if path.startswith("/static/"):
            return self.get_static(path[len("/static/"):])
        if path == "/login":
            return self.reply_html(HTTPStatus.OK, page.login_page(
                safe_next(query.get("next", ["/"])[0])))
        if path.startswith("/api/docs"):
            return self.get_docs_api(path, query)
        if path.startswith("/api/"):
            return self.get_view_api(path, query)

        if not self.signed_in():
            return self.redirect(f"/login?next={quote(safe_next(self.path), safe='')}")
        if path == "/":
            return self.reply_html(HTTPStatus.OK, page.index_page(self.store.list()))
        if self.store.by_slug(path[1:]):
            return self.reply_html(HTTPStatus.OK, page.viewer_page())
        self.reply(HTTPStatus.NOT_FOUND, "not found\n")

    do_HEAD = do_GET

    def get_static(self, name: str) -> None:
        if name not in STATIC:
            return self.reply(HTTPStatus.NOT_FOUND, "not found\n")
        self.reply(HTTPStatus.OK, (page.VIEWER / name).read_bytes(), STATIC[name],
                   {"Cache-Control": "no-cache"})

    @staticmethod
    def parse_rev(query: dict) -> tuple[bool, int | None]:
        rev = query.get("rev", [None])[0]
        if rev is None:
            return True, None
        if not rev.isdecimal() or len(rev) > 9:
            return False, None
        return True, int(rev)

    def get_docs_api(self, path: str, query: dict) -> None:
        """Agent read access, by <project>/<change>."""
        if self.bearer() is None:
            return self.reply_json(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
        if path == "/api/docs":
            return self.reply_json(HTTPStatus.OK, {"docs": self.store.list()})
        m = DOC_API_RE.match(path)
        ok, rev = self.parse_rev(query)
        if not m or not valid_id(*m.groups()) or not ok:
            return self.reply_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        doc = self.store.get(*m.groups(), rev)
        if doc is None:
            return self.reply_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        doc["revisions"] = self.store.revisions(*m.groups())
        self.reply_json(HTTPStatus.OK, doc)

    def get_view_api(self, path: str, query: dict) -> None:
        """Browser read access, by slug. Returns only what the viewer shows."""
        if not self.signed_in():
            return self.reply_json(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
        m = VIEW_API_RE.match(path)
        target = self.store.by_slug(m.group(1)) if m else None
        ok, rev = self.parse_rev(query)
        doc = self.store.get(*target, rev) if target and ok else None
        if doc is None:
            return self.reply_json(HTTPStatus.NOT_FOUND, {"error": "not found"})
        self.reply_json(HTTPStatus.OK, {
            "meta": doc["meta"],
            "resolved": doc["resolved"],
            "revisions": self.store.revisions(*target),
        })

    def do_PUT(self) -> None:
        if not self.host_allowed():
            return self.refuse(HTTPStatus.MISDIRECTED_REQUEST, "unknown host")
        m = DOC_API_RE.match(urlsplit(self.path).path)
        if not m or not valid_id(*m.groups()):
            return self.refuse(HTTPStatus.NOT_FOUND, "not found")
        auth = self.bearer()
        if auth is None:
            return self.refuse(HTTPStatus.UNAUTHORIZED, "a write token is required")
        if auth[1] != "write":
            return self.refuse(HTTPStatus.FORBIDDEN, "a write token is required")
        body = self.read_body(MAX_PUSH_BYTES)
        if body is None:
            return
        try:
            payload = json.loads(body)
        except (ValueError, RecursionError):
            return self.reply_json(HTTPStatus.BAD_REQUEST, {"error": "invalid JSON"})
        errors = validate_push(payload)
        if errors:
            return self.reply_json(HTTPStatus.UNPROCESSABLE_ENTITY,
                                   {"error": "invalid document", "details": errors})
        meta = self.store.put(*m.groups(), payload, pushed_by=auth[0])
        self.reply_json(HTTPStatus.CREATED, {**meta, "path": f"/{meta['slug']}"})

    def do_POST(self) -> None:
        path = urlsplit(self.path).path
        if (path not in ("/login", "/logout") or not self.host_allowed()
                or not self.same_origin()):
            return self.refuse(HTTPStatus.FORBIDDEN, "forbidden")
        body = self.read_body(MAX_FORM_BYTES)
        if body is None:
            return
        form = parse_qs(body.decode(errors="replace"))

        if path == "/logout":
            token = self.session_token()
            if token:
                self.store.drop_session(token)
            return self.redirect("/login", {"Set-Cookie": self.cookie_header("", 0)})

        next_path = safe_next(form.get("next", ["/"])[0])
        if self.throttle.blocked():
            return self.reply_html(HTTPStatus.TOO_MANY_REQUESTS, page.login_page(
                next_path, "Too many attempts. Try again shortly."))
        ok = self.store.check_password(form.get("password", [""])[0])
        self.throttle.record(ok)
        if not ok:
            return self.reply_html(HTTPStatus.UNAUTHORIZED, page.login_page(
                next_path, "Wrong password."))
        cookie = self.cookie_header(self.store.create_session(), SESSION_SECONDS)
        self.redirect(next_path, {"Set-Cookie": cookie})


def safe_next(value: str) -> str:
    """Only allow redirects to a path on this site."""
    if NEXT_RE.match(value) and not value.startswith("//"):
        return value
    return "/"


def make_server(store: Store, host: str, port: int, secure_cookies: bool = True,
                hostname: str | None = None) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {
        "store": store,
        "throttle": LoginThrottle(),
        "secure_cookies": secure_cookies,
        "hostname": hostname,
    })
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server
