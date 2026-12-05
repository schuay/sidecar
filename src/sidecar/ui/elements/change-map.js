// Copyright 2026 The sidecar developers
// SPDX-License-Identifier: MIT

// ChangeMap: diff summary table of changed files with role dots, proportional
// add/remove bars, notes, and optional external or editor-open actions.

(function (global, factory) {
  'use strict';
  const deps = typeof module === 'object' && module.exports
      ? {...require('../dom.js'), ...require('./path.js')}
      : global.SidecarUI;
  const api = factory(deps);
  if (typeof module === 'object' && module.exports) module.exports = api;
  else Object.assign(global.SidecarUI, api);
})(typeof globalThis !== 'undefined' ? globalThis : this, ({createContext, isExternalHttps, PathLabel}) => {

  const VALID_ROLES = new Set(['core', 'support', 'mechanical', 'test']);
  const FOLD_THRESHOLD = 10;
  const FOLD_VISIBLE = 8;

  function ChangeMap(files, context) {
    if (!Array.isArray(files) || !files.length) return null;
    const ctx = createContext(context);
    const {h, onOpenLocation} = ctx;

    const added = files.reduce((s, f) => s + (f.added || 0), 0);
    const removed = files.reduce((s, f) => s + (f.removed || 0), 0);
    const scale = Math.sqrt(Math.max(1, ...files.map(f => (f.added || 0) + (f.removed || 0))));
    const width = n => `${(Math.sqrt(n || 0) / scale * 100).toFixed(1)}%`;

    const shouldFold = files.length > FOLD_THRESHOLD;
    let shownCount = 0;
    let hiddenCount = 0;

    const rows = files.map(f => {
      const role = VALID_ROLES.has(f.role) ? f.role : '';
      let extra = false;
      if (shouldFold) {
        if (role === 'core' || shownCount < FOLD_VISIBLE) shownCount++;
        else { extra = true; hiddenCount++; }
      }
      const extraCls = extra ? ' sc-file-extra' : '';
      const children = [
        h('span', {class: role ? `sc-role ${role}` : 'sc-role'}, h('i'), role),
        PathLabel(f.path, ctx),
        h('span', {class: 'sc-bar'},
            h('span', {class: 'sc-track'},
                h('i', {class: 'a', style: {width: width(f.added)}}),
                f.removed ? h('i', {class: 'r', style: {width: width(f.removed)}}) : null),
            h('span', {class: 'sc-nums'},
                h('span', {class: 'p'}, `+${f.added}`), ' ',
                h('span', {class: 'm'}, `−${f.removed}`))),
        h('span', {class: 'sc-note-text'}, f.note || ''),
      ];
      if (onOpenLocation) {
        const loc = {
          kind: 'file',
          path: f.path,
          line: 1,
          link: isExternalHttps(f.link) ? f.link : null,
        };
        return h('button', {
          type: 'button',
          class: `sc-file sc-file-btn${extraCls}`,
          onclick: () => onOpenLocation(loc),
        }, children);
      }
      if (isExternalHttps(f.link)) {
        return h('a', {
          class: `sc-file${extraCls}`,
          href: f.link,
          target: '_blank',
          rel: 'noopener noreferrer',
        }, children);
      }
      return h('div', {class: `sc-file${extraCls}`}, children);
    });

    const map = h('div', {class: hiddenCount ? 'sc-map folded' : 'sc-map'},
        h('div', {class: 'sc-map-head'},
            h('b', {}, 'Change map'),
            h('span', {}, `${files.length} files  +${added} −${removed}`)),
        rows);

    if (hiddenCount) {
      const more = h('button', {
        type: 'button',
        class: 'sc-map-more',
        onclick: () => {
          const expanded = !map.classList.contains('folded');
          map.classList.toggle('folded', expanded);
          more.textContent = expanded
              ? `Show all ${files.length} files (${hiddenCount} hidden)`
              : 'Show fewer files';
        },
      }, `Show all ${files.length} files (${hiddenCount} hidden)`);
      map.append(more);
    }
    return map;
  }

  return {ChangeMap};
});
