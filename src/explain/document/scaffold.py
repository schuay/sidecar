# Copyright 2026 The explain developers
# SPDX-License-Identifier: MIT

"""Start a document for a change, commit/range, local directory, or captures.
Works offline: Gerrit coordinates come from a change URL or flags, not from
Gerrit."""

from __future__ import annotations

import contextlib
import re
from pathlib import Path
from urllib.parse import urlsplit

from ..errors import ExplainError
from .resolve import ResolveError, SourceContext, git
from .schema import SCHEMA_VERSION

# https://<host>/c/<project>/+/<number>[/<patchset>[/<file>]]
CHANGE_PATH_RE = re.compile(r"^/c/(.+?)/\+/(\d+)(?:/(\d+))?(?:/.*)?$")
SUBJECT_TAGS_RE = re.compile(r"^((?:\[[^\]]+\]\s*)+)(.*)$")
TEST_NAME_RE = re.compile(r"(^|/)(tests?|unittests?)/|(^|/)test_[^/]*$|_(unit)?test\.[^/]+$")


def parse_change_url(url: str) -> dict:
    """Return host, project, number and, if present, patchset of a Gerrit
    change URL."""
    parts = urlsplit(url)
    m = CHANGE_PATH_RE.match(parts.path)
    if parts.scheme != "https" or not parts.hostname or not m:
        raise ExplainError(
            f"not a Gerrit change URL: {url}",
            "expected https://<host>/c/<project>/+/<number>[/<patchset>]",
        )
    found = {"host": parts.hostname, "project": m.group(1), "number": int(m.group(2))}
    if m.group(3):
        found["patchset"] = int(m.group(3))
    return found


def split_subject(subject: str) -> tuple[str, str]:
    """Split "[maglev][arm64] Do it" into ("maglev, arm64", "Do it")."""
    m = SUBJECT_TAGS_RE.match(subject)
    if not m:
        return "", subject
    tags = re.findall(r"\[([^\]]+)\]", m.group(1))
    return ", ".join(tags), m.group(2).strip() or subject


def guess_role(path: str) -> str:
    return "test" if TEST_NAME_RE.search(path) else ""


def scaffold(
    repo: str | None = None,
    commit: str | None = None,
    gerrit: dict | None = None,
    base: str | None = None,
    snapshot: bool = False,
    root: str | None = None,
) -> dict:
    """Return a minimal v1 document that passes the source check.

    Supports all anchor modes:
    - Gerrit CL: `repo` + `commit` (default HEAD) + complete `gerrit` coords.
    - Git diff: `repo` + `commit` (default HEAD) + `base` (or parent commit).
    - Git snapshot: `repo` + `commit` (default HEAD) + `snapshot=True`.
    - Local dir: `root` (plain directory, no git).
    - Captures-only: neither `repo` nor `root`.
    """
    if repo and root:
        raise ExplainError("cannot pass both --repo and --root")
    gerrit = {k: v for k, v in (gerrit or {}).items() if v is not None}
    if gerrit:
        missing = [k for k in ("host", "project", "number", "patchset") if k not in gerrit]
        if missing:
            raise ExplainError(
                f"missing Gerrit {', '.join(missing)}",
                "pass a change URL with the patchset, or the flags",
            )
        if not repo:
            raise ExplainError("Gerrit anchor requires --repo", "pass --repo CHECKOUT")
    if base and snapshot:
        raise ExplainError("cannot pass both --base and --snapshot")
    if (commit or base or snapshot) and not repo:
        raise ExplainError("--commit, --base and --snapshot require --repo")

    anchor: dict = {}
    title = "TODO"
    files: dict | None = None

    if repo:
        resolved_repo = str(Path(repo).resolve())
        ref = commit or "HEAD"
        if ref.startswith("-"):
            raise ExplainError(f"invalid git revision: {ref!r}")
        sha = git(
            resolved_repo, "rev-parse", "--verify", "--end-of-options", f"{ref}^{{commit}}"
        ).strip()
        subject, email = (
            git(resolved_repo, "log", "-1", "--format=%s%x00%ae", sha).strip().split("\0")
        )
        component, title = split_subject(subject)
        anchor = {"root": resolved_repo, "commit": sha}
        if base:
            if base.startswith("-"):
                raise ExplainError(f"invalid git revision: {base!r}")
            anchor["base"] = git(
                resolved_repo, "rev-parse", "--verify", "--end-of-options", f"{base}^{{commit}}"
            ).strip()
        elif not gerrit and not snapshot:
            # Default to a single-commit diff against the first parent if one exists.
            with contextlib.suppress(ResolveError):
                anchor["base"] = git(
                    resolved_repo, "rev-parse", "--verify", "--quiet", f"{sha}^"
                ).strip()
        if gerrit:
            anchor["gerrit"] = {
                "host": gerrit["host"],
                "project": gerrit["project"],
                "number": gerrit["number"],
                "patchset": gerrit["patchset"],
            }
        if component:
            anchor["component"] = component[:60]
        owner = email.partition("@")[0]
        if owner:
            anchor["owner"] = owner[:100]

        ctx = SourceContext(anchor, Path(resolved_repo))
        if ctx.has_diff:
            files = {}
            for stat in ctx.numstat():
                role = guess_role(stat["path"])
                files[stat["path"]] = {"role": role} if role else {}
    elif root:
        anchor["root"] = str(Path(root).resolve())

    doc: dict = {
        "version": SCHEMA_VERSION,
        "title": title[:200],
        "lede": "TODO: what this walkthrough shows and why, in two or three sentences.",
        "sections": [
            {
                "id": "overview",
                "kicker": "Start here",
                "title": "TODO",
                "blocks": [{"type": "prose", "md": "TODO"}],
            }
        ],
    }
    if anchor:
        doc["anchor"] = anchor
    if files is not None:
        doc["files"] = files
    return doc
