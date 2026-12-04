# Copyright 2026 The explain developers
# SPDX-License-Identifier: MIT

"""Client side of the server API: push a walkthrough, pull one back."""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from pathlib import Path

from .document.resolve import capture_path, collect_captures, resolve


class ClientError(Exception):
    pass


def default_id(doc: dict) -> str:
    """Return `<project>/<change>`: the document's `id`, else derived from the
    change (v8/v8 change 123 becomes v8/123)."""
    if "id" in doc:
        return doc["id"]
    change = doc["change"]
    return f"{change['project'].split('/')[-1].lower()}/{change['number']}"


def _request(method: str, url: str, token: str, body: bytes | None = None) -> dict:
    request = urllib.request.Request(
        url,
        data=body,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as e:
        try:
            detail = json.loads(e.read())
        except ValueError:
            detail = {}
        lines = [f"{method} {url}: {e.code} {detail.get('error', e.reason)}"]
        lines += [f"  {d}" for d in detail.get("details", [])]
        raise ClientError("\n".join(lines)) from None
    except urllib.error.URLError as e:
        raise ClientError(f"{method} {url}: {e.reason}") from None


def push(
    server: str, token: str, document: Path, repo: str | None = None, doc_id: str | None = None
) -> dict:
    """Resolve `document` locally and store it on the server as a new
    revision. The unresolved document and its capture files travel along so
    that another agent can pull, edit and re-resolve."""
    document = document.resolve()
    doc = json.loads(document.read_text())
    resolved = resolve(doc, document.parent, repo)
    source = {**doc, "change": {k: v for k, v in doc["change"].items() if k != "repo"}}
    payload = {
        "source": source,
        "captures": collect_captures(doc, document.parent),
        "resolved": resolved,
    }
    url = f"{server.rstrip('/')}/api/docs/{doc_id or default_id(doc)}"
    return _request("PUT", url, token, json.dumps(payload, ensure_ascii=False).encode())


def list_docs(server: str, token: str) -> list[dict]:
    return _request("GET", f"{server.rstrip('/')}/api/docs", token)["docs"]


def unpublish(server: str, token: str, doc_id: str) -> None:
    """Delete a document with all revisions. Its page address stops working
    and is not reused."""
    _request("DELETE", f"{server.rstrip('/')}/api/docs/{doc_id}", token)


def pull(server: str, token: str, doc_id: str, target: Path, rev: int | None = None) -> dict:
    """Fetch a stored walkthrough and write its unresolved document and
    capture files into `target`."""
    url = f"{server.rstrip('/')}/api/docs/{doc_id}"
    if rev is not None:
        url += f"?rev={rev}"
    stored = _request("GET", url, token)
    target.mkdir(parents=True, exist_ok=True)
    for name, text in stored["captures"].items():
        path = capture_path(target, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    (target / "walkthrough.json").write_text(
        json.dumps(stored["source"], ensure_ascii=False, indent=2) + "\n"
    )
    return stored["meta"]
