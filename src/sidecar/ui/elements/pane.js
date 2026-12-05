// Copyright 2026 The sidecar developers
// SPDX-License-Identifier: MIT

// CodePane: a single source or capture code panel with diff markers, line
// gaps, syntax highlighting, and an optional open-location action.

(function (global, factory) {
  'use strict';
  const deps = typeof module === 'object' && module.exports
      ? {...require('../dom.js'), ...require('../highlight.js')}
      : global.SidecarUI;
  const api = factory(deps);
  if (typeof module === 'object' && module.exports) module.exports = api;
  else Object.assign(global.SidecarUI, api);
})(typeof globalThis !== 'undefined' ? globalThis : this, ({createContext, isExternalHttps, pathParts, highlight}) => {

  const VALID_ROW_TYPES = new Set(['ctx', 'add', 'del']);

  function CodePane(pane, context) {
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

  return {CodePane};
});
