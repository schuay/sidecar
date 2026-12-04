# Copyright 2026 The explain developers
# SPDX-License-Identifier: MIT

"""Resolve a walkthrough document against the change it describes.

The document holds references only: file paths, line landmarks, captured
output files. Resolving reads the referenced text from git and from capture
files, so no code or output is ever authored by hand. A landmark that no
longer matches is an error.

Problem paths use the document's structure, e.g.
`sections[1].blocks[2].panes[0].ranges[0][1]`.
"""

from __future__ import annotations

import difflib
import re
import subprocess
from pathlib import Path
from urllib.parse import quote

from ..errors import ExplainError
from .schema import Problem

HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
LANG_BY_SUFFIX = {
    ".cc": "cpp",
    ".cpp": "cpp",
    ".h": "cpp",
    ".js": "js",
    ".mjs": "js",
    ".graph": "maglev",
}
# How much of a missing landmark must appear, in order, in a line for that
# line to be suggested instead.
CLOSE_MATCH = 0.8


class ResolveError(ExplainError):
    """A reference does not resolve. `path` locates it in the document."""

    def __init__(self, message: str, hint: str = "", path: str = ""):
        super().__init__(f"{path}: {message}" if path else message, hint)
        self.path = path
        self.detail = message

    def problem(self) -> Problem:
        return Problem("error", self.path, self.detail, self.hint)


def git(repo: str, *args: str) -> str:
    try:
        # Paths are file names, not patterns: x[12].txt must not match x1.txt.
        result = subprocess.run(
            ["git", "--literal-pathspecs", "-C", repo, *args], capture_output=True, check=False
        )
    except OSError as e:
        raise ResolveError(f"cannot run git: {e}") from None
    if result.returncode != 0:
        stderr = result.stderr.decode(errors="replace").strip()
        raise ResolveError(f"git {' '.join(args)} failed: {stderr}")
    return result.stdout.decode("utf-8", errors="replace")


def split_lines(text: str) -> list[str]:
    """Split text into lines numbered as git and Gerrit number them: a final
    newline does not start another line, and CRLF counts as one break."""
    lines = text.split("\n")
    if lines[-1] == "":
        lines.pop()
    return [line.removesuffix("\r") for line in lines]


class Change:
    def __init__(self, spec: dict, repo: str | None = None):
        self.spec = spec
        self.repo = str(repo or spec.get("repo") or "")
        if not self.repo:
            raise ResolveError("no repository", "pass --repo or set it", "change.repo")
        self.commit = spec["commit"]
        try:
            git(self.repo, "rev-parse", "--verify", "--quiet", f"{self.commit}^{{commit}}")
        except ResolveError:
            raise ResolveError(
                f"commit {self.commit} not found in {self.repo}",
                "fetch the patchset into this checkout",
                "change.commit",
            ) from None
        self._files: dict[str, list[str]] = {}
        self._edits: dict[str, tuple[set[int], dict[int, list[str]]]] = {}

    def file(self, path: str) -> list[str]:
        if path not in self._files:
            self._files[path] = split_lines(git(self.repo, "show", f"{self.commit}:{path}"))
        return self._files[path]

    def edits(self, path: str) -> tuple[set[int], dict[int, list[str]]]:
        """Return the lines the change adds to `path` and the lines it
        removes, keyed by the new line they precede. Whitespace-only edits
        do not count, so that reindented code is not marked."""
        if path in self._edits:
            return self._edits[path]
        diff = git(
            self.repo,
            "diff-tree",
            "-r",
            "-p",
            "-U0",
            "-w",
            "--no-renames",
            "--no-commit-id",
            "--root",
            self.commit,
            "--",
            path,
        )
        added: set[int] = set()
        removed: dict[int, list[str]] = {}
        before = None
        for line in diff.split("\n"):
            m = HUNK_RE.match(line)
            if m:
                start = int(m.group(1))
                count = int(m.group(2) or "1")
                added.update(range(start, start + count))
                # A hunk that only removes lines reports the line before them.
                before = start if count else start + 1
            elif before is not None and line.startswith("-"):
                removed.setdefault(before, []).append(line[1:])
        self._edits[path] = (added, removed)
        return self._edits[path]

    def numstat(self) -> list[dict]:
        out = git(
            self.repo,
            "diff-tree",
            "-r",
            "-z",
            "--numstat",
            "--no-renames",
            "--no-commit-id",
            "--root",
            self.commit,
        )
        stats = []
        for record in out.split("\0"):
            if not record:
                continue
            added, removed, path = record.split("\t", 2)
            # Binary files report "-" for both counts.
            stats.append(
                {
                    "path": path,
                    "added": int(added) if added.isdecimal() else 0,
                    "removed": int(removed) if removed.isdecimal() else 0,
                }
            )
        return stats

    def link(self, path: str = "", line: int | None = None) -> str:
        spec = self.spec
        url = f"https://{spec['host']}/c/{spec['project']}/+/{spec['number']}"
        if path:
            url += f"/{spec['patchset']}/{quote(path)}"
        return f"{url}#{line}" if line else url


