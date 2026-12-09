# SPDX-License-Identifier: MIT

"""On-disk state of the server: documents, page slugs, retention and tokens.

Each document gets two opaque identifiers on creation:
- `id`: 12 random lowercase alphanumerics, used on /api/docs/<id> (logged).
- `slug`: 12 random lowercase letters (~56 bits), used on /<slug> (secret,
  never logged, retired on delete or expiry).

The token that creates a document owns it; only the owner can push new
revisions or delete it. A token's name is its identity.

Layout under the data directory:

    docs/<id>/000001.json     one file per revision
    docs/<id>/index.json      latest revision, owner, expires_at, title
    slugs.json                page slug -> doc id
    tokens.json               token name -> sha256, created
    local.token               optional auto-managed local write token
    .lock                     held while changing any of the above

All but the lock hold a slug or a token and are created 0600.
"""

from __future__ import annotations

import contextlib
import fcntl
import hashlib
import hmac
import json
import os
import re
import secrets
import shutil
from datetime import UTC, datetime, timedelta
from pathlib import Path

from ..config import LOCAL_TOKEN_FILE
from ..document.schema import DOC_ID_RE

TOKEN_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,39}$")
DOC_ID_ALPHABET = "0123456789abcdefghijklmnopqrstuvwxyz"
DOC_ID_LENGTH = 12
# A page is public to whoever knows its slug, so the slug is the secret:
# 12 random letters are about 56 bits.
SLUG_ALPHABET = "abcdefghijklmnopqrstuvwxyz"
SLUG_LENGTH = 12
SLUG_RE = re.compile(r"^[a-z]{8,16}$")
LOCAL_TOKEN_NAME = "local"  # noqa: S105


class NotOwner(Exception):
    def __init__(self, owner: str):
        super().__init__(f"the document belongs to {owner}")
        self.owner = owner


def valid_doc_id(doc_id) -> bool:
    return isinstance(doc_id, str) and bool(DOC_ID_RE.match(doc_id))


def _digest(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def _read_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def _write_text_atomic(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(4)}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)


def _write_json(path: Path, value) -> None:
    _write_text_atomic(path, json.dumps(value, ensure_ascii=False))


