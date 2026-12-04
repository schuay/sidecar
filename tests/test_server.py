"""End-to-end tests of the server over HTTP. Run: python3 -m unittest"""

import copy
import http.client
import json
import tempfile
import threading
import unittest
from pathlib import Path

from explain.schema import validate_push
from explain.server import make_server
from explain.store import Store, valid_id

PASSWORD = "correct horse battery"


def payload():
    row = {"n": 1, "t": "add", "text": "<script>alert(1)</script>"}
    pane = {"kind": "source", "lang": "cpp", "path": "src/a.cc", "rev": "PS1",
            "link": "https://example.org/c/1/1/src/a.cc#1",
            "segments": [{"start": 1, "end": 1, "rows": [row]}]}
    figure = {"type": "figure", "id": "fig-a", "panes": [pane],
              "notes": [{"text": "note", "status": "verified",
                         "anchors": [{"pane": 0, "start": 1, "end": 1}]}]}
    return {
        "source": {"title": "T"},
        "captures": {"captures/out.txt": "hello"},
        "resolved": {
            "title": "A <b>title</b>",
            "lede": "Lede.",
            "change": {"number": 1, "patchset": 1, "component": "maglev",
                       "owner": "someone", "link": "https://example.org/c/1"},
            "files": [{"path": "src/a.cc", "added": 1, "removed": 0, "role": "core",
                       "link": "https://example.org/c/1/1/src/a.cc"}],
            "sections": [{"id": "one", "kicker": "Part 1", "title": "One",
                          "blocks": [{"type": "prose", "md": "Text."}, figure]}],
        },
    }


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(Path(self.tmp.name))
        self.store.set_password(PASSWORD)
        self.write = self.store.add_token("writer", "write")
        self.read = self.store.add_token("reader", "read")
        self.server = make_server(self.store, "127.0.0.1", 0, secure_cookies=False)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def request(self, method, path, body=None, token=None, cookie=None, headers=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=10)
        headers = dict(headers or {})
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if cookie:
            headers["Cookie"] = cookie
        if isinstance(body, (dict, list)):
            body = json.dumps(body)
        conn.request(method, path, body=body, headers=headers)
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response, data

    def push(self, body=None, token=None, path="/api/docs/v8/1"):
        return self.request("PUT", path, body or payload(), token or self.write)

    def login(self, password=PASSWORD, next_path="/"):
        form = f"password={password.replace(' ', '+')}&next={next_path}"
        response, _ = self.request("POST", "/login", form, headers={
            "Content-Type": "application/x-www-form-urlencoded"})
        cookie = (response.getheader("Set-Cookie") or "").split(";")[0]
        return response, cookie

    def test_everything_requires_authentication(self):
        slug = json.loads(self.push()[1])["slug"]
        response, _ = self.request("GET", "/")
        self.assertEqual(response.status, 303)
        self.assertEqual(response.getheader("Location"), "/login?next=%2F")
        # An existing and a missing page are indistinguishable without a session.
        for path in (f"/{slug}", "/aaaaaaaa", "/v8/1"):
            self.assertEqual(self.request("GET", path)[0].status, 303, path)
        for path in (f"/api/view/{slug}", "/api/view/aaaaaaaa"):
            response, data = self.request("GET", path)
            self.assertEqual((response.status, data), (401, b'{"error": "unauthorized"}'))
        self.assertEqual(self.request("GET", f"/api/view/{slug}", token=self.write)[0].status, 401)
        self.assertEqual(self.request("GET", "/api/docs")[0].status, 401)
        self.assertEqual(self.request("GET", "/api/docs/v8/1")[0].status, 401)
        self.assertEqual(self.request("GET", "/api/docs", token="explain_bogus")[0].status, 401)
        self.assertEqual(self.request("GET", "/healthz")[0].status, 200)
        self.assertEqual(self.request("GET", "/static/viewer.js")[0].status, 200)
        self.assertEqual(self.request("GET", "/static/../store.py")[0].status, 404)

    def test_push_needs_a_write_token(self):
        self.assertEqual(self.request("PUT", "/api/docs/v8/1", payload())[0].status, 401)
        self.assertEqual(self.push(token=self.read)[0].status, 403)
        self.assertEqual(self.store.list(), [])
        self.store.revoke_token("writer")
        self.assertEqual(self.push()[0].status, 401)

    def test_push_and_pull_revisions(self):
        response, data = self.push()
        self.assertEqual(response.status, 201)
        first = json.loads(data)
        self.assertEqual(first["rev"], 1)
        self.assertRegex(first["slug"], r"^[a-z]{8}$")
        self.assertEqual(first["path"], f"/{first['slug']}")
        second = payload()
        second["resolved"]["title"] = "Second"
        again = json.loads(self.push(second)[1])
        self.assertEqual((again["rev"], again["slug"]), (2, first["slug"]))
        other = json.loads(self.push(path="/api/docs/v8/2")[1])
        self.assertNotEqual(other["slug"], first["slug"])

        response, data = self.request("GET", "/api/docs/v8/1", token=self.read)
        stored = json.loads(data)
        self.assertEqual(stored["resolved"]["title"], "Second")
        self.assertEqual(stored["meta"]["pushed_by"], "writer")
        self.assertEqual(stored["revisions"], [1, 2])
        self.assertEqual(stored["captures"], {"captures/out.txt": "hello"})
        _, data = self.request("GET", "/api/docs/v8/1?rev=1", token=self.read)
        self.assertEqual(json.loads(data)["resolved"]["title"], "A <b>title</b>")
        self.assertEqual(self.request("GET", "/api/docs/v8/1?rev=9", token=self.read)[0].status, 404)
        self.assertEqual(self.request("GET", "/api/docs/v8/3", token=self.read)[0].status, 404)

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
        for path in ("/api/docs/api/1", "/api/docs/v8/..", "/api/docs/V8/1",
                     "/api/docs/v8/a%2Fb", "/api/docs/v8/.hidden"):
            self.assertEqual(self.push(path=path)[0].status, 404, path)
        self.assertFalse(valid_id("static", "1"))
        self.assertFalse(valid_id("v8", "../x"))
        self.assertTrue(valid_id("v8", "8871610"))

    def test_login_session_and_logout(self):
        slug = json.loads(self.push()[1])["slug"]
        response, cookie = self.login("wrong password!")
        self.assertEqual(response.status, 401)
        self.assertEqual(cookie, "")

        response, cookie = self.login(next_path=f"/{slug}")
        self.assertEqual(response.status, 303)
        self.assertEqual(response.getheader("Location"), f"/{slug}")
        self.assertIn("HttpOnly", response.getheader("Set-Cookie"))
        self.assertIn("SameSite=Lax", response.getheader("Set-Cookie"))

        response, data = self.request("GET", "/", cookie=cookie)
        self.assertEqual(response.status, 200)
        self.assertIn(b"A &lt;b&gt;title&lt;/b&gt;", data)
        self.assertNotIn(b"<b>title</b>", data)
        self.assertIn(f'href="/{slug}"'.encode(), data)
        self.assertEqual(self.request("GET", f"/{slug}", cookie=cookie)[0].status, 200)
        self.assertEqual(self.request("GET", "/aaaaaaaa", cookie=cookie)[0].status, 404)
        self.assertEqual(self.request("GET", "/v8/1", cookie=cookie)[0].status, 404)

        response, data = self.request("GET", f"/api/view/{slug}", cookie=cookie)
        self.assertEqual(response.status, 200)
        self.assertEqual(sorted(json.loads(data)), ["meta", "resolved", "revisions"])
        self.assertEqual(self.request("GET", "/api/view/aaaaaaaa", cookie=cookie)[0].status, 404)
        # A browser session reads through the view API only and cannot write.
        self.assertEqual(self.request("GET", "/api/docs/v8/1", cookie=cookie)[0].status, 401)
        self.assertEqual(self.request("GET", "/api/docs", cookie=cookie)[0].status, 401)
        self.assertEqual(self.request("PUT", "/api/docs/v8/1", payload(), cookie=cookie)[0].status, 401)

        self.request("POST", "/logout", "", cookie=cookie)
        self.assertEqual(self.request("GET", "/", cookie=cookie)[0].status, 303)
        self.assertEqual(self.request("GET", f"/api/view/{slug}", cookie=cookie)[0].status, 401)
        self.assertEqual(self.request("GET", "/", cookie="explain=forged")[0].status, 303)

    def test_login_redirect_stays_on_site(self):
        for target in ("//evil.example", "https://evil.example", "/x%0d%0aSet-Cookie:a=b"):
            response, _ = self.login(next_path=target)
            self.assertEqual(response.status, 303)
            self.assertEqual(response.getheader("Location"), "/", target)
            self.assertNotIn("a=b", response.getheader("Set-Cookie"))

    def test_cross_site_form_posts_are_refused(self):
        response, _ = self.request("POST", "/login", "password=x", headers={
            "Origin": "https://evil.example",
            "Content-Type": "application/x-www-form-urlencoded"})
        self.assertEqual(response.status, 403)

    def test_login_is_throttled(self):
        for _ in range(4):
            self.login("wrong password!")
        self.assertEqual(self.login()[0].status, 429)

    def test_security_headers(self):
        response, _ = self.request("GET", "/login")
        csp = response.getheader("Content-Security-Policy")
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("unsafe-inline", csp)
        self.assertEqual(response.getheader("X-Content-Type-Options"), "nosniff")

    def test_secure_defaults_and_host_check(self):
        server = make_server(self.store, "127.0.0.1", 0, hostname="explain.test")
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            def get(path, host, method="GET", body=None):
                conn = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
                conn.request(method, path, body=body, headers={
                    "Host": host, "Content-Type": "application/x-www-form-urlencoded"})
                response = conn.getresponse()
                response.read()
                conn.close()
                return response

            self.assertEqual(get("/login", "explain.test").status, 200)
            self.assertEqual(get("/login", "evil.example").status, 421)
            self.assertEqual(get("/api/docs", "evil.example").status, 421)
            self.assertEqual(get("/healthz", "localhost").status, 200)
            self.assertIn("max-age", get("/login", "explain.test").getheader("Strict-Transport-Security"))

            form = f"password={PASSWORD.replace(' ', '+')}"
            cookie = get("/login", "explain.test", "POST", form).getheader("Set-Cookie")
            self.assertTrue(cookie.startswith("__Host-explain="), cookie)
            self.assertIn("; Secure", cookie)
            self.assertIn("Path=/", cookie)
            self.assertNotIn("Domain", cookie)
        finally:
            server.shutdown()
            server.server_close()

    def test_slug_file_is_private(self):
        self.push()
        for name in ("slugs.json", "tokens.json", "password.json"):
            mode = (Path(self.tmp.name) / name).stat().st_mode & 0o777
            self.assertEqual(mode, 0o600, name)


if __name__ == "__main__":
    unittest.main()
