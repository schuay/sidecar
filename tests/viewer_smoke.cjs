// Copyright 2026 The explain developers
// SPDX-License-Identifier: MIT

// Runs the page script against a minimal DOM stand-in and exercises every
// note. Catches script errors and broken anchors; it does not check layout.
//
// Usage: node tests/viewer_smoke.cjs dist/index.html

const fs = require('fs');
const vm = require('vm');

class El {
  constructor(tag) {
    this.tag = tag;
    this.children = [];
    this.attrs = {};
    this.dataset = {};
    this.listeners = {};
    this.className = '';
    this.innerHTML = '';
    this.parent = null;
    this.style = {setProperty() {}};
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
    this.attrs[k] = String(v);
    if (k === 'class') this.className = String(v);
    if (k.startsWith('data-')) this.dataset[k.slice(5)] = String(v);
  }
  append(...nodes) {
    for (const n of nodes) {
      if (n instanceof El) n.parent = this;
      this.children.push(n);
    }
  }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  addEventListener(type, fn) { (this.listeners[type] ||= []).push(fn); }
  dispatch(type, event = {}) { for (const fn of this.listeners[type] || []) fn(event); }
  matches(sel) {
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

const body = new El('body');
const rail = new El('aside'); rail.setAttribute('id', 'rail');
const root = new El('div'); root.setAttribute('id', 'root');
body.append(rail, root);

class Observer { observe() {} }
const document = {
  documentElement: new El('html'),
  title: '',
  createElement: tag => new El(tag),
  createElementNS: (ns, tag) => new El(tag),
  getElementById: id => [...body.walk()].find(e => e.id === id) || null,
  querySelectorAll: sel => body.querySelectorAll(sel),
  addEventListener() {},
};

const html = fs.readFileSync(process.argv[2], 'utf8');
const script = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]).join('\n');
vm.runInNewContext(script, {
  document,
  window: {},
  IntersectionObserver: Observer,
  ResizeObserver: Observer,
  matchMedia: () => ({matches: false}),
  requestAnimationFrame: fn => fn(),
  console,
});

let failures = 0;
const figures = body.querySelectorAll('.figure');
for (const figure of figures) {
  const notes = figure.querySelectorAll('.note');
  notes.forEach((note, i) => {
    note.dispatch('mouseenter');
    const lit = figure.querySelectorAll('.row.on').length;
    if (!lit || !note.has('on') || !figure.has('active')) {
      console.log(`FAIL ${figure.id} note ${i + 1}: hover lit ${lit} rows`);
      failures++;
    }
    note.dispatch('mouseleave');
    if (figure.querySelectorAll('.row.on').length || figure.has('active')) {
      console.log(`FAIL ${figure.id} note ${i + 1}: highlight not cleared`);
      failures++;
    }
    note.dispatch('click');
    if (!note.has('pinned')) { console.log(`FAIL ${figure.id} note ${i + 1}: not pinned`); failures++; }
    note.dispatch('click');
  });
}

const count = sel => body.querySelectorAll(sel).length;
console.log(JSON.stringify({
  sections: count('.section'), figures: figures.length, panes: count('.pane'),
  rows: count('.row'), anchoredRows: count('.row.anch'), notes: figures.reduce((n, f) => n + f.querySelectorAll('.note').length, 0),
  risks: count('.risk'), files: count('.file'), failures,
}));
if (process.argv[3]) {
  for (const row of body.querySelectorAll('.row').slice(0, 400)) {
    const tx = row.children[2];
    if (tx.innerHTML.includes(process.argv[3])) { console.log(tx.innerHTML); break; }
  }
}
process.exit(failures ? 1 : 0);