def matches(text: str, landmark: str) -> bool:
    if landmark.startswith("^"):
        return text.startswith(landmark[1:])
    return landmark in text


def closest(candidates, landmark: str) -> str:
    """Return a hint naming the (number, text) candidate that most resembles
    a landmark that was not found."""
    needle = landmark.removeprefix("^").strip()
    if not needle:
        return ""
    best, best_text, best_score = None, "", CLOSE_MATCH
    for n, line in candidates:
        if not line.strip():
            continue
        blocks = difflib.SequenceMatcher(None, needle, line, autojunk=False).get_matching_blocks()
        score = sum(b.size for b in blocks) / len(needle)
        if score > best_score:
            best, best_text, best_score = n, line, score
    if best is None:
        return ""
    return f"closest is line {best}: {best_text.strip()[:100]!r}"


def removed_line_hint(pane: dict, landmark: str) -> str:
    """Return a hint if `landmark` matches a removed line in a resolved pane.
    Removed lines have no line number, so anchors cannot point at them."""
    for segment in pane["segments"]:
        matched = False
        for row in segment["rows"]:
            if row["t"] == "del":
                matched = matched or matches(row["text"], landmark)
            elif matched:
                return (
                    "it matches a removed line, which cannot be anchored; anchor line "
                    f"{row['n']}, which the removed lines precede"
                )
    return ""


def closest_line(lines: list[str], landmark: str, lo: int, hi: int) -> str:
    """Return a hint for a landmark that was not found in lines [lo, hi]."""
    for n in range(1, lo):
        if matches(lines[n - 1], landmark):
            return (
                f"it is at line {n}, before the search start {lo}; ranges must be in "
                "file order, and an end is searched from its start"
            )
    return closest(((n, lines[n - 1]) for n in range(lo, hi + 1)), landmark)


