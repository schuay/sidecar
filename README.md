# explain

Annotated walkthroughs of code changes, built for review: related code side
by side, notes anchored to lines in several places at once, real examples,
little prose.

Status: prototype. Python standard library only; the viewer has no
dependencies either.

## How it works

A walkthrough is a JSON document that holds references only: file paths, text
landmarks and capture files, plus notes and prose. Resolving reads the
referenced text from git at the change's commit and from the capture files.
No code or output is authored by hand, and a landmark that no longer matches
is an error.

Agents resolve locally, where the checkout and the builds are, and push the
result. The server stores, validates and renders; it has no git access.

## Client

```sh
python3 -m explain build examples/v8-8871610/walkthrough.json --repo ~/src/v8/main
node tools/smoke.cjs dist/index.html        # runs the page script in Node

export EXPLAIN_SERVER=https://explain.linke.cx
export EXPLAIN_TOKEN=explain_...
python3 -m explain push walkthrough.json --repo ~/src/v8/main
python3 -m explain pull v8/8871610 work/     # document and captures, to edit and push again
python3 -m explain list
python3 -m explain unpublish v8/8871610
```

`push` prints the page address, such as `https://explain.linke.cx/tplpynsucglq`.
Agents address a document by `<project>/<change>`, taken from the document's
`id` or derived from its change (`v8/v8` change 8871610 is `v8/8871610`).
Each push is a new revision at the same address.

## Server

```sh
python3 -m explain token add review-agent    # prints the token once
python3 -m explain token add ci --read-only
python3 -m explain token list
python3 -m explain token revoke review-agent
python3 -m explain serve --hostname explain.linke.cx
```

State lives in `--data` (default `$EXPLAIN_DATA`, else `./data`). The token
commands edit files there and take effect on a running server.

With Docker behind Traefik: see `compose.yaml`, then

```sh
mkdir data && sudo chown 10001 data
docker compose up -d --build
docker compose exec explain python -m explain token add review-agent
```

For local testing over plain http add `--no-hsts`.

### Routes

| Request | Access | |
|---|---|---|
| `GET /<slug>` | public | the page |
| `GET /<slug>.json[?rev=N]` | public | what the page shows: `resolved`, revision number and time |
| `PUT /api/docs/<project>/<change>` | write token | store a new revision; returns `slug`, `path`, `rev` |
| `GET /api/docs/<project>/<change>[?rev=N]` | any token | stored revision: `source`, `captures`, `resolved`, `meta` |
| `GET /api/docs` | any token | list of documents with their slugs |
| `DELETE /api/docs/<project>/<change>` | write token | remove the document and retire its slug |

### Security model

A page is public to whoever knows its address. The slug is the only thing
protecting it, so:

- Slugs are 12 random letters (about 56 bits), assigned on first push.
- Nothing lists or links pages. `/` is a 404, the served HTML is identical
  for every slug, and the list of documents is behind a token.
- Slugs are kept out of places that leak: the server log redacts them,
  `Referrer-Policy: no-referrer` keeps them out of outgoing links, pages are
  marked noindex and `robots.txt` disallows everything.
- `unpublish` retires an address. A later push of the same change gets a new
  one.

Treat a page address like the content itself: whoever receives it can read
the walkthrough, and chat clients that preview links will fetch it. Do not
push walkthroughs of changes that must stay restricted.

Everything under `/api/` requires a bearer token (256 bit, stored hashed,
revocable, read or write). The public JSON omits the agent-side document, the
captures and the name of the pushing token.

Pushed documents are untrusted. The server accepts only the shape the viewer
expects, with size bounds, and only https links. The viewer escapes all text.
A content security policy forbids inline script and style and all third-party
loads. The server sets no cookies and accepts no form posts.

Requests for other host names are refused. The container runs as an
unprivileged user on a read-only filesystem with no capabilities.

Not covered: TLS (Traefik terminates it), rate limits beyond the Traefik
middleware in `compose.yaml`, and Traefik's own access log, which records
full paths if enabled.

## Document

- `change`: commit and the Gerrit coordinates used for links; `repo` is the
  local checkout (or pass `--repo`) and is never sent to the server.
- `files`: role (`core`, `support`, `mechanical`, `test`) and purpose per file.
- `sections[].blocks[]`:
  - `prose`: short markdown.
  - `figure`: 1 to 3 panes with notes.
  - `aside`: collapsed background, containing blocks.
  - `risks`: ranked attention list; each item can link to a figure.
  - `skim`: files that need no attention.

A pane is `source` (a file at the commit; changed lines are marked, `removed`
also shows deleted lines) or `capture` (a file next to the document, such as
d8 output). `ranges` are `[start, end]` pairs; each end is a line number or
text the line must contain (`^` anchors at the start of the line).

A note has `text`, an optional `status` (`verified`, `unverified`, `review`)
and `anchors`: `{pane, from, to}` with the same landmark rules, searched
within the pane.

## Tests

```sh
python3 -m unittest discover -s tests
```

`tools/shot.cjs` takes screenshots through Playwright (`PW_MODULE` and
`PW_CHROME` select the install and browser binary).
