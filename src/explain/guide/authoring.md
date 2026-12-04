# Writing a walkthrough

A walkthrough lets a reviewer understand a change in minimal time. The
reader may know nothing about the area. Every element has to earn its
space.

## Workflow

1. `explain init DIR --repo CHECKOUT --change GERRIT_URL` writes
   `DIR/walkthrough.json` with the anchor metadata and file list (or omit
   `--change` for a git diff/snapshot, or omit `--repo` for local files or
   captures only).
2. Read the code. Decide what the reader must understand, and in which order.
3. Produce examples with `explain capture NAME --dir DIR -- COMMAND...`. It
   stores the output and prints a pane to paste into a figure.
4. Write the document. After each edit run `explain check DIR/walkthrough.json`;
   it needs no repository and takes milliseconds.
5. `explain check --repo CHECKOUT ...` resolves every landmark. Fix all
   errors; treat warnings as review comments.
6. `explain show --repo CHECKOUT ...` prints the result as text. Read it as
   the reader would.
7. `explain resolve` writes the resolved JSON interchange form; `explain build`
   writes a self-contained HTML page; `explain push` publishes it.

To update a published walkthrough, pass `--id <id>` (printed by `push` and
`list`) to store a new revision at the same address. For a newer patchset,
start from the old walkthrough (`explain pull ID DIR`), run
`explain check DIR/walkthrough.json --repo CHECKOUT --commit NEW_SHA` to list
what broke, fix it, update `anchor.commit` and `anchor.gerrit.patchset`, and
push without `--id` so the new patchset gets its own document and address.

The token that first pushes a document owns it. Others can read and pull it,
but not push to it or delete it.

## Rules

- Never paste code or output. Reference code by path and landmark, and
  output through capture files. The tools read the text; a landmark that no
  longer matches is an error, which keeps the page true.
- Prefer text landmarks over line numbers: they survive edits elsewhere in
  the file. Pick text that occurs once.
- Order by concept, not by file. Start with the problem, shown on the
  smallest example that has it. Then one section per idea the change
  introduces. Then where to spend attention. Then what to skim.
- Put related code side by side in one figure: the definition and its use,
  before and after, the rule and its test.
- Notes are short, one claim each, anchored to the lines they explain. A
  note without an anchor is usually prose that belongs elsewhere.
- Mark claims honestly: `verified` only when backed by a capture pane (enforced
  by `explain check`), `unverified` when inferred from reading, `review` when
  the reader has to judge. Never mark a claim verified to make the page look
  stronger.
- The attention list names concrete risks, most severe first, each with a
  figure that shows the code.
- Be brief. The check warns when text exceeds its budget.
- Write from a fresh read of the change. An author who wrote the change will
  explain its intent rather than what the code does.
- A published page is public to whoever has its address. Do not publish
  walkthroughs of changes that must stay restricted.
