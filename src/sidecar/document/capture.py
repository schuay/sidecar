# Copyright 2026 The sidecar developers
# SPDX-License-Identifier: MIT

"""Record command output as a capture file, so that output shown in a
walkthrough is produced by a command rather than pasted."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

from ..errors import Problem, SidecarError
from .resolve import split_lines
from .schema import CAPTURE_DIR, CAPTURE_ENTRY, CAPTURE_NAME, MAX_CAPTURE_BYTES, validate

# CSI sequences (colors, cursor movement) and OSC sequences (titles, links).
# Terminal escapes other than colors: CSI sequences not ending in 'm' (cursor
# movement, erasing) and OSC sequences (titles, links). Colors stay; see ansi.py.
ESCAPE_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-ln-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)")
ADDRESS_RE = re.compile(r"\b0x[0-9a-fA-F]{6,}\b")


def clean(text: str, home: str, mask_addresses: bool) -> str:
    """Remove terminal escapes other than colors, and replace the home
    directory with `~` so that published output does not carry local paths."""
    text = ESCAPE_RE.sub("", text).replace("\r\n", "\n")
    if home and home != "/":
        text = re.sub(re.escape(home.rstrip("/")) + r"(?![\w.-])", "~", text)
    if mask_addresses:
        text = ADDRESS_RE.sub("0x…", text)
    return text


def capture_file(name: str) -> str:
    """Return the document's name for capture file `name`: captures/<name>."""
    file = f"{CAPTURE_DIR}/{name}"
    problems: list[Problem] = []
    validate(CAPTURE_NAME, file, "", problems)
    if problems:
        raise SidecarError(f"bad capture name {name!r}", CAPTURE_NAME.hint)
    return file


def entry(argv: list[str], cwd: Path | None, home: str) -> dict:
    """Return the document's record of a capture made by running `argv` in
    `cwd`, with the home directory written as `~`."""
    if not argv:
        raise SidecarError("no command", "put it after --")
    record: dict = {"command": [clean(arg, home, mask_addresses=False) for arg in argv]}
    if cwd is not None:
        where = Path(cwd).resolve()
        if home and where.is_relative_to(home):
            relative = where.relative_to(home).as_posix()
            record["cwd"] = "~" if relative == "." else f"~/{relative}"
        else:
            record["cwd"] = where.as_posix()
    problems: list[Problem] = []
    validate(CAPTURE_ENTRY, record, "", problems)
    if problems:
        raise SidecarError(
            f"the command cannot be recorded: {problems[0].path or 'it'} {problems[0].message}",
            "put a long command in a script and capture that",
        )
    return record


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
    `<directory>/captures/<name>`, and return the file, its entry for the
    document's `captures`, and a pane that shows all of it.

    The command's exit status is reported, not treated as a failure: output
    of a failing run can be what a walkthrough needs to show."""
    file = capture_file(name)
    if cwd is not None and not Path(cwd).is_dir():
        raise SidecarError(f"no such directory: {cwd}")
    home = str(Path.home())
    record = entry(argv, cwd, home)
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
        raise SidecarError(f"command not found: {argv[0]}") from None
    except subprocess.TimeoutExpired:
        raise SidecarError(f"command timed out after {timeout:g}s", "raise --timeout") from None
    except OSError as e:
        raise SidecarError(f"cannot run {argv[0]}: {e.strerror or e}") from None

    text = clean(result.stdout.decode("utf-8", errors="replace"), home, mask_addresses)
    if not text.strip():
        raise SidecarError(f"the command printed nothing (exit status {result.returncode})")
    size = len(text.encode())
    if size > MAX_CAPTURE_BYTES:
        raise SidecarError(
            f"output is {size} bytes; at most {MAX_CAPTURE_BYTES} are accepted",
            "narrow the command, e.g. with a filter flag or sh -c '... | sed -n 100,300p'",
        )
    target = directory / file
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")

    lines = len(split_lines(text))
    pane = {"kind": "capture", "file": file, "ranges": [[1, lines]]}
    return {
        "file": file,
        "entry": record,
        "lines": lines,
        "exit_code": result.returncode,
        "pane": pane,
    }
