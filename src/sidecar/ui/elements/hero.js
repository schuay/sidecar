// SPDX-License-Identifier: MIT

// Hero: walkthrough header and optional ChangeMap.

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
        ChangeMap(data.files, mapCtx));
  }

  return {Hero};
});
