# Copyright 2026 The sidecar developers
# SPDX-License-Identifier: MIT

"""HTTP client for the server API. Document ids are validated by the
caller."""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from urllib.parse import urlsplit, urlunsplit

from .errors import CheckFailed, Problem, SidecarError

TIMEOUT_SECONDS = 60
# The path of a page on the server: a slug.
PAGE_PATH_RE = re.compile(r"^/[a-z]+$")
# Plain http is accepted only where the token cannot leave the machine.
LOOPBACK = {"localhost", "127.0.0.1", "::1"}


class ClientError(SidecarError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Fail on redirects: urllib would resend the token to the new location,
    and the API never redirects."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _opener(scheme: str) -> urllib.request.OpenerDirector:
    # Plain http goes to loopback only, never through a proxy: the proxy would
    # see the token in cleartext. Over https, a proxy only relays a tunnel.
    if scheme == "http":
        return urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)
    return urllib.request.build_opener(_NoRedirect)


def _request(method: str, url: str, token: str | None, body: bytes | None = None) -> dict:
    parts = urlsplit(url)
    if parts.scheme == "http" and parts.hostname not in LOOPBACK:
        raise ClientError(f"refusing to talk to {parts.hostname} over plain http", "use https")
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ClientError(f"bad server URL: {url}")
    request = urllib.request.Request(
        url,
        data=body,
        method=method,
        headers={"Content-Type": "application/json"}
        | ({"Authorization": f"Bearer {token}"} if token else {}),
    )
    try:
        with _opener(parts.scheme).open(request, timeout=TIMEOUT_SECONDS) as response:
            return json.loads(response.read())
    except urllib.error.HTTPError as e:
        with e:
            try:
                detail = json.loads(e.read())
            except ValueError:
                detail = {}
        if not isinstance(detail, dict):
            detail = {}
        message = f"{method} {url}: {e.code} {detail.get('error', e.reason)}"
        details = detail.get("details")
        if isinstance(details, list) and details:
            problems = [Problem.from_dict(d) for d in details if isinstance(d, dict)]
            raise CheckFailed(problems, message) from None
        raise ClientError(message) from None
    except urllib.error.URLError as e:
        raise ClientError(f"{method} {url}: {e.reason}") from None
    except (OSError, ValueError) as e:
        raise ClientError(f"{method} {url}: {e}") from None


def _url(server: str, path: str) -> str:
    return f"{server.rstrip('/')}/api/docs{path}"


def _expect(reply, fields: dict, what: str):
    """Return `reply` if it is an object whose `fields` have the given types."""
    ok = isinstance(reply, dict) and all(
        isinstance(reply.get(name), kind) for name, kind in fields.items()
    )
    if not ok:
        raise ClientError(f"unexpected reply from the server to {what}")
    return reply


def _check_optional_url(reply: dict, what: str) -> dict:
    if "url" not in reply:
        return reply
    url = reply["url"]
    if not isinstance(url, str) or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url):
        raise ClientError(f"unexpected reply from the server to {what}")
    try:
        parts = urlsplit(url)
        _ = parts.port
    except ValueError:
        raise ClientError(f"unexpected reply from the server to {what}") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise ClientError(f"unexpected reply from the server to {what}")
    return reply


def post(server: str, token: str, payload: dict) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode()
    reply = _request("POST", _url(server, ""), token, body)
    return _check_optional_url(_expect(reply, {"id": str, "path": str, "rev": int}, "push"), "push")


def put(server: str, token: str, doc_id: str, payload: dict) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode()
    reply = _request("PUT", _url(server, f"/{doc_id}"), token, body)
    return _check_optional_url(_expect(reply, {"id": str, "path": str, "rev": int}, "push"), "push")


def get(server: str, token: str, doc_id: str, rev: int | None = None) -> dict:
    query = f"?rev={rev}" if rev is not None else ""
    return _request("GET", _url(server, f"/{doc_id}{query}"), token)


def get_page(address: str) -> dict:
    """Fetch the resolved document that the page at `address` shows. A page
    is public to whoever knows its address, so no token is sent."""
    try:
        parts = urlsplit(address)
    except ValueError:
        parts = None
    if parts is None or not PAGE_PATH_RE.match(parts.path):
        raise ClientError("not a page address", "expected https://HOST/SLUG")
    url = urlunsplit((parts.scheme, parts.netloc, f"{parts.path}.json", parts.query, ""))
    return _expect(_request("GET", url, None), {"resolved": dict}, "open")["resolved"]


def list_docs(server: str, token: str) -> list[dict]:
    reply = _expect(_request("GET", _url(server, ""), token), {"docs": list}, "list")
    docs = reply["docs"]
    fields = {"id": str, "slug": str, "rev": int, "title": str}
    return [_check_optional_url(_expect(doc, fields, "list"), "list") for doc in docs]


def delete(server: str, token: str, doc_id: str) -> None:
    _request("DELETE", _url(server, f"/{doc_id}"), token)
