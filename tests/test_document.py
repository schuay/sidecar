# Copyright 2026 The explain developers
# SPDX-License-Identifier: MIT

"""Tests of the schema, the checks and resolving against a git repository."""

import copy
import json
import tempfile
import unittest
from pathlib import Path

from helpers import document, make_repo

from explain.document.check import BUDGETS, check_repo, check_source, errors
from explain.document.resolve import ResolveError, resolve
from explain.document.schema import RESOLVED, SOURCE, json_schema, validate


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
        doc["change"]["number"] = "123"
        doc["title"] = "x" * 201
        figure = doc["sections"][0]["blocks"][0]
        figure["panes"] *= 2
        figure["notes"][0]["status"] = "proven"
        figure["notes"][0]["anchors"][0]["from"] = 0
        found = problems_at(check_source(doc, Path()))
        self.assertEqual(found["change.number"].message, "expected a non-negative integer")
        self.assertEqual(found["title"].message, "longer than 200 characters")
        self.assertIn("expected 1 to 3 items", found["sections[0].blocks[0].panes"].message)
        self.assertIn("'verified'", found["sections[0].blocks[0].notes[0].status"].message)
        self.assertIn(
            "line number or text", found["sections[0].blocks[0].notes[0].anchors[0].from"].message
        )

    def test_missing_fields(self):
        doc = document("abc")
        del doc["lede"]
        del doc["change"]["commit"]
        found = problems_at(check_source(doc, Path()))
        self.assertEqual(found["lede"].message, "missing")
        self.assertEqual(found["change.commit"].message, "missing")

    def test_asides_do_not_nest(self):
        inner = {"type": "aside", "title": "inner", "blocks": []}
        doc = document("abc", blocks=[{"type": "aside", "title": "outer", "blocks": [inner]}])
        found = problems_at(check_source(doc, Path()))
        self.assertIn("sections[0].blocks[0].blocks[0].type", found)

    def test_links_must_be_https(self):
        problems = []
        resolved = {"kind": "source", "link": "javascript:alert(1)"}
        validate(RESOLVED, {"title": "t", "change": {"link": resolved["link"]}}, "", problems)
        self.assertIn("change.link", problems_at(problems))

    def test_json_schema_export(self):
        exported = json_schema(SOURCE)
        self.assertEqual(exported["type"], "object")
        self.assertFalse(exported["additionalProperties"])
        self.assertEqual(sorted(exported["required"]), ["change", "lede", "sections", "title"])
        block = exported["properties"]["sections"]["items"]["properties"]["blocks"]["items"]
        kinds = [variant["properties"]["type"]["const"] for variant in block["oneOf"]]
        self.assertEqual(sorted(kinds), ["aside", "figure", "prose", "risks", "skim"])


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

    def test_links_between_parts(self):
        doc = document("abc")
        doc["parts"] = [{"n": "1", "title": "t", "text": "x", "to": "fig-b"}]
        risks = {"level": "high", "title": "t", "md": "m", "see": "nowhere"}
        doc["sections"][0]["blocks"].append({"type": "risks", "items": [risks]})
        found = problems_at(check_source(doc, Path()))
        self.assertEqual(found["parts[0].to"].hint, "did you mean 'fig-a'?")
        self.assertIn("sections[0].blocks[1].items[0].see", found)

    def test_anchor_pane_index(self):
        doc = document("abc")
        doc["sections"][0]["blocks"][0]["notes"][0]["anchors"][0]["pane"] = 2
        found = problems_at(check_source(doc, Path()))
        path = "sections[0].blocks[0].notes[0].anchors[0].pane"
        self.assertEqual(found[path].message, "no pane 2; the figure has 2")


class StyleTest(unittest.TestCase):
    def test_budgets_and_placeholders(self):
        doc = document("abc")
        doc["lede"] = "TODO: later"
        note = doc["sections"][0]["blocks"][0]["notes"][0]
        note["text"] = "x" * (BUDGETS["note"] + 1)
        doc["sections"][0]["blocks"][0]["notes"].append({"text": "unanchored"})
        doc["sections"][0]["blocks"].append(
            {"type": "risks", "items": [{"level": "low", "title": "t", "md": "m"}]}
        )
        problems = check_source(doc, Path())
        self.assertEqual(errors(problems), [])
        found = problems_at(problems, "warning")
        self.assertEqual(found["lede"].message, "placeholder text")
        self.assertIn("the budget is", found["sections[0].blocks[0].notes[0].text"].message)
        self.assertEqual(found["sections[0].blocks[0].notes[1]"].message, "no anchors")
        self.assertEqual(found["sections[0].blocks[1].items[0]"].message, "no evidence link")


class CaptureCheckTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.base = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def doc_with_capture(self, name):
        pane = {"kind": "capture", "file": name, "ranges": [[1, 1]]}
        return document("abc", blocks=[{"type": "figure", "id": "f", "panes": [pane]}])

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
        self.assertNotIn("repo", resolved["change"])
        self.assertEqual(resolved["change"]["link"], "https://review.example.org/c/v8/v8/+/123")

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

    def test_ambiguous_anchor_warns(self):
        pane = {"kind": "source", "path": "src/same.h", "ranges": [[1, 2]]}
        notes = [{"text": "n", "anchors": [{"pane": 0, "from": "#define X"}]}]
        problems, resolved = self.check(
            document(self.commits["change"], blocks=[self.figure(pane, notes)])
        )
        self.assertIsNotNone(resolved)
        warning = problems_at(problems, "warning")["sections[0].blocks[0].notes[0].anchors[0].from"]
        self.assertIn("matches lines 1, 2; using 1", warning.message)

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
        self.assertIn("not found", problems_at(problems)["change.commit"].message)
        pane = {"kind": "source", "path": "src/missing.cc", "ranges": [[1, 1]]}
        problems, _ = self.check(document(self.commits["change"], blocks=[self.figure(pane)]))
        self.assertIn("sections[0].blocks[0].panes[0].path", problems_at(problems))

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


if __name__ == "__main__":
    unittest.main()
