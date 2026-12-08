# Writing a walkthrough

A walkthrough lets a reviewer understand a change in minimal time. The
reader may know nothing about the area. Every element has to earn its
space.

## Workflow

1. `sidecar init DIR --repo CHECKOUT --change GERRIT_URL [--commit SHA]` writes
   `DIR/walkthrough.json` with the anchor metadata and file list. Pass
   `--commit SHA` when the CL is fetched into the repo without checking it out
   (otherwise `--commit` defaults to `HEAD`). Omit `--change` for a git
   diff/snapshot, use `--root DIR` for local files, or omit both for captures
   only.
2. Read the code. Decide what the reader must understand, and in which order.
3. Produce examples with `sidecar capture NAME --dir DIR -- COMMAND...`. It
   stores the output, records the command in the document's `captures`, and
   prints a pane, or with `--figure ID` adds it to that figure. A file you
   write yourself, such as the JS a run takes, goes in `captures/` with an
   entry `{}`.
4. Write the document. For code, `sidecar pane DIR/walkthrough.json PATH
   820-830,935 --figure ID` adds a pane showing those lines to a figure, with
   landmarks chosen for you (`--capture` for a capture file). After each edit
   run `sidecar check DIR/walkthrough.json`; it needs no repository and takes
   milliseconds.
5. `sidecar check DIR/walkthrough.json --resolve --strict` resolves every
   landmark using `anchor.root` (pass `--repo` only to override). Fix all
   errors and treat warnings as review comments.
6. `sidecar show DIR/walkthrough.json` prints the result as text (`--summary`
   for pane spans and line counts; `--figure ID` / `--section ID` to inspect
   one part). Read it as the reader would.
7. `sidecar resolve` writes the resolved JSON interchange form; `sidecar build`
   writes a self-contained HTML page; `sidecar push` publishes it (using
   `~/.config/sidecar/sidecar.toml` profiles, `--server`, or `SIDECAR_SERVER` /
   `SIDECAR_TOKEN`). Against a local server (`sidecar serve --local`),
   `--server http://127.0.0.1:8080` reads `local.token` automatically without
   setting `SIDECAR_TOKEN`.

To update a published walkthrough (including for a newer patchset of the same
change), pass `--id <id>` (printed by `push` and `list`) so the address stays
stable and the viewer's rail shows a revision switcher. For a newer patchset,
start from the old walkthrough (`sidecar pull ID DIR`), run
`sidecar check DIR/walkthrough.json --repo CHECKOUT --commit NEW_SHA` to list
what broke, fix it, update `anchor.commit` and `anchor.gerrit.patchset`, and
push with `--id <id>`. For local editing with instant reload, run
`sidecar watch DIR/walkthrough.json`.

Inside Antigravity, with the plugin installed (`sidecar plugin`),
`sidecar open DIR/walkthrough.json` prints a `sidecar://` link that shows the
walkthrough beside the conversation; give the reader that link. Run `open`
again after an edit to update the open page. `sidecar open` also takes the
address of a published page.

The token that first pushes a document owns it. Others can read and pull it,
but not push to it or delete it.

## Page shape

Answer the reader's questions in order: why does this matter, what does it
change, how, and how do we know.

For an optimization the default shape is:

1. Motivation: the benchmark or profile line that makes it matter.
2. The pattern: a tiny runnable example (a few lines of JS, a test), as a
   capture.
3. Before: what happens today, as a captured graph, asm or trace.
4. The change, in small steps: one section per idea, code side by side with
   notes.
5. After: the same example's graph or asm next to the before version, then
   the Pinpoint numbers.

For a fix: the bug, a repro, the root cause, the fix, and the repro or test
failing before and passing after.

These are defaults. Leave out a step that has nothing to show rather than
filling it, and add steps the change needs: an equivalence argument for a
refactor, the data structure for a design change.

If a change bundles several independent changes, give each its own full arc
(why, what, how, proof) with equal weight. The opening lists them; the
closing sums up. If one cannot be measured on its own, its closing says so.
Do not reduce secondary changes to a list of supporting changes.

## Choosing UI elements

Use each element only where it makes the change clearer:

- **`metrics` strip**: Use at the top of *Start here* or *Result* when you
  have 2–6 headline numbers (Pinpoint deltas, code size, instruction counts)
  that appear verbatim in a command-backed capture (`see`). Skip for
  unverified estimates.
- **`diagram` pane**: Use when a reader benefits from a mental model
  (boundaries, pipelines, CFG diamonds, state machines, dispatch trees) before
  reading dense IR, asm, or code. Pair it with the corresponding code/example
  and anchor notes to both (`{pane, node}` and `{pane, from}`) so connectors
  link concept to code. Keep to <=8–10 nodes: prefer vertical `direction: "TB"`
  (<=5 ranks), condensing long chains into 3–5 stages and pairing side-by-side
  (`columns`) with code; use `direction: "LR"` only for compact 2–3 rank flows.
  When a figure traces 2–6 mutations of a data structure or graph (e.g. heap
  sifts, IR rewrites), use `frames: [{label, nodes, edges}, ...]` with
  `{pane, frame, node}` anchors so each note shows its own state. Skip when
  linear code already reads clearly.
- **`table` block**: Use for compact structured comparisons (allowed vs
  forbidden behavior, config keys, status codes) with `columns`, `rows`
  (`{cells, tone?, see?}`), and optional `title`, `caption`, and `see`.
