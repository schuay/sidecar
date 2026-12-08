# SPDX-License-Identifier: MIT

"""A small git repository with known changes, and documents that refer to
it."""

import json
import subprocess
from pathlib import Path

A_CC_BEFORE = "int a() {\n  return 1;\n}\n\nint b() {\n  return 2;\n}\n"
# Line 1 changes only in whitespace, line 2 is replaced, line 7 is added.
A_CC = "int  a() {\n  return 10;\n}\n\nint b() {\n  return 2;\n  // two\n}\n"
A_CC_LATER = A_CC.replace("return 10;", "return 11;")


def git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=Test",
            "-c",
            "user.email=tester@example.org",
            "-c",
            "commit.gpgsign=false",
            *args,
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    return result.stdout.strip()


def make_repo(root: Path) -> dict:
    """Create the repository. Returns the commits: `before` (root), `change`
    (the change under review) and `later` (a newer patchset)."""
    root.mkdir(parents=True, exist_ok=True)
    git(root, "init", "-q")
    (root / "src").mkdir()
    (root / "src/a.cc").write_text(A_CC_BEFORE)
    (root / "src/same.h").write_text("#define X 1\n#define X 1\n")
    # Names that git would read as pathspecs or that need quoting in a URL.
    (root / "x[12].txt").write_text("one\n")
    (root / "x1.txt").write_text("a\nb\n")
    (root / "tail.txt").write_text("keep\ndrop 1\ndrop 2\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "Initial")
    before = git(root, "rev-parse", "HEAD")

    (root / "src/a.cc").write_text(A_CC)
    (root / "test").mkdir()
    (root / "test/t.js").write_text("assertEquals(1, 1);\n")
    (root / "data.bin").write_bytes(b"\x00\x01\x02")
    (root / "src/crlf.txt").write_bytes(b"one\r\ntwo\r\n")
    (root / "x1.txt").write_text("z\nb\n")
    (root / "tail.txt").write_text("keep\n")
    (root / "a b#c.txt").write_text("spaced\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "[maglev][arm64] Change things")
    change = git(root, "rev-parse", "HEAD")

    (root / "src/a.cc").write_text(A_CC_LATER)
    git(root, "commit", "-q", "-am", "Later")
    later = git(root, "rev-parse", "HEAD")
    git(root, "checkout", "-q", change)
    return {"before": before, "change": change, "later": later}


def document(commit: str, repo: Path | None = None, blocks: list | None = None) -> dict:
    anchor: dict = {
        "commit": commit,
        "gerrit": {
            "host": "review.example.org",
            "project": "v8/v8",
            "number": 123,
            "patchset": 2,
        },
    }
    if repo is not None:
        anchor["root"] = str(repo)
    if blocks is None:
        blocks = [
            {
                "type": "figure",
                "id": "fig-a",
                "panes": [
                    {
                        "kind": "source",
                        "path": "src/a.cc",
                        "removed": True,
                        "ranges": [["int  a()", "^}"], ["int b()", 8]],
                    },
                    {"kind": "source", "path": "test/t.js", "ranges": [[1, 1]]},
                ],
                "notes": [
                    {
                        "text": "The new value.",
                        "status": "unverified",
                        "anchors": [{"pane": 0, "from": "return 10"}],
                    }
                ],
            }
        ]
    return {
        "version": 1,
        "title": "Change things",
        "summary": {"what": "What and why.", "why": "Why.", "how": "How."},
        "anchor": anchor,
        "files": {
            "src/a.cc": {"role": "core", "note": "The change."},
            "test/t.js": {"role": "test", "note": "The test."},
            "a b#c.txt": {"role": "mechanical", "note": "A path to quote."},
            "data.bin": {"role": "mechanical", "note": "A binary file."},
            "src/crlf.txt": {"role": "mechanical", "note": "CRLF line ends."},
            "tail.txt": {"role": "mechanical", "note": "No final newline."},
            "x1.txt": {"role": "mechanical", "note": "A short name."},
        },
        "sections": [{"id": "one", "kicker": "Part 1", "title": "One", "blocks": blocks}],
    }


def write(directory: Path, doc: dict) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "walkthrough.json"
    path.write_text(json.dumps(doc, indent=2))
    return path
