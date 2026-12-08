// SPDX-License-Identifier: MIT

// ChangeMap: diff summary table of changed files with role dots, proportional
// add/remove bars, notes, and optional external or editor-open actions. A
// file with an outline unfolds to show it.

(function (global, factory) {
  'use strict';
  const deps = typeof module === 'object' && module.exports
      ? {...require('../dom.js'), ...require('./path.js'), ...require('./outline.js')}
      : global.SidecarUI;
  const api = factory(deps);
  if (typeof module === 'object' && module.exports) module.exports = api;
  else Object.assign(global.SidecarUI, api);
})(typeof globalThis !== 'undefined' ? globalThis : this, ({createContext, isExternalHttps, PathLabel, Outline}) => {

  const VALID_ROLES = new Set(['core', 'support', 'mechanical', 'test']);
  const FOLD_THRESHOLD = 10;
  const FOLD_VISIBLE = 8;
  // The first core file's outline starts unfolded, to show that files
  // unfold, unless it would push the page down by more lines than this.
  const OPEN_LINES = 25;

  function outlineLines(outline) {
    return (outline.segments || []).reduce((n, seg) => n + (seg.rows || []).length, 0);
  }

  // Derive per-file walkthrough coverage (which figures show each file and
  // which of its lines, and whether it is listed in a skim block) directly
  // from resolved sections.
  function collectCoverage(sections) {
    const byPath = new Map();
    const entry = p => {
      if (!byPath.has(p)) byPath.set(p, {figures: [], skimSection: null});
      return byPath.get(p);
    };
    let figNum = 0;
    function walk(blocks, sectionId) {
      for (const b of blocks || []) {
        if (!b || typeof b !== 'object') continue;
        if (b.type === 'figure') {
          figNum++;
          const seen = new Map();
          for (const pane of b.panes || []) {
            if (pane.kind !== 'source' || !pane.path) continue;
            if (!seen.has(pane.path)) {
              const fig = {id: b.id, n: figNum, title: b.title || b.id, spans: []};
              seen.set(pane.path, fig);
              entry(pane.path).figures.push(fig);
            }
            for (const seg of pane.segments || []) {
              seen.get(pane.path).spans.push([seg.start, seg.end]);
            }
          }
        } else if (b.type === 'skim') {
          for (const item of b.items || []) {
            if (item.path) entry(item.path).skimSection = sectionId || null;
          }
        } else if (b.type === 'aside') {
          walk(b.blocks, sectionId);
        }
      }
    }
    for (const s of sections || []) walk(s.blocks, s.id);
    return byPath;
  }

  function ChangeMap(files, context) {
    if (!Array.isArray(files) || !files.length) return null;
    const ctx = createContext(context);
    const {h, onOpenLocation, onNavigate, focusTarget} = ctx;
    const coverage = context && context.coverage instanceof Map ? context.coverage : null;

    const added = files.reduce((s, f) => s + (f.added || 0), 0);
    const removed = files.reduce((s, f) => s + (f.removed || 0), 0);
    const scale = Math.sqrt(Math.max(1, ...files.map(f => (f.added || 0) + (f.removed || 0))));
    const width = n => `${(Math.sqrt(n || 0) / scale * 100).toFixed(1)}%`;

    const shouldFold = files.length > FOLD_THRESHOLD;
    let shownCount = 0;
    let hiddenCount = 0;

    function jumpTo(id, e) {
      if (e && typeof e.stopPropagation === 'function') e.stopPropagation();
      if (onNavigate && e && typeof e.preventDefault === 'function') e.preventDefault();
      if (focusTarget) focusTarget(id);
      else if (onNavigate) onNavigate(id);
    }

    function coverageChips(path) {
      if (!coverage) return null;
      const info = coverage.get(path);
      if (!info) return null;
      if (info.figures.length) {
        const shown = info.figures.slice(0, 3).map(fig => h('a', {
          class: 'sc-cov-chip',
          href: `#${fig.id}`,
          title: `Jump to figure: ${fig.title}`,
          onclick: e => jumpTo(fig.id, e),
        }, `Fig ${fig.n}`));
        if (info.figures.length > 3) {
          shown.push(h('span', {class: 'sc-cov-more'}, `+${info.figures.length - 3}`));
        }
        return h('span', {class: 'sc-file-cov'}, shown);
      }
      if (info.skimSection) {
        return h('span', {class: 'sc-file-cov'},
            h('a', {
              class: 'sc-cov-chip skim',
              href: `#${info.skimSection}`,
              title: 'Covered in Safe to skim',
              onclick: e => jumpTo(info.skimSection, e),
            }, 'skim'));
      }
      return null;
    }

    const outlines = [];
    let opened = false;
    const rows = files.flatMap(f => {
      const role = VALID_ROLES.has(f.role) ? f.role : '';
      let extra = false;
      if (shouldFold) {
        if (role === 'core' || shownCount < FOLD_VISIBLE) shownCount++;
        else { extra = true; hiddenCount++; }
      }
      const extraCls = extra ? ' sc-file-extra' : '';
      const pathNode = PathLabel(f.path, ctx);
      let pathCell = pathNode;
      if (onOpenLocation) {
        const loc = {
          kind: 'file',
          path: f.path,
          line: 1,
          link: isExternalHttps(f.link) ? f.link : null,
        };
        pathCell = h('button', {
          type: 'button',
          class: 'sc-file-btn',
          onclick: () => onOpenLocation(loc),
        }, pathNode);
      } else if (isExternalHttps(f.link)) {
        pathCell = h('a', {
          class: 'sc-file-link',
          href: f.link,
          target: '_blank',
          rel: 'noopener noreferrer',
        }, pathNode);
      }

      const marks = f.outline && Array.isArray(f.outline.marks) ? f.outline.marks.length : 0;
      let fold = null;
      let outline = null;
      if (marks) {
        const info = coverage ? coverage.get(f.path) : null;
        outline = Outline(f, ctx, {figures: info ? info.figures : [], onJump: jumpTo});
        outline.element.classList.add('sc-file-outline');
        if (extra) outline.element.classList.add('sc-file-extra');
        fold = h('button', {
          type: 'button',
          class: 'sc-file-fold',
          'aria-expanded': 'false',
          'aria-label': `Outline of ${f.path}`,
          title: 'What the parts of this file do',
        }, `outline \u00b7 ${marks}`);
      }

      const cov = coverageChips(f.path);
      const noteCell = h('span', {class: 'sc-note-text'},
          f.note || '',
          cov && ' ',
          cov,
          fold && ' ',
          fold);

      const row = h('div', {class: `sc-file${extraCls}${marks ? ' has-outline' : ''}`},
          h('span', {class: role ? `sc-role ${role}` : 'sc-role'}, h('i'), role),
          pathCell,
          h('span', {class: 'sc-bar'},
              h('span', {class: 'sc-track'},
                  h('i', {class: 'a', style: {width: width(f.added)}}),
                  f.removed ? h('i', {class: 'r', style: {width: width(f.removed)}}) : null),
              h('span', {class: 'sc-nums'},
                  h('span', {class: 'p'}, `+${f.added}`), ' ',
                  h('span', {class: 'm'}, `−${f.removed}`))),
          noteCell);
      if (!outline) return [row];

      const toggle = open => {
        row.classList.toggle('open', open);
        fold.setAttribute('aria-expanded', String(open));
        if (open) outline.refresh();
      };
      outlines.push(toggle);
      if (!opened && role === 'core' && !extra && outlineLines(f.outline) <= OPEN_LINES) {
        opened = true;
        toggle(true);
      }
      // The whole row unfolds the outline, except what it links to.
      row.addEventListener('click', e => {
        const target = e && e.target && typeof e.target.closest === 'function' ? e.target : null;
        const hit = target && (target.closest('a') || target.closest('button'));
        if (hit && hit !== fold) return;
        toggle(!row.classList.contains('open'));
      });
      return [row, outline.element];
    });

    let unfoldAll = null;
    if (outlines.length > 1) {
      let all = false;
      unfoldAll = h('button', {
        type: 'button',
        class: 'sc-map-unfold',
        onclick: () => {
          all = !all;
          for (const toggle of outlines) toggle(all);
          unfoldAll.textContent = all ? 'Fold all outlines' : 'Unfold all outlines';
        },
      }, 'Unfold all outlines');
    }
    const map = h('div', {class: hiddenCount ? 'sc-map folded' : 'sc-map'},
        h('div', {class: 'sc-map-head'},
            h('b', {}, 'Change map'),
            unfoldAll,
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

  return {collectCoverage, ChangeMap};
});
