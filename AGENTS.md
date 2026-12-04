# AGENTS.md

Guidance for agents working in this repository.

## What this is

`explain` turns a JSON document of references into an annotated walkthrough
of a code change, and serves such pages. Read `README.md`, then
`docs/document.md` and `docs/server.md`.

## Layout

```
src/explain/
  cli.py              command line
  client.py           push, pull, list, unpublish over HTTP
  page.py             HTML assembly: self-contained build and served page
  document/
    resolve.py        references to text, read from git and capture files
    validate.py       shape and size checks on pushed documents
  server/
    app.py            HTTP handler and routes
    store.py          documents, slugs and tokens on disk
  viewer/             viewer.js, viewer.css, site.css (served pages only)
tests/
  test_server.py      server tests over real HTTP
  viewer_smoke.cjs    runs the viewer script in Node against a DOM stand-in
examples/             complete walkthroughs with their captures
docs/                 document format, server
scripts/              git hook, hook installer, screenshot helper
```

## Commands

```sh
uv sync                                   # once; provides ruff
scripts/install-hooks                     # once; enables the pre-commit hook
uv run python -m unittest discover -s tests
uv run ruff format . && uv run ruff check .
uv run explain build examples/v8-8871610/walkthrough.json --repo <v8 checkout>
node tests/viewer_smoke.cjs dist/index.html
```

The pre-commit hook rejects Python that is not ruff-formatted or has lint
findings. It does not cover JavaScript or CSS; match the surrounding style.

## Rules

- Standard library only at runtime, in the client and the server. A new
  dependency needs a reason that outweighs installing nothing in the image.
- The viewer has no dependencies and no build step.
- Displayed code and output is never authored. Documents reference it and
  `resolve.py` reads it. Do not add a block type that carries pasted code.
- Pushed documents are untrusted input. A new field needs a check in
  `validate.py` and a rejection case in `tests/test_server.py`. Links must be
  https. The viewer escapes all document text.
- Served pages run under a content security policy without inline script or
  style. Do not set `style` attributes or inline handlers from the viewer;
  use classes and the CSSOM.
- A page's slug is its only protection. Do not log slugs, list pages, link
  to pages, or put a slug in served HTML. See `docs/server.md`.
- Everything under `/api/` requires a token. Public routes return only what
  the viewer shows.
- New source files start with the copyright and SPDX lines.

## Verification

Run the tests after every server or validator change. After a viewer change,
build the example and run the smoke test. The smoke test checks that the
script runs and that every note highlights its lines; it does not check
layout. If a headless browser is unavailable, say that rendering is
unverified.

## Writing

Documentation and comments are short and plain. State what something does
and why; skip summaries, emphasis and filler. Commit messages: a short
imperative title, then why.
