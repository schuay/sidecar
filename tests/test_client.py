# SPDX-License-Identifier: MIT

"""Tests of the client operations and the command line."""

import contextlib
import errno
import http.server
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from helpers import document, make_repo, write

from sidecar import cli, client, config, operations, page
from sidecar.client import ClientError
from sidecar.document.capture import clean
from sidecar.document.gerrit import parse_change_url
from sidecar.document.resolve import shell_line
from sidecar.document.scaffold import guess_role, split_subject
from sidecar.document.schema import BUDGETS, DOC_ID_RE, SOURCE
from sidecar.errors import CheckFailed, SidecarError
from sidecar.operations import check_repo
from sidecar.server.app import SECURITY_HEADERS, make_server
from sidecar.server.store import Store

URL = "https://review.example.org/c/v8/v8/+/123/2"


def run_cli(*argv):
    """Run the command line. Returns (exit status, stdout, stderr)."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            status = cli.main(list(argv))
        except SystemExit as e:
            status = e.code
    return status, out.getvalue(), err.getvalue()


def local_document(path: str) -> dict:
    """A document without an anchor, whose one pane reads a local file."""
    pane = {"kind": "source", "path": path, "ranges": [[1, 1]]}
    figure = {"type": "figure", "id": "f", "panes": [pane]}
    section = {"id": "s", "kicker": "1", "title": "Code", "blocks": [figure]}
    return {
        "version": 1,
        "title": "Local",
        "summary": {"what": "Lede.", "why": "Why.", "how": "How."},
        "sections": [section],
    }


class ScaffoldTest(unittest.TestCase):
    def test_parse_change_url(self):
        self.assertEqual(
            parse_change_url("https://chromium-review.googlesource.com/c/v8/v8/+/8871610/7"),
            {
                "host": "chromium-review.googlesource.com",
                "project": "v8/v8",
                "number": 8871610,
                "patchset": 7,
            },
        )
        found = parse_change_url("https://h.example/c/chromium/src/+/5/3/src/a.cc#12")
        self.assertEqual((found["project"], found["patchset"]), ("chromium/src", 3))
        self.assertNotIn("patchset", parse_change_url("https://h.example/c/v8/v8/+/5"))
        for bad in ("http://h.example/c/v8/v8/+/5", "https://h.example/5", "not a url"):
            with self.assertRaises(SidecarError, msg=bad):
                parse_change_url(bad)

    def test_subject_and_roles(self):
        self.assertEqual(split_subject("[maglev][arm64] Do it"), ("maglev, arm64", "Do it"))
        self.assertEqual(split_subject("Do it [later]"), ("", "Do it [later]"))
        self.assertEqual(guess_role("test/mjsunit/a.js"), "test")
        self.assertEqual(guess_role("src/foo_unittest.cc"), "test")
        self.assertEqual(guess_role("tools/testrunner/a.py"), "")
        self.assertEqual(guess_role("src/maglev/maglev-ir.h"), "")


class ClientTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tmp.name)
        cls.repo = cls.root / "repo"
        cls.commits = make_repo(cls.repo)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_init_writes_a_document_that_passes_the_check(self):
        target = self.root / "init"
        status, out, _ = run_cli(
            "init", str(target), "--repo", str(self.repo), "--change", URL, "--commit", "HEAD"
        )
        self.assertEqual(status, 0)
        doc = json.loads((target / "walkthrough.json").read_text())
        self.assertEqual(doc["version"], 1)
        self.assertEqual(doc["title"], "Change things")
        self.assertEqual(doc["anchor"]["component"], "maglev, arm64")
        self.assertEqual(doc["anchor"]["owner"], "tester")
        self.assertEqual(doc["anchor"]["commit"], self.commits["change"])
        self.assertEqual(
            (doc["anchor"]["gerrit"]["number"], doc["anchor"]["gerrit"]["patchset"]), (123, 2)
        )
        self.assertEqual(doc["files"]["test/t.js"], {"role": "test"})
        self.assertEqual(doc["files"]["src/a.cc"], {})

        status, out, err = run_cli("check", str(target / "walkthrough.json"), "--resolve")
        self.assertEqual(status, 0, err)
        self.assertEqual(out.count("placeholder text"), 5)

        status, _, err = run_cli("init", str(target), "--repo", str(self.repo), "--change", URL)
        self.assertEqual(status, 1)
        self.assertIn("pass --force", err)
        status, _, err = run_cli(
            "init", str(self.root / "x"), "--repo", str(self.repo), "--change", URL[:-2]
        )
        self.assertIn("missing Gerrit patchset", err)

    def test_init_supports_git_diff_snapshot_local_and_captures_only(self):
        # Git diff against parent commit (no Gerrit, --commit defaults to HEAD).
        diff_dir = self.root / "init-diff"
        status, _, err = run_cli("init", str(diff_dir), "--repo", str(self.repo))
        self.assertEqual(status, 0, err)
        diff_doc = json.loads((diff_dir / "walkthrough.json").read_text())
        self.assertEqual(diff_doc["anchor"]["commit"], self.commits["change"])
        self.assertEqual(diff_doc["anchor"]["base"], self.commits["before"])
        self.assertNotIn("gerrit", diff_doc["anchor"])
        self.assertIn("src/a.cc", diff_doc["files"])

        # Snapshot (no diff, no files map).
        snap_dir = self.root / "init-snap"
        status, _, err = run_cli("init", str(snap_dir), "--repo", str(self.repo), "--snapshot")
        self.assertEqual(status, 0, err)
        snap_doc = json.loads((snap_dir / "walkthrough.json").read_text())
        self.assertEqual(snap_doc["anchor"]["commit"], self.commits["change"])
        self.assertNotIn("base", snap_doc["anchor"])
        self.assertNotIn("files", snap_doc)

        # Local root directory (no git commit).
        local_dir = self.root / "init-local"
        status, _, err = run_cli("init", str(local_dir), "--root", str(self.repo))
        self.assertEqual(status, 0, err)
        local_doc = json.loads((local_dir / "walkthrough.json").read_text())
        self.assertEqual(local_doc["anchor"], {"root": str(self.repo.resolve())})
        self.assertNotIn("files", local_doc)

        # Captures-only (no anchor at all).
        cap_dir = self.root / "init-cap"
        status, _, err = run_cli("init", str(cap_dir))
        self.assertEqual(status, 0, err)
        cap_doc = json.loads((cap_dir / "walkthrough.json").read_text())
        self.assertNotIn("anchor", cap_doc)
        self.assertEqual(run_cli("check", str(cap_dir / "walkthrough.json"), "--resolve")[0], 0)

    def test_check_output_and_status(self):
        doc = document(self.commits["change"], self.repo)
        path = write(self.root / "check", doc)
        self.assertEqual(run_cli("check", str(path))[0], 0)

        doc["sections"][0]["blocks"][0]["notes"][0]["anchors"][0]["from"] = "return 100"
        write(self.root / "check", doc)
        self.assertEqual(run_cli("check", str(path))[0], 0)
        status, out, _ = run_cli("check", str(path), "--resolve", "--json")
        self.assertEqual(status, 1)
        result = json.loads(out)
        self.assertFalse(result["ok"])
        self.assertEqual(
            [p["path"] for p in result["problems"]],
            ["sections[0].blocks[0].notes[0].anchors[0].from"],
        )
        # A newer commit is resolved without changing the document.
        doc["sections"][0]["blocks"][0]["notes"][0]["anchors"][0]["from"] = "return 10"
        write(self.root / "check", doc)
        status, out, _ = run_cli("check", str(path), "--commit", self.commits["later"])
        self.assertEqual(status, 1)
        self.assertIn("'return 10' not found", out)

        (self.root / "check/walkthrough.json").write_text('{"title": 1,\n  oops}')
        status, _, err = run_cli("check", str(path))
        self.assertEqual(status, 1)
        self.assertIn("walkthrough.json:2:3: Expecting property name", err)

    def test_minor_cli_behavior(self):
        doc = document(self.commits["change"])
        # anchor.root is relative to the document's folder.
        doc["anchor"]["root"] = "../repo"
        doc["title"] = "Title \x1b]0;evil\x07 \x1b[2J"
        path = write(self.root / "minor", doc)
        status, out, err = run_cli("check", "--repo", str(self.repo), str(path))
        self.assertEqual(status, 0, err)
        status, out, err = run_cli("check", str(path), "--resolve")
        self.assertEqual(status, 0, err)
        status, out, _ = run_cli("show", str(path))
        self.assertEqual(status, 0)
        self.assertNotIn("\x1b", out)
        self.assertTrue(out.startswith("Title ?]0;evil? ?[2J\n"))

    def test_strict_fails_on_warnings(self):
        doc = document(self.commits["change"], self.repo)
        doc["summary"]["why"] = "TODO"
        path = write(self.root / "strict", doc)
        self.assertEqual(run_cli("check", str(path))[0], 0)
        self.assertEqual(run_cli("check", str(path), "--strict")[0], 1)

    def test_build_and_show(self):
        path = write(self.root / "build", document(self.commits["change"], self.repo))
        output = self.root / "build/out.html"
        status, _, err = run_cli("build", str(path), "-o", str(output))
        self.assertEqual(status, 0, err)
        html = output.read_text()
        self.assertIn("window.SIDECAR_DATA = ", html)
        self.assertNotIn(str(self.repo), html)

        status, out, _ = run_cli("show", str(path))
        self.assertEqual(status, 0)
        self.assertIn("-- figure #fig-a", out)
        self.assertIn("[1]    2 +   return 10;", out)
        self.assertIn("          -   return 1;", out)
        self.assertIn("[1] (unverified) The new value.  @ pane 0:2", out)
        status, out, _ = run_cli("show", str(path), "--outline")
        self.assertNotIn("return 10;", out.split("[1] (unverified)")[0])

        status, out, err = run_cli("show", str(path), "--summary")
        self.assertEqual(status, 0, err)
        self.assertIn("figure #fig-a", out)
        self.assertIn("src/a.cc  1-3, 5-8  (8 lines)", out)

        status, out, err = run_cli("show", str(path), "--figure", "fig-a")
        self.assertEqual(status, 0, err)
        self.assertTrue(out.startswith("-- figure #fig-a"))
        self.assertNotIn("== Part 1", out)

        status, out, err = run_cli("show", str(path), "--section", "one")
        self.assertEqual(status, 0, err)
        self.assertTrue(out.startswith("== Part 1: One  #one"))
        self.assertNotIn("Files\n", out)

        self.assertEqual(run_cli("show", str(path), "--figure", "nope")[0], 1)
        self.assertEqual(run_cli("show", str(path), "--section", "nope")[0], 1)

    def test_resolve_command(self):
        path = write(self.root / "resolve", document(self.commits["change"], self.repo))
        status, out, err = run_cli("resolve", str(path))
        self.assertEqual(status, 0, err)
        resolved = json.loads(out)
        self.assertEqual(resolved["version"], 1)
        self.assertEqual(resolved["anchor"]["label"], "CL 123 · PS2")
        self.assertNotIn("gerrit", resolved["anchor"])
        self.assertNotIn("root", resolved["anchor"])

        out_file = self.root / "resolve/resolved.json"
        status, _, err = run_cli("resolve", str(path), "-o", str(out_file))
        self.assertEqual(status, 0, err)
        self.assertEqual(json.loads(out_file.read_text()), resolved)

    def test_standalone_page_embeds_text_safely(self):
        doc = document(self.commits["change"], self.repo)
        doc["title"] = "<!--<script> and </script><b>"
        path = write(self.root / "embed", doc)
        output = self.root / "embed/out.html"
        operations.build(path, output)
        html = output.read_text()
        # The data, renderer and host are the only scripts, and no comment opens.
        self.assertEqual(html.count("<script>"), 3)
        self.assertEqual(html.count("</script>"), 3)
        self.assertNotIn("<!--", html)
        data = html.split("window.SIDECAR_DATA = ", 1)[1].split(";</script>", 1)[0]
        self.assertEqual(json.loads(data)["title"], doc["title"])

    def test_build_refuses_a_broken_document(self):
        doc = document(self.commits["change"], self.repo)
        doc["sections"][0]["blocks"][0]["panes"][0]["ranges"][0][0] = "int z()"
        path = write(self.root / "broken", doc)
        with self.assertRaises(CheckFailed) as caught:
            operations.build(path, self.root / "broken/out.html")
        self.assertEqual(len(caught.exception.problems), 1)
        self.assertFalse((self.root / "broken/out.html").exists())

    def test_plugin_install_and_open(self):
        home, target = self.root / "home", self.root / "plugins/v8-sidecar"
        pages, sidecar = home / ".local/share/sidecar/pages", target / "sidecars/viewer"
        path = write(self.root / "open", document(self.commits["change"], self.repo))
        with mock.patch.dict(os.environ, {"HOME": str(home), "XDG_DATA_HOME": "/nonexistent"}):
            self.assertEqual(config.pages_dir(), pages)
            status, out, err = run_cli("plugin", "--dir", str(target))
            self.assertEqual(status, 0, err)
            self.assertIn(str(target), out)
            status, link, err = run_cli("open", str(path))
            self.assertEqual(status, 0, err)
            self.assertEqual(run_cli("open", str(path))[1], link)

        self.assertEqual(json.loads((target / "plugin.json").read_text())["name"], "v8-sidecar")
        self.assertTrue((target / "skills/show-walkthrough/SKILL.md").is_file())
        static = {f.name: f.read_text() for f in (sidecar / "static").iterdir()}
        self.assertEqual(static, page.plugin_files())
        served = set(re.findall(r'(?:src|href)="/static/([^"]+)"', static["index.html"]))
        self.assertEqual(served | {"index.html"}, set(static))

        # The installed files name no user: the manifest and the backend
        # repeat the pages folder relative to the home directory.
        installed = [f for f in target.rglob("*") if f.is_file()]
        self.assertFalse([f for f in installed if str(self.root) in f.read_text()])
        manifest = json.loads((sidecar / "sidecar.json").read_text())
        self.assertEqual(manifest["args"], ["main.mjs"])
        below_home = pages.relative_to(home)
        self.assertEqual(manifest["sandbox"], {"read_only_paths": [f"${{HOME}}/{below_home}"]})
        backend = (sidecar / "main.mjs").read_text()
        self.assertIn("homedir(), " + ", ".join(f"'{part}'" for part in below_home.parts), backend)
        self.assertIn(f"/{DOC_ID_RE.pattern}/", backend)
        # The page is framed by the host; otherwise the server's policy holds.
        policy = SECURITY_HEADERS["Content-Security-Policy"].removesuffix(
            "; frame-ancestors 'none'"
        )
        self.assertIn(policy, backend.replace('" +\n      "', ""))

        # The vendored libraries are their own file, so that an install can
        # leave them out and name where the machine has them instead.
        self.assertEqual(static["vendor.js"] + "\n" + static["ui.js"], page.ui_js())
        self.assertIn("Chris Pettitt", static["vendor.js"])
        elsewhere = ["/opt/lib/dagre.js", "/mnt/lib/dagre.js"]
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            flags = [arg for path in elsewhere for arg in ("--vendor-from", path)]
            self.assertEqual(run_cli("plugin", "--dir", str(target), *flags)[0], 0)
        self.assertFalse((sidecar / "static/vendor.js").exists())
        files = [f for f in target.rglob("*") if f.is_file()]
        self.assertFalse([f for f in files if "Chris Pettitt" in f.read_text()])
        manifest = json.loads((sidecar / "sidecar.json").read_text())
        self.assertEqual(manifest["args"], ["main.mjs", *elsewhere])
        self.assertEqual(manifest["sandbox"]["read_only_paths"][1:], elsewhere)

        # The plugin carries this command line, without the viewer files, and
        # its wrapper finds it from wherever the plugin is installed.
        lib = target / "lib/sidecar"
        self.assertTrue((lib / "cli.py").is_file())
        for name in ("prompt.md", "authoring.md", "format.md"):
            self.assertTrue((lib / "guide" / name).is_file())
        self.assertFalse([d for d in ("ui", "host", "antigravity") if (lib / d).exists()])
        env = {**os.environ, "HOME": str(home)}
        env["PATH"] = f"{Path(sys.executable).parent}{os.pathsep}{env['PATH']}"
        env.pop("PYTHONPATH", None)
        ran = subprocess.run(
            [str(target / "bin/sidecar"), "open", str(path)],
            capture_output=True,
            text=True,
            env=env,
            cwd=self.root,
            check=False,
        )
        self.assertEqual((ran.returncode, ran.stdout), (0, link), ran.stderr)
        self.assertFalse(list(target.rglob("__pycache__")))

        doc_id = link.strip().removeprefix("sidecar://v8-sidecar/viewer/?doc=")
        self.assertRegex(doc_id, DOC_ID_RE)
        self.assertEqual([f.name for f in pages.iterdir()], [f"{doc_id}.json"])
        self.assertEqual(
            json.loads((pages / f"{doc_id}.json").read_text()), operations.resolve(path)[0]
        )
        self.assertEqual(pages.stat().st_mode & 0o777, 0o700)

    def test_open_refuses_a_broken_document(self):
        doc = document(self.commits["change"], self.repo)
        doc["sections"][0]["blocks"][0]["panes"][0]["ranges"][0][0] = "int z()"
        path = write(self.root / "open-broken", doc)
        home = self.root / "home-broken"
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            self.assertEqual(run_cli("open", str(path))[0], 1)
        self.assertFalse(home.exists())

    def test_open_and_profile_report_readonly_filesystem_cleanly(self):
        path = write(self.root / "open-ro", document(self.commits["change"], self.repo))
        ro = OSError(errno.EROFS, "Read-only file system")
        with (
            mock.patch.dict(os.environ, {"HOME": str(self.root / "home-ro")}),
            mock.patch.object(Path, "mkdir", side_effect=ro),
        ):
            status, out, err = run_cli("open", str(path))
        self.assertEqual((status, out), (1, ""))
        self.assertIn("cannot write", err)
        self.assertIn("sandbox", err)

        cfg_file = self.root / "cfg-ro/sidecar/sidecar.toml"
        with (
            mock.patch.dict(os.environ, {"SIDECAR_CONFIG": str(cfg_file)}, clear=False),
            mock.patch.object(Path, "mkdir", side_effect=ro),
        ):
            status, out, err = run_cli("profile", "prod", "https://sidecar.example.org")
        self.assertEqual((status, out), (1, ""))
        self.assertIn("cannot write", err)
        self.assertIn("sandbox", err)

    def test_pane_command(self):
        path = write(self.root / "pane", document(self.commits["change"], self.repo))
        status, out, err = run_cli("pane", str(path), "src/a.cc", "1,5-8")
        self.assertEqual(status, 0, err)
        pane = json.loads(out)
        self.assertEqual(pane["ranges"], [["int  a() {"], ["int b() {", "}"]])

        # Into a figure: the document gains the pane and still resolves to
        # exactly the lines asked for.
        status, _, err = run_cli("pane", str(path), "src/a.cc", "2-3", "--figure", "fig-a")
        self.assertEqual(status, 0, err)
        problems, resolved = check_repo(json.loads(path.read_text()), path.parent)
        self.assertEqual(problems, [])
        segment = resolved["sections"][0]["blocks"][0]["panes"][2]["segments"][0]
        self.assertEqual((segment["start"], segment["end"]), (2, 3))

        self.assertEqual(run_cli("pane", str(path), "src/a.cc", "1", "--figure", "nope")[0], 1)
        # The figure has 3 panes now, the most columns take; a stack takes more.
        status, _, err = run_cli("pane", str(path), "src/a.cc", "5", "--figure", "fig-a")
        self.assertEqual(status, 1)
        self.assertIn("set its layout to 'stack'", err)
        doc = json.loads(path.read_text())
        doc["sections"][0]["blocks"][0]["layout"] = "stack"
        path.write_text(json.dumps(doc))
        self.assertEqual(run_cli("pane", str(path), "src/a.cc", "5", "--figure", "fig-a")[0], 0)
        # A capture is named as `capture` names it; other files are refused.
        (path.parent / "captures").mkdir()
        (path.parent / "captures/out.txt").write_text("one\ntwo\n")
        status, out, err = run_cli("pane", str(path), "out.txt", "2", "--capture")
        self.assertEqual(status, 0, err)
        self.assertEqual(json.loads(out)["file"], "captures/out.txt")
        status, _, err = run_cli("pane", str(path), "../walkthrough.json", "1", "--capture")
        self.assertEqual(status, 1)
        self.assertIn("bad capture name", err)
        self.assertEqual(run_cli("pane", str(path), "src/a.cc", "3,1")[0], 1)
        self.assertEqual(run_cli("pane", str(path), "src/a.cc", "99")[0], 1)

    def test_capture(self):
        target = self.root / "capture"
        script = 'printf "\\033[1;31mred\\033[0m\\n"; echo "$HOME/x"; echo err >&2; exit 3'
        argv = ["capture", "out.txt", "--dir", str(target), "--", "sh", "-c", script]
        status, _, err = run_cli(*argv)
        self.assertEqual(status, 1)
        self.assertIn("sidecar init", err)
        self.assertEqual(run_cli("init", str(target))[0], 0)

        status, out, err = run_cli(*argv)
        self.assertEqual(status, 0, err)
        self.assertIn("exited with status 3", err)
        self.assertEqual(
            (target / "captures/out.txt").read_text(), "\x1b[1;31mred\x1b[0m\n~/x\nerr\n"
        )
        pane = json.loads(out)
        self.assertEqual(pane, {"kind": "capture", "file": "captures/out.txt", "ranges": [[1, 3]]})
        # The document records how the file was made.
        doc = json.loads((target / "walkthrough.json").read_text())
        self.assertEqual(doc["captures"]["captures/out.txt"], {"command": ["sh", "-c", script]})

        # Into a figure, run elsewhere: the pane is added and the directory kept.
        doc["sections"][0]["blocks"].append({"type": "figure", "id": "run", "panes": [pane]})
        (target / "walkthrough.json").write_text(json.dumps(doc))
        status, out, err = run_cli(
            "capture",
            "pwd.txt",
            "--dir",
            str(target),
            "--cwd",
            str(target / "captures"),
            "--figure",
            "run",
            "--",
            "pwd",
        )
        self.assertEqual(status, 0, err)
        self.assertEqual(out, "")
        doc = json.loads((target / "walkthrough.json").read_text())
        entry = doc["captures"]["captures/pwd.txt"]
        self.assertEqual(entry["command"], ["pwd"])
        self.assertTrue(entry["cwd"].endswith("/captures"), entry)
        self.assertEqual(doc["sections"][0]["blocks"][-1]["panes"][1]["file"], "captures/pwd.txt")

        # The document is read after the command ran, so edits made meanwhile stay.
        edit = (
            "import json, pathlib; p = pathlib.Path('walkthrough.json'); "
            "d = json.loads(p.read_text()); d['title'] = 'Edited'; p.write_text(json.dumps(d))"
        )
        status, _, err = run_cli(
            "capture",
            "edit.txt",
            "--dir",
            str(target),
            "--cwd",
            str(target),
            "--",
            "sh",
            "-c",
            f'python3 -c "{edit}"; echo done',
        )
        self.assertEqual(status, 0, err)
        doc = json.loads((target / "walkthrough.json").read_text())
        self.assertEqual(doc["title"], "Edited")
        self.assertIn("captures/edit.txt", doc["captures"])

        # What cannot be recorded or placed fails before the command runs.
        for argv, message in (
            (["--figure", "nope", "--", "echo", "x"], "no figure"),
            (["--", "echo", *map(str, range(70))], "cannot be recorded"),
        ):
            status, _, err = run_cli("capture", "late.txt", "--dir", str(target), *argv)
            self.assertEqual(status, 1, argv)
            self.assertIn(message, err)
            self.assertFalse((target / "captures/late.txt").exists())

        # Options of the captured command are not ours.
        status, out, _ = run_cli("capture", "o.txt", "--dir", str(target), "--", "echo", "--dir")
        self.assertEqual((target / "captures/o.txt").read_text(), "--dir\n")
        not_executable = target / "not-executable"
        not_executable.write_text("echo hi\n")
        for argv, message in (
            (["capture", "../x", "--dir", str(target), "--", "echo"], "bad capture name"),
            (["capture", ".git", "--dir", str(target), "--", "echo"], "bad capture name"),
            (["capture", "e.txt", "--dir", str(target), "--", "true"], "printed nothing"),
            (["capture", "m.txt", "--dir", str(target), "--", "no-such-command-x"], "not found"),
            (["capture", "p.txt", "--dir", str(target), "--", str(not_executable)], "cannot run"),
            (
                ["capture", "c.txt", "--dir", str(target), "--cwd", str(target / "no"), "--", "ls"],
                "no such directory",
            ),
        ):
            status, _, err = run_cli(*argv)
            self.assertEqual(status, 1, argv)
            self.assertIn(message, err)
            self.assertNotIn("Traceback", err)
        self.assertEqual(run_cli("capture", "y.txt")[0], 2)
        self.assertEqual(run_cli("check", "x.json", "--", "echo")[0], 2)

    def test_clean(self):
        # Colors stay; titles, cursor movement and erasing go.
        text = (
            "\x1b[1;31mred\x1b[0m \x1b]0;title\x07/home/u/a /home/u2/b 0x0153abcdef 0x12\x1b[K\r\n"
        )
        red = "\x1b[1;31mred\x1b[0m"
        self.assertEqual(clean(text, "/home/u", False), f"{red} ~/a /home/u2/b 0x0153abcdef 0x12\n")
        self.assertEqual(clean(text, "/home/u", True), f"{red} ~/a /home/u2/b 0x… 0x12\n")
        self.assertEqual(
            clean("cd /home/u; ls /home/u.bak", "/home/u", False), "cd ~; ls /home/u.bak"
        )

    def test_shell_line(self):
        self.assertEqual(shell_line({}), "")
        self.assertEqual(
            shell_line({"command": ["d8", "a b.js"], "cwd": "~"}), "cd ~ && d8 'a b.js'"
        )
        self.assertEqual(shell_line({"command": ["ls"], "cwd": "/"}), "cd / && ls")
        self.assertEqual(shell_line({"command": ["ls"], "cwd": "~/x y"}), "cd ~/'x y' && ls")

    def test_guide_and_schema(self):
        status, out, _ = run_cli("guide")
        self.assertEqual(status, 0)
        self.assertIn("# Writing a walkthrough", out)
        self.assertIn("# Document format", out)
        # The guide repeats the budgets in prose.
        guide = " ".join(out.split())
        for stated in (
            f"a `summary` line {BUDGETS['summary line']} chars",
            f"`note` {BUDGETS['note']} chars",
            f"{BUDGETS['notes per figure']} notes per figure",
            f"{BUDGETS['lines per pane']} lines per pane",
            f"(<={BUDGETS['ranks top to bottom']} ranks)",
        ):
            self.assertIn(stated, guide)
        status, brief, _ = run_cli("guide", "--brief")
        self.assertEqual(status, 0)
        self.assertLess(len(brief), 4000)
        blocks = SOURCE.required["sections"].item.required["blocks"].item
        panes = blocks.variants["figure"].required["panes"].item
        for tag in (*blocks.variants, *panes.variants):
            self.assertIn(f"\n  {tag}: {{", brief)
        self.assertIn("sections: [section] (1..40)", brief)
        self.assertIn("group?: str<=40", brief)
        self.assertIn(f"lines per pane <= {BUDGETS['lines per pane']}", brief)
        # A field that takes any value is not part of the format.
        self.assertNotIn("parts", brief)
        status, out, _ = run_cli("schema")
        self.assertEqual(json.loads(out)["title"], "walkthrough v1")
        status, out, _ = run_cli("schema", "--resolved")
        self.assertIn("segments", out)

    def test_valid_id_and_parse_duration(self):
        self.assertEqual(operations.valid_id("abc123def456"), "abc123def456")
        for bad in ("v8/123", "v8/123/2", "short", "UPPER1234567", "../escape123"):
            with self.assertRaises(SidecarError, msg=bad):
                operations.valid_id(bad)

        self.assertEqual(operations.parse_duration("60"), 60)
        self.assertEqual(operations.parse_duration("10m"), 600)
        self.assertEqual(operations.parse_duration("2h"), 7200)
        self.assertEqual(operations.parse_duration("7d"), 7 * 86400)
        self.assertIsNone(operations.parse_duration("none", allow_none=True))
        self.assertIsNone(operations.parse_duration("unlimited", allow_none=True))
        for bad in ("0", "-5m", "10w", "none", "abc", "9999999999"):
            with self.assertRaises(SidecarError, msg=bad):
                operations.parse_duration(bad)


class PushTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.repo = self.root / "repo"
        self.commits = make_repo(self.repo)
        self.store = Store(self.root / "data")
        self.token = self.store.add_token("agent", "write")
        self.server = make_server(self.store, "127.0.0.1", 0, hsts=False, sweep_interval=0)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.tmp.cleanup()

    def test_open_a_served_page(self):
        path = write(self.root / "doc", document(self.commits["change"], self.repo))
        meta, _ = operations.push(path, self.url, self.token)
        address = f"{self.url}/{meta['slug']}"
        home = self.root / "home"
        pages = home / ".local/share/sidecar/pages"
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            status, link, err = run_cli("open", address)
            self.assertEqual(status, 0, err)
            # A note's anchor names the same page.
            self.assertEqual(run_cli("open", f"{address}#fig-a.1")[1], link)
            self.assertNotEqual(run_cli("open", f"{address}?rev=1")[1], link)
            self.assertEqual(len(list(pages.iterdir())), 2)
            # Only a page address is fetched, and only an existing one stored.
            for bad in (f"{self.url}/api/docs", f"{self.url}/", f"{self.url}/{'x' * 12}"):
                self.assertEqual(run_cli("open", bad)[0], 1, bad)
            self.assertEqual(len(list(pages.iterdir())), 2)

        doc_id = link.strip().removeprefix("sidecar://v8-sidecar/viewer/?doc=")
        self.assertRegex(doc_id, DOC_ID_RE)
        stored = json.loads((pages / f"{doc_id}.json").read_text())
        self.assertEqual(stored, self.store.get(meta["id"])["resolved"])
        # The slug is the page's only protection; nothing on disk repeats it.
        self.assertNotIn(meta["slug"], link)
        self.assertFalse([f for f in pages.iterdir() if meta["slug"] in f.name])

    def test_open_refuses_an_unusable_served_page(self):
        replies = iter(
            [
                {"resolved": {"version": 1, "title": "T", "sections": "none"}},
                {"resolved": "text"},
                ["resolved"],
            ]
        )

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps(next(replies)).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = http.server.HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        home = self.root / "home-unusable"
        with mock.patch.dict(os.environ, {"HOME": str(home)}):
            for _ in range(3):
                status, out, err = run_cli("open", f"http://127.0.0.1:{server.server_port}/abc")
                self.assertEqual((status, out), (1, ""), err)
        self.assertFalse(home.exists())

    def test_push_pull_round_trip(self):
        (self.root / "doc/captures").mkdir(parents=True)
        (self.root / "doc/captures/out.txt").write_text("one\ntwo\n")
        capture = {"kind": "capture", "file": "captures/out.txt", "ranges": [[1, 2]]}
        doc = document(self.commits["change"], self.repo)
        doc["sections"][0]["blocks"].append({"type": "figure", "id": "g", "panes": [capture]})
        doc["captures"] = {"captures/out.txt": {"command": ["d8", "test.js"]}}
        path = write(self.root / "doc", doc)

        meta, warnings = operations.push(path, self.url, self.token, ttl=600)
        self.assertEqual(warnings, [])
        doc_id = meta["id"]
        self.assertRegex(doc_id, r"^[a-z0-9]{12}$")
        self.assertEqual((meta["rev"], meta["owner"]), (1, "agent"))
        self.assertIsNotNone(meta["expires_at"])

        # Push revision 2 to the same document id.
        meta2, _ = operations.push(path, self.url, self.token, doc_id=doc_id)
        self.assertEqual((meta2["id"], meta2["slug"], meta2["rev"]), (doc_id, meta["slug"], 2))
        self.assertEqual(meta2["expires_at"], meta["expires_at"])

        stored = self.store.get(doc_id)
        self.assertNotIn("root", stored["source"]["anchor"])
        self.assertNotIn(str(self.repo), json.dumps(stored))

        pulled = self.root / "pulled"
        operations.pull(self.url, self.token, doc_id, pulled)
        self.assertEqual((pulled / "captures/out.txt").read_text(), "one\ntwo\n")
        again = json.loads((pulled / "walkthrough.json").read_text())
        self.assertEqual(again, {**doc, "anchor": stored["source"]["anchor"]})
        with self.assertRaisesRegex(SidecarError, "exists"):
            operations.pull(self.url, self.token, doc_id, pulled)
        operations.pull(self.url, self.token, doc_id, pulled, force=True)
        # The pulled copy builds to the same page as the original.
        first, second = self.root / "1.html", self.root / "2.html"
        operations.build(path, first)
        operations.build(pulled / "walkthrough.json", second, str(self.repo))
        self.assertEqual(first.read_text(), second.read_text())

        self.assertEqual(
            [d["id"] for d in operations.list_documents(self.url, self.token)], [doc_id]
        )
        operations.unpublish(self.url, self.token, doc_id)
        self.assertEqual(operations.list_documents(self.url, self.token), [])

    def test_push_local_non_gerrit_and_auto_local_token_and_gc(self):
        # Local file walkthrough with no git commit and no Gerrit.
        work = self.root / "local-doc"
        work.mkdir()
        (work / "demo.js").write_text("const x = 1;\n")
        local_doc = {
            "version": 1,
            "title": "Throwaway local",
            "summary": {"what": "Quick note.", "why": "Why.", "how": "How."},
            "sections": [
                {
                    "id": "s",
                    "kicker": "1",
                    "title": "Code",
                    "blocks": [
                        {
                            "type": "figure",
                            "id": "f",
                            "panes": [{"kind": "source", "path": "demo.js", "ranges": [[1, 1]]}],
                        }
                    ],
                }
            ],
        }
        path = write(work, local_doc)

        # CLI auto-discovers local.token for loopback when SIDECAR_TOKEN is unset.
        self.store.ensure_local_token()
        env = {
            "SIDECAR_DATA": str(self.root / "data"),
            "SIDECAR_SERVER": self.url,
            "XDG_CONFIG_HOME": str(self.root / "no-config"),
        }
        with mock.patch.dict(os.environ, env, clear=False):
            os.environ.pop("SIDECAR_TOKEN", None)
            os.environ.pop("SIDECAR_CONFIG", None)
            status, out, err = run_cli("push", str(path), "--ttl", "10m")
            self.assertEqual(status, 0, err)
            self.assertIn("rev 1", out)
            self.assertIn("expires ", out)
            status, listed, err = run_cli("list")
            self.assertEqual(status, 0, err)
            self.assertIn("Throwaway local", listed)

            # Local token is never used for a remote (non-loopback) server.
            status, _, err = run_cli("list", "--server", "https://remote.example")
            self.assertEqual(status, 1)
            self.assertIn("no token", err)

        # Force-expire and sweep via `sidecar gc`.
        for entry in self.store.list():
            idx = self.root / "data/docs" / entry["id"] / "index.json"
            data = json.loads(idx.read_text())
            data["expires_at"] = "2020-01-01T00:00:00+00:00"
            idx.write_text(json.dumps(data))
        # Clients find the local token only where $SIDECAR_DATA points.
        for command in ("serve", "gc", "token"):
            with (
                self.assertRaises(SystemExit, msg=command),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                cli.build_parser().parse_args([command, "--local", "--data", "x"])
        status, out, err = run_cli("gc", "--data", str(self.root / "data"))
        self.assertEqual(status, 0, err)
        self.assertIn("swept 1 expired document(s)", err)
        self.assertEqual(self.store.list(), [])

    def test_errors_reach_the_user(self):
        path = write(self.root / "doc", document(self.commits["change"], self.repo))
        with self.assertRaisesRegex(ClientError, "401 a token is required"):
            operations.push(path, self.url, "sidecar_wrong")
        with self.assertRaisesRegex(ClientError, "404 not found"):
            operations.pull(self.url, self.token, "zzzzzzzzzzzz", self.root / "x")
        # A rejected push arrives as problems, like a failed local check.
        with self.assertRaisesRegex(CheckFailed, "422 invalid document") as caught:
            client.post(self.url, self.token, {"source": {}, "resolved": {}})
        self.assertIn("resolved.version", {p.path for p in caught.exception.problems})

    def test_token_stays_on_the_machine_or_on_https(self):
        with self.assertRaisesRegex(ClientError, "over plain http"):
            operations.list_documents("http://example.org", self.token)
        with self.assertRaisesRegex(ClientError, "bad server URL"):
            operations.list_documents("ftp://example.org", self.token)

    def test_pull_accepts_local_and_committed_paths(self):
        # Hidden files are refused only where a pane reads the working tree.
        committed = document(self.commits["change"])
        committed["sections"][0]["blocks"][0]["panes"][0]["path"] = ".github/ci.yml"
        pinned = local_document(".env")
        pinned["sections"][0]["blocks"][0]["panes"][0]["rev"] = self.commits["change"]
        for i, source in enumerate((local_document("src/demo.js"), committed, pinned)):
            stored = {"meta": {"rev": 1}, "source": source, "captures": {}}
            operations.write_pulled(stored, self.root / f"pulled{i}")
            self.assertTrue((self.root / f"pulled{i}/walkthrough.json").is_file())

    def test_pull_accepts_a_document_stored_with_a_lede(self):
        # It can still be fetched, and says what to change before a push.
        old = local_document("src/demo.js")
        old["lede"] = old.pop("summary")["what"]
        stored = {"meta": {"rev": 1}, "source": old, "captures": {}}
        operations.write_pulled(stored, self.root / "old")
        status, out, _ = run_cli("check", str(self.root / "old/walkthrough.json"))
        self.assertEqual(status, 1)
        self.assertIn("lede: unknown field", out)
        self.assertIn("replaced by summary", out)

    def test_pull_refuses_files_the_document_does_not_reference(self):
        source = document(self.commits["change"])
        pane = {"kind": "capture", "file": "captures/out.txt", "ranges": [[1, 1]]}
        source["sections"][0]["blocks"].append({"type": "figure", "id": "g", "panes": [pane]})
        source["captures"] = {"captures/out.txt": {}}
        good = {"meta": {"rev": 1}, "source": source, "captures": {"captures/out.txt": "x\n"}}
        hostile = [
            {**good, "captures": {**good["captures"], ".git/config": "[core]\n"}},
            {**good, "captures": {**good["captures"], "captures/.git/config": "x"}},
            {**good, "captures": {}},
            {**good, "captures": {"captures/out.txt": 1}},
            {**good, "source": {"title": "not a document"}},
            *(
                {"meta": {"rev": 1}, "source": local_document(path), "captures": {}}
                for path in (".env", ".git/config", "config/.secrets/key")
            ),
            {key: value for key, value in good.items() if key != "captures"},
            [good],
        ]
        replies = iter(hostile)

        class Hostile(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps(next(replies)).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Hostile)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            for i, reply in enumerate(hostile):
                target = self.root / f"victim{i}"
                with self.assertRaises(ClientError, msg=reply):
                    operations.pull(
                        f"http://127.0.0.1:{server.server_port}", "t", "abc123def456", target
                    )
                self.assertFalse(target.exists(), reply)
        finally:
            server.shutdown()
            server.server_close()

    def test_plain_http_bypasses_proxies(self):
        seen = []

        class Proxy(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.headers.get("Authorization"))
                self.send_response(502)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        proxy = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Proxy)
        threading.Thread(target=proxy.serve_forever, daemon=True).start()
        environment = {"http_proxy": f"http://127.0.0.1:{proxy.server_port}", "no_proxy": ""}
        try:
            with mock.patch.dict(os.environ, environment):
                url = f"http://localhost:{self.server.server_port}"
                self.assertEqual(operations.list_documents(url, self.token), [])
        finally:
            proxy.shutdown()
            proxy.server_close()
        self.assertEqual(seen, [])

    def test_redirects_are_not_followed(self):
        seen = []

        class Redirect(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                seen.append(self.headers.get("Authorization"))
                self.send_response(302)
                self.send_header("Location", self.path + "/elsewhere")
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Redirect)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            with self.assertRaisesRegex(ClientError, "302"):
                operations.list_documents(f"http://127.0.0.1:{server.server_port}", self.token)
        finally:
            server.shutdown()
            server.server_close()
        self.assertEqual(len(seen), 1)

    def test_push_and_list_prefer_server_returned_url(self):
        # Simulates a loopback reverse proxy forwarding to a hosted server
        # with --hostname set: the client dials 127.0.0.1, but the server
        # supplies the canonical https:// viewer URL.
        doc_id, slug = "abc123def456", "abcdefghijkl"
        canonical = f"https://sidecar.example.org/{slug}"

        class Proxied(http.server.BaseHTTPRequestHandler):
            def _reply(self, status, data):
                body = json.dumps(data).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def do_POST(self):
                self.rfile.read(int(self.headers.get("Content-Length", "0")))
                self._reply(
                    201,
                    {"id": doc_id, "slug": slug, "path": f"/{slug}", "url": canonical, "rev": 1},
                )

            def do_PUT(self):
                self.rfile.read(int(self.headers.get("Content-Length", "0")))
                self._reply(
                    201,
                    {"id": doc_id, "slug": slug, "path": f"/{slug}", "url": canonical, "rev": 2},
                )

            def do_GET(self):
                self._reply(
                    200,
                    {
                        "docs": [
                            {
                                "id": doc_id,
                                "slug": slug,
                                "url": canonical,
                                "rev": 2,
                                "title": "Proxied walkthrough",
                            }
                        ]
                    },
                )

            def log_message(self, *args):
                pass

        proxy = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Proxied)
        threading.Thread(target=proxy.serve_forever, daemon=True).start()
        proxy_url = f"http://127.0.0.1:{proxy.server_port}"
        path = write(self.root / "proxied", document(self.commits["change"], self.repo))
        env = {"SIDECAR_SERVER": proxy_url, "SIDECAR_TOKEN": "placeholder"}
        try:
            with mock.patch.dict(os.environ, env, clear=False):
                status, out, err = run_cli("push", str(path))
                self.assertEqual(status, 0, err)
                self.assertTrue(out.startswith(f"{canonical} (id {doc_id}, rev 1)"), out)
                self.assertNotIn("127.0.0.1", out)

                status, out, err = run_cli("push", str(path), "--id", doc_id)
                self.assertEqual(status, 0, err)
                self.assertTrue(out.startswith(f"{canonical} (id {doc_id}, rev 2)"), out)

                status, out, err = run_cli("list")
                self.assertEqual(status, 0, err)
                self.assertIn(f"{doc_id}\t{canonical}\trev 2\tProxied walkthrough", out)
                self.assertNotIn("127.0.0.1", out)
        finally:
            proxy.shutdown()
            proxy.server_close()

    def test_malformed_server_url_is_rejected(self):
        bad_urls = [
            123,
            None,
            "",
            "javascript:alert(1)",
            "https://sidecar.example.org/abc\x1b[31m",
            "https://sidecar.example.org/abc def",
            "https://sidecar.example.org:99999/abc",
            "/relative/path",
        ]
        replies = iter(bad_urls)

        class BadUrl(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                body = json.dumps(
                    {
                        "docs": [
                            {
                                "id": "abc123def456",
                                "slug": "abcdefghijkl",
                                "rev": 1,
                                "title": "t",
                                "url": next(replies),
                            }
                        ]
                    }
                ).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), BadUrl)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            for bad in bad_urls:
                with self.assertRaises(ClientError, msg=repr(bad)):
                    operations.list_documents(f"http://127.0.0.1:{server.server_port}", "t")
        finally:
            server.shutdown()
            server.server_close()

    def test_admin_cli_operates_directly_on_data_dir(self):
        # Create a doc (with a capture) owned by "agent" through the HTTP API first.
        (self.root / "doc/captures").mkdir(parents=True)
        (self.root / "doc/captures/out.txt").write_text("one\n")
        doc = document(self.commits["change"], self.repo)
        doc["sections"][0]["blocks"].append(
            {
                "type": "figure",
                "id": "g",
                "panes": [{"kind": "capture", "file": "captures/out.txt", "ranges": [[1, 1]]}],
            }
        )
        doc["captures"] = {"captures/out.txt": {"command": ["echo", "one"]}}
        path = write(self.root / "doc", doc)
        created, _ = operations.push(path, self.url, self.token)
        doc_id, slug = created["id"], created["slug"]

        # Admin commands work with no SIDECAR_SERVER and no SIDECAR_TOKEN.
        data_dir = str(self.root / "data")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("SIDECAR_SERVER", None)
            os.environ.pop("SIDECAR_TOKEN", None)
            os.environ.pop("SIDECAR_DATA", None)

            # --data works both before and after the action.
            status, out1, err = run_cli("admin", "--data", data_dir, "list")
            self.assertEqual(status, 0, err)
            status, out2, err = run_cli("admin", "list", "--data", data_dir)
            self.assertEqual(status, 0, err)
            self.assertEqual(out1, out2)
            self.assertRegex(
                out1, rf"{doc_id}\t/{slug}\tagent\trev 1\t\d{{4}}-\d\d-\d\d \d\d:\d\d\t-\t"
            )

            # Pull by page slug works and extracts source + captures.
            pulled_dir = self.root / "admin-pulled"
            status, out, err = run_cli("admin", "pull", slug, str(pulled_dir), "--data", data_dir)
            self.assertEqual(status, 0, err)
            self.assertIn("(rev 1)", out)
            self.assertTrue((pulled_dir / "walkthrough.json").is_file())
            self.assertTrue((pulled_dir / "captures/out.txt").is_file())

            # Updating an agent-owned doc by slug preserves original owner by default.
            status, out, err = run_cli(
                "admin",
                "push",
                str(pulled_dir / "walkthrough.json"),
                "--repo",
                str(self.repo),
                "--id",
                slug,
                "--data",
                data_dir,
            )
            self.assertEqual(status, 0, err)
            self.assertIn(f"/{slug} (id {doc_id}, rev 2, owner agent)", out)

            # Creating a new doc via SIDECAR_DATA defaults owner to 'admin' and supports --ttl.
            with mock.patch.dict(os.environ, {"SIDECAR_DATA": data_dir}, clear=False):
                status, out, err = run_cli(
                    "admin",
                    "push",
                    str(pulled_dir / "walkthrough.json"),
                    "--repo",
                    str(self.repo),
                    "--ttl",
                    "10m",
                )
                self.assertEqual(status, 0, err)
                self.assertIn("rev 1, owner admin, expires ", out)

            # Explicit --owner validation and combining --data + --local errors.
            status, _, err = run_cli(
                "admin", "push", str(path), "--owner", "BAD OWNER!", "--data", data_dir
            )
            self.assertEqual(status, 1)
            self.assertIn("owner names", err)

            status, _, err = run_cli("admin", "--data", data_dir, "list", "--local")
            self.assertEqual(status, 1)
            self.assertIn("cannot combine", err)

            # Unpublish by slug removes the agent-owned doc and retires its slug.
            status, out, err = run_cli("admin", "unpublish", slug, "--data", data_dir)
            self.assertEqual(status, 0, err)
            self.assertEqual(out.strip(), f"removed {doc_id}")
            self.assertIsNone(self.store.index(doc_id))
            self.assertIsNone(self.store.by_slug(slug))

            # Missing document reports a clear error.
            status, _, err = run_cli("admin", "unpublish", slug, "--data", data_dir)
            self.assertEqual(status, 1)
            self.assertIn("no document", err)

    def test_client_config_profiles_and_precedence(self):
        path = write(self.root / "doc", document(self.commits["change"], self.repo))
        local_token, _ = self.store.ensure_local_token()

        xdg = self.root / "xdg"
        cfg_file = xdg / "sidecar" / "sidecar.toml"
        cfg_file.parent.mkdir(parents=True)
        cfg_file.write_text(
            f"""
