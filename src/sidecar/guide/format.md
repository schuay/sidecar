# Document format

A walkthrough is one JSON file with required `"version": 1`.
`sidecar schema` prints the source JSON Schema (`sidecar schema --resolved` for
the resolved interchange form), and the repository has a complete example in
`examples/`. Unknown fields are errors in authoring checks and pushes;
consumers ignore unknown optional fields.

## Top level

| Field | |
|---|---|
| `version` | Required integer, currently `1`. |
| `title` | Heading. |
| `summary` | The page's opening, three required lines: `what` the change does, `why` it is needed, `how` it does it. At most 300 characters of inline markdown each. It replaces `lede`, which is no longer accepted. |
| `anchor` | Optional resolution context (see below). Omit for captures-only walkthroughs. |
| `files` | Optional per changed path (when diffed): `role` (`core`, `support`, `mechanical`, `test`), `note` and `outline` (see below). Sizes come from git. |
| `captures` | One entry per capture file a pane shows, keyed by `captures/<name>`: `command`, the argument list that produced it, and optional `cwd`, the directory it ran in (relative to the document's folder, or starting with `~/` or `/`). `{}` marks a file the author wrote, such as a script a run takes as input. `sidecar capture` writes the entries. |
| `sections` | `id`, `kicker`, `title`, `blocks`. |

Section and figure ids are lowercase letters, digits and dashes, unique
across the document, and not `rail` or `root`.

## Outline

A file's `outline` says what its parts do. The change map shows it when the
file is unfolded: a condensed diff with one short label beside each mark. It
is a list of 1 to 12 marks:

| Field | |
|---|---|
| `from` | Landmark of the line, or of a region's first line, in the file at `anchor.commit`. Searched from the top of the file for every mark. |
| `to` | Optional landmark of a region's last line, searched from `from`'s line. |
| `text` | What the lines do, in at most 80 characters of inline markdown. |

A mark with `to` is a region and is drawn as a brace; one without names a
single line. A region may lie inside one other region; regions that cross
are an error. A region of up to 12 lines is shown whole, a longer one by its
first two lines and its last. Removed lines are shown. A figure that shows
lines of a mark is linked from its label.

## Anchor (optional, progressive layers)

| Field | |
|---|---|
| `root` | Local directory (git checkout or plain folder, relative to the document's folder or absolute). Overridden by `--repo` / `--root` and never pushed. Defaults to the document folder for local files. |
| `commit` | Optional git commit. Source panes read via `git show`. Without `base` or `gerrit`, resolves as a snapshot (no diff marks or `files` map). |
| `base` | Optional git revision (requires `commit`). Marks `+/-` diffs and builds the `files` map for `base..commit`. |
| `gerrit` | Optional `{host, project, number, patchset}` (requires `commit`). Implies `base = commit^` when `base` is omitted and synthesizes Gerrit links and label in resolved form. |
| `component`, `owner` | Optional display metadata. |

Locally, `commit`, `base` and a pane's `rev` may be any git revision. A push
requires full commit hashes: a ref such as `HEAD` would resolve to different
code in each checkout that pulls the document.

## Blocks

| `type` | Fields |
|---|---|
| `prose` | `md` |
| `figure` | `id`, `panes`, optional `title`, `caption`, `notes`, `layout`, `compare`. `layout` is `columns` (default: panes side by side, 1 to 3, notes below) or `stack` (panes one under another, 1 to 8, each note beside the first pane it anchors). `compare: true` on a 2-pane figure marks line-level before/after diffs across the two panes. |
| `aside` | `title`, `blocks`. Collapsed by default; cannot nest. |
| `metrics` | `items`: `label`, `value`, `see` (figure id with a command-backed capture), optional `detail`, `tone` (`good`, `bad`, `neutral`), `match` (exact capture substring if different from `value`) |
| `table` | `columns` (2 to 8 plain-text headers), `rows` (1 to 40: `cells` matching column count, optional `tone`: `default`, `good`, `bad`, `warn`, `muted`, and `see` id), optional `title`, `caption`, `see` |
| `risks` | `items`: `level` (`high`, `medium`, `low`), `title`, `md`, optional `status` and `see` (an id) |
| `skim` | `items`: `path`, `md` |

Text fields (`summary`, `md`, `notes[].text`) take a small
markdown subset: `` `code` ``, `**bold**`, `*italic*`, `^2` for superscript,
`[label](https://...)` for external https links, and in `prose` blocks: blank
lines for paragraphs and `- ` / `1. ` lines for bulleted and numbered lists.
Fenced code blocks, headings (`#`), and tables are not rendered (and warned by
`sidecar check`). `title`, `caption`, and diagram labels are plain text.

## Panes

| `kind` | Fields |
|---|---|
| `source` | Relative `path` (no `..`). Reads from git at `rev` or `anchor.commit`, or from disk under `anchor.root` when no commit is set. With a diff, added lines are marked and `"removed": true` also shows removed lines. Optional `rev` overrides the git revision for one pane. |
| `capture` | `file`: `captures/<name>`, next to the document; no part of the name may start with `.`. How the file was made is in the document's `captures`. Terminal colors in the file are shown; landmarks match the text without them. |
| `diagram` | Either static `nodes` (1 to 16: `id`, `label`, optional `sub`, `tone`, `group` — a plain string cluster label; nodes sharing a `group` render inside a labeled box) + optional `edges` (up to 24: `from`, `to`, optional `label`, `style`), **or** stepped `frames` (2 to 6 frames, each `{nodes, edges?, label?, direction?}`), plus optional `direction` (`TB` or `LR`) and `label`. Notes anchor diagram nodes with `{pane, node}` (or `{pane, frame, node}` on framed diagrams; `frame` defaults to `0`, and `pane` may be omitted when unique). |

`source` and `capture` panes take `ranges` and optional `label` and `lang`
(`cpp`, `js`, `ts`, `py`, `rs`, `go`, `sh`, `asm`, `maglev`, `ir`, `diff`;
default from the file suffix). `diagram` panes do not take `ranges` or `lang`.

`ranges` is a list of up to 12 `[start, end]` pairs, or `[start]` for a
single line. Each end is a landmark (matched within a single line; newlines
are not allowed):

- a line number,
- text the line must contain,
- `^text`, which the line must start with, or
- a list of 2 to 8 texts, searched one after another: each is looked for
  after the line the previous one matched, and the last names the line.
  `["int b()", "^}"]` is the first line starting with `}` after `int b()`;
  `["X", "X"]` is the second `X`.

Ranges are searched in file order: each starts after the previous one ends,
and its end is searched from its start line, so `["text", "text"]` is one
line. If a range's `start` is a text that matches more than one line, the
first is used and the check warns; name an earlier line first to make it
unique. A list does not warn: it already says which occurrence it means.

## Notes

`text`, an optional `status`, `anchors`: a list of `{pane, from, to}` (for
`source` / `capture` panes) or `{pane, node}` (for `diagram` panes), and
an optional `see`: the id of a figure elsewhere that backs the note. `from`
and `to` are landmarks searched among the lines a pane shows (`to` is
optional, searched from `from`'s line inclusive). `pane` is an index into the
figure's panes; without it, the pane is the one whose lines `from` names (or
whose diagram defines `node`), and matching more than one pane is an error. If
`from` is a text that matches several lines, the first is used and the check
warns; if an explicit `to` differs from `from` yet matches the same line, the
check warns.

`status` says how far a claim can be trusted:

- `verified`: checked against a run or a trace. Must reference a command-backed
  capture (one with `command` in `captures`, not `{}`): an anchor in that
  capture pane, or `see` naming a figure with one.
- `unverified`: inferred from reading.
- `review`: needs the reader's judgement.
