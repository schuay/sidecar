# Document format

A walkthrough is one JSON file and describes one patchset of one change.
`explain schema` prints its JSON Schema, and the repository has a complete
example in `examples/`. Unknown fields are errors.

On the server, the document is named `<project>/<change>/<patchset>`, e.g.
`v8/8871610/7` for Gerrit project `v8/v8`.

## Top level

| Field | |
|---|---|
| `title`, `lede` | Heading and a two- or three-sentence summary. |
| `change` | `commit`; `host`, `project`, `number`, `patchset` for Gerrit links; optional `component` and `owner` for display; optional `repo`, the local checkout (relative to the document's folder, or absolute), which `--repo` overrides and which is never pushed. |
| `parts` | Up to 6 cards under the summary: `n`, `title`, `text`, `to` (a section or figure id). |
| `files` | Per changed path: optional `role` (`core`, `support`, `mechanical`, `test`) and `note`. Sizes come from git. |
| `sections` | `id`, `kicker`, `title`, `blocks`. |

Section and figure ids are lowercase letters, digits and dashes, unique
across the document, and not `rail` or `root`.

## Blocks

| `type` | Fields |
|---|---|
| `prose` | `md` |
| `figure` | `id`, `panes` (1 to 3), optional `title`, `caption`, `notes` |
| `aside` | `title`, `blocks`. Collapsed by default; cannot nest. |
| `risks` | `items`: `level` (`high`, `medium`, `low`), `title`, `md`, optional `status` and `see` (an id) |
| `skim` | `items`: `path`, `md` |

Text fields take a small markdown subset: `` `code` ``, `**bold**`,
`*italic*`, `^2` for superscript, a blank line for a new paragraph.

## Panes

| `kind` | Fields |
|---|---|
| `source` | `path` in the repository at `change.commit`. Lines the change adds are marked; `"removed": true` also shows removed lines. |
| `capture` | `file`: `captures/<name>`, next to the document; no part of the name may start with `.`. `command` records how it was produced; `explain capture` writes both. |

Both take `ranges` and optional `label` and `lang` (`cpp`, `js`, `maglev`;
default from the file suffix).

`ranges` is a list of up to 12 `[start, end]` pairs. Each end is a landmark:

- a line number, or
- text the line must contain, or
- `^text`, which the line must start with.

Ranges are searched in file order: each starts after the previous one ends,
and its end is searched from its start line, so `["text", "text"]` is one
line.

## Notes

`text`, an optional `status`, and `anchors`: a list of `{pane, from, to}`.
`pane` is an index into the figure's panes; `from` and `to` are landmarks
searched among the lines the pane shows (`to` is optional). If `from`
matches several lines, the first is used and the check warns.

`status` says how far a claim can be trusted:

- `verified`: checked against a run or a trace.
- `unverified`: inferred from reading.
- `review`: needs the reader's judgement.