default = "prod"

[servers.prod]
url = "{self.url}"
token = "{self.token}"

[servers.local]
url = "{self.url}"

[servers.remote]
url = "https://remote.example:443/"
token = "sidecar_remote"
""",
            encoding="utf-8",
        )

        env = {
            "XDG_CONFIG_HOME": str(xdg),
            "SIDECAR_DATA": str(self.root / "data"),
        }
        with mock.patch.dict(os.environ, env, clear=False):
            for key in ("SIDECAR_SERVER", "SIDECAR_TOKEN", "SIDECAR_CONFIG"):
                os.environ.pop(key, None)

            # Default profile drives CLI commands with no env vars or --server.
            status, out, err = run_cli("push", str(path))
            self.assertEqual(status, 0, err)
            self.assertIn("rev 1", out)
            status, listed, err = run_cli("list")
            self.assertEqual(status, 0, err)
            self.assertIn("Change things", listed)

            # A loopback profile without `token` falls back to local.token
            # (and sees only documents owned by that token).
            self.assertEqual(operations.connection("local"), (self.url, local_token))
            status, listed_local, err = run_cli("list", "--server", "local")
            self.assertEqual(status, 0, err)
            self.assertEqual(listed_local, "")
            status, _, err = run_cli("push", str(path), "--server", "local")
            self.assertEqual(status, 0, err)
            status, listed_local, err = run_cli("list", "--server", "local")
            self.assertEqual(status, 0, err)
            self.assertIn("Change things", listed_local)

            # $SIDECAR_SERVER accepts a profile name; --server and $SIDECAR_TOKEN override.
            with mock.patch.dict(os.environ, {"SIDECAR_SERVER": "remote"}):
                self.assertEqual(
                    operations.connection(), ("https://remote.example:443/", "sidecar_remote")
                )
                self.assertEqual(operations.connection("prod"), (self.url, self.token))
            with mock.patch.dict(os.environ, {"SIDECAR_TOKEN": "sidecar_override"}):
                self.assertEqual(operations.connection(), (self.url, "sidecar_override"))

            # Raw URL matches a configured profile (normalized) without leaking to other URLs.
            self.assertEqual(
                operations.connection("HTTPS://REMOTE.EXAMPLE"),
                ("HTTPS://REMOTE.EXAMPLE", "sidecar_remote"),
            )
            with self.assertRaisesRegex(SidecarError, "no token"):
                operations.connection("https://other.example")

            # Unknown profile fails with configured names in the hint.
            with self.assertRaisesRegex(SidecarError, "unknown server profile 'typo'") as caught:
                operations.connection("typo")
            self.assertIn("local, prod, remote", str(caught.exception))

            # Explicit URL + $SIDECAR_TOKEN works even if sidecar.toml is broken.
            bad_cfg = self.root / "broken.toml"
            bad_cfg.write_text("not = [valid\n", encoding="utf-8")
            with mock.patch.dict(
                os.environ,
                {"SIDECAR_CONFIG": str(bad_cfg), "SIDECAR_TOKEN": "sidecar_direct"},
            ):
                self.assertEqual(
                    operations.connection("https://direct.example"),
                    ("https://direct.example", "sidecar_direct"),
                )

        # Remote default never leaks its token to an explicit loopback URL.
        remote_default = self.root / "remote-default.toml"
        remote_default.write_text(
            """
