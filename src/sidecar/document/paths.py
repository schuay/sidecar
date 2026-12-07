# SPDX-License-Identifier: MIT

"""Files a document names, kept inside the folder they are relative to."""

from __future__ import annotations

from pathlib import Path

from ..errors import ResolveError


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
