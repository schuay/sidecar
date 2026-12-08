# sidecar

Annotated walkthroughs of code changes: related code side by side, notes
anchored to lines in several places at once, real examples, little prose.

A walkthrough is a JSON document of references (paths, text landmarks,
captured output) plus notes. `sidecar` resolves the references against the
change's commit, so the page shows only text that exists there, and a
landmark that no longer matches is an error.

## Use

```sh
uv sync
uv run sidecar guide                 # how to write one, and the format
uv run sidecar init work --repo <v8 checkout> --change https://chromium-review.googlesource.com/c/v8/v8/+/8871610/7
uv run sidecar capture graph.txt --dir work -- d8 --print-maglev-graph test.js
uv run sidecar check work/walkthrough.json                  # no repository needed
uv run sidecar check work/walkthrough.json --resolve        # resolve every reference
uv run sidecar resolve work/walkthrough.json                # resolved JSON interchange form
uv run sidecar show work/walkthrough.json                   # read it as text
uv run sidecar build work/walkthrough.json                  # dist/index.html
```

The example in `examples/` builds with
`uv run sidecar build examples/v8-8871610/walkthrough.json --repo <v8 checkout>`.

With a server:

```sh
export SIDECAR_SERVER=https://sidecar.example.org SIDECAR_TOKEN=sidecar_...
uv run sidecar push work/walkthrough.json               # prints page address and id
uv run sidecar push work/walkthrough.json --id <id>     # push a new revision
uv run sidecar push work/walkthrough.json --ttl 10m     # throwaway artifact
uv run sidecar list
uv run sidecar pull <id> work/
uv run sidecar unpublish <id>
```

Or save named profiles in `~/.config/sidecar/sidecar.toml`. `sidecar profile`
writes the file, readable by you only:

```sh
uv run sidecar profile prod https://sidecar.example.org --token-stdin --default
```

It looks like this:

```toml
default = "prod"

[servers.prod]
url = "https://sidecar.example.org"
token = "sidecar_..."

[servers.local]
url = "http://127.0.0.1:8080"
```

Select a profile with `--server <name>` or `SIDECAR_SERVER=<name>`.

Or run a local server (loopback, auto-managed token, 24h default TTL):

```sh
uv run sidecar serve --local
export SIDECAR_SERVER=http://127.0.0.1:8080
uv run sidecar push work/walkthrough.json
```

In Antigravity, without a server:

```sh
uv run sidecar plugin                         # once, and after updating sidecar
uv run sidecar open work/walkthrough.json     # prints a sidecar:// link
uv run sidecar open https://sidecar.example.org/<page>   # a served page
```

`open` resolves the document, or fetches the served page, and stores it
locally; the link shows it in the side pane of a conversation. Running `open`
again updates the open page. The plugin (`v8-sidecar`) carries its own copy of
this command line and a skill that tells an agent to run it and to reply with
the link, which the user clicks. Whoever only reads walkthroughs installs the
plugin and nothing else.

## Serve

```sh
mkdir data && sudo chown 10001 data
docker compose up -d --build
docker compose exec sidecar python -m sidecar token add review-agent
```

`compose.yaml` expects Traefik in front. Pages are public to whoever knows
their address; everything under `/api/` needs a token, and only a document's
owner can change it.

## More

- [Agent prompt](src/sidecar/guide/prompt.md) — point an agent here to write an effective walkthrough
- [Writing a walkthrough](src/sidecar/guide/authoring.md)
- [Document format](src/sidecar/guide/format.md)
- [Server: documents, routes, security model](docs/server.md)
- [Development](AGENTS.md)

MIT license.
