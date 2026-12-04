"""Resolve a walkthrough document against the change it describes.

The document holds references only: file paths, line landmarks, captured
output files. Resolving reads the referenced text from git and from capture
files, so no code or output is ever authored by hand. A landmark that no
longer matches is an error.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
LANG_BY_SUFFIX = {
    ".cc": "cpp",
    ".h": "cpp",
    ".js": "js",
    ".mjs": "js",
    ".graph": "maglev",
}


class ResolveError(Exception):
    pass


def git(repo: str, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", repo, *args], capture_output=True, text=True
    )
    if result.returncode != 0:
        raise ResolveError(f"git {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout


class Change:
    def __init__(self, spec: dict, base: Path, repo: str | None = None):
        self.spec = spec
        # Directory that capture file paths are relative to.
        self.base = base
        self.repo = repo or spec.get("repo")
        if not self.repo:
            raise ResolveError("no repository: pass --repo or set change.repo")
        self.commit = spec["commit"]
        self._files: dict[str, list[str]] = {}
        self._edits: dict[str, tuple[set[int], dict[int, list[str]]]] = {}

    def file(self, path: str) -> list[str]:
        if path not in self._files:
            text = git(self.repo, "show", f"{self.commit}:{path}")
            self._files[path] = text.split("\n")
        return self._files[path]

    def edits(self, path: str) -> tuple[set[int], dict[int, list[str]]]:
        """Return (added line numbers, removed lines keyed by the new-file
        line they precede). A file created by the change reports no edits."""
        if path in self._edits:
            return self._edits[path]
        added: set[int] = set()
        removed: dict[int, list[str]] = {}
        exists_before = (
            subprocess.run(
                ["git", "-C", self.repo, "cat-file", "-e",
                 f"{self.commit}^:{path}"],
                capture_output=True,
            ).returncode
            == 0
        )
        if exists_before:
            diff = git(self.repo, "diff", "-w", "-U0", f"{self.commit}^",
                       self.commit, "--", path)
            before = None
            for line in diff.split("\n"):
                m = HUNK_RE.match(line)
                if m:
                    start = int(m.group(3))
                    count = int(m.group(4) or "1")
                    added.update(range(start, start + count))
                    before = start if count else start + 1
                elif before is not None and line.startswith("-"):
                    removed.setdefault(before, []).append(line[1:])
        self._edits[path] = (added, removed)
        return self._edits[path]

    def numstat(self) -> list[dict]:
        out = git(self.repo, "show", "--numstat", "--format=", self.commit)
        stats = []
        for line in out.strip().split("\n"):
            add, rem, path = line.split("\t")
            stats.append(
                {"path": path, "added": int(add), "removed": int(rem)}
            )
        return stats

    def link(self, path: str, line: int | None = None) -> str:
        url = (
            f"https://{self.spec['host']}/c/{self.spec['project']}/+/"
            f"{self.spec['number']}/{self.spec['patchset']}/{path}"
        )
        return f"{url}#{line}" if line else url


def locate(lines: list[str], spec, lo: int, hi: int, what: str) -> int:
    """Resolve a landmark to a 1-based line number within [lo, hi].

    A landmark is a line number, or text that the line must contain. Text
    starting with '^' must match at the start of the line instead.
    """
    if isinstance(spec, int):
        if not lo <= spec <= hi:
            raise ResolveError(f"{what}: line {spec} outside {lo}-{hi}")
        return spec
    for n in range(lo, hi + 1):
        text = lines[n - 1]
        if text.startswith(spec[1:]) if spec.startswith("^") else spec in text:
            return n
    raise ResolveError(f"{what}: landmark {spec!r} not found in {lo}-{hi}")


def resolve_ranges(lines: list[str], ranges: list, what: str):
    resolved = []
    cursor = 1
    for start_spec, end_spec in ranges:
        start = locate(lines, start_spec, cursor, len(lines), what)
        end_lo = start if isinstance(end_spec, int) else start + 1
        end = locate(lines, end_spec, end_lo, len(lines), what)
        resolved.append((start, end))
        cursor = end + 1
    return resolved


def resolve_pane(change: Change, pane: dict, what: str) -> dict:
    kind = pane["kind"]
    if kind == "source":
        path = pane["path"]
        lines = change.file(path)
        added, removed = change.edits(path)
        origin = {"path": path, "rev": f"PS{change.spec['patchset']}"}
    elif kind == "capture":
        path = pane["file"]
        lines = capture_path(change.base, path).read_text().split("\n")
        added, removed = set(), {}
        origin = {"path": path, "command": pane.get("command")}
    else:
        raise ResolveError(f"{what}: unknown pane kind {kind!r}")

    segments = []
    for start, end in resolve_ranges(lines, pane["ranges"], what):
        rows = []
        for n in range(start, end + 1):
            if pane.get("removed") and n in removed:
                rows.extend({"t": "del", "text": text} for text in removed[n])
            rows.append(
                {
                    "n": n,
                    "t": "add" if n in added else "ctx",
                    "text": lines[n - 1],
                }
            )
        segments.append({"start": start, "end": end, "rows": rows})

    resolved = {
        "kind": kind,
        "label": pane.get("label"),
        "lang": pane.get("lang") or LANG_BY_SUFFIX.get(Path(path).suffix, ""),
        "segments": segments,
        **origin,
    }
    if kind == "source":
        resolved["link"] = change.link(path, segments[0]["start"])
    return resolved


def resolve_anchor(pane: dict, anchor: dict, what: str) -> dict:
    """Resolve a note anchor to a line range inside a resolved pane."""
    numbered = [
        (row["n"], row["text"])
        for seg in pane["segments"]
        for row in seg["rows"]
        if "n" in row
    ]

    def find(spec, after: int | None) -> int:
        for n, text in numbered:
            if after is not None and n < after:
                continue
            if isinstance(spec, int):
                if n == spec:
                    return n
            elif spec in text:
                return n
        raise ResolveError(f"{what}: anchor {spec!r} not found in pane")

    start = find(anchor["from"], None)
    end = find(anchor["to"], start) if "to" in anchor else start
    return {"pane": anchor["pane"], "start": start, "end": end}


def resolve_block(change: Change, block: dict, where: str) -> dict:
    kind = block["type"]
    if kind == "figure":
        what = f"{where}/{block['id']}"
        panes = [
            resolve_pane(change, pane, f"{what}/pane{i}")
            for i, pane in enumerate(block["panes"])
        ]
        notes = []
        for i, note in enumerate(block.get("notes", [])):
            anchors = [
                resolve_anchor(panes[a["pane"]], a, f"{what}/note{i + 1}")
                for a in note.get("anchors", [])
            ]
            notes.append({**note, "anchors": anchors})
        return {**block, "panes": panes, "notes": notes}
    if kind == "aside":
        return {
            **block,
            "blocks": [resolve_block(change, b, where) for b in block["blocks"]],
        }
    return block


def capture_path(base: Path, path: str) -> Path:
    """Return the location of a capture file, which must lie under `base`."""
    target = (base / path).resolve()
    if not target.is_relative_to(base.resolve()):
        raise ResolveError(f"capture path escapes the document folder: {path}")
    return target


def iter_panes(doc: dict):
    def walk(blocks):
        for block in blocks:
            if block["type"] == "figure":
                yield from block["panes"]
            elif block["type"] == "aside":
                yield from walk(block["blocks"])

    for section in doc["sections"]:
        yield from walk(section["blocks"])


def collect_captures(doc: dict, base: Path) -> dict[str, str]:
    """Return the text of every capture file the document references."""
    return {
        pane["file"]: capture_path(base, pane["file"]).read_text()
        for pane in iter_panes(doc)
        if pane["kind"] == "capture"
    }


def resolve(doc: dict, base: Path, repo: str | None = None) -> dict:
    change = Change(doc["change"], base, repo)
    roles = doc.get("files", {})
    files = [
        {**stat, **roles.get(stat["path"], {}), "link": change.link(stat["path"])}
        for stat in change.numstat()
    ]
    sections = [
        {
            **section,
            "blocks": [
                resolve_block(change, block, section["id"])
                for block in section["blocks"]
            ],
        }
        for section in doc["sections"]
    ]
    public_change = {k: v for k, v in doc["change"].items() if k != "repo"}
    public_change["link"] = (
        f"https://{doc['change']['host']}/c/{doc['change']['project']}/+/"
        f"{doc['change']['number']}"
    )
    return {
        **doc,
        "change": public_change,
        "files": files,
        "sections": sections,
    }
