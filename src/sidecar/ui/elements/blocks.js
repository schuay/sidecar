// Copyright 2026 The sidecar developers
// SPDX-License-Identifier: MIT

// Content block elements: Prose, RiskList, SkimList, Aside, and the Block
// dispatcher.

(function (global, factory) {
  'use strict';
  const deps = typeof module === 'object' && module.exports
      ? {
          ...require('../dom.js'),
          ...require('./chip.js'),
          ...require('./path.js'),
          ...require('./figure.js'),
        }
      : global.SidecarUI;
  const api = factory(deps);
  if (typeof module === 'object' && module.exports) module.exports = api;
  else Object.assign(global.SidecarUI, api);
})(typeof globalThis !== 'undefined' ? globalThis : this, ({createContext, inline, StatusChip, EvidenceLink, PathLabel, Figure}) => {

  const VALID_LEVELS = new Set(['high', 'medium', 'low']);
  const VALID_TONES = new Set(['good', 'bad', 'neutral']);
  const VALID_TABLE_TONES = new Set(['default', 'good', 'bad', 'warn', 'muted']);
  const NOOP = () => {};

  function Prose(block, context) {
    const {h, paragraphs} = createContext(context);
    return h('div', {class: 'sc-block sc-prose sc-measure'}, paragraphs(block.md));
  }

  function MetricsStrip(block, context) {
    const ctx = createContext(context);
    const {h, onNavigate, focusTarget} = ctx;
    return h('div', {class: 'sc-block sc-metrics'}, (block.items || []).map(item => {
      const tone = VALID_TONES.has(item.tone) ? item.tone : 'neutral';
      return h('a', {
        class: `sc-metric tone-${tone}`,
        href: `#${item.see}`,
        onclick: e => {
          if (onNavigate && e && typeof e.preventDefault === 'function') e.preventDefault();
          if (focusTarget) focusTarget(item.see);
          else if (onNavigate) onNavigate(item.see);
        },
      },
      h('div', {class: 'sc-metric-label'}, item.label),
      h('div', {class: 'sc-metric-val'}, item.value),
      item.detail && h('div', {class: 'sc-metric-detail', html: inline(item.detail)}),
      h('span', {class: 'sc-metric-see'}, 'evidence \u2192'));
    }));
  }

  function RiskList(block, context) {
    const ctx = createContext(context);
    const {h} = ctx;
    return h('div', {class: 'sc-block sc-risks'}, (block.items || []).map(item => {
      const level = VALID_LEVELS.has(item.level) ? item.level : 'low';
      return h('div', {class: `sc-risk ${level}`},
          h('div', {class: 'sc-top'},
              h('span', {class: 'sc-lv'}, level),
              StatusChip(item.status, ctx)),
          h('h4', {}, item.title),
          h('p', {html: inline(item.md)}),
          EvidenceLink(item.see, 'Show the code →', ctx));
    }));
  }

  function TableBlock(block, context) {
    const ctx = createContext(context);
    const {h} = ctx;
    const cols = Array.isArray(block.columns) ? block.columns : [];
    const rows = Array.isArray(block.rows) ? block.rows : [];
    const hasRowSee = rows.some(r => r && r.see);
    const head = (block.title || block.caption || block.see)
        ? h('div', {class: 'sc-table-head'},
            h('div', {class: 'sc-table-titles'},
                block.title && h('h4', {class: 'sc-table-title'}, block.title),
                block.caption && h('p', {class: 'sc-table-cap'}, block.caption)),
            EvidenceLink(block.see, 'Show the code \u2192', ctx))
        : null;
    const thead = h('thead', {},
        h('tr', {},
            cols.map(col => h('th', {scope: 'col'}, col)),
            hasRowSee && h('th', {scope: 'col', class: 'sc-table-ref-col'}, 'Ref')));
    const tbody = h('tbody', {}, rows.map(row => {
      const tone = VALID_TABLE_TONES.has(row.tone) ? row.tone : 'default';
      const cls = tone === 'default' ? 'sc-table-row' : `sc-table-row tone-${tone}`;
      return h('tr', {class: cls},
          (row.cells || []).map(cell => h('td', {html: inline(cell)})),
          hasRowSee && h('td', {class: 'sc-table-ref'},
              EvidenceLink(row.see, 'code \u2192', ctx)));
    }));
    const scroll = h('div', {class: 'sc-table-scroll'},
        h('table', {class: 'sc-table'}, thead, tbody));
    return h('div', {class: 'sc-block sc-table-wrap'}, head, scroll);
  }

  function SkimList(block, context) {
    const ctx = createContext(context);
    const {h} = ctx;
    return h('div', {class: 'sc-block sc-skim'}, (block.items || []).map(item =>
        h('div', {class: 'sc-item'}, PathLabel(item.path, ctx), h('p', {html: inline(item.md)}))));
  }

  function Aside(block, context) {
    const ctx = createContext(context);
    const localCleanups = [];
    const childCtx = {
      ...ctx,
      registerCleanup: fn => localCleanups.push(fn),
    };
    const rendered = (block.blocks || [])
        .map(b => Block(b, childCtx))
        .filter(Boolean)
        .map(r => r.element);
    const element = ctx.h('details', {class: 'sc-aside'},
        ctx.h('summary', {}, block.title),
        ctx.h('div', {class: 'sc-inner'}, rendered));

    let destroyed = false;
    function destroy() {
      if (destroyed) return;
      destroyed = true;
      for (const fn of localCleanups) fn();
      localCleanups.length = 0;
    }
    if (ctx.registerCleanup) ctx.registerCleanup(destroy);
    return {element, destroy};
  }

  function Block(block, context) {
    if (!block || typeof block !== 'object') return null;
    const ctx = createContext(context);
    switch (block.type) {
      case 'prose':
        return {element: Prose(block, ctx), destroy: NOOP};
      case 'figure':
        return Figure(block, ctx);
      case 'metrics':
        return {element: MetricsStrip(block, ctx), destroy: NOOP};
      case 'aside':
        return Aside(block, ctx);
      case 'risks':
        return {element: RiskList(block, ctx), destroy: NOOP};
      case 'table':
        return {element: TableBlock(block, ctx), destroy: NOOP};
      case 'skim':
        return {element: SkimList(block, ctx), destroy: NOOP};
      default:
        // Forward-compatible with additive block types from newer producers.
        return null;
    }
  }

  return {Prose, MetricsStrip, RiskList, TableBlock, SkimList, Aside, Block};
});
