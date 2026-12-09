# SPDX-License-Identifier: MIT

"""End-to-end tests of the server over HTTP. Run: python3 -m unittest"""

import contextlib
import http.client
import io
import json
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sidecar.document.check import check_push
from sidecar.server import admin
from sidecar.server.app import make_server
from sidecar.server.store import NotOwner, Store, valid_doc_id
from sidecar.watch import make_watch_server

GERRIT = {
    "host": "example.org",
    "project": "v8/v8",
    "number": 1,
    "patchset": 1,
}


def source(patchset=1):
    pane = {"kind": "source", "path": "src/a.cc", "ranges": [[1, 1]]}
    capture = {"kind": "capture", "file": "captures/out.txt", "ranges": [[1, 1]]}
    return {
        "version": 1,
        "title": "Agent-side title",
        "summary": {"what": "Lede.", "why": "Why.", "how": "How."},
        "anchor": {
            "commit": "0123456789" * 4,
            "gerrit": {**GERRIT, "patchset": patchset},
        },
        "captures": {"captures/out.txt": {"command": ["d8", "test.js"]}},
        "sections": [
            {
                "id": "one",
                "kicker": "Part 1",
                "title": "One",
                "blocks": [
                    {"type": "figure", "id": "fig-a", "panes": [pane]},
                    {"type": "figure", "id": "fig-b", "panes": [capture]},
                ],
            }
        ],
    }


def outline(text="what it does", end=1, n=1):
    """A resolved file's outline with one mark."""
    return {
        "lang": "cpp",
        "segments": [{"start": 1, "end": 1, "rows": [{"n": n, "t": "add", "text": "int a;"}]}],
        "marks": [{"start": 1, "end": end, "text": text}],
    }


def payload(patchset=1, ttl=None):
    row = {"n": 1, "t": "add", "text": "<script>alert(1)</script>"}
    pane = {
        "kind": "source",
        "lang": "cpp",
        "path": "src/a.cc",
        "rev": f"PS{patchset}",
        "link": f"https://example.org/c/1/{patchset}/src/a.cc#1",
        "segments": [{"start": 1, "end": 1, "rows": [row]}],
    }
    cap_pane = {
        "kind": "capture",
        "lang": "",
        "path": "captures/out.txt",
        "command": "d8 test.js",
        "segments": [{"start": 1, "end": 1, "rows": [{"n": 1, "t": "ctx", "text": "hello"}]}],
    }
    figure = {
        "type": "figure",
        "id": "fig-a",
        "panes": [pane, cap_pane],
        "notes": [
            {
                "text": "note",
                "status": "verified",
                "anchors": [
                    {"pane": 0, "start": 1, "end": 1},
                    {"pane": 1, "start": 1, "end": 1},
                ],
            }
        ],
    }
    out = {
        "source": source(patchset),
        "captures": {"captures/out.txt": "hello"},
        "resolved": {
            "version": 1,
            "title": "A <b>title</b>",
            "summary": {"what": "Lede.", "why": "Why.", "how": "How."},
            "anchor": {
                "commit": "0123456789" * 4,
                "label": f"CL 1 · PS{patchset}",
                "component": "maglev",
                "owner": "someone",
                "link": "https://example.org/c/1",
            },
            "files": [
                {
                    "path": "src/a.cc",
                    "added": 1,
                    "removed": 0,
                    "role": "core",
                    "link": f"https://example.org/c/1/{patchset}/src/a.cc",
                }
            ],
            "sections": [
                {
                    "id": "one",
                    "kicker": "Part 1",
                    "title": "One",
                    "blocks": [{"type": "prose", "md": "Text."}, figure],
                }
            ],
        },
    }
    if ttl is not None:
        out["ttl"] = ttl
    return out


