# SPDX-License-Identifier: MIT

"""Settings that more than one side needs: server data directory, local
token path, defaults, the client's `sidecar.toml` profile config, and the
Antigravity plugin's names and folders."""

from __future__ import annotations

import errno
import json
import os
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from .errors import SidecarError

LOCAL_TOKEN_FILE = "local.token"  # noqa: S105
LOCAL_DEFAULT_TTL_SECONDS = 24 * 3600
DEFAULT_SWEEP_INTERVAL_SECONDS = 60.0
CONFIG_FILENAME = "sidecar.toml"
PROFILE_NAME_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]*$")
PLUGIN_NAME = "v8-sidecar"
PLUGIN_SIDECAR = "viewer"


@dataclass(frozen=True)
class ServerProfile:
    url: str
    token: str | None = None


@dataclass(frozen=True)
class ClientConfig:
    default: str | None = None
    servers: dict[str, ServerProfile] = field(default_factory=dict)


def pages_dir() -> Path:
    """Return the folder `sidecar open` writes resolved documents to and the
    Antigravity plugin serves them from. It does not move with
    `$XDG_DATA_HOME`: the plugin is the same files for every user, and its
    backend and manifest can name a folder only relative to the home
    directory."""
    return Path.home() / ".local" / "share" / "sidecar" / "pages"


def plugin_dir() -> Path:
    """Return where Antigravity looks for the plugin."""
    return Path.home() / ".gemini" / "config" / "plugins" / PLUGIN_NAME


def data_dir(local: bool = False) -> Path:
    """Return the server data directory: `$SIDECAR_DATA`, else `./data`, or
    a per-user directory for the local server."""
    env = os.environ.get("SIDECAR_DATA")
    if env:
        return Path(env)
    if not local:
        return Path("data")
    xdg = os.environ.get("XDG_DATA_HOME")
    base = Path(xdg) if xdg else Path.home() / ".local" / "share"
    return base / "sidecar" / "local"


def config_path() -> Path:
    """Return the client config path: `$SIDECAR_CONFIG`, else
    `$XDG_CONFIG_HOME/sidecar/sidecar.toml`, else
    `~/.config/sidecar/sidecar.toml`."""
    env = os.environ.get("SIDECAR_CONFIG")
    if env:
        return Path(env)
    xdg = os.environ.get("XDG_CONFIG_HOME")
    base = Path(xdg) if xdg else Path.home() / ".config"
    return base / "sidecar" / CONFIG_FILENAME


def normalize_url(url: str) -> str:
    """Canonical form of a server base URL for matching against profiles."""
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return url.strip().rstrip("/")
    scheme = parts.scheme.lower()
    host = (parts.hostname or "").lower()
    netloc = f"[{host}]" if ":" in host else host
    if port is not None and not (
        (scheme == "https" and port == 443) or (scheme == "http" and port == 80)
    ):
        netloc = f"{netloc}:{port}"
    return f"{scheme}://{netloc}{parts.path.rstrip('/')}"


def _validate_url(value: object, where: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise SidecarError(f"{where}: url must be a non-empty string")
    url = value.strip()
    try:
        parts = urlsplit(url)
        _ = parts.port
    except ValueError as e:
        raise SidecarError(f"{where}: bad url {url!r}: {e}") from None
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise SidecarError(f"{where}: bad url {url!r}", "expected an https:// or http:// URL")
    return url


def load_client_config(path: Path | None = None) -> ClientConfig:
    """Load the client's `sidecar.toml` profile config. Missing default config
    returns an empty config; an explicit missing path or invalid file raises
    SidecarError."""
    explicit = path is not None or bool(os.environ.get("SIDECAR_CONFIG"))
    target = Path(path) if path is not None else config_path()
    try:
        with target.open("rb") as f:
            raw = tomllib.load(f)
    except FileNotFoundError:
        if explicit:
            raise SidecarError(f"{target}: no such file") from None
        return ClientConfig()
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as e:
        raise SidecarError(f"{target}: {e}") from None

    unknown = sorted(set(raw) - {"default", "servers"})
    if unknown:
        raise SidecarError(
            f"{target}: unknown key(s): {', '.join(unknown)}",
            "supported keys are 'default' and '[servers.<name>]'",
        )

    raw_servers = raw.get("servers", {})
    if not isinstance(raw_servers, dict):
        raise SidecarError(f"{target}: 'servers' must be a table")

    servers: dict[str, ServerProfile] = {}
    for name, entry in raw_servers.items():
        if not PROFILE_NAME_RE.match(name):
            raise SidecarError(
                f"{target}: bad server profile name {name!r}",
                "use letters, digits, . _ -",
            )
        where = f"{target}: [servers.{name}]"
        if not isinstance(entry, dict):
            raise SidecarError(f"{where} must be a table")
        extra = sorted(set(entry) - {"url", "token"})
        if extra:
            raise SidecarError(f"{where}: unknown key(s): {', '.join(extra)}")
        if "url" not in entry:
            raise SidecarError(f"{where}: missing 'url'")
        url = _validate_url(entry["url"], where)
        token = entry.get("token")
        if token is not None and (
            not isinstance(token, str) or not token or any(c.isspace() for c in token)
        ):
            raise SidecarError(f"{where}: token must be a non-empty string without whitespace")
        servers[name] = ServerProfile(url=url, token=token)

    default = raw.get("default")
    if default is not None and (not isinstance(default, str) or default not in servers):
        raise SidecarError(f"{target}: default server {default!r} is not defined under [servers]")

    return ClientConfig(default=default, servers=servers)


def save_client_config(cfg: ClientConfig, path: Path | None = None) -> Path:
    """Write the client's `sidecar.toml`, readable by its owner only since it
    may hold tokens. Returns its path. The file is rewritten, so comments in
    it are lost."""
    target = Path(path) if path is not None else config_path()

    # A JSON string that keeps non-ASCII text as it is is a TOML basic string.
    def quote(value: str) -> str:
        return json.dumps(value, ensure_ascii=False)

    lines = [f"default = {quote(cfg.default)}", ""] if cfg.default else []
    for name, profile in cfg.servers.items():
        lines += [f"[servers.{name}]", f"url = {quote(profile.url)}"]
        if profile.token:
            lines.append(f"token = {quote(profile.token)}")
        lines.append("")
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(target.name + ".partial")
        # Created private, then moved into place: the token is never readable by
        # others, and a reader never sees half a file.
        fd = os.open(partial, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines))
        try:
            # What was written must read back as what was meant.
            if load_client_config(partial) != cfg:
                raise SidecarError(f"{target}: these settings cannot be saved")
        except SidecarError:
            partial.unlink(missing_ok=True)
            raise
        partial.replace(target)
    except OSError as e:
        hint = (
            "the file is not writable; retry outside a read-only sandbox"
            if e.errno in (errno.EROFS, errno.EACCES, errno.EPERM)
            else ""
        )
        raise SidecarError(f"cannot write {target}: {e.strerror or e}", hint) from None
    return target
