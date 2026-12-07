---
name: show-walkthrough
description: Show a sidecar walkthrough of a code change in the side pane. Use when the user asks to show, open or view a walkthrough, from a walkthrough.json, from the address of a served walkthrough page, or from a code review that links to one.
---

# Show a walkthrough

A walkthrough is an annotated tour of a code change. The `sidecar` command
prepares one for the side pane and prints a link that opens it.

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

If the `sidecar` command is missing, say so and stop. Do not install it.
