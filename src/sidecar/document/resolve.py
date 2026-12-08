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
import shlex
from pathlib import Path

from ..errors import Problem, ResolveError
from . import ansi, gerrit, langs
from .landmarks import NotFound, closest, find, matches
from .paths import capture_path
from .schema import BUDGETS, MAX_GAP_CONTEXT, walk_panes
from .source import SourceContext, short, split_lines

# A region of an outline up to OUTLINE_WHOLE lines is shown whole; a longer
# one shows its first and last lines. Shown lines this close are joined, as
# a gap would take a row of its own.
OUTLINE_WHOLE = 12
OUTLINE_HEAD = 2
OUTLINE_TAIL = 1
OUTLINE_JOIN = 2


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
    """Resolves one document. Errors are recorded and the walk goes on, so
    that one run reports every reference that does not resolve."""

    def __init__(self, ctx: SourceContext, base: Path):
        self.ctx = ctx
        self.base = base
        self.problems: list[Problem] = []
        self.captures: dict = {}
        # Command-backed capture text shown by each resolved figure id, used to
        # verify metric values against real captured output.
        self._figure_captures: dict[str, list[str]] = {}
        self._pending_metrics: list[tuple[str, dict]] = []

    def fail(self, error: ResolveError) -> None:
        self.problems.append(error.problem())

    def warn(self, path: str, message: str, hint: str = "", context: str = "") -> None:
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
        spans = self.ranges(lines, pane["ranges"], f"{path}.ranges", pane_ctx)
        resolved = self.shown(pane, lines, styles, spans, path)
        total_rows = sum(len(seg["rows"]) for seg in resolved["segments"])
        if total_rows > BUDGETS["lines per pane"]:
            self.warn(
                f"{path}.ranges",
                f"{total_rows} lines; the budget is {BUDGETS['lines per pane']}",
                "narrow the ranges or split the pane",
                pane_ctx,
            )
        return resolved

    def shown(
        self,
        pane: dict,
        lines: list[str],
        styles: dict[int, list[dict]],
        spans: list[tuple[int, int]],
        path: str,
    ) -> dict:
        """Return the resolved form of a source or capture pane that shows
        the line spans `spans` of `lines`."""
        ctx = self.ctx
        pane_rev = pane.get("rev")
        name = pane["path"] if pane["kind"] == "source" else pane["file"]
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
        for start, end in spans:
            rows = build_rows(start, end, include_tail_removed=True)
            seg: dict = {"start": start, "end": end, "rows": rows}
            if segments:
                prev_end = segments[-1]["end"]
                skipped = start - prev_end - 1
                if 1 <= skipped <= MAX_GAP_CONTEXT:
                    gap_rows = build_rows(prev_end + 1, start - 1)
                    if len(gap_rows) <= MAX_GAP_CONTEXT:
                        seg["gap_before"] = gap_rows
            segments.append(seg)

        resolved = {
            "kind": pane["kind"],
            "path": name,
            "lang": pane.get("lang") or langs.by_suffix(name),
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
            elif ctx.change:
                resolved["rev"] = gerrit.patchset_label(ctx.change)
                resolved["link"] = gerrit.link(ctx.change, name, segments[0]["start"])
            elif ctx.commit_sha:
                resolved["rev"] = short(ctx.commit_sha)
        return resolved

    def outline(self, name: str, marks: list[dict], path: str) -> dict | None:
        """Resolve a changed file's marks to lines, and to the condensed
        diff they are shown beside."""
        pane = {"kind": "source", "path": name, "removed": True}
        try:
            lines = pane_lines(self.ctx, self.base, pane, path)
        except ResolveError as e:
            self.fail(ResolveError(e.detail, "marks name lines of the file as changed", path))
            return None
        found = []
        for i, mark in enumerate(marks):
            where = f"{path}[{i}]"
            try:
                start = self.locate(
                    lines, mark["from"], 1, f"{where}.from", warn_ambiguous=True, context=name
                )
                end = start
                if "to" in mark:
                    end = self.locate(lines, mark["to"], start, f"{where}.to", context=name)
            except ResolveError as e:
                self.fail(e)
                continue
            found.append((start, -end, i))
        if len(found) < len(marks):
            return None
        found.sort()
        # Regions may nest, once; one line may lie anywhere.
        ok = True
        enclosing: list[tuple[int, int, int]] = []
        for start, neg_end, i in found:
            end = -neg_end
            if end == start:
                continue
            while enclosing and enclosing[-1][1] < start:
                enclosing.pop()
            if enclosing and end > enclosing[-1][1]:
                outer_start, outer_end, j = enclosing[-1]
                self.fail(
                    ResolveError(
                        f"lines {start}-{end} overlap lines {outer_start}-{outer_end} of "
                        f"{path}[{j}]",
                        "a region lies inside another, or apart from it",
                        f"{path}[{i}]",
                        name,
                    )
                )
                ok = False
            elif len(enclosing) > 1:
                self.fail(
                    ResolveError(
                        f"lines {start}-{end} are nested three deep",
                        "nest regions once at most",
                        f"{path}[{i}]",
                        name,
                    )
                )
                ok = False
            enclosing.append((start, end, i))
        if not ok:
            return None
        spans: list[tuple[int, int]] = []
        for start, neg_end, _ in found:
            end = -neg_end
            if end - start < OUTLINE_WHOLE:
                spans.append((start, end))
            else:
                spans.append((start, start + OUTLINE_HEAD - 1))
                spans.append((end - OUTLINE_TAIL + 1, end))
        merged: list[tuple[int, int]] = []
        for start, end in sorted(spans):
            if merged and start - merged[-1][1] - 1 <= OUTLINE_JOIN:
                merged[-1] = (merged[-1][0], max(merged[-1][1], end))
            else:
                merged.append((start, end))
        view = self.shown(pane, lines, {}, merged, path)
        rows = sum(len(seg["rows"]) for seg in view["segments"])
        if rows > BUDGETS["lines per outline"]:
            self.warn(
                path,
                f"{rows} lines; the budget is {BUDGETS['lines per outline']}",
                "mark fewer or shorter regions; figures show the code in full",
                name,
            )
        if len(marks) > BUDGETS["marks per file"]:
            self.warn(
                path,
                f"{len(marks)} marks; the budget is {BUDGETS['marks per file']}",
                "an outline says what the parts of a file do, not every hunk",
                name,
            )
        return {
            "lang": view["lang"],
            "segments": view["segments"],
            "marks": [
                {"start": start, "end": -neg_end, "text": marks[i]["text"]}
                for start, neg_end, i in found
            ],
            **({"rev": view["rev"]} if "rev" in view else {}),
        }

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
                # The source check has made sure that a pane index is within
                # the figure and that a node anchor names a node of a diagram.
                index = spec.get("pane")
                if index is None:
                    if None in panes:
                        # A pane failed and was reported; the anchor may be in it.
                        continue
                    try:
                        if "node" in spec:
                            index = _diagram_pane_of(
                                panes, spec["node"], spec.get("frame"), where, fig_id
                            )
                        else:
                            index = _pane_of(panes, spec["from"], where, fig_id)
                    except ResolveError as e:
                        self.fail(e)
                        continue
                if panes[index] is None:
                    continue
                if "node" in spec:
                    anchor = {"pane": index, "node": spec["node"]}
                    if "frames" in panes[index]:
                        anchor["frame"] = spec.get("frame", 0)
                    anchors.append(anchor)
                    continue
                try:
                    anchors.append(
                        self.anchor(panes[index], {**spec, "pane": index}, where, fig_id)
                    )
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
                entry = {**stat, **{k: v for k, v in meta.items() if k != "outline"}}
                if "outline" in meta:
                    outline = self.outline(
                        stat["path"], meta["outline"], f"files[{stat['path']!r}].outline"
                    )
                    if outline:
                        entry["outline"] = outline
                if ctx.change:
                    entry["link"] = gerrit.link(ctx.change, stat["path"])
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
            "summary": doc["summary"],
            "sections": sections,
        }
        resolved_anchor = ctx.resolved_anchor()
        if resolved_anchor is not None:
            result["anchor"] = resolved_anchor
        if files is not None:
            result["files"] = files
        return result


def diagnose(doc: dict, base: Path, repo: str | None = None) -> tuple[dict | None, list[Problem]]:
    """Resolve a document that has passed the source check. Returns the
    resolved document, which is None if there were errors, and every
    problem found."""
    try:
        resolver = _Resolver(SourceContext(doc.get("anchor", {}), base, repo), base)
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
