# Copyright 2026 The sidecar developers
# SPDX-License-Identifier: MIT

"""Errors that end an operation with a message for the user."""

from __future__ import annotations


class SidecarError(Exception):
    """An expected failure. `hint` says how to fix it, if known."""

    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.message = message
        self.hint = hint

    def __str__(self) -> str:
        return f"{self.message} ({self.hint})" if self.hint else self.message


class DocumentError(SidecarError):
    """The document cannot be read."""


class CheckFailed(SidecarError):
    """The document has errors. `problems` lists them, with any warnings."""

    def __init__(self, problems: list):
        errors = [p for p in problems if p.severity == "error"]
        super().__init__(f"{len(errors)} error(s) in the document")
        self.problems = problems
