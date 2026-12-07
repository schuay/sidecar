# SPDX-License-Identifier: MIT

"""What is specific to Gerrit: change URLs, links into a change, and how a
change and its patchset are named. Nothing here talks to Gerrit."""

from __future__ import annotations

import re
from urllib.parse import quote, urlsplit

from ..errors import SidecarError

# https://<host>/c/<project>/+/<number>[/<patchset>[/<file>]]
CHANGE_PATH_RE = re.compile(r"^/c/(.+?)/\+/(\d+)(?:/(\d+))?(?:/.*)?$")


def parse_change_url(url: str) -> dict:
    """Return host, project, number and, if present, patchset of a Gerrit
    change URL."""
    parts = urlsplit(url)
    m = CHANGE_PATH_RE.match(parts.path)
    if parts.scheme != "https" or not parts.hostname or not m:
        raise SidecarError(
            f"not a Gerrit change URL: {url}",
            "expected https://<host>/c/<project>/+/<number>[/<patchset>]",
        )
    found = {"host": parts.hostname, "project": m.group(1), "number": int(m.group(2))}
    if m.group(3):
        found["patchset"] = int(m.group(3))
    return found


def link(change: dict, path: str = "", line: int | None = None) -> str:
    """Return the address of a change, or of a file or line at its patchset."""
    url = f"https://{change['host']}/c/{change['project']}/+/{change['number']}"
    if path:
        url += f"/{change['patchset']}/{quote(path)}"
    return f"{url}#{line}" if line else url


def patchset_label(change: dict) -> str:
    return f"PS{change['patchset']}"


def change_label(change: dict) -> str:
    return f"CL {change['number']} · {patchset_label(change)}"
