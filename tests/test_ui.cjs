// SPDX-License-Identifier: MIT

// Unit and contract tests for src/sidecar/ui/ reusable elements and
// Walkthrough composition.
//
// Usage: node tests/test_ui.cjs

const assert = require('assert');
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const ui = require('../src/sidecar/ui');

class El {
  constructor(tag, ownerDocument) {
    this.tag = tag;
    this.ownerDocument = ownerDocument;
    this.children = [];
    this.attrs = {};
    this.dataset = {};
    this.listeners = {};
    this.className = '';
    this.innerHTML = '';
    this.parent = null;
    this.styleProps = {};
    this.style = {
      setProperty: (k, v) => { this.styleProps[k] = String(v); },
    };
    const self = this;
    this.classList = {
      add: c => { if (!self.has(c)) self.className = `${self.className} ${c}`.trim(); },
      remove: c => { self.className = self.className.split(/\s+/).filter(x => x !== c).join(' '); },
      contains: c => self.has(c),
      toggle: (c, on) => ((on === undefined ? !self.has(c) : on) ? self.classList.add(c) : self.classList.remove(c)),
    };
  }
  has(c) { return this.className.split(/\s+/).includes(c); }
  get id() { return this.attrs.id; }
  setAttribute(k, v) {
    if (k === 'style' || k.startsWith('on')) {
      throw new Error(`CSP violation: setAttribute(${JSON.stringify(k)}, ...)`);
    }
    this.attrs[k] = String(v);
    if (k === 'class') this.className = String(v);
    if (k.startsWith('data-')) this.dataset[k.slice(5)] = String(v);
  }
  removeAttribute(k) {
    delete this.attrs[k];
    if (k.startsWith('data-')) delete this.dataset[k.slice(5)];
  }
  append(...nodes) {
    for (const n of nodes) {
      if (n instanceof El) n.parent = this;
      this.children.push(n);
    }
  }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  removeEventListener(type, fn) {
    if (this.listeners[type]) this.listeners[type] = this.listeners[type].filter(f => f !== fn);
  }
  dispatch(type, event = {}) { for (const fn of this.listeners[type] || []) fn(event); }
  matchesSimple(sel) {
    const tagMatch = sel.match(/^([a-z]+)/);
    if (tagMatch && this.tag !== tagMatch[1]) return false;
    const classes = [...sel.matchAll(/\.([\w-]+)/g)].map(m => m[1]);
    const attrs = [...sel.matchAll(/\[([\w-]+)(?:="([^"]*)")?\]/g)];
    return classes.every(c => this.has(c)) &&
        attrs.every(m => (m[2] === undefined ? m[1] in this.attrs : this.attrs[m[1]] === m[2]));
  }
  matches(sel) {
    const parts = sel.trim().split(/\s+/);
    if (!this.matchesSimple(parts[parts.length - 1])) return false;
    let cur = this.parent;
    for (let i = parts.length - 2; i >= 0; i--) {
      while (cur && !cur.matchesSimple(parts[i])) cur = cur.parent;
      if (!cur) return false;
      cur = cur.parent;
    }
    return true;
  }
  *walk() {
    for (const c of this.children) {
      if (c instanceof El) { yield c; yield* c.walk(); }
    }
  }
  textContent() {
    let out = '';
    for (const c of this.children) {
      if (c instanceof El) out += c.textContent();
      else out += String(c);
    }
    return out + this.innerHTML;
  }
  querySelectorAll(sel) { return [...this.walk()].filter(e => e.matches(sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  closest(sel) { for (let e = this; e; e = e.parent) if (e.matches(sel)) return e; return null; }
  getBoundingClientRect() {
    const idx = this.attrs['data-test-pane'];
    if (idx != null) {
      const i = Number(idx);
      return {left: i * 320, right: i * 320 + 280, top: 0, bottom: 200};
    }
    return {left: 0, right: 900, top: 0, bottom: 200};
  }
  get offsetTop() { return 0; }
  get offsetHeight() { return 20; }
  get scrollTop() { return 0; }
  get clientHeight() { return 100; }
  scrollTo() {}
}

function makeEnv() {
  const listeners = {};
  const observers = [];
  const doc = {
    title: 'Original Host Title',
    documentElement: null,
    createElement: tag => new El(tag, doc),
    createElementNS: (ns, tag) => new El(tag, doc),
    getElementById: () => { throw new Error('UI must not call document.getElementById'); },
    addEventListener: (type, fn) => { (listeners[type] ||= []).push(fn); },
    removeEventListener: (type, fn) => {
      if (listeners[type]) listeners[type] = listeners[type].filter(f => f !== fn);
    },
    dispatch: (type, event = {}) => { for (const fn of [...(listeners[type] || [])]) fn(event); },
    listenerCount: type => (listeners[type] || []).length,
  };
  doc.documentElement = new El('html', doc);
  doc.documentElement.dataset.theme = 'light';

  class FakeResizeObserver {
    constructor(cb) { this.cb = cb; this.disconnected = false; observers.push(this); }
    observe() {}
    disconnect() { this.disconnected = true; }
  }

  global.ResizeObserver = FakeResizeObserver;
  global.requestAnimationFrame = fn => fn();
  return {doc, observers};
}

function sampleFigure() {
  return {
    type: 'figure',
    id: 'fig-1',
    title: 'Before and after',
    caption: 'Two panes',
    panes: [
      {
        kind: 'source',
        label: 'Change',
        path: 'src/a.cc',
        lang: 'cpp',
        rev: 'PS3',
        link: 'https://review.example.org/c/v8/v8/+/42/3/src/a.cc#1',
        segments: [
          {
            start: 1,
            end: 2,
            rows: [
              {n: 1, t: 'ctx', text: 'int a() {'},
              {t: 'del', text: '  return 1;'},
              {n: 2, t: 'add', text: '  return 10;'},
            ],
          },
          {start: 10, end: 10, rows: [{n: 10, t: 'ctx', text: '}'}]},
        ],
      },
      {
        kind: 'capture',
        path: 'captures/g.graph',
        lang: 'maglev',
        command: 'd8 --print-maglev-graph test.js',
        segments: [
          {start: 1, end: 1, rows: [{n: 1, t: 'ctx', text: '1: n4 Int32Add [0, 10]'}]},
        ],
      },
    ],
    notes: [
      {
        text: 'Cross-pane note.',
        status: 'verified',
        anchors: [
          {pane: 0, start: 2, end: 2},
          {pane: 1, start: 1, end: 1},
        ],
      },
    ],
  };
}

function sampleGerritDoc() {
  return {
    version: 1,
    title: 'Fix range propagation',
    summary: {what: 'Short summary.', why: 'Why.', how: 'How.'},
    anchor: {
      commit: 'abc1234',
      label: 'CL 42 · PS3',
      component: 'maglev',
      owner: 'dev',
      link: 'https://review.example.org/c/v8/v8/+/42',
    },
    files: [
      {
        path: 'src/a.cc',
        added: 5,
        removed: 2,
        role: 'core',
        note: 'Main change',
        link: 'https://review.example.org/c/v8/v8/+/42/3/src/a.cc',
      },
    ],
    sections: [
      {
        id: 'sec-1',
        kicker: 'Part 1',
        title: 'First section',
        blocks: [
          {type: 'prose', md: 'Some `code` and **bold**.'},
          sampleFigure(),
          {
            type: 'aside',
            title: 'Details',
            blocks: [
              {type: 'prose', md: 'Collapsed text.'},
              {
                type: 'figure',
                id: 'fig-aside',
                panes: [{
                  kind: 'capture',
                  path: 'captures/a.txt',
                  lang: '',
                  segments: [{start: 1, end: 1, rows: [{n: 1, t: 'ctx', text: 'ok'}]}],
                }],
              },
            ],
          },
          {
            type: 'risks',
            items: [{level: 'high', status: 'review', title: 'Watch overflow', md: 'Check.', see: 'fig-1'}],
          },
          {
            type: 'skim',
            items: [{path: 'src/b.h', md: 'Header only.'}],
          },
        ],
      },
    ],
  };
}

const tests = [];
function test(name, fn) { tests.push({name, fn}); }

test('reusable elements mount standalone without Walkthrough', () => {
  const {doc, observers} = makeEnv();
  const opened = [];
  const navigated = [];

  // StatusChip
  const chip = ui.StatusChip('verified', {document: doc});
  assert.strictEqual(chip.className, 'sc-chip verified');
  assert.strictEqual(ui.StatusChip('unknown', {document: doc}), null);

  // PathLabel
  const pathEl = ui.PathLabel('src/maglev/opt.cc', {document: doc});
  assert.strictEqual(pathEl.className, 'sc-path');
  assert.strictEqual(pathEl.querySelector('b').textContent(), 'opt.cc');

  // CodePane standalone with onOpenLocation
  const pane = ui.CodePane(sampleFigure().panes[0], {
    document: doc,
    onOpenLocation: loc => opened.push(loc),
  });
  assert.strictEqual(pane.className, 'sc-pane');
  assert.strictEqual(pane.querySelectorAll('.sc-gap').length, 1);
  pane.querySelector('.sc-src-btn').dispatch('click');
  assert.strictEqual(opened.length, 1);
  assert.strictEqual(opened[0].path, 'src/a.cc');

  // Figure standalone manages its own ResizeObserver + Escape listener
  const fig = ui.Figure(sampleFigure(), {document: doc});
  assert.strictEqual(observers.length, 1);
  assert.strictEqual(doc.listenerCount('keydown'), 1);
  const note = fig.element.querySelector('.sc-note');
  note.dispatch('click');
  assert.ok(note.has('pinned'));
  doc.dispatch('keydown', {key: 'Escape'});
  assert.ok(!note.has('pinned'));
  fig.destroy();
  assert.strictEqual(observers[0].disconnected, true);
  assert.strictEqual(doc.listenerCount('keydown'), 0);

  // ChangeMap standalone
  assert.strictEqual(ui.ChangeMap([], {document: doc}), null);
  const map = ui.ChangeMap(sampleGerritDoc().files, {
    document: doc,
    onOpenLocation: loc => opened.push(loc),
  });
  map.querySelector('.sc-file-btn').dispatch('click');
  assert.strictEqual(opened[1].kind, 'file');

  // Aside containing a nested Figure cleans up its child observer on destroy()
  const aside = ui.Aside({
    type: 'aside',
    title: 'Nested',
    blocks: [sampleFigure()],
  }, {document: doc});
  assert.strictEqual(observers.length, 2);
  assert.strictEqual(doc.listenerCount('keydown'), 1);
  aside.destroy();
  assert.strictEqual(observers[1].disconnected, true);
  assert.strictEqual(doc.listenerCount('keydown'), 0);

  // RiskList standalone with onNavigate
  const risks = ui.RiskList({
    items: [{level: 'medium', title: 'R', md: 'M', see: 'target-1'}],
  }, {document: doc, onNavigate: id => navigated.push(id)});
  risks.querySelector('.sc-see').dispatch('click', {preventDefault() {}});
  assert.deepStrictEqual(navigated, ['target-1']);

  // A note's evidence link navigates like a risk's
  const withSee = sampleFigure();
  withSee.notes[0].see = 'target-2';
  const seeFig = ui.Figure(withSee, {document: doc, onNavigate: id => navigated.push(id)});
  const seeLink = seeFig.element.querySelector('.sc-note .sc-see');
  assert.strictEqual(seeLink.attrs.href, '#target-2');
  seeLink.dispatch('click', {preventDefault() {}});
  assert.deepStrictEqual(navigated, ['target-1', 'target-2']);
  assert.strictEqual(ui.Figure(sampleFigure(), {document: doc}).element.querySelector('.sc-see'), null);

  // A stacked figure puts each pane in a step with its notes beside it: a
  // note goes to the first pane it anchors, one without anchors after all.
  const stackFig = sampleFigure();
  stackFig.layout = 'stack';
  stackFig.notes.push({text: 'Second pane only.', anchors: [{pane: 1, start: 1, end: 1}]});
  stackFig.notes.push({text: 'Unanchored.', anchors: []});
  const stack = ui.Figure(stackFig, {document: doc});
  const stepEls = stack.element.querySelectorAll('.sc-step');
  assert.strictEqual(stepEls.length, 2);
  assert.strictEqual(stack.element.querySelector('.sc-panes').has('stack'), true);
  const besides = stepEls.map(step => step.querySelectorAll('.sc-note').map(n => n.attrs['data-i']));
  assert.deepStrictEqual(besides, [['0'], ['1']]);
  const trailing = stack.element.children.filter(c => c.has && c.has('sc-notes'));
  assert.deepStrictEqual(trailing.map(t => t.querySelectorAll('.sc-note').length), [1]);
  // Hovering a note inside the panes keeps it active.
  const beside = stepEls[1].querySelector('.sc-note');
  beside.dispatch('mouseenter');
  stack.element.querySelector('.sc-panes').dispatch('mouseover', {target: beside});
  assert.ok(beside.has('on'));
  assert.ok(stack.element.has('active'));
  stack.destroy();

  // A captured line's colored runs become classed spans; text stays escaped,
  // unknown styles get no class, and malformed runs leave the line plain.
  assert.strictEqual(
      ui.highlight('a <b> ok', '', [{start: 2, end: 5, style: ['green', 'bold']}]),
      'a <span class="sc-ansi-green sc-ansi-bold">&lt;b&gt;</span> ok');
  assert.strictEqual(ui.highlight('ab', '', [{start: 0, end: 1, style: ['x" onclick="y']}]), 'ab');
  assert.strictEqual(ui.highlight('ab', '', [{start: 1, end: 9, style: ['red']}]), 'ab');
  assert.strictEqual(
      ui.highlight('abc', '', [{start: 0, end: 2, style: ['red']}, {start: 1, end: 3, style: ['red']}]),
      'abc');

  // Block dispatcher ignores unknown types
  assert.strictEqual(ui.Block({type: 'unknown_future'}, {document: doc}), null);
});

test('inline markdown protects code spans and renders safe https links only', () => {
  // Operators and superscripts inside backticks are never interpreted.
  assert.strictEqual(
      ui.inline('Check `int* a = *b; x^2` and **bold** *em* 2^50.'),
      'Check <code>int* a = *b; x^2</code> and <b>bold</b> <i>em</i> 2<sup>50</sup>.');
  // Safe https link renders with rel=noopener noreferrer; URLs with * or ^ stay intact.
  const linked = ui.inline('See [the **spec**](https://example.org/a*b*c?x=1&y=2^3).');
  assert.ok(linked.includes('href="https://example.org/a*b*c?x=1&amp;y=2^3"'), linked);
  assert.ok(linked.includes('rel="noopener noreferrer"'), linked);
  assert.ok(linked.includes('>the <b>spec</b></a>'), linked);
  // Links inside backticks and non-https links do not become anchors.
  const safe = ui.inline('`[x](https://example.org)` [bad](javascript:alert(1)) [http](http://example.org)');
  assert.ok(!safe.includes('<a '), safe);
  // Bold, italic, and link labels can wrap inline code spans without breaking href safety.
  assert.strictEqual(
      ui.inline('**Seed (`d`)** and [`foo`](https://example.org)'),
      '<b>Seed (<code>d</code>)</b> and <a class="sc-link" href="https://example.org" target="_blank" rel="noopener noreferrer"><code>foo</code></a>');
  // Nested italic inside bold works, and bare multiplication does not italicize.
  assert.strictEqual(
      ui.inline('**swap with `back()`, then sift up *or* down**; 2*i + 1 and 2*i + 2'),
      '<b>swap with <code>back()</code>, then sift up <i>or</i> down</b>; 2*i + 1 and 2*i + 2');
  assert.ok(!ui.inline('[x](https://example.org/`y`)').includes('href="https://example.org/<code>'));

  // paragraphs() renders ordered and bulleted markdown lists as <ol>/<ul>.
  const {doc} = makeEnv();
  const {paragraphs} = ui.createDom(doc);
  const blocks = paragraphs('Intro:\n1. **One (`a`)**\n2. Two *em*\n\n- Bullet A\n- Bullet B');
  assert.deepStrictEqual(blocks.map(b => b.tag), ['p', 'ol', 'ul']);
  assert.strictEqual(blocks[1].children.length, 2);
  assert.strictEqual(blocks[1].children[0].tag, 'li');
  assert.ok(blocks[1].children[0].innerHTML.includes('<b>One (<code>a</code>)</b>'));
  assert.strictEqual(blocks[2].children.length, 2);
});

test('syntax highlighting covers extended languages and hover token matching', () => {
  const {doc} = makeEnv();
  // Python # comments, Rust/Go/TS/sh keywords, asm registers, IR SSA refs, Maglev def/use tagging.
  assert.ok(ui.highlight('def foo(x): # note', 'py').includes('sc-tok-com'));
  assert.ok(ui.highlight('fn bar(val: i32)', 'rs').includes('sc-tok-kw'));
  assert.ok(ui.highlight('mov x0, x1 ; copy', 'asm').includes('data-tok="x0"'));
  const maskedAsm = ui.highlight('0x\u2026   100  1e620123       scvtf d3, w9', 'asm');
  assert.ok(maskedAsm.includes('sc-tok-dim') &&
      maskedAsm.includes('sc-tok-kw" data-tok="scvtf">scvtf</span>') &&
      maskedAsm.includes('data-tok="d3"'), maskedAsm);
  assert.ok(ui.highlight('%res = add i32 %a, %b', 'ir').includes('data-tok="%res"'));
  assert.ok(ui.highlight('+added', 'diff').includes('sc-ansi-green'));
  // Maglev node def `20:` and ref `n20` share `data-tok="n20"`; block `b4` tagged `b4`.
  const defHtml = ui.highlight('  20: Load [n14]', 'maglev');
  const useHtml = ui.highlight('  - n20 -> Jump b4', 'maglev');
  assert.ok(defHtml.includes('data-tok="n20"'), defHtml);
  assert.ok(useHtml.includes('data-tok="n20"'), useHtml);
  assert.ok(useHtml.includes('data-tok="b4"'), useHtml);

  // CodePane hover token matching highlights occurrences only when >= 2 exist.
  const pane = ui.CodePane(sampleFigure().panes[1], {document: doc});
  const inner = pane.querySelector('.sc-code-inner');
  const code = pane.querySelector('.sc-code');
  const tokA = doc.createElement('span'); tokA.setAttribute('data-tok', 'n20');
  const tokB = doc.createElement('span'); tokB.setAttribute('data-tok', 'n20');
  const tokSolo = doc.createElement('span'); tokSolo.setAttribute('data-tok', 'onlyOnce');
  inner.append(tokA, tokB, tokSolo);

  code.dispatch('mouseover', {target: tokSolo});
  assert.ok(!tokSolo.has('sc-tok-match'));

  code.dispatch('mouseover', {target: tokA});
  assert.ok(tokA.has('sc-tok-match'));
  assert.ok(tokB.has('sc-tok-match'));

  code.dispatch('mouseleave');
  assert.ok(!tokA.has('sc-tok-match'));
  assert.ok(!tokB.has('sc-tok-match'));
});

test('Phase 2: path shortening, ChangeMap folding, expandable command, overlapping notes, stack links', () => {
  const {doc} = makeEnv();

  // shortDir collapses middle segments only when >= 3 directory levels deep.
  assert.strictEqual(ui.shortDir('src/maglev/'), 'src/maglev/');
  assert.strictEqual(ui.shortDir('src/sidecar/ui/elements/'), 'src/\u2026/elements/');

  // ChangeMap folds when > 10 files, keeping core files visible.
  const manyFiles = Array.from({length: 12}, (_, i) => ({
    path: `src/f${i}.cc`, added: 1, removed: 0, role: i === 11 ? 'core' : 'mechanical', note: `n${i}`,
  }));
  const map = ui.ChangeMap(manyFiles, {document: doc});
  assert.ok(map.has('folded'));
  const fileEls = map.querySelectorAll('.sc-file');
  assert.ok(!fileEls[11].has('sc-file-extra'), 'core file should stay visible when folded');
  const moreBtn = map.querySelector('.sc-map-more');
  assert.ok(moreBtn);
  moreBtn.dispatch('click');
  assert.ok(!map.has('folded'));

  // Command footer toggles expanded class on click and copy button stops propagation.
  const pane = ui.CodePane(sampleFigure().panes[1], {document: doc});
  const cmd = pane.querySelector('.sc-cmd');
  cmd.dispatch('click');
  assert.ok(cmd.has('expanded'));
  let stopped = false;
  pane.querySelector('.sc-cmd-copy').dispatch('click', {stopPropagation: () => { stopped = true; }});
  assert.strictEqual(stopped, true);

  // Overlapping notes on the same line attach multiple badges and allow direct + cycling pin.
  const overlapFig = sampleFigure();
  overlapFig.notes.push({
    text: 'Second note on line 2.',
    anchors: [{pane: 0, start: 2, end: 2}],
  });
  const fig = ui.Figure(overlapFig, {document: doc});
  const row2 = fig.element.querySelector('.sc-row[data-n="2"]');
  const badges = row2.querySelectorAll('.sc-badge');
  assert.strictEqual(badges.length, 2);
  assert.ok(row2.querySelector('.sc-mk').has('multi'));
  // Click badge 2 directly -> pins note 1.
  fig.element.querySelector('.sc-panes').dispatch('click', {target: badges[1]});
  assert.ok(fig.element.querySelectorAll('.sc-note')[1].has('pinned'));
  // Click row again -> cycles past last note to unpin, then pins note 0, then note 1.
  fig.element.querySelector('.sc-panes').dispatch('click', {target: row2});
  assert.ok(!fig.element.querySelectorAll('.sc-note')[1].has('pinned'));
  fig.element.querySelector('.sc-panes').dispatch('click', {target: row2});
  assert.ok(fig.element.querySelectorAll('.sc-note')[0].has('pinned'));
  fig.element.querySelector('.sc-panes').dispatch('click', {target: row2});
  assert.ok(fig.element.querySelectorAll('.sc-note')[1].has('pinned'));
  fig.destroy();

  // Stacked figure draws vertical left-gutter SVG connectors when a note spans panes.
  const stackFig = sampleFigure();
  stackFig.layout = 'stack';
  const sfig = ui.Figure(stackFig, {document: doc});
  sfig.element.querySelector('.sc-note').dispatch('click');
  assert.ok(sfig.element.querySelectorAll('svg.sc-links path').length >= 2);
  assert.strictEqual(sfig.element.querySelectorAll('svg.sc-links circle').length, 2);
  sfig.destroy();
});

test('Phase 3: keyboard stepping, deep-link note focus, and expandable context gaps', () => {
  const {doc} = makeEnv();
  const root = doc.createElement('div');
  const pinnedEvents = [];
  const data = sampleGerritDoc();
  // Add a second note on fig-1 and a note on fig-aside, plus gap_before on pane 0.
  data.sections[0].blocks[1].notes.push({
    text: 'Second note.',
    anchors: [{pane: 0, start: 1, end: 1}],
  });
  data.sections[0].blocks[1].panes[0].segments[1].gap_before = [
    {n: 3, t: 'ctx', text: '  // hidden 3'},
    {n: 4, t: 'ctx', text: '  // hidden 4'},
  ];
  data.sections[0].blocks[2].blocks[1].notes = [
    {text: 'Aside note.', anchors: [{pane: 0, start: 1, end: 1}]},
  ];

  const ctrl = ui.Walkthrough(data, root, {
    onPinNote: (id, idx) => pinnedEvents.push([id, idx]),
  });

  // Expandable gap button replaces itself with expanded rows.
  const gapBtn = root.querySelector('.sc-gap-btn');
  assert.ok(gapBtn);
  gapBtn.dispatch('click');
  assert.strictEqual(root.querySelectorAll('.sc-row-expanded').length, 2);
  assert.strictEqual(root.querySelectorAll('.sc-gap-btn').length, 0);

  // 'j' starts stepping at first figure note 0, then note 1, then crosses to fig-aside note 0.
  doc.dispatch('keydown', {key: 'j'});
  assert.deepStrictEqual(pinnedEvents[pinnedEvents.length - 1], ['fig-1', 0]);
  doc.dispatch('keydown', {key: 'ArrowRight', preventDefault() {}});
  assert.deepStrictEqual(pinnedEvents[pinnedEvents.length - 1], ['fig-1', 1]);
  doc.dispatch('keydown', {key: 'j'});
  assert.deepStrictEqual(pinnedEvents[pinnedEvents.length - 1], ['fig-aside', 0]);
  // 'k' steps back into fig-1 note 1.
  doc.dispatch('keydown', {key: 'k'});
  assert.deepStrictEqual(pinnedEvents[pinnedEvents.length - 1], ['fig-1', 1]);
  // Typing inside an input does not hijack keys.
  doc.dispatch('keydown', {key: 'k', target: {tagName: 'INPUT'}});
  assert.deepStrictEqual(pinnedEvents[pinnedEvents.length - 1], ['fig-1', 1]);

  // Direct focusTarget(id, noteIndex) pins that note.
  assert.strictEqual(ctrl.focusTarget('fig-aside', 0), true);
  assert.deepStrictEqual(pinnedEvents[pinnedEvents.length - 1], ['fig-aside', 0]);

  ctrl.destroy();
});

test('Phase 4: DiagramPane with Dagre layout, diagram-to-code connectors, and MetricsStrip', () => {
  const {doc} = makeEnv();
  const navigated = [];

  // DiagramPane standalone renders nodes, edges, and groups cleanly.
  const diagramPane = {
    kind: 'diagram',
    label: 'CFG',
    nodes: [
      {id: 'b1', label: 'Entry'},
      {id: 'b2', label: 'Fast path', sub: 'Uint32', tone: 'good', group: 'Diamond'},
      {id: 'b3', label: 'Merge', tone: 'accent'},
    ],
    edges: [
      {from: 'b1', to: 'b2', label: 'uint32'},
      {from: 'b2', to: 'b3', style: 'dashed'},
    ],
  };
  const dp = ui.DiagramPane(diagramPane, {document: doc});
  assert.strictEqual(dp.querySelectorAll('.sc-dnode').length, 3);
  assert.strictEqual(dp.querySelectorAll('.sc-dedge').length, 2);
  assert.strictEqual(dp.querySelectorAll('.sc-dgroup').length, 1);

  // Figure with DiagramPane + CodePane anchors both node and code line with connector.
  const mixedFig = {
    type: 'figure',
    id: 'fig-mix',
    panes: [diagramPane, sampleFigure().panes[1]],
    notes: [
      {
        text: 'Diagram node linked to graph line.',
        anchors: [{pane: 0, node: 'b2'}, {pane: 1, start: 1, end: 1}],
      },
    ],
  };
  const fig = ui.Figure(mixedFig, {document: doc});
  const dnode = fig.element.querySelector('.sc-dnode[data-node="b2"]');
  assert.ok(dnode && dnode.has('anch'));
  assert.strictEqual(dnode.querySelectorAll('.sc-dbadge').length, 1);
  // Clicking the diagram node pins the note and lights up both node and code row.
  fig.element.querySelector('.sc-panes').dispatch('click', {target: dnode});
  assert.ok(dnode.has('on'));
  assert.ok(fig.element.querySelector('.sc-row[data-n="1"]').has('on'));
  assert.ok(fig.element.querySelectorAll('svg.sc-links path').length >= 2);
  fig.destroy();

  // MetricsStrip renders tone classes safely and navigates to see figure.
  const metrics = ui.MetricsStrip({
    items: [
      {label: 'JetStream2', value: '+2.4%', tone: 'good', detail: 'sha256', see: 'fig-mix'},
      {label: 'Bad tone', value: '0%', tone: 'good x" onclick="y', see: 'fig-mix'},
    ],
  }, {document: doc, onNavigate: id => navigated.push(id)});
  const cards = metrics.querySelectorAll('.sc-metric');
  assert.strictEqual(cards.length, 2);
  assert.ok(cards[0].has('tone-good'));
  assert.ok(cards[1].has('tone-neutral'));
  cards[0].dispatch('click', {preventDefault() {}});
  assert.deepStrictEqual(navigated, ['fig-mix']);
});

test('Phase 5: clickable line numbers and ChangeMap walkthrough coverage chips', () => {
  const {doc} = makeEnv();
  const root = doc.createElement('div');
  const opened = [];
  const navigated = [];

  // Default web mode: source line numbers link directly to #<line> and ChangeMap links files.
  const data = sampleGerritDoc();
  data.files.push({
    path: 'src/b.h',
    added: 1,
    removed: 0,
    role: 'mechanical',
    note: 'Header.',
    link: 'https://review.example.org/c/v8/v8/+/42/3/src/b.h',
  });
  const ctrlWeb = ui.Walkthrough(data, root, {onNavigate: id => navigated.push(id)});
  assert.strictEqual(root.querySelectorAll('a.sc-file-link').length, 2);
  const lineLinks = root.querySelectorAll('a.sc-no-link');
  assert.ok(lineLinks.length >= 2);
  assert.strictEqual(lineLinks[0].attrs.href, 'https://review.example.org/c/v8/v8/+/42/3/src/a.cc#1');
  assert.strictEqual(lineLinks[1].attrs.href, 'https://review.example.org/c/v8/v8/+/42/3/src/a.cc#2');
  // Coverage chips jump to fig-1 for src/a.cc and sec-1 (skim) for src/b.h.
  const covChips = root.querySelectorAll('.sc-cov-chip');
  assert.strictEqual(covChips.length, 2);
  assert.strictEqual(covChips[0].attrs.href, '#fig-1');
  assert.strictEqual(covChips[1].attrs.href, '#sec-1');
  covChips[0].dispatch('click', {preventDefault() {}, stopPropagation() {}});
  assert.deepStrictEqual(navigated, ['fig-1']);
  ctrlWeb.destroy();

  // Host onOpenLocation mode: clicking line 2 opens exact line 2 without pinning the note.
  const ctrlHost = ui.Walkthrough(data, root, {onOpenLocation: loc => opened.push(loc)});
  const lineBtns = root.querySelectorAll('button.sc-no-link');
  assert.ok(lineBtns.length >= 2);
  let stopped = false;
  lineBtns[1].dispatch('click', {stopPropagation: () => { stopped = true; }});
  assert.strictEqual(stopped, true);
  assert.deepStrictEqual(opened[0], {
    kind: 'source',
    path: 'src/a.cc',
    line: 2,
    endLine: 2,
    link: 'https://review.example.org/c/v8/v8/+/42/3/src/a.cc#2',
    rev: 'PS3',
  });
  ctrlHost.destroy();
});

function sampleOutlineFile() {
  const row = n => ({n, t: 'add', text: `line ${n}`});
  return {
    path: 'src/a.cc',
    added: 9,
    removed: 0,
    role: 'core',
    note: 'Main change',
    link: 'https://review.example.org/c/v8/v8/+/42/3/src/a.cc',
    outline: {
      lang: 'cpp',
      rev: 'PS3',
      segments: [
        {start: 1, end: 2, rows: [row(1), row(2)]},
        {start: 5, end: 9, rows: [5, 6, 7, 8, 9].map(row), gap_before: [row(3), row(4)]},
      ],
      marks: [
        {start: 1, end: 9, text: 'Outer <b>region</b>'},
        {start: 5, end: 7, text: 'Inner `region`'},
        {start: 6, end: 6, text: 'One line'},
        {start: 40, end: 41, text: 'Not shown'},
      ],
    },
  };
}

test('Outline: labels, braces, leaders, hover and figure chips', () => {
  const {doc, observers} = makeEnv();
  const jumped = [];
  const outline = ui.Outline(sampleOutlineFile(), {document: doc}, {
    figures: [
      {id: 'fig-a', n: 1, title: 'A', spans: [[6, 6]]},
      {id: 'fig-b', n: 2, title: 'B', spans: [[20, 30]]},
    ],
    onJump: id => jumped.push(id),
  });
  const el = outline.element;
  assert.strictEqual(el.querySelectorAll('.sc-pane-head').length, 0);
  const labels = el.querySelectorAll('.sc-ol-label');
  assert.deepStrictEqual(labels.map(l => l.has('region')), [true, true, false, true]);
  // Document text is escaped; inline markdown is rendered.
  assert.strictEqual(labels[0].querySelector('span').innerHTML, 'Outer &lt;b&gt;region&lt;/b&gt;');
  assert.strictEqual(labels[1].querySelector('span').innerHTML, 'Inner <code>region</code>');
  // A figure is offered where it shows lines of the mark.
  assert.deepStrictEqual(labels.map(l => l.querySelectorAll('.sc-cov-chip').length), [1, 1, 1, 0]);
  labels[2].querySelector('.sc-cov-chip').dispatch('click', {});
  assert.deepStrictEqual(jumped, ['fig-a']);

  outline.refresh();
  const groups = el.querySelectorAll('.sc-ol-mark');
  assert.strictEqual(groups.length, 3);
  assert.strictEqual(el.querySelectorAll('.sc-ol-mark .brace').length, 2);
  assert.strictEqual(el.querySelectorAll('.sc-ol-mark .lead').length, 3);
  assert.deepStrictEqual(labels.map(l => l.has('lost')), [false, false, false, true]);
  // The stand-in puts every row at the same place: the labels all want one
  // spot, and are spread around it without overlap.
  const tops = labels.slice(0, 3).map(l => parseFloat(l.styleProps['--sc-y'])).sort((a, b) => a - b);
  assert.deepStrictEqual(tops.map(t => t - tops[0]), [0, 23, 46]);
  assert.strictEqual(tops[1] + 10, 100);

  // Hovering a row selects the innermost mark on it; a label, its own.
  const rows = el.querySelectorAll('.sc-row');
  const line6 = rows.find(r => r.dataset.n === '6');
  const line5 = rows.find(r => r.dataset.n === '5');
  assert.ok(line6.has('sc-ol-point') && !line5.has('sc-ol-point'));
  el.dispatch('mouseover', {target: line5});
  assert.ok(labels[1].has('on') && line5.has('on') && line6.has('on'));
  assert.ok(!rows.find(r => r.dataset.n === '1').has('on'));
  assert.deepStrictEqual(groups.filter(g => g.has('on')).map(g => g.dataset.mark), ['1']);
  el.dispatch('mouseover', {target: labels[0]});
  assert.ok(labels[0].has('on') && !labels[1].has('on'));
  assert.ok(rows.find(r => r.dataset.n === '1').has('on'));
  el.dispatch('mouseleave');
  assert.ok(!el.has('active') && !line5.has('on'));

  // Lines revealed by expanding a gap join the marks that cover them.
  el.querySelector('.sc-gap-btn').dispatch('click');
  el.dispatch('mouseover', {target: labels[0]});
  assert.ok(el.querySelectorAll('.sc-row').find(r => r.dataset.n === '3').has('on'));

  assert.strictEqual(observers.length, 1);
  outline.destroy();
  assert.ok(observers[0].disconnected);
});

test('Outline: marks that cross or lack numbers still draw', () => {
  const {doc} = makeEnv();
  const file = sampleOutlineFile();
  file.outline.marks = [
    {start: 1, end: 6, text: 'a'},
    {start: 5, end: 9, text: 'b'},
    {start: 6, end: 8, text: 'c'},
    {start: 'x', end: 2, text: 'd'},
    null,
  ];
  const outline = ui.Outline(file, {document: doc});
  outline.refresh();
  assert.strictEqual(outline.element.querySelectorAll('.sc-ol-label').length, 3);
  assert.strictEqual(outline.element.querySelectorAll('.sc-ol-mark .brace').length, 3);
});

test('ChangeMap: a file with an outline unfolds it', () => {
  const {doc} = makeEnv();
  const plain = sampleGerritDoc().files[0];
  const map = ui.ChangeMap([sampleOutlineFile(), {...plain, path: 'src/b.cc'}], {document: doc});
  const rows = map.querySelectorAll('.sc-file');
  assert.deepStrictEqual(rows.map(r => r.has('has-outline')), [true, false]);
  assert.strictEqual(map.querySelectorAll('.sc-outline').length, 1);
  assert.strictEqual(map.querySelectorAll('.sc-file-fold').length, 1);
  const fold = rows[0].querySelector('.sc-file-fold');
  assert.strictEqual(fold.textContent(), 'outline \u00b7 4');
  // The first core file's outline starts unfolded.
  assert.ok(rows[0].has('open'));
  assert.strictEqual(fold.attrs['aria-expanded'], 'true');
  rows[0].dispatch('click', {target: rows[0]});
  assert.ok(!rows[0].has('open'));
  assert.strictEqual(fold.attrs['aria-expanded'], 'false');
  // The link to the file still leads there, and does not unfold the outline.
  rows[0].dispatch('click', {target: rows[0].querySelector('.sc-file-link')});
  assert.ok(!rows[0].has('open'));
  rows[0].dispatch('click', {target: fold});
  assert.ok(rows[0].has('open'));
  // One outline needs no control for all of them.
  assert.strictEqual(map.querySelectorAll('.sc-map-unfold').length, 0);
  const both = ui.ChangeMap([sampleOutlineFile(), sampleOutlineFile()], {document: doc});
  const opened = () => both.querySelectorAll('.sc-file').map(r => r.has('open'));
  assert.deepStrictEqual(opened(), [true, false]);
  both.querySelector('.sc-map-unfold').dispatch('click');
  assert.deepStrictEqual(opened(), [true, true]);

  // A long outline, or one of a file that is not core, starts folded.
  const long = sampleOutlineFile();
  long.outline.segments[1].rows = Array.from({length: 30}, (_, i) => ({n: 5 + i, t: 'add', text: ''}));
  const rest = ui.ChangeMap([long, {...sampleOutlineFile(), role: 'support'}], {document: doc});
  assert.deepStrictEqual(rest.querySelectorAll('.sc-file').map(r => r.has('open')), [false, false]);
});

test('browser bundle exports match CommonJS ui/index.js 1-to-1', () => {
  const pagePy = fs.readFileSync(path.join(__dirname, '../src/sidecar/page.py'), 'utf8');
  const match = pagePy.match(/UI_JS_FILES\s*=\s*\(([\s\S]*?)\)/);
  assert.ok(match, 'UI_JS_FILES not found in page.py');
  const files = [...match[1].matchAll(/"([^"]+)"/g)].map(m => m[1]);
  const uiDir = path.join(__dirname, '../src/sidecar/ui');
  const bundle = files.map(f => fs.readFileSync(path.join(uiDir, f), 'utf8')).join('\n');

  const sandbox = {};
  sandbox.globalThis = sandbox;
  vm.runInNewContext(bundle, sandbox);
  assert.deepStrictEqual(Object.keys(sandbox.SidecarUI).sort(), Object.keys(ui).sort());
});

test('Walkthrough: no globals mutated and host state untouched', () => {
  const {doc, observers} = makeEnv();
  const root = doc.createElement('div');
  const ctrl = ui.Walkthrough(sampleGerritDoc(), root);

  assert.strictEqual(global.DATA, undefined);
  assert.strictEqual(doc.title, 'Original Host Title');
  assert.strictEqual(doc.documentElement.dataset.theme, 'light');
  assert.strictEqual(ctrl.sections.length, 1);
  assert.strictEqual(ctrl.sections[0].id, 'sec-1');
  assert.strictEqual(root.querySelectorAll('.sc-gap').length, 1);
  assert.strictEqual(root.querySelectorAll('.sc-cmd').length, 1);
  assert.strictEqual(root.querySelectorAll('.sc-risk.high').length, 1);
  assert.strictEqual(root.querySelectorAll('.sc-skim .sc-item').length, 1);
  assert.strictEqual(root.querySelectorAll('details.sc-aside').length, 1);
  // Two figures (one top-level, one inside aside) share one Escape listener.
  assert.strictEqual(observers.length, 2);
  assert.strictEqual(doc.listenerCount('keydown'), 1);

  ctrl.destroy();
  assert.ok(observers.every(o => o.disconnected));
  assert.strictEqual(doc.listenerCount('keydown'), 0);
});

test('Walkthrough: multi-instance isolation and destroy cleanup', () => {
  const {doc, observers} = makeEnv();
  const rootA = doc.createElement('div');
  const rootB = doc.createElement('div');

  const ctrlA = ui.Walkthrough(sampleGerritDoc(), rootA);
  const ctrlB = ui.Walkthrough(sampleGerritDoc(), rootB);

  assert.strictEqual(doc.listenerCount('keydown'), 2);
  assert.strictEqual(observers.length, 4);

  // Pin in A; B stays unpinned.
  const noteA = rootA.querySelector('.sc-note');
  const noteB = rootB.querySelector('.sc-note');
  noteA.dispatch('click');
  assert.ok(noteA.has('pinned'));
  assert.ok(!noteB.has('pinned'));

  // focusTarget is scoped to its own instance (no global getElementById).
  assert.strictEqual(ctrlA.focusTarget('fig-1'), true);
  assert.ok(rootA.querySelector('.sc-figure').has('flash'));
  assert.ok(!rootB.querySelector('.sc-figure').has('flash'));
  assert.strictEqual(ctrlA.focusTarget('does-not-exist'), false);

  // Destroy A cleans up A only; B keeps working.
  ctrlA.destroy();
  ctrlA.destroy(); // idempotent
  assert.strictEqual(rootA.children.length, 0);
  assert.strictEqual(observers[0].disconnected, true);
  assert.strictEqual(observers[1].disconnected, true);
  assert.strictEqual(observers[2].disconnected, false);
  assert.strictEqual(observers[3].disconnected, false);
  assert.strictEqual(doc.listenerCount('keydown'), 1);

  noteB.dispatch('click');
  assert.ok(noteB.has('pinned'));
  doc.dispatch('keydown', {key: 'Escape'});
  assert.ok(!noteB.has('pinned'));

  ctrlB.destroy();
  assert.strictEqual(observers[2].disconnected, true);
  assert.strictEqual(observers[3].disconnected, true);
  assert.strictEqual(doc.listenerCount('keydown'), 0);
});

test('Walkthrough: re-rendering into same rootElement auto-destroys prior instance', () => {
  const {doc, observers} = makeEnv();
  const root = doc.createElement('div');

  ui.Walkthrough(sampleGerritDoc(), root);
  assert.strictEqual(observers.length, 2);
  assert.strictEqual(doc.listenerCount('keydown'), 1);

  const second = ui.Walkthrough(sampleGerritDoc(), root);
  assert.strictEqual(observers[0].disconnected, true);
  assert.strictEqual(observers[1].disconnected, true);
  assert.strictEqual(observers.length, 4);
  assert.strictEqual(observers[2].disconnected, false);
  assert.strictEqual(doc.listenerCount('keydown'), 1);

  second.destroy();
  assert.ok(observers.every(o => o.disconnected));
  assert.strictEqual(doc.listenerCount('keydown'), 0);
});

test('Walkthrough: onOpenLocation, onNavigate, and scoped setTheme', () => {
  const {doc} = makeEnv();
  const root = doc.createElement('div');
  const opened = [];
  const navigated = [];

  const ctrl = ui.Walkthrough(sampleGerritDoc(), root, {
    theme: 'dark',
    onOpenLocation: loc => opened.push(loc),
    onNavigate: id => navigated.push(id),
  });

  // Theme stays scoped to .sc-doc, not documentElement.
  assert.strictEqual(ctrl.root.dataset.theme, 'dark');
  assert.strictEqual(doc.documentElement.dataset.theme, 'light');
  ctrl.setTheme('light');
  assert.strictEqual(ctrl.root.dataset.theme, 'light');
  ctrl.setTheme(null);
  assert.strictEqual(ctrl.root.dataset.theme, undefined);

  root.querySelector('.sc-src-btn').dispatch('click');
  assert.deepStrictEqual(opened[0], {
    kind: 'source',
    path: 'src/a.cc',
    line: 1,
    endLine: 10,
    link: 'https://review.example.org/c/v8/v8/+/42/3/src/a.cc#1',
    rev: 'PS3',
  });

  root.querySelector('.sc-file-btn').dispatch('click');
  assert.deepStrictEqual(opened[1], {
    kind: 'file',
    path: 'src/a.cc',
    line: 1,
    link: 'https://review.example.org/c/v8/v8/+/42/3/src/a.cc',
  });

  let prevented = false;
  root.querySelector('.sc-see').dispatch('click', {preventDefault: () => { prevented = true; }});
  assert.strictEqual(prevented, true);
  assert.deepStrictEqual(navigated, ['fig-1']);

  ctrl.destroy();
});

test('Walkthrough: anchorless, local-file, versioned v1, and forward-compatible docs', () => {
  const {doc} = makeEnv();
  const root = doc.createElement('div');
  const opened = [];

  const v1Doc = {
    version: 1,
    future_top_level_field: 'ignored',
    title: 'Local investigation',
    summary: {what: 'No Gerrit, no files map.', why: 'Why.', how: 'How.'},
    anchor: {label: 'b90d736', component: 'compiler', owner: 'dev'},
    sections: [
      {
        id: 'only',
        kicker: 'Trace',
        title: 'Local file',
        blocks: [
          {type: 'future_block_type', data: [1, 2, 3]},
          {
            type: 'figure',
            id: 'local-fig',
            panes: [
              {
                kind: 'source',
                path: 'notes/demo.js',
                lang: 'js',
                segments: [{start: 1, end: 1, rows: [{n: 1, t: 'ctx', text: 'const x = 1;'}]}],
              },
            ],
            notes: [{text: 'Line 1.', anchors: [{pane: 0, start: 1, end: 1}, {pane: 9, start: 1, end: 1}]}],
          },
        ],
      },
    ],
  };

  const ctrl1 = ui.Walkthrough(v1Doc, root);
  assert.strictEqual(root.querySelectorAll('.sc-map').length, 0);
  assert.strictEqual(root.querySelectorAll('a.sc-src').length, 0);
  assert.ok(root.querySelector('.sc-kicker').textContent().includes('b90d736'));
  ctrl1.destroy();

  const ctrl2 = ui.Walkthrough(v1Doc, root, {onOpenLocation: loc => opened.push(loc)});
  root.querySelector('.sc-src-btn').dispatch('click');
  assert.deepStrictEqual(opened, [
    {kind: 'source', path: 'notes/demo.js', line: 1, endLine: 1, link: null, rev: null},
  ]);
  ctrl2.destroy();

  const capOnly = {
    version: 1,
    title: 'Profile only',
    summary: {what: 'Just captures.', why: 'Why.', how: 'How.'},
    sections: [{id: 's', kicker: '1', title: 'S', blocks: [{type: 'prose', md: 'Hi.'}]}],
  };
  const ctrl3 = ui.Walkthrough(capOnly, root);
  assert.strictEqual(root.querySelectorAll('.sc-hero .sc-kicker').length, 0);
  ctrl3.destroy();
});

test('Walkthrough: rejects invalid inputs and unsupported versions', () => {
  const {doc} = makeEnv();
  const root = doc.createElement('div');

  assert.throws(() => ui.Walkthrough(null, root), TypeError);
  assert.throws(() => ui.Walkthrough([], root), TypeError);
  assert.throws(() => ui.Walkthrough(sampleGerritDoc(), null), TypeError);
  assert.throws(
      () => ui.Walkthrough({...sampleGerritDoc(), version: 2}, root),
      /unsupported walkthrough version: 2/,
  );
  assert.throws(
      () => ui.Walkthrough({...sampleGerritDoc(), version: '1'}, root),
      /unsupported walkthrough version: 1/,
  );
});

test('security: escapes HTML, rejects unsafe links, sanitizes classes', () => {
  const {doc} = makeEnv();
  const root = doc.createElement('div');
  const hostile = sampleGerritDoc();
  hostile.summary.what = '<img src=x onerror=alert(1)> `safe()`';
  hostile.summary.html = '<img src=x>';
  hostile.files[0].link = '//evil.example/phish';
  hostile.files[0].role = 'core x" onclick="alert(1)';
  hostile.sections[0].blocks[0].md = '<img src=x onerror=alert(1)> `<b>ok</b>`';
  hostile.sections[0].blocks[1].panes[0].link = 'javascript:alert(1)';
  hostile.sections[0].blocks[1].panes[0].segments[0].rows[0].text = '<script>alert(1)</script>';
  hostile.sections[0].blocks[1].panes[0].segments[0].rows[0].t = 'add evil';
  hostile.sections[0].blocks[3].items[0].level = 'high evil';

  const ctrl = ui.Walkthrough(hostile, root);

  assert.strictEqual(root.querySelectorAll('a.sc-file-link').length, 0);
  assert.strictEqual(root.querySelectorAll('a.sc-src').length, 0);

  const lines = root.querySelectorAll('.sc-summary dd');
  assert.deepStrictEqual(root.querySelectorAll('.sc-summary dt').map(dt => dt.textContent()),
      ['What', 'Why', 'How']);
  assert.ok(!lines[0].innerHTML.includes('<img'), lines[0].innerHTML);
  assert.ok(lines[0].innerHTML.includes('<code>safe()</code>'), lines[0].innerHTML);
  assert.strictEqual(root.querySelectorAll('.sc-lede').length, 0);

  // A page stored before the summary existed shows its lede, escaped too.
  const old = sampleGerritDoc();
  delete old.summary;
  old.lede = '<img src=x onerror=alert(1)> `safe()`';
  const oldRoot = doc.createElement('div');
  const oldCtrl = ui.Walkthrough(old, oldRoot);
  const ledeHtml = oldRoot.querySelector('.sc-lede').innerHTML;
  assert.ok(!ledeHtml.includes('<img'), ledeHtml);
  assert.ok(ledeHtml.includes('<code>safe()</code>'), ledeHtml);
  assert.strictEqual(oldRoot.querySelectorAll('.sc-summary').length, 0);
  oldCtrl.destroy();

  const proseHtml = root.querySelector('.sc-prose p').innerHTML;
  assert.ok(!proseHtml.includes('<img'), proseHtml);
  assert.ok(proseHtml.includes('&lt;img'), proseHtml);

  const rowHtml = root.querySelector('.sc-row .sc-tx').innerHTML;
  assert.ok(!rowHtml.includes('<script>'), rowHtml);
  assert.ok(rowHtml.replace(/<span[^>]*>|<\/span>/g, '').includes('&lt;script&gt;'), rowHtml);

  assert.strictEqual(root.querySelector('.sc-role').className, 'sc-role');
  assert.strictEqual(root.querySelector('.sc-row').className, 'sc-row t-ctx');
  assert.strictEqual(root.querySelector('.sc-risk').className, 'sc-risk low');
  assert.strictEqual(ui.StatusChip('verified evil', {document: doc}), null);

  ctrl.destroy();
});

test('section and figure headings render copyable # anchor buttons', () => {
  const {doc} = makeEnv();
  const root = doc.createElement('div');
  const nav = [];
  const copied = [];
  const ctrl = ui.Walkthrough(sampleGerritDoc(), root, {
    onNavigate: id => nav.push(id),
    getTargetUrl: id => {
      const u = `https://sidecar.example/slug#${id}`;
      copied.push(u);
      return u;
    },
  });

  const secBtn = root.querySelector('.sc-section').querySelector('.sc-head-link');
  assert.ok(secBtn, 'section heading should have a # button');
  assert.strictEqual(secBtn.attrs.title, 'Copy link to #sec-1');
  secBtn.dispatch('click', {stopPropagation() {}});
  assert.strictEqual(secBtn.textContent, '\u2713');

  const figBtn = root.querySelector('.sc-fig-head').querySelector('.sc-head-link');
  assert.ok(figBtn, 'figure title should have a # button');
  assert.strictEqual(figBtn.attrs.title, 'Copy link to #fig-1');
  figBtn.dispatch('click', {stopPropagation() {}});
  assert.strictEqual(figBtn.textContent, '\u2713');

  assert.deepStrictEqual(nav, ['sec-1', 'fig-1']);
  assert.deepStrictEqual(copied, [
    'https://sidecar.example/slug#sec-1',
    'https://sidecar.example/slug#fig-1',
  ]);
  ctrl.destroy();
});

test('framed DiagramPane switches frames with notes and step buttons', () => {
  const {doc} = makeEnv();
  const fig = ui.Figure({
    id: 'fig-framed',
    title: 'Heap steps',
    panes: [
      {
        kind: 'diagram',
        label: 'Heap',
        frames: [
          {
            label: 'Initial',
            nodes: [{id: 'r1', label: 'r10'}, {id: 'r2', label: 'r40'}],
            edges: [{from: 'r1', to: 'r2'}],
          },
          {
            label: 'After erase',
            nodes: [{id: 'r1', label: 'r10'}, {id: 'r3', label: 'r35'}],
            edges: [{from: 'r1', to: 'r3'}],
          },
        ],
      },
    ],
    notes: [
      {text: 'Step one', anchors: [{pane: 0, frame: 0, node: 'r2'}]},
      {text: 'Step two', anchors: [{pane: 0, frame: 1, node: 'r3'}]},
    ],
  }, {document: doc});

  const frames = fig.element.querySelectorAll('.sc-dframe');
  const tabs = fig.element.querySelectorAll('.sc-dstep');
  const notes = fig.element.querySelectorAll('.sc-note');
  assert.strictEqual(frames.length, 2);
  assert.strictEqual(tabs.length, 2);
  assert.ok(frames[0].has('on') && !frames[1].has('on'));

  // Clicking note 2 switches the diagram to frame 1 and highlights r3.
  notes[1].dispatch('click');
  assert.ok(!frames[0].has('on') && frames[1].has('on'));
  assert.ok(tabs[1].has('on'));

  // Clicking step tab 1 manually unpins note 2 and switches back to frame 0.
  tabs[0].dispatch('click');
  assert.ok(frames[0].has('on') && !frames[1].has('on'));
  assert.ok(!notes[1].has('pinned'));

  fig.destroy();
});

test('TableBlock renders columns, row tones, escaped inline markdown, and see links', () => {
  const {doc} = makeEnv();
  const focused = [];
  const block = {
    type: 'table',
    title: 'Proxy effects',
    caption: 'Allowed vs forbidden.',
    see: 'fig-a',
    columns: ['Request', 'Outcome'],
    rows: [
      {cells: ['`GET /api/docs`', '**200** <ok>'], tone: 'good', see: 'fig-a'},
      {cells: ['`CONNECT evil:443`', '400 refused'], tone: 'bad'},
      {cells: ['other', 'plain'], tone: 'not-a-tone'},
    ],
  };
  const rendered = ui.Block(block, {document: doc, focusTarget: id => focused.push(id)});
  assert.ok(rendered && rendered.element.has('sc-table-wrap'));
  const headers = rendered.element.querySelectorAll('th').map(el => el.textContent());
  assert.deepStrictEqual(headers, ['Request', 'Outcome', 'Ref']);
  const rows = rendered.element.querySelectorAll('tbody tr');
  assert.strictEqual(rows.length, 3);
  assert.ok(rows[0].has('tone-good'));
  assert.ok(rows[1].has('tone-bad'));
  assert.ok(!rows[2].has('tone-not-a-tone'));
  assert.strictEqual(rows[0].querySelectorAll('td')[1].innerHTML, '<b>200</b> &lt;ok&gt;');
  const rowLink = rows[0].querySelector('a.sc-see');
  assert.ok(rowLink);
  rowLink.dispatch('click');
  assert.deepStrictEqual(focused, ['fig-a']);
});

let passed = 0;
let failed = 0;
for (const {name, fn} of tests) {
  try {
    fn();
    passed++;
  } catch (err) {
    failed++;
    console.error(`FAIL ${name}: ${err.stack || err}`);
  }
}
console.log(`ui tests: ${passed} passed, ${failed} failed`);
process.exit(failed ? 1 : 0);
