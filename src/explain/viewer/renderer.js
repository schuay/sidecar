// Copyright 2026 The explain developers
// SPDX-License-Identifier: MIT

// Host-free walkthrough renderer.
//
// Exports {SUPPORTED_VERSIONS, STATUS_LABELS, render, renderChip, highlight}
// via CommonJS (module.exports) or globalThis.ExplainRenderer.
//
// No globals, no fetch, no document.title, no inline styles or handlers.

(function (global, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else global.ExplainRenderer = api;
})(typeof globalThis !== 'undefined' ? globalThis : this, () => {
  'use strict';

  const SUPPORTED_VERSIONS = Object.freeze([1]);
  const NOTE_COLORS = 6;
  const STATUS_LABELS = Object.freeze({
    verified: 'verified',
    unverified: 'not verified',
    review: 'look here',
  });
  const VALID_ROLES = new Set(['core', 'support', 'mechanical', 'test']);
  const VALID_LEVELS = new Set(['high', 'medium', 'low']);
  const VALID_ROW_TYPES = new Set(['ctx', 'add', 'del']);

  // Track active controllers per mount element so re-rendering into the same
  // container cleans up prior observers and listeners automatically.
  const ACTIVE = new WeakMap();

  // --- Utilities -----------------------------------------------------------

  function isSafeHref(value) {
    return typeof value === 'string' && /^(https:\/\/|#)/.test(value);
  }

  function isExternalHttps(value) {
    return typeof value === 'string' && value.startsWith('https://');
  }

  function esc(s) {
    return String(s ?? '').replace(/[&<>]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;'}[c]));
  }

  function inline(md) {
    return esc(md)
        .replace(/`([^`]+)`/g, (_, c) => `<code>${c}</code>`)
        .replace(/\*\*([^*]+)\*\*/g, '<b>$1</b>')
        .replace(/\*([^*]+)\*/g, '<i>$1</i>')
        .replace(/\^(\d+)/g, '<sup>$1</sup>');
  }

  function pathParts(path) {
    const text = String(path ?? '');
    const i = text.lastIndexOf('/');
    return [text.slice(0, i + 1), text.slice(i + 1)];
  }

  function createDomHelper(ownerDoc) {
    function h(tag, attrs, ...children) {
      const el = ownerDoc.createElement(tag);
      for (const [k, v] of Object.entries(attrs || {})) {
        if (v == null || v === false) continue;
        if (k === 'class') el.className = v;
        else if (k === 'html') el.innerHTML = v;
        else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
        else if (k === 'style' && typeof v === 'object') {
          for (const [prop, val] of Object.entries(v)) {
            if (val != null) el.style.setProperty(prop, String(val));
          }
        } else if (k === 'href') {
          if (isSafeHref(v)) el.setAttribute(k, v);
        } else {
          el.setAttribute(k, v);
        }
      }
      for (const c of children.flat()) {
        if (c != null && c !== false) el.append(c);
      }
      return el;
    }

    function paragraphs(md) {
      return String(md ?? '').split(/\n\n+/).map(p => h('p', {html: inline(p)}));
    }

    function pathEl(path) {
      const [dir, base] = pathParts(path);
      // The container is rtl so that long paths truncate on the left; the text
      // itself stays ltr.
      return h('span', {class: 'ex-path', title: path},
               h('bdi', {dir: 'ltr'}, dir, h('b', {}, base)));
    }

    return {h, paragraphs, pathEl};
  }

  // --- Syntax highlighting -------------------------------------------------

  const KEYWORDS = {
    cpp: new Set(('auto bool break case class const constexpr continue define else for if ' +
                  'inline int namespace nullptr return static struct template typename using ' +
                  'void while true false double int32_t int64_t size_t').split(' ')),
    js: new Set('function let const var for if else return new of in true false'.split(' ')),
  };
  const CODE_RE = /(\/\/.*$)|("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|(\b0x[0-9a-fA-F]+\b|\b\d+(?:\.\d+)?\b)|(%?[A-Za-z_][A-Za-z0-9_]*)|([\s\S])/g;

  function span(cls, text) {
    return cls ? `<span class="ex-tok-${cls}">${esc(text)}</span>` : esc(text);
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
      return span('dim', text).replace(
          /EmbeddedFeedback\[[A-Za-z]+\]/,
          s => `</span>${span('const', s)}<span class="ex-tok-dim">`);
    }
    if (/[↱↳] (eager|lazy)/.test(text)) {
      return span('soft', text).replace(
          /@-?\d+/,
          s => `</span>${span('num', s)}<span class="ex-tok-soft">`);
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
    const value = String(text ?? '');
    return lang === 'maglev' ? highlightGraph(value) : highlightCode(value, lang);
  }

  // --- Status chips --------------------------------------------------------

  function renderChip(status, ownerDoc) {
    if (!status || !Object.prototype.hasOwnProperty.call(STATUS_LABELS, status)) return null;
    const doc = ownerDoc || document;
    const el = doc.createElement('span');
    el.className = `ex-chip ${status}`;
    el.append(STATUS_LABELS[status]);
    return el;
  }

  // --- Header normalization ------------------------------------------------

  // Supports both the future Gerrit-free `anchor` shape and the current
  // `change` shape so the renderer stays independent of Gerrit fields.
  function headerInfo(data) {
    if (data.anchor && typeof data.anchor === 'object') {
      const a = data.anchor;
      const parts = [a.label, a.owner].filter(Boolean);
      return {component: a.component || null, about: parts.join(' · ')};
    }
    if (data.change && typeof data.change === 'object') {
      const c = data.change;
      const parts = [
        c.number != null ? `CL ${c.number}` : null,
        c.patchset != null ? `patchset ${c.patchset}` : null,
        c.owner,
      ].filter(Boolean);
      return {component: c.component || null, about: parts.join(' · ')};
    }
    return {component: null, about: ''};
  }

  // --- SVG connectors ------------------------------------------------------

  // Draws connectors between the anchors of the active note. Adjacent panes get
  // a direct curve; panes further apart are routed underneath the ones between.
  function drawLinks(ownerDoc, svg, panes, paneEls, groups, color) {
    svg.replaceChildren();
    if (groups.length < 2) return;
    const origin = panes.getBoundingClientRect();
    const boxes = groups.filter(g => g.rows.length).map(g => {
      const view = paneEls[g.pane].querySelector('.ex-code').getBoundingClientRect();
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
        const path = ownerDoc.createElementNS('http://www.w3.org/2000/svg', 'path');
        path.setAttribute('d', d);
        if (cls) path.setAttribute('class', cls);
        else path.style.setProperty('stroke', color);
        svg.append(path);
      }
    };
    const dot = (x, y) => {
      const c = ownerDoc.createElementNS('http://www.w3.org/2000/svg', 'circle');
      c.setAttribute('cx', x);
      c.setAttribute('cy', y);
      c.setAttribute('r', 3.5);
      c.style.setProperty('fill', color);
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

  // --- Main render entry point ---------------------------------------------

  function render(data, rootElement, options = {}) {
    if (!data || typeof data !== 'object' || Array.isArray(data)) {
      throw new TypeError('walkthrough document must be an object');
    }
    if (!rootElement || typeof rootElement.replaceChildren !== 'function') {
      throw new TypeError('rootElement must be a DOM element');
    }
    if (data.version !== undefined && !SUPPORTED_VERSIONS.includes(data.version)) {
      throw new Error(`unsupported walkthrough version: ${data.version}`);
    }

    const previous = ACTIVE.get(rootElement);
    if (previous) previous.destroy();

    const ownerDoc = rootElement.ownerDocument || document;
    const {h, paragraphs, pathEl} = createDomHelper(ownerDoc);
    const onOpenLocation = typeof options.onOpenLocation === 'function' ? options.onOpenLocation : null;
    const onNavigate = typeof options.onNavigate === 'function' ? options.onNavigate : null;
    const targets = new Map();
    const unpinners = [];
    const cleanups = [];
    let destroyed = false;

    function focusTarget(id) {
      const el = targets.get(id);
      if (!el) return false;
      el.classList.remove('flash');
      if (typeof requestAnimationFrame === 'function') {
        requestAnimationFrame(() => el.classList.add('flash'));
      } else {
        el.classList.add('flash');
      }
      if (onNavigate) onNavigate(id);
      return true;
    }

    function renderPane(pane) {
      const segments = Array.isArray(pane.segments) ? pane.segments : [];
      const first = segments[0];
      const last = segments[segments.length - 1];
      const [dir, base] = pathParts(pane.path);
      const rangeSuffix = first && last ? `:${first.start}–${last.end}` : '';
      const allNew = pane.kind === 'source' && segments.length > 0 &&
          segments.every(seg => seg.rows.length > 0 && seg.rows.every(row => row.t === 'add'));

      let sourceAction = null;
      if (pane.kind === 'source') {
        const revLabel = pane.rev ? `${allNew ? 'new in ' : ''}${pane.rev}` : 'source';
        const loc = {
          kind: 'source',
          path: pane.path,
          line: first ? first.start : 1,
          endLine: last ? last.end : 1,
          link: isExternalHttps(pane.link) ? pane.link : null,
          rev: pane.rev || null,
        };
        if (onOpenLocation) {
          sourceAction = h('button', {
            type: 'button',
            class: 'ex-src ex-src-btn',
            onclick: () => onOpenLocation(loc),
          }, `${revLabel} ↗`);
        } else if (isExternalHttps(pane.link)) {
          sourceAction = h('a', {
            class: 'ex-src',
            href: pane.link,
            target: '_blank',
            rel: 'noopener noreferrer',
          }, `${revLabel} ↗`);
        } else if (pane.rev) {
          sourceAction = h('span', {class: 'ex-src'}, revLabel);
        }
      } else {
        sourceAction = h('span', {class: 'ex-src'}, 'captured');
      }

      const head = h('div', {class: 'ex-pane-head'},
          pane.label && h('span', {class: 'ex-label'}, pane.label),
          h('span', {class: 'ex-where', title: pane.path},
            h('bdi', {dir: 'ltr'}, dir, h('b', {}, base), rangeSuffix)),
          sourceAction);

      const inner = h('div', {class: 'ex-code-inner'});
      segments.forEach((seg, i) => {
        if (i > 0) {
          const skipped = seg.start - segments[i - 1].end - 1;
          inner.append(h('div', {class: 'ex-gap'}, `${skipped} line${skipped === 1 ? '' : 's'}`));
        }
        for (const row of seg.rows || []) {
          const rowType = VALID_ROW_TYPES.has(row.t) ? row.t : 'ctx';
          inner.append(h('div', {class: `ex-row t-${rowType}`, 'data-n': row.n},
              h('span', {class: 'ex-no'}, row.n ?? '−'),
              h('span', {class: 'ex-mk'}),
              h('span', {class: 'ex-tx', html: highlight(row.text, pane.lang) || ' '})));
        }
      });
      const code = h('div', {class: 'ex-code'}, inner);
      return h('div', {class: allNew ? 'ex-pane all-new' : 'ex-pane'}, head, code,
               pane.command && h('div', {class: 'ex-cmd', title: pane.command}, pane.command));
    }

    function renderFigure(fig) {
      const svg = ownerDoc.createElementNS('http://www.w3.org/2000/svg', 'svg');
      svg.setAttribute('class', 'ex-links');
      const paneList = Array.isArray(fig.panes) ? fig.panes : [];
      const paneEls = paneList.map(renderPane);
      const panes = h('div', {class: 'ex-panes', 'data-n': paneList.length}, paneEls, svg);
      const noteEls = [];
      const figure = h('div', {class: 'ex-figure', id: fig.id},
          fig.title && h('div', {class: 'ex-fig-head'},
              h('h4', {}, fig.title),
              fig.caption && h('span', {class: 'ex-cap'}, fig.caption)),
          panes);
      if (fig.id) targets.set(fig.id, figure);

      const state = {hover: null, pinned: null};
      const notes = Array.isArray(fig.notes) ? fig.notes : [];
      const rowsOf = notes.map(() => []);

      notes.forEach((note, i) => {
        const color = `var(--ex-n${i % NOTE_COLORS + 1})`;
        for (const anchor of note.anchors || []) {
          if (!paneEls[anchor.pane]) continue;
          const code = paneEls[anchor.pane].querySelector('.ex-code-inner');
          const group = [];
          // Walk the rows the pane has, not the numbers the anchor spans.
          for (const row of code.querySelectorAll('.ex-row[data-n]')) {
            const n = Number(row.dataset.n);
            if (!(n >= anchor.start && n <= anchor.end)) continue;
            group.push(row);
            if (!row.classList.contains('anch')) {
              row.classList.add('anch');
              row.style.setProperty('--ex-c', color);
              row.dataset.note = i;
            }
          }
          if (group.length && !group[0].querySelector('.ex-badge')) {
            const badge = h('span', {class: 'ex-badge'}, i + 1);
            badge.style.setProperty('--ex-c', color);
            group[0].querySelector('.ex-mk').append(badge);
          }
          rowsOf[i].push({pane: anchor.pane, rows: group});
        }
        const el = h('div', {class: 'ex-note', 'data-i': i},
            h('span', {class: 'ex-badge'}, i + 1),
            h('p', {html: inline(note.text)}, ' ', renderChip(note.status, ownerDoc)));
        el.style.setProperty('--ex-c', color);
        noteEls.push(el);
      });
      if (noteEls.length) figure.append(h('div', {class: 'ex-notes'}, noteEls));

      function current() {
        return state.hover ?? state.pinned;
      }

      function update() {
        const active = current();
        figure.classList.toggle('active', active != null);
        figure.querySelectorAll('.ex-row.on').forEach(r => {
          r.classList.remove('on');
          r.style.setProperty('--ex-c', `var(--ex-n${Number(r.dataset.note) % NOTE_COLORS + 1})`);
        });
        noteEls.forEach((el, i) => {
          el.classList.toggle('on', i === active);
          el.classList.toggle('pinned', i === state.pinned);
        });
        if (active != null) {
          for (const group of rowsOf[active]) {
            for (const row of group.rows) {
              row.classList.add('on');
              row.style.setProperty('--ex-c', `var(--ex-n${active % NOTE_COLORS + 1})`);
            }
          }
        }
        drawLinks(ownerDoc, svg, panes, paneEls, active == null ? [] : rowsOf[active],
                  `var(--ex-n${(active ?? 0) % NOTE_COLORS + 1})`);
      }

      function reveal(i) {
        for (const group of rowsOf[i]) {
          if (!group.rows.length) continue;
          const code = paneEls[group.pane].querySelector('.ex-code');
          const top = group.rows[0].offsetTop;
          const bottom = group.rows[group.rows.length - 1].offsetTop + group.rows[0].offsetHeight;
          if (typeof code.scrollTo === 'function' &&
              (top < code.scrollTop || bottom > code.scrollTop + code.clientHeight)) {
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
        const row = e.target && typeof e.target.closest === 'function'
            ? e.target.closest('.ex-row.anch') : null;
        const i = row ? Number(row.dataset.note) : null;
        if (i !== state.hover) { state.hover = i; update(); }
      });
      panes.addEventListener('mouseleave', () => { state.hover = null; update(); });
      panes.addEventListener('click', e => {
        const row = e.target && typeof e.target.closest === 'function'
            ? e.target.closest('.ex-row.anch') : null;
        if (row) pin(Number(row.dataset.note));
      });
      for (const pane of paneEls) {
        pane.querySelector('.ex-code').addEventListener('scroll', () => {
          if (current() != null) update();
        }, {passive: true});
      }
      if (typeof ResizeObserver === 'function') {
        const ro = new ResizeObserver(() => { if (current() != null) update(); });
        ro.observe(panes);
        cleanups.push(() => { if (typeof ro.disconnect === 'function') ro.disconnect(); });
      }
      unpinners.push(() => {
        if (state.pinned != null) {
          state.pinned = null;
          update();
        }
      });
      return figure;
    }

    function renderBlock(block) {
      if (!block || typeof block !== 'object') return null;
      switch (block.type) {
        case 'prose':
          return h('div', {class: 'ex-block ex-prose ex-measure'}, paragraphs(block.md));
        case 'figure':
          return renderFigure(block);
        case 'aside':
          return h('details', {class: 'ex-aside'},
              h('summary', {}, block.title),
              h('div', {class: 'ex-inner'}, (block.blocks || []).map(renderBlock)));
        case 'risks':
          return h('div', {class: 'ex-block ex-risks'}, (block.items || []).map(item => {
            const level = VALID_LEVELS.has(item.level) ? item.level : 'low';
            return h('div', {class: `ex-risk ${level}`},
                h('div', {class: 'ex-top'},
                    h('span', {class: 'ex-lv'}, level),
                    renderChip(item.status, ownerDoc)),
                h('h4', {}, item.title),
                h('p', {html: inline(item.md)}),
                item.see && h('a', {
                  class: 'ex-see',
                  href: `#${item.see}`,
                  onclick: e => {
                    if (onNavigate && e && typeof e.preventDefault === 'function') e.preventDefault();
                    focusTarget(item.see);
                  },
                }, 'Show the code →'));
          }));
        case 'skim':
          return h('div', {class: 'ex-block ex-skim'}, (block.items || []).map(item =>
              h('div', {class: 'ex-item'}, pathEl(item.path), h('p', {html: inline(item.md)}))));
        default:
          // Forward-compatible with additive block types from newer producers.
          return null;
      }
    }

    function renderFileRow(f, width) {
      const role = VALID_ROLES.has(f.role) ? f.role : '';
      const children = [
        h('span', {class: role ? `ex-role ${role}` : 'ex-role'}, h('i'), role),
        pathEl(f.path),
        h('span', {class: 'ex-bar'},
            h('span', {class: 'ex-track'},
                h('i', {class: 'a', style: {width: width(f.added)}}),
                f.removed ? h('i', {class: 'r', style: {width: width(f.removed)}}) : null),
            h('span', {class: 'ex-nums'},
                h('span', {class: 'p'}, `+${f.added}`), ' ',
                h('span', {class: 'm'}, `−${f.removed}`))),
        h('span', {class: 'ex-note-text'}, f.note || ''),
      ];
      if (onOpenLocation) {
        const loc = {
          kind: 'file',
          path: f.path,
          line: 1,
          link: isExternalHttps(f.link) ? f.link : null,
        };
        return h('button', {
          type: 'button',
          class: 'ex-file ex-file-btn',
          onclick: () => onOpenLocation(loc),
        }, children);
      }
      if (isExternalHttps(f.link)) {
        return h('a', {
          class: 'ex-file',
          href: f.link,
          target: '_blank',
          rel: 'noopener noreferrer',
        }, children);
      }
      return h('div', {class: 'ex-file'}, children);
    }

    function renderHero() {
      const {component, about} = headerInfo(data);
      const kicker = (component || about)
          ? h('div', {class: 'ex-kicker'},
              component ? `${component} ` : null,
              about ? h('span', {}, component ? `· ${about}` : about) : null)
          : null;

      const parts = Array.isArray(data.parts) && data.parts.length
          ? h('div', {class: 'ex-parts'}, data.parts.map(p =>
              h('a', {
                class: 'ex-part',
                href: `#${p.to}`,
                onclick: e => {
                  if (onNavigate && e && typeof e.preventDefault === 'function') e.preventDefault();
                  focusTarget(p.to);
                },
              },
              h('div', {class: 'ex-num'}, p.n),
              h('h3', {}, p.title),
              h('p', {}, p.text))))
          : null;

      let map = null;
      if (Array.isArray(data.files) && data.files.length) {
        const added = data.files.reduce((s, f) => s + (f.added || 0), 0);
        const removed = data.files.reduce((s, f) => s + (f.removed || 0), 0);
        const scale = Math.sqrt(Math.max(1, ...data.files.map(f => (f.added || 0) + (f.removed || 0))));
        const width = n => `${(Math.sqrt(n || 0) / scale * 100).toFixed(1)}%`;
        map = h('div', {class: 'ex-map'},
            h('div', {class: 'ex-map-head'},
                h('b', {}, 'Change map'),
                h('span', {}, `${data.files.length} files  +${added} −${removed}`)),
            data.files.map(f => renderFileRow(f, width)));
      }

      return h('header', {class: 'ex-hero'},
          kicker,
          h('h1', {}, data.title),
          h('p', {class: 'ex-lede ex-measure'}, data.lede),
          parts,
          map);
    }

    const container = h('div', {class: 'ex-doc'}, renderHero());
    const sections = [];
    for (const s of data.sections || []) {
      const el = h('section', {class: 'ex-section', id: s.id},
          h('div', {class: 'ex-kicker'}, s.kicker),
          h('h2', {}, s.title),
          (s.blocks || []).map(renderBlock));
      if (s.id) targets.set(s.id, el);
      sections.push({id: s.id, kicker: s.kicker, title: s.title, element: el});
      container.append(el);
    }

    function setTheme(theme) {
      if (theme === 'dark' || theme === 'light') {
        container.setAttribute('data-theme', theme);
      } else if (typeof container.removeAttribute === 'function') {
        container.removeAttribute('data-theme');
      } else {
        delete container.dataset.theme;
      }
    }
    if (options.theme) setTheme(options.theme);

    const onKeyDown = e => {
      if (e && e.key === 'Escape') {
        for (const unpin of unpinners) unpin();
      }
    };
    if (typeof ownerDoc.addEventListener === 'function') {
      ownerDoc.addEventListener('keydown', onKeyDown);
      cleanups.push(() => {
        if (typeof ownerDoc.removeEventListener === 'function') {
          ownerDoc.removeEventListener('keydown', onKeyDown);
        }
      });
    }

    rootElement.replaceChildren(container);

    const controller = {
      root: container,
      sections,
      focusTarget,
      setTheme,
      destroy() {
        if (destroyed) return;
        destroyed = true;
        for (const fn of cleanups) fn();
        cleanups.length = 0;
        unpinners.length = 0;
        targets.clear();
        if (ACTIVE.get(rootElement) === controller) ACTIVE.delete(rootElement);
        rootElement.replaceChildren();
      },
    };
    ACTIVE.set(rootElement, controller);
    return controller;
  }

  return Object.freeze({
    SUPPORTED_VERSIONS,
    STATUS_LABELS,
    render,
    renderChip,
    highlight,
  });
});
