// Copyright 2026 The sidecar developers
// SPDX-License-Identifier: MIT

// Shared DOM, escaping, safe-link, and context utilities for UI elements.
// CSP-clean: uses CSSOM style.setProperty and addEventListener, never
// setAttribute('style', ...) or inline handlers.
//
// Elements return a DOM node. Elements that hold listeners or observers
// (Figure, Aside) return {element, destroy} and register destroy with the
// context; Block returns that shape for every block type.

(function (global, factory) {
  const api = factory();
  if (typeof module === 'object' && module.exports) module.exports = api;
  else Object.assign(global.SidecarUI = global.SidecarUI || {}, api);
})(typeof globalThis !== 'undefined' ? globalThis : this, () => {
  'use strict';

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

  function createDom(ownerDoc) {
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

    return {h, paragraphs};
  }

  // Normalizes optional render context passed to UI elements so every element
  // can be mounted either standalone or composed inside Walkthrough.
  function createContext(options) {
    if (options && options._normalized) return options;
    const opts = options || {};
    const ownerDoc = opts.document || document;
    const dom = createDom(ownerDoc);
    return {
      _normalized: true,
      document: ownerDoc,
      h: dom.h,
      paragraphs: dom.paragraphs,
      onOpenLocation: typeof opts.onOpenLocation === 'function' ? opts.onOpenLocation : null,
      onNavigate: typeof opts.onNavigate === 'function' ? opts.onNavigate : null,
      focusTarget: typeof opts.focusTarget === 'function' ? opts.focusTarget : null,
      registerTarget: typeof opts.registerTarget === 'function' ? opts.registerTarget : null,
      registerUnpinner: typeof opts.registerUnpinner === 'function' ? opts.registerUnpinner : null,
      registerCleanup: typeof opts.registerCleanup === 'function' ? opts.registerCleanup : null,
    };
  }

  return {isSafeHref, isExternalHttps, esc, inline, pathParts, createDom, createContext};
});
