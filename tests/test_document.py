# SPDX-License-Identifier: MIT

"""Tests of the schema, the checks and resolving against a git repository."""

import contextlib
import copy
import json
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from helpers import document, make_repo

from sidecar.document import ansi, compose, landmarks, schema, text
from sidecar.document import resolve as resolver
from sidecar.document.check import check_shape, check_source, errors
from sidecar.document.resolve import diagnose
from sidecar.document.schema import BUDGETS, RESOLVED, SOURCE, json_schema, validate
from sidecar.errors import ResolveError, SidecarError
from sidecar.operations import check_repo


def resolve(doc, base, repo=None):
    """Resolve a document that is expected to resolve; raise its first error."""
    resolved, problems = diagnose(doc, base, repo)
    for problem in errors(problems):
        raise ResolveError(problem.message, problem.hint, problem.path)
    return resolved


def problems_at(problems, severity="error"):
    return {p.path: p for p in problems if p.severity == severity}


class SchemaTest(unittest.TestCase):
    def test_example_is_valid(self):
        path = Path(__file__).parent.parent / "examples/v8-8871610/walkthrough.json"
        doc = json.loads(path.read_text())
        self.assertEqual(check_source(doc, path.parent), [])

    def test_unknown_fields_are_errors_with_suggestions(self):
        doc = document("abc")
        doc["titel"] = "x"
        doc["sections"][0]["blocks"][0]["panes"][0]["rangez"] = []
        found = problems_at(check_source(doc, Path()))
        self.assertEqual(found["titel"].message, "unknown field")
        self.assertEqual(found["titel"].hint, "did you mean 'title'?")
        pane = "sections[0].blocks[0].panes[0]"
        self.assertEqual(found[f"{pane}.rangez"].hint, "did you mean 'ranges'?")

    def test_variant_typos_are_errors_with_suggestions(self):
        doc = document("abc")
        doc["sections"][0]["blocks"].append({"type": "figur", "id": "x", "panes": []})
        doc["sections"][0]["blocks"][0]["panes"][0]["kind"] = "sorce"
        found = problems_at(check_source(doc, Path()))
        self.assertEqual(found["sections[0].blocks[1].type"].hint, "did you mean 'figure'?")
        pane = "sections[0].blocks[0].panes[0].kind"
        self.assertEqual(found[pane].hint, "did you mean 'source'?")

    def test_types_and_limits(self):
        doc = document("abc")
        doc["anchor"]["gerrit"]["number"] = "123"
        doc["title"] = "x" * 201
        figure = doc["sections"][0]["blocks"][0]
        figure["panes"] *= 5
        figure["notes"][0]["status"] = "proven"
        figure["notes"][0]["anchors"][0]["from"] = 0
        found = problems_at(check_source(doc, Path()))
        self.assertEqual(found["anchor.gerrit.number"].message, "expected a positive integer")
        self.assertEqual(found["title"].message, "longer than 200 characters")
        self.assertIn("expected 1 to 8 items", found["sections[0].blocks[0].panes"].message)
        self.assertIn("'verified'", found["sections[0].blocks[0].notes[0].status"].message)
        self.assertIn(
            "line number or text", found["sections[0].blocks[0].notes[0].anchors[0].from"].message
        )

    def test_missing_fields_and_version(self):
        doc = document("abc")
        del doc["summary"]
        del doc["version"]
        found = problems_at(check_source(doc, Path()))
        self.assertEqual(found["summary"].message, "missing")
        self.assertEqual(found["version"].message, "missing")
        for bad_version in (2, 0, True, "1"):
            bad = document("abc")
            bad["version"] = bad_version
            found = problems_at(check_source(bad, Path()))
            self.assertEqual(found["version"].message, "expected 1", bad_version)

    def test_anchor_layer_rules(self):
        doc = document("abc")
        del doc["anchor"]["commit"]
        doc["anchor"]["base"] = "def"
        found = problems_at(check_source(doc, Path()))
        self.assertIn("base requires anchor.commit", found["anchor.base"].message)
        self.assertIn("gerrit requires anchor.commit", found["anchor.gerrit"].message)

        bad_num = document("abc")
        bad_num["anchor"]["gerrit"]["number"] = 0
        bad_num["anchor"]["gerrit"]["patchset"] = 0
        found = problems_at(check_source(bad_num, Path()))
        self.assertEqual(found["anchor.gerrit.number"].message, "expected a positive integer")
        self.assertEqual(found["anchor.gerrit.patchset"].message, "expected a positive integer")

    def test_source_path_traversal_is_rejected(self):
        for bad_path in ("../a.cc", "/etc/passwd", "a/../../b", "a\\b", "./a.cc"):
            doc = document("abc")
            doc["sections"][0]["blocks"][0]["panes"][0]["path"] = bad_path
            found = problems_at(check_source(doc, Path()))
            self.assertIn("sections[0].blocks[0].panes[0].path", found, bad_path)

    def test_git_option_injection_and_gerrit_host_validation(self):
        for bad_rev in ("--output=/tmp/pwn", "-n", "a..b", "a:b", "a b", "HEAD\n"):
            doc = document(bad_rev)
            found = problems_at(check_source(doc, Path()))
            self.assertIn("anchor.commit", found, bad_rev)

            doc = document("abc")
            doc["anchor"]["base"] = bad_rev
            found = problems_at(check_source(doc, Path()))
            self.assertIn("anchor.base", found, bad_rev)

            doc = document("abc")
            doc["sections"][0]["blocks"][0]["panes"][0]["rev"] = bad_rev
            found = problems_at(check_source(doc, Path()))
            self.assertIn("sections[0].blocks[0].panes[0].rev", found, bad_rev)

        doc = document("abc")
        doc["anchor"]["gerrit"]["host"] = "good@evil.example"
        doc["anchor"]["gerrit"]["project"] = "v8/../evil"
        found = problems_at(check_source(doc, Path()))
        self.assertIn("anchor.gerrit.host", found)
        self.assertIn("anchor.gerrit.project", found)

    def test_multiline_landmark_is_rejected(self):
        doc = document("abc")
        doc["sections"][0]["blocks"][0]["panes"][0]["ranges"][0][0] = "int a() {\n  return 10;"
        found = problems_at(check_source(doc, Path()))
        p = found["sections[0].blocks[0].panes[0].ranges[0][0]"]
        self.assertIn("multiple lines", p.message)
        self.assertIn("single line", p.hint)

    def test_landmark_lists(self):
        def problems_for(landmark):
            doc = document("abc")
            doc["sections"][0]["blocks"][0]["panes"][0]["ranges"][0][0] = landmark
            return problems_at(check_source(doc, Path()))

        where = "sections[0].blocks[0].panes[0].ranges[0][0]"
        self.assertNotIn(where, problems_for(["int b()", "^}"]))
        self.assertIn("a single text needs no list", problems_for(["int b()"])[where].hint)
        self.assertIn(where, problems_for(["x"] * 9))
        self.assertIn(f"{where}[1]", problems_for(["int b()", 3]))
        self.assertIn("multiple lines", problems_for(["a", "b\nc"])[f"{where}[1]"].message)

    def test_single_landmark_range(self):
        doc = document("abc")
        doc["sections"][0]["blocks"][0]["panes"][0]["ranges"] = [["int b()"]]
        self.assertEqual(errors(check_source(doc, Path())), [])
        doc["sections"][0]["blocks"][0]["panes"][0]["ranges"] = [[]]
        found = problems_at(check_source(doc, Path()))
        self.assertIn("sections[0].blocks[0].panes[0].ranges[0]", found)

    def test_asides_do_not_nest(self):
        inner = {"type": "aside", "title": "inner", "blocks": []}
        doc = document("abc", blocks=[{"type": "aside", "title": "outer", "blocks": [inner]}])
        found = problems_at(check_source(doc, Path()))
        self.assertIn("sections[0].blocks[0].blocks[0].type", found)

    def test_links_must_be_https(self):
        problems = []
        resolved = {"kind": "source", "link": "javascript:alert(1)"}
        validate(
            RESOLVED,
            {"version": 1, "title": "t", "anchor": {"link": resolved["link"]}},
            "",
            problems,
        )
        self.assertIn("anchor.link", problems_at(problems))

    def test_json_schema_export(self):
        exported = json_schema(SOURCE)
        self.assertEqual(exported["type"], "object")
        self.assertFalse(exported["additionalProperties"])
        self.assertEqual(exported["properties"]["version"], {"const": 1})
        self.assertEqual(sorted(exported["required"]), ["sections", "summary", "title", "version"])
        block = exported["properties"]["sections"]["items"]["properties"]["blocks"]["items"]
        kinds = [variant["properties"]["type"]["const"] for variant in block["oneOf"]]
        self.assertEqual(
            sorted(kinds), ["aside", "figure", "metrics", "prose", "risks", "skim", "table"]
        )

    def test_patterns_mean_the_same_in_ecmascript(self):
        # The JSON Schema export hands these regexes to ECMAScript validators.
        node = shutil.which("node")
        if node is None:
            self.skipTest("node not found")
        names = (
            *("ID", "LINK", "GIT_REV", "COMMIT_HASH", "SOURCE_PATH", "CAPTURE_NAME"),
            *("HOST", "GERRIT_PROJECT", "LANDMARK_TEXT"),
        )
        patterns = {name: getattr(schema, name).regex for name in names}
        samples = [
            *("a", "a-b", "a\n", "HEAD", "HEAD~1", "HEAD\n", "a..b", "-n", "a b", "a:b"),
            *("a/b.cc", "../a", "a/./b", "/a", "a//b", "a/", "a\\b", "a\x00b", "\u00e9"),
            *("captures/x", "captures/.x", "captures", "captures/a/b", "captures/x\n"),
            *("https://x/y", 'https://x"', "http://x", "https://x\n"),
            *("host:8080", "a..b.org", "v8/v8", "v8/../x", ".", ".hidden"),
            *("^", "^^", "^a", "a\r", "x" * 300, "x" * 301, "^" + "x" * 300, "0123456789" * 4),
        ]
        expected = {
            name: [regex.fullmatch(s) is not None for s in samples]
            for name, regex in patterns.items()
        }
        script = (
            "const [patterns, samples] = JSON.parse(require('fs').readFileSync(0, 'utf8'));"
            "const out = {};"
            "for (const [name, p] of Object.entries(patterns))"
            "  out[name] = samples.map(s => new RegExp(p, 'u').test(s));"
            "console.log(JSON.stringify(out));"
        )
        given = json.dumps([{name: r.pattern for name, r in patterns.items()}, samples])
        result = subprocess.run(
            [node, "-e", script], input=given, capture_output=True, text=True, check=True
        )
        self.assertEqual(json.loads(result.stdout), expected)


