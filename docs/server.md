# Server

Stores pushed walkthroughs and serves the viewer. Standard library only, no
git access and no Gerrit awareness: agents resolve documents locally and push
the result.

## Running

Hosted:

```sh
sidecar serve --data data --hostname sidecar.example.org
sidecar token add review-agent      # prints the token once
sidecar token list
sidecar token revoke review-agent
```

Local admin on the server host (operates directly on `--data` / `$SIDECAR_DATA`
under the store lock, with no HTTP call and no admin bearer token):

```sh
sidecar admin list --data data
sidecar admin pull <id-or-slug> work/ --data data
sidecar admin push work/walkthrough.json --id <id-or-slug> --data data
sidecar admin unpublish <id-or-slug> --data data
```

Local (loopback-only, no HSTS, 24h default TTL, auto-managed `local.token`):

```sh
sidecar serve --local --port 8080
export SIDECAR_SERVER=http://127.0.0.1:8080
sidecar push work/walkthrough.json --ttl 10m
```

State lives in `--data` (default `$SIDECAR_DATA`, else `./data`). With
`--local` it lives in `$SIDECAR_DATA`, else `~/.local/share/sidecar/local`;
`--data` is refused, since clients look for `local.token` there. `token`, `gc`,
and `admin` commands take the same options, edit files there and take effect on
a running server. `--hostname` (or
`$SIDECAR_HOSTNAME`) takes a comma-separated list of host names, refuses
requests for any other, and sets the canonical `url` returned by `/api/docs`
from the first (`https://`, or `http://` with `--no-hsts`). Over plain http,
add `--no-hsts`.

## Client configuration

Clients (`push`, `pull`, `list`, `unpublish`) read optional named server
profiles from `$SIDECAR_CONFIG`, else `$XDG_CONFIG_HOME/sidecar/sidecar.toml`,
else `~/.config/sidecar/sidecar.toml`:

```toml
default = "prod"

[servers.prod]
url = "https://sidecar.example.org"
token = "sidecar_..."

[servers.local]
url = "http://127.0.0.1:8080"
```

`sidecar profile NAME URL [--token-stdin] [--default]` adds or changes a
profile and writes the file `0600`. It reads the token from standard input, so
that the token is not on a command line. It rewrites the file, so comments in
it are lost. If you edit the file by hand, keep it `0600` when it contains
tokens.

- `--server` and `$SIDECAR_SERVER` accept either a profile name or a URL, in
  precedence `--server` > `$SIDECAR_SERVER` > `default`.
- Tokens resolve as `$SIDECAR_TOKEN` > the matched profile's `token` >
  `local.token` (loopback only). A profile's token is only used for that
  profile or a matching URL, never sent to a different `--server` URL.
- `$SIDECAR_HTTP_HELPER` optionally names an external command to execute HTTP
  requests (e.g. through an authenticating proxy). It receives `{method, url,
  headers, body, timeout}` as JSON on stdin and prints either `{"fallback":
  true}` to use the built-in client or `{"status", "reason", "body"}`.

## Documents and retention

Each created document gets two opaque identifiers from the server:

- `id`: 12 random lowercase alphanumerics, used under `/api/docs/<id>` (logged).
- `slug`: 12 random lowercase letters (about 56 bits), used under `/<slug>`
  (secret, never logged, retired on delete or expiry).

`POST /api/docs` creates revision 1; `PUT /api/docs/<id>` pushes a new
revision to an existing document. The token that creates a document owns it:
only the owner can list it, read it by id, push revisions to it or delete it
over `/api/` (local `sidecar admin` sees all documents). To any other token it
answers as a missing document does. Whoever has the slug can read the page, so
any token can also read the stored document by slug. A token's name is its
identity, so a token reissued under the same name keeps its documents.

Retention belongs to the store, not the document schema:

- Pushes may include an optional `ttl` (seconds; `--ttl 10m`, `24h`, `7d`).
- The server applies `--default-ttl` (unlimited by default, 24h with
  `--local`) and optional `--max-ttl`, recording `expires_at` (ISO UTC or
  `null`) in `meta`. `PUT` without `ttl` preserves the existing expiry.
