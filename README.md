# explain

Annotated walkthroughs of code changes: related code side by side, notes
anchored to lines in several places at once, real examples, little prose.

A walkthrough is a JSON document of references (paths, text landmarks,
captured output) plus notes. `explain` resolves the references against the
change's commit, so the page shows only text that exists there, and a
landmark that no longer matches is an error.

## Use

```sh
uv sync
uv run explain guide                 # how to write one, and the format
uv run explain init work --repo ~/src/v8/main --change https://chromium-review.googlesource.com/c/v8/v8/+/8871610/7
uv run explain capture graph.txt --dir work -- d8 --print-maglev-graph test.js
uv run explain check work/walkthrough.json                  # no repository needed
uv run explain check work/walkthrough.json --resolve        # resolve every reference
uv run explain resolve work/walkthrough.json                # resolved JSON interchange form
uv run explain show work/walkthrough.json                   # read it as text
uv run explain build work/walkthrough.json                  # dist/index.html
```

The example in `examples/` builds with
`uv run explain build examples/v8-8871610/walkthrough.json --repo ~/src/v8/main`.

With a server:

```sh
export EXPLAIN_SERVER=https://explain.example.org EXPLAIN_TOKEN=explain_...
uv run explain push work/walkthrough.json               # prints page address and id
uv run explain push work/walkthrough.json --id <id>     # push a new revision
uv run explain push work/walkthrough.json --ttl 10m     # throwaway artifact
uv run explain list
uv run explain pull <id> work/
uv run explain unpublish <id>
```

Or run a local server (loopback, auto-managed token, 24h default TTL):

```sh
uv run explain serve --local
export EXPLAIN_SERVER=http://127.0.0.1:8080
uv run explain push work/walkthrough.json
```

## Serve

```sh
mkdir data && sudo chown 10001 data
docker compose up -d --build
docker compose exec explain python -m explain token add review-agent
```

`compose.yaml` expects Traefik in front. Pages are public to whoever knows
their address; everything under `/api/` needs a token, and only a document's
owner can change it.

## More

- [Writing a walkthrough](src/explain/guide/authoring.md)
- [Document format](src/explain/guide/format.md)
- [Server: documents, routes, security model](docs/server.md)
- [Development](AGENTS.md)

MIT license.
