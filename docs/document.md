# Document format

A walkthrough is one JSON file. `examples/v8-8871610/walkthrough.json` is a
complete example.

## Top level

| Field | |
|---|---|
| `title`, `lede` | Heading and one-paragraph summary. |
| `change` | `commit`, plus `host`, `project`, `number`, `patchset` for Gerrit links, and `component`, `owner` for display. `repo` is the local checkout; `--repo` overrides it and it is never sent to a server. |
| `id` | Optional `<project>/<change>` name on the server. Default: last part of `change.project` and `change.number`. |
| `parts` | Up to 6 cards under the summary: `n`, `title`, `text`, `to` (a section id). |
| `files` | Per path: `role` (`core`, `support`, `mechanical`, `test`) and `note`. Sizes come from git. |
| `sections` | `id`, `kicker`, `title`, `blocks`. |

## Blocks

| `type` | Fields |
|---|---|
| `prose` | `md` |
| `figure` | `id`, `title`, `caption`, `panes` (1 to 3), `notes` |
| `aside` | `title`, `blocks`. Collapsed by default. |
| `risks` | `items`: `level` (`high`, `medium`, `low`), `status`, `title`, `md`, `see` (a figure id) |
| `skim` | `items`: `path`, `md` |

Text fields take a small markdown subset: `` `code` ``, `**bold**`,
`*italic*`, `^2` for superscript, blank line for a new paragraph.

## Panes

| `kind` | Fields |
|---|---|
| `source` | `path` in the repository at `change.commit`. Changed lines are marked; `"removed": true` also shows deleted lines. |
| `capture` | `file`, relative to the document. For output such as a d8 graph. `command` records how it was produced. |

Both take `label`, `lang` (`cpp`, `js`, `maglev`; default from the file
suffix) and `ranges`.

`ranges` is a list of `[start, end]`. Each end is a landmark:

- a line number, or
- text the line must contain, or
- `^text` the line must start with.

Ranges are searched in order, and `end` is searched after `start`.

## Notes

`text`, an optional `status`, and `anchors`: a list of `{pane, from, to}`.
`pane` is an index into the figure's panes; `from` and `to` are landmarks
searched within that pane (`to` is optional).

`status` says how far a claim can be trusted:

- `verified`: checked against a run or a trace.
- `unverified`: inferred from reading.
- `review`: needs the reader's judgement.
