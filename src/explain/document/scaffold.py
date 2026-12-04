# Copyright 2026 The explain developers
# SPDX-License-Identifier: MIT

"""Start a document for a change from its commit. Works offline: the Gerrit
coordinates come from a change URL or from flags, not from Gerrit."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import urlsplit

from ..errors import ExplainError
from .resolve import Change, git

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


def scaffold(repo: str, commit: str, gerrit: dict) -> dict:
    """Return a minimal document for `commit` that passes the source check.

    `gerrit` holds host, project, number and patchset. Titles and text are
    placeholders, which the check reports until they are replaced."""
    missing = [k for k in ("host", "project", "number", "patchset") if gerrit.get(k) is None]
    if missing:
        raise ExplainError(
            f"missing Gerrit {', '.join(missing)}",
            "pass a change URL with the patchset, or the flags",
        )
    repo = str(Path(repo).resolve())
    sha = git(repo, "rev-parse", "--verify", f"{commit}^{{commit}}").strip()
    subject, email = git(repo, "log", "-1", "--format=%s%x00%ae", sha).strip().split("\0")
    component, title = split_subject(subject)

    change = {
        "commit": sha,
        "repo": repo,
        "host": gerrit["host"],
        "project": gerrit["project"],
        "number": gerrit["number"],
        "patchset": gerrit["patchset"],
    }
    if component:
        change["component"] = component[:60]
    owner = email.partition("@")[0]
    if owner:
        change["owner"] = owner[:100]

    files = {}
    for stat in Change(change).numstat():
        role = guess_role(stat["path"])
        files[stat["path"]] = {"role": role} if role else {}

    return {
        "title": title[:200],
        "lede": "TODO: what the change does and why, in two or three sentences.",
        "change": change,
        "files": files,
        "sections": [
            {
                "id": "problem",
                "kicker": "Start here",
                "title": "TODO",
                "blocks": [{"type": "prose", "md": "TODO"}],
            }
        ],
    }