def anchorless_payload():
    cap = {
        "kind": "capture",
        "lang": "",
        "path": "captures/out.txt",
        "segments": [{"start": 1, "end": 1, "rows": [{"n": 1, "t": "ctx", "text": "trace"}]}],
    }
    return {
        "source": {
            "version": 1,
            "title": "Throwaway profile",
            "summary": {"what": "Captures only.", "why": "Why.", "how": "How."},
            "captures": {"captures/out.txt": {"command": ["perf", "report"]}},
            "sections": [
                {
                    "id": "s",
                    "kicker": "1",
                    "title": "Run",
                    "blocks": [
                        {
                            "type": "figure",
                            "id": "f",
                            "panes": [
                                {"kind": "capture", "file": "captures/out.txt", "ranges": [[1, 1]]}
                            ],
                        }
                    ],
                }
            ],
        },
        "captures": {"captures/out.txt": "trace\n"},
        "resolved": {
            "version": 1,
            "title": "Throwaway profile",
            "summary": {"what": "Captures only.", "why": "Why.", "how": "How."},
            "sections": [
                {
                    "id": "s",
                    "kicker": "1",
                    "title": "Run",
                    "blocks": [{"type": "figure", "id": "f", "panes": [cap]}],
                }
            ],
        },
        "ttl": 600,
    }


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))
        self.write = self.store.add_token("writer")
        self.server = self.start()

    def start(self, store=None, sweep_interval=0, **options):
        server = make_server(
            store or self.store, "127.0.0.1", 0, sweep_interval=sweep_interval, **options
        )
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def tearDown(self):
        self.tmp.cleanup()

    def request(self, method, path, body=None, token=None, headers=None, server=None):
        port = (server or self.server).server_port
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        headers = dict(headers or {})
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response, data

    def status(self, *args, **kwargs):
        return self.request(*args, **kwargs)[0].status

    def create(self, body=None, token=None, path="/api/docs", server=None):
        return self.request("POST", path, body or payload(), token or self.write, server=server)

    def update(self, doc_id, body=None, token=None, server=None):
        return self.request(
            "PUT", f"/api/docs/{doc_id}", body or payload(), token or self.write, server=server
        )

    def test_api_requires_a_token(self):
        doc_id = json.loads(self.create()[1])["id"]
        for method, path in (
            ("GET", "/api/docs"),
            ("GET", f"/api/docs/{doc_id}"),
            ("GET", "/api/docs/zzzzzzzzzzzz"),
            ("GET", "/api/anything"),
            ("POST", "/api/docs"),
            ("POST", f"/api/docs/{doc_id}"),
            ("PUT", f"/api/docs/{doc_id}"),
            ("DELETE", f"/api/docs/{doc_id}"),
        ):
            self.assertEqual(self.status(method, path), 401, (method, path))
            self.assertEqual(self.status(method, path, token="sidecar_bogus"), 401)
        self.assertEqual(len(self.store.list()), 1)

    def test_revoked_and_read_only_tokens_are_refused(self):
        doc_id = json.loads(self.create()[1])["id"]
        # A token issued read-only by an earlier version must not gain write access.
        tokens_file = Path(self.tmp.name) / "tokens.json"
        tokens = json.loads(tokens_file.read_text())
        tokens["writer"]["scope"] = "read"
        tokens_file.write_text(json.dumps(tokens))
        self.assertEqual(self.create()[0].status, 401)
        self.assertEqual(self.update(doc_id)[0].status, 401)
        self.assertEqual(self.status("DELETE", f"/api/docs/{doc_id}", token=self.write), 401)
        self.assertEqual(self.status("GET", f"/api/docs/{doc_id}", token=self.write), 401)
        self.assertEqual(self.status("GET", "/api/docs", token=self.write), 401)
        tokens["writer"]["scope"] = "write"
        tokens_file.write_text(json.dumps(tokens))
        self.assertEqual(self.update(doc_id)[0].status, 201)
        self.assertEqual(len(self.store.list()), 1)
        self.store.revoke_token("writer")
        self.assertEqual(self.create()[0].status, 401)

    def test_create_update_and_pull_revisions(self):
        response, data = self.create()
        self.assertEqual(response.status, 201)
        first = json.loads(data)
        self.assertRegex(first["id"], r"^[a-z0-9]{12}$")
        self.assertRegex(first["slug"], r"^[a-z]{12}$")
        self.assertNotEqual(first["id"], first["slug"])
        self.assertEqual(first["rev"], 1)
        self.assertIsNone(first["expires_at"])
        self.assertEqual(first["path"], f"/{first['slug']}")

        second = payload()
        second["resolved"]["title"] = "Second"
        again = json.loads(self.update(first["id"], second)[1])
        self.assertEqual(
            (again["id"], again["rev"], again["slug"]), (first["id"], 2, first["slug"])
        )

        # A second POST creates a separate document (including anchorless / non-Gerrit docs).
        other_resp, other_data = self.create(anchorless_payload())
        self.assertEqual(other_resp.status, 201)
        other = json.loads(other_data)
        self.assertEqual(other["rev"], 1)
        self.assertIsNotNone(other["expires_at"])
        self.assertNotEqual(other["id"], first["id"])
        self.assertNotEqual(other["slug"], first["slug"])

        # PUT to a nonexistent id is 404 (creation is POST only).
        self.assertEqual(self.update("aaaaaaaaaaaa")[0].status, 404)

        _, data = self.request("GET", f"/api/docs/{first['id']}", token=self.write)
        stored = json.loads(data)
        self.assertEqual(stored["resolved"]["title"], "Second")
        self.assertEqual(stored["meta"]["owner"], "writer")
        self.assertEqual(stored["revisions"], [1, 2])
        self.assertEqual(stored["captures"], {"captures/out.txt": "hello"})
        _, data = self.request("GET", f"/api/docs/{first['id']}?rev=1", token=self.write)
        self.assertEqual(json.loads(data)["resolved"]["title"], "A <b>title</b>")
        self.assertEqual(
            self.status("GET", f"/api/docs/{first['id']}?rev=9", token=self.write), 404
        )
        self.assertEqual(self.status("GET", "/api/docs/zzzzzzzzzzzz", token=self.write), 404)
        _, data = self.request("GET", "/api/docs", token=self.write)
        listed = json.loads(data)["docs"]
        self.assertEqual(len(listed), 2)
        labels = {d["id"]: d.get("label") for d in listed}
        self.assertEqual(labels[first["id"]], "CL 1 · PS1")
        self.assertIsNone(labels[other["id"]])

    def test_pages_are_public_by_slug_only(self):
        created = json.loads(self.create(payload(ttl=3600))[1])
        slug, doc_id = created["slug"], created["id"]
        response, data = self.request("GET", f"/{slug}")
        self.assertEqual(response.status, 200)
        self.assertIn(b'src="/static/ui.js"', data)
        self.assertIn(b'src="/static/host.js"', data)
        self.assertIn(b'href="/static/ui.css"', data)
        self.assertIn(b'href="/static/host.css"', data)
        self.assertNotIn(slug.encode(), data)
        self.assertNotIn(doc_id.encode(), data)

        response, data = self.request("GET", f"/{slug}.json")
        self.assertEqual(response.status, 200)
        shown = json.loads(data)
        self.assertEqual(sorted(shown), ["meta", "resolved"])
        self.assertEqual(sorted(shown["meta"]), ["expires_at", "pushed_at", "rev", "revisions"])
        self.assertEqual(shown["meta"]["expires_at"], created["expires_at"])
        # Agent-side content, doc id, and the token name stay behind the API.
        for hidden in (b"Agent-side title", b"writer", doc_id.encode()):
            self.assertNotIn(hidden, data)
        self.assertEqual(self.status("GET", f"/{slug}.json?rev=1"), 200)
        self.assertEqual(self.status("GET", f"/{slug}.json?rev=7"), 404)

        wrong = ("a" if slug[0] != "a" else "b") + slug[1:]
        for path in (
            f"/{wrong}",
            f"/{wrong}.json",
            f"/{slug[:8]}",
            f"/{slug}x",
            f"/{slug.upper()}",
            f"/{doc_id}",
            f"/{doc_id}.json",
            "/docs",
            "/slugs.json",
            "/tokens.json",
            f"/{slug}/",
            f"/static/../{slug}",
        ):
            self.assertEqual(self.status("GET", path), 404, path)

    def test_nothing_lists_or_links_pages(self):
        slug = json.loads(self.create()[1])["slug"].encode()
        for path in (
            "/",
            "/index.html",
            "/robots.txt",
            "/static/ui.js",
            "/static/ui.css",
            "/static/host.js",
            "/static/host.css",
            "/healthz",
            "/api/docs",
            "/sitemap.xml",
        ):
            _, data = self.request("GET", path)
            self.assertNotIn(slug, data, path)
        self.assertEqual(self.status("GET", "/"), 404)
        self.assertIn(b"Disallow: /", self.request("GET", "/robots.txt")[1])

    def test_documents_belong_to_their_creator(self):
        other = self.store.add_token("other")
        first = json.loads(self.create()[1])
        doc_id = first["id"]

        # To another token the document answers as a missing one does.
        response, data = self.update(doc_id, token=other)
        self.assertEqual(response.status, 404)
        self.assertNotIn(b"writer", data)
        response, data = self.request("DELETE", f"/api/docs/{doc_id}", token=other)
        self.assertEqual(response.status, 404)
        self.assertNotIn(b"writer", data)
        self.assertEqual(self.store.revisions(doc_id), [1])
        self.assertEqual(self.status("GET", f"/api/docs/{doc_id}", token=other), 404)
        self.assertEqual(json.loads(self.request("GET", "/api/docs", token=other)[1])["docs"], [])

        # The slug grants reading, not changing, to any token.
        slug = first["slug"]
        response, data = self.request("GET", f"/api/docs/{slug}", token=other)
        self.assertEqual(response.status, 200)
        stored = json.loads(data)
        self.assertEqual(stored["meta"]["id"], doc_id)
        self.assertEqual(stored["captures"], {"captures/out.txt": "hello"})
        self.assertEqual(self.status("GET", f"/api/docs/{slug}?rev=1", token=other), 200)
        self.assertEqual(self.status("GET", f"/api/docs/{slug}?rev=9", token=other), 404)
        self.assertEqual(self.status("GET", f"/api/docs/{slug}"), 401)
        self.assertEqual(self.update(slug, token=other)[0].status, 404)
        self.assertEqual(self.status("DELETE", f"/api/docs/{slug}", token=other), 404)
        self.assertEqual(self.status("DELETE", f"/api/docs/{slug}", token=self.write), 404)
        self.assertEqual(self.store.revisions(doc_id), [1])

        # Another token can create and see only its own document.
        other_doc = json.loads(self.create(payload(2), token=other)[1])
        self.assertEqual(self.update(other_doc["id"], payload(2))[0].status, 404)
        self.assertEqual(
            [d["id"] for d in json.loads(self.request("GET", "/api/docs", token=other)[1])["docs"]],
            [other_doc["id"]],
        )
        self.assertEqual(
            [
                d["id"]
                for d in json.loads(self.request("GET", "/api/docs", token=self.write)[1])["docs"]
            ],
            [doc_id],
        )
        self.assertEqual(self.status("GET", f"/api/docs/{other_doc['id']}", token=self.write), 404)
        # Local admin sees all documents across owners.
        self.assertEqual({d["id"] for d in admin.documents(self.store)}, {doc_id, other_doc["id"]})

        # A document given to another owner is theirs in every revision.
        admin.publish(self.store, payload(2), ref=doc_id, owner="other")
        for rev in ("", "?rev=1", "?rev=2"):
            self.assertEqual(self.status("GET", f"/api/docs/{doc_id}{rev}", token=other), 200)
            self.assertEqual(self.status("GET", f"/api/docs/{doc_id}{rev}", token=self.write), 404)
        admin.publish(self.store, payload(), ref=doc_id, owner="writer")

        # Ownership follows the token's name, so a reissued token keeps it.
        self.store.revoke_token("writer")
        self.write = self.store.add_token("writer")
        self.assertEqual(self.update(doc_id)[0].status, 201)

    def test_other_tokens_are_refused_before_the_body_is_read(self):
        other = self.store.add_token("other")
        doc_id = json.loads(self.create()[1])["id"]
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        conn.putrequest("PUT", f"/api/docs/{doc_id}")
        conn.putheader("Authorization", f"Bearer {other}")
        conn.putheader("Content-Length", "1000")
        conn.endheaders()
        # No body follows; a server waiting for it would time out instead.
        self.assertEqual(conn.getresponse().status, 404)
        conn.close()

    def exchange(self, request: bytes) -> bytes:
        """Send raw bytes and return everything the server answers until it
        closes the connection or stops sending."""
        with socket.create_connection(("127.0.0.1", self.server.server_port), 5) as s:
            s.settimeout(1)
            s.sendall(request)
            data = b""
            with contextlib.suppress(TimeoutError):
                while chunk := s.recv(65536):
                    data += chunk
            return data

    def test_an_unread_body_is_not_the_next_request(self):
        doc_id = json.loads(self.create()[1])["id"]
        smuggled = b"GET /robots.txt HTTP/1.1\r\nHost: x\r\n\r\n"
        auth = f"Authorization: Bearer {self.write}\r\n".encode()
        for request_line, extra in (
            (b"GET /healthz", b""),
            (b"GET /missing", b""),
            (b"POST /missing", b""),
            (b"GET /api/docs", auth),
            (f"DELETE /api/docs/{doc_id}".encode(), auth),
            (b"PATCH /missing", b""),
        ):
            length = f"Content-Length: {len(smuggled)}\r\n".encode()
            head = request_line + b" HTTP/1.1\r\nHost: x\r\n" + extra
            for framing in (length, b"Transfer-Encoding: chunked\r\n"):
                data = self.exchange(head + framing + b"\r\n" + smuggled)
                self.assertEqual(data.count(b"HTTP/1.1 "), 1, (request_line, framing))
                self.assertNotIn(b"Disallow", data)
                self.assertIn(b"\r\nConnection: close\r\n", data)

    def test_connections_are_kept_when_nothing_is_left_unread(self):
        get = b"GET /healthz HTTP/1.1\r\nHost: x\r\n\r\n"
        empty = b"GET /healthz HTTP/1.1\r\nHost: x\r\nContent-Length: 0\r\n\r\n"
        data = self.exchange(get + empty + get)
        self.assertEqual(data.count(b"HTTP/1.1 200"), 3)
        self.assertNotIn(b"Connection: close", data)
        # A push reads its body, so the connection serves the next request.
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        headers = {"Authorization": f"Bearer {self.write}"}
        conn.request("POST", "/api/docs", body=json.dumps(payload()), headers=headers)
        response = conn.getresponse()
        response.read()
        self.assertEqual(response.status, 201)
        self.assertIsNone(response.getheader("Connection"))
        conn.request("GET", "/healthz")
        self.assertEqual(conn.getresponse().status, 200)
        conn.close()

    def test_a_push_with_two_framings_is_refused(self):
        body = json.dumps(payload()).encode()
        head = (
            f"POST /api/docs HTTP/1.1\r\nHost: x\r\nAuthorization: Bearer {self.write}\r\n"
            f"Content-Length: {len(body)}\r\nTransfer-Encoding: chunked\r\n\r\n"
        ).encode()
        data = self.exchange(head + body)
        self.assertTrue(data.startswith(b"HTTP/1.1 411 "), data[:40])
        self.assertEqual(self.store.list(), [])

    def test_a_refusal_announces_the_close(self):
        response, _ = self.request("GET", "/api/docs")
        self.assertEqual(response.status, 401)
        self.assertEqual(response.getheader("Connection"), "close")

    def test_slugs_stay_out_of_the_log(self):
        created = json.loads(self.create()[1])
        slug, doc_id = created["slug"], created["id"]

        def raw(request_line):
            with socket.create_connection(("127.0.0.1", self.server.server_port), 5) as s:
                s.sendall(f"{request_line}\r\nHost: x\r\nConnection: close\r\n\r\n".encode())
                return s.makefile("rb").readline().split()[1].decode()

        log = io.StringIO()
        with contextlib.redirect_stderr(log):
            statuses = [
                raw(f"GET /{slug} HTTP/1.1"),
                raw(f"GET /{slug}.json?rev=1 HTTP/1.1"),
                raw(f"GET /{slug}#fragment HTTP/1.1"),
                raw(f"GET http://x/{slug} HTTP/1.1"),
                raw(f"GET /{slug} extra HTTP/1.1"),
                raw(f"GET /{slug} HTTP/x"),
                raw(f"GET /api/docs/{doc_id} HTTP/1.1"),
                # A slug has the form of an id and may be sent in place of one.
                raw(f"GET /api/docs/{slug} HTTP/1.1"),
                raw(f"DELETE /api/docs/{slug}/ HTTP/1.1"),
                raw(f"GET /static/{slug} HTTP/1.1"),
            ]
        self.assertEqual(
            statuses, ["200", "200", "200", "200", "400", "400", "401", "401", "401", "404"]
        )
        self.assertNotIn(slug, log.getvalue())
        self.assertNotIn("Traceback", log.getvalue())
        self.assertEqual(log.getvalue().count('"GET <page>" 200'), 4)
        self.assertIn(f'"GET /api/docs/{doc_id}" 401', log.getvalue())

    def test_ownership_is_rechecked_when_storing(self):
        created = self.store.create(payload(), pushed_by="writer")
        doc_id = created["id"]
        with self.assertRaises(NotOwner):
            self.store.update(doc_id, payload(), pushed_by="other")
        with self.assertRaises(NotOwner):
            self.store.delete(doc_id, deleted_by="other")
        self.assertEqual(self.store.revisions(doc_id), [1])

    def test_unpublish(self):
        created = json.loads(self.create()[1])
        slug, doc_id = created["slug"], created["id"]
        self.assertEqual(self.status("DELETE", f"/api/docs/{doc_id}", token=self.write), 200)
        self.assertEqual(self.status("GET", f"/{slug}"), 404)
        self.assertEqual(self.status("GET", f"/{slug}.json"), 404)
        self.assertEqual(self.status("GET", f"/api/docs/{doc_id}", token=self.write), 404)
        self.assertEqual(self.status("DELETE", f"/api/docs/{doc_id}", token=self.write), 404)
        # A new creation gets a fresh id and slug.
        again = json.loads(self.create()[1])
        self.assertNotEqual(again["slug"], slug)
        self.assertNotEqual(again["id"], doc_id)

    def test_admin_lists_by_owner_then_creation(self):
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d))
            t0 = datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)
            at = lambda minutes: t0 + timedelta(minutes=minutes)
            late = store.create(payload(), pushed_by="b", now=at(2))
            other = store.create(payload(), pushed_by="a", now=at(3))
            early = store.create(payload(), pushed_by="b", now=at(1))
            # A later revision does not change when a document was created.
            store.update(early["id"], payload(), pushed_by="b", now=at(9))
            listed = admin.documents(store)
            self.assertEqual([e["id"] for e in listed], [other["id"], early["id"], late["id"]])
            self.assertEqual(listed[1]["created"], at(1).isoformat())
            self.assertEqual(listed[1]["rev"], 2)

    def test_retention_policy_and_sweep(self):
        with tempfile.TemporaryDirectory() as d:
            store = Store(Path(d), default_ttl=3600, max_ttl=7200)
            t0 = datetime(2026, 12, 4, 12, 0, 0, tzinfo=UTC)
            # Default TTL applied when omitted.
            a = store.create(payload(), pushed_by="writer", now=t0)
            self.assertEqual(a["expires_at"], (t0 + timedelta(seconds=3600)).isoformat())
            # Requested TTL above max_ttl is clamped to max_ttl.
            b = store.create(payload(), pushed_by="writer", ttl=999999, now=t0)
            self.assertEqual(b["expires_at"], (t0 + timedelta(seconds=7200)).isoformat())
            # Update without ttl preserves existing expires_at.
            a2 = store.update(a["id"], payload(), pushed_by="writer", now=t0 + timedelta(minutes=5))
            self.assertEqual(a2["expires_at"], a["expires_at"])
            # Update with explicit ttl updates expires_at.
            a3 = store.update(
                a["id"], payload(), pushed_by="writer", ttl=60, now=t0 + timedelta(minutes=5)
            )
            self.assertEqual(a3["expires_at"], (t0 + timedelta(minutes=6)).isoformat())

            # No read-path 404 past expires_at before sweep runs.
            self.assertIsNotNone(store.get(a["id"]))
            self.assertEqual(store.by_slug(a["slug"]), a["id"])

            # Malformed expires_at in one doc does not abort sweeping other expired docs.
            corrupt = store.create(payload(), pushed_by="writer", now=t0)
            corrupt_idx = Path(d) / "docs" / corrupt["id"] / "index.json"
            corrupt_data = json.loads(corrupt_idx.read_text())
            corrupt_data["expires_at"] = "not-a-timestamp"
            corrupt_idx.write_text(json.dumps(corrupt_data))

            # Sweep at t0 + 10m removes only `a` and retires its slug.
            removed = store.sweep(now=t0 + timedelta(minutes=10))
            self.assertEqual(removed, [a["id"]])
            self.assertIsNone(store.get(a["id"]))
            self.assertIsNone(store.by_slug(a["slug"]))
            self.assertIsNotNone(store.get(b["id"]))
            self.assertIsNotNone(store.get(corrupt["id"]))

            # Background sweep thread deletes expired docs and stops cleanly.
            short = store.create(
                payload(), pushed_by="writer", ttl=1, now=datetime.now(UTC) - timedelta(seconds=5)
            )
            srv = self.start(store=store, sweep_interval=0.05)
            deadline = time.monotonic() + 2.0
            while store.get(short["id"]) is not None and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertIsNone(store.get(short["id"]))
            self.assertIsNone(store.by_slug(short["slug"]))
            self.assertIsNotNone(srv)

    def test_a_taken_port_is_reported_as_such(self):
        with self.assertRaises(OSError):
            make_server(self.store, "127.0.0.1", self.server.server_port)

    def test_sweep_leaves_a_missing_data_directory_alone(self):
        missing = Path(self.tmp.name) / "typo"
        self.assertEqual(Store(missing).sweep(), [])
        self.assertFalse(missing.exists())

    def test_changes_are_serialized_across_processes(self):
        # `token` and `gc` run as separate processes beside the server.
        command = [sys.executable, "-m", "sidecar", "token", "add", "other"]
        command += ["--data", self.tmp.name]
        with self.store._locked():
            other = subprocess.Popen(command, stdout=subprocess.DEVNULL)
            with self.assertRaises(subprocess.TimeoutExpired):
                other.wait(timeout=1)
        self.assertEqual(other.wait(timeout=10), 0)
        self.assertIn("other", self.store.tokens())

    def test_ensure_local_token(self):
        token1, path = self.store.ensure_local_token()
        self.assertTrue(token1.startswith("sidecar_"))
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.store.check_token(token1), "local")
        # Calling again reuses the existing valid local token.
        token2, _ = self.store.ensure_local_token()
        self.assertEqual(token2, token1)
        # Revoking regenerates a fresh token on next call.
        self.store.revoke_token("local")
        token3, _ = self.store.ensure_local_token()
        self.assertNotEqual(token3, token1)
        self.assertEqual(self.store.check_token(token3), "local")

    def test_invalid_documents_are_rejected(self):
        def figure(doc):
            return doc["resolved"]["sections"][0]["blocks"][1]

        # Each case breaks one thing; the rejection must name it.
        cases = {
            "ttl": lambda d: d.update(ttl=0),
            "resolved.version": lambda d: d["resolved"].update(version=2),
            # A push takes the summary only, not the lede it replaced.
            "resolved.lede": lambda d: d["resolved"].update(lede="One paragraph."),
            "resolved.summary": lambda d: d["resolved"].pop("summary"),
            "resolved.summary.how": lambda d: d["resolved"]["summary"].update(how="x" * 301),
            "resolved.summary.html": lambda d: d["resolved"]["summary"].update(html="<p>"),
            "source.lede": lambda d: d["source"].update(lede="One paragraph."),
            "source.summary": lambda d: d["source"].pop("summary"),
            "source.version": lambda d: d["source"].pop("version"),
            "resolved.anchor.link": lambda d: d["resolved"]["anchor"].update(
                link="javascript:alert(1)"
            ),
            "resolved.anchor.gerrit": lambda d: d["resolved"]["anchor"].update(gerrit=GERRIT),
            "resolved.files[0].link": lambda d: d["resolved"]["files"][0].update(
                link="http://example.org/"
            ),
            "resolved.files[0].outline.marks[0].text": lambda d: d["resolved"]["files"][0].update(
                outline=outline(text="x" * 81)
            ),
            "resolved.files[0].outline.marks[0]": lambda d: d["resolved"]["files"][0].update(
                outline=outline(end=2)
            ),
            "resolved.files[0].outline.segments[0]": lambda d: d["resolved"]["files"][0].update(
                outline=outline(n=7)
            ),
            "resolved.files[0].outline.html": lambda d: d["resolved"]["files"][0].update(
                outline={**outline(), "html": "<p>"}
            ),
            "resolved.sections[0].id": lambda d: d["resolved"]["sections"][0].update(
                id='x" onclick="y'
            ),
            "resolved.sections[0].blocks[2].type": lambda d: d["resolved"]["sections"][0][
                "blocks"
            ].append({"type": "html", "html": "<p>"}),
            "resolved.sections[0].blocks[1].notes[0].anchors[0].pane": lambda d: figure(d)["notes"][
                0
            ]["anchors"][0].update(pane=3),
            "resolved.sections[0].blocks[1].notes[0].status": lambda d: figure(d)["notes"][
                0
            ].update(anchors=[{"pane": 0, "start": 1, "end": 1}]),
            "resolved.sections[0].blocks[1].panes[0].onload": lambda d: figure(d)["panes"][
                0
            ].update(onload="x"),
            "resolved.sections[0].blocks[1].layout": lambda d: figure(d).update(layout="x"),
            "resolved.sections[0].blocks[1].compare": lambda d: (
                figure(d).update(compare=True),
                figure(d)["panes"].pop(0),
                figure(d).update(notes=[]),
            ),
            "resolved.sections[0].blocks[1].panes[0].segments[0].gap_before": lambda d: figure(d)[
                "panes"
            ][0]["segments"][0].update(gap_before=[{"n": 1, "t": "ctx", "text": "x"}]),
            "resolved.sections[0].blocks[1].notes[0].anchors[1]": lambda d: figure(d)["notes"][0][
                "anchors"
            ][1].update(node="b1"),
            "resolved.sections[0].blocks[2].items[0].see": lambda d: d["resolved"]["sections"][0][
                "blocks"
            ].append(
                {
                    "type": "metrics",
                    "items": [{"label": "x", "value": "1%", "see": "fig-b"}],
                }
            ),
            "resolved.sections[0].blocks[2].rows[0].cells": lambda d: d["resolved"]["sections"][0][
                "blocks"
            ].append(
                {
                    "type": "table",
                    "columns": ["A", "B"],
                    "rows": [{"cells": ["only-one"]}],
                }
            ),
            "resolved.sections[0].blocks[2].rows[0].tone": lambda d: d["resolved"]["sections"][0][
                "blocks"
            ].append(
                {
                    "type": "table",
                    "columns": ["A", "B"],
                    "rows": [{"cells": ["1", "2"], "tone": 'x" onclick="y'}],
                }
            ),
            "resolved.sections[0].blocks[2].rows[0].see": lambda d: d["resolved"]["sections"][0][
                "blocks"
            ].append(
                {
                    "type": "table",
                    "columns": ["A", "B"],
                    "rows": [{"cells": ["1", "2"], "see": "missing-fig"}],
                }
            ),
            "resolved.sections[0].blocks[1].panes[2].edges[0].to": lambda d: figure(d)[
                "panes"
            ].append(
                {
                    "kind": "diagram",
                    "nodes": [{"id": "a", "label": "A"}],
                    "edges": [{"from": "a", "to": "missing"}],
                }
            ),
            "resolved.sections[0].blocks[1].panes[2]": lambda d: figure(d)["panes"].append(
                {
                    "kind": "diagram",
                    "nodes": [{"id": "a", "label": "A"}],
                    "frames": [
                        {"nodes": [{"id": "a", "label": "A"}]},
                        {"nodes": [{"id": "b", "label": "B"}]},
                    ],
                }
            ),
            "resolved.sections[0].blocks[1].notes[0].anchors[1].frame": lambda d: figure(d)[
                "notes"
            ][0]["anchors"][1].update(frame=0),
            "resolved.sections[0].blocks[1].panes[1].segments[0].rows[0].style[0].style[0]": lambda d: (
                figure(d)["panes"][1]["segments"][0]["rows"][0].update(
                    style=[{"start": 0, "end": 1, "style": ['x" onclick="y']}]
                )
            ),
            "resolved.sections[0].blocks[1].notes[0].see": lambda d: figure(d)["notes"][0].update(
                see='x" onclick="y'
            ),
            "resolved.anchor.root": lambda d: d["resolved"]["anchor"].update(root="/home/x/v8"),
            "source.anchor.root": lambda d: d["source"]["anchor"].update(root="/home/x/v8"),
            "source.anchor.base": lambda d: (
                d["source"]["anchor"].pop("commit"),
                d["source"]["anchor"].update(base="abc"),
            ),
            "source.anchor.gerrit.number": lambda d: d["source"]["anchor"]["gerrit"].update(
                number=0
            ),
            "source.anchor.commit": lambda d: d["source"]["anchor"].update(
                commit="--output=/tmp/x"
            ),
            "source.title": lambda d: d["source"].pop("title"),
            "source.sections[0].blocks[0].panes[0].rangez": lambda d: d["source"]["sections"][0][
                "blocks"
            ][0]["panes"][0].update(rangez=[]),
            "source.sections[0].blocks[0].panes[0].path": lambda d: d["source"]["sections"][0][
                "blocks"
            ][0]["panes"][0].update(path="../etc/passwd"),
            "source.sections[0].blocks[0].panes[0].rev": lambda d: d["source"]["sections"][0][
                "blocks"
            ][0]["panes"][0].update(rev="x" * 65),
            "source.sections[0].blocks[0].panes[0].ranges[0][0][1]": lambda d: d["source"][
                "sections"
            ][0]["blocks"][0]["panes"][0].update(ranges=[[["int a()", "x\ny"]]]),
            "source.captures['captures/out.txt'].command": lambda d: d["source"]["captures"][
                "captures/out.txt"
            ].update(command="rm -rf ~"),
            "source.captures['captures/out.txt'].env": lambda d: d["source"]["captures"][
                "captures/out.txt"
            ].update(env={"LD_PRELOAD": "x"}),
            "source.captures['../x']": lambda d: d["source"]["captures"].update({"../x": {}}),
            "source.sections[0].blocks[1].panes[0].file": lambda d: d["source"].pop("captures"),
            "captures['../../etc/passwd']": lambda d: d["captures"].update(
                {"../../etc/passwd": "x"}
            ),
            "captures['a\\\\b']": lambda d: d["captures"].update({"a\\b": "x"}),
            # Names that `pull` would write where tools read configuration.
            "captures['.git/config']": lambda d: d["captures"].update(
                {".git/config": "[core]\n\tfsmonitor = touch PWNED\n"}
            ),
            "captures['captures/.bashrc']": lambda d: d["captures"].update(
                {"captures/.bashrc": "x"}
            ),
            "captures['captures/extra.txt']": lambda d: d["captures"].update(
                {"captures/extra.txt": "not referenced"}
            ),
            "captures['captures/out.txt']": lambda d: d.update(captures={}),
            # Line numbers the viewer would loop over.
            "resolved.sections[0].blocks[1].notes[0].anchors[0]": lambda d: figure(d)["notes"][0][
                "anchors"
            ][0].update(start=0, end=999999999),
            "resolved.sections[0].blocks[1].panes[0].segments[0]": lambda d: figure(d)["panes"][0][
                "segments"
            ][0].update(end=999999999),
        }
        for path, breaks in cases.items():
            bad = payload()
            breaks(bad)
            response, data = self.create(bad)
            self.assertEqual(response.status, 422, path)
            details = json.loads(data)["details"]
            self.assertTrue(any(d["path"] == path for d in details), (path, details))
        # A verified note anchored only to a capture without a command is refused.
        no_cmd = payload()
        figure(no_cmd)["panes"][1].pop("command")
        self.assertEqual(self.create(no_cmd)[0].status, 422)
        self.assertEqual(self.create("{not json")[0].status, 400)
        self.assertEqual(self.create("[" * 100000)[0].status, 400)
        self.assertEqual(self.store.list(), [])
        self.assertEqual(check_push(payload()), [])
        self.assertEqual(check_push(anchorless_payload()), [])
        outlined = payload()
        outlined["resolved"]["files"][0].update(outline=outline())
        self.assertEqual(check_push(outlined), [])
        # Refs resolve differently in each checkout that pulls the document.
        pinned = {
            "source.anchor.commit": lambda d: d["source"]["anchor"].update(commit="HEAD"),
            "source.anchor.base": lambda d: d["source"]["anchor"].update(base="0123456"),
            "source.sections[0].blocks[0].panes[0].rev": lambda d: d["source"]["sections"][0][
                "blocks"
            ][0]["panes"][0].update(rev="HEAD~1"),
        }
        for path, breaks in pinned.items():
            bad = payload()
            breaks(bad)
            found = {p.path: p.message for p in check_push(bad)}
            self.assertEqual(found.get(path), "expected a full commit hash", (path, found))
        # A bad name is also unreferenced; the name rule reports it first.
        bad = payload()
        bad["captures"][".git/config"] = "x"
        found = {p.message for p in check_push(bad) if p.path == "captures['.git/config']"}
        self.assertIn("expected captures/<name>", found)

    def test_huge_line_numbers_are_rejected_quickly(self):
        bad = payload()
        figure = bad["resolved"]["sections"][0]["blocks"][1]
        figure["panes"][0]["segments"][0]["end"] = 999999999
        figure["notes"][0]["anchors"][0].update(start=1, end=999999999)
        started = time.monotonic()
        problems = check_push(bad)
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertEqual(len(problems), 2)

    def test_oversized_push_is_rejected(self):
        # The server answers from the headers alone, so do not send the body.
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        conn.putrequest("POST", "/api/docs")
        conn.putheader("Authorization", f"Bearer {self.write}")
        conn.putheader("Content-Length", str(9 * 1024 * 1024))
        conn.endheaders()
        self.assertEqual(conn.getresponse().status, 413)
        conn.close()
        self.assertEqual(self.store.list(), [])

    def test_document_ids(self):
        for bad in (
            "/api/docs/..",
            "/api/docs/SHORT",
            "/api/docs/UPPERCASE123",
            "/api/docs/a%2Fb1234567",
            "/api/docs/.hidden12345",
            "/api/docs/v8/1/1",
        ):
            self.assertEqual(self.status("PUT", bad, payload(), self.write), 404, bad)
        self.assertFalse(valid_doc_id(".."))
        self.assertFalse(valid_doc_id("v8/8871610/7"))
        self.assertFalse(valid_doc_id("short"))
        self.assertFalse(valid_doc_id("UPPER1234567"))
        self.assertTrue(valid_doc_id("a1b2c3d4e5f6"))

    def test_headers(self):
        slug = json.loads(self.create()[1])["slug"]
        for path in (f"/{slug}", f"/{slug}.json", "/missing"):
            response, _ = self.request("GET", path)
            csp = response.getheader("Content-Security-Policy")
            self.assertIn("script-src 'self'", csp)
            self.assertNotIn("unsafe-inline", csp)
            self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")
            self.assertEqual(response.getheader("Referrer-Policy"), "no-referrer")
            self.assertIn("noindex", response.getheader("X-Robots-Tag"))
            self.assertEqual(response.getheader("Cache-Control"), "no-store")
            self.assertIn("max-age", response.getheader("Strict-Transport-Security"))
            self.assertIsNone(response.getheader("Set-Cookie"))

    def test_standard_errors_carry_the_headers_and_echo_nothing(self):
        for request in (
            b"PATCH /x HTTP/1.1\r\nHost: x\r\n\r\n",
            b"<zzz> /x HTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET /<zzz> extra HTTP/1.1\r\nHost: x\r\n\r\n",
            b"GET /" + b"a" * 70000 + b" HTTP/1.1\r\nHost: x\r\n\r\n",
        ):
            data = self.exchange(request)
            head, _, body = data.partition(b"\r\n\r\n")
            self.assertRegex(head, rb"^HTTP/1.1 (400|414|501) [A-Za-z -]+\r\n", request[:20])
            self.assertIn(b"Content-Security-Policy: default-src 'none'", head)
            self.assertIn(b"X-Content-Type-Options: nosniff", head)
            self.assertIn(b"Strict-Transport-Security: max-age", head)
            self.assertIn(b"Content-Type: text/plain", head)
            self.assertIn(b"Connection: close", head)
            self.assertNotIn(b"zzz", data)
            self.assertNotIn(b"PATCH", data)
            self.assertNotIn(b"<", body)

    def test_host_check(self):
        server = self.start(hostnames=["Sidecar.test", "Alt.test"])
        created = json.loads(self.create()[1])
        slug, doc_id = created["slug"], created["id"]

        def status(method, path, host, token=None):
            return self.status(method, path, token=token, headers={"Host": host}, server=server)

        self.assertEqual(status("GET", f"/{slug}", "sidecar.test"), 200)
        self.assertEqual(status("GET", f"/{slug}", "SIDECAR.TEST"), 200)
        self.assertEqual(status("GET", f"/{slug}", "alt.test"), 200)
        self.assertEqual(status("GET", "/api/docs", "alt.test", self.write), 200)
        self.assertEqual(status("GET", f"/{slug}", "evil.example"), 421)
        self.assertEqual(status("GET", "/api/docs", "evil.example", self.write), 421)
        self.assertEqual(status("POST", "/api/docs", "evil.example", self.write), 421)
        self.assertEqual(status("PUT", f"/api/docs/{doc_id}", "evil.example", self.write), 421)
        self.assertEqual(status("DELETE", f"/api/docs/{doc_id}", "evil.example", self.write), 421)
        self.assertEqual(status("GET", "/healthz", "localhost"), 200)

    def test_canonical_url_returned_when_hostname_set(self):
        # Without --hostname, the server does not know its external address.
        local_created = json.loads(self.create()[1])
        self.assertNotIn("url", local_created)
        local_updated = json.loads(self.update(local_created["id"])[1])
        self.assertNotIn("url", local_updated)
        local_listed = json.loads(self.request("GET", "/api/docs", token=self.write)[1])["docs"]
        self.assertTrue(all("url" not in doc for doc in local_listed))

        for hsts, scheme in ((True, "https"), (False, "http")):
            server = self.start(hostnames=["Sidecar.test", "alt.test"], hsts=hsts)
            headers = {"Host": "sidecar.test"}
            res, body = self.request(
                "POST", "/api/docs", payload(), self.write, headers=headers, server=server
            )
            self.assertEqual(res.status, 201)
            created = json.loads(body)
            expected = f"{scheme}://sidecar.test/{created['slug']}"
            self.assertEqual(created["url"], expected)

            res, body = self.request(
                "PUT",
                f"/api/docs/{created['id']}",
                payload(),
                self.write,
                headers=headers,
                server=server,
            )
            self.assertEqual(res.status, 201)
            self.assertEqual(json.loads(body)["url"], expected)

            res, body = self.request(
                "GET", "/api/docs", token=self.write, headers=headers, server=server
            )
            self.assertEqual(res.status, 200)
            by_id = {d["id"]: d for d in json.loads(body)["docs"]}
            self.assertEqual(by_id[created["id"]]["url"], expected)

            # A request on another accepted name still gets the canonical URL.
            res, body = self.request(
                "GET", "/api/docs", token=self.write, headers={"Host": "alt.test"}, server=server
            )
            self.assertEqual(res.status, 200)
            by_id = {d["id"]: d for d in json.loads(body)["docs"]}
            self.assertEqual(by_id[created["id"]]["url"], expected)

    def test_only_known_methods(self):
        created = json.loads(self.create()[1])
        slug, doc_id = created["slug"], created["id"]
        self.assertEqual(self.status("POST", f"/{slug}"), 404)
        self.assertEqual(self.status("POST", f"/api/docs/{doc_id}", token=self.write), 405)
        for method in ("PATCH", "OPTIONS"):
            self.assertEqual(self.status(method, f"/{slug}"), 501, method)
            self.assertEqual(self.status(method, f"/api/docs/{doc_id}", token=self.write), 501)

    def test_stored_files_are_private(self):
        # Revisions and the index hold the slug, like slugs.json.
        doc_id = json.loads(self.create()[1])["id"]
        self.update(doc_id)
        self.store.ensure_local_token()
        root = Path(self.tmp.name)
        names = {str(p.relative_to(root)) for p in root.rglob("*") if p.is_file()}
        expected = {"slugs.json", "tokens.json", "local.token", ".lock"}
        expected |= {
            f"docs/{doc_id}/{name}" for name in ("000001.json", "000002.json", "index.json")
        }
        self.assertEqual(names, expected)
        for name in names - {".lock"}:
            self.assertEqual((root / name).stat().st_mode & 0o777, 0o600, name)

    def test_public_revisions_and_legacy_fallback(self):
        created = json.loads(self.create(payload(patchset=1))[1])
        slug, doc_id = created["slug"], created["id"]
        self.update(doc_id, payload(patchset=2))

        response, body = self.request("GET", f"/{slug}.json")
        self.assertEqual(response.status, 200)
        revs = json.loads(body)["meta"]["revisions"]
        self.assertEqual(
            [(r["rev"], r.get("label")) for r in revs], [(1, "CL 1 · PS1"), (2, "CL 1 · PS2")]
        )
        for r in revs:
            self.assertEqual(set(r.keys()) - {"label"}, {"rev", "pushed_at"})

        # Legacy index.json without cached revisions still returns both summaries.
        idx_path = Path(self.tmp.name) / "docs" / doc_id / "index.json"
        idx = json.loads(idx_path.read_text(encoding="utf-8"))
        idx.pop("revisions", None)
        idx_path.write_text(json.dumps(idx), encoding="utf-8")
        _, body2 = self.request("GET", f"/{slug}.json?rev=1")
        parsed2 = json.loads(body2)
        self.assertEqual(parsed2["meta"]["rev"], 1)
        self.assertEqual([r["rev"] for r in parsed2["meta"]["revisions"]], [1, 2])

    def test_watch_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "captures").mkdir()
            (work / "captures/run.txt").write_text("hello\n", encoding="utf-8")
            doc_path = work / "walkthrough.json"
            doc = {
                "version": 1,
                "title": "Watch demo",
                "summary": {"what": "Live.", "why": "Why.", "how": "How."},
                "captures": {"captures/run.txt": {"command": ["echo", "hello"]}},
                "sections": [
                    {
                        "id": "s",
                        "kicker": "1",
                        "title": "One",
                        "blocks": [
                            {
                                "type": "figure",
                                "id": "f",
                                "panes": [
                                    {
                                        "kind": "capture",
                                        "file": "captures/run.txt",
                                        "ranges": [[1, 1]],
                                    }
                                ],
                            }
                        ],
                    }
                ],
            }
            doc_path.write_text(json.dumps(doc), encoding="utf-8")
            watch = make_watch_server(doc_path, "127.0.0.1", 0)
            thread = threading.Thread(target=watch.serve_forever, daemon=True)
            thread.start()
            try:
                port = watch.server_address[1]

                def fetch(path):
                    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    conn.request("GET", path)
                    resp = conn.getresponse()
                    data = resp.read().decode("utf-8")
                    conn.close()
                    return resp, data

                resp, html = fetch("/")
                self.assertEqual(resp.status, 200)
                self.assertIn('data-mode="watch"', html)
                self.assertIn("script-src 'self'", resp.getheader("Content-Security-Policy"))
                resp, js = fetch("/static/watch.js")
                self.assertEqual(resp.status, 200)
                self.assertIn("/watch-version", js)

                _, ver1 = fetch("/watch-version")
                _, body1 = fetch("/watch.json")
                parsed = json.loads(body1)
                self.assertEqual(parsed["resolved"]["title"], "Watch demo")
                self.assertEqual(parsed["version"], json.loads(ver1)["version"])

                # Break the document -> watch.json reports structured problems instead of crashing.
                doc_path.write_text('{"version": 1, "title": "Bad"}', encoding="utf-8")
                _, ver2 = fetch("/watch-version")
                self.assertNotEqual(ver1, ver2)
                _, body2 = fetch("/watch.json")
                parsed2 = json.loads(body2)
                self.assertNotIn("resolved", parsed2)
                self.assertTrue(parsed2["problems"])
            finally:
                watch.shutdown()
                watch.server_close()

    def test_store_admin_force_and_resolve_id(self):
        with tempfile.TemporaryDirectory() as tmp:
            store = Store(Path(tmp))
            data = payload()
            created = store.create(data, pushed_by="agent")
            doc_id, slug = created["id"], created["slug"]

            self.assertEqual(store.resolve_id(doc_id), doc_id)
            self.assertEqual(store.resolve_id(slug), doc_id)
            self.assertIsNone(store.resolve_id("zzzzzzzzzzzz"))
            self.assertIsNone(store.resolve_id("../bad"))

            # Non-forced update/delete still enforce ownership.
            with self.assertRaises(NotOwner):
                store.update(doc_id, data, pushed_by="other")
            with self.assertRaises(NotOwner):
                store.delete(doc_id, deleted_by="other")

            # Forced update with pushed_by=None preserves the original owner.
            rev2 = store.update(doc_id, data, pushed_by=None, force=True)
            self.assertIsNotNone(rev2)
            self.assertEqual(rev2["rev"], 2)
            self.assertEqual(rev2["owner"], "agent")

            # Forced update with explicit pushed_by reassigns owner.
            rev3 = store.update(doc_id, data, pushed_by="admin", force=True)
            self.assertEqual(rev3["rev"], 3)
            self.assertEqual(rev3["owner"], "admin")

            # Forced delete removes the document and retires its slug.
            self.assertTrue(store.delete(doc_id, force=True))
            self.assertIsNone(store.index(doc_id))
            self.assertIsNone(store.by_slug(slug))


class ImportTest(unittest.TestCase):
    def test_the_server_loads_nothing_that_reads_a_repository(self):
        code = "import sys, sidecar.server.app; print(*sorted(sys.modules))"
        loaded = subprocess.run(
            [sys.executable, "-c", code], capture_output=True, text=True, check=True
        ).stdout.split()
        self.assertIn("sidecar.document.check", loaded)
        for name in ("resolve", "source", "scaffold", "capture"):
            self.assertNotIn(f"sidecar.document.{name}", loaded)
        self.assertNotIn("sidecar.operations", loaded)

    def test_server_binds_ipv6_loopback(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = make_server(Store(Path(tmp)), "::1", 0, hsts=False, sweep_interval=0)
            try:
                self.assertEqual(server.server_address[0], "::1")
                self.assertGreater(server.server_address[1], 0)
            finally:
                server.server_close()


if __name__ == "__main__":
    unittest.main()