class ReferenceTest(unittest.TestCase):
    def test_ids_must_be_unique_across_sections_and_figures(self):
        doc = document("abc")
        doc["sections"][0]["id"] = "fig-a"
        found = problems_at(check_source(doc, Path()))
        self.assertIn("also used at sections[0].id", found["sections[0].blocks[0].id"].message)

    def test_page_ids_are_reserved(self):
        doc = document("abc")
        doc["sections"][0]["id"] = "rail"
        doc["sections"][0]["blocks"][0]["id"] = "root"
        found = problems_at(check_source(doc, Path()))
        self.assertIn("used by the page itself", found["sections[0].id"].message)
        self.assertIn("used by the page itself", found["sections[0].blocks[0].id"].message)

    def test_parts_of_older_documents_are_accepted(self):
        doc = document("abc")
        doc["parts"] = [{"n": "1", "title": "t", "text": "x", "to": "fig-a"}]
        self.assertEqual(check_source(doc, Path()), [])

    def test_summary_replaces_lede(self):
        doc = document("abc")
        doc["lede"] = "One paragraph."
        found = problems_at(check_source(doc, Path()))
        self.assertEqual(found["lede"].message, "unknown field")
        self.assertIn("summary", found["lede"].hint)
        for summary in (
            "One paragraph.",
            {"what": "a", "why": "b"},
            {"what": "a", "why": "b", "how": "c", "result": "d"},
            {"what": "a", "why": "b", "how": "x" * 301},
        ):
            doc = document("abc")
            doc["summary"] = summary
            self.assertTrue(errors(check_source(doc, Path())), summary)

    def test_links_within_document(self):
        doc = document("abc")
        risks = {"level": "high", "title": "t", "md": "m", "see": "fig-b"}
        doc["sections"][0]["blocks"].append({"type": "risks", "items": [risks]})
        found = problems_at(check_source(doc, Path()))
        self.assertEqual(found["sections[0].blocks[1].items[0].see"].hint, "did you mean 'fig-a'?")

    def test_pane_limit_depends_on_layout(self):
        doc = document("abc")
        fig = doc["sections"][0]["blocks"][0]
        fig["panes"] = [copy.deepcopy(fig["panes"][1]) for _ in range(4)]
        found = problems_at(check_source(doc, Path()))
        self.assertIn(
            "a columns figure takes at most 3", found["sections[0].blocks[0].panes"].message
        )
        fig["layout"] = "stack"
        self.assertEqual(errors(check_source(doc, Path())), [])
        fig["panes"] = [copy.deepcopy(fig["panes"][0]) for _ in range(9)]
        self.assertIn("sections[0].blocks[0].panes", problems_at(check_source(doc, Path())))
        fig["layout"] = "grid"
        self.assertIn("sections[0].blocks[0].layout", problems_at(check_source(doc, Path())))

    def test_anchor_pane_index(self):
        doc = document("abc")
        doc["sections"][0]["blocks"][0]["notes"][0]["anchors"][0]["pane"] = 2
        found = problems_at(check_source(doc, Path()))
        path = "sections[0].blocks[0].notes[0].anchors[0].pane"
        self.assertEqual(found[path].message, "no pane 2; the figure has 2")

    def test_verified_status_requires_capture_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "captures").mkdir()
            (base / "captures/run.txt").write_text("line 1\n")

            # Figure note verified with only a source pane -> error.
            doc = document("abc")
            doc["sections"][0]["blocks"][0]["notes"][0]["status"] = "verified"
            found = problems_at(check_source(doc, base))
            self.assertIn("capture pane", found["sections[0].blocks[0].notes[0].status"].message)

            # Figure note verified with no anchors -> error.
            doc["sections"][0]["blocks"][0]["notes"][0]["anchors"] = []
            found = problems_at(check_source(doc, base))
            self.assertIn("capture pane", found["sections[0].blocks[0].notes[0].status"].message)

            # Figure note verified anchoring a hand-written {} capture (no command) -> error.
            cap_pane = {"kind": "capture", "file": "captures/run.txt", "ranges": [[1, 1]]}
            doc = document("abc")
            doc["captures"] = {"captures/run.txt": {}}
            fig = doc["sections"][0]["blocks"][0]
            fig["panes"].append(cap_pane)
            fig["notes"][0]["status"] = "verified"
            fig["notes"][0]["anchors"].append({"pane": 2, "from": 1})
            found = problems_at(check_source(doc, base))
            self.assertIn("capture pane", found["sections[0].blocks[0].notes[0].status"].message)

            # Figure note verified anchoring a command-backed capture pane -> valid.
            doc["captures"] = {"captures/run.txt": {"command": ["d8", "run.js"]}}
            self.assertEqual(errors(check_source(doc, base)), [])

            # Risk verified without `see` -> error.
            doc["sections"][0]["blocks"].append(
                {
                    "type": "risks",
                    "items": [{"level": "high", "status": "verified", "title": "R", "md": "M"}],
                }
            )
            found = problems_at(check_source(doc, base))
            self.assertIn("capture pane", found["sections[0].blocks[1].items[0].status"].message)

            # Risk verified pointing to a section id (not a figure) -> error.
            doc["sections"][0]["blocks"][1]["items"][0]["see"] = "one"
            found = problems_at(check_source(doc, base))
            self.assertIn("capture pane", found["sections[0].blocks[1].items[0].status"].message)

            # Risk verified pointing to a source-only figure -> error.
            src_only = document("abc")
            src_only["sections"][0]["blocks"].append(
                {
                    "type": "risks",
                    "items": [
                        {
                            "level": "high",
                            "status": "verified",
                            "title": "R",
                            "md": "M",
                            "see": "fig-a",
                        }
                    ],
                }
            )
            found = problems_at(check_source(src_only, base))
            self.assertIn("capture pane", found["sections[0].blocks[1].items[0].status"].message)

            # Risk verified pointing to a figure inside an aside that has a capture pane -> valid.
            doc["sections"][0]["blocks"].append(
                {
                    "type": "aside",
                    "title": "Evidence",
                    "blocks": [{"type": "figure", "id": "fig-ev", "panes": [cap_pane]}],
                }
            )
            doc["sections"][0]["blocks"][1]["items"][0]["see"] = "fig-ev"
            self.assertEqual(errors(check_source(doc, base)), [])

            # Note verified by `see` naming a figure with a capture pane -> valid;
            # naming a source-only figure or no figure -> error.
            note = doc["sections"][0]["blocks"][0]["notes"][0]
            note["anchors"] = [{"pane": 0, "from": "return 10"}]
            note["see"] = "fig-ev"
            self.assertEqual(errors(check_source(doc, base)), [])
            note["see"] = "one"
            found = problems_at(check_source(doc, base))
            self.assertIn("capture pane", found["sections[0].blocks[0].notes[0].status"].message)
            note["see"] = "nowhere"
            found = problems_at(check_source(doc, base))
            self.assertIn("sections[0].blocks[0].notes[0].see", found)
            # Its own figure is no evidence beyond what its anchors show.
            note["see"] = "fig-a"
            found = problems_at(check_source(doc, base))
            self.assertIn("own figure", found["sections[0].blocks[0].notes[0].see"].message)

            # Without a pane index the evidence is known only once resolved.
            note.pop("see")
            note["anchors"] = [{"from": "return 10"}]
            self.assertEqual(errors(check_source(doc, base)), [])


