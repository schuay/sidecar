"""On-disk state of the server: documents, agent tokens, the reader password
and browser sessions.

Layout under the data directory:

    docs/<project>/<change>/000001.json   one file per pushed revision
    docs/<project>/<change>/index.json    summary of the latest revision
    slugs.json                            page address to document
    tokens.json  password.json  sessions.json
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

PROJECT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")
CHANGE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
RESERVED_PROJECTS = {"api", "static", "login", "logout", "healthz"}
TOKEN_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}$")
# Page addresses are random so that they cannot be derived from the change.
SLUG_ALPHABET = "abcdefghijklmnopqrstuvwxyz"
SLUG_LENGTH = 8
SLUG_RE = re.compile(rf"^[a-z]{{{SLUG_LENGTH}}}$")
SESSION_SECONDS = 30 * 24 * 3600
SCRYPT = {"n": 2**15, "r": 8, "p": 1}


def valid_id(project: str, change: str) -> bool:
    return (bool(PROJECT_RE.match(project)) and bool(CHANGE_RE.match(change))
            and project not in RESERVED_PROJECTS)


def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return default


def _write_json(path: Path, value, private: bool = False) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL,
                 0o600 if private else 0o644)
    with os.fdopen(fd, "w") as f:
        json.dump(value, f, ensure_ascii=False)
    os.replace(tmp, path)


class Store:
    def __init__(self, root: Path):
        self.root = root
        self.docs = root / "docs"
        self._lock = threading.Lock()

    # --- Documents ---------------------------------------------------------

    def _dir(self, project: str, change: str) -> Path:
        if not valid_id(project, change):
            raise ValueError("invalid document id")
        return self.docs / project / change

    def revisions(self, project: str, change: str) -> list[int]:
        folder = self._dir(project, change)
        if not folder.is_dir():
            return []
        return sorted(int(p.stem) for p in folder.glob("[0-9]*.json"))

    def put(self, project: str, change: str, payload: dict,
            pushed_by: str) -> dict:
        folder = self._dir(project, change)
        resolved = payload["resolved"]
        with self._lock:
            revs = self.revisions(project, change)
            meta = {
                "project": project,
                "change": change,
                "slug": self._slug_for(project, change),
                "rev": (revs[-1] if revs else 0) + 1,
                "pushed_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                "pushed_by": pushed_by,
            }
            _write_json(folder / f"{meta['rev']:06d}.json", {
                "meta": meta,
                "source": payload["source"],
                "captures": payload.get("captures", {}),
                "resolved": resolved,
            })
            _write_json(folder / "index.json", {
                **meta,
                "title": resolved["title"],
                "component": resolved["change"]["component"],
                "number": resolved["change"]["number"],
                "patchset": resolved["change"]["patchset"],
            })
        return meta

    def _slug_for(self, project: str, change: str) -> str:
        """Return the document's slug, assigning one on first use. The caller
        holds the lock."""
        slugs = _read_json(self.root / "slugs.json", {})
        for slug, target in slugs.items():
            if target == [project, change]:
                return slug
        while True:
            slug = "".join(secrets.choice(SLUG_ALPHABET) for _ in range(SLUG_LENGTH))
            if slug not in slugs:
                break
        slugs[slug] = [project, change]
        _write_json(self.root / "slugs.json", slugs, private=True)
        return slug

    def by_slug(self, slug: str) -> tuple[str, str] | None:
        if not SLUG_RE.match(slug):
            return None
        target = _read_json(self.root / "slugs.json", {}).get(slug)
        return tuple(target) if target else None

    def get(self, project: str, change: str, rev: int | None = None) -> dict | None:
        revs = self.revisions(project, change)
        if not revs or (rev is not None and rev not in revs):
            return None
        chosen = revs[-1] if rev is None else rev
        return _read_json(self._dir(project, change) / f"{chosen:06d}.json", None)

    def list(self) -> list[dict]:
        entries = [_read_json(p, None) for p in self.docs.glob("*/*/index.json")]
        entries = [e for e in entries if e]
        return sorted(entries, key=lambda e: e["pushed_at"], reverse=True)

    # --- Agent tokens ------------------------------------------------------

    def add_token(self, name: str, scope: str) -> str:
        if not TOKEN_NAME_RE.match(name):
            raise ValueError("token names are lowercase letters, digits, . _ -")
        tokens = _read_json(self.root / "tokens.json", {})
        if name in tokens:
            raise ValueError(f"token {name!r} exists; revoke it first")
        token = f"explain_{secrets.token_urlsafe(32)}"
        tokens[name] = {
            "sha256": _digest(token),
            "scope": scope,
            "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        _write_json(self.root / "tokens.json", tokens, private=True)
        return token

    def revoke_token(self, name: str) -> bool:
        tokens = _read_json(self.root / "tokens.json", {})
        if tokens.pop(name, None) is None:
            return False
        _write_json(self.root / "tokens.json", tokens, private=True)
        return True

    def tokens(self) -> dict:
        return _read_json(self.root / "tokens.json", {})

    def check_token(self, token: str) -> tuple[str, str] | None:
        """Return (name, scope) for a valid token."""
        digest = _digest(token)
        found = None
        for name, entry in self.tokens().items():
            if hmac.compare_digest(entry["sha256"], digest):
                found = (name, entry["scope"])
        return found

    # --- Reader password ---------------------------------------------------

    def set_password(self, password: str) -> None:
        salt = secrets.token_bytes(16)
        _write_json(self.root / "password.json", {
            "salt": salt.hex(),
            "hash": self._scrypt(password, salt).hex(),
        }, private=True)

    @staticmethod
    def _scrypt(password: str, salt: bytes) -> bytes:
        return hashlib.scrypt(password.encode(), salt=salt, dklen=32,
                              maxmem=2**27, **SCRYPT)

    def has_password(self) -> bool:
        return (self.root / "password.json").exists()

    def check_password(self, password: str) -> bool:
        entry = _read_json(self.root / "password.json", None)
        if not entry:
            return False
        actual = self._scrypt(password, bytes.fromhex(entry["salt"]))
        return hmac.compare_digest(actual, bytes.fromhex(entry["hash"]))

    # --- Browser sessions --------------------------------------------------

    def create_session(self) -> str:
        token = secrets.token_urlsafe(32)
        now = time.time()
        with self._lock:
            sessions = _read_json(self.root / "sessions.json", {})
            sessions = {k: v for k, v in sessions.items() if v > now}
            sessions[_digest(token)] = now + SESSION_SECONDS
            _write_json(self.root / "sessions.json", sessions, private=True)
        return token

    def check_session(self, token: str) -> bool:
        sessions = _read_json(self.root / "sessions.json", {})
        return sessions.get(_digest(token), 0) > time.time()

    def drop_session(self, token: str) -> None:
        with self._lock:
            sessions = _read_json(self.root / "sessions.json", {})
            if sessions.pop(_digest(token), None) is not None:
                _write_json(self.root / "sessions.json", sessions, private=True)
