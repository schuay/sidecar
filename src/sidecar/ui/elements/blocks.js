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
})(typeof globalThis !== 'undefined' ? globalThis : this, ({createContext, inline, StatusChip, PathLabel, Figure}) => {

  const VALID_LEVELS = new Set(['high', 'medium', 'low']);
  const NOOP = () => {};

  function Prose(block, context) {
    const {h, paragraphs} = createContext(context);
    return h('div', {class: 'ex-block ex-prose ex-measure'}, paragraphs(block.md));
  }

  function RiskList(block, context) {
    const ctx = createContext(context);
    const {h, onNavigate, focusTarget} = ctx;
    return h('div', {class: 'ex-block ex-risks'}, (block.items || []).map(item => {
      const level = VALID_LEVELS.has(item.level) ? item.level : 'low';
      return h('div', {class: `ex-risk ${level}`},
          h('div', {class: 'ex-top'},
              h('span', {class: 'ex-lv'}, level),
              StatusChip(item.status, ctx)),
          h('h4', {}, item.title),
          h('p', {html: inline(item.md)}),
          item.see && h('a', {
            class: 'ex-see',
            href: `#${item.see}`,
            onclick: e => {
              if (onNavigate && e && typeof e.preventDefault === 'function') e.preventDefault();
              if (focusTarget) focusTarget(item.see);
              else if (onNavigate) onNavigate(item.see);
            },
          }, 'Show the code →'));
    }));
  }

  function SkimList(block, context) {
    const ctx = createContext(context);
    const {h} = ctx;
    return h('div', {class: 'ex-block ex-skim'}, (block.items || []).map(item =>
        h('div', {class: 'ex-item'}, PathLabel(item.path, ctx), h('p', {html: inline(item.md)}))));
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
    const element = ctx.h('details', {class: 'ex-aside'},
        ctx.h('summary', {}, block.title),
        ctx.h('div', {class: 'ex-inner'}, rendered));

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
      case 'aside':
        return Aside(block, ctx);
      case 'risks':
        return {element: RiskList(block, ctx), destroy: NOOP};
      case 'skim':
        return {element: SkimList(block, ctx), destroy: NOOP};
      default:
        // Forward-compatible with additive block types from newer producers.
        return null;
    }
  }

  return {Prose, RiskList, SkimList, Aside, Block};
});
