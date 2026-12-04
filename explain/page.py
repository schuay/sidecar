"""HTML pages: the self-contained build and the pages the server sends."""

from __future__ import annotations

import html
import json
from pathlib import Path

VIEWER = Path(__file__).resolve().parent / "viewer"

SHELL = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
{head}
</head>
<body{body_class}>
{body}
</body>
</html>
"""

VIEWER_BODY = """<div class="shell">
  <aside class="rail" id="rail"></aside>
  <main><div class="col" id="root"></div></main>
</div>"""


def standalone(resolved: dict) -> str:
    """Return one file with styles, script and document inlined."""
    data = json.dumps(resolved, ensure_ascii=False).replace("</", "<\\/")
    css = (VIEWER / "viewer.css").read_text()
    js = (VIEWER / "viewer.js").read_text()
    return SHELL.format(
        title="Walkthrough",
        head=f"<style>\n{css}</style>",
        body_class="",
        body=(f"{VIEWER_BODY}\n<script>window.EXPLAIN_DATA = {data};</script>\n"
              f"<script>\n{js}</script>"),
    )


def served_head(*scripts: str) -> str:
    tags = ['<link rel="stylesheet" href="/static/viewer.css">',
            '<link rel="stylesheet" href="/static/site.css">']
    tags += [f'<script src="/static/{name}" defer></script>' for name in scripts]
    return "\n".join(tags)


def viewer_page() -> str:
    return SHELL.format(title="Walkthrough", head=served_head("viewer.js"),
                        body_class="", body=VIEWER_BODY)


def index_page(entries: list[dict]) -> str:
    rows = []
    for e in entries:
        esc = {k: html.escape(str(v)) for k, v in e.items()}
        rows.append(
            f'<a class="entry" href="/{esc["slug"]}">'
            f'<span class="comp">{esc["component"]}</span>'
            f'<span class="title">{esc["title"]}</span>'
            f'<span class="meta">CL {esc["number"]} &middot; PS{esc["patchset"]}'
            f' &middot; rev {esc["rev"]}</span>'
            f'<span class="when">{esc["pushed_at"][:16].replace("T", " ")}</span>'
            "</a>")
    listing = "\n".join(rows) or '<p class="empty">Nothing pushed yet.</p>'
    body = f"""<main class="site">
<header><h1>Walkthroughs</h1>
<form method="post" action="/logout"><button class="theme">Sign out</button></form>
</header>
<div class="entries">
{listing}
</div>
</main>"""
    return SHELL.format(title="Walkthroughs", head=served_head("theme.js"),
                        body_class="", body=body)


def login_page(next_path: str, error: str = "") -> str:
    note = f'<p class="error">{html.escape(error)}</p>' if error else ""
    body = f"""<main class="site login">
<h1>explain</h1>
<form method="post" action="/login">
<input type="hidden" name="next" value="{html.escape(next_path)}">
<input type="password" name="password" placeholder="Password" autofocus
       autocomplete="current-password" required>
<button>Sign in</button>
{note}
</form>
</main>"""
    return SHELL.format(title="Sign in", head=served_head("theme.js"),
                        body_class="", body=body)
