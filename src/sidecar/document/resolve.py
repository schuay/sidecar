# Copyright 2026 The sidecar developers
# SPDX-License-Identifier: MIT

"""Resolve a walkthrough document against its anchor (git commit, diff range,
local directory, or captures only).

The source document holds references only: file paths, line landmarks, captured
output files. Resolving reads the referenced text from git, local files and
capture files, so no code or output is ever authored by hand. A landmark that
no longer matches is an error.

Problem paths use the document's structure, e.g.
`sections[1].blocks[2].panes[0].ranges[0][1]`.
"""

from __future__ import annotations

import difflib
import re
import shlex
import subprocess
from pathlib import Path
from urllib.parse import quote

from ..errors import Problem, SidecarError
from . import ansi
from .landmarks import NotFound, closest, find, matches
from .schema import MAX_GAP_CONTEXT, has_diff, walk_panes

HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")
LANG_BY_SUFFIX = {
    ".c": "cpp",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".cxx": "cpp",
    ".h": "cpp",
    ".hh": "cpp",
    ".hpp": "cpp",
    ".js": "js",
    ".mjs": "js",
    ".cjs": "js",
    ".ts": "ts",
    ".tsx": "ts",
    ".mts": "ts",
    ".py": "py",
    ".rs": "rs",
    ".go": "go",
    ".sh": "sh",
    ".bash": "sh",
    ".zsh": "sh",
    ".s": "asm",
    ".S": "asm",
    ".asm": "asm",
    ".graph": "maglev",
    ".ll": "ir",
    ".ir": "ir",
    ".mlir": "ir",
    ".diff": "diff",
    ".patch": "diff",
}
# Soft warning threshold for total rendered lines in a single pane.
PANE_LINE_BUDGET = 80


class ResolveError(SidecarError):
    """A reference does not resolve. `path` locates it in the document."""

    def __init__(self, message: str, hint: str = "", path: str = "", context: str = ""):
        super().__init__(f"{path}: {message}" if path else message, hint)
        self.path = path
        self.detail = message
        self.context = context

    def problem(self) -> Problem:
        return Problem("error", self.path, self.detail, self.hint, self.context)