- **Subsystem glossary `aside`**: For readers outside the subsystem, put
  plain-English definitions (and optionally a small 3–5 node pipeline
  `diagram`) in a collapsed `aside` before the first figure that uses them,
  with a one-line signpost in the intro prose.
- **`compare: true`** (2-pane figures): Use when both panes show the same
  code or structured dump where most lines stay identical and only a few
  change. Skip for before/after asm or IR where offsets, registers, or node
  IDs shift on every line — use plain side-by-side panes and anchored notes.
- **`layout: "stack"` vs `"columns"`**: Use `stack` for step-by-step call
  chains, value flow across 3+ excerpts, or a wide `LR` diagram above code.
  Use `columns` (default) for before/after, definition/use, or compact
  diagram + code.
- **`lang` on captures**: Set `lang` (`asm`, `maglev`, `ir`, `cpp`, `js`,
  `ts`, `py`, `rs`, `go`, `sh`, `diff`) on captures containing code, IR, or
  disassembly to enable syntax highlighting and register/node hover-matching.
  Omit `lang` on plain tables and ANSI-colored Pinpoint output.
- **Multi-segment `ranges`**: Split distant excerpts into separate
  `[start, end]` pairs instead of dumping boilerplate; gaps <=40 lines
  automatically become expandable `▾ N lines` controls in the viewer.

## Evidence

- Capture `pp --color=always show-results JOB...` for every Pinpoint number,
  so notes citing it can be `verified` and the page shows its colors. Capture
  the whole output and choose the lines with the pane's ranges rather than
  filtering the command: `grep` does not see text behind color codes.
- Make "before" captures with a build at the change's parent, not a newer
  main; unrelated commits show up as differences. Pin `rev` to a full
  commit hash.
- For asm, keep the offset column and strip addresses; offsets make good
  landmarks and branch targets readable. Measure code size on release builds.
- Time on a shared machine by interleaving runs of both builds in one
  capture.
- Check that the example reaches the changed code, and for a multi-tier
  change, that each tier is exercised.
- Notes cannot anchor on removed lines. To discuss old code, show it in a
  pane with `rev` set to the parent.

## Rules

- Never paste code or output. Reference code by path and landmark, and
  output through capture files. The tools read the text; a landmark that no
  longer matches is an error, which keeps the page true.
- Prefer text landmarks over line numbers: they survive edits elsewhere in
  the file. Pick text that occurs once; if it repeats, name an earlier line
  first, e.g. the function's signature: `["RegExp::Exec(", "Type::IRREGEXP:"]`.
- Order by concept, not by file. Follow the page shape above, then where to
  spend attention, then what to skim.
- Assume a capable reader who is new to the subsystem. Keep a slow, layered
  tempo: a tiny runnable example and what actually happens before any code
  change. Do not stack internal pass and IR names in the opening sentences.
- Define a term in an aside directly before the first figure that needs it,
  and only the terms that figure needs. Keep definitions out of the main
  prose.
- One idea per figure. When a mechanism has a main case plus edge cases (like
  hoisting a check or handling multiple uses), introduce each case with its own
  small example and figure instead of packing all of them into one dense C++
  dump.
- Give every changed file in `files` a role and a one-line note on what it
  contributes. The change map at the top of the page is the reader's first
  overview and the place they return to; the check warns on gaps.
- Give a `core` file an `outline`: what each part of it does, so that the
  reader can choose what to read. A region label names the part ("Helpers
  shared by both passes"); a line label says the one thing to know about
  that line. Labels state what the code is; claims about it belong in
  figure notes, which carry a `status`. Mark the parts, not every hunk: the
  check warns past 8 marks or 60 lines, and a `mechanical` file needs none.
- To follow a path through the code (a call chain, an entry point, how a
  value flows), use a `stack` figure: short excerpts top to bottom, each with
  a few lines of context and its notes beside it.
- Put related code side by side in one figure: the definition and its use,
  before and after, the rule and its test.
- Notes are short, one claim each, anchored to the lines they explain. A
  note without an anchor is usually prose that belongs elsewhere.
- Mark claims honestly: `verified` only when backed by a capture pane, in the
  note's figure or one its `see` names (enforced by `sidecar check`), `unverified` when inferred from reading, `review` when
  the reader has to judge. Never mark a claim verified to make the page look
  stronger.
- The attention list names concrete risks, most severe first, each with a
  figure that shows the code.
- Be brief: every sentence must help the reader. Prose has no length limit,
  but the check warns where layout needs things short: a `summary` line 200
  chars, `note` 240 chars, `risk` 400, 7 notes per figure, and 80 lines per pane.
- Say each thing once: let figures and notes carry explanations instead of
  repeating them in `prose` that only previews the figure below, or re-arguing
  them in `risks`. Omit `risks` when they add no clarity.
- Open with the `summary`: `what` the change does, `why` it is needed, and
  `how` it does it. One sentence each, two at most, in the simplest words
  that are still true; the check warns past 200 characters. A reader who
  stops there should know what the change is. Name no internal pass or type
  that the sentence can do without, and leave numbers to `metrics`. The
  sections expand these lines; they do not repeat them.
- Write plain prose. Describe concepts in
  words and let the figures show the code; do not pack snippets or backticks
  into the summary. Use `` `code` `` sparingly in prose and notes — only for
  exact identifiers or operators that would otherwise be ambiguous, not every
  pass or concept name. Figure `caption` is plain text (no markdown).
- Write from a fresh read of the change. An author who wrote the change will
  explain its intent rather than what the code does.
- A published page is public to whoever has its address. Do not publish
  walkthroughs of changes that must stay restricted.
