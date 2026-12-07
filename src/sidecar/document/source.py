# SPDX-License-Identifier: MIT

"""What a document's anchor refers to: files and diffs read from a git
checkout, or files of a local directory."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from ..errors import ResolveError
from . import gerrit
from .paths import contained_path
from .schema import has_diff

HUNK_RE = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,(\d+))? @@")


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
    """Resolves files, diffs and display metadata for a document's anchor:
    Gerrit CL, git commit/range, git snapshot, local files, or none."""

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
        # The Gerrit change the commit is a patchset of, if any.
        self.change: dict | None = anchor.get("gerrit")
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

    def resolved_anchor(self) -> dict | None:
        """Flatten source anchor metadata into the resolved form, which names
        no code host, with the commits the anchor resolved to."""
        out: dict = {}
        if self.commit_sha:
            out["commit"] = self.commit_sha
        if self.base_sha:
            out["base"] = self.base_sha
        if self.change:
            out["label"] = gerrit.change_label(self.change)
            out["link"] = gerrit.link(self.change)
        elif self.commit_sha and self.base_sha:
            out["label"] = f"{short(self.base_sha)}..{short(self.commit_sha)}"
        elif self.commit_sha:
            out["label"] = short(self.commit_sha)
        for key in ("component", "owner"):
            if key in self.anchor:
                out[key] = self.anchor[key]
        return out or None