default = "remote"

[servers.remote]
url = "https://remote.example"
token = "sidecar_remote"
""",
            encoding="utf-8",
        )
        with mock.patch.dict(
            os.environ,
            {
                "SIDECAR_CONFIG": str(remote_default),
                "SIDECAR_DATA": str(self.root / "data"),
            },
            clear=False,
        ):
            for key in ("SIDECAR_SERVER", "SIDECAR_TOKEN"):
                os.environ.pop(key, None)
            self.assertEqual(operations.connection(self.url), (self.url, local_token))

        # Ambiguous URL across two profiles with different tokens requires picking a profile;
        # omitting `default` lists configured profiles.
        multi = self.root / "multi.toml"
        multi.write_text(
            """
[servers.prod-ro]
url = "https://sidecar.example.org"
token = "sidecar_ro"

[servers.prod-rw]
url = "https://sidecar.example.org/"
token = "sidecar_rw"
""",
            encoding="utf-8",
        )
        with mock.patch.dict(os.environ, {"SIDECAR_CONFIG": str(multi)}, clear=False):
            for key in ("SIDECAR_SERVER", "SIDECAR_TOKEN"):
                os.environ.pop(key, None)
            self.assertEqual(
                operations.connection("prod-ro"), ("https://sidecar.example.org", "sidecar_ro")
            )
            self.assertEqual(
                operations.connection("prod-rw"), ("https://sidecar.example.org/", "sidecar_rw")
            )
            with self.assertRaisesRegex(SidecarError, "multiple profiles match") as caught:
                operations.connection("https://sidecar.example.org")
            self.assertIn("prod-ro, prod-rw", str(caught.exception))
            with self.assertRaisesRegex(SidecarError, "no server") as caught:
                operations.connection()
            self.assertIn("prod-ro, prod-rw", str(caught.exception))

    def test_profile_command_writes_the_config(self):
        cfg_file = self.root / "cfg/sidecar/sidecar.toml"

        def profile(*args, token=None):
            with (
                mock.patch.dict(os.environ, {"SIDECAR_CONFIG": str(cfg_file)}, clear=False),
                mock.patch("sys.stdin", io.StringIO(f"{token}\n" if token else "")),
            ):
                status, out, err = run_cli("profile", *args)
            return status, out + err

        # A token is read from standard input only; an empty one is refused.
        self.assertEqual(profile("prod", self.url, "--token-stdin")[0], 1)
        self.assertFalse(cfg_file.exists())
        status, out = profile("prod", self.url, "--token-stdin", token=self.token)
        self.assertEqual(status, 0, out)
        self.assertNotIn(self.token, out)
        self.assertEqual(cfg_file.stat().st_mode & 0o777, 0o600)
        self.assertEqual(list(cfg_file.parent.iterdir()), [cfg_file])

        # The first profile is the default; later ones only when asked. A
        # profile changed without a token keeps the one it has.
        self.assertEqual(profile("local", "http://127.0.0.1:8080")[0], 0)
        self.assertEqual(profile("prod", f"{self.url}/")[0], 0)
        saved = config.load_client_config(cfg_file)
        self.assertEqual(saved.default, "prod")
        self.assertEqual(saved.servers["prod"], config.ServerProfile(f"{self.url}/", self.token))
        self.assertEqual(saved.servers["local"], config.ServerProfile("http://127.0.0.1:8080"))
        self.assertEqual(profile("local", "http://127.0.0.1:8080", "--default")[0], 0)
        self.assertEqual(config.load_client_config(cfg_file).default, "local")

        # The saved profile is what the server commands use.
        with mock.patch.dict(os.environ, {"SIDECAR_CONFIG": str(cfg_file)}, clear=False):
            for key in ("SIDECAR_SERVER", "SIDECAR_TOKEN"):
                os.environ.pop(key, None)
            self.assertEqual(operations.connection("prod"), (f"{self.url}/", self.token))

        # What cannot be read back is not saved, and the file stays as it was.
        before = cfg_file.read_text()
        for name, url, token in (
            ("bad name", self.url, None),
            ("x]\n[servers.y", self.url, None),
            ("ok", "ftp://example.org", None),
            ("ok", self.url, "two words"),
            ("ok", self.url, 'quo"te\\'),
        ):
            flags = ["--token-stdin"] if token else []
            status, out = profile(name, url, *flags, token=token)
            if token == 'quo"te\\':
                # Quoting holds: an odd token is saved as it is.
                self.assertEqual(status, 0, out)
                self.assertEqual(config.load_client_config(cfg_file).servers["ok"].token, token)
                continue
            self.assertEqual(status, 1, (name, url, token))
            self.assertEqual(cfg_file.read_text(), before)
            self.assertEqual(list(cfg_file.parent.iterdir()), [cfg_file])

    def test_client_config_validation(self):
        # Missing default config returns an empty config; explicit missing path fails.
        with mock.patch.dict(
            os.environ, {"XDG_CONFIG_HOME": str(self.root / "absent-xdg")}, clear=False
        ):
            os.environ.pop("SIDECAR_CONFIG", None)
            self.assertEqual(config.load_client_config(), config.ClientConfig())
        with (
            mock.patch.dict(
                os.environ, {"SIDECAR_CONFIG": str(self.root / "missing.toml")}, clear=False
            ),
            self.assertRaisesRegex(SidecarError, "no such file"),
        ):
            config.load_client_config()

        bad_cases = [
            ("not = [toml\n", "Invalid|Expected"),
            ('server = "https://a.example"\n', "unknown key"),
            ('servers = "nope"\n', "must be a table"),
            ('[servers."bad name"]\nurl = "https://a.example"\n', "bad server profile name"),
            ('[servers]\nprod = "https://a.example"\n', "must be a table"),
            ('[servers.prod]\nurl = "https://a.example"\nextra = 1\n', "unknown key"),
            ('[servers.prod]\ntoken = "sidecar_x"\n', "missing 'url'"),
            ('[servers.prod]\nurl = ""\n', "non-empty string"),
            ('[servers.prod]\nurl = "ftp://a.example"\n', "bad url"),
            ('[servers.prod]\nurl = "https://a.example:notaport"\n', "bad url"),
            (
                '[servers.prod]\nurl = "https://a.example"\ntoken = "has space"\n',
                "without whitespace",
            ),
            ('[servers.prod]\nurl = "https://a.example"\ntoken = ""\n', "without whitespace"),
            ('[servers.prod]\nurl = "https://a.example"\ntoken = 123\n', "without whitespace"),
            ('default = "missing"\n[servers.prod]\nurl = "https://a.example"\n', "not defined"),
        ]
        for i, (text, pattern) in enumerate(bad_cases):
            cfg = self.root / f"bad-{i}.toml"
            cfg.write_text(text, encoding="utf-8")
            with self.assertRaisesRegex(SidecarError, pattern, msg=text):
                config.load_client_config(cfg)

    def test_http_helper_transport(self):
        log_file = self.root / "helper-log.jsonl"
        helper = self.root / "helper.py"
        helper.write_text(
            f"""import json, sys
