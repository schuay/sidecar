# SPDX-License-Identifier: MIT

"""Which language a pane is highlighted as, when the document does not say:
by file suffix, or for captures by what the text looks like."""

from __future__ import annotations

import re
from pathlib import Path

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
# Output that reads badly without highlighting: (lang, what it is, a line of it).
CONTENT_HINTS = (
    (
        "maglev",
        "Maglev IR",
        re.compile(r"(?:\bφ[ᶠᴵ]|^\s*\d+:\s+\w+\s*\[n\d+|^\s*\d+:\s+JumpLoop\b)"),
    ),
    (
        "asm",
        "disassembly",
        re.compile(
            r"^\s*(?:0x(?:\u2026|[0-9a-fA-F]+)\s+)?[0-9a-fA-F]+\s+[0-9a-fA-F]{8}\s+[a-zA-Z]"
        ),
    ),
)


def by_suffix(name: str) -> str:
    """Return the language of a file name, or '' if its suffix is unknown."""
    return LANG_BY_SUFFIX.get(Path(name).suffix, "")


def by_content(lines: list[str]) -> tuple[str, str] | None:
    """Return the language and description of text that at least two lines
    mark as a known kind of output."""
    for lang, what, line_re in CONTENT_HINTS:
        if sum(1 for line in lines if line_re.search(line)) >= 2:
            return lang, what
    return None
