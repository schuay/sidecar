// Copyright 2026 The sidecar developers
// SPDX-License-Identifier: MIT

// Web host for standalone builds and served pages. Owns document loading,
// page title, theme toggle, and the collapsible navigation rail; delegates document
// rendering to SidecarUI.Walkthrough and status legend badges to
// SidecarUI.StatusChip.

(() => {
  'use strict';

  let activeObserver = null;
  let activeController = null;

  function h(tag, attrs, ...children) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v == null || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
      else if (k === 'href') {
        if (typeof v === 'string' && /^(https:\/\/|#)/.test(v)) el.setAttribute(k, v);
      } else {
        el.setAttribute(k, v);
      }
    }
    for (const c of children.flat()) {
      if (c != null && c !== false) el.append(c);
    }
    return el;
  }

  function contextLink(data) {
    if (data.anchor && typeof data.anchor === 'object') {
      return {
        label: data.anchor.label || null,
        href: typeof data.anchor.link === 'string' && data.anchor.link.startsWith('https://')
            ? data.anchor.link : null,
      };
    }
    return {label: null, href: null};
  }

  function pageTitle(data) {
    if (data.anchor && data.anchor.label) return `${data.title} · ${data.anchor.label}`;
    return data.title || 'Walkthrough';
  }

  function renderRail(data, sections, meta) {
    const rail = document.getElementById('rail');
    if (!rail) return;
    if (activeObserver && typeof activeObserver.disconnect === 'function') {
      activeObserver.disconnect();
      activeObserver = null;
    }

    const {label, href} = contextLink(data);
    const revText = meta && meta.rev != null && meta.pushed_at
        ? `rev ${meta.rev} · ${meta.pushed_at.slice(0, 16).replace('T', ' ')}`
        : null;
    const expiresText = meta && meta.expires_at
        ? `expires ${meta.expires_at.slice(0, 16).replace('T', ' ')}`
        : null;

    const head = (label || revText || expiresText)
        ? h('div', {class: 'cl'},
            label && (href
                ? h('a', {href, target: '_blank', rel: 'noopener noreferrer'}, `${label} ↗`)
                : h('span', {}, label)),
            revText && h('span', {class: 'rev'}, revText),
            expiresText && h('span', {class: 'rev'}, expiresText))
        : null;

    const links = sections.map(s =>
        h('a', {href: `#${s.id}`, 'data-id': s.id}, h('span', {class: 'k'}, s.kicker), s.title));

    const toggle = h('button', {
      type: 'button',
      class: 'theme',
      onclick: () => {
        const next = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
        document.documentElement.dataset.theme = next;
      },
    }, 'Theme');

    const chip = status => SidecarUI.StatusChip(status, {document});
    rail.replaceChildren(
        head,
        h('nav', {}, links),
        h('div', {class: 'legend'},
            h('div', {}, chip('verified'), 'checked against a run'),
            h('div', {}, chip('unverified'), 'inferred from reading'),
            h('div', {}, chip('review'), 'needs your judgement')),
        toggle);

    if (typeof IntersectionObserver === 'function' && sections.length) {
      activeObserver = new IntersectionObserver(entries => {
        for (const entry of entries) {
          if (!entry.isIntersecting) continue;
          for (const a of links) a.classList.toggle('on', a.dataset.id === entry.target.id);
        }
      }, {rootMargin: '-10% 0px -75% 0px'});
      for (const s of sections) activeObserver.observe(s.element);
    }
  }

  // The collapsed state persists across pages; storage may be unavailable.
  function setupRailToggle() {
    const button = document.getElementById('rail-toggle');
    if (!button) return;
    const html = document.documentElement;
    const apply = collapsed => {
      if (collapsed) html.dataset.rail = 'collapsed';
      else delete html.dataset.rail;
      button.textContent = collapsed ? '\u203a' : '\u2039';
      const label = collapsed ? 'Show navigation' : 'Hide navigation';
      button.setAttribute('aria-label', label);
      button.setAttribute('title', label);
      button.setAttribute('aria-expanded', String(!collapsed));
    };
    let stored = null;
    try { stored = localStorage.getItem('sidecar.rail'); } catch {}
    apply(stored === 'collapsed');
    button.addEventListener('click', () => {
      const collapsed = html.dataset.rail !== 'collapsed';
      apply(collapsed);
      try { localStorage.setItem('sidecar.rail', collapsed ? 'collapsed' : 'open'); } catch {}
    });
  }

  function showError(message) {
    const root = document.getElementById('root');
    if (root) root.replaceChildren(h('p', {class: 'load-error'}, message));
  }

  function mount(data, meta) {
    const root = document.getElementById('root');
    if (!root) return;
    if (activeController) {
      activeController.destroy();
      activeController = null;
    }
    try {
      activeController = SidecarUI.Walkthrough(data, root);
    } catch (err) {
      showError(err && err.message ? err.message : 'Unable to render walkthrough.');
      return;
    }
    document.title = pageTitle(data);
    renderRail(data, activeController.sections, meta);
  }

  // Served mode: the page path is /<slug>, the document is at /<slug>.json.
  async function load() {
    let response;
    try {
      response = await fetch(`${location.pathname}.json${location.search}`, {credentials: 'omit'});
    } catch {
      showError('Loading failed.');
      return;
    }
    if (!response.ok) {
      showError(response.status === 404 ? 'No such walkthrough.' : `Loading failed (${response.status}).`);
      return;
    }
    let body;
    try {
      body = await response.json();
    } catch {
      showError('Invalid walkthrough response.');
      return;
    }
    mount(body.resolved, body.meta);
  }

  document.documentElement.dataset.theme =
      typeof matchMedia === 'function' && matchMedia('(prefers-color-scheme: dark)').matches
          ? 'dark' : 'light';

  setupRailToggle();

  if (typeof window !== 'undefined' && window.SIDECAR_DATA) mount(window.SIDECAR_DATA, null);
  else load();
})();
