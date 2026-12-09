// SPDX-License-Identifier: MIT

// Web host for standalone builds and served pages. Owns document loading,
// page title, theme toggle, and the collapsible navigation rail; delegates document
// rendering to SidecarUI.Walkthrough and status legend badges to
// SidecarUI.StatusChip.

(() => {
  'use strict';

  let activeObserver = null;
  let activeController = null;
  const {h} = SidecarUI.createDom(document);

  function contextLink(data) {
    const anchor = data.anchor && typeof data.anchor === 'object' ? data.anchor : {};
    return {
      label: anchor.label || null,
      href: SidecarUI.isExternalHttps(anchor.link) ? anchor.link : null,
    };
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
    const revs = meta && Array.isArray(meta.revisions) ? meta.revisions : [];
    const latestRev = revs.length ? revs[revs.length - 1].rev : (meta ? meta.rev : null);
    let revControl = null;
    if (revs.length > 1) {
      const options = [...revs].reverse().map(r => {
        const suffix = r.rev === latestRev ? ' (latest)' : '';
        const shortLabel = r.label && r.label !== label ? ` · ${r.label}` : '';
        const opt = h('option', {value: String(r.rev)}, `rev ${r.rev}${shortLabel}${suffix}`);
        if (meta && r.rev === meta.rev) opt.selected = true;
        return opt;
      });
      revControl = h('select', {
        class: 'rev-select',
        'aria-label': 'Walkthrough revision',
        onchange: e => {
          const chosen = Number(e.target.value);
          if (!chosen || typeof history === 'undefined' || typeof location === 'undefined') return;
          const query = chosen === latestRev ? '' : `?rev=${chosen}`;
          try { history.pushState(null, '', `${location.pathname}${query}${location.hash}`); } catch {}
          load();
        },
      }, options);
    }
    const revText = meta && meta.rev != null && meta.pushed_at
        ? `rev ${meta.rev} · ${meta.pushed_at.slice(0, 16).replace('T', ' ')}`
        : null;
    const expiresText = meta && meta.expires_at
        ? `expires ${meta.expires_at.slice(0, 16).replace('T', ' ')}`
        : null;

    const head = (label || revControl || revText || expiresText)
        ? h('div', {class: 'cl'},
            label && (href
                ? h('a', {href, target: '_blank', rel: 'noopener noreferrer'}, `${label} ↗`)
                : h('span', {}, label)),
            revControl,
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
        try { localStorage.setItem('sidecar.theme', next); } catch {}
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

  function showError(message, problems) {
    const root = document.getElementById('root');
    if (!root) return;
    if (Array.isArray(problems) && problems.length) {
      root.replaceChildren(h('div', {class: 'watch-errors'},
          h('h2', {}, message),
          h('ul', {}, problems.map(p => h('li', {class: p.severity || 'error'},
              h('code', {}, p.path || '(document)'), ' ', p.message,
              p.hint && h('span', {class: 'hint'}, ` (${p.hint})`))))));
    } else {
      root.replaceChildren(h('p', {class: 'load-error'}, message));
    }
  }

  function targetUrl(id) {
    if (typeof location === 'undefined' || !location.href) return `#${id}`;
    return `${location.href.split('#')[0]}#${id}`;
  }

  function noteUrl(figId, index) {
    return targetUrl(`${figId}.${index + 1}`);
  }

  function syncTargetHash(id) {
    if (!id || typeof history === 'undefined' || typeof history.replaceState !== 'function') return;
    try { history.replaceState(null, '', `#${id}`); } catch {}
  }

  function syncNoteHash(figId, index) {
    if (typeof history === 'undefined' || typeof history.replaceState !== 'function' ||
        typeof location === 'undefined') {
      return;
    }
    try {
      if (index != null) {
        history.replaceState(null, '', `#${figId}.${index + 1}`);
      } else if (location.hash && location.hash.startsWith(`#${figId}.`)) {
        history.replaceState(null, '', `${location.pathname}${location.search}`);
      }
    } catch {}
  }

  function applyHashTarget() {
    if (!activeController || typeof location === 'undefined' || !location.hash) return;
    const noteMatch = /^#([a-z][a-z0-9-]*)\.([1-9][0-9]*)$/.exec(location.hash);
    if (noteMatch) {
      const [, figId, num] = noteMatch;
      activeController.focusTarget(figId, Number(num) - 1);
      const el = document.getElementById(figId);
      if (el && typeof el.scrollIntoView === 'function') el.scrollIntoView({block: 'start'});
      return;
    }
    const idMatch = /^#([a-z][a-z0-9-]*)$/.exec(location.hash);
    if (idMatch) {
      const targetId = idMatch[1];
      activeController.focusTarget(targetId);
      const el = document.getElementById(targetId);
      if (el && typeof el.scrollIntoView === 'function') el.scrollIntoView({block: 'start'});
    }
  }

  function mount(data, meta) {
    const root = document.getElementById('root');
    if (!root) return;
    if (activeController) {
      activeController.destroy();
      activeController = null;
    }
    try {
      activeController = SidecarUI.Walkthrough(data, root, {
        onNavigate: syncTargetHash,
        onPinNote: syncNoteHash,
        getTargetUrl: targetUrl,
        getNoteUrl: noteUrl,
      });
    } catch (err) {
      showError(err && err.message ? err.message : 'Unable to render walkthrough.');
      return;
    }
    document.title = pageTitle(data);
    renderRail(data, activeController.sections, meta);
    applyHashTarget();
  }

  // Served mode: the page path is /<slug>, the document is at /<slug>.json.
  async function load() {
    let response;
    try {
      // Same-origin credentials allow deployments behind an authenticating
      // reverse proxy (which sets a session cookie on the host).
      response = await fetch(`${location.pathname}.json${location.search}`, {credentials: 'same-origin'});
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

  let savedTheme = null;
  try { savedTheme = localStorage.getItem('sidecar.theme'); } catch {}
  document.documentElement.dataset.theme =
      (savedTheme === 'dark' || savedTheme === 'light')
          ? savedTheme
          : (typeof matchMedia === 'function' && matchMedia('(prefers-color-scheme: dark)').matches
              ? 'dark' : 'light');

  setupRailToggle();

  if (typeof window !== 'undefined') {
    window.SidecarHost = {mount, showError};
    if (typeof window.addEventListener === 'function') {
      window.addEventListener('popstate', () => {
        if (!window.SIDECAR_DATA && document.documentElement.dataset.mode !== 'watch') load();
      });
    }
  }

  if (typeof window !== 'undefined' && window.SIDECAR_DATA) mount(window.SIDECAR_DATA, null);
  else if (document.documentElement.dataset.mode !== 'watch') load();
})();
