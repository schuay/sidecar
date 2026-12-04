# Copyright 2026 The explain developers
# SPDX-License-Identifier: MIT

"""End-to-end tests of the server over HTTP. Run: python3 -m unittest"""

import contextlib
import http.client
import io
import json
import socket
import tempfile
import threading
import time
import unittest
from pathlib import Path

from explain.document.check import check_push
from explain.server.app import make_server
from explain.server.store import NotOwner, Store, valid_key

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
        "lede": "Lede.",
        "anchor": {
            "commit": "0123456789abcdef",
            "gerrit": {**GERRIT, "patchset": patchset},
        },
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


def payload(patchset=1):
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
    return {
        "source": source(patchset),
        "captures": {"captures/out.txt": "hello"},
        "resolved": {
            "version": 1,
            "title": "A <b>title</b>",
            "lede": "Lede.",
            "anchor": {
                "commit": "0123456789abcdef",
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

    def push(self, body=None, token=None, path="/api/docs/v8/1/1"):
        return self.request("PUT", path, body or payload(), token or self.write)

    def test_api_requires_a_token(self):
        self.push()
        for method, path in (
            ("GET", "/api/docs"),
            ("GET", "/api/docs/v8/1/1"),
            ("GET", "/api/docs/v8/9/1"),
            ("GET", "/api/anything"),
            ("PUT", "/api/docs/v8/1/1"),
            ("DELETE", "/api/docs/v8/1/1"),
        ):
            self.assertEqual(self.status(method, path), 401, (method, path))
            self.assertEqual(self.status(method, path, token="explain_bogus"), 401)
        self.assertEqual(len(self.store.list()), 1)

    def test_write_needs_a_write_token(self):
        self.assertEqual(self.push(token=self.read)[0].status, 403)
        self.assertEqual(self.store.list(), [])
        self.push()
        self.assertEqual(self.status("DELETE", "/api/docs/v8/1/1", token=self.read), 403)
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
        # A newer patchset is a document of its own, at its own address.
        other = json.loads(self.push(payload(patchset=2), path="/api/docs/v8/1/2")[1])
        self.assertEqual(other["rev"], 1)
        self.assertNotEqual(other["slug"], first["slug"])

        _, data = self.request("GET", "/api/docs/v8/1/1", token=self.read)
        stored = json.loads(data)
        self.assertEqual(stored["resolved"]["title"], "Second")
        self.assertEqual(stored["meta"]["owner"], "writer")
        self.assertEqual(stored["revisions"], [1, 2])
        self.assertEqual(stored["captures"], {"captures/out.txt": "hello"})
        _, data = self.request("GET", "/api/docs/v8/1/1?rev=1", token=self.read)
        self.assertEqual(json.loads(data)["resolved"]["title"], "A <b>title</b>")
        self.assertEqual(self.status("GET", "/api/docs/v8/1/1?rev=9", token=self.read), 404)
        self.assertEqual(self.status("GET", "/api/docs/v8/1/3", token=self.read), 404)
        _, data = self.request("GET", "/api/docs", token=self.read)
        self.assertEqual(len(json.loads(data)["docs"]), 2)

    def test_pages_are_public_by_slug_only(self):
        slug = json.loads(self.push()[1])["slug"]
        response, data = self.request("GET", f"/{slug}")
        self.assertEqual(response.status, 200)
        self.assertIn(b'src="/static/ui.js"', data)
        self.assertIn(b'src="/static/host.js"', data)
        self.assertIn(b'href="/static/ui.css"', data)
        self.assertIn(b'href="/static/host.css"', data)
        self.assertNotIn(slug.encode(), data)

        response, data = self.request("GET", f"/{slug}.json")
        self.assertEqual(response.status, 200)
        shown = json.loads(data)
        self.assertEqual(sorted(shown), ["meta", "resolved"])
        self.assertEqual(sorted(shown["meta"]), ["pushed_at", "rev"])
        # Agent-side content and the token name stay behind the API.
        for hidden in (b"Agent-side title", b"writer"):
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

    def test_documents_belong_to_the_first_pusher(self):
        other = self.store.add_token("other", "write")
        self.assertEqual(self.push()[0].status, 201)

        response, data = self.push(token=other)
        self.assertEqual(response.status, 403)
        self.assertEqual(json.loads(data)["error"], "the document belongs to writer")
        self.assertEqual(self.status("DELETE", "/api/docs/v8/1/1", token=other), 403)
        self.assertEqual(self.store.revisions(("v8", "1", "1")), [1])

        # Every token can read it.
        self.assertEqual(self.status("GET", "/api/docs/v8/1/1", token=other), 200)
        self.assertEqual(self.status("GET", "/api/docs/v8/1/1", token=self.read), 200)
        # The other token owns what it pushes first, including newer patchsets.
        self.assertEqual(self.push(payload(2), token=other, path="/api/docs/v8/1/2")[0].status, 201)
        self.assertEqual(self.push(payload(2), path="/api/docs/v8/1/2")[0].status, 403)

        # Ownership follows the token's name, so a reissued token keeps it.
        self.store.revoke_token("writer")
        self.write = self.store.add_token("writer", "write")
        self.assertEqual(self.push()[0].status, 201)

    def test_other_tokens_are_refused_before_the_body_is_read(self):
        other = self.store.add_token("other", "write")
        self.push()
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        conn.putrequest("PUT", "/api/docs/v8/1/1")
        conn.putheader("Authorization", f"Bearer {other}")
        conn.putheader("Content-Length", "1000")
        conn.endheaders()
        # No body follows; a server waiting for it would time out instead.
        self.assertEqual(conn.getresponse().status, 403)
        conn.close()

    def test_slugs_stay_out_of_the_log(self):
        slug = json.loads(self.push()[1])["slug"]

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
                raw("GET /api/docs/v8/1/1 HTTP/1.1"),
            ]
        self.assertEqual(statuses, ["200", "200", "200", "200", "400", "400", "401"])
        self.assertNotIn(slug, log.getvalue())
        self.assertNotIn("Traceback", log.getvalue())
        self.assertEqual(log.getvalue().count('"GET <page>" 200'), 4)
        self.assertIn('"GET /api/docs/v8/1/1" 401', log.getvalue())

    def test_ownership_is_rechecked_when_storing(self):
        self.store.put(("v8", "1", "1"), payload(), pushed_by="writer")
        with self.assertRaises(NotOwner):
            self.store.put(("v8", "1", "1"), payload(), pushed_by="other")
        with self.assertRaises(NotOwner):
            self.store.delete(("v8", "1", "1"), deleted_by="other")
        self.assertEqual(self.store.revisions(("v8", "1", "1")), [1])

    def test_content_must_match_the_document_id(self):
        response, data = self.push(payload(patchset=2))
        self.assertEqual(response.status, 422)
        details = json.loads(data)["details"]
        self.assertIn(
            "error: source.anchor.gerrit.patchset: is 2, but the document is v8/1/1", details
        )
        self.assertEqual(self.push(path="/api/docs/v8/7/1")[0].status, 422)
        self.assertEqual(self.store.list(), [])

    def test_unpublish(self):
        slug = json.loads(self.push()[1])["slug"]
        self.assertEqual(self.status("DELETE", "/api/docs/v8/1/1", token=self.write), 200)
        self.assertEqual(self.status("GET", f"/{slug}"), 404)
        self.assertEqual(self.status("GET", f"/{slug}.json"), 404)
        self.assertEqual(self.status("GET", "/api/docs/v8/1/1", token=self.read), 404)
        self.assertEqual(self.status("DELETE", "/api/docs/v8/1/1", token=self.write), 404)
        # A new push gets a new address.
        self.assertNotEqual(json.loads(self.push()[1])["slug"], slug)

    def test_invalid_documents_are_rejected(self):
        def figure(doc):
            return doc["resolved"]["sections"][0]["blocks"][1]

        # Each case breaks one thing; the rejection must name it.
        cases = {
            "resolved.version": lambda d: d["resolved"].update(version=2),
            "source.version": lambda d: d["source"].pop("version"),
            "resolved.anchor.link": lambda d: d["resolved"]["anchor"].update(
                link="javascript:alert(1)"
            ),
            "resolved.anchor.gerrit": lambda d: d["resolved"]["anchor"].update(gerrit=GERRIT),
            "resolved.files[0].link": lambda d: d["resolved"]["files"][0].update(
                link="http://example.org/"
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
            "resolved.sections[0].blocks[2].items[0].status": lambda d: d["resolved"]["sections"][
                0
            ]["blocks"].append(
                {
                    "type": "risks",
                    "items": [{"level": "high", "status": "verified", "title": "r", "md": "m"}],
                }
            ),
            "resolved.sections[0].blocks[1].panes[0].onload": lambda d: figure(d)["panes"][
                0
            ].update(onload="x"),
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
            "resolved.anchor.commit": lambda d: d["resolved"]["anchor"].update(commit="deadbeef"),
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
            "source.anchor.gerrit.project": lambda d: d["source"]["anchor"]["gerrit"].update(
                project="chromium/src"
            ),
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
            response, data = self.push(bad)
            self.assertEqual(response.status, 422, path)
            details = json.loads(data)["details"]
            self.assertTrue(any(f": {path}:" in d for d in details), (path, details))
        self.assertEqual(self.push("{not json")[0].status, 400)
        self.assertEqual(self.push("[" * 100000)[0].status, 400)
        self.assertEqual(self.store.list(), [])
        self.assertEqual(check_push(payload(), ("v8", "1", "1")), [])

    def test_huge_line_numbers_are_rejected_quickly(self):
        bad = payload()
        figure = bad["resolved"]["sections"][0]["blocks"][1]
        figure["panes"][0]["segments"][0]["end"] = 999999999
        figure["notes"][0]["anchors"][0].update(start=1, end=999999999)
        started = time.monotonic()
        problems = check_push(bad, ("v8", "1", "1"))
        self.assertLess(time.monotonic() - started, 0.5)
        self.assertEqual(len(problems), 2)

    def test_oversized_push_is_rejected(self):
        # The server answers from the headers alone, so do not send the body.
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        conn.putrequest("PUT", "/api/docs/v8/1/1")
        conn.putheader("Authorization", f"Bearer {self.write}")
        conn.putheader("Content-Length", str(9 * 1024 * 1024))
        conn.endheaders()
        self.assertEqual(conn.getresponse().status, 413)
        conn.close()
        self.assertEqual(self.store.list(), [])

    def test_document_ids(self):
        for path in (
            "/api/docs/v8/1/..",
            "/api/docs/V8/1/1",
            "/api/docs/v8/a%2Fb/1",
            "/api/docs/v8/.hidden/1",
            "/api/docs/v8/1/0",
            "/api/docs/v8/01/1",
            "/api/docs/v8/1",
            "/api/docs/v8/1/1/1",
        ):
            self.assertEqual(self.push(path=path)[0].status, 404, path)
        self.assertFalse(valid_key(("v8", "..", "1")))
        self.assertFalse(valid_key(("..", "1", "1")))
        self.assertFalse(valid_key(("v8", "1")))
        self.assertTrue(valid_key(("v8", "8871610", "7")))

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
        self.assertEqual(status("PUT", "/api/docs/v8/1/1", "evil.example", self.write), 421)
        self.assertEqual(status("DELETE", "/api/docs/v8/1/1", "evil.example", self.write), 421)
        self.assertEqual(status("GET", "/healthz", "localhost"), 200)

    def test_only_known_methods(self):
        slug = json.loads(self.push()[1])["slug"]
        for method in ("POST", "PATCH", "OPTIONS"):
            self.assertEqual(self.status(method, f"/{slug}"), 501, method)
            self.assertEqual(self.status(method, "/api/docs/v8/1/1", token=self.write), 501)

    def test_secret_files_are_private(self):
        self.push()
        for name in ("slugs.json", "tokens.json"):
            mode = (Path(self.tmp.name) / name).stat().st_mode & 0o777
            self.assertEqual(mode, 0o600, name)


if __name__ == "__main__":
    unittest.main()