class _Resolver:
    """Resolves one document. With `collect`, errors are recorded and the
    walk goes on; otherwise the first error is raised."""

    def __init__(self, change: Change, base: Path, collect: bool):
        self.change = change
        self.base = base
        self.collect = collect
        self.problems: list[Problem] = []

    def fail(self, error: ResolveError) -> None:
        if not self.collect:
            raise error
        self.problems.append(error.problem())

    def warn(self, path: str, message: str, hint: str = "") -> None:
        if self.collect:
            self.problems.append(Problem("warning", path, message, hint))

    def locate(self, lines: list[str], landmark, lo: int, path: str) -> int:
        hi = len(lines)
        if isinstance(landmark, int):
            if not lo <= landmark <= hi:
                raise ResolveError(f"line {landmark} is outside {lo}-{hi}", path=path)
            return landmark
        for n in range(lo, hi + 1):
            if matches(lines[n - 1], landmark):
                return n
        raise ResolveError(
            f"{landmark!r} not found in lines {lo}-{hi}",
            closest_line(lines, landmark, lo, hi),
            path,
        )

    def ranges(self, lines: list[str], ranges: list, path: str) -> list[tuple[int, int]]:
        resolved = []
        cursor = 1
        for i, (start_spec, end_spec) in enumerate(ranges):
            start = self.locate(lines, start_spec, cursor, f"{path}[{i}][0]")
            end = self.locate(lines, end_spec, start, f"{path}[{i}][1]")
            resolved.append((start, end))
            cursor = end + 1
        return resolved

    def pane(self, pane: dict, path: str) -> dict:
        change = self.change
        if pane["kind"] == "source":
            name = pane["path"]
            try:
                lines = change.file(name)
            except ResolveError as e:
                raise ResolveError(e.detail, "check the path", f"{path}.path") from None
            added, removed = change.edits(name)
        else:
            name = pane["file"]
            try:
                text = capture_path(self.base, name).read_text(encoding="utf-8", errors="replace")
            except FileNotFoundError:
                raise ResolveError("capture file not found", path=f"{path}.file") from None
            lines = split_lines(text)
            added, removed = set(), {}

        segments = []
        for start, end in self.ranges(lines, pane["ranges"], f"{path}.ranges"):
            rows = []
            for n in range(start, end + 1):
                if pane.get("removed") and n in removed:
                    rows.extend({"t": "del", "text": text} for text in removed[n])
                rows.append({"n": n, "t": "add" if n in added else "ctx", "text": lines[n - 1]})
            # Lines removed from the end of the file precede no line; show
            # them after the last one.
            if pane.get("removed") and end == len(lines) and end + 1 in removed:
                rows.extend({"t": "del", "text": text} for text in removed[end + 1])
            segments.append({"start": start, "end": end, "rows": rows})

        resolved = {
            "kind": pane["kind"],
            "path": name,
            "lang": pane.get("lang") or LANG_BY_SUFFIX.get(Path(name).suffix, ""),
            "segments": segments,
        }
        for key in ("label", "command"):
            if key in pane:
                resolved[key] = pane[key]
        if pane["kind"] == "source":
            resolved["rev"] = f"PS{change.spec['patchset']}"
            resolved["link"] = change.link(name, segments[0]["start"])
        return resolved

    def anchor(self, pane: dict, anchor: dict, path: str) -> dict:
        """Resolve a note anchor to a line range inside a resolved pane."""
        numbered = [
            (row["n"], row["text"])
            for segment in pane["segments"]
            for row in segment["rows"]
            if "n" in row
        ]

        def find(landmark, after: int, where: str) -> int:
            hits = [
                n
                for n, text in numbered
                if n >= after
                and (n == landmark if isinstance(landmark, int) else matches(text, landmark))
            ]
            if not hits:
                if isinstance(landmark, int):
                    shown = ", ".join(f"{s['start']}-{s['end']}" for s in pane["segments"])
                    hint = f"the pane shows lines {shown}"
                else:
                    hint = removed_line_hint(pane, landmark) or closest(
                        ((n, t) for n, t in numbered if n >= after), landmark
                    )
                raise ResolveError(f"{landmark!r} not found in the pane", hint, where)
            if len(hits) > 1 and where.endswith(".from"):
                self.warn(
                    where,
                    f"{landmark!r} matches lines {', '.join(map(str, hits))}; using {hits[0]}",
                    "make the text specific to one line",
                )
            return hits[0]

        start = find(anchor["from"], 0, f"{path}.from")
        end = find(anchor["to"], start, f"{path}.to") if "to" in anchor else start
        return {"pane": anchor["pane"], "start": start, "end": end}

    def figure(self, block: dict, path: str) -> dict | None:
        panes = []
        for i, pane in enumerate(block["panes"]):
            try:
                panes.append(self.pane(pane, f"{path}.panes[{i}]"))
            except ResolveError as e:
                self.fail(e)
                panes.append(None)
        notes = []
        for i, note in enumerate(block.get("notes", [])):
            anchors = []
            for j, anchor in enumerate(note.get("anchors", [])):
                where = f"{path}.notes[{i}].anchors[{j}]"
                index = anchor["pane"]
                if not 0 <= index < len(panes):
                    self.fail(ResolveError(f"no pane {index}", path=f"{where}.pane"))
                elif panes[index] is not None:
                    try:
                        anchors.append(self.anchor(panes[index], anchor, where))
                    except ResolveError as e:
                        self.fail(e)
            notes.append({**note, "anchors": anchors})
        if any(pane is None for pane in panes):
            return None
        return {**block, "panes": panes, "notes": notes}

    def block(self, block: dict, path: str) -> dict | None:
        if block["type"] == "figure":
            return self.figure(block, path)
        if block["type"] == "aside":
            return {
                **block,
                "blocks": [
                    self.block(b, f"{path}.blocks[{i}]") for i, b in enumerate(block["blocks"])
                ],
            }
        return block

    def document(self, doc: dict) -> dict:
        change = self.change
        stats = change.numstat()
        roles = doc.get("files", {})
        changed = {stat["path"] for stat in stats}
        for name in roles:
            if name not in changed:
                self.warn(f"files[{name!r}]", "not part of the change", "check the path")
        files = [
            {**stat, **roles.get(stat["path"], {}), "link": change.link(stat["path"])}
            for stat in stats
        ]
        sections = [
            {
                **section,
                "blocks": [
                    self.block(block, f"sections[{i}].blocks[{j}]")
                    for j, block in enumerate(section["blocks"])
                ],
            }
            for i, section in enumerate(doc["sections"])
        ]
        public_change = {k: v for k, v in doc["change"].items() if k != "repo"}
        public_change["link"] = change.link()
        return {**doc, "change": public_change, "files": files, "sections": sections}


