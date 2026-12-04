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
uv run explain build examples/v8-8871610/walkthrough.json --repo ~/src/v8/main
open dist/index.html
```

With a server:

```sh
export EXPLAIN_SERVER=https://explain.example.org EXPLAIN_TOKEN=explain_...
uv run explain push walkthrough.json --repo ~/src/v8/main   # prints the page address
uv run explain pull v8/8871610 work/                        # fetch to edit and push again
uv run explain list
uv run explain unpublish v8/8871610
```

## Serve

```sh
mkdir data && sudo chown 10001 data
docker compose up -d --build
docker compose exec explain python -m explain token add review-agent
```

`compose.yaml` expects Traefik in front. Pages are public to whoever knows
their address; everything under `/api/` needs a token.

## More

- [Document format](docs/document.md)
- [Server: routes and security model](docs/server.md)
- [Development](AGENTS.md)

MIT license.
