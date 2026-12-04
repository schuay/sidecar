// Copyright 2026 The explain developers
// SPDX-License-Identifier: MIT

let DATA = null;

// --- DOM helpers -----------------------------------------------------------

function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v == null || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k === 'html') el.innerHTML = v;
    else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
    else if (k === 'style') el.style.cssText = v;
    else if (k === 'href' && !/^(https:\/\/|\/|#)/.test(v)) continue;
    else el.setAttribute(k, v);
  }
  for (const c of children.flat()) {
    if (c != null && c !== false) el.append(c);
  }
  return el;
}

function esc(s) {
  return s.replace(/[&<>]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;'}[c]));
}

function inline(md) {
  return esc(md)
      .replace(/`([^`]+)`/g, (_, c) => `<code>${c}</code>`)
      .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
      .replace(/\*([^*]+)\*/g, '<i>$1</i>')
      .replace(/\^(\d+)/g, '<sup>$1</sup>');
}

function paragraphs(md) {
  return md.split(/\n\n+/).map(p => h('p', {html: inline(p)}));
}

function pathParts(path) {
  const i = path.lastIndexOf('/');
  return [path.slice(0, i + 1), path.slice(i + 1)];
}

function pathEl(path) {
  const [dir, base] = pathParts(path);
  // The container is rtl so that long paths truncate on the left; the text
  // itself stays ltr.
  return h('span', {class: 'path', title: path}, h('bdi', {dir: 'ltr'}, dir, h('b', {}, base)));
}

// --- Syntax highlighting ---------------------------------------------------

const KEYWORDS = {
  cpp: new Set(('auto bool break case class const constexpr continue define else for if ' +
                'inline int namespace nullptr return static struct template typename using ' +
                'void while true false double int32_t int64_t size_t').split(' ')),
  js: new Set('function let const var for if else return new of in true false'.split(' ')),
};
const CODE_RE = /(\/\/.*$)|("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|(\b0x[0-9a-fA-F]+\b|\b\d+(?:\.\d+)?\b)|(%?[A-Za-z_][A-Za-z0-9_]*)|([\s\S])/g;

function span(cls, text) {
  return cls ? `<span class="tok-${cls}">${esc(text)}</span>` : esc(text);
}

function highlightCode(text, lang) {
  const keywords = KEYWORDS[lang] || KEYWORDS.cpp;
  let out = '';
  CODE_RE.lastIndex = 0;
  let m;
  while ((m = CODE_RE.exec(text))) {
    if (m[1]) out += span('com', m[1]);
    else if (m[2]) out += span('str', m[2]);
    else if (m[3]) out += span('num', m[3]);
    else if (m[4]) {
      const id = m[4];
      const next = text[CODE_RE.lastIndex];
      let cls = '';
      if (keywords.has(id)) cls = 'kw';
      else if (/^k[A-Z]/.test(id) || /^[A-Z][A-Z0-9_]{2,}$/.test(id)) cls = 'const';
      else if (next === '(') cls = 'fn';
      else if (lang === 'cpp' && /^[A-Z][A-Za-z0-9]*[a-z]/.test(id)) cls = 'type';
      out += span(cls, id);
    } else out += esc(m[5]);
  }
  return out;
}

const GRAPH_RE = /(n\d+)|(φ[ᶠᴵᵀ]?)|(\[-?[\d∞+]+, -?[\d∞+]+\])|(\b[A-Z][A-Za-z0-9]+)|([│╭╰─►▼↓├╮╯┤↱↳]+)|(\b\d+(?=:))|(, \d+ uses|, cannot truncate to int32|, can truncate to int32)|([\s\S])/g;

function highlightGraph(text) {
  if (/^[\s│╭╰─►▼]*\d+ : [0-9a-f]{2} /.test(text)) {
    return span('dim', text).replace(/EmbeddedFeedback\[[A-Za-z]+\]/, s => `</span>${span('const', s)}<span class="tok-dim">`);
  }
  if (/[↱↳] (eager|lazy)/.test(text)) {
    return span('soft', text).replace(/@-?\d+/, s => `</span>${span('num', s)}<span class="tok-soft">`);
  }
  let out = '';
  GRAPH_RE.lastIndex = 0;
  let m;
  while ((m = GRAPH_RE.exec(text))) {
    if (m[1]) out += span('ref', m[1]);
    else if (m[2]) out += span('phi', m[2]);
    else if (m[3]) out += span('num', m[3]);
    else if (m[4]) out += span(m[4] === 'Block' ? 'kw' : 'op', m[4]);
    else if (m[5]) out += span('dim', m[5]);
    else if (m[6]) out += span('id', m[6]);
    else if (m[7]) out += span('dim', m[7]);
    else out += esc(m[8]);
  }
  return out;
}

function highlight(text, lang) {
  return lang === 'maglev' ? highlightGraph(text) : highlightCode(text, lang);
}

// --- Figures ---------------------------------------------------------------

const NOTE_COLORS = 6;
const STATUS_LABEL = {verified: 'verified', unverified: 'not verified', review: 'look here'};

function chip(status) {
  return status ? h('span', {class: `chip ${status}`}, STATUS_LABEL[status]) : null;
}

function renderPane(pane) {
  const first = pane.segments[0];
  const last = pane.segments[pane.segments.length - 1];
  const [dir, base] = pathParts(pane.path);
  const allNew = pane.kind === 'source' &&
      pane.segments.every(seg => seg.rows.every(row => row.t === 'add'));
  const head = h('div', {class: 'pane-head'},
      pane.label && h('span', {class: 'label'}, pane.label),
      h('span', {class: 'where', title: pane.path},
        h('bdi', {dir: 'ltr'}, dir, h('b', {}, base), `:${first.start}–${last.end}`)),
      pane.kind === 'source'
          ? h('a', {class: 'src', href: pane.link, target: '_blank', rel: 'noopener noreferrer'},
              `${allNew ? 'new in ' : ''}${pane.rev} ↗`)
          : h('span', {class: 'src'}, 'captured'));

  const inner = h('div', {class: 'code-inner'});
  pane.segments.forEach((seg, i) => {
    if (i > 0) {
      const skipped = seg.start - pane.segments[i - 1].end - 1;
      inner.append(h('div', {class: 'gap'}, `${skipped} line${skipped === 1 ? '' : 's'}`));
    }
    for (const row of seg.rows) {
      inner.append(h('div', {class: `row t-${row.t}`, 'data-n': row.n},
          h('span', {class: 'no'}, row.n ?? '−'),
          h('span', {class: 'mk'}),
          h('span', {class: 'tx', html: highlight(row.text, pane.lang) || ' '})));
    }
  });
  const code = h('div', {class: 'code'}, inner);
  return h('div', {class: allNew ? 'pane all-new' : 'pane'}, head, code,
           pane.command && h('div', {class: 'cmd', title: pane.command}, pane.command));
}

function renderFigure(fig) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('class', 'links');
  const paneEls = fig.panes.map(renderPane);
  const panes = h('div', {class: 'panes', 'data-n': fig.panes.length}, paneEls, svg);
  const noteEls = [];
  const figure = h('div', {class: 'figure', id: fig.id},
      fig.title && h('div', {class: 'fig-head'},
          h('h4', {}, fig.title),
          fig.caption && h('span', {class: 'cap'}, fig.caption)),
      panes);

  const state = {hover: null, pinned: null};
  const notes = fig.notes || [];
  const rowsOf = notes.map(() => []);

  notes.forEach((note, i) => {
    const color = `var(--n${i % NOTE_COLORS + 1})`;
    for (const anchor of note.anchors || []) {
      const code = paneEls[anchor.pane].querySelector('.code-inner');
      const group = [];
      // Walk the rows the pane has, not the numbers the anchor spans.
      for (const row of code.querySelectorAll('.row[data-n]')) {
        const n = Number(row.dataset.n);
        if (!(n >= anchor.start && n <= anchor.end)) continue;
        group.push(row);
        if (!row.classList.contains('anch')) {
          row.classList.add('anch');
          row.style.setProperty('--c', color);
          row.dataset.note = i;
        }
      }
      if (group.length && !group[0].querySelector('.badge')) {
        const badge = h('span', {class: 'badge'}, i + 1);
        badge.style.setProperty('--c', color);
        group[0].querySelector('.mk').append(badge);
      }
      rowsOf[i].push({pane: anchor.pane, rows: group});
    }
    const el = h('div', {class: 'note', 'data-i': i},
        h('span', {class: 'badge'}, i + 1),
        h('p', {html: inline(note.text)}, ' ', chip(note.status)));
    el.style.setProperty('--c', color);
    noteEls.push(el);
  });
  if (noteEls.length) figure.append(h('div', {class: 'notes'}, noteEls));

  function current() {
    return state.hover ?? state.pinned;
  }

  function update() {
    const active = current();
    figure.classList.toggle('active', active != null);
    figure.querySelectorAll('.row.on').forEach(r => {
      r.classList.remove('on');
      r.style.setProperty('--c', `var(--n${r.dataset.note % NOTE_COLORS + 1})`);
    });
    noteEls.forEach((el, i) => {
      el.classList.toggle('on', i === active);
      el.classList.toggle('pinned', i === state.pinned);
    });
    if (active != null) {
      for (const group of rowsOf[active]) {
        for (const row of group.rows) {
          row.classList.add('on');
          row.style.setProperty('--c', `var(--n${active % NOTE_COLORS + 1})`);
        }
      }
    }
    drawLinks(svg, panes, paneEls, active == null ? [] : rowsOf[active],
              `var(--n${(active ?? 0) % NOTE_COLORS + 1})`);
  }

  function reveal(i) {
    for (const group of rowsOf[i]) {
      if (!group.rows.length) continue;
      const code = paneEls[group.pane].querySelector('.code');
      const top = group.rows[0].offsetTop;
      const bottom = group.rows[group.rows.length - 1].offsetTop + group.rows[0].offsetHeight;
      if (top < code.scrollTop || bottom > code.scrollTop + code.clientHeight) {
        code.scrollTo({top: Math.max(0, (top + bottom - code.clientHeight) / 2), behavior: 'smooth'});
      }
    }
  }

  function pin(i) {
    state.pinned = state.pinned === i ? null : i;
    if (state.pinned != null) reveal(i);
    update();
  }

  noteEls.forEach((el, i) => {
    el.addEventListener('mouseenter', () => { state.hover = i; update(); });
    el.addEventListener('mouseleave', () => { state.hover = null; update(); });
    el.addEventListener('click', () => pin(i));
  });
  panes.addEventListener('mouseover', e => {
    const row = e.target.closest('.row.anch');
    const i = row ? Number(row.dataset.note) : null;
    if (i !== state.hover) { state.hover = i; update(); }
  });
  panes.addEventListener('mouseleave', () => { state.hover = null; update(); });
  panes.addEventListener('click', e => {
    const row = e.target.closest('.row.anch');
    if (row) pin(Number(row.dataset.note));
  });
  for (const pane of paneEls) {
    pane.querySelector('.code').addEventListener('scroll', () => {
      if (current() != null) update();
    }, {passive: true});
  }
  new ResizeObserver(() => { if (current() != null) update(); }).observe(panes);
  document.addEventListener('keydown', e => {
    if (e.key === 'Escape' && state.pinned != null) { state.pinned = null; update(); }
  });
  return figure;
}

// Draws connectors between the anchors of the active note. Adjacent panes get
// a direct curve; panes further apart are routed underneath the ones between.
function drawLinks(svg, panes, paneEls, groups, color) {
  svg.replaceChildren();
  if (groups.length < 2) return;
  const origin = panes.getBoundingClientRect();
  const boxes = groups.filter(g => g.rows.length).map(g => {
    const view = paneEls[g.pane].querySelector('.code').getBoundingClientRect();
    const pane = paneEls[g.pane].getBoundingClientRect();
    const top = g.rows[0].getBoundingClientRect().top;
    const bottom = g.rows[g.rows.length - 1].getBoundingClientRect().bottom;
    const clamp = y => Math.min(Math.max(y, view.top + 4), view.bottom - 4);
    return {
      pane: g.pane,
      left: pane.left - origin.left,
      right: pane.right - origin.left,
      y: clamp((top + bottom) / 2) - origin.top,
      bottom: pane.bottom - origin.top,
    };
  }).sort((a, b) => a.pane - b.pane || a.y - b.y);

  const add = d => {
    for (const cls of ['halo', '']) {
      const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
      path.setAttribute('d', d);
      if (cls) path.setAttribute('class', cls);
      else path.style.stroke = color;
      svg.append(path);
    }
  };
  const dot = (x, y) => {
    const c = document.createElementNS('http://www.w3.org/2000/svg', 'circle');
    c.setAttribute('cx', x); c.setAttribute('cy', y); c.setAttribute('r', 3.5);
    c.style.fill = color;
    svg.append(c);
  };

  for (let i = 0; i + 1 < boxes.length; i++) {
    const a = boxes[i], b = boxes[i + 1];
    if (a.pane === b.pane || b.left < a.right) continue;
    const gap = b.left - a.right;
    if (b.pane - a.pane === 1) {
      const mid = a.right + gap / 2;
      add(`M${a.right},${a.y} C${mid},${a.y} ${mid},${b.y} ${b.left},${b.y}`);
    } else {
      const g = 15, r = 9;
      const x1 = a.right + g, x2 = b.left - g;
      const low = Math.max(a.bottom, b.bottom) + 9;
      add(`M${a.right},${a.y} H${x1 - r} Q${x1},${a.y} ${x1},${a.y + r} V${low - r} ` +
          `Q${x1},${low} ${x1 + r},${low} H${x2 - r} Q${x2},${low} ${x2},${low - r} ` +
          `V${b.y + r} Q${x2},${b.y} ${x2 + r},${b.y} H${b.left}`);
    }
    dot(a.right, a.y);
    dot(b.left, b.y);
  }
}

// --- Blocks ----------------------------------------------------------------

function renderBlock(block) {
  switch (block.type) {
    case 'prose':
      return h('div', {class: 'block prose measure'}, paragraphs(block.md));
    case 'figure':
      return renderFigure(block);
    case 'aside':
      return h('details', {class: 'aside'},
          h('summary', {}, block.title),
          h('div', {class: 'inner'}, block.blocks.map(renderBlock)));
    case 'risks':
      return h('div', {class: 'block risks'}, block.items.map(item =>
          h('div', {class: `risk ${item.level}`},
              h('div', {class: 'top'}, h('span', {class: 'lv'}, item.level), chip(item.status)),
              h('h4', {}, item.title),
              h('p', {html: inline(item.md)}),
              item.see && h('a', {class: 'see', href: `#${item.see}`, onclick: () => flash(item.see)},
                            'Show the code →'))));
    case 'skim':
      return h('div', {class: 'block skim'}, block.items.map(item =>
          h('div', {class: 'item'}, pathEl(item.path), h('p', {html: inline(item.md)}))));
  }
  return null;
}