class Store:
    def __init__(
        self,
        root: Path,
        default_ttl: int | None = None,
        max_ttl: int | None = None,
    ):
        self.root = Path(root)
        self.docs = self.root / "docs"
        self.default_ttl = default_ttl
        self.max_ttl = max_ttl

    @contextlib.contextmanager
    def _locked(self):
        """Serialize changes across threads and processes: `gc` and `token`
        change the same files as a running server."""
        self.root.mkdir(parents=True, exist_ok=True)
        with open(self.root / ".lock", "a") as f:
            fcntl.flock(f, fcntl.LOCK_EX)
            yield

    # --- Retention ---------------------------------------------------------

    def _compute_expires_at(
        self,
        ttl: int | None,
        now: datetime,
        existing: str | None = None,
        preserve_existing: bool = False,
    ) -> str | None:
        if ttl is None and preserve_existing:
            return existing
        effective = self.default_ttl if ttl is None else ttl
        if self.max_ttl is not None:
            effective = self.max_ttl if effective is None else min(effective, self.max_ttl)
        if effective is None:
            return None
        return (now + timedelta(seconds=effective)).isoformat(timespec="seconds")

    # --- Documents ---------------------------------------------------------

    def _dir(self, doc_id: str) -> Path:
        if not valid_doc_id(doc_id):
            raise ValueError("invalid document id")
        return self.docs / doc_id

    def _new_doc_id(self) -> str:
        while True:
            candidate = "".join(secrets.choice(DOC_ID_ALPHABET) for _ in range(DOC_ID_LENGTH))
            if not (self.docs / candidate).exists():
                return candidate

    def revisions(self, doc_id: str) -> list[int]:
        folder = self._dir(doc_id)
        if not folder.is_dir():
            return []
        return sorted(int(p.stem) for p in folder.glob("[0-9]*.json"))

    def index(self, doc_id: str) -> dict | None:
        if not valid_doc_id(doc_id):
            return None
        return _read_json(self._dir(doc_id) / "index.json", None)

    def owner(self, doc_id: str) -> str | None:
        entry = self.index(doc_id)
        return entry["owner"] if entry else None

    def revision_summaries(self, doc_id: str) -> list[dict]:
        """Return public revision metadata (rev, pushed_at, optional label)
        in ascending revision order. Falls back to scanning revision files for
        documents written before summaries were cached in index.json."""
        if not valid_doc_id(doc_id):
            return []
        entry = self.index(doc_id)
        if entry and isinstance(entry.get("revisions"), list):
            return entry["revisions"]
        summaries: list[dict] = []
        for rev in self.revisions(doc_id):
            stored = _read_json(self._dir(doc_id) / f"{rev:06d}.json", None)
            if not stored:
                continue
            meta = stored.get("meta") or {}
            item: dict = {"rev": rev, "pushed_at": meta.get("pushed_at", "")}
            label = ((stored.get("resolved") or {}).get("anchor") or {}).get("label")
            if label:
                item["label"] = label
            summaries.append(item)
        return summaries

    def _write_revision(
        self,
        doc_id: str,
        slug: str,
        rev: int,
        payload: dict,
        pushed_by: str,
        now: datetime,
        expires_at: str | None,
    ) -> dict:
        folder = self._dir(doc_id)
        resolved = payload["resolved"]
        prior_revisions = self.revision_summaries(doc_id) if rev > 1 else []
        meta = {
            "id": doc_id,
            "slug": slug,
            "rev": rev,
            "pushed_at": now.isoformat(timespec="seconds"),
            "expires_at": expires_at,
            "owner": pushed_by,
        }
        _write_json(
            folder / f"{rev:06d}.json",
            {
                "meta": meta,
                "source": payload["source"],
                "captures": payload.get("captures", {}),
                "resolved": resolved,
            },
        )
        label = (resolved.get("anchor") or {}).get("label")
        rev_entry: dict = {"rev": rev, "pushed_at": meta["pushed_at"]}
        if label:
            rev_entry["label"] = label
        summary = {**meta, "title": resolved["title"], "revisions": [*prior_revisions, rev_entry]}
        if label:
            summary["label"] = label
        _write_json(folder / "index.json", summary)
        return meta

    def _pick_slug_locked(self) -> tuple[str, dict]:
        """Pick an unused slug without writing yet. Caller holds the lock."""
        slugs = _read_json(self.root / "slugs.json", {})
        while True:
            slug = "".join(secrets.choice(SLUG_ALPHABET) for _ in range(SLUG_LENGTH))
            if slug not in slugs:
                return slug, slugs

    def create(
        self,
        payload: dict,
        pushed_by: str,
        ttl: int | None = None,
        now: datetime | None = None,
    ) -> dict:
        """Create a new document at revision 1 with fresh opaque id and slug."""
        ts = now or datetime.now(UTC)
        with self._locked():
            doc_id = self._new_doc_id()
            slug, slugs = self._pick_slug_locked()
            expires_at = self._compute_expires_at(ttl, ts)
            # Write revision and index before exposing the slug so a crash
            # never publishes a dangling slug.
            meta = self._write_revision(doc_id, slug, 1, payload, pushed_by, ts, expires_at)
            slugs[slug] = doc_id
            _write_json(self.root / "slugs.json", slugs)
            return meta

    def update(
        self,
        doc_id: str,
        payload: dict,
        pushed_by: str | None,
        ttl: int | None = None,
        now: datetime | None = None,
        *,
        force: bool = False,
    ) -> dict | None:
        """Store a new revision on an existing document. Returns None if the
        document does not exist; raises NotOwner if another token owns it
        unless `force=True` (local admin). With `force=True` and
        `pushed_by=None`, the existing owner is preserved."""
        if not valid_doc_id(doc_id):
            return None
        ts = now or datetime.now(UTC)
        with self._locked():
            existing = self.index(doc_id)
            if existing is None:
                return None
            if not force and existing["owner"] != pushed_by:
                raise NotOwner(existing["owner"])
            owner = existing["owner"] if (force and pushed_by is None) else pushed_by
            if not owner:
                raise ValueError("owner is required")
            revs = self.revisions(doc_id)
            rev = (revs[-1] if revs else 0) + 1
            expires_at = self._compute_expires_at(
                ttl,
                ts,
                existing=existing.get("expires_at"),
                preserve_existing=True,
            )
            return self._write_revision(
                doc_id, existing["slug"], rev, payload, owner, ts, expires_at
            )

    def get(self, doc_id: str, rev: int | None = None) -> dict | None:
        if not valid_doc_id(doc_id):
            return None
        revs = self.revisions(doc_id)
        if not revs or (rev is not None and rev not in revs):
            return None
        chosen = revs[-1] if rev is None else rev
        return _read_json(self._dir(doc_id) / f"{chosen:06d}.json", None)

    def delete(
        self,
        doc_id: str,
        deleted_by: str | None = None,
        *,
        force: bool = False,
    ) -> bool:
        """Remove a document with all revisions and retire its slug. Raises
        NotOwner if another token owns it unless `force=True` (local admin)."""
        if not valid_doc_id(doc_id):
            return False
        folder = self._dir(doc_id)
        with self._locked():
            owner = self.owner(doc_id)
            if owner is None:
                return False
            if not force and owner != deleted_by:
                raise NotOwner(owner)
            self._remove_locked({doc_id})
            if folder.exists():
                shutil.rmtree(folder)
        return True

    def sweep(self, now: datetime | None = None) -> list[str]:
        """Delete expired documents and retire their slugs. Returns removed
        document ids."""
        if not self.docs.is_dir():
            return []
        ts = now or datetime.now(UTC)
        expired: list[str] = []
        with self._locked():
            for path in sorted(self.docs.glob("*/index.json")):
                entry = _read_json(path, None)
                if not entry:
                    continue
                raw_exp = entry.get("expires_at")
                if not raw_exp:
                    continue
                try:
                    expires = datetime.fromisoformat(raw_exp)
                except (TypeError, ValueError):
                    continue
                if expires <= ts:
                    doc_id = entry.get("id")
                    if valid_doc_id(doc_id):
                        expired.append(doc_id)
            if expired:
                self._remove_locked(set(expired))
                for doc_id in expired:
                    folder = self._dir(doc_id)
                    if folder.exists():
                        shutil.rmtree(folder)
        return expired

    def _remove_locked(self, doc_ids: set[str]) -> None:
        slugs = _read_json(self.root / "slugs.json", {})
        kept = {s: target for s, target in slugs.items() if target not in doc_ids}
        if len(kept) != len(slugs):
            _write_json(self.root / "slugs.json", kept)

    def list(self, owner: str | None = None) -> list[dict]:
        if not self.docs.is_dir():
            return []
        entries = [_read_json(p, None) for p in self.docs.glob("*/index.json")]
        entries = [e for e in entries if e and (owner is None or e.get("owner") == owner)]
        return sorted(entries, key=lambda e: e["pushed_at"], reverse=True)

    # --- Page slugs --------------------------------------------------------

    def by_slug(self, slug: str) -> str | None:
        if not SLUG_RE.match(slug):
            return None
        target = _read_json(self.root / "slugs.json", {}).get(slug)
        return target if valid_doc_id(target) else None

    def resolve_id(self, ref: str) -> str | None:
        """Resolve either an existing document id or a page slug to its id."""
        if valid_doc_id(ref) and self.index(ref) is not None:
            return ref
        return self.by_slug(ref)

    # --- Agent tokens ------------------------------------------------------

    def add_token(self, name: str) -> str:
        if not TOKEN_NAME_RE.match(name):
            raise ValueError("token names are lowercase letters, digits, . _ -")
        with self._locked():
            tokens = _read_json(self.root / "tokens.json", {})
            if name in tokens:
                raise ValueError(f"token {name!r} exists; revoke it first")
            token = f"sidecar_{secrets.token_urlsafe(32)}"
            tokens[name] = {
                "sha256": _digest(token),
                "created": datetime.now(UTC).isoformat(timespec="seconds"),
            }
            _write_json(self.root / "tokens.json", tokens)
            return token

    def ensure_local_token(self) -> tuple[str, Path]:
        """Ensure an auto-managed write token exists for local-server mode,
        storing it in `0600 local.token` under the data directory."""
        token_path = self.root / LOCAL_TOKEN_FILE
        with self._locked():
            if token_path.is_file():
                existing = token_path.read_text(encoding="utf-8").strip()
                if self.check_token(existing) == LOCAL_TOKEN_NAME:
                    return existing, token_path
            tokens = _read_json(self.root / "tokens.json", {})
            token = f"sidecar_{secrets.token_urlsafe(32)}"
            tokens[LOCAL_TOKEN_NAME] = {
                "sha256": _digest(token),
                "created": datetime.now(UTC).isoformat(timespec="seconds"),
            }
            _write_json(self.root / "tokens.json", tokens)
            _write_text_atomic(token_path, token + "\n")
            return token, token_path

    def revoke_token(self, name: str) -> bool:
        with self._locked():
            tokens = _read_json(self.root / "tokens.json", {})
            if tokens.pop(name, None) is None:
                return False
            _write_json(self.root / "tokens.json", tokens)
            return True

    def tokens(self) -> dict:
        return _read_json(self.root / "tokens.json", {})

    @staticmethod
    def read_only(entry: dict) -> bool:
        """Whether a token was issued read-only, before every token could
        write. Such a token is refused: accepting it would let it write."""
        return entry.get("scope") == "read"

    def check_token(self, token: str) -> str | None:
        """Return the name of a valid token."""
        digest = _digest(token)
        found = None
        for name, entry in self.tokens().items():
            if hmac.compare_digest(entry["sha256"], digest) and not self.read_only(entry):
                found = name
        return found
