// Copyright 2026 The explain developers
// SPDX-License-Identifier: MIT

// Walkthrough: composes the UI elements for a resolved walkthrough document.
// Manages document-level target lookup, shared Escape unpinning, scoped theme,
// and lifecycle cleanup via destroy().

(function (global, factory) {
  'use strict';
  const deps = typeof module === 'object' && module.exports
      ? {
          ...require('./dom.js'),
          ...require('./elements/hero.js'),
          ...require('./elements/blocks.js'),
        }
      : global.ExplainUI;
  const api = factory(deps);
  if (typeof module === 'object' && module.exports) module.exports = api;
  else Object.assign(global.ExplainUI, api);
})(typeof globalThis !== 'undefined' ? globalThis : this, ({createContext, Hero, Block}) => {

  const SUPPORTED_VERSIONS = Object.freeze([1]);

  // Track active controllers per mount element so re-rendering into the same
  // container cleans up prior observers and listeners automatically.
  const ACTIVE = new WeakMap();

  function Walkthrough(data, rootElement, options = {}) {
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
    const targets = new Map();
    const unpinners = [];
    const cleanups = [];
    const onNavigate = typeof options.onNavigate === 'function' ? options.onNavigate : null;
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

    const ctx = createContext({
      document: ownerDoc,
      onOpenLocation: options.onOpenLocation,
      onNavigate,
      focusTarget,
      registerTarget: (id, el) => targets.set(id, el),
      registerUnpinner: fn => unpinners.push(fn),
      registerCleanup: fn => cleanups.push(fn),
    });

    const container = ctx.h('div', {class: 'ex-doc'}, Hero(data, ctx));
    const sections = [];
    for (const s of data.sections || []) {
      const blockEls = (s.blocks || [])
          .map(b => Block(b, ctx))
          .filter(Boolean)
          .map(r => r.element);
      const el = ctx.h('section', {class: 'ex-section', id: s.id},
          ctx.h('div', {class: 'ex-kicker'}, s.kicker),
          ctx.h('h2', {}, s.title),
          blockEls);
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

  return {SUPPORTED_VERSIONS, Walkthrough, render: Walkthrough};
});
