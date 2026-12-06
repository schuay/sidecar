// Copyright 2026 The sidecar developers
// SPDX-License-Identifier: MIT

// Antigravity plugin page. Names the document from ?doc= in requests made by
// watch.js, sent through the host's bridge so they carry its token, and
// follows the host theme.

(() => {
  'use strict';

  // Where the host cannot put the link's parameters in the address, it sets
  // them in this global; preload.js reads its own the same way.
  const search = window.__ANTIGRAVITY_SIDECAR_SEARCH__ || location.search;
  const doc = new URLSearchParams(search).get('doc') || '';
  window.SidecarHost.request = path =>
      window.sidecar.fetch(path, {method: 'POST', body: JSON.stringify({doc}), cache: 'no-store'});

  // The host sends colors in any CSS syntax; a canvas turns one into bytes.
  function isDark(color) {
    const ctx = document.createElement('canvas').getContext('2d');
    ctx.fillStyle = color;
    ctx.fillRect(0, 0, 1, 1);
    const [r, g, b] = ctx.getImageData(0, 0, 1, 1).data;
    return 0.2126 * r + 0.7152 * g + 0.0722 * b < 128;
  }

  // preload.js has already put the host's variables on the root element.
  // data-host turns on their mapping to --sc-* in antigravity.css.
  window.addEventListener('message', event => {
    if (!event.data || event.data.type !== 'theme-change') return;
    const vars = event.data.payload && event.data.payload.cssVariables;
    if (!vars || !vars['--background']) return;
    const root = document.documentElement;
    root.dataset.theme = isDark(vars['--background']) ? 'dark' : 'light';
    root.dataset.host = 'antigravity';
  });
})();
