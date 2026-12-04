# explain

Annotated walkthroughs of code changes, built for review: related code side
by side, notes anchored to lines in several places at once, real examples,
little prose.

Status: presentation prototype.

## How it works

A walkthrough is a JSON document that holds references only: file paths, text
landmarks and capture files, plus notes and prose. `build.py` resolves the
references against the change's commit and writes one self-contained page. No
code or output is authored by hand, and a landmark that no longer matches
fails the build.

```sh
python3 build.py examples/v8-8871610/walkthrough.json   # writes dist/index.html
node tools/smoke.cjs dist/index.html                    # runs the page script in Node
python3 -m http.server --directory dist 8791
```

The example needs a V8 checkout that has the patchset commit; the path is in
the document's `change.repo`.

## Document

- `change`: repo path, commit, and the Gerrit coordinates used for links.
- `files`: role (`core`, `support`, `mechanical`, `test`) and purpose per file.
- `sections[].blocks[]`:
  - `prose`: short markdown.
  - `figure`: 1 to 3 panes with notes.
  - `aside`: collapsed background, containing blocks.
  - `risks`: ranked attention list; each item can link to a figure.
  - `skim`: files that need no attention.

A pane is `source` (a file at the commit; changed lines are marked, `removed`
also shows deleted lines) or `capture` (a file next to the document, such as
d8 output). `ranges` are `[start, end]` pairs; each end is a line number or
text the line must contain (`^` anchors at the start of the line).

A note has `text`, an optional `status` (`verified`, `unverified`, `review`)
and `anchors`: `{pane, from, to}` with the same landmark rules, searched
within the pane.

## Files

- `build.py`: resolver and page writer (standard library only).
- `template.html`: renderer, no dependencies.
- `tools/smoke.cjs`: script-level check of a built page.
- `tools/shot.cjs`: screenshots through Playwright (`PW_MODULE` and `PW_CHROME` select the
  Playwright install and browser binary).