def git(repo: str | Path, *args: str) -> str:
    try:
        # Paths are file names, not patterns: x[12].txt must not match x1.txt.
        result = subprocess.run(
            ["git", "--literal-pathspecs", "-C", str(repo), *args],
            capture_output=True,
            check=False,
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


def short(sha: str) -> str:
    return sha[:7]


def contained_path(root: Path, name: str, label: str, path: str = "") -> Path:
    """Resolve `name` under `root`, refusing anything that escapes `root`."""
    resolved_root = root.resolve()
    target = (resolved_root / name).resolve()
    if not target.is_relative_to(resolved_root):
        raise ResolveError(f"{label} escapes {resolved_root}: {name}", path=path)
    return target


def capture_path(base: Path, name: str) -> Path:
    """Return the location of a capture file, which must lie under `base`."""
    return contained_path(base, name, "capture path")


def _parse_diff_edits(diff: str) -> tuple[set[int], dict[int, list[str]]]:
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
    return added, removed


def _parse_numstat(out: str) -> list[dict]:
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


class SourceContext:
    """Resolves files, diffs, links and display metadata for a document's
    anchor: Gerrit CL, git commit/range, git snapshot, local files, or none."""

    def __init__(self, anchor: dict, base_dir: Path, repo: str | None = None):
        self.anchor = anchor
        self.base_dir = base_dir.resolve()
        # `repo` comes from the command line, `anchor.root` from the document.
        self.root: Path | None = None
        if repo:
            self.root = Path(repo).resolve()
        elif anchor.get("root"):
            self.root = (self.base_dir / anchor["root"]).resolve()
        self.commit: str | None = anchor.get("commit")
        self.base: str | None = anchor.get("base")
        self.gerrit: dict | None = anchor.get("gerrit")
        self.has_diff = has_diff(anchor)

        self._git_files: dict[tuple[str, str], list[str]] = {}
        self._local_files: dict[str, list[str]] = {}
        self._edits: dict[str, tuple[set[int], dict[int, list[str]]]] = {}
        self._resolved_revs: dict[str, str] = {}

        if self.commit:
            self._require_repo("anchor.root")
            self.commit_sha = self.resolve_commit(self.commit, "anchor.commit")
        else:
            self.commit_sha = None
        if self.base:
            self._require_repo("anchor.root")
            self.base_sha = self.resolve_commit(self.base, "anchor.base")
        else:
            self.base_sha = None

    def _require_repo(self, path: str) -> Path:
        if self.root is None:
            raise ResolveError("no repository", "pass --repo/--root or set anchor.root", path)
        return self.root

    def resolve_commit(self, rev: str, path: str) -> str:
        """Resolve `rev` to its canonical commit SHA, refusing option-like
        values so untrusted refs cannot pass flags to git."""
        if not rev or rev.startswith("-"):
            raise ResolveError(f"invalid git revision: {rev!r}", path=path)
        if rev in self._resolved_revs:
            return self._resolved_revs[rev]
        repo = self._require_repo(path)
        try:
            sha = git(
                repo, "rev-parse", "--verify", "--quiet", "--end-of-options", f"{rev}^{{commit}}"
            ).strip()
        except ResolveError:
            raise ResolveError(
                f"commit {rev} not found in {repo}",
                "fetch the commit into this checkout",
                path,
            ) from None
        self._resolved_revs[rev] = sha
        return sha

    def git_file(self, path: str, rev: str, where: str) -> list[str]:
        sha = self.resolve_commit(rev, where)
        key = (sha, path)
        if key not in self._git_files:
            repo = self._require_repo(where)
            self._git_files[key] = split_lines(git(repo, "show", f"{sha}:{path}"))
        return self._git_files[key]

    def local_file(self, path: str, where: str) -> list[str]:
        if path not in self._local_files:
            root = self.root or self.base_dir
            target = contained_path(root, path, "source path", where)
            try:
                text = target.read_text(encoding="utf-8", errors="replace")
            except FileNotFoundError:
                raise ResolveError(
                    f"source file not found: {path}", f"looked under {root}", where
                ) from None
            except OSError as e:
                raise ResolveError(f"cannot read {path}: {e}", path=where) from None
            self._local_files[path] = split_lines(text)
        return self._local_files[path]

    def edits(self, path: str) -> tuple[set[int], dict[int, list[str]]]:
        """Return lines added to `path` and lines removed (keyed by the new
        line they precede). Whitespace-only edits do not count."""
        if not self.has_diff or not self.commit_sha:
            return set(), {}
        if path in self._edits:
            return self._edits[path]
        repo = self._require_repo("anchor.root")
        if self.base_sha:
            diff = git(
                repo,
                "diff",
                "--no-ext-diff",
                "-U0",
                "-w",
                "--no-renames",
                self.base_sha,
                self.commit_sha,
                "--",
                path,
            )
        else:
            diff = git(
                repo,
                "diff-tree",
                "--no-ext-diff",
                "-r",
                "-p",
                "-U0",
                "-w",
                "--no-renames",
                "--no-commit-id",
                "--root",
                self.commit_sha,
                "--",
                path,
            )
        self._edits[path] = _parse_diff_edits(diff)
        return self._edits[path]

    def numstat(self) -> list[dict]:
        """Return changed files with line counts. Unlike `edits`, without -w:
        a file whose change is whitespace only is still part of the change."""
        if not self.has_diff or not self.commit_sha:
            return []
        repo = self._require_repo("anchor.root")
        if self.base_sha:
            out = git(
                repo,
                "diff",
                "--no-ext-diff",
                "-z",
                "--numstat",
                "--no-renames",
                self.base_sha,
                self.commit_sha,
            )
        else:
            out = git(
                repo,
                "diff-tree",
                "-r",
                "-z",
                "--numstat",
                "--no-renames",
                "--no-commit-id",
                "--root",
                self.commit_sha,
            )
        return _parse_numstat(out)

    def gerrit_link(self, path: str = "", line: int | None = None) -> str | None:
        if not self.gerrit:
            return None
        g = self.gerrit
        url = f"https://{g['host']}/c/{g['project']}/+/{g['number']}"
        if path:
            url += f"/{g['patchset']}/{quote(path)}"
        return f"{url}#{line}" if line else url

    def resolved_anchor(self) -> dict | None:
        """Flatten source anchor metadata into the Gerrit-free resolved form,
        with the commits the anchor resolved to."""
        out: dict = {}
        if self.commit_sha:
            out["commit"] = self.commit_sha
        if self.base_sha:
            out["base"] = self.base_sha
        if self.gerrit:
            out["label"] = f"CL {self.gerrit['number']} · PS{self.gerrit['patchset']}"
            link = self.gerrit_link()
            if link:
                out["link"] = link
        elif self.commit_sha and self.base_sha:
            out["label"] = f"{short(self.base_sha)}..{short(self.commit_sha)}"
        elif self.commit_sha:
            out["label"] = short(self.commit_sha)
        for key in ("component", "owner"):
            if key in self.anchor:
                out[key] = self.anchor[key]
        return out or None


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


def capture_lines(base: Path, file: str, path: str) -> list[tuple[str, list[dict]]]:
    """Return the lines of a capture file as text and colored runs."""
    try:
        text = capture_path(base, file).read_text(encoding="utf-8", errors="replace")
    except FileNotFoundError:
        raise ResolveError("capture file not found", path=f"{path}.file") from None
    return ansi.split(split_lines(text))


def pane_lines(ctx: SourceContext, base: Path, pane: dict, path: str) -> list[str]:
    """Return the text of the lines of the file a source or capture pane
    shows."""
    if pane["kind"] == "capture":
        return [text for text, _ in capture_lines(base, pane["file"], path)]
    rev = pane.get("rev") or ctx.commit
    if not rev:
        return ctx.local_file(pane["path"], f"{path}.path")
    try:
        return ctx.git_file(pane["path"], rev, f"{path}.rev" if "rev" in pane else f"{path}.path")
    except ResolveError as e:
        raise ResolveError(e.detail, e.hint or "check the path", e.path or f"{path}.path") from None


def _quote(arg: str) -> str:
    # Keep a leading ~ outside the quotes so that the shell expands it.
    if arg == "~":
        return arg
    if arg.startswith("~/"):
        return "~/" + shlex.quote(arg[2:])
    return shlex.quote(arg)


def shell_line(entry: dict) -> str:
    """Return the shell line that reproduces a capture, from its entry in the
    document's `captures`; empty for a file the author wrote."""
    if "command" not in entry:
        return ""
    line = " ".join(_quote(arg) for arg in entry["command"])
    if "cwd" in entry:
        line = f"cd {_quote(entry['cwd'])} && {line}"
    return line


def _shown(pane: dict) -> list[tuple[int, str]]:
    """The numbered lines a resolved pane shows; removed lines have none."""
    return [(row["n"], row["text"]) for s in pane["segments"] for row in s["rows"] if "n" in row]


def _mark_compare(left: dict, right: dict) -> None:
    """Mark line-level differences between two side-by-side panes (before/after).
    Preserves line numbers so note anchors continue to work on both panes."""
    if "segments" not in left or "segments" not in right:
        return
    left_rows = [row for s in left["segments"] for row in s["rows"] if "n" in row]
    right_rows = [row for s in right["segments"] for row in s["rows"] if "n" in row]
    matcher = difflib.SequenceMatcher(
        None,
        [r["text"] for r in left_rows],
        [r["text"] for r in right_rows],
        autojunk=False,
    )
    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag in ("delete", "replace"):
            for r in left_rows[i1:i2]:
                r["t"] = "del"
        if tag in ("insert", "replace"):
            for r in right_rows[j1:j2]:
                r["t"] = "add"
        if tag == "equal":
            for r in left_rows[i1:i2]:
                r["t"] = "ctx"
            for r in right_rows[j1:j2]:
                r["t"] = "ctx"


def _pane_of(panes: list[dict], landmark, path: str, fig_id: str) -> int:
    """Return the index of the one pane among `panes` that shows a line
    `landmark` names."""
    hits = []
    for i, pane in enumerate(panes):
        if pane["kind"] == "diagram":
            continue
        try:
            find(_shown(pane), landmark, 0)
        except NotFound:
            continue
        hits.append(i)
    context = f"#{fig_id}" if fig_id else ""
    if not hits:
        raise ResolveError(
            f"{landmark!r} not found in any pane",
            "check the text, or set 'pane'",
            f"{path}.from",
            context,
        )
    if len(hits) > 1:
        raise ResolveError(
            f"{landmark!r} is found in panes {', '.join(map(str, hits))}",
            "set 'pane' to say which",
            f"{path}.from",
            context,
        )
    return hits[0]


def _diagram_has_node(pane: dict, node_id: str, frame: int | None) -> bool:
    if "frames" in pane:
        fidx = 0 if frame is None else frame
        if not 0 <= fidx < len(pane["frames"]):
            return False
        return any(n["id"] == node_id for n in pane["frames"][fidx]["nodes"])
    if frame is not None:
        return False
    return any(n["id"] == node_id for n in pane["nodes"])


def _diagram_pane_of(
    panes: list[dict], node_id: str, frame: int | None, path: str, fig_id: str
) -> int:
    """Return the index of the one diagram pane among `panes` containing `node_id`."""
    hits = [
        i
        for i, pane in enumerate(panes)
        if pane["kind"] == "diagram" and _diagram_has_node(pane, node_id, frame)
    ]
    context = f"#{fig_id}" if fig_id else ""
    if not hits:
        raise ResolveError(
            f"node {node_id!r} not found in any diagram pane",
            "check the node id (and frame), or set 'pane'",
            f"{path}.node",
            context,
        )
    if len(hits) > 1:
        raise ResolveError(
            f"node {node_id!r} is found in diagram panes {', '.join(map(str, hits))}",
            "set 'pane' to say which",
            f"{path}.node",
            context,
        )
    return hits[0]


def _numbered(lines: list[str]) -> list[tuple[int, str]]:
    return list(enumerate(lines, 1))


def _ambiguous_text(landmark, found) -> bool:
    """Whether a single text names one of several lines it matches. A list
    states which occurrence it means, and a line number is exact."""
    return isinstance(landmark, str) and len(found.candidates) > 1


def _ambiguous(landmark: str, found) -> tuple[str, str]:
    """The message and hint for a text that matches several lines."""
    shown = ", ".join(map(str, found.candidates[:5]))
    if len(found.candidates) > 5:
        shown += "..."
    return (
        f"{landmark!r} matches lines {shown}; using {found.line}",
        f"make it name one line, e.g. by naming an earlier line first: [<earlier>, {landmark!r}]",
    )


class _Resolver:
    """Resolves one document. With `collect`, errors are recorded and the
    walk goes on; otherwise the first error is raised."""

    def __init__(self, ctx: SourceContext, base: Path, collect: bool):
        self.ctx = ctx
        self.base = base
        self.collect = collect
        self.problems: list[Problem] = []
        self.captures: dict = {}
        # Command-backed capture text shown by each resolved figure id, used to
        # verify metric values against real captured output.
        self._figure_captures: dict[str, list[str]] = {}
        self._pending_metrics: list[tuple[str, dict]] = []

    def fail(self, error: ResolveError) -> None:
        if not self.collect:
            raise error
        self.problems.append(error.problem())

    def warn(self, path: str, message: str, hint: str = "", context: str = "") -> None:
        if self.collect:
            self.problems.append(Problem("warning", path, message, hint, context))

    def locate(
        self,
        lines: list[str],
        landmark,
        lo: int,
        path: str,
        *,
        warn_ambiguous: bool = False,
        context: str = "",
    ) -> int:
        hi = len(lines)
        if isinstance(landmark, int) and not lo <= landmark <= hi:
            raise ResolveError(f"line {landmark} is outside {lo}-{hi}", path=path, context=context)
        try:
            found = find(_numbered(lines), landmark, lo)
        except NotFound as e:
            where = f"{path}[{e.step}]" if isinstance(landmark, list) else path
            raise ResolveError(
                f"{e.needle!r} not found in lines {e.after}-{hi}",
                closest_line(lines, e.needle, e.after, hi),
                where,
                context,
            ) from None
        if warn_ambiguous and _ambiguous_text(landmark, found):
            self.warn(path, *_ambiguous(landmark, found), context)
        return found.line

    def ranges(
        self, lines: list[str], ranges: list, path: str, context: str = ""
    ) -> list[tuple[int, int]]:
        resolved = []
        cursor = 1
        for i, spec in enumerate(ranges):
            start = self.locate(
                lines, spec[0], cursor, f"{path}[{i}][0]", warn_ambiguous=True, context=context
            )
            end = (
                self.locate(lines, spec[1], start, f"{path}[{i}][1]", context=context)
                if len(spec) > 1
                else start
            )
            resolved.append((start, end))
            cursor = end + 1
        return resolved

    def pane(self, pane: dict, path: str, fig_id: str = "") -> dict:
        if pane["kind"] == "diagram":
            out: dict = {
                "kind": "diagram",
                **{k: pane[k] for k in ("label", "direction") if k in pane},
            }
            if "frames" in pane:
                out["frames"] = [
                    {
                        "nodes": [dict(n) for n in frame["nodes"]],
                        **{k: frame[k] for k in ("label", "direction") if k in frame},
                        **(
                            {"edges": [dict(e) for e in frame["edges"]]} if "edges" in frame else {}
                        ),
                    }
                    for frame in pane["frames"]
                ]
            else:
                out["nodes"] = [dict(n) for n in pane["nodes"]]
                if "edges" in pane:
                    out["edges"] = [dict(e) for e in pane["edges"]]
            return out
        ctx = self.ctx
        pane_rev = pane.get("rev")
        name = pane["path"] if pane["kind"] == "source" else pane["file"]
        pane_ctx = f"#{fig_id}, {name}" if fig_id else name
        styles: dict[int, list[dict]] = {}
        try:
            if pane["kind"] == "capture":
                styled = capture_lines(self.base, name, path)
                lines = [text for text, _ in styled]
                styles = {n: spans for n, (_, spans) in enumerate(styled, 1) if spans}
            else:
                lines = pane_lines(ctx, self.base, pane, path)
        except ResolveError as e:
            raise ResolveError(e.detail, e.hint, e.path, pane_ctx) from None
        added, removed = set(), {}
        # Only mark diff lines for the anchor's commit, not another revision
        # shown for comparison.
        at_commit = pane_rev is None or (
            ctx.resolve_commit(pane_rev, f"{path}.rev") == ctx.commit_sha
        )
        if pane["kind"] == "source" and ctx.has_diff and at_commit:
            added, removed = ctx.edits(name)

        def build_rows(lo: int, hi: int, *, include_tail_removed: bool = False) -> list[dict]:
            out = []
            for n in range(lo, hi + 1):
                if pane.get("removed") and n in removed:
                    out.extend({"t": "del", "text": text} for text in removed[n])
                row: dict = {"n": n, "t": "add" if n in added else "ctx", "text": lines[n - 1]}
                if n in styles:
                    row["style"] = styles[n]
                out.append(row)
            # Lines removed from the end of the file precede no line; show
            # them after the last one.
            if (
                include_tail_removed
                and pane.get("removed")
                and hi == len(lines)
                and hi + 1 in removed
            ):
                out.extend({"t": "del", "text": text} for text in removed[hi + 1])
            return out

        segments = []
        total_rows = 0
        for start, end in self.ranges(lines, pane["ranges"], f"{path}.ranges", pane_ctx):
            rows = build_rows(start, end, include_tail_removed=True)
            total_rows += len(rows)
            seg: dict = {"start": start, "end": end, "rows": rows}
            if segments:
                prev_end = segments[-1]["end"]
                skipped = start - prev_end - 1
                if 1 <= skipped <= MAX_GAP_CONTEXT:
                    gap_rows = build_rows(prev_end + 1, start - 1)
                    if len(gap_rows) <= MAX_GAP_CONTEXT:
                        seg["gap_before"] = gap_rows
            segments.append(seg)

        if total_rows > PANE_LINE_BUDGET:
            self.warn(
                f"{path}.ranges",
                f"{total_rows} lines; the budget is {PANE_LINE_BUDGET}",
                "narrow the ranges or split the pane",
                pane_ctx,
            )

        resolved = {
            "kind": pane["kind"],
            "path": name,
            "lang": pane.get("lang") or LANG_BY_SUFFIX.get(Path(name).suffix, ""),
            "segments": segments,
        }
        if "label" in pane:
            resolved["label"] = pane["label"]
        if pane["kind"] == "capture":
            command = shell_line(self.captures.get(name, {}))
            if command:
                resolved["command"] = command
        if pane["kind"] == "source":
            if pane_rev:
                resolved["rev"] = short(ctx.resolve_commit(pane_rev, f"{path}.rev"))
            elif ctx.gerrit:
                resolved["rev"] = f"PS{ctx.gerrit['patchset']}"
                link = ctx.gerrit_link(name, segments[0]["start"])
                if link:
                    resolved["link"] = link
            elif ctx.commit_sha:
                resolved["rev"] = short(ctx.commit_sha)
        return resolved

    def anchor(self, pane: dict, anchor: dict, path: str, fig_id: str = "") -> dict:
        """Resolve a note anchor to a line range inside a resolved pane."""
        pane_ctx = f"#{fig_id}, {pane['path']}" if fig_id else pane["path"]
        numbered = _shown(pane)

        def locate(landmark, after: int, where: str) -> int:
            try:
                found = find(numbered, landmark, after)
            except NotFound as e:
                if isinstance(e.needle, int):
                    shown = ", ".join(f"{s['start']}-{s['end']}" for s in pane["segments"])
                    hint = f"the pane shows lines {shown}"
                else:
                    hint = removed_line_hint(pane, e.needle) or closest(
                        ((n, t) for n, t in numbered if n >= e.after), e.needle
                    )
                step = f"[{e.step}]" if isinstance(landmark, list) else ""
                raise ResolveError(
                    f"{e.needle!r} not found in the pane", hint, where + step, pane_ctx
                ) from None
            if where.endswith(".from") and _ambiguous_text(landmark, found):
                self.warn(where, *_ambiguous(landmark, found), pane_ctx)
            return found.line

        start = locate(anchor["from"], 0, f"{path}.from")
        if "to" in anchor:
            end = locate(anchor["to"], start, f"{path}.to")
            if end == start and anchor["to"] != anchor["from"]:
                self.warn(
                    f"{path}.to",
                    f"{anchor['to']!r} matched the same line as 'from' (line {start})",
                    "omit 'to' for a single-line anchor, or use text that does not appear on the 'from' line",
                    pane_ctx,
                )
        else:
            end = start
        return {"pane": anchor["pane"], "start": start, "end": end}

    def figure(self, block: dict, path: str) -> dict | None:
        fig_id = block.get("id", "")
        panes = []
        for i, pane in enumerate(block["panes"]):
            try:
                panes.append(self.pane(pane, f"{path}.panes[{i}]", fig_id))
            except ResolveError as e:
                self.fail(e)
                panes.append(None)
        notes = []
        for i, note in enumerate(block.get("notes", [])):
            anchors = []
            for j, spec in enumerate(note.get("anchors", [])):
                where = f"{path}.notes[{i}].anchors[{j}]"
                anchor = spec
                if "node" in spec:
                    frame_spec = spec.get("frame")
                    if "pane" not in spec:
                        if None in panes:
                            continue
                        try:
                            anchor = {
                                **spec,
                                "pane": _diagram_pane_of(
                                    panes, spec["node"], frame_spec, where, fig_id
                                ),
                            }
                        except ResolveError as e:
                            self.fail(e)
                            continue
                    index = anchor["pane"]
                    if not 0 <= index < len(panes):
                        self.fail(
                            ResolveError(
                                f"no pane {index}",
                                path=f"{where}.pane",
                                context=f"#{fig_id}" if fig_id else "",
                            )
                        )
                    elif panes[index] is not None:
                        target_pane = panes[index]
                        if target_pane["kind"] != "diagram":
                            self.fail(
                                ResolveError(
                                    "node anchors apply only to diagram panes",
                                    path=f"{where}.node",
                                    context=f"#{fig_id}" if fig_id else "",
                                )
                            )
                        elif "frames" in target_pane:
                            fidx = 0 if frame_spec is None else frame_spec
                            if not 0 <= fidx < len(target_pane["frames"]):
                                self.fail(
                                    ResolveError(
                                        f"no frame {fidx} in pane {index}",
                                        path=f"{where}.frame",
                                        context=f"#{fig_id}" if fig_id else "",
                                    )
                                )
                            elif not any(
                                n["id"] == anchor["node"]
                                for n in target_pane["frames"][fidx]["nodes"]
                            ):
                                self.fail(
                                    ResolveError(
                                        f"unknown node {anchor['node']!r} in pane {index} frame {fidx}",
                                        path=f"{where}.node",
                                        context=f"#{fig_id}" if fig_id else "",
                                    )
                                )
                            else:
                                anchors.append(
                                    {"pane": index, "frame": fidx, "node": anchor["node"]}
                                )
                        elif frame_spec is not None:
                            self.fail(
                                ResolveError(
                                    f"pane {index} is not a framed diagram",
                                    path=f"{where}.frame",
                                    context=f"#{fig_id}" if fig_id else "",
                                )
                            )
                        elif not any(n["id"] == anchor["node"] for n in target_pane["nodes"]):
                            self.fail(
                                ResolveError(
                                    f"unknown node {anchor['node']!r} in pane {index}",
                                    path=f"{where}.node",
                                    context=f"#{fig_id}" if fig_id else "",
                                )
                            )
                        else:
                            anchors.append({"pane": index, "node": anchor["node"]})
                    continue
                if "pane" not in spec:
                    if None in panes:
                        # A pane failed and was reported; the anchor may be in it.
                        continue
                    try:
                        anchor = {**spec, "pane": _pane_of(panes, spec["from"], where, fig_id)}
                    except ResolveError as e:
                        self.fail(e)
                        continue
                index = anchor["pane"]
                if not 0 <= index < len(panes):
                    self.fail(
                        ResolveError(
                            f"no pane {index}",
                            path=f"{where}.pane",
                            context=f"#{fig_id}" if fig_id else "",
                        )
                    )
                elif panes[index] is not None:
                    try:
                        anchors.append(self.anchor(panes[index], anchor, where, fig_id))
                    except ResolveError as e:
                        self.fail(e)
            notes.append({**note, "anchors": anchors})
        if any(pane is None for pane in panes):
            return None
        if block.get("compare") and len(panes) == 2:
            _mark_compare(panes[0], panes[1])
        if fig_id:
            cap_texts = [
                "\n".join(row["text"] for s in p["segments"] for row in s["rows"])
                for p in panes
                if p["kind"] == "capture" and p.get("command")
            ]
            if cap_texts:
                self._figure_captures[fig_id] = cap_texts
        return {**block, "panes": panes, "notes": notes}

    def block(self, block: dict, path: str) -> dict | None:
        if block["type"] == "figure":
            return self.figure(block, path)
        if block["type"] == "metrics":
            items = []
            for i, item in enumerate(block["items"]):
                self._pending_metrics.append((f"{path}.items[{i}]", item))
                items.append({k: v for k, v in item.items() if k != "match"})
            return {"type": "metrics", "items": items}
        if block["type"] == "aside":
            return {
                **block,
                "blocks": [
                    self.block(b, f"{path}.blocks[{i}]") for i, b in enumerate(block["blocks"])
                ],
            }
        return block

    def document(self, doc: dict) -> dict:
        ctx = self.ctx
        self.captures = doc.get("captures", {})
        roles = doc.get("files", {})
        files: list[dict] | None = None
        if ctx.has_diff:
            stats = ctx.numstat()
            changed = {stat["path"] for stat in stats}
            for name in roles:
                if name not in changed:
                    self.warn(f"files[{name!r}]", "not part of the change", "check the path")
            files = []
            for stat in stats:
                meta = roles.get(stat["path"], {})
                missing = [key for key in ("role", "note") if not meta.get(key)]
                if missing:
                    self.warn(
                        f"files[{stat['path']!r}]",
                        f"no {' or '.join(missing)}",
                        "say what this file contributes; the change map shows it",
                    )
                entry = {**stat, **meta}
                link = ctx.gerrit_link(stat["path"])
                if link:
                    entry["link"] = link
                files.append(entry)
        elif roles:
            self.warn("files", "ignored without a diff (set anchor.base or anchor.gerrit)")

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
        for where, item in self._pending_metrics:
            needle = item.get("match") or item["value"]
            texts = self._figure_captures.get(item["see"], [])
            if not any(needle in text for text in texts):
                field = "match" if "match" in item else "value"
                self.fail(
                    ResolveError(
                        f"{needle!r} not found in any command-backed capture of #{item['see']}",
                        "set 'match' to exact text in the capture, or verify the value",
                        f"{where}.{field}",
                    )
                )
        result = {
            "version": doc["version"],
            "title": doc["title"],
            "lede": doc["lede"],
            "sections": sections,
        }
        if "parts" in doc:
            result["parts"] = doc["parts"]
        resolved_anchor = ctx.resolved_anchor()
        if resolved_anchor is not None:
            result["anchor"] = resolved_anchor
        if files is not None:
            result["files"] = files
        return result


def _context(doc: dict, base: Path, repo: str | None) -> SourceContext:
    return SourceContext(doc.get("anchor", {}), base, repo)


def resolve(doc: dict, base: Path, repo: str | None = None) -> dict:
    """Resolve a document that has passed the source check. Raises
    ResolveError at the first reference that does not resolve."""
    return _Resolver(_context(doc, base, repo), base, collect=False).document(doc)


def diagnose(doc: dict, base: Path, repo: str | None = None) -> tuple[dict | None, list[Problem]]:
    """Resolve like `resolve`, but report every problem instead of stopping
    at the first. The resolved document is None if there were errors."""
    try:
        resolver = _Resolver(_context(doc, base, repo), base, collect=True)
    except ResolveError as e:
        return None, [e.problem()]
    resolved = resolver.document(doc)
    if any(p.severity == "error" for p in resolver.problems):
        return None, resolver.problems
    return resolved, resolver.problems


def collect_captures(doc: dict, base: Path) -> dict[str, str]:
    """Return the text of every capture file the document references."""
    return {
        pane["file"]: capture_path(base, pane["file"]).read_text(encoding="utf-8")
        for _, pane in walk_panes(doc)
        if pane["kind"] == "capture"
    }
