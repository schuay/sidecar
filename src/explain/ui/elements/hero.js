// Copyright 2026 The explain developers
// SPDX-License-Identifier: MIT

// Hero and PartsGrid: walkthrough header, summary cards, and optional ChangeMap.

(function (global, factory) {
  'use strict';
  const deps = typeof module === 'object' && module.exports
      ? {...require('../dom.js'), ...require('./change-map.js')}
      : global.ExplainUI;
  const api = factory(deps);
  if (typeof module === 'object' && module.exports) module.exports = api;
  else Object.assign(global.ExplainUI, api);
})(typeof globalThis !== 'undefined' ? globalThis : this, ({createContext, ChangeMap}) => {

  // Supports both the future Gerrit-free `anchor` shape and the current
  // `change` shape so UI elements stay independent of Gerrit fields.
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
    return {component: data.component || null, about: data.about || ''};
  }

  function PartsGrid(parts, context) {
    if (!Array.isArray(parts) || !parts.length) return null;
    const ctx = createContext(context);
    const {h, onNavigate, focusTarget} = ctx;
    return h('div', {class: 'ex-parts'}, parts.map(p =>
        h('a', {
          class: 'ex-part',
          href: `#${p.to}`,
          onclick: e => {
            if (onNavigate && e && typeof e.preventDefault === 'function') e.preventDefault();
            if (focusTarget) focusTarget(p.to);
            else if (onNavigate) onNavigate(p.to);
          },
        },
        h('div', {class: 'ex-num'}, p.n),
        h('h3', {}, p.title),
        h('p', {}, p.text))));
  }

  function Hero(data, context) {
    const ctx = createContext(context);
    const {h} = ctx;
    const {component, about} = headerInfo(data);
    const kicker = (component || about)
        ? h('div', {class: 'ex-kicker'},
            component ? `${component} ` : null,
            about ? h('span', {}, component ? `· ${about}` : about) : null)
        : null;

    return h('header', {class: 'ex-hero'},
        kicker,
        h('h1', {}, data.title),
        h('p', {class: 'ex-lede ex-measure'}, data.lede),
        PartsGrid(data.parts, ctx),
        ChangeMap(data.files, ctx));
  }

  return {PartsGrid, Hero};
});
