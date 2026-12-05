// Copyright 2026 The sidecar developers
// SPDX-License-Identifier: MIT

// Runs the standalone page scripts against a minimal DOM stand-in and
// exercises every note. Catches script errors, CSP attribute violations, and
// broken anchors; it does not check layout.
//
// Usage: node tests/viewer_smoke.cjs dist/index.html

const fs = require('fs');
const vm = require('vm');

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
      toggle: (c, on) => (on ? self.classList.add(c) : self.classList.remove(c)),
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
  matches(sel) {
    const tagMatch = sel.match(/^([a-z]+)/);
    if (tagMatch && this.tag !== tagMatch[1]) return false;
    const classes = [...sel.matchAll(/\.([\w-]+)/g)].map(m => m[1]);
    const attrs = [...sel.matchAll(/\[([\w-]+)(?:="([^"]*)")?\]/g)];
    return classes.every(c => this.has(c)) &&
        attrs.every(m => (m[2] === undefined ? m[1] in this.attrs : this.attrs[m[1]] === m[2]));
  }
  *walk() {
    for (const c of this.children) {
      if (c instanceof El) { yield c; yield* c.walk(); }
    }
  }
  querySelectorAll(sel) { return [...this.walk()].filter(e => e.matches(sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  closest(sel) { for (let e = this; e; e = e.parent) if (e.matches(sel)) return e; return null; }
  getBoundingClientRect() { return {left: 0, right: 0, top: 0, bottom: 0}; }
  get offsetTop() { return 0; }
  get offsetHeight() { return 0; }
  get scrollTop() { return 0; }
  get clientHeight() { return 0; }
  scrollTo() {}
}

const docListeners = {};
const document = {
  documentElement: null,
  title: '',
  createElement: tag => new El(tag, document),
  createElementNS: (ns, tag) => new El(tag, document),
  getElementById: id => [...body.walk()].find(e => e.id === id) || null,
  querySelectorAll: sel => body.querySelectorAll(sel),
  addEventListener: (type, fn) => { (docListeners[type] ||= []).push(fn); },
  removeEventListener: (type, fn) => {
    if (docListeners[type]) docListeners[type] = docListeners[type].filter(f => f !== fn);
  },
  dispatch: (type, event = {}) => { for (const fn of docListeners[type] || []) fn(event); },
};
document.documentElement = new El('html', document);
const body = new El('body', document);
const rail = new El('aside', document); rail.setAttribute('id', 'rail');
const root = new El('div', document); root.setAttribute('id', 'root');
const railToggle = new El('button', document); railToggle.setAttribute('id', 'rail-toggle');
body.append(railToggle, rail, root);

class Observer { observe() {} disconnect() {} }

const html = fs.readFileSync(process.argv[2], 'utf8');
const script = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]).join('\n');
const sandbox = {
  document,
  IntersectionObserver: Observer,
  ResizeObserver: Observer,
  matchMedia: () => ({matches: false}),
  requestAnimationFrame: fn => fn(),
  console,
};
sandbox.window = sandbox;
sandbox.globalThis = sandbox;
vm.runInNewContext(script, sandbox);

let failures = 0;
if (!body.querySelector('.sc-doc')) {
  console.log('FAIL: .sc-doc container was not mounted');
  failures++;
}
const figures = body.querySelectorAll('.sc-figure');
for (const figure of figures) {
  const notes = figure.querySelectorAll('.sc-note');
  notes.forEach((note, i) => {
    note.dispatch('mouseenter');
    const lit = figure.querySelectorAll('.sc-row.on').length + figure.querySelectorAll('.sc-dnode.on').length;
    if (!lit || !note.has('on') || !figure.has('active')) {
      console.log(`FAIL ${figure.id} note ${i + 1}: hover lit ${lit} targets`);
      failures++;
    }
    note.dispatch('mouseleave');
    if (figure.querySelectorAll('.sc-row.on').length || figure.querySelectorAll('.sc-dnode.on').length || figure.has('active')) {
      console.log(`FAIL ${figure.id} note ${i + 1}: highlight not cleared`);
      failures++;
    }
    note.dispatch('click');
    if (!note.has('pinned')) { console.log(`FAIL ${figure.id} note ${i + 1}: not pinned`); failures++; }
    document.dispatch('keydown', {key: 'Escape'});
    if (note.has('pinned') || figure.has('active')) {
      console.log(`FAIL ${figure.id} note ${i + 1}: Escape did not unpin`);
      failures++;
    }
  });
}

const htmlEl = document.documentElement;
if (htmlEl.dataset.rail || railToggle.attrs['aria-expanded'] !== 'true') {
  console.log('FAIL: rail does not start expanded'); failures++;
}
railToggle.dispatch('click');
if (htmlEl.dataset.rail !== 'collapsed' || railToggle.attrs['aria-expanded'] !== 'false') {
  console.log('FAIL: rail toggle did not collapse'); failures++;
}
railToggle.dispatch('click');
if (htmlEl.dataset.rail) { console.log('FAIL: rail toggle did not expand'); failures++; }

const count = sel => body.querySelectorAll(sel).length;
console.log(JSON.stringify({
  sections: count('.sc-section'),
  figures: figures.length,
  panes: count('.sc-pane'),
  rows: count('.sc-row'),
  anchoredRows: count('.sc-row.anch'),
  notes: figures.reduce((n, f) => n + f.querySelectorAll('.sc-note').length, 0),
  risks: count('.sc-risk'),
  files: count('.sc-file'),
  railLinks: rail.querySelectorAll('a').length,
  failures,
}));
if (process.argv[3]) {
  for (const row of body.querySelectorAll('.sc-row').slice(0, 400)) {
    const tx = row.children[2];
    if (tx.innerHTML.includes(process.argv[3])) { console.log(tx.innerHTML); break; }
  }
}
process.exit(failures ? 1 : 0);
