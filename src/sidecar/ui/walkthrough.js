// Copyright 2026 The sidecar developers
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
      : global.SidecarUI;
  const api = factory(deps);
  if (typeof module === 'object' && module.exports) module.exports = api;
  else Object.assign(global.SidecarUI, api);
})(typeof globalThis !== 'undefined' ? globalThis : this, ({createContext, Hero, Block}) => {

  const SUPPORTED_VERSIONS = Object.freeze([1]);

  // Track active controllers per mount element so re-rendering into the same
  // container cleans up prior observers and listeners automatically.
  const ACTIVE = new WeakMap();
  const DOC_INSTANCES = new WeakMap();

  function isEditable(target) {
    if (!target || typeof target !== 'object') return false;
    const tag = String(target.tagName || target.tag || '').toUpperCase();
    return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || Boolean(target.isContentEditable);
  }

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
    const figures = [];
    const unpinners = [];
    const cleanups = [];
    const onNavigate = typeof options.onNavigate === 'function' ? options.onNavigate : null;
    const onPinNote = typeof options.onPinNote === 'function' ? options.onPinNote : null;
    const getNoteUrl = typeof options.getNoteUrl === 'function' ? options.getNoteUrl : null;
    const getTargetUrl = typeof options.getTargetUrl === 'function' ? options.getTargetUrl : null;
    let destroyed = false;

    function unpinOthers(exceptId) {
      for (const f of figures) {
        if (f.id !== exceptId && f.getPinned() != null) f.unpin(true);
      }
    }

    function handlePinNote(figId, noteIndex) {
      if (noteIndex != null) unpinOthers(figId);
      if (onPinNote) onPinNote(figId, noteIndex);
    }

    function openEnclosingAside(el) {
      const details = el && typeof el.closest === 'function' ? el.closest('details.sc-aside') : null;
      if (details) details.open = true;
    }

    function focusTarget(id, noteIndex) {
      const el = targets.get(id);
      if (!el) return false;
      openEnclosingAside(el);
      el.classList.remove('flash');
      if (typeof requestAnimationFrame === 'function') {
        requestAnimationFrame(() => el.classList.add('flash'));
      } else {
        el.classList.add('flash');
      }
      if (Number.isInteger(noteIndex)) {
        const fig = figures.find(f => f.id === id);
        if (fig && noteIndex >= 0 && noteIndex < fig.noteCount) {
          unpinOthers(id);
          fig.selectNote(noteIndex);
        }
      } else if (onNavigate) {
        onNavigate(id);
      }
      return true;
    }

    const ctx = createContext({
      document: ownerDoc,
      onOpenLocation: options.onOpenLocation,
      onNavigate,
      onPinNote: handlePinNote,
      getNoteUrl,
      getTargetUrl,
      focusTarget,
      registerTarget: (id, el) => targets.set(id, el),
      registerFigure: fig => figures.push(fig),
      registerUnpinner: fn => unpinners.push(fn),
      registerCleanup: fn => cleanups.push(fn),
    });

    const container = ctx.h('div', {class: 'sc-doc'}, Hero(data, ctx));
    const sections = [];
    for (const s of data.sections || []) {
      const blockEls = (s.blocks || [])
          .map(b => Block(b, ctx))
          .filter(Boolean)
          .map(r => r.element);
      const secLink = s.id ? ctx.copyAnchorButton({
        className: 'sc-head-link',
        title: `Copy link to #${s.id}`,
        ariaLabel: `Copy link to section ${s.title || s.id}`,
        getUrl: () => (getTargetUrl ? getTargetUrl(s.id) : `#${s.id}`),
        onCopy: () => { if (onNavigate) onNavigate(s.id); },
      }) : null;
      const el = ctx.h('section', {class: 'sc-section', id: s.id},
          ctx.h('div', {class: 'sc-kicker'}, s.kicker),
          ctx.h('h2', {}, s.title, secLink),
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

    function stepNote(delta, startIfUnpinned) {
      const steppable = figures.filter(f => f.noteCount > 0);
      if (!steppable.length) return false;
      const figIdx = steppable.findIndex(f => f.getPinned() != null);
      if (figIdx === -1) {
        if (!startIfUnpinned) return false;
        const first = steppable[0];
        openEnclosingAside(first.element);
        first.selectNote(0);
        if (typeof first.element.scrollIntoView === 'function') {
          first.element.scrollIntoView({block: 'nearest', behavior: 'smooth'});
        }
        return true;
      }
      const cur = steppable[figIdx];
      const nextNote = cur.getPinned() + delta;
      if (nextNote >= 0 && nextNote < cur.noteCount) {
        cur.selectNote(nextNote);
        return true;
      }
      const nextFigIdx = figIdx + delta;
      if (nextFigIdx < 0 || nextFigIdx >= steppable.length) return false;
      cur.unpin(true);
      const target = steppable[nextFigIdx];
      openEnclosingAside(target.element);
      target.selectNote(delta > 0 ? 0 : target.noteCount - 1);
      if (typeof target.element.scrollIntoView === 'function') {
        target.element.scrollIntoView({block: 'nearest', behavior: 'smooth'});
      }
      return true;
    }

    const onKeyDown = e => {
      if (!e || e.metaKey || e.ctrlKey || e.altKey || isEditable(e.target)) return;
      if (e.key === 'Escape') {
        for (const unpin of unpinners) unpin();
        return;
      }
      const solo = (DOC_INSTANCES.get(ownerDoc) || 1) === 1;
      if (e.key === 'j' || e.key === 'ArrowRight') {
        if (stepNote(1, e.key === 'j' && solo) && e.key === 'ArrowRight' &&
            typeof e.preventDefault === 'function') {
          e.preventDefault();
        }
      } else if (e.key === 'k' || e.key === 'ArrowLeft') {
        if (stepNote(-1, false) && e.key === 'ArrowLeft' &&
            typeof e.preventDefault === 'function') {
          e.preventDefault();
        }
      }
    };
    DOC_INSTANCES.set(ownerDoc, (DOC_INSTANCES.get(ownerDoc) || 0) + 1);
    cleanups.push(() => {
      const n = (DOC_INSTANCES.get(ownerDoc) || 1) - 1;
      if (n <= 0) DOC_INSTANCES.delete(ownerDoc);
      else DOC_INSTANCES.set(ownerDoc, n);
    });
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
        figures.length = 0;
        targets.clear();
        if (ACTIVE.get(rootElement) === controller) ACTIVE.delete(rootElement);
        rootElement.replaceChildren();
      },
    };
    ACTIVE.set(rootElement, controller);
    return controller;
  }

  return {SUPPORTED_VERSIONS, Walkthrough};
});
