# Copyright 2026 The sidecar developers
# SPDX-License-Identifier: MIT

"""Local live-reload preview server for `sidecar watch`."""

from __future__ import annotations

import hashlib
import json
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from .. import operations, page
from ..errors import CheckFailed, SidecarError
from .app import SECURITY_HEADERS

WATCH_STATIC = {
    "ui.css": ("text/css; charset=utf-8", page.ui_css),
    "host.css": ("text/css; charset=utf-8", page.host_css),
    "ui.js": ("text/javascript; charset=utf-8", page.ui_js),
    "host.js": ("text/javascript; charset=utf-8", page.host_js),
    "watch.js": ("text/javascript; charset=utf-8", page.watch_js),
}


def fingerprint(document: Path) -> str:
    """Return a cheap change token over the document and its captures/ folder."""
    h = hashlib.sha256()
    paths = [document]
    captures = document.parent / "captures"
    if captures.is_dir():
        paths.extend(sorted(p for p in captures.rglob("*") if p.is_file()))
    for p in paths:
        try:
            st = p.stat()
            h.update(f"{p}:{st.st_mtime_ns}:{st.st_size}\n".encode())
        except OSError:
            h.update(f"{p}:missing\n".encode())
    return h.hexdigest()[:16]


def make_watch_server(
    document: Path, host: str, port: int, repo: str | None = None
) -> ThreadingHTTPServer:
    doc_path = Path(document).resolve()

    class WatchHandler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "sidecar-watch"
        sys_version = ""

        def log_message(self, format, *args) -> None:
            # Keep terminal output quiet during polling.
            return

        def reply(self, status: int, body: bytes | str, content_type: str) -> None:
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            for name, value in SECURITY_HEADERS.items():
                self.send_header(name, value)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def reply_json(self, status: int, value: dict) -> None:
            self.reply(
                status,
                json.dumps(value, ensure_ascii=False),
                "application/json; charset=utf-8",
            )

        def do_GET(self) -> None:
            path = urlsplit(self.path).path
            if path == "/":
                return self.reply(HTTPStatus.OK, page.watch_page(), "text/html; charset=utf-8")
            if path == "/watch-version":
                return self.reply_json(HTTPStatus.OK, {"version": fingerprint(doc_path)})
            if path == "/watch.json":
                version = fingerprint(doc_path)
                try:
                    _, _, resolved, warnings = operations.prepare(doc_path, repo)
                    return self.reply_json(
                        HTTPStatus.OK,
                        {
                            "version": version,
                            "resolved": resolved,
                            "warnings": [w.as_dict() for w in warnings],
                        },
                    )
                except CheckFailed as e:
                    return self.reply_json(
                        HTTPStatus.OK,
                        {
                            "version": version,
                            "error": str(e),
                            "problems": [p.as_dict() for p in e.problems],
                        },
                    )
                except SidecarError as e:
                    return self.reply_json(
                        HTTPStatus.OK,
                        {"version": version, "error": str(e), "problems": []},
                    )
            if path.startswith("/static/"):
                name = path[len("/static/") :]
                if name in WATCH_STATIC:
                    ctype, loader = WATCH_STATIC[name]
                    return self.reply(HTTPStatus.OK, loader(), ctype)
            self.reply(HTTPStatus.NOT_FOUND, "not found\n", "text/plain; charset=utf-8")

        do_HEAD = do_GET

    server = ThreadingHTTPServer((host, port), WatchHandler)
    server.daemon_threads = True
    return server
