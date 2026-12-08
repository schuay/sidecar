# SPDX-License-Identifier: MIT

"""Administration of the documents in a data directory, by whoever can write
it: no token is needed and no owner is checked. Runs under the store's lock,
next to a running server. A document is named by its id or its page slug."""

from __future__ import annotations

from ..document.check import check_push
from ..errors import CheckFailed, SidecarError
from .store import TOKEN_NAME_RE, Store

DEFAULT_OWNER = "admin"


def documents(store: Store) -> list[dict]:
    """Return every stored document with `created`, the time of its first
    revision. They are grouped by owner, oldest first within one."""
    entries = []
    for entry in store.list():
        revisions = store.revision_summaries(entry["id"])
        created = revisions[0]["pushed_at"] if revisions else entry["pushed_at"]
        entries.append({**entry, "created": created})
    return sorted(entries, key=lambda e: (e["owner"], e["created"]))


def find(store: Store, ref: str) -> str:
    """Return the id of the document that `ref` names."""
    doc_id = store.resolve_id(ref)
    if doc_id is None:
        raise SidecarError(f"no document {ref!r}", "check `sidecar admin list`")
    return doc_id


def revision(store: Store, ref: str, rev: int | None = None) -> dict:
    """Return a stored revision, by default the latest."""
    doc_id = find(store, ref)
    stored = store.get(doc_id, rev)
    if stored is None:
        raise SidecarError(f"no revision {rev} of {doc_id}")
    return stored


def publish(
    store: Store,
    payload: dict,
    ref: str | None = None,
    owner: str | None = None,
    ttl: int | None = None,
) -> dict:
    """Store a push payload as a new document, or with `ref` as a new
    revision of that one. The payload is checked as a pushed one is. A new
    document belongs to `owner`, by default 'admin'; a revision keeps its
    document's owner unless `owner` is given. Returns the revision's
    metadata."""
    if owner is not None and not TOKEN_NAME_RE.match(owner):
        raise SidecarError("owner names are lowercase letters, digits, . _ -")
    doc_id = find(store, ref) if ref is not None else None
    problems = check_push(payload)
    if problems:
        raise CheckFailed(problems)
    if doc_id is None:
        return store.create(payload, pushed_by=owner or DEFAULT_OWNER, ttl=ttl)
    meta = store.update(doc_id, payload, pushed_by=owner, ttl=ttl, force=True)
    if meta is None:
        raise SidecarError(f"no document {doc_id!r}", "check `sidecar admin list`")
    return meta


def unpublish(store: Store, ref: str) -> str:
    """Delete a document and retire its page address. Returns its id."""
    doc_id = find(store, ref)
    if not store.delete(doc_id, force=True):
        raise SidecarError(f"no document {ref!r}", "check `sidecar admin list`")
    return doc_id
