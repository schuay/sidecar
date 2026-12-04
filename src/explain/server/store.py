# Copyright 2026 The explain developers
# SPDX-License-Identifier: MIT

"""On-disk state of the server: documents, page slugs and agent tokens.

A document is keyed by (project, change, patchset): it describes one
patchset, and a newer patchset gets a document of its own. The token that
first pushes a document owns it; only the owner can push to it or delete it.
A token's name is its identity.

Layout under the data directory:

    docs/<project>/<change>/<patchset>/000001.json   one file per revision
    docs/<project>/<change>/<patchset>/index.json    latest revision, owner
    slugs.json                                       page slug to key
    tokens.json
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
import threading
from datetime import UTC, datetime
from pathlib import Path

from ..document.schema import CHANGE_RE, PATCHSET_RE, PROJECT_RE

TOKEN_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}$")
# A page is public to whoever knows its slug, so the slug is the secret:
# 12 random letters are about 56 bits.
SLUG_ALPHABET = "abcdefghijklmnopqrstuvwxyz"
SLUG_LENGTH = 12
SLUG_RE = re.compile(r"^[a-z]{8,16}$")

Key = tuple[str, str, str]


class NotOwner(Exception):
    def __init__(self, owner: str):
        super().__init__(f"the document belongs to {owner}")
        self.owner = owner


def valid_key(key) -> bool:
    return (
        len(key) == 3
        and bool(PROJECT_RE.match(key[0]))
        and bool(CHANGE_RE.match(key[1]))
        and bool(PATCHSET_RE.match(key[2]))
    )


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
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600 if private else 0o644)
    with os.fdopen(fd, "w") as f:
        json.dump(value, f, ensure_ascii=False)
    os.replace(tmp, path)


class Store:
    def __init__(self, root: Path):
        self.root = root
        self.docs = root / "docs"
        self._lock = threading.Lock()

    # --- Documents ---------------------------------------------------------

    def _dir(self, key: Key) -> Path:
        if not valid_key(key):
            raise ValueError("invalid document key")
        return self.docs.joinpath(*key)

    def revisions(self, key: Key) -> list[int]:
        folder = self._dir(key)
        if not folder.is_dir():
            return []
        return sorted(int(p.stem) for p in folder.glob("[0-9]*.json"))

    def owner(self, key: Key) -> str | None:
        index = _read_json(self._dir(key) / "index.json", None)
        return index["owner"] if index else None

    def put(self, key: Key, payload: dict, pushed_by: str) -> dict:
        """Store a new revision. Raises NotOwner if another token owns the
        document."""
        folder = self._dir(key)
        resolved = payload["resolved"]
        with self._lock:
            owner = self.owner(key)
            if owner not in (None, pushed_by):
                raise NotOwner(owner)
            revs = self.revisions(key)
            meta = {
                "id": "/".join(key),
                "slug": self._slug_for(key),
                "rev": (revs[-1] if revs else 0) + 1,
                "pushed_at": datetime.now(UTC).isoformat(timespec="seconds"),
                "owner": pushed_by,
            }
            _write_json(
                folder / f"{meta['rev']:06d}.json",
                {
                    "meta": meta,
                    "source": payload["source"],
                    "captures": payload.get("captures", {}),
                    "resolved": resolved,
                },
            )
            _write_json(folder / "index.json", {**meta, "title": resolved["title"]})
        return meta

    def get(self, key: Key, rev: int | None = None) -> dict | None:
        revs = self.revisions(key)
        if not revs or (rev is not None and rev not in revs):
            return None
        chosen = revs[-1] if rev is None else rev
        return _read_json(self._dir(key) / f"{chosen:06d}.json", None)

    def delete(self, key: Key, deleted_by: str) -> bool:
        """Remove a document with all revisions and retire its slug. Raises
        NotOwner if another token owns it."""
        folder = self._dir(key)
        with self._lock:
            owner = self.owner(key)
            if owner is None:
                return False
            if owner != deleted_by:
                raise NotOwner(owner)
            slugs = _read_json(self.root / "slugs.json", {})
            kept = {s: t for s, t in slugs.items() if tuple(t) != key}
            _write_json(self.root / "slugs.json", kept, private=True)
            shutil.rmtree(folder)
        return True

    def list(self) -> list[dict]:
        entries = [_read_json(p, None) for p in self.docs.glob("*/*/*/index.json")]
        entries = [e for e in entries if e]
        return sorted(entries, key=lambda e: e["pushed_at"], reverse=True)

    # --- Page slugs --------------------------------------------------------

    def _slug_for(self, key: Key) -> str:
        """Return the document's slug, assigning one on first use. The caller
        holds the lock."""
        slugs = _read_json(self.root / "slugs.json", {})
        for slug, target in slugs.items():
            if tuple(target) == key:
                return slug
        while True:
            slug = "".join(secrets.choice(SLUG_ALPHABET) for _ in range(SLUG_LENGTH))
            if slug not in slugs:
                break
        slugs[slug] = list(key)
        _write_json(self.root / "slugs.json", slugs, private=True)
        return slug

    def by_slug(self, slug: str) -> Key | None:
        if not SLUG_RE.match(slug):
            return None
        target = _read_json(self.root / "slugs.json", {}).get(slug)
        return tuple(target) if target else None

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
            "created": datetime.now(UTC).isoformat(timespec="seconds"),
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