def _change(doc: dict, base: Path, repo: str | None) -> Change:
    """Return the change to resolve against: in `repo`, else in change.repo,
    which is relative to the document's folder."""
    if not repo and doc["change"].get("repo"):
        repo = str(base / doc["change"]["repo"])
    return Change(doc["change"], repo)


def resolve(doc: dict, base: Path, repo: str | None = None) -> dict:
    """Resolve a document that has passed the source check. Raises
    ResolveError at the first reference that does not resolve."""
    return _Resolver(_change(doc, base, repo), base, collect=False).document(doc)


def diagnose(doc: dict, base: Path, repo: str | None = None) -> tuple[dict | None, list[Problem]]:
    """Resolve like `resolve`, but report every problem instead of stopping
    at the first. The resolved document is None if there were errors."""
    try:
        resolver = _Resolver(_change(doc, base, repo), base, collect=True)
    except ResolveError as e:
        return None, [e.problem()]
    resolved = resolver.document(doc)
    if any(p.severity == "error" for p in resolver.problems):
        return None, resolver.problems
    return resolved, resolver.problems


def capture_path(base: Path, name: str) -> Path:
    """Return the location of a capture file, which must lie under `base`."""
    target = (base / name).resolve()
    if not target.is_relative_to(base.resolve()):
        raise ResolveError(f"capture path escapes the document folder: {name}")
    return target


def iter_panes(doc: dict):
    """Yield (path, pane) for every pane in a source document."""

    def walk(blocks, path):
        for i, block in enumerate(blocks):
            where = f"{path}[{i}]"
            if block["type"] == "figure":
                for j, pane in enumerate(block["panes"]):
                    yield f"{where}.panes[{j}]", pane
            elif block["type"] == "aside":
                yield from walk(block["blocks"], f"{where}.blocks")

    for i, section in enumerate(doc["sections"]):
        yield from walk(section["blocks"], f"sections[{i}].blocks")


def collect_captures(doc: dict, base: Path) -> dict[str, str]:
    """Return the text of every capture file the document references."""
    return {
        pane["file"]: capture_path(base, pane["file"]).read_text(encoding="utf-8")
        for _, pane in iter_panes(doc)
        if pane["kind"] == "capture"
    }
