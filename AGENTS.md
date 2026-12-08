# AGENTS.md

Guidance for agents working in this repository.

## What this is

`sidecar` turns a JSON document of references into an annotated walkthrough
of a code change, and serves such pages. Read `README.md`, then
`src/sidecar/guide/` and `docs/server.md`.

## Layout

```
src/sidecar/
  cli.py              command line; parses, prints, and starts the server
  operations.py       client operations with plain arguments and results;
                      the layer an MCP server would wrap
  client.py           HTTP calls to the server API
  config.py           shared settings: data directory, local token file,
                      defaults, client `sidecar.toml` profile loading, and
                      the Antigravity plugin's names and folders
  errors.py           SidecarError and subclasses, with hints; Problem
  page.py             HTML assembly: self-contained build, served page,
                      and the files of the Antigravity plugin
  watch.py            loopback live-reload preview server for `watch`
  document/
    schema.py         the document shape, declared once; validation and
                      JSON Schema export are derived from it
    check.py          checks that need no repository: source, resolved,
                      push, pull
    cheatsheet.py     the format on one page, printed from the schema;
                      `guide --brief`
    landmarks.py      the rule that turns a landmark into a line, and back
    compose.py        panes from line numbers; `pane`
    ansi.py           terminal colors of captures, as runs over plain text
    resolve.py        references to text, read through source.py and from
                      capture files
    source.py         a document's anchor: files and diffs from git or a
                      local directory
    paths.py          capture and source paths, kept inside their folder
    gerrit.py         all that is specific to Gerrit: change URLs, links,
                      labels
    langs.py          a pane's language, by file suffix or by content
    text.py           plain-text rendering for `show`
    scaffold.py       `init`
    capture.py        `capture`
  server/
    app.py            HTTP handler and routes
    store.py          documents, ownership, slugs and tokens on disk
    admin.py          administration of stored documents without a token;
                      the layer under the `admin` commands
  guide/              authoring guide and format reference; `sidecar guide`
                      prints them. prompt.md is the prompt to hand an agent
                      that writes a walkthrough
  ui/                 reusable host-free UI elements, tokens, and Walkthrough composer
  host/               web page chrome (web.js, web.css, watch.js) for standalone,
                      served, and watched pages; antigravity.js and
                      antigravity.css for the page inside Antigravity
  antigravity/        the Antigravity plugin, laid out as installed:
                      manifests, a skill for agents, a wrapper for the
                      command line, and main.mjs, a Node backend that serves
                      the viewer and the resolved documents `open` wrote;
                      `plugin` installs it and adds a copy of this package
                      for the wrapper to run
tests/
  helpers.py          a git repository with known changes
  test_document.py    schema, checks, resolving
  test_client.py      operations and command line, against a real server
  test_server.py      server over real HTTP
  test_ui.cjs         unit and contract tests of ui/ elements and Walkthrough in Node
  viewer_smoke.cjs    runs the standalone page scripts in Node against a DOM stand-in
  test_plugin.cjs     Antigravity plugin backend and page scripts in Node,
                      against stand-ins for the host
examples/             complete walkthroughs with their captures
docs/                 server
scripts/              git hook, hook installer, screenshot helper
```

## Commands

```sh
uv sync                                   # once; provides ruff
scripts/install-hooks                     # once; enables the pre-commit hook
uv run python -m unittest discover -s tests
uv run ruff format . && uv run ruff check .
uv run sidecar build examples/v8-8871610/walkthrough.json --repo <v8 checkout>
node tests/test_ui.cjs
node tests/test_plugin.cjs
node tests/viewer_smoke.cjs dist/index.html
```

The pre-commit hook rejects Python that is not ruff-formatted or has lint
findings. It does not cover JavaScript or CSS; match the surrounding style.

## Rules

- Every change must clear a high complexity/payoff bar and preserve or improve
  the architecture (refactor first when a feature would otherwise bend the
  design).
- Standard library only at runtime, in the client and the server. A new
  dependency needs a reason that outweighs installing nothing in the image.
  The Antigravity plugin backend is Node, because the host runs nothing
  else; it uses Node built-ins and the host's `sidecar_sdk` only, and
  resolves and fetches nothing: documents reach it resolved. Its files are
  the same for every user, so the bundle can be shared as installed.
- The viewer has no build step and no runtime package install. Small vendored
  single-file libraries (under `src/sidecar/ui/vendor/`) are allowed only when
  they clear the complexity/payoff bar and stay CSP-clean.
- Displayed code and output is never authored. Documents reference it and
  `resolve.py` reads it. Do not add a block type that carries pasted code.
- The document shape lives in `document/schema.py` only. Client and server
  checks use it; do not add a second, hand-written validator.
- Pushed documents are untrusted input. A new field needs a rejection case in
  `tests/test_server.py`. Links must be https. The viewer escapes all
  document text.
- Served pages run under a content security policy without inline script or
  style. Do not set `style` attributes or inline handlers from the viewer;
  use classes and the CSSOM.
- A page's slug is its only protection. Do not log slugs, list pages, link
  to pages, or put a slug in served HTML. See `docs/server.md`.
- Everything under `/api/` requires a token. Public routes return only what
  the viewer shows. Only a document's owner can change it.
- Store identity and retention live outside the document schema: opaque
  server-assigned ids are separate from secret slugs, and expiry is enforced
  by sweeps rather than read-path 404s.
- New front ends call `operations.py`, not the CLI or the modules below it.
  Administration of a server's documents goes through `server/admin.py`
  the same way; it takes a push payload and resolves nothing.
- New source files start with the SPDX line. `LICENSE` holds the copyright
  notice; files carry none of their own.

## Verification

Run the tests after every change. A test that guards a protection must fail
when the protection is removed; check that when adding one. After a viewer
change, build the example and run the smoke test. The smoke test checks that
the script runs and that every note highlights its lines; it does not check
layout. If a headless browser is unavailable, say that rendering is
unverified.

## Writing

Documentation and comments are short and plain. State what something does
and why; skip summaries, emphasis and filler. Commit messages: a short
imperative title, then why.
