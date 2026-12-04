# Copyright 2026 The explain developers
# SPDX-License-Identifier: MIT

"""End-to-end tests of the server over HTTP. Run: python3 -m unittest"""

import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from explain.document.validate import validate_push
from explain.server.app import make_server
from explain.server.store import Store, valid_id


def payload():
    row = {"n": 1, "t": "add", "text": "<script>alert(1)</script>"}
    pane = {
        "kind": "source",
        "lang": "cpp",
        "path": "src/a.cc",
        "rev": "PS1",
        "link": "https://example.org/c/1/1/src/a.cc#1",
        "segments": [{"start": 1, "end": 1, "rows": [row]}],
    }
    figure = {
        "type": "figure",
        "id": "fig-a",
        "panes": [pane],
        "notes": [
            {"text": "note", "status": "verified", "anchors": [{"pane": 0, "start": 1, "end": 1}]}
        ],
    }
    return {
        "source": {"title": "T", "secret_note": "agent side only"},
        "captures": {"captures/out.txt": "hello"},
        "resolved": {
            "title": "A <b>title</b>",
            "lede": "Lede.",
            "change": {
                "number": 1,
                "patchset": 1,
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
                    "link": "https://example.org/c/1/1/src/a.cc",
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


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))
        self.write = self.store.add_token("writer", "write")
        self.read = self.store.add_token("reader", "read")
        self.server = self.start()

    def start(self, **options):
        server = make_server(self.store, "127.0.0.1", 0, **options)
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

    def push(self, body=None, token=None, path="/api/docs/v8/1"):
        return self.request("PUT", path, body or payload(), token or self.write)

    def test_api_requires_a_token(self):
        self.push()
        for method, path in (
            ("GET", "/api/docs"),
            ("GET", "/api/docs/v8/1"),
            ("GET", "/api/docs/v8/missing"),
            ("GET", "/api/anything"),
            ("PUT", "/api/docs/v8/1"),
            ("DELETE", "/api/docs/v8/1"),
        ):
            self.assertEqual(self.status(method, path), 401, (method, path))
            self.assertEqual(self.status(method, path, token="explain_bogus"), 401)
        self.assertEqual(len(self.store.list()), 1)

    def test_write_needs_a_write_token(self):
        self.assertEqual(self.push(token=self.read)[0].status, 403)
        self.assertEqual(self.store.list(), [])
        self.push()
        self.assertEqual(self.status("DELETE", "/api/docs/v8/1", token=self.read), 403)
        self.assertEqual(len(self.store.list()), 1)
        self.store.revoke_token("writer")
        self.assertEqual(self.push()[0].status, 401)

    def test_push_and_pull_revisions(self):
        response, data = self.push()
        self.assertEqual(response.status, 201)
        first = json.loads(data)
        self.assertEqual(first["rev"], 1)
        self.assertRegex(first["slug"], r"^[a-z]{12}$")
        self.assertEqual(first["path"], f"/{first['slug']}")
        second = payload()
        second["resolved"]["title"] = "Second"
        again = json.loads(self.push(second)[1])
        self.assertEqual((again["rev"], again["slug"]), (2, first["slug"]))
        other = json.loads(self.push(path="/api/docs/v8/2")[1])
        self.assertNotEqual(other["slug"], first["slug"])

        _, data = self.request("GET", "/api/docs/v8/1", token=self.read)
        stored = json.loads(data)
        self.assertEqual(stored["resolved"]["title"], "Second")
        self.assertEqual(stored["meta"]["pushed_by"], "writer")
        self.assertEqual(stored["revisions"], [1, 2])
        self.assertEqual(stored["captures"], {"captures/out.txt": "hello"})
        _, data = self.request("GET", "/api/docs/v8/1?rev=1", token=self.read)
        self.assertEqual(json.loads(data)["resolved"]["title"], "A <b>title</b>")
        self.assertEqual(self.status("GET", "/api/docs/v8/1?rev=9", token=self.read), 404)
        self.assertEqual(self.status("GET", "/api/docs/v8/3", token=self.read), 404)
        _, data = self.request("GET", "/api/docs", token=self.read)
        self.assertEqual(len(json.loads(data)["docs"]), 2)

    def test_pages_are_public_by_slug_only(self):
        slug = json.loads(self.push()[1])["slug"]
        response, data = self.request("GET", f"/{slug}")
        self.assertEqual(response.status, 200)
        self.assertIn(b'src="/static/viewer.js"', data)
        self.assertNotIn(slug.encode(), data)

        response, data = self.request("GET", f"/{slug}.json")
        self.assertEqual(response.status, 200)
        shown = json.loads(data)
        self.assertEqual(sorted(shown), ["meta", "resolved"])
        self.assertEqual(sorted(shown["meta"]), ["pushed_at", "rev"])
        # Agent-side content and the token name stay behind the API.
        for hidden in (b"agent side only", b"writer", b"captures/out.txt"):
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
            "/v8/1",
            "/v8/1.json",
            "/docs",
            "/slugs.json",
            "/tokens.json",
            f"/{slug}/",
            f"/static/../{slug}",
        ):
            self.assertEqual(self.status("GET", path), 404, path)

    def test_nothing_lists_or_links_pages(self):
        slug = json.loads(self.push()[1])["slug"].encode()
        for path in (
            "/",
            "/index.html",
            "/robots.txt",
            "/static/viewer.js",
            "/static/viewer.css",
            "/healthz",
            "/api/docs",
            "/sitemap.xml",
        ):
            _, data = self.request("GET", path)
            self.assertNotIn(slug, data, path)
        self.assertEqual(self.status("GET", "/"), 404)
        self.assertIn(b"Disallow: /", self.request("GET", "/robots.txt")[1])

    def test_unpublish(self):
        slug = json.loads(self.push()[1])["slug"]
        self.assertEqual(self.status("DELETE", "/api/docs/v8/1", token=self.write), 200)
        self.assertEqual(self.status("GET", f"/{slug}"), 404)
        self.assertEqual(self.status("GET", f"/{slug}.json"), 404)
        self.assertEqual(self.status("GET", "/api/docs/v8/1", token=self.read), 404)
        self.assertEqual(self.status("DELETE", "/api/docs/v8/1", token=self.write), 404)
        # A new push gets a new address.
        self.assertNotEqual(json.loads(self.push()[1])["slug"], slug)

    def test_invalid_documents_are_rejected(self):
        cases = []
        bad = payload()
        bad["resolved"]["change"]["link"] = "javascript:alert(1)"
        cases.append(bad)
        bad = payload()
        bad["resolved"]["files"][0]["link"] = "http://example.org/"
        cases.append(bad)
        bad = payload()
        bad["resolved"]["sections"][0]["id"] = 'x" onclick="y'
        cases.append(bad)
        bad = payload()
        bad["resolved"]["sections"][0]["blocks"].append({"type": "html", "html": "<p>"})
        cases.append(bad)
        bad = payload()
        bad["resolved"]["sections"][0]["blocks"][1]["notes"][0]["anchors"][0]["pane"] = 3
        cases.append(bad)
        bad = payload()
        bad["captures"] = {"../../etc/passwd": "x"}
        cases.append(bad)
        bad = payload()
        bad["resolved"]["change"]["repo"] = "/home/someone/v8"
        cases.append(bad)
        for bad in cases:
            response, data = self.push(bad)
            self.assertEqual(response.status, 422, data)
            self.assertTrue(json.loads(data)["details"])
        self.assertEqual(self.push("{not json")[0].status, 400)
        self.assertEqual(self.push("[" * 100000)[0].status, 400)
        self.assertEqual(self.store.list(), [])
        self.assertEqual(validate_push(payload()), [])

    def test_oversized_push_is_rejected(self):
        # The server answers from the headers alone, so do not send the body.
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        conn.putrequest("PUT", "/api/docs/v8/1")
        conn.putheader("Authorization", f"Bearer {self.write}")
        conn.putheader("Content-Length", str(9 * 1024 * 1024))
        conn.endheaders()
        self.assertEqual(conn.getresponse().status, 413)
        conn.close()
        self.assertEqual(self.store.list(), [])

    def test_document_ids(self):
        for path in (
            "/api/docs/v8/..",
            "/api/docs/V8/1",
            "/api/docs/v8/a%2Fb",
            "/api/docs/v8/.hidden",
            "/api/docs/v8",
        ):
            self.assertEqual(self.push(path=path)[0].status, 404, path)
        self.assertFalse(valid_id("v8", "../x"))
        self.assertFalse(valid_id("..", "1"))
        self.assertTrue(valid_id("v8", "8871610"))

    def test_headers(self):
        slug = json.loads(self.push()[1])["slug"]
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

    def test_host_check(self):
        server = self.start(hostname="Explain.test")
        slug = json.loads(self.push()[1])["slug"]

        def status(method, path, host, token=None):
            return self.status(method, path, token=token, headers={"Host": host}, server=server)

        self.assertEqual(status("GET", f"/{slug}", "explain.test"), 200)
        self.assertEqual(status("GET", f"/{slug}", "EXPLAIN.TEST"), 200)
        self.assertEqual(status("GET", f"/{slug}", "evil.example"), 421)
        self.assertEqual(status("GET", "/api/docs", "evil.example", self.read), 421)
        self.assertEqual(status("PUT", "/api/docs/v8/1", "evil.example", self.write), 421)
        self.assertEqual(status("DELETE", "/api/docs/v8/1", "evil.example", self.write), 421)
        self.assertEqual(status("GET", "/healthz", "localhost"), 200)

    def test_only_known_methods(self):
        slug = json.loads(self.push()[1])["slug"]
        for method in ("POST", "PATCH", "OPTIONS"):
            self.assertEqual(self.status(method, f"/{slug}"), 501, method)
            self.assertEqual(self.status(method, "/api/docs/v8/1", token=self.write), 501)

    def test_secret_files_are_private(self):
        self.push()
        for name in ("slugs.json", "tokens.json"):
            mode = (Path(self.tmp.name) / name).stat().st_mode & 0o777
            self.assertEqual(mode, 0o600, name)


if __name__ == "__main__":
    unittest.main()