req = json.load(sys.stdin)
with open({str(log_file)!r}, "a", encoding="utf-8") as f:
    f.write(json.dumps({{"argv": sys.argv, "req": req}}) + "\\n")
url = req["url"]
if url.startswith("http://127.0.0.1:"):
    print(json.dumps({{"fallback": True}}))
elif url.endswith("/bad-details"):
    body = json.dumps({{"error": "bad", "details": [{{"severity": "error", "path": "x", "message": "m"}}]}})
    print(json.dumps({{"status": 422, "reason": "Unprocessable", "body": body}}))
elif url.endswith("/fail-exit"):
    sys.stderr.write("proxy auth failed\\n")
    sys.exit(2)
elif url.endswith("/bad-json"):
    print("not json")
else:
    print(json.dumps({{"status": 200, "reason": "OK", "body": json.dumps({{"docs": []}})}}))
""",
            encoding="utf-8",
        )
        cmd = f"{sys.executable} {helper}"
        with mock.patch.dict(os.environ, {"SIDECAR_HTTP_HELPER": cmd}):
            # Intercepted HTTPS request: token arrives on stdin, never argv.
            self.assertEqual(client.list_docs("https://proxy.example.org", "secret_tok"), [])
            # Fallback lets loopback requests use the built-in client.
            self.assertEqual(client.list_docs(self.url, self.token), [])
            # Plain non-loopback http is refused before invoking the helper.
            with self.assertRaisesRegex(ClientError, "over plain http"):
                client.list_docs("http://proxy.example.org", "secret_tok")
            # Helper HTTP 4xx with details maps to CheckFailed like urllib.
            with self.assertRaises(CheckFailed) as caught:
                client.get("https://proxy.example.org", "secret_tok", "bad-details")
            self.assertEqual(caught.exception.problems[0].path, "x")
            # Non-zero exit and malformed stdout become ClientError.
            with self.assertRaisesRegex(ClientError, "proxy auth failed"):
                client.get("https://proxy.example.org", "secret_tok", "fail-exit")
            with self.assertRaisesRegex(ClientError, "invalid reply from http helper"):
                client.get("https://proxy.example.org", "secret_tok", "bad-json")

        records = [json.loads(line) for line in log_file.read_text().splitlines()]
        first = records[0]
        self.assertNotIn("secret_tok", " ".join(first["argv"]))
        self.assertEqual(first["req"]["headers"]["Authorization"], "Bearer secret_tok")
        self.assertFalse(any("http://proxy.example.org" in r["req"]["url"] for r in records))

    def test_vendor_js_override(self):
        custom = self.root / "custom-dagre.js"
        custom.write_text("/* custom vendor */", encoding="utf-8")
        with mock.patch.dict(os.environ, {"SIDECAR_VENDOR_JS": str(custom)}):
            self.assertEqual(page.vendor_js(), "/* custom vendor */")
            self.assertTrue(page.ui_js().startswith("/* custom vendor */\n"))


if __name__ == "__main__":
    unittest.main()
