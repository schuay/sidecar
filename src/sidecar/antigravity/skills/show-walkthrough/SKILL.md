---
name: show-walkthrough
description: Show a sidecar walkthrough of a code change in the side pane. Use when the user asks to show or open a walkthrough from a walkthrough.json file, a walkthrough page link, or a code review that links to one. Also use to save a sidecar server and token.
---

# Show a walkthrough

A walkthrough is an annotated tour of a code change. The `sidecar` command
prepares one for the side pane and prints a link that opens it.

The plugin carries the command. This file is at
`PLUGIN/skills/show-walkthrough/SKILL.md`; run the command as
`sh PLUGIN/bin/sidecar`, with the real folder in place of `PLUGIN`. It needs
`python3`, version 3.11 or newer. Below, `sidecar` means that command.

1.  Find what to show:
    -   a `walkthrough.json` document on this machine, or
    -   the address of a served page, `https://HOST/SLUG`. For a code review,
        read the review's messages and comments and take the walkthrough
        address posted there. If there are several, use the newest. If there
        is none, say so; do not guess an address.
2.  Run `sidecar open DOCUMENT_OR_ADDRESS`. It prints one `sidecar://` link.
    Errors and warnings go to stderr; report an error instead of a link.
3.  Reply with that link as a markdown link, for example
    `[Walkthrough](sidecar://...)`. The user clicks it to open the pane.

Run `sidecar open` again to update a page that is already open, after the
document or the served page changed.

The address of a served page is its only protection. Pass it to
`sidecar open` and nowhere else: do not post it or copy it into files.

## Save a server and token

Showing a page needs no token. Publishing does (`sidecar push`, `list`,
`pull`, `unpublish`). To save a server for those, when the user asks:

    printf '%s\n' "$TOKEN" | sidecar profile NAME https://HOST --token-stdin --default

This writes `~/.config/sidecar/sidecar.toml`, readable by the user only. The
token goes in through standard input, never as an argument of `sidecar`. Do
not repeat it in a reply or write it to any other file. Ask the user for the
server address and token; do not guess either.
