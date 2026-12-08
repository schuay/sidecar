# Writing an Effective Sidecar Walkthrough

Use this guide when creating or updating a Sidecar walkthrough for a code change,
design explanation, or investigation.

## Goal & Audience

Your job is to let a capable engineer — who may be **new to this subsystem** —
understand the change, verify its evidence, and spot review risks in minimal time.
Every element must earn its space. Never fabricate code, measurements, or claims.

## 1. Learn the exact format first

Run `sidecar guide --brief` for the compact schema, enums, and budgets cheatsheet
and read `sidecar guide` in full for the authoring guide and format reference
(`sidecar schema` prints the JSON Schema).
Do not guess field names or syntax.

## 2. Investigate & capture before writing

1. Initialize the workspace (`sidecar init DIR ...`).
2. Read the actual change from scratch — explain what the code *does*, not just
   what the commit message claims.
3. Produce real evidence with `sidecar capture NAME --dir DIR -- COMMAND...`
   (use `--color=always` for Pinpoint/colored CLI output, `--mask-addresses` for
   disassembly). Author-written input scripts (e.g. a small JS repro) go in
   `captures/` with `{}` in `captures`.
4. Never paste code or output into prose; reference source via path + text
   landmarks and output via captures.

## 3. Choose the right UI elements (plan before writing JSON)

Before drafting `walkthrough.json`, ask what concrete artifact makes this change
click fastest (before/after asm or IR, a minimal example, a state mutation, or a
direct diff) and shape the page around it. Treat the list below as a toolbox,
not a checklist — **skip every primitive that does not earn its space**:

- **`metrics` strip** (top of *Start here* or *Result*): Use whenever you have
  2–6 headline numbers (benchmark deltas, code size, instruction counts) that
  appear verbatim in a command-backed capture figure (`see`). Skip if numbers
  are unverified or there are no quantitative results.
- **`diagram` pane** (`kind: "diagram"`): Use when the reader needs a mental
  model *before* reading dense IR, assembly, or code — boundaries, pipelines,
  CFG diamonds, state machines, dispatch trees. Pair the diagram with the
  corresponding code/repro in the same figure and anchor notes to both
  (`{pane: 0, node: "..."}` + `{pane: 1, from: "..."}`) so connectors trace
  concept to code. Keep to <=8–10 nodes:
  - **Prefer vertical `direction: "TB"`** (<=5 ranks deep) — it stays legible
    without horizontal scrolling and pairs naturally side-by-side (`columns`)
    with code. Condense long chains into 3–5 stages rather than stretching
    horizontally; use `direction: "LR"` only for compact 2–3 rank flows.
  - **Stepped `frames` for state mutations**: When a figure walks through 2–6
    steps that mutate a data structure or graph (e.g. heap sifts, IR rewrites,
    before/after CFG transforms), use `"frames": [{"label": "...", "nodes": [...], "edges": [...]}, ...]`
    instead of static `nodes`/`edges`, and anchor each note with
    `{"pane": 0, "frame": k, "node": "..."}`. Clicking notes or stepping with
    `j`/`k` swaps the diagram to that step's exact state with zero layout jump.
  - Skip diagrams when linear code already tells the story clearly.
- **`table` block** (`type: "table"`): Use for compact structured comparisons —
  allowed vs forbidden traffic, config options, status-code matrices, before/after
  behaviors — with `columns` (2–8), `rows` (`{cells, tone?, see?}`), and optional
  `title`, `caption`, and `see`. Row `tone` (`good`, `bad`, `warn`, `muted`)
  highlights outcomes; `see` links straight to the backing figure.
- **Subsystem glossary `aside`**: When the change uses subsystem-specific IR,
  notation, or invariants unfamiliar to a general reader, place a single
  collapsed `aside` ("Terms used on this page") before the first figure that
  needs them — with plain-English definitions and, if helpful, a compact 3–5
  node horizontal pipeline `diagram` showing where the change runs. Add a
  one-sentence pointer in the opening prose so newcomers open it first.
- **`compare: true`** (2-pane figures): Use *only* when both panes show the same
  code or structured output where most lines stay identical and only a few lines
  change. **Skip** for before/after asm or IR where offsets, registers, or SSA
  node IDs shift on every line — use plain side-by-side panes with anchored
  notes instead.
- **`layout: "stack"` vs `"columns"`**: Use `stack` for step-by-step call chains,
  dataflow across 3+ excerpts, or a wide `LR` diagram above code. Use `columns`
  (default) for before/after, definition/use, or compact diagram + code.
- **Capture `lang`**: Always set `"lang"` on captures that contain code, IR, or
  disassembly (`asm`, `maglev`, `ir`, `cpp`, `js`, `ts`, `py`, `rs`, `go`, `sh`,
  `diff`) — this enables syntax highlighting and hover token-matching across
  registers (`w20`, `d3`) and SSA nodes (`n139` <-> `139:`). Leave `lang` unset
  for plain tables or ANSI-colored Pinpoint output.
- **Multi-segment `ranges`**: Omit irrelevant middle lines by splitting into
  multiple `[start, end]` ranges instead of dumping huge blocks; gaps <=40 lines
  automatically become expandable `▾ N lines` buttons in the viewer.
- **Change Map (`files`), `risks`, and `skim`**: Give every changed file a `role`
  and crisp one-line `note`. Give each `core` file an `outline`: a few marks
  that say what each part of the file does, so the reader can choose what to
  read. Omit `risks` when they add no clarity;
  keep each `risks` item a terse pointer (`see`) rather than re-arguing figure
  notes. Move mechanical/boilerplate files into `skim`.

## 4. Author cleanly & verify as a reader

- **Structure**: Fit the arc to the change rather than forcing a fixed recipe.
  Lead with the concrete effect (e.g. before vs after asm/IR, a minimal repro,
  or changed behavior) before explaining how the code produces it; when commands
  cannot be run, small `{}` illustrative snippets in `captures/` (with `lang`
  and `unverified` notes) still beat abstract prose.
- **Say each thing once**: Let figures and anchored notes carry explanations.
  Skip `prose` blocks that only preview or narrate the figure below them, and do
  not repeat the same claim across `summary`, `prose`, `notes`, and
  `risks`. Let length follow complexity and scope, not padding.
- **Honesty**: Mark `status: "verified"` *only* when backed by a command-backed
  capture (not `{}`). Use `unverified` for reading-only inferences and `review`
  where human judgement is needed.
- **Summary**: `what`, `why`, `how` — one plain sentence each (two at most),
  understandable without knowing the subsystem.
- **Formatting**: Keep `summary` lines and `notes` crisp and within budgets.
  `caption` is plain text — do not put markdown backticks or `**` in captions.
- **Mandatory verification loop**:
  1. Run `sidecar check DIR/walkthrough.json --resolve --strict`. Fix every error
     and address every warning (unused `lang`, noisy `compare`, tall `TB`
     diagrams, markdown in captions, ambiguous landmarks, length budgets).
  2. Read `sidecar show DIR/walkthrough.json --outline` and `--summary` as a
     first-time reader. Cut duplicated claims and figure-narrating prose; split
     any figure trying to explain two ideas.
  3. Publish with `sidecar push` (or `--id <id>` when updating an existing page
     so the URL stays stable and the revision switcher tracks history).
