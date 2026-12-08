// SPDX-License-Identifier: MIT

// CodePane: a single source or capture code panel with diff markers, line
// gaps, syntax highlighting, and an optional open-location action. With
// {head: false} it has no header naming the file.

(function (global, factory) {
  'use strict';
  const deps = typeof module === 'object' && module.exports
      ? {...require('../dom.js'), ...require('../highlight.js')}
      : global.SidecarUI;
  const api = factory(deps);
  if (typeof module === 'object' && module.exports) module.exports = api;
  else Object.assign(global.SidecarUI, api);
})(typeof globalThis !== 'undefined' ? globalThis : this, ({createContext, isExternalHttps, pathParts, shortDir, highlight}) => {

  const VALID_ROW_TYPES = new Set(['ctx', 'add', 'del']);

  function CodePane(pane, context, options = {}) {
    const ctx = createContext(context);
    const {h, onOpenLocation} = ctx;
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
          class: 'sc-src sc-src-btn',
          onclick: () => onOpenLocation(loc),
        }, `${revLabel} ↗`);
      } else if (isExternalHttps(pane.link)) {
        sourceAction = h('a', {
          class: 'sc-src',
          href: pane.link,
          target: '_blank',
          rel: 'noopener noreferrer',
        }, `${revLabel} ↗`);
      } else if (pane.rev) {
        sourceAction = h('span', {class: 'sc-src'}, revLabel);
      }
    } else {
      sourceAction = h('span', {class: 'sc-src'}, 'captured');
    }

    const head = options.head === false ? null : h('div', {class: 'sc-pane-head'},
        pane.label && h('span', {class: 'sc-label'}, pane.label),
        h('span', {class: 'sc-where', title: pane.path},
          shortDir(dir), h('b', {}, base), rangeSuffix),
        sourceAction);

    const baseLink = pane.kind === 'source' && isExternalHttps(pane.link) ? pane.link : null;
    function lineLink(n) {
      if (!baseLink || n == null) return null;
      return `${baseLink.replace(/#\d+$/, '')}#${n}`;
    }

    function renderLineNo(n) {
      if (n == null) return h('span', {class: 'sc-no'}, '\u2212');
      if (pane.kind === 'source' && onOpenLocation) {
        const loc = {
          kind: 'source',
          path: pane.path,
          line: n,
          endLine: n,
          link: lineLink(n),
          rev: pane.rev || null,
        };
        return h('button', {
          type: 'button',
          class: 'sc-no sc-no-link',
          title: `Open ${pane.path}:${n}`,
          onclick: e => {
            if (e && typeof e.stopPropagation === 'function') e.stopPropagation();
            onOpenLocation(loc);
          },
        }, n);
      }
      const href = lineLink(n);
      if (href) {
        return h('a', {
          class: 'sc-no sc-no-link',
          href,
          target: '_blank',
          rel: 'noopener noreferrer',
          title: `Open ${pane.path}:${n}`,
          onclick: e => { if (e && typeof e.stopPropagation === 'function') e.stopPropagation(); },
        }, n);
      }
      return h('span', {class: 'sc-no'}, n);
    }

    function renderRow(row, extraClass) {
      const rowType = VALID_ROW_TYPES.has(row.t) ? row.t : 'ctx';
      const cls = extraClass ? `sc-row t-${rowType} ${extraClass}` : `sc-row t-${rowType}`;
      return h('div', {class: cls, 'data-n': row.n},
          renderLineNo(row.n),
          h('span', {class: 'sc-mk'}),
          h('span', {class: 'sc-tx', html: highlight(row.text, pane.lang, row.style) || ' '}));
    }

    const inner = h('div', {class: 'sc-code-inner'});
    segments.forEach((seg, i) => {
      if (i > 0) {
        const skipped = seg.start - segments[i - 1].end - 1;
        const label = `${skipped} line${skipped === 1 ? '' : 's'}`;
        if (Array.isArray(seg.gap_before) && seg.gap_before.length) {
          const slot = h('div', {class: 'sc-gap-slot'});
          const btn = h('button', {
            type: 'button',
            class: 'sc-gap sc-gap-btn',
            title: `Expand ${label} of surrounding context`,
            onclick: () => {
              slot.replaceChildren(...seg.gap_before.map(r => renderRow(r, 'sc-row-expanded')));
              if (ctx.onLayoutChange) ctx.onLayoutChange();
            },
          }, `\u25be ${label}`);
          slot.append(btn);
          inner.append(slot);
        } else {
          inner.append(h('div', {class: 'sc-gap'}, label));
        }
      }
      for (const row of seg.rows || []) inner.append(renderRow(row, ''));
    });
    const code = h('div', {class: 'sc-code'}, inner);

    // Highlight every occurrence of the hovered token within this pane when it
    // appears at least twice (e.g. an SSA ref and its definition, or a variable
    // across statements).
    let activeTok = null;
    let matchedEls = [];
    function clearTok() {
      for (const el of matchedEls) el.classList.remove('sc-tok-match');
      matchedEls = [];
      activeTok = null;
    }
    code.addEventListener('mouseover', e => {
      const el = e.target && typeof e.target.closest === 'function'
          ? e.target.closest('[data-tok]') : null;
      const tok = el ? el.dataset.tok : null;
      if (tok === activeTok) return;
      clearTok();
      if (!tok) return;
      const hits = [...inner.querySelectorAll('[data-tok]')].filter(n => n.dataset.tok === tok);
      if (hits.length < 2) return;
      activeTok = tok;
      matchedEls = hits;
      for (const n of hits) n.classList.add('sc-tok-match');
    });
    code.addEventListener('mouseleave', clearTok);

    let cmdBar = null;
    if (pane.command) {
      const cmdText = h('span', {class: 'sc-cmd-text', title: pane.command}, pane.command);
      const copyBtn = h('button', {
        type: 'button',
        class: 'sc-cmd-copy',
        'aria-label': 'Copy command',
        onclick: e => {
          if (e && typeof e.stopPropagation === 'function') e.stopPropagation();
          const clip = typeof navigator !== 'undefined' && navigator.clipboard;
          if (clip && typeof clip.writeText === 'function') {
            clip.writeText(pane.command).catch(() => {});
          }
          copyBtn.textContent = 'Copied';
          if (typeof setTimeout === 'function') {
            setTimeout(() => { copyBtn.textContent = 'Copy'; }, 1400);
          }
        },
      }, 'Copy');
      cmdBar = h('div', {
        class: 'sc-cmd',
        onclick: () => cmdBar.classList.toggle('expanded', !cmdBar.classList.contains('expanded')),
      }, cmdText, copyBtn);
    }

    return h('div', {class: allNew ? 'sc-pane all-new' : 'sc-pane'}, head, code, cmdBar);
  }

  return {CodePane};
});
