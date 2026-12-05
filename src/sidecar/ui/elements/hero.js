// Copyright 2026 The sidecar developers
// SPDX-License-Identifier: MIT

// Hero and PartsGrid: walkthrough header, summary cards, and optional ChangeMap.

(function (global, factory) {
  'use strict';
  const deps = typeof module === 'object' && module.exports
      ? {...require('../dom.js'), ...require('./change-map.js')}
      : global.SidecarUI;
  const api = factory(deps);
  if (typeof module === 'object' && module.exports) module.exports = api;
  else Object.assign(global.SidecarUI, api);
})(typeof globalThis !== 'undefined' ? globalThis : this, ({createContext, inline, collectCoverage, ChangeMap}) => {

  function headerInfo(data) {
    const a = data.anchor && typeof data.anchor === 'object' ? data.anchor : {};
    return {component: a.component || null, about: [a.label, a.owner].filter(Boolean).join(' · ')};
  }

  function PartsGrid(parts, context) {
    if (!Array.isArray(parts) || !parts.length) return null;
    const ctx = createContext(context);
    const {h, onNavigate, focusTarget} = ctx;
    return h('div', {class: 'sc-parts'}, parts.map(p =>
        h('a', {
          class: 'sc-part',
          href: `#${p.to}`,
          onclick: e => {
            if (onNavigate && e && typeof e.preventDefault === 'function') e.preventDefault();
            if (focusTarget) focusTarget(p.to);
            else if (onNavigate) onNavigate(p.to);
          },
        },
        h('div', {class: 'sc-num'}, p.n),
        h('h3', {}, p.title),
        h('p', {html: inline(p.text)}))));
  }

  function Hero(data, context) {
    const ctx = createContext(context);
    const {h} = ctx;
    const {component, about} = headerInfo(data);
    const kicker = (component || about)
        ? h('div', {class: 'sc-kicker'},
            component ? `${component} ` : null,
            about ? h('span', {}, component ? `· ${about}` : about) : null)
        : null;

    const mapCtx = Array.isArray(data.sections)
        ? {...ctx, coverage: collectCoverage(data.sections)}
        : ctx;

    return h('header', {class: 'sc-hero'},
        kicker,
        h('h1', {}, data.title),
        h('p', {class: 'sc-lede sc-measure', html: inline(data.lede)}),
        PartsGrid(data.parts, ctx),
        ChangeMap(data.files, mapCtx));
  }

  return {PartsGrid, Hero};
});
