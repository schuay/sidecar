# Copyright 2026 The explain developers
# SPDX-License-Identifier: MIT

"""HTML pages: the self-contained build and the page the server sends."""

from __future__ import annotations

import json
from pathlib import Path

VIEWER = Path(__file__).resolve().parent / "viewer"

SHELL = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex, nofollow">
<title>Walkthrough</title>
{head}
</head>
<body>
<div class="shell">
  <aside class="rail" id="rail"></aside>
  <main><div class="col" id="root"></div></main>
</div>
{scripts}
</body>
</html>
"""


def standalone(resolved: dict) -> str:
    """Return one file with styles, script and document inlined."""
    # Inside <script>, "</script>" ends the element and "<!--<script>" changes
    # how the parser finds the end. JSON may spell every "<" as <.
    data = json.dumps(resolved, ensure_ascii=False).replace("<", "\\u003c")
    renderer_css = (VIEWER / "renderer.css").read_text()
    host_css = (VIEWER / "host.css").read_text()
    renderer_js = (VIEWER / "renderer.js").read_text()
    host_js = (VIEWER / "host.js").read_text()
    return SHELL.format(
        head=f"<style>\n{renderer_css}\n{host_css}</style>",
        scripts=(
            f"<script>window.EXPLAIN_DATA = {data};</script>\n"
            f"<script>\n{renderer_js}</script>\n"
            f"<script>\n{host_js}</script>"
        ),
    )


def viewer_page() -> str:
    """Return the served page. It is the same for every slug; the script
    fetches the document that belongs to the address."""
    return SHELL.format(
        head=(
            '<link rel="stylesheet" href="/static/renderer.css">\n'
            '<link rel="stylesheet" href="/static/host.css">'
        ),
        scripts=(
            '<script src="/static/renderer.js"></script>\n<script src="/static/host.js"></script>'
        ),
    )
