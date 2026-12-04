# Copyright 2026 The explain developers
# SPDX-License-Identifier: MIT

"""Record command output as a capture file, so that output shown in a
walkthrough is produced by a command rather than pasted."""

from __future__ import annotations

import re
import shlex
import subprocess
from pathlib import Path

from ..errors import ExplainError
from .check import CAPTURE_DIR, CAPTURE_PART_RE
from .resolve import split_lines
from .schema import MAX_CAPTURE_BYTES

# CSI sequences (colors, cursor movement) and OSC sequences (titles, links).
ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
ADDRESS_RE = re.compile(r"\b0x[0-9a-fA-F]{6,}\b")
# Matches the limit on a capture pane's `command` field.
MAX_COMMAND = 600


def clean(text: str, home: str, mask_addresses: bool) -> str:
    """Remove terminal escapes, and replace the home directory with `~` so
    that published output does not carry local paths."""
    text = ANSI_RE.sub("", text).replace("\r\n", "\n")
    if home and home != "/":
        text = text.replace(home.rstrip("/") + "/", "~/")
    if mask_addresses:
        text = ADDRESS_RE.sub("0x…", text)
    return text


def capture(
    directory: Path,
    name: str,
    argv: list[str],
    *,
    cwd: Path | None = None,
    timeout: float = 600,
    mask_addresses: bool = False,
) -> dict:
    """Run `argv`, write its combined stdout and stderr to
    `<directory>/captures/<name>`, and return a pane that shows all of it.

    The command's exit status is reported, not treated as a failure: output
    of a failing run can be what a walkthrough needs to show."""
    if not argv:
        raise ExplainError("no command", "put it after --")
    if not CAPTURE_PART_RE.match(name):
        raise ExplainError(f"bad capture name {name!r}", "letters, digits, '.', '_' and '-'")
    if cwd is not None and not Path(cwd).is_dir():
        raise ExplainError(f"no such directory: {cwd}")
    home = str(Path.home())
    try:
        result = subprocess.run(
            argv,
            cwd=cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            timeout=timeout,
            check=False,
        )
    except FileNotFoundError:
        raise ExplainError(f"command not found: {argv[0]}") from None
    except subprocess.TimeoutExpired:
        raise ExplainError(f"command timed out after {timeout:g}s", "raise --timeout") from None
    except OSError as e:
        raise ExplainError(f"cannot run {argv[0]}: {e.strerror or e}") from None

    text = clean(result.stdout.decode("utf-8", errors="replace"), home, mask_addresses)
    if not text.strip():
        raise ExplainError(f"the command printed nothing (exit status {result.returncode})")
    size = len(text.encode())
    if size > MAX_CAPTURE_BYTES:
        raise ExplainError(
            f"output is {size} bytes; at most {MAX_CAPTURE_BYTES} are accepted",
            "narrow the command, e.g. with a filter flag or sh -c '... | sed -n 100,300p'",
        )
    file = f"{CAPTURE_DIR}/{name}"
    target = directory / file
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")

    command = clean(shlex.join(argv), home, mask_addresses=False)
    if len(command) > MAX_COMMAND:
        command = command[: MAX_COMMAND - 3] + "..."
    lines = len(split_lines(text))
    pane = {"kind": "capture", "file": file, "command": command, "ranges": [[1, lines]]}
    return {"file": file, "lines": lines, "exit_code": result.returncode, "pane": pane}
