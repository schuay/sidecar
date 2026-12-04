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
```

`push` prints the page address. Agents address a document by
`<project>/<change>`, taken from the document's `id` or derived from its
change (`v8/v8` change 8871610 is `v8/8871610`). Each push is a new revision.

## Server

```sh
python3 -m explain password                  # reader password, at least 12 chars
python3 -m explain token add review-agent    # prints the token once
python3 -m explain token add ci --read-only
python3 -m explain token list
python3 -m explain token revoke review-agent
python3 -m explain serve --hostname explain.linke.cx
```

State lives in `--data` (default `$EXPLAIN_DATA`, else `./data`). The token
and password commands edit files there and take effect on a running server.

With Docker behind Traefik: see `compose.yaml`, then

```sh
mkdir data && sudo chown 10001 data
docker compose up -d --build
docker compose exec explain python -m explain password
docker compose exec explain python -m explain token add review-agent
```

For local testing over plain http add `--insecure-cookies`.

### API

| Request | Auth | |
|---|---|---|
| `PUT /api/docs/<project>/<change>` | write token | store a new revision; returns `slug`, `path`, `rev` |
| `GET /api/docs/<project>/<change>[?rev=N]` | any token | stored revision: `source`, `captures`, `resolved`, `meta` |
| `GET /api/docs` | any token | list of documents |
| `GET /api/view/<slug>[?rev=N]` | session | what the viewer shows: `resolved`, `meta` |
| `GET /<slug>` | session | the page |

### Security model

- Two separate credentials. Agents hold bearer tokens (256 bit, stored
  hashed, revocable, read or write). Readers hold the password and get a
  session cookie. A session can only read, and only through `/api/view/`.
- Pages live at random 8-letter slugs, assigned on first push. The slug is
  not a credential: every page also requires a session. Without one, an
  existing and a missing page answer identically.
- Pushed documents are untrusted. The server accepts only the shape the
  viewer expects, with size bounds, and only https links. The viewer escapes
  all text. A content security policy forbids inline script and style and all
  third-party loads.
- The session cookie is `HttpOnly`, `Secure`, `SameSite=Lax` and uses the
  `__Host-` prefix, so other subdomains cannot set it. Sign-in is throttled
  after three failures. Form posts from other origins and requests for other
  host names are refused.
- The container runs as an unprivileged user on a read-only filesystem with
  no capabilities.

Not covered: TLS (Traefik terminates it), per-client rate limits beyond the
Traefik middleware in `compose.yaml`, and more than one reader account.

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
