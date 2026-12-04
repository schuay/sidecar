# Server

Stores pushed walkthroughs and serves the viewer. Standard library only, no
git access: agents resolve documents locally and push the result.

## Running

```sh
explain serve --data data --hostname explain.example.org
explain token add review-agent      # prints the token once
explain token add ci --read-only
explain token list
explain token revoke review-agent
```

State lives in `--data` (default `$EXPLAIN_DATA`, else `./data`). Token
commands edit files there and take effect on a running server. `--hostname`
(or `$EXPLAIN_HOSTNAME`) refuses requests for any other host name. Over
plain http, add `--no-hsts`.

## Documents

A document describes one patchset of one change and is named
`<project>/<change>/<patchset>`, e.g. `v8/8871610/7`. The server checks that
the pushed content describes that change and patchset. A newer patchset is a
new document with its own page.

Each push stores a new revision; pages show the latest. The token that first
pushes a document owns it: only the owner can push to it or delete it. Any
token can read it. A token's name is its identity, so a token reissued under
the same name keeps its documents.

## Routes

| Request | Access | |
|---|---|---|
| `GET /<slug>` | public | The page. |
| `GET /<slug>.json[?rev=N]` | public | What the page shows, with revision number and time. |
| `PUT /api/docs/<id>` | owner's write token | Store a new revision. Returns `id`, `slug`, `path`, `rev`, `owner`. |
| `GET /api/docs/<id>[?rev=N]` | any token | Stored revision: `source`, `captures`, `resolved`, `meta`. |
| `GET /api/docs` | any token | Documents with their slugs and owners. |
| `DELETE /api/docs/<id>` | owner's write token | Remove the document and retire its slug. |

Tokens are sent as `Authorization: Bearer <token>`.

## Security model

A page is public to whoever knows its address. The slug is the only thing
protecting it:

- Slugs are 12 random letters (about 56 bits), assigned on first push.
- Nothing lists or links pages. `/` is a 404, the served HTML is the same
  for every slug, and the document list needs a token.
- Slugs stay out of the server log (it records request targets only for API
  and static routes), out of `Referer` headers (`Referrer-Policy:
  no-referrer`) and out of search engines (noindex, `robots.txt`).
- Unpublishing retires an address. A later push gets a new one.

Whoever receives an address can read the page, and chat clients that preview
links will fetch it. Do not push walkthroughs of changes that must stay
restricted.

The API requires a bearer token on every request: 256 bit, stored hashed,
revocable, read or write. The public JSON omits the agent-side document, the
captures and the owner.

Pushed documents are untrusted. The server accepts only the shape the viewer
expects, with size bounds and https-only links. The viewer escapes all text.
The content security policy forbids inline script and style and third-party
loads. The server sets no cookies and accepts no form posts.

Capture files are named `captures/<name>`, with no part starting with `.`,
and a push may carry only the ones its document references. `pull` writes
them to disk, so the client checks the same rules before writing anything.

The client sends the token only over https, or plain http to loopback
without any proxy, and does not follow redirects.

The container runs as an unprivileged user on a read-only filesystem with
no capabilities.

Not covered: TLS (the proxy terminates it), rate limits beyond the Traefik
middleware in `compose.yaml`, and the proxy's own access log, which records
full paths if enabled.