class AnsiTest(unittest.TestCase):
    def test_split(self):
        lines = [
            "\x1b[2mbot:\x1b[0m \x1b[1mlinux\x1b[0m",
            "a\x1b[92mgreen",
            "kept\x1b[39m plain\x1b[K",
            "\x1b[1;31mx\x1b[22my\x1b[38;5;200mz\x1b[0m",
        ]
        self.assertEqual(
            ansi.split(lines),
            [
                (
                    "bot: linux",
                    [
                        {"start": 0, "end": 4, "style": ["dim"]},
                        {"start": 5, "end": 10, "style": ["bold"]},
                    ],
                ),
                # Bright colors are the plain ones, and a color carries over
                # to the next line until reset.
                ("agreen", [{"start": 1, "end": 6, "style": ["green"]}]),
                ("kept plain", [{"start": 0, "end": 4, "style": ["green"]}]),
                # 256 colors are ignored; the color set before stays.
                (
                    "xyz",
                    [
                        {"start": 0, "end": 1, "style": ["red", "bold"]},
                        {"start": 1, "end": 3, "style": ["red"]},
                    ],
                ),
            ],
        )


class LandmarkSuggestTest(unittest.TestCase):
    LINES = (
        "int a() {",
        "  return 1;",
        "}",
        "",
        "int b() {",
        "  if (x) {",
        "    return 1;",
        "  }",
        "}",
        "#define X",
        "#define X",
        "  ^caret",
        "}",
        "^",
        "a\rb",
        "}",
    )

    def test_every_line_from_every_start(self):
        numbered = list(enumerate(self.LINES, 1))
        for after in range(1, len(self.LINES) + 1):
            for line in range(after, len(self.LINES) + 1):
                landmark = landmarks.suggest(numbered, line, after)
                found = landmarks.find(numbered, landmark, after)
                self.assertEqual(found.line, line, (after, line, landmark))
                problems = []
                validate(schema.Landmark(), landmark, "", problems)
                self.assertEqual(problems, [], landmark)
                if isinstance(landmark, str):
                    # A single text is chosen only when it names no other line.
                    self.assertEqual(found.candidates, (line,), landmark)

    def test_prefers_readable_landmarks(self):
        numbered = list(enumerate(self.LINES, 1))
        self.assertEqual(landmarks.suggest(numbered, 5, 1), "int b() {")
        self.assertEqual(landmarks.suggest(numbered, 9, 6), ["}", "}"])
        # The first match, but `}` also closes line 13 and nothing earlier is
        # in the search window: only the line number is exact.
        self.assertEqual(landmarks.suggest(numbered, 3, 3), 3)
        self.assertEqual(landmarks.suggest(numbered, 11, 1), ["#define X", "#define X"])
        # A blank line has no text to find, nor do texts a landmark cannot hold.
        self.assertEqual(landmarks.suggest(numbered, 4, 1), 4)
        self.assertEqual(landmarks.suggest(numbered, 14, 1), 14)
        self.assertEqual(landmarks.suggest(numbered, 15, 1), 15)

    def test_suggest_is_fast_on_repetitive_files(self):
        lines = ["x = 1;"] * 20000 + ["end"]
        numbered = list(enumerate(lines, 1))
        started = time.monotonic()
        landmark = landmarks.suggest(numbered, 19999, 1)
        self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual(landmarks.find(numbered, landmark, 1).line, 19999)

    def test_parse_lines(self):
        self.assertEqual(compose.parse_lines("3-5, 9,11-11"), [(3, 5), (9, 9), (11, 11)])
        for bad in ("5-3", "3-5,4", "x", "0", "1-2,"):
            with self.assertRaises(SidecarError, msg=bad):
                compose.parse_lines(bad)


class StyleTest(unittest.TestCase):
    def test_budgets_and_placeholders(self):
        doc = document("abc")
        doc["summary"]["what"] = "TODO: later"
        doc["summary"]["how"] = "x" * (BUDGETS["summary line"] + 1)
        note = doc["sections"][0]["blocks"][0]["notes"][0]
        note["text"] = "x" * (BUDGETS["note"] + 1)
        doc["sections"][0]["blocks"][0]["notes"].append({"text": "unanchored"})
        doc["sections"][0]["blocks"].append(
            {"type": "risks", "items": [{"level": "low", "title": "t", "md": "m"}]}
        )
        problems = check_source(doc, Path())
        self.assertEqual(errors(problems), [])
        found = problems_at(problems, "warning")
        self.assertEqual(found["summary.what"].message, "placeholder text")
        self.assertIn("the budget is", found["summary.how"].message)
        self.assertIn("the budget is", found["sections[0].blocks[0].notes[0].text"].message)
        self.assertEqual(found["sections[0].blocks[0].notes[1]"].message, "no anchors")
        self.assertEqual(found["sections[0].blocks[1].items[0]"].message, "no evidence link")

    def test_long_prose_does_not_warn(self):
        doc = document("abc")
        doc["sections"][0]["blocks"].insert(0, {"type": "prose", "md": "y" * 4000})
        self.assertEqual(check_source(doc, Path()), [])


class CaptureCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def doc_with_capture(self, name):
        pane = {"kind": "capture", "file": name, "ranges": [[1, 1]]}
        doc = document("abc", blocks=[{"type": "figure", "id": "f", "panes": [pane]}])
        doc["captures"] = {name: {}}
        return doc

    def test_missing_escaping_and_binary_captures(self):
        (self.base / "captures").mkdir()
        (self.base / "captures/bin").write_bytes(b"\xff\xfe")
        (self.base / "outside").mkdir()
        where = "sections[0].blocks[0].panes[0].file"
        cases = {
            "captures/none.txt": "capture file not found",
            "../outside/x": "expected captures/<name>",
            "/etc/passwd": "expected captures/<name>",
            "captures/../../x": "expected captures/<name>",
            ".git/config": "expected captures/<name>",
            "captures/.git/config": "expected captures/<name>",
            "captures": "expected captures/<name>",
            "captures/bin": "not UTF-8 text",
        }
        for name, message in cases.items():
            found = problems_at(check_source(self.doc_with_capture(name), self.base))
            self.assertEqual(found[where].message, message, name)

    def test_symlink_out_of_the_folder(self):
        (self.base / "captures").mkdir()
        (self.base / "captures/link").symlink_to("/etc/hosts")
        found = problems_at(check_source(self.doc_with_capture("captures/link"), self.base))
        self.assertIn("escapes", found["sections[0].blocks[0].panes[0].file"].message)


class ResolveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.repo = Path(cls.tmp.name) / "repo"
        cls.commits = make_repo(cls.repo)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def resolve(self, doc):
        return resolve(doc, Path(self.tmp.name), str(self.repo))

    def test_repo_is_relative_to_the_working_directory(self):
        # The document lives in a sibling folder; `repo` came from a command
        # line run in the parent.
        base = Path(self.tmp.name) / "doc"
        with contextlib.chdir(self.tmp.name):
            resolved = resolve(document(self.commits["change"]), base, "repo")
        self.assertEqual(resolved["anchor"]["commit"], self.commits["change"])

    def test_pane_rev_naming_the_anchor_commit_keeps_marks(self):
        # The fixture checks out `change`, the anchor commit.
        doc = document(self.commits["change"])
        doc["sections"][0]["blocks"][0]["panes"][0]["rev"] = "HEAD"
        pane = self.resolve(doc)["sections"][0]["blocks"][0]["panes"][0]
        self.assertIn("add", {r["t"] for s in pane["segments"] for r in s["rows"]})

    def test_marks_added_and_removed_lines(self):
        resolved = self.resolve(document(self.commits["change"]))
        pane = resolved["sections"][0]["blocks"][0]["panes"][0]
        rows = [(r.get("n"), r["t"], r["text"]) for s in pane["segments"] for r in s["rows"]]
        self.assertEqual(
            rows,
            [
                # A whitespace-only edit is not marked.
                (1, "ctx", "int  a() {"),
                (None, "del", "  return 1;"),
                (2, "add", "  return 10;"),
                (3, "ctx", "}"),
                (5, "ctx", "int b() {"),
                (6, "ctx", "  return 2;"),
                (7, "add", "  // two"),
                (8, "ctx", "}"),
            ],
        )
        self.assertEqual(pane["link"], "https://review.example.org/c/v8/v8/+/123/2/src/a.cc#1")
        self.assertNotIn("label", pane)

    def test_new_file_is_all_added(self):
        resolved = self.resolve(document(self.commits["change"]))
        pane = resolved["sections"][0]["blocks"][0]["panes"][1]
        self.assertEqual([r["t"] for r in pane["segments"][0]["rows"]], ["add"])

    def outline_of(self, marks):
        doc = document(self.commits["change"])
        doc["files"]["src/a.cc"]["outline"] = marks
        problems, resolved = self.check(doc)
        files = {f["path"]: f for f in resolved["files"]} if resolved else {}
        return problems, files.get("src/a.cc", {}).get("outline")

    def test_outline_marks_regions_and_lines(self):
        problems, outline = self.outline_of(
            [
                {"from": "// two", "text": "A line."},
                {"from": "int b()", "to": "^}", "text": "A region."},
                {"from": "return 10", "text": "Replaced."},
            ]
        )
        self.assertEqual(problems, [])
        # In file order, a region before what lies inside it.
        self.assertEqual(
            outline["marks"],
            [
                {"start": 2, "end": 2, "text": "Replaced."},
                {"start": 5, "end": 8, "text": "A region."},
                {"start": 7, "end": 7, "text": "A line."},
            ],
        )
        # Lines 3 and 4 lie between the marks and are shown: a gap that
        # small would take a row itself. The removed line is shown too.
        self.assertEqual([(s["start"], s["end"]) for s in outline["segments"]], [(2, 8)])
        self.assertEqual(
            [(r.get("n"), r["t"]) for r in outline["segments"][0]["rows"]][:2],
            [(None, "del"), (2, "add")],
        )
        self.assertEqual((outline["lang"], outline["rev"]), ("cpp", "PS2"))
        self.assertEqual(
            check_shape(RESOLVED, self.resolve(document(self.commits["change"])), True), []
        )

    def test_outline_folds_a_long_region(self):
        marks = [{"from": 1, "to": 8, "text": "All of it."}]
        with mock.patch.object(resolver, "OUTLINE_WHOLE", 4):
            problems, outline = self.outline_of(marks)
        self.assertEqual(problems, [])
        segments = outline["segments"]
        self.assertEqual([(s["start"], s["end"]) for s in segments], [(1, 2), (8, 8)])
        self.assertEqual([r["n"] for r in segments[1]["gap_before"]], [3, 4, 5, 6, 7])

    def test_outline_regions_nest_once_and_do_not_cross(self):
        crossing = [
            {"from": 1, "to": 5, "text": "One."},
            {"from": 3, "to": 8, "text": "Two."},
        ]
        problems, outline = self.outline_of(crossing)
        self.assertIsNone(outline)
        found = problems_at(problems)
        self.assertIn("overlap lines 1-5", found["files['src/a.cc'].outline[1]"].message)
        deep = [
            {"from": 1, "to": 8, "text": "One."},
            {"from": 2, "to": 7, "text": "Two."},
            {"from": 5, "to": 6, "text": "Three."},
            {"from": 6, "text": "A line may lie anywhere."},
        ]
        problems, outline = self.outline_of(deep)
        self.assertIsNone(outline)
        self.assertEqual(list(problems_at(problems)), ["files['src/a.cc'].outline[2]"])
        problems, outline = self.outline_of(deep[:2] + deep[3:])
        self.assertEqual(problems, [])
        self.assertEqual(len(outline["marks"]), 3)

    def test_outline_landmark_not_found(self):
        problems, outline = self.outline_of([{"from": "int c()", "text": "Gone."}])
        self.assertIsNone(outline)
        self.assertEqual(list(problems_at(problems)), ["files['src/a.cc'].outline[0].from"])

    def test_files_and_binary_counts(self):
        resolved = self.resolve(document(self.commits["change"]))
        files = {f["path"]: f for f in resolved["files"]}
        self.assertEqual(
            sorted(files),
            [
                "a b#c.txt",
                "data.bin",
                "src/a.cc",
                "src/crlf.txt",
                "tail.txt",
                "test/t.js",
                "x1.txt",
            ],
        )
        self.assertEqual((files["data.bin"]["added"], files["data.bin"]["removed"]), (0, 0))
        self.assertEqual((files["src/a.cc"]["added"], files["src/a.cc"]["removed"]), (3, 2))
        self.assertEqual(files["src/a.cc"]["role"], "core")
        self.assertNotIn("root", resolved["anchor"])
        self.assertNotIn("gerrit", resolved["anchor"])
        self.assertEqual(resolved["anchor"]["label"], "CL 123 · PS2")
        self.assertEqual(resolved["anchor"]["link"], "https://review.example.org/c/v8/v8/+/123")

    def test_line_numbers_match_git(self):
        pane = {"kind": "source", "path": "src/crlf.txt", "ranges": [[1, 2]]}
        doc = document(self.commits["change"], blocks=[self.figure(pane)])
        rows = self.resolve(doc)["sections"][0]["blocks"][0]["panes"][0]["segments"][0]["rows"]
        self.assertEqual([r["text"] for r in rows], ["one", "two"])
        # A final newline does not start a ninth line.
        pane = {"kind": "source", "path": "src/a.cc", "ranges": [[8, 9]]}
        doc = document(self.commits["change"], blocks=[self.figure(pane)])
        with self.assertRaisesRegex(ResolveError, "line 9 is outside 8-8"):
            self.resolve(doc)

    @staticmethod
    def figure(pane, notes=None):
        return {"type": "figure", "id": "f", "panes": [pane], "notes": notes or []}

    def check(self, doc, commit=None):
        problems, resolved = check_repo(doc, Path(self.tmp.name), str(self.repo), commit)
        return problems, resolved

    def test_check_repo_reports_every_problem_with_hints(self):
        doc = document(self.commits["change"])
        figure = doc["sections"][0]["blocks"][0]
        figure["panes"][0]["ranges"][1][0] = "int c()"
        figure["panes"][1]["ranges"] = [[1, "nothing like it"]]
        doc["sections"][0]["blocks"].append(copy.deepcopy(figure) | {"id": "g"})
        doc["sections"][0]["blocks"][1]["notes"][0]["anchors"][0]["from"] = "return 100"
        doc["sections"][0]["blocks"][1]["panes"] = [
            {"kind": "source", "path": "src/a.cc", "ranges": [[1, 8]]}
        ]
        problems, resolved = self.check(doc)
        self.assertIsNone(resolved)
        found = problems_at(problems)
        self.assertEqual(
            sorted(found),
            [
                "sections[0].blocks[0].panes[0].ranges[1][0]",
                "sections[0].blocks[0].panes[1].ranges[0][1]",
                "sections[0].blocks[1].notes[0].anchors[0].from",
            ],
        )
        self.assertIn(
            "'int c()' not found", found["sections[0].blocks[0].panes[0].ranges[1][0]"].message
        )
        self.assertIn(
            "closest is line 2", found["sections[0].blocks[1].notes[0].anchors[0].from"].hint
        )

    def test_anchoring_a_removed_line_is_explained(self):
        notes = [{"text": "n", "anchors": [{"pane": 0, "from": "return 1;"}]}]
        pane = {"kind": "source", "path": "src/a.cc", "removed": True, "ranges": [[1, 3]]}
        problems, _ = self.check(
            document(self.commits["change"], blocks=[self.figure(pane, notes)])
        )
        hint = problems_at(problems)["sections[0].blocks[0].notes[0].anchors[0].from"].hint
        self.assertEqual(
            hint,
            "it matches a removed line, which cannot be anchored; anchor line 2, "
            "which the removed lines precede",
        )

    def rows(self, path, ranges, removed=True):
        pane = {"kind": "source", "path": path, "removed": removed, "ranges": ranges}
        resolved = self.resolve(document(self.commits["change"], blocks=[self.figure(pane)]))
        pane = resolved["sections"][0]["blocks"][0]["panes"][0]
        return [(r.get("n"), r["t"], r["text"]) for s in pane["segments"] for r in s["rows"]]

    def test_paths_are_not_pathspecs(self):
        # x[12].txt is unchanged; as a pathspec it would match the edited x1.txt.
        self.assertEqual(self.rows("x[12].txt", [[1, 1]]), [(1, "ctx", "one")])

    def test_lines_removed_at_the_end_of_a_file(self):
        self.assertEqual(
            self.rows("tail.txt", [[1, 1]]),
            [(1, "ctx", "keep"), (None, "del", "drop 1"), (None, "del", "drop 2")],
        )

    def test_links_quote_paths(self):
        resolved = self.resolve(document(self.commits["change"]))
        links = {f["path"]: f["link"] for f in resolved["files"]}
        self.assertEqual(
            links["a b#c.txt"], "https://review.example.org/c/v8/v8/+/123/2/a%20b%23c.txt"
        )
        problems, resolved = self.check(document(self.commits["change"]))
        self.assertEqual(problems, [])

    def test_a_text_range_can_be_one_line(self):
        pane = {"kind": "source", "path": "src/a.cc", "ranges": [["return 2", "return 2"]]}
        resolved = self.resolve(document(self.commits["change"], blocks=[self.figure(pane)]))
        segment = resolved["sections"][0]["blocks"][0]["panes"][0]["segments"][0]
        self.assertEqual((segment["start"], segment["end"]), (6, 6))

    def test_out_of_order_ranges_are_explained(self):
        pane = {"kind": "source", "path": "src/a.cc", "ranges": [["int b()", "^}"], ["int  a", 3]]}
        problems, _ = self.check(document(self.commits["change"], blocks=[self.figure(pane)]))
        hint = problems_at(problems)["sections[0].blocks[0].panes[0].ranges[1][0]"].hint
        self.assertIn("it is at line 1, before the search start 9", hint)

    def test_landmark_lists_resolve_in_order(self):
        pane = {
            "kind": "source",
            "path": "src/a.cc",
            "ranges": [["int  a()"], [["int b()", "^}"]]],
        }
        notes = [{"text": "n", "anchors": [{"pane": 0, "from": ["int  a()", "^}"]}]}]
        doc = document(self.commits["change"], blocks=[self.figure(pane, notes)])
        doc["sections"][0]["blocks"][0]["panes"].append(
            {"kind": "source", "path": "src/same.h", "ranges": [[["#define X", "#define X"]]]}
        )
        problems, resolved = self.check(doc)
        self.assertEqual(problems, [])
        panes = resolved["sections"][0]["blocks"][0]["panes"]
        first, second = panes[0]["segments"]
        # A one-landmark range is that line; a list names the line its last
        # text matches after the previous ones.
        self.assertEqual((first["start"], first["end"]), (1, 1))
        self.assertEqual((second["start"], second["end"]), (8, 8))
        self.assertEqual(panes[1]["segments"][0]["start"], 2)
        anchor = resolved["sections"][0]["blocks"][0]["notes"][0]["anchors"][0]
        self.assertEqual((anchor["start"], anchor["end"]), (8, 8))

    def test_landmark_list_reports_the_step_not_found(self):
        pane = {"kind": "source", "path": "src/a.cc", "ranges": [[["int b()", "return 10;"]]]}
        problems, resolved = self.check(
            document(self.commits["change"], blocks=[self.figure(pane)])
        )
        self.assertIsNone(resolved)
        error = problems_at(problems)["sections[0].blocks[0].panes[0].ranges[0][0][1]"]
        self.assertIn("'return 10;' not found in lines 6-8", error.message)
        self.assertIn("before the search start 6", error.hint)

    def test_anchor_without_pane_finds_its_pane(self):
        doc = document(self.commits["change"])
        fig = doc["sections"][0]["blocks"][0]
        fig["notes"] = [
            {"text": "a", "anchors": [{"from": "return 10"}]},
            {"text": "b", "anchors": [{"from": "assertEquals"}]},
        ]
        problems, resolved = self.check(doc)
        self.assertEqual(problems, [])
        notes = resolved["sections"][0]["blocks"][0]["notes"]
        self.assertEqual([n["anchors"][0]["pane"] for n in notes], [0, 1])

        fig["notes"] = [
            {"text": "both", "anchors": [{"from": "1"}]},
            {"text": "none", "anchors": [{"from": "zzz"}]},
        ]
        problems, resolved = self.check(doc)
        self.assertIsNone(resolved)
        found = problems_at(problems)
        both = found["sections[0].blocks[0].notes[0].anchors[0].from"]
        self.assertIn("is found in panes 0, 1", both.message)
        self.assertIn("set 'pane'", both.hint)
        self.assertIn(
            "not found in any pane", found["sections[0].blocks[0].notes[1].anchors[0].from"].message
        )

    def test_resolved_note_without_capture_anchor_is_not_verified(self):
        # A pane index found while resolving still has to point at a capture.
        doc = document(self.commits["change"])
        note = doc["sections"][0]["blocks"][0]["notes"][0]
        note["status"] = "verified"
        note["anchors"] = [{"from": "return 10"}]
        problems, resolved = self.check(doc)
        self.assertIsNone(resolved)
        self.assertIn(
            "capture pane", problems_at(problems)["sections[0].blocks[0].notes[0].status"].message
        )

    def test_colored_capture_resolves_to_text_and_runs(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "captures").mkdir()
            (work / "captures/pp.txt").write_text(
                "\x1b[2mbot:\x1b[0m linux\nTotal \x1b[32m+1.2%\x1b[0m\n"
            )
            pane = {"kind": "capture", "file": "captures/pp.txt", "ranges": [["Total"]]}
            notes = [{"text": "Faster.", "status": "verified", "anchors": [{"from": "+1.2%"}]}]
            doc = {
                "version": 1,
                "title": "Results",
                "summary": {"what": "Pinpoint.", "why": "Why.", "how": "How."},
                "captures": {"captures/pp.txt": {"command": ["pp", "--color=always", "s", "1"]}},
                "sections": [
                    {"id": "s", "kicker": "1", "title": "R", "blocks": [self.figure(pane, notes)]}
                ],
            }
            problems, resolved = check_repo(doc, work)
            self.assertEqual(problems, [])
            row = resolved["sections"][0]["blocks"][0]["panes"][0]["segments"][0]["rows"][0]
            self.assertEqual(row["text"], "Total +1.2%")
            self.assertEqual(row["style"], [{"start": 6, "end": 11, "style": ["green"]}])

            # Runs that leave the text or overlap are refused in a resolved form.
            for bad in (
                [{"start": 6, "end": 99, "style": ["green"]}],
                [
                    {"start": 0, "end": 5, "style": ["red"]},
                    {"start": 3, "end": 6, "style": ["red"]},
                ],
            ):
                row["style"] = bad
                found = problems_at(check_shape(RESOLVED, resolved, resolved=True))
                self.assertIn(
                    "overlap or leave the text",
                    found["sections[0].blocks[0].panes[0].segments[0]"].message,
                )

    def test_compare_figure_marks_paired_diffs_and_preserves_anchors(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "captures").mkdir()
            (work / "captures/before.txt").write_text("same\nold line\nkeep\n")
            (work / "captures/after.txt").write_text("same\nnew line\nextra\nkeep\n")
            fig = {
                "type": "figure",
                "id": "cmp",
                "compare": True,
                "panes": [
                    {"kind": "capture", "file": "captures/before.txt", "ranges": [[1, 3]]},
                    {"kind": "capture", "file": "captures/after.txt", "ranges": [[1, 4]]},
                ],
                "notes": [
                    {
                        "text": "Replaced.",
                        "status": "verified",
                        "anchors": [
                            {"pane": 0, "from": "old line"},
                            {"pane": 1, "from": "new line"},
                        ],
                    }
                ],
            }
            doc = {
                "version": 1,
                "title": "Compare",
                "summary": {"what": "Before/after.", "why": "Why.", "how": "How."},
                "captures": {
                    "captures/before.txt": {"command": ["run", "before"]},
                    "captures/after.txt": {"command": ["run", "after"]},
                },
                "sections": [{"id": "s", "kicker": "1", "title": "S", "blocks": [fig]}],
            }
            problems, resolved = check_repo(doc, work)
            self.assertEqual(problems, [])
            left = resolved["sections"][0]["blocks"][0]["panes"][0]["segments"][0]["rows"]
            right = resolved["sections"][0]["blocks"][0]["panes"][1]["segments"][0]["rows"]
            self.assertEqual([(r["n"], r["t"]) for r in left], [(1, "ctx"), (2, "del"), (3, "ctx")])
            self.assertEqual(
                [(r["n"], r["t"]) for r in right],
                [(1, "ctx"), (2, "add"), (3, "add"), (4, "ctx")],
            )
            # compare with 1 pane is an error.
            fig["panes"] = fig["panes"][:1]
            fig["notes"] = []
            doc["captures"] = {"captures/before.txt": {"command": ["run", "before"]}}
            found = problems_at(check_source(doc, work))
            self.assertIn("sections[0].blocks[0].compare", found)

    def test_expandable_gap_before_bounded_by_max_gap(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "captures").mkdir()
            (work / "captures/small.txt").write_text("\n".join(f"line {i}" for i in range(1, 12)))
            (work / "captures/big.txt").write_text("\n".join(f"line {i}" for i in range(1, 70)))
            doc = {
                "version": 1,
                "title": "Gaps",
                "summary": {"what": "Context.", "why": "Why.", "how": "How."},
                "captures": {
                    "captures/small.txt": {},
                    "captures/big.txt": {},
                },
                "sections": [
                    {
                        "id": "s",
                        "kicker": "1",
                        "title": "S",
                        "blocks": [
                            {
                                "type": "figure",
                                "id": "f",
                                "panes": [
                                    {
                                        "kind": "capture",
                                        "file": "captures/small.txt",
                                        "ranges": [[1, 2], [7, 8]],
                                    },
                                    {
                                        "kind": "capture",
                                        "file": "captures/big.txt",
                                        "ranges": [[1, 2], [60, 62]],
                                    },
                                ],
                            }
                        ],
                    }
                ],
            }
            problems, resolved = check_repo(doc, work)
            self.assertEqual(problems, [])
            small_seg = resolved["sections"][0]["blocks"][0]["panes"][0]["segments"][1]
            self.assertEqual([r["n"] for r in small_seg["gap_before"]], [3, 4, 5, 6])
            big_seg = resolved["sections"][0]["blocks"][0]["panes"][1]["segments"][1]
            self.assertNotIn("gap_before", big_seg)

    def test_diagram_pane_and_verified_metrics(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "captures").mkdir()
            (work / "captures/pp.txt").write_text("sha256: \x1b[32m+2.4%\x1b[0m (p < 0.001)\n")
            doc = {
                "version": 1,
                "title": "Diagram and metrics",
                "summary": {"what": "Proof.", "why": "Why.", "how": "How."},
                "captures": {"captures/pp.txt": {"command": ["pp", "show-results", "1"]}},
                "sections": [
                    {
                        "id": "s",
                        "kicker": "1",
                        "title": "Model",
                        "blocks": [
                            {
                                "type": "metrics",
                                "items": [
                                    {
                                        "label": "sha256",
                                        "value": "+2.4%",
                                        "tone": "good",
                                        "detail": "Pinpoint",
                                        "see": "fig-d",
                                    }
                                ],
                            },
                            {
                                "type": "figure",
                                "id": "fig-d",
                                "panes": [
                                    {
                                        "kind": "diagram",
                                        "label": "CFG",
                                        "nodes": [
                                            {"id": "b1", "label": "Entry"},
                                            {"id": "b2", "label": "Double", "group": "Diamond"},
                                            {"id": "b3", "label": "Uint32", "group": "Diamond"},
                                            {
                                                "id": "b4",
                                                "label": "Merge",
                                                "sub": "Float64 + Int32 Phi",
                                            },
                                        ],
                                        "edges": [
                                            {"from": "b1", "to": "b2"},
                                            {"from": "b1", "to": "b3"},
                                            {"from": "b2", "to": "b4", "label": "checked"},
                                            {"from": "b3", "to": "b4", "style": "dashed"},
                                        ],
                                    },
                                    {
                                        "kind": "capture",
                                        "file": "captures/pp.txt",
                                        "ranges": [[1, 1]],
                                    },
                                ],
                                "notes": [
                                    {
                                        "text": "Merge phi.",
                                        "status": "verified",
                                        "anchors": [{"node": "b4"}, {"pane": 1, "from": "+2.4%"}],
                                    }
                                ],
                            },
                        ],
                    }
                ],
            }
            problems, resolved = check_repo(doc, work)
            self.assertEqual(problems, [])
            self.assertEqual(
                resolved["sections"][0]["blocks"][1]["notes"][0]["anchors"][0],
                {"pane": 0, "node": "b4"},
            )
            rendered = text.render(resolved)
            self.assertIn("[metric] sha256: +2.4%", rendered)
            self.assertIn("b2 -> b4 (checked)", rendered)
            self.assertIn("diagram (4 nodes, 4 edges)", text.render(resolved, summary=True))

            # Hallucinated metric value not in the capture fails resolution.
            fake = copy.deepcopy(doc)
            fake["sections"][0]["blocks"][0]["items"][0]["value"] = "+99.9%"
            problems, bad = check_repo(fake, work)
            self.assertIsNone(bad)
            self.assertIn("not found in any command-backed capture", problems[0].message)

            # Unknown edge endpoint or unknown node anchor fails source check.
            bad_edge = copy.deepcopy(doc)
            bad_edge["sections"][0]["blocks"][1]["panes"][0]["edges"].append(
                {"from": "b1", "to": "missing"}
            )
            found = problems_at(check_source(bad_edge, work))
            self.assertIn("sections[0].blocks[1].panes[0].edges[4].to", found)

    def test_ambiguous_anchor_warns(self):
        pane = {"kind": "source", "path": "src/same.h", "ranges": [[1, 2]]}
        notes = [{"text": "n", "anchors": [{"pane": 0, "from": "#define X"}]}]
        problems, resolved = self.check(
            document(self.commits["change"], blocks=[self.figure(pane, notes)])
        )
        self.assertIsNotNone(resolved)
        warning = problems_at(problems, "warning")["sections[0].blocks[0].notes[0].anchors[0].from"]
        self.assertIn("matches lines 1, 2; using 1", warning.message)
        self.assertIn("#f, src/same.h", str(warning))

    def test_ambiguous_range_start_collapsed_note_to_and_pane_budget(self):
        # Ambiguous range start warns (while end landmark `^}` stays silent).
        pane = {"kind": "source", "path": "src/same.h", "ranges": [["#define X", 2]]}
        problems, resolved = self.check(
            document(self.commits["change"], blocks=[self.figure(pane)])
        )
        self.assertIsNotNone(resolved)
        w = problems_at(problems, "warning")["sections[0].blocks[0].panes[0].ranges[0][0]"]
        self.assertIn("'#define X' matches lines 1, 2; using 1", w.message)
        self.assertIn("naming an earlier line first", w.hint)
        self.assertEqual(w.context, "#f, src/same.h")
        self.assertIn("[#f, src/same.h]", str(w))

        # Note `to` differing from `from` yet matching the same line warns.
        pane = {"kind": "source", "path": "src/a.cc", "ranges": [[1, 3]]}
        notes = [{"text": "n", "anchors": [{"pane": 0, "from": "return 10;", "to": "return"}]}]
        problems, resolved = self.check(
            document(self.commits["change"], blocks=[self.figure(pane, notes)])
        )
        self.assertIsNotNone(resolved)
        w = problems_at(problems, "warning")["sections[0].blocks[0].notes[0].anchors[0].to"]
        self.assertIn("matched the same line as 'from' (line 2)", w.message)
        self.assertEqual(w.context, "#f, src/a.cc")

        # Pane exceeding line budget warns.
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "big.txt").write_text("".join(f"line {i}\n" for i in range(1, 91)))
            big_doc = {
                "version": 1,
                "title": "Big",
                "summary": {"what": "Many lines.", "why": "Why.", "how": "How."},
                "sections": [
                    {
                        "id": "s",
                        "kicker": "1",
                        "title": "S",
                        "blocks": [
                            self.figure({"kind": "source", "path": "big.txt", "ranges": [[1, 90]]})
                        ],
                    }
                ],
            }
            problems, resolved = check_repo(big_doc, work)
            self.assertIsNotNone(resolved)
            w = problems_at(problems, "warning")["sections[0].blocks[0].panes[0].ranges"]
            self.assertIn("90 lines; the budget is 80", w.message)
            self.assertEqual(w.context, "#f, big.txt")

    def test_newer_commit_lists_what_broke(self):
        doc = document(self.commits["change"])
        problems, resolved = self.check(doc)
        self.assertEqual(errors(problems), [])
        problems, resolved = self.check(doc, self.commits["later"])
        self.assertIsNone(resolved)
        found = problems_at(problems)
        anchor = found["sections[0].blocks[0].notes[0].anchors[0].from"]
        self.assertIn("'return 10' not found", anchor.message)

    def test_unknown_commit_and_file(self):
        problems, _ = self.check(document("0" * 40))
        self.assertIn("not found", problems_at(problems)["anchor.commit"].message)
        pane = {"kind": "source", "path": "src/missing.cc", "ranges": [[1, 1]]}
        problems, _ = self.check(document(self.commits["change"], blocks=[self.figure(pane)]))
        self.assertIn("sections[0].blocks[0].panes[0].path", problems_at(problems))

    def test_git_range_snapshot_per_pane_rev_local_and_captures_only(self):
        # 1. Non-Gerrit git range diff (base..commit): diff marks and files without links.
        diff_doc = {
            "version": 1,
            "title": "Range diff",
            "summary": {"what": "Between before and change.", "why": "Why.", "how": "How."},
            "anchor": {"commit": self.commits["change"], "base": self.commits["before"]},
            "files": document(self.commits["change"])["files"],
            "sections": [
                {
                    "id": "s",
                    "kicker": "1",
                    "title": "Diff",
                    "blocks": [
                        self.figure(
                            {
                                "kind": "source",
                                "path": "src/a.cc",
                                "removed": True,
                                "ranges": [[1, 3]],
                            }
                        )
                    ],
                }
            ],
        }
        problems, resolved = self.check(diff_doc)
        self.assertEqual(problems, [])
        self.assertNotIn("link", resolved["anchor"])
        self.assertIn("..", resolved["anchor"]["label"])
        self.assertTrue(any(f["path"] == "src/a.cc" and "link" not in f for f in resolved["files"]))
        pane = resolved["sections"][0]["blocks"][0]["panes"][0]
        self.assertNotIn("link", pane)
        self.assertEqual(pane["rev"], self.commits["change"][:7])
        self.assertIn("del", [r["t"] for r in pane["segments"][0]["rows"]])

        # 2. Git snapshot (commit only, no base, no gerrit): no diff marks, no files map.
        snap_doc = {
            "version": 1,
            "title": "Snapshot",
            "summary": {"what": "Read-only code view.", "why": "Why.", "how": "How."},
            # The fixture checks out `change`. A resolved document names the
            # commit it was resolved against, not a ref.
            "anchor": {"commit": "HEAD"},
            "sections": [
                {
                    "id": "s",
                    "kicker": "1",
                    "title": "Code",
                    "blocks": [
                        self.figure({"kind": "source", "path": "src/a.cc", "ranges": [[1, 3]]})
                    ],
                }
            ],
        }
        problems, resolved = self.check(snap_doc)
        self.assertEqual(problems, [])
        self.assertNotIn("files", resolved)
        self.assertEqual(resolved["anchor"]["label"], self.commits["change"][:7])
        self.assertEqual(resolved["anchor"]["commit"], self.commits["change"])
        rows = resolved["sections"][0]["blocks"][0]["panes"][0]["segments"][0]["rows"]
        self.assertEqual({r["t"] for r in rows}, {"ctx"})

        # 3. Per-pane rev override: compare before vs change side by side.
        bisect_doc = {
            "version": 1,
            "title": "Bisect",
            "summary": {"what": "Before vs after.", "why": "Why.", "how": "How."},
            "anchor": {"commit": self.commits["change"], "base": self.commits["before"]},
            "files": document(self.commits["change"])["files"],
            "sections": [
                {
                    "id": "s",
                    "kicker": "1",
                    "title": "Compare",
                    "blocks": [
                        {
                            "type": "figure",
                            "id": "cmp",
                            "panes": [
                                {
                                    "kind": "source",
                                    "path": "src/a.cc",
                                    "rev": self.commits["before"],
                                    "ranges": [[1, 3]],
                                },
                                {
                                    "kind": "source",
                                    "path": "src/a.cc",
                                    "ranges": [[1, 3]],
                                },
                            ],
                        }
                    ],
                }
            ],
        }
        problems, resolved = self.check(bisect_doc)
        self.assertEqual(problems, [])
        before_pane, after_pane = resolved["sections"][0]["blocks"][0]["panes"]
        self.assertEqual(before_pane["rev"], self.commits["before"][:7])
        self.assertEqual(before_pane["segments"][0]["rows"][1]["text"], "  return 1;")
        self.assertEqual({r["t"] for r in before_pane["segments"][0]["rows"]}, {"ctx"})
        self.assertEqual(after_pane["segments"][0]["rows"][1]["t"], "add")

        # 4. Local file (no git commit): resolves from disk, rejects escaping symlinks.
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "demo.js").write_text("const x = 1;\nconst y = 2;\n")
            (work / "escape.js").symlink_to("/etc/hosts")
            local_doc = {
                "version": 1,
                "title": "Local notes",
                "summary": {"what": "Working tree file.", "why": "Why.", "how": "How."},
                "sections": [
                    {
                        "id": "s",
                        "kicker": "1",
                        "title": "Local",
                        "blocks": [
                            self.figure({"kind": "source", "path": "demo.js", "ranges": [[1, 2]]})
                        ],
                    }
                ],
            }
            problems, resolved = check_repo(local_doc, work)
            self.assertEqual(problems, [])
            self.assertNotIn("anchor", resolved)
            self.assertNotIn("files", resolved)
            pane = resolved["sections"][0]["blocks"][0]["panes"][0]
            self.assertNotIn("rev", pane)
            self.assertNotIn("link", pane)
            self.assertEqual(pane["segments"][0]["rows"][0]["text"], "const x = 1;")
            # Plain-text consumer renders anchorless local doc cleanly.
            rendered = text.render(resolved)
            self.assertIn("(local)", rendered)
            self.assertNotIn("Files\n", rendered)

            # Symlink escaping root is rejected.
            local_doc["sections"][0]["blocks"][0]["panes"][0]["path"] = "escape.js"
            problems, resolved = check_repo(local_doc, work)
            self.assertIsNone(resolved)
            self.assertIn(
                "escapes", problems_at(problems)["sections[0].blocks[0].panes[0].path"].message
            )

            # 5. Captures-only (no anchor, no git).
            (work / "captures").mkdir()
            (work / "captures/out.txt").write_text("sample 42\n")
            cap_doc = {
                "version": 1,
                "title": "Profile",
                "summary": {"what": "Captures only.", "why": "Why.", "how": "How."},
                "captures": {"captures/out.txt": {"command": ["perf", "report"], "cwd": "~/x y"}},
                "sections": [
                    {
                        "id": "s",
                        "kicker": "1",
                        "title": "Run",
                        "blocks": [
                            self.figure(
                                {"kind": "capture", "file": "captures/out.txt", "ranges": [[1, 1]]},
                                [
                                    {
                                        "text": "Measured.",
                                        "status": "verified",
                                        "anchors": [{"pane": 0, "from": 1}],
                                    }
                                ],
                            )
                        ],
                    }
                ],
            }
            problems, resolved = check_repo(cap_doc, work)
            self.assertEqual(problems, [])
            self.assertNotIn("anchor", resolved)
            # The resolved pane carries the shell line that reproduces it.
            pane = resolved["sections"][0]["blocks"][0]["panes"][0]
            self.assertEqual(pane["command"], "cd ~/'x y' && perf report")
            self.assertNotIn("files", resolved)
            # text.py ignores unknown future block types and rejects unsupported versions.
            resolved_future = {
                **resolved,
                "sections": [
                    {
                        **resolved["sections"][0],
                        "blocks": [*resolved["sections"][0]["blocks"], {"type": "future_widget"}],
                    }
                ],
            }
            self.assertIn("sample 42", text.render(resolved_future))
            with self.assertRaisesRegex(SidecarError, "unsupported walkthrough version"):
                text.render({**resolved, "version": 2})

    def test_changed_files_without_role_or_note_warn(self):
        doc = document(self.commits["change"])
        del doc["files"]["tail.txt"]
        doc["files"]["x1.txt"] = {"role": "mechanical"}
        problems, resolved = self.check(doc)
        self.assertIsNotNone(resolved)
        found = problems_at(problems, "warning")
        self.assertEqual(found["files['tail.txt']"].message, "no role or note")
        self.assertEqual(found["files['x1.txt']"].message, "no note")
        self.assertEqual(len(problems), 2)

    def test_stale_role_entries_warn(self):
        doc = document(self.commits["change"])
        doc["files"]["src/gone.cc"] = {"role": "core"}
        problems, resolved = self.check(doc)
        self.assertIsNotNone(resolved)
        self.assertIn("files['src/gone.cc']", problems_at(problems, "warning"))

    def test_resolved_form_is_accepted_by_its_schema(self):
        problems, resolved = self.check(document(self.commits["change"]))
        self.assertEqual(problems, [])
        found = []
        validate(RESOLVED, resolved, "", found)
        self.assertEqual(found, [])

    def test_authoring_quality_warnings(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "captures").mkdir()
            (work / "captures/asm.txt").write_text(
                "0x\u2026   100  1e620123       scvtf d3, w9\n"
                "0x\u2026   104  4ea31c7e       mov v30.16b, v3.16b\n"
                "0x\u2026   108  4ea41c83       mov v3.16b, v4.16b\n"
                "0x\u2026   10c  aa0b03e9       mov x9, x11\n",
                encoding="utf-8",
            )
            (work / "captures/ir.txt").write_text(
                "136: \u03c6\u1da0 r2 (n18, n138)\n"
                "145: TruncateFloat64AsSafeIntToInt32 [n139]\n"
                "224: JumpLoop b2\n"
                "225: Return [n136]\n",
                encoding="utf-8",
            )
            doc = {
                "version": 1,
                "title": "Authoring lints",
                "summary": {"what": "Check hints.", "why": "Why.", "how": "How."},
                "captures": {
                    "captures/asm.txt": {},
                    "captures/ir.txt": {},
                },
                "sections": [
                    {
                        "id": "s",
                        "kicker": "1",
                        "title": "S",
                        "blocks": [
                            {
                                "type": "figure",
                                "id": "fig-bad",
                                "caption": "Uses `backticks` in plain caption.",
                                "compare": True,
                                "panes": [
                                    {
                                        "kind": "capture",
                                        "file": "captures/asm.txt",
                                        "ranges": [[1, 4]],
                                    },
                                    {
                                        "kind": "capture",
                                        "file": "captures/ir.txt",
                                        "ranges": [[1, 4]],
                                    },
                                ],
                            },
                            {
                                "type": "figure",
                                "id": "fig-tall",
                                "panes": [
                                    {
                                        "kind": "diagram",
                                        "direction": "TB",
                                        "nodes": [
                                            {"id": f"n{i}", "label": f"Node {i}"} for i in range(6)
                                        ],
                                        "edges": [
                                            {"from": f"n{i}", "to": f"n{i + 1}"} for i in range(5)
                                        ],
                                    }
                                ],
                            },
                        ],
                    }
                ],
            }
            problems, resolved = check_repo(doc, work)
            self.assertIsNotNone(resolved)
            warns = problems_at(problems, "warning")
            self.assertIn("sections[0].blocks[0].caption", warns)
            self.assertIn("sections[0].blocks[0].compare", warns)
            self.assertIn("sections[0].blocks[0].panes[0].lang", warns)
            self.assertIn("sections[0].blocks[0].panes[1].lang", warns)
            self.assertIn("sections[0].blocks[1].panes[0].direction", warns)

            # Fixing all five issues leaves zero warnings (5-rank TB fits without warning).
            doc["sections"][0]["blocks"][0]["caption"] = "Plain caption."
            del doc["sections"][0]["blocks"][0]["compare"]
            doc["sections"][0]["blocks"][0]["panes"][0]["lang"] = "asm"
            doc["sections"][0]["blocks"][0]["panes"][1]["lang"] = "maglev"
            doc["sections"][0]["blocks"][1]["panes"][0]["nodes"].pop()
            doc["sections"][0]["blocks"][1]["panes"][0]["edges"].pop()
            problems, resolved = check_repo(doc, work)
            self.assertIsNotNone(resolved)
            self.assertEqual(problems, [])

            # Wide LR chains (>=5 ranks) also warn even in a single-pane figure.
            doc["sections"][0]["blocks"][1]["panes"][0]["direction"] = "LR"
            problems, resolved = check_repo(doc, work)
            self.assertIsNotNone(resolved)
            self.assertIn(
                "sections[0].blocks[1].panes[0].direction", problems_at(problems, "warning")
            )

    def test_unsupported_markdown_warnings(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            doc = {
                "version": 1,
                "title": "Markdown lints",
                "summary": {
                    "what": "Broken `code span and **unclosed",
                    "why": "Why.",
                    "how": "How.",
                },
                "sections": [
                    {
                        "id": "s",
                        "kicker": "1",
                        "title": "S",
                        "blocks": [
                            {"type": "prose", "md": "```cpp\nint x;\n```"},
                            {
                                "type": "prose",
                                "md": "### Heading\n\n| a | b |\n|---|---|\n| 1 | 2 |",
                            },
                            {
                                "type": "prose",
                                "md": "Supported list:\n1. **Item (`x`) with *em***\n2. Second",
                            },
                        ],
                    }
                ],
            }
            problems = check_source(doc, work)
            warns = [(p.path, p.message) for p in problems if p.severity == "warning"]
            self.assertIn(("summary.what", "unclosed backtick will render literally"), warns)
            self.assertIn(("summary.what", "unmatched '**' will render literally"), warns)
            self.assertIn(
                ("sections[0].blocks[0].md", "fenced code blocks are not rendered in markdown"),
                warns,
            )
            self.assertIn(
                ("sections[0].blocks[1].md", "markdown headings are not rendered"),
                warns,
            )
            self.assertIn(
                ("sections[0].blocks[1].md", "markdown tables are not rendered"),
                warns,
            )
            # Supported prose list with nested bold + code + italic produces zero warnings.
            self.assertFalse(any(p.path == "sections[0].blocks[2].md" for p in problems))

    def test_framed_diagram_pane_resolution_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            doc = {
                "version": 1,
                "title": "Stepped diagram",
                "summary": {"what": "Mutations.", "why": "Why.", "how": "How."},
                "sections": [
                    {
                        "id": "s",
                        "kicker": "1",
                        "title": "Steps",
                        "blocks": [
                            {
                                "type": "figure",
                                "id": "fig-steps",
                                "panes": [
                                    {
                                        "kind": "diagram",
                                        "label": "Heap",
                                        "frames": [
                                            {
                                                "label": "Before",
                                                "nodes": [
                                                    {"id": "a", "label": "A"},
                                                    {"id": "b", "label": "B"},
                                                ],
                                                "edges": [{"from": "a", "to": "b"}],
                                            },
                                            {
                                                "label": "After",
                                                "nodes": [
                                                    {"id": "b", "label": "B (root)"},
                                                    {"id": "c", "label": "C"},
                                                ],
                                                "edges": [{"from": "b", "to": "c"}],
                                            },
                                        ],
                                    }
                                ],
                                "notes": [
                                    {
                                        "text": "Initial.",
                                        "anchors": [{"pane": 0, "frame": 0, "node": "a"}],
                                    },
                                    {
                                        "text": "Mutated.",
                                        "anchors": [{"frame": 1, "node": "c"}],
                                    },
                                ],
                            }
                        ],
                    }
                ],
            }
            problems, resolved = check_repo(doc, work)
            self.assertEqual(problems, [])
            self.assertEqual(
                resolved["sections"][0]["blocks"][0]["notes"][1]["anchors"][0],
                {"pane": 0, "frame": 1, "node": "c"},
            )
            rendered = text.render(resolved)
            self.assertIn("-- frame 0: Before", rendered)
            self.assertIn("-- frame 1: After", rendered)
            self.assertIn("pane 0[1]:c", rendered)
            self.assertIn("diagram (2 frames)", text.render(resolved, summary=True))

            # Reject mixing nodes and frames, out-of-range frame, and unknown node in frame.
            bad_mix = copy.deepcopy(doc)
            bad_mix["sections"][0]["blocks"][0]["panes"][0]["nodes"] = [{"id": "x", "label": "X"}]
            self.assertIn(
                "sections[0].blocks[0].panes[0]", problems_at(check_source(bad_mix, work))
            )

            bad_frame = copy.deepcopy(doc)
            bad_frame["sections"][0]["blocks"][0]["notes"][0]["anchors"][0]["frame"] = 5
            self.assertIn(
                "sections[0].blocks[0].notes[0].anchors[0].frame",
                problems_at(check_source(bad_frame, work)),
            )

            bad_node = copy.deepcopy(doc)
            bad_node["sections"][0]["blocks"][0]["notes"][0]["anchors"][0]["node"] = "c"
            self.assertIn(
                "sections[0].blocks[0].notes[0].anchors[0].node",
                problems_at(check_source(bad_node, work)),
            )

    def test_headless_layout_balance_warnings(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            (work / "captures").mkdir()
            (work / "captures/short.txt").write_text("a\nb\nc\n", encoding="utf-8")
            (work / "captures/long.txt").write_text(
                "\n".join(f"line {i}" for i in range(1, 61)) + "\n", encoding="utf-8"
            )
            doc = {
                "version": 1,
                "title": "Layout hints",
                "summary": {"what": "Check balance.", "why": "Why.", "how": "How."},
                "captures": {
                    "captures/short.txt": {},
                    "captures/long.txt": {},
                },
                "sections": [
                    {
                        "id": "s",
                        "kicker": "1",
                        "title": "S",
                        "blocks": [
                            {
                                "type": "figure",
                                "id": "fig-wide-lr",
                                "panes": [
                                    {
                                        "kind": "diagram",
                                        "direction": "LR",
                                        "nodes": [
                                            {"id": "a", "label": "A"},
                                            {"id": "b", "label": "B"},
                                            {"id": "c", "label": "C"},
                                            {"id": "d", "label": "D"},
                                            {"id": "orphan", "label": "Orphan"},
                                        ],
                                        "edges": [
                                            {"from": "a", "to": "b"},
                                            {"from": "b", "to": "c"},
                                            {"from": "c", "to": "d"},
                                        ],
                                    },
                                    {
                                        "kind": "capture",
                                        "file": "captures/short.txt",
                                        "ranges": [[1, 3]],
                                    },
                                ],
                            },
                            {
                                "type": "figure",
                                "id": "fig-lopsided",
                                "panes": [
                                    {
                                        "kind": "capture",
                                        "file": "captures/short.txt",
                                        "ranges": [[1, 3]],
                                    },
                                    {
                                        "kind": "capture",
                                        "file": "captures/long.txt",
                                        "ranges": [[1, 55]],
                                    },
                                ],
                            },
                        ],
                    }
                ],
            }
            problems, resolved = check_repo(doc, work)
            self.assertIsNotNone(resolved)
            warns = problems_at(problems, "warning")
            self.assertIn("sections[0].blocks[0].panes[0].direction", warns)
            self.assertIn("sections[0].blocks[0].panes[0].nodes", warns)
            self.assertIn("sections[0].blocks[1].panes", warns)

            # Fixing layout to stack and removing orphan clears all three warnings.
            doc["sections"][0]["blocks"][0]["layout"] = "stack"
            doc["sections"][0]["blocks"][0]["panes"][0]["nodes"].pop()
            doc["sections"][0]["blocks"][1]["layout"] = "stack"
            problems, resolved = check_repo(doc, work)
            self.assertIsNotNone(resolved)
            self.assertEqual(problems, [])

    def test_table_block_validation_and_rendering(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            cap = work / "captures" / "out.txt"
            cap.parent.mkdir()
            cap.write_text("ok\n", encoding="utf-8")
            doc = {
                "version": 1,
                "title": "Table test",
                "summary": {
                    "what": "Checks table validation and plain-text rendering.",
                    "why": "Why.",
                    "how": "How.",
                },
                "captures": {"captures/out.txt": {}},
                "sections": [
                    {
                        "id": "s",
                        "kicker": "1",
                        "title": "Traffic",
                        "blocks": [
                            {
                                "type": "figure",
                                "id": "fig-out",
                                "panes": [
                                    {
                                        "kind": "capture",
                                        "file": "captures/out.txt",
                                        "ranges": [[1]],
                                    }
                                ],
                            },
                            {
                                "type": "table",
                                "title": "Proxy effects",
                                "caption": "Allowed vs forbidden traffic.",
                                "see": "fig-out",
                                "columns": ["Request", "Result"],
                                "rows": [
                                    {
                                        "cells": ["`GET /api/docs`", "200 forwarded"],
                                        "tone": "good",
                                        "see": "fig-out",
                                    },
                                    {
                                        "cells": ["`CONNECT evil:443`", "400 refused"],
                                        "tone": "bad",
                                    },
                                ],
                            },
                        ],
                    }
                ],
            }
            problems, resolved = check_repo(doc, work)
            self.assertIsNotNone(resolved)
            self.assertEqual(problems, [])
            rendered = text.render(resolved)
            self.assertIn("[table] Proxy effects  -> #fig-out", rendered)
            self.assertIn("`GET /api/docs`", rendered)
            self.assertIn("[good]  -> #fig-out", rendered)
            self.assertIn(
                "table: Proxy effects (2 cols, 2 rows)", text.render(resolved, summary=True)
            )

            # Mismatched cell count and unknown see target are errors.
            bad = json.loads(json.dumps(doc))
            bad["sections"][0]["blocks"][1]["rows"][0]["cells"].append("extra")
            bad["sections"][0]["blocks"][1]["rows"][1]["see"] = "no-such-fig"
            errs = problems_at(check_source(bad, work), "error")
            self.assertIn("sections[0].blocks[1].rows[0].cells", errs)
            self.assertIn("sections[0].blocks[1].rows[1].see", errs)

            # Markdown in caption or unclosed backtick in cell warns.
            warn_doc = json.loads(json.dumps(doc))
            warn_doc["sections"][0]["blocks"][1]["caption"] = "Uses `backticks`"
            warn_doc["sections"][0]["blocks"][1]["rows"][0]["cells"][0] = "`unclosed"
            warns = problems_at(check_source(warn_doc, work), "warning")
            self.assertIn("sections[0].blocks[1].caption", warns)
            self.assertIn("sections[0].blocks[1].rows[0].cells[0]", warns)


if __name__ == "__main__":
    unittest.main()