- `expires_at` is exposed in both API responses and public `/<slug>.json`.
- A periodic sweep (`--sweep-interval`, default 60s) and `sidecar gc` delete
  expired documents and retire their slugs. There is no read-path 404 past
  `expires_at` (retention is not a security boundary).

## Routes

| Request | Access | |
|---|---|---|
| `GET /<slug>` | public | The page. |
| `GET /<slug>.json[?rev=N]` | public | What the page shows, with `rev`, `pushed_at`, `expires_at` and public `revisions`. |
| `POST /api/docs` | any token | Create a new document (rev 1). Returns `id`, `slug`, `path`, `rev`, `owner`, `expires_at`, and `url` when `--hostname` is set. |
| `PUT /api/docs/<id>` | owner's token | Store a new revision on an existing document. |
| `GET /api/docs/<id>[?rev=N]` | owner's token | Stored revision: `source`, `captures`, `resolved`, `meta`, `revisions`. |
| `GET /api/docs/<slug>[?rev=N]` | any token | The same, for whoever knows the page's address. |
| `GET /api/docs` | any token | The caller's own documents with their ids, slugs, owners, labels, expiry, and `url` when `--hostname` is set. |
| `DELETE /api/docs/<id>` | owner's token | Remove the document and retire its slug. |

Tokens are sent as `Authorization: Bearer <token>`.

## Security model

A page is public to whoever knows its address. The slug is the only thing
protecting it:

- Slugs are 12 random letters (about 56 bits), assigned on creation.
- Nothing lists or links pages. `/` is a 404, the served HTML is the same
  for every slug, and the document list needs a token.
- Slugs stay out of the server log, out of `Referer` headers
  (`Referrer-Policy: no-referrer`) and out of search engines (noindex,
  `robots.txt`). The log records a request target only if it is a static
  file or an API route whose id is not a live slug: a slug has the form of
  an id and may be sent in place of one.
- Files in the data directory are created 0600; revisions and the index
  hold the slug.
- Unpublishing or expiry sweeps retire an address. Retired slugs are not
  recorded; at 56 bits, drawing one again is negligible.

Whoever receives an address can read the page, and chat clients that preview
links will fetch it. Do not push walkthroughs of changes that must stay
restricted.

The API requires a bearer token on every request: 256 bit, stored hashed,
revocable. Local mode uses the same bearer auth with an
auto-managed `0600 local.token` file that clients only read for loopback
servers. The public JSON omits the agent-side document, the captures and the
owner; a token holder who knows the slug can read them through the API.

Pushed documents are untrusted. The server accepts only the shape the viewer
expects, with size bounds and https-only links. The viewer escapes all text.
The server has no repository, so it cannot check that the resolved form
matches the source: a page shows what its pusher resolved.
The content security policy forbids inline script and style and third-party
loads. The server sets no cookies and accepts no form posts.

A request body that is not read closes the connection, so that it cannot be
taken for the next request when a proxy reuses the connection. Pushes need
`Content-Length`; `Transfer-Encoding` is refused. Errors for malformed
requests and unknown methods carry the same headers as other replies and
quote nothing from the request.

Capture files are named `captures/<name>`, with no part starting with `.`,
and a push may carry only the ones its document references. `pull` writes
them to disk, so the client checks the same rules before writing anything.

A source pane without a commit shows a file of the folder the document is
resolved in, and a push publishes what it shows. `pull` refuses a document
whose such panes name a hidden file (a path part starting with `.`, such as
`.env` or `.git/config`). Other local files a pulled document names are
still read when it is resolved: look at its panes before pushing it.

The client sends the token only over https, or plain http to loopback
without any proxy, and does not follow redirects.

The container runs as an unprivileged user on a read-only filesystem with
no capabilities.

Not covered: TLS (the proxy terminates it), rate limits beyond the Traefik
middleware in `compose.yaml`, and the proxy's own access log, which records
full paths if enabled.
