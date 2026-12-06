// Copyright 2026 The sidecar developers
// SPDX-License-Identifier: MIT

// Live-reload driver. Polls /watch-version and remounts the walkthrough from
// /watch.json via SidecarHost.mount without losing scroll position. A page
// whose server needs more than a plain GET sets SidecarHost.request first.

(() => {
  'use strict';

  let lastVersion = null;
  let busy = false;
  const request = window.SidecarHost.request ||
      (path => fetch(path, {cache: 'no-store', credentials: 'omit'}));

  async function refresh(preserveScroll) {
    if (busy) return;
    busy = true;
    const scrollY = preserveScroll ? window.scrollY : 0;
    try {
      const res = await request('/watch.json');
      const body = await res.json();
      lastVersion = body.version || lastVersion;
      if (body.resolved) {
        window.SidecarHost.mount(body.resolved, null);
        if (preserveScroll) window.scrollTo(0, scrollY);
      } else {
        window.SidecarHost.showError(body.error || 'Document check failed.', body.problems || []);
      }
    } catch {
      window.SidecarHost.showError('Watch server disconnected.');
    } finally {
      busy = false;
    }
  }

  async function poll() {
    if (busy) return;
    try {
      const res = await request('/watch-version');
      if (!res.ok) return;
      const body = await res.json();
      if (body.version && body.version !== lastVersion) await refresh(true);
    } catch {}
  }

  refresh(false);
  setInterval(poll, 700);
})();