function flash(id) {
  const el = document.getElementById(id);
  if (!el) return;
  el.classList.remove('flash');
  requestAnimationFrame(() => el.classList.add('flash'));
}

function renderHero() {
  const c = DATA.change;
  const added = DATA.files.reduce((s, f) => s + f.added, 0);
  const removed = DATA.files.reduce((s, f) => s + f.removed, 0);
  const scale = Math.sqrt(Math.max(1, ...DATA.files.map(f => f.added + f.removed)));
  const width = n => `${(Math.sqrt(n) / scale * 100).toFixed(1)}%`;
  const about = [`CL ${c.number}`, `patchset ${c.patchset}`, c.owner].filter(Boolean).join(' · ');
  return h('header', {class: 'hero'},
      h('div', {class: 'kicker'}, c.component ? `${c.component} ` : null,
        h('span', {}, c.component ? `· ${about}` : about)),
      h('h1', {}, DATA.title),
      h('p', {class: 'lede measure'}, DATA.lede),
      h('div', {class: 'parts'}, (DATA.parts || []).map(p =>
          h('a', {class: 'part', href: `#${p.to}`},
              h('div', {class: 'num'}, p.n), h('h3', {}, p.title), h('p', {}, p.text)))),
      h('div', {class: 'map'},
          h('div', {class: 'map-head'}, h('b', {}, 'Change map'),
            h('span', {}, `${DATA.files.length} files  +${added} −${removed}`)),
          DATA.files.map(f =>
              h('a', {class: 'file', href: f.link, target: '_blank', rel: 'noopener noreferrer'},
                  h('span', {class: `role ${f.role || ''}`}, h('i'), f.role || ''),
                  pathEl(f.path),
                  h('span', {class: 'bar'},
                      h('span', {class: 'track'},
                          h('i', {class: 'a', style: `width:${width(f.added)}`}),
                          f.removed ? h('i', {class: 'r', style: `width:${width(f.removed)}`}) : null),
                      h('span', {class: 'nums'}, h('span', {class: 'p'}, `+${f.added}`), ' ',
                        h('span', {class: 'm'}, `−${f.removed}`))),
                  h('span', {class: 'note'}, f.note || '')))));
}

