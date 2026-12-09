# SPDX-License-Identifier: MIT

"""HTML pages and asset assembly for standalone builds, served pages and the
Antigravity plugin."""

from __future__ import annotations

import json
import os
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent
UI = PACKAGE / "ui"
HOST = PACKAGE / "host"

# Ordered lists of UI assets; single source of truth for both standalone HTML
# builds and the server's /static/ bundles.
UI_CSS_FILES = (
    "tokens.css",
    "elements/elements.css",
)
# Vendored libraries, kept apart from our own scripts so that a page can load
# them from elsewhere.
VENDOR_JS_FILES = ("vendor/dagre.min.js",)
UI_JS_FILES = (
    "dom.js",
    "highlight.js",
    "elements/chip.js",
    "elements/path.js",
    "elements/pane.js",
    "elements/diagram.js",
    "elements/figure.js",
    "elements/outline.js",
    "elements/change-map.js",
    "elements/hero.js",
    "elements/blocks.js",
    "walkthrough.js",
)

SHELL = """<!doctype html>
<html lang="en"{html_attrs}>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>Walkthrough</title>
{head}
</head>
<body>
<div class="shell">
  <button type="button" class="rail-toggle" id="rail-toggle"></button>
  <aside class="rail" id="rail"></aside>
  <main><div class="col" id="root"></div></main>
</div>
{scripts}
</body>
</html>
"""


def ui_css() -> str:
    return "\n".join((UI / name).read_text(encoding="utf-8") for name in UI_CSS_FILES)


def vendor_js() -> str:
    override = os.environ.get("SIDECAR_VENDOR_JS", "").strip()
    if override:
        paths = [Path(p) for p in override.split(os.pathsep) if p]
        return "\n".join(p.read_text(encoding="utf-8") for p in paths)
    return "\n".join((UI / name).read_text(encoding="utf-8") for name in VENDOR_JS_FILES)


def ui_js(vendor: bool = True) -> str:
    own = "\n".join((UI / name).read_text(encoding="utf-8") for name in UI_JS_FILES)
    return f"{vendor_js()}\n{own}" if vendor else own


def host_css() -> str:
    return (HOST / "web.css").read_text(encoding="utf-8")


def host_js() -> str:
    return (HOST / "web.js").read_text(encoding="utf-8")


def watch_js() -> str:
    return (HOST / "watch.js").read_text(encoding="utf-8")


# The files a served page loads from /static/: content type and loader.
STATIC = {
    "ui.css": ("text/css; charset=utf-8", ui_css),
    "host.css": ("text/css; charset=utf-8", host_css),
    "ui.js": ("text/javascript; charset=utf-8", ui_js),
    "host.js": ("text/javascript; charset=utf-8", host_js),
}
# The watch page also loads the live-reload driver.
WATCH_STATIC = {**STATIC, "watch.js": ("text/javascript; charset=utf-8", watch_js)}


def standalone(resolved: dict) -> str:
    """Return one file with styles, script and document inlined."""
    # Inside <script>, "</script>" ends the element and "<!--<script>" changes
    # how the parser finds the end. JSON may spell every "<" as \u003c.
    data = json.dumps(resolved, ensure_ascii=False).replace("<", "\\u003c")
    return SHELL.format(
        html_attrs="",
        head=f"<style>\n{ui_css()}\n{host_css()}</style>",
        scripts=(
            f"<script>window.SIDECAR_DATA = {data};</script>\n"
            f"<script>\n{ui_js()}</script>\n"
            f"<script>\n{host_js()}</script>"
        ),
    )


def viewer_page() -> str:
    """Return the served page. It is the same for every slug; the script
    fetches the document that belongs to the address."""
    return SHELL.format(
        html_attrs="",
        head=(
            '<link rel="stylesheet" href="/static/ui.css">\n'
            '<link rel="stylesheet" href="/static/host.css">'
        ),
        scripts=('<script src="/static/ui.js"></script>\n<script src="/static/host.js"></script>'),
    )


def watch_page() -> str:
    """Return the local live-reload preview page for `sidecar watch`."""
    return SHELL.format(
        html_attrs=' data-mode="watch"',
        head=(
            '<link rel="stylesheet" href="/static/ui.css">\n'
            '<link rel="stylesheet" href="/static/host.css">'
        ),
        scripts=(
            '<script src="/static/ui.js"></script>\n'
            '<script src="/static/host.js"></script>\n'
            '<script src="/static/watch.js"></script>'
        ),
    )


def plugin_files(vendor: bool = True) -> dict[str, str]:
    """Return the files the Antigravity plugin serves under /static/, by
    name. The page is the watch page inside the host: /preload.js is the
    host's bridge, and antigravity.js points the live reload at it. Without
    `vendor`, vendor.js is left out, for a backend that serves it from
    elsewhere."""
    names = ("antigravity.css", "antigravity.js", "watch.js")
    index = SHELL.format(
        html_attrs=' data-mode="watch"',
        head=(
            '<link rel="stylesheet" href="/static/ui.css">\n'
            '<link rel="stylesheet" href="/static/host.css">\n'
            '<link rel="stylesheet" href="/static/antigravity.css">\n'
            '<script src="/preload.js"></script>'
        ),
        scripts=(
            '<script src="/static/vendor.js"></script>\n'
            '<script src="/static/ui.js"></script>\n'
            '<script src="/static/host.js"></script>\n'
            '<script src="/static/antigravity.js"></script>\n'
            '<script src="/static/watch.js"></script>'
        ),
    )
    return {
        "index.html": index,
        "ui.css": ui_css(),
        "ui.js": ui_js(vendor=False),
        **({"vendor.js": vendor_js()} if vendor else {}),
        "host.css": host_css(),
        "host.js": host_js(),
        **{name: (HOST / name).read_text(encoding="utf-8") for name in names},
    }
