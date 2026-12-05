# Copyright 2026 The sidecar developers
# SPDX-License-Identifier: MIT

"""Server settings that clients and the command line need without importing
the server: where state lives, the local server's token file, defaults."""

from __future__ import annotations

import os
from pathlib import Path

LOCAL_TOKEN_FILE = "local.token"  # noqa: S105
LOCAL_DEFAULT_TTL_SECONDS = 24 * 3600
DEFAULT_SWEEP_INTERVAL_SECONDS = 60.0


def data_dir(local: bool = False) -> Path:
    """Return the server data directory: `$SIDECAR_DATA`, else `./data`, or
    a per-user directory for the local server."""
    env = os.environ.get("SIDECAR_DATA")
    if env:
        return Path(env)
    if not local:
        return Path("data")
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / "sidecar" / "local"
