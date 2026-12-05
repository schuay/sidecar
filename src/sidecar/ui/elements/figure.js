// Copyright 2026 The sidecar developers
// SPDX-License-Identifier: MIT

// Figure: CodePanes with anchored notes, hover/pin highlighting, and SVG
// connectors. Panes sit side by side, or with layout 'stack' one under
// another, each with its notes beside it. Stateful: returns {element, unpin,
// destroy}.

(function (global, factory) {
  'use strict';
  const deps = typeof module === 'object' && module.exports
      ? {
          ...require('../dom.js'),
          ...require('./chip.js'),
          ...require('./pane.js'),
          ...require('./diagram.js'),
        }
      : global.SidecarUI;
  const api = factory(deps);
  if (typeof module === 'object' && module.exports) module.exports = api;
  else Object.assign(global.SidecarUI, api);
})(typeof globalThis !== 'undefined' ? globalThis : this, ({createContext, inline, StatusChip, EvidenceLink, CodePane, DiagramPane}) => {

  const NOTE_COLORS = 6;

  // Draws connectors between the anchors of the active note. Adjacent panes get
  // a direct curve; panes further apart are routed underneath the ones between.
  function drawLinks(ownerDoc, svg, panes, paneEls, groups, color) {
    svg.replaceChildren();
    if (groups.length < 2) return;
    const origin = panes.getBoundingClientRect();
    const boxes = groups.filter(g => g.rows.length).map(g => {
      const viewEl = paneEls[g.pane].querySelector('.sc-code') ||
          paneEls[g.pane].querySelector('.sc-diagram-body') || paneEls[g.pane];
      const view = viewEl.getBoundingClientRect();
      const pane = paneEls[g.pane].getBoundingClientRect();
      const top = g.rows[0].getBoundingClientRect().top;
      const bottom = g.rows[g.rows.length - 1].getBoundingClientRect().bottom;
      const clamp = y => Math.min(Math.max(y, view.top + 4), view.bottom - 4);
      return {
        pane: g.pane,
        left: pane.left - origin.left,
        right: pane.right - origin.left,
        y: clamp((top + bottom) / 2) - origin.top,
        bottom: pane.bottom - origin.top,
      };
    }).sort((a, b) => a.pane - b.pane || a.y - b.y);

    const add = d => {
      for (const cls of ['halo', '']) {
        const path = ownerDoc.createElementNS('http://www.w3.org/2000/svg', 'path');
        path.setAttribute('d', d);
        if (cls) path.setAttribute('class', cls);
        else path.style.setProperty('stroke', color);
        svg.append(path);
      }
    };
    const dot = (x, y) => {
      const c = ownerDoc.createElementNS('http://www.w3.org/2000/svg', 'circle');
      c.setAttribute('cx', x);
      c.setAttribute('cy', y);
      c.setAttribute('r', 3.5);
      c.style.setProperty('fill', color);
      svg.append(c);
    };

    for (let i = 0; i + 1 < boxes.length; i++) {
      const a = boxes[i], b = boxes[i + 1];
      if (a.pane === b.pane) continue;
      if (b.left >= a.right) {
        const gap = b.left - a.right;
        if (b.pane - a.pane === 1) {
          const mid = a.right + gap / 2;
          add(`M${a.right},${a.y} C${mid},${a.y} ${mid},${b.y} ${b.left},${b.y}`);
        } else {
          const g = 15, r = 9;
          const x1 = a.right + g, x2 = b.left - g;
          const low = Math.max(a.bottom, b.bottom) + 9;
          add(`M${a.right},${a.y} H${x1 - r} Q${x1},${a.y} ${x1},${a.y + r} V${low - r} ` +
              `Q${x1},${low} ${x1 + r},${low} H${x2 - r} Q${x2},${low} ${x2},${low - r} ` +
              `V${b.y + r} Q${x2},${b.y} ${x2 + r},${b.y} H${b.left}`);
        }
        dot(a.right, a.y);
        dot(b.left, b.y);
      } else {
        // Stacked vertically (layout 'stack' or responsive single-column):
        // route a bracket cleanly along the left gutter.
        const x = Math.min(a.left, b.left) - 14;
        const dy = b.y - a.y;
        const dir = dy >= 0 ? 1 : -1;
        const r = Math.min(8, Math.abs(dy) / 2);
        add(`M${a.left},${a.y} H${x + r} Q${x},${a.y} ${x},${a.y + r * dir} ` +
            `V${b.y - r * dir} Q${x},${b.y} ${x + r},${b.y} H${b.left}`);
        dot(a.left, a.y);
        dot(b.left, b.y);
      }
    }
  }

  function Figure(fig, context) {
    const ctx = createContext(context);
    const {h, document: ownerDoc} = ctx;
    const svg = ownerDoc.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', 'sc-links');

    const stacked = fig.layout === 'stack';
    const paneList = Array.isArray(fig.panes) ? fig.panes : [];
    const state = {hover: null, pinned: null};
    let onLayoutRefresh = () => {};
    const paneCtx = {...ctx, onLayoutChange: () => onLayoutRefresh()};
    const paneEls = paneList.map((p, paneIdx) => (
        p.kind === 'diagram'
            ? DiagramPane(p, {
                ...paneCtx,
                onSelectFrame: frameIdx => {
                  const pinned = state.pinned;
                  if (pinned != null &&
                      rowsOf[pinned].some(g => g.pane === paneIdx && g.frame != null && g.frame !== frameIdx)) {
                    unpin();
                  }
                },
              })
            : CodePane(p, paneCtx)));
    // In a stack, each pane is a step with room for its notes beside it.
    const steps = stacked ? paneEls.map(el => h('div', {class: 'sc-step'}, el)) : [];
    const panes = stacked
        ? h('div', {class: 'sc-panes stack'}, steps, svg)
        : h('div', {class: 'sc-panes', 'data-n': paneList.length}, paneEls, svg);
    const noteEls = [];
    const notes = Array.isArray(fig.notes) ? fig.notes : [];

    // Quiet stepper HUD shown in the figure header only while a note is pinned.
    let stepLabel = null;
    let stepHud = null;
    if (notes.length) {
      stepLabel = h('span', {class: 'sc-step-pos'}, '');
      stepHud = h('span', {class: 'sc-step-hud'},
          h('button', {
            type: 'button',
            class: 'sc-step-btn',
            'aria-label': 'Previous note',
            onclick: () => stepNote(-1),
          }, '\u2039'),
          stepLabel,
          h('button', {
            type: 'button',
            class: 'sc-step-btn',
            'aria-label': 'Next note',
            onclick: () => stepNote(1),
          }, '\u203a'),
          h('span', {class: 'sc-step-hint'}, 'j/k'));
    }

    const figLink = (fig.id && fig.title) ? ctx.copyAnchorButton({
      className: 'sc-head-link',
      title: `Copy link to #${fig.id}`,
      ariaLabel: `Copy link to figure ${fig.title}`,
      getUrl: () => (ctx.getTargetUrl ? ctx.getTargetUrl(fig.id) : `#${fig.id}`),
      onCopy: () => { if (ctx.onNavigate) ctx.onNavigate(fig.id); },
    }) : null;
    const head = (fig.title || fig.caption || stepHud)
        ? h('div', {class: 'sc-fig-head'},
            fig.title && h('h4', {}, fig.title, figLink),
            fig.caption && h('span', {class: 'sc-cap'}, fig.caption),
            stepHud)
        : null;
    const figure = h('div', {class: 'sc-figure', id: fig.id}, head, panes);
    if (fig.id && ctx.registerTarget) ctx.registerTarget(fig.id, figure);

    const rowsOf = notes.map(() => []);
    const rowNotes = new WeakMap();

    const SVG_NS = 'http://www.w3.org/2000/svg';

    function attachNoteToTarget(target, i, color) {
      let list = rowNotes.get(target);
      if (!list) {
        list = [];
        rowNotes.set(target, list);
        target.classList.add('anch');
        target.style.setProperty('--sc-c', color);
        target.dataset.note = i;
      }
      if (!list.includes(i)) {
        list.push(i);
        target.dataset.notes = list.join(',');
      }
    }

    notes.forEach((note, i) => {
      const color = `var(--sc-n${i % NOTE_COLORS + 1})`;
      for (const anchor of note.anchors || []) {
        const paneEl = paneEls[anchor.pane];
        if (!paneEl) continue;
        if (anchor.node) {
          let searchRoot = paneEl;
          let frameIdx = null;
          if (Number.isInteger(anchor.frame)) {
            frameIdx = anchor.frame;
            searchRoot = [...paneEl.querySelectorAll('.sc-dframe[data-frame]')]
                .find(el => Number(el.dataset.frame) === frameIdx) || paneEl;
          }
          const dnode = [...searchRoot.querySelectorAll('.sc-dnode[data-node]')]
              .find(el => el.dataset.node === anchor.node);
          const group = dnode ? [dnode] : [];
          if (dnode) {
            attachNoteToTarget(dnode, i, color);
            const existing = [...dnode.querySelectorAll('.sc-dbadge')];
            if (!existing.some(b => Number(b.dataset.note) === i)) {
              const rx = Number(dnode.dataset.right || 0) - 6 - existing.length * 19;
              const ry = Number(dnode.dataset.top || 0) + 2;
              const bg = ownerDoc.createElementNS(SVG_NS, 'g');
              bg.setAttribute('class', 'sc-dbadge');
              bg.setAttribute('data-note', String(i));
              bg.style.setProperty('--sc-c', color);
              const circle = ownerDoc.createElementNS(SVG_NS, 'circle');
              circle.setAttribute('cx', rx.toFixed(1));
              circle.setAttribute('cy', ry.toFixed(1));
              circle.setAttribute('r', '8.5');
              const label = ownerDoc.createElementNS(SVG_NS, 'text');
              label.setAttribute('x', rx.toFixed(1));
              label.setAttribute('y', (ry + 3.2).toFixed(1));
              label.setAttribute('text-anchor', 'middle');
              label.textContent = String(i + 1);
              bg.append(circle, label);
              dnode.append(bg);
            }
          }
          rowsOf[i].push({pane: anchor.pane, frame: frameIdx, rows: group});
          continue;
        }
        const code = paneEl.querySelector('.sc-code-inner');
        if (!code) continue;
        const group = [];
        // Walk the rows the pane has, not the numbers the anchor spans.
        for (const row of code.querySelectorAll('.sc-row[data-n]')) {
          const n = Number(row.dataset.n);
          if (!(n >= anchor.start && n <= anchor.end)) continue;
          group.push(row);
          attachNoteToTarget(row, i, color);
        }
        if (group.length) {
          const mk = group[0].querySelector('.sc-mk');
          const already = [...mk.querySelectorAll('.sc-badge')].some(b => Number(b.dataset.note) === i);
          if (!already) {
            const badge = h('span', {class: 'sc-badge', 'data-note': i}, i + 1);
            badge.style.setProperty('--sc-c', color);
            mk.append(badge);
            if (mk.querySelectorAll('.sc-badge').length > 1) mk.classList.add('multi');
          }
        }
        rowsOf[i].push({pane: anchor.pane, rows: group});
      }
      const linkBtn = fig.id ? ctx.copyAnchorButton({
        className: 'sc-note-link',
        title: `Copy link to #${fig.id}.${i + 1}`,
        ariaLabel: `Copy link to note ${i + 1}`,
        getUrl: () => (ctx.getNoteUrl ? ctx.getNoteUrl(fig.id, i) : `#${fig.id}.${i + 1}`),
        onCopy: () => selectNote(i),
      }) : null;
      const el = h('div', {class: 'sc-note', 'data-i': i},
          h('span', {class: 'sc-badge'}, i + 1),
          h('p', {html: inline(note.text)}, ' ', StatusChip(note.status, ctx),
              note.see && ' ', EvidenceLink(note.see, 'evidence →', ctx)),
          linkBtn);
      el.style.setProperty('--sc-c', color);
      noteEls.push(el);
    });
    if (stacked) {
      // A note goes beside the first pane it anchors; one without anchors
      // goes after the last pane.
      const beside = steps.map(() => []);
      const after = [];
      notes.forEach((note, i) => {
        const shown = rowsOf[i].filter(g => g.rows.length).map(g => g.pane);
        (shown.length ? beside[Math.min(...shown)] : after).push(noteEls[i]);
      });
      steps.forEach((step, j) => step.append(h('div', {class: 'sc-notes'}, beside[j])));
      if (after.length) figure.append(h('div', {class: 'sc-notes'}, after));
    } else if (noteEls.length) {
      figure.append(h('div', {class: 'sc-notes'}, noteEls));
    }

    function current() {
      return state.hover ?? state.pinned;
    }

    function update() {
      const active = current();
      figure.classList.toggle('active', active != null);
      figure.classList.toggle('has-pin', state.pinned != null);
      if (stepLabel) {
        stepLabel.textContent = state.pinned != null ? `${state.pinned + 1} / ${notes.length}` : '';
      }
      for (const r of [...figure.querySelectorAll('.sc-row.on'), ...figure.querySelectorAll('.sc-dnode.on')]) {
        r.classList.remove('on');
        r.style.setProperty('--sc-c', `var(--sc-n${Number(r.dataset.note) % NOTE_COLORS + 1})`);
      }
      noteEls.forEach((el, i) => {
        el.classList.toggle('on', i === active);
        el.classList.toggle('pinned', i === state.pinned);
      });
      const framedShown = new Set();
      if (active != null) {
        for (const group of rowsOf[active]) {
          if (group.frame != null && paneEls[group.pane] && typeof paneEls[group.pane]._setFrame === 'function') {
            paneEls[group.pane]._setFrame(group.frame);
            framedShown.add(group.pane);
          }
          for (const row of group.rows) {
            row.classList.add('on');
            row.style.setProperty('--sc-c', `var(--sc-n${active % NOTE_COLORS + 1})`);
          }
        }
      }
      paneEls.forEach((el, pIdx) => {
        if (!framedShown.has(pIdx) && typeof el._resetFrame === 'function') el._resetFrame();
      });
      drawLinks(ownerDoc, svg, panes, paneEls, active == null ? [] : rowsOf[active],
                `var(--sc-n${(active ?? 0) % NOTE_COLORS + 1})`);
    }
    onLayoutRefresh = () => { if (current() != null) update(); };

    function reveal(i) {
      for (const group of rowsOf[i]) {
        if (!group.rows.length) continue;
        const code = paneEls[group.pane].querySelector('.sc-code');
        if (!code) continue;
        const top = group.rows[0].offsetTop;
        const bottom = group.rows[group.rows.length - 1].offsetTop + group.rows[0].offsetHeight;
        if (typeof code.scrollTo === 'function' &&
            (top < code.scrollTop || bottom > code.scrollTop + code.clientHeight)) {
          code.scrollTo({top: Math.max(0, (top + bottom - code.clientHeight) / 2), behavior: 'smooth'});
        }
      }
    }

    function selectNote(i, silent = false) {
      if (i < 0 || i >= notes.length) return;
      state.pinned = i;
      reveal(i);
      update();
      if (!silent && fig.id && ctx.onPinNote) ctx.onPinNote(fig.id, i);
    }

    function pin(i) {
      if (state.pinned === i) {
        unpin();
      } else {
        selectNote(i);
      }
    }

    function stepNote(delta) {
      if (!notes.length) return;
      const cur = state.pinned ?? (delta > 0 ? -1 : notes.length);
      const next = (cur + delta + notes.length) % notes.length;
      selectNote(next);
    }

    function unpin(silent = false) {
      if (state.pinned != null) {
        state.pinned = null;
        update();
        if (!silent && fig.id && ctx.onPinNote) ctx.onPinNote(fig.id, null);
      }
    }

    noteEls.forEach((el, i) => {
      el.addEventListener('mouseenter', () => { state.hover = i; update(); });
      el.addEventListener('mouseleave', () => { state.hover = null; update(); });
      el.addEventListener('click', () => pin(i));
    });
    function closestAnchorTarget(target) {
      if (!target || typeof target.closest !== 'function') return null;
      return target.closest('.sc-row.anch') || target.closest('.sc-dnode.anch');
    }

    function closestBadge(target) {
      if (!target || typeof target.closest !== 'function') return null;
      return target.closest('.sc-row .sc-badge[data-note]') || target.closest('.sc-dbadge[data-note]');
    }

    panes.addEventListener('mouseover', e => {
      // In a stack, notes sit inside the panes container and handle their own hover.
      if (e.target && typeof e.target.closest === 'function' && e.target.closest('.sc-note')) return;
      const badge = closestBadge(e.target);
      if (badge) {
        const i = Number(badge.dataset.note);
        if (i !== state.hover) { state.hover = i; update(); }
        return;
      }
      const row = closestAnchorTarget(e.target);
      const list = row ? rowNotes.get(row) : null;
      const i = list ? (list.includes(state.pinned) ? state.pinned : list[0]) : null;
      if (i !== state.hover) { state.hover = i; update(); }
    });
    panes.addEventListener('mouseleave', () => { state.hover = null; update(); });
    panes.addEventListener('click', e => {
      const badge = closestBadge(e.target);
      if (badge) { pin(Number(badge.dataset.note)); return; }
      const row = closestAnchorTarget(e.target);
      if (!row) return;
      const list = rowNotes.get(row);
      if (!list || !list.length) return;
      if (list.length === 1) { pin(list[0]); return; }
      const pos = list.indexOf(state.pinned);
      if (pos === -1) pin(list[0]);
      else if (pos + 1 < list.length) pin(list[pos + 1]);
      else unpin();
    });
    for (const pane of paneEls) {
      const scroller = pane.querySelector('.sc-code') || pane.querySelector('.sc-diagram-body');
      if (scroller) {
        scroller.addEventListener('scroll', () => {
          if (current() != null) update();
        }, {passive: true});
      }
    }

    const cleanups = [];
    if (typeof ResizeObserver === 'function') {
      const ro = new ResizeObserver(() => { if (current() != null) update(); });
      ro.observe(panes);
      cleanups.push(() => { if (typeof ro.disconnect === 'function') ro.disconnect(); });
    }
    if (ctx.registerFigure) {
      ctx.registerFigure({
        id: fig.id || null,
        element: figure,
        noteCount: notes.length,
        selectNote,
        unpin,
        getPinned: () => state.pinned,
      });
    }
    if (ctx.registerUnpinner) {
      ctx.registerUnpinner(unpin);
    } else if (typeof ownerDoc.addEventListener === 'function') {
      const onKeyDown = e => { if (e && e.key === 'Escape') unpin(); };
      ownerDoc.addEventListener('keydown', onKeyDown);
      cleanups.push(() => {
        if (typeof ownerDoc.removeEventListener === 'function') {
          ownerDoc.removeEventListener('keydown', onKeyDown);
        }
      });
    }

    let destroyed = false;
    function destroy() {
      if (destroyed) return;
      destroyed = true;
      for (const fn of cleanups) fn();
      cleanups.length = 0;
    }
    if (ctx.registerCleanup) ctx.registerCleanup(destroy);

    return {element: figure, selectNote, unpin, destroy};
  }

  return {Figure};
});
