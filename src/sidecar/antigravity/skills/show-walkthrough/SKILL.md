---
name: show-walkthrough
description: Show and publish sidecar walkthroughs of code changes. Use for any sidecar link, a page address such as https://sidecar.example.org/abcdefghijkl, instead of fetching it or opening a browser. Use when the user asks to show or open a walkthrough from a link, a walkthrough.json file, or a code review that links to one; to publish or push a walkthrough to a server; or to save a sidecar server and token.
---

# Sidecar walkthroughs

A walkthrough is an annotated tour of a code change. The `sidecar` command
shows one in the side pane and publishes one to a server.

The plugin carries the command. This file is at
`PLUGIN/skills/show-walkthrough/SKILL.md`; run the command as
`sh PLUGIN/bin/sidecar`, with the real folder in place of `PLUGIN`. It needs
`python3`, version 3.11 or newer. Below, `sidecar` means that command.

## Network access

These commands make HTTPS requests to the sidecar server: `sidecar open` with
a link, `push`, `list`, `pull` and `unpublish`. Run them with network access
from the start. `sidecar open` with a local document and `sidecar profile`
need none.

Showing a link needs no token and no special headers. If `sidecar open LINK`
fails with `403 Forbidden`, a timeout or a connection error, the request was
most likely blocked on this machine: run it again with network access before
looking for another cause. A link that does not exist fails with `404`.

## Sidecar links

A sidecar link is the address of a published walkthrough: `https://HOST/SLUG`,
where `SLUG` is twelve lowercase letters and nothing follows it but an
optional `?rev=N` or `#...`. Treat a link of that shape as one when the host
name says sidecar, when the user or the text around it calls it a sidecar or
walkthrough link, or when `sidecar push` or `sidecar list` printed it.

Show such a link with the steps below. Do not fetch it yourself and do not
open it in a browser. If you are not sure a link is one, try `sidecar open`:
it fails for anything else.

A link is the page's only protection. Whoever has it can read the page. Give
it to the user, and put it nowhere else unless the user asks, for example to
post it on a review.

## Show a walkthrough

1.  Find what to show:
    -   a sidecar link, or
    -   a `walkthrough.json` document on this machine.

    For a code review, read the review's messages and comments and take the
    sidecar link posted there. If there are several, use the newest. If there
    is none, say so; do not guess one.
2.  Run `sidecar open LINK_OR_DOCUMENT`. It prints one `sidecar://` link.
    Errors and warnings go to stderr; report an error instead of a link.
3.  Reply with that as a markdown link, for example
    `[Walkthrough](sidecar://...)`. The user clicks it to open the pane.

Run `sidecar open` again to update a page that is already open, after the
document or the published page changed.

## Publish a walkthrough

1.  Run `sidecar push DOCUMENT`. It checks the document, resolves its code
    references and stores it on the server. It prints
    `LINK (id ID, rev N)`.
    -   To publish a new revision of a walkthrough that is already on the
        server, add `--id ID`. The link stays the same. Use the id from the
        earlier push, or find it with `sidecar list`. Without `--id`, every
        push makes a new page.
    -   `--server NAME` picks a saved server other than the default.
    -   `--ttl 7d` asks the server to delete the page after that time.
    -   `--repo DIR` names the checkout, when the document does not.
2.  If it reports errors in the document, fix them or report them. Nothing
    was published.
3.  If it says `no server` or `no token`, save a server first (below).
4.  Give the user the link and the id. To show the page as well, run
    `sidecar open` on the document or the link.

`sidecar list` prints what the user's token can see. `sidecar unpublish ID`
deletes a page for good; do it only when asked.

## Save a server and token

Showing a walkthrough needs no token. Publishing does. To save a server:

    printf '%s\n' "$TOKEN" | sidecar profile NAME https://HOST --token-stdin --default

This writes `~/.config/sidecar/sidecar.toml`, readable by the user only. The
token goes in through standard input, never as an argument of `sidecar`. Do
not repeat it in a reply, write it to any other file, or read that file back.
Ask the user for the server address and token; do not guess either.