function renderRail(meta) {
  const c = DATA.change;
  const links = DATA.sections.map(s =>
      h('a', {href: `#${s.id}`, 'data-id': s.id}, h('span', {class: 'k'}, s.kicker), s.title));
  const toggle = h('button', {class: 'theme', onclick: () => {
    const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
    document.documentElement.dataset.theme = next;
  }}, 'Theme');
  document.getElementById('rail').append(
      h('div', {class: 'cl'},
          h('a', {href: c.link, target: '_blank', rel: 'noopener noreferrer'},
            `CL ${c.number} · PS${c.patchset} ↗`),
          meta && h('span', {class: 'rev'},
                    `rev ${meta.rev} · ${meta.pushed_at.slice(0, 16).replace('T', ' ')}`)),
      h('nav', {}, links),
      h('div', {class: 'legend'},
          h('div', {}, chip('verified'), 'checked against a run'),
          h('div', {}, chip('unverified'), 'inferred from reading'),
          h('div', {}, chip('review'), 'needs your judgement')),
      toggle);

  const observer = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      for (const a of links) a.classList.toggle('on', a.dataset.id === entry.target.id);
    }
  }, {rootMargin: '-10% 0px -75% 0px'});
  document.querySelectorAll('.section').forEach(s => observer.observe(s));
}

// Renders a resolved document. `meta` is set when the document came from a
// server and describes the stored revision.
function render(data, meta) {
  DATA = data;
  document.title = `${DATA.title} · CL ${DATA.change.number}`;
  const root = document.getElementById('root');
  root.replaceChildren(renderHero());
  for (const s of DATA.sections) {
    root.append(h('section', {class: 'section', id: s.id},
        h('div', {class: 'kicker'}, s.kicker),
        h('h2', {}, s.title),
        s.blocks.map(renderBlock)));
  }
  renderRail(meta);
}

// Served mode: the page path is /<slug>, the document is at /<slug>.json.
async function load() {
  const root = document.getElementById('root');
  const response = await fetch(`${location.pathname}.json${location.search}`,
                               {credentials: 'omit'});
  if (!response.ok) {
    root.replaceChildren(h('p', {class: 'load-error'},
        response.status === 404 ? 'No such walkthrough.' : `Loading failed (${response.status}).`));
    return;
  }
  const body = await response.json();
  render(body.resolved, body.meta);
}

document.documentElement.dataset.theme =
    matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
if (window.EXPLAIN_DATA) render(window.EXPLAIN_DATA, null);
else load();
