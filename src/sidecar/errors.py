# SPDX-License-Identifier: MIT

"""Errors that end an operation with a message for the user, and the
problems that checks report."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Problem:
    """Something wrong with a document, located by `path` within it."""

    severity: str  # "error" or "warning"
    path: str
    message: str
    hint: str = ""
    context: str = ""

    def __str__(self) -> str:
        body = f"[{self.context}] {self.message}" if self.context else self.message
        text = f"{self.severity}: {self.path or 'document'}: {body}"
        return f"{text} ({self.hint})" if self.hint else text

    @classmethod
    def from_dict(cls, value: dict) -> Problem:
        """Read a problem from `as_dict` output that crossed the network."""
        fields = ("severity", "path", "message", "hint", "context")
        return cls(*(str(value.get(name, "")) for name in fields))

    def as_dict(self) -> dict:
        out = {
            "severity": self.severity,
            "path": self.path,
            "message": self.message,
            "hint": self.hint,
        }
        if self.context:
            out["context"] = self.context
        return out


class SidecarError(Exception):
    """An expected failure. `hint` says how to fix it, if known."""

    def __init__(self, message: str, hint: str = ""):
        super().__init__(message)
        self.message = message
        self.hint = hint

    def __str__(self) -> str:
        return f"{self.message} ({self.hint})" if self.hint else self.message


class ResolveError(SidecarError):
    """A reference does not resolve. `path` locates it in the document."""

    def __init__(self, message: str, hint: str = "", path: str = "", context: str = ""):
        super().__init__(f"{path}: {message}" if path else message, hint)
        self.path = path
        self.detail = message
        self.context = context

    def problem(self) -> Problem:
        return Problem("error", self.path, self.detail, self.hint, self.context)


class DocumentError(SidecarError):
    """The document cannot be read."""


class CheckFailed(SidecarError):
    """The document has errors. `problems` lists them, with any warnings."""

    def __init__(self, problems: list[Problem], message: str = ""):
        errors = [p for p in problems if p.severity == "error"]
        super().__init__(message or f"{len(errors)} error(s) in the document")
        self.problems = problems
