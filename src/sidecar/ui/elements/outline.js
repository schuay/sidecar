// SPDX-License-Identifier: MIT

// Outline: a condensed diff of one file with short labels beside it. A mark
// over several lines is a region, drawn as a brace; a mark on one line is
// tied to its label by a leader. Regions nest once. Stateful: returns
// {element, refresh, destroy}.

(function (global, factory) {
  'use strict';
  const deps = typeof module === 'object' && module.exports
      ? {...require('../dom.js'), ...require('./pane.js')}
      : global.SidecarUI;
  const api = factory(deps);
  if (typeof module === 'object' && module.exports) module.exports = api;
  else Object.assign(global.SidecarUI, api);
})(typeof globalThis !== 'undefined' ? globalThis : this, ({createContext, inline, CodePane}) => {

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const MARK_COLORS = 6;
  const MAX_CHIPS = 2;
  // Horizontal layout of the side column, in px: where the stem of a brace
  // stands at each nesting depth, how far its ends and cusp reach, and the
  // room between the last stem and the labels.
  const STEM_X = [11, 25];
  const REACH = 6;
  const LABEL_GAP = 12;
  const LABEL_SPACING = 3;

  // Nesting depth of each region: 0 at the top, 1 inside another. Marks are
  // taken in the order given; one that fits no enclosing region counts as
  // top level, so a malformed document still draws.
  function depths(marks) {
    const open = [];
    return marks.map(m => {
      if (m.end <= m.start) return 0;
      while (open.length && open[open.length - 1].end < m.start) open.pop();
      const depth = Math.min(open.length, STEM_X.length - 1);
      open.push(m);
      return depth;
    });
  }

  // Place boxes of the given heights as near to their preferred centers as
  // they fit without overlap: boxes that collide are merged into a cluster
  // that is centered on its members' wishes. Returns the top of each box.
  function spread(items, spacing) {
    const order = items.map((_, i) => i).sort((a, b) => items[a].center - items[b].center);
    const clusters = [];
    for (const i of order) {
      const it = items[i];
      let c = {ids: [i], height: it.height, wish: it.center - it.height / 2, top: 0};
      c.top = Math.max(0, c.wish);
      while (clusters.length) {
        const prev = clusters[clusters.length - 1];
        if (prev.top + prev.height + spacing <= c.top) break;
        clusters.pop();
        // The mean of what each member wants the cluster's top to be.
        const shifted = c.wish - (prev.height + spacing);
        const wish = (prev.wish * prev.ids.length + shifted * c.ids.length) /
            (prev.ids.length + c.ids.length);
        c = {
          ids: prev.ids.concat(c.ids),
          height: prev.height + spacing + c.height,
          wish,
          top: Math.max(0, wish),
        };
      }
      clusters.push(c);
    }
    const tops = new Array(items.length).fill(0);
    for (const c of clusters) {
      let y = c.top;
      for (const i of c.ids) {
        tops[i] = y;
        y += items[i].height + spacing;
      }
    }
    return tops;
  }

  // A brace that opens towards the code on its left, with its cusp at `yc`.
  function bracePath(x, y1, y2, yc) {
    const r = Math.max(2, Math.min(REACH + 1, (y2 - y1) / 4));
    const c = Math.min(Math.max(yc, y1 + 2 * r), y2 - 2 * r);
    const f = n => n.toFixed(1);
    return `M${f(x - REACH)},${f(y1)} Q${f(x)},${f(y1)} ${f(x)},${f(y1 + r)} ` +
        `L${f(x)},${f(c - r)} Q${f(x)},${f(c)} ${f(x + REACH)},${f(c)} ` +
        `Q${f(x)},${f(c)} ${f(x)},${f(c + r)} ` +
        `L${f(x)},${f(y2 - r)} Q${f(x)},${f(y2)} ${f(x - REACH)},${f(y2)}`;
  }

  function leadPath(x1, y1, x2, y2) {
    const f = n => n.toFixed(1);
    if (Math.abs(y2 - y1) < 1) return `M${f(x1)},${f(y1)} H${f(x2)}`;
    const bend = Math.min(14, (x2 - x1) / 2);
    return `M${f(x1)},${f(y1)} H${f(x2 - 2 * bend)} ` +
        `C${f(x2 - bend)},${f(y1)} ${f(x2 - bend)},${f(y2)} ${f(x2)},${f(y2)}`;
  }

  function Outline(file, context, options = {}) {
    const ctx = createContext(context);
    const {h, document: ownerDoc} = ctx;
    const spec = file && file.outline && typeof file.outline === 'object' ? file.outline : {};
    const marks = (Array.isArray(spec.marks) ? spec.marks : [])
        .filter(m => m && Number.isInteger(m.start) && Number.isInteger(m.end));
    const figures = Array.isArray(options.figures) ? options.figures : [];
    const depthOf = depths(marks);
    const nested = depthOf.some(d => d > 0);
    const labelX = STEM_X[nested ? 1 : 0] + REACH + LABEL_GAP;

    let refresh = () => {};
    const pane = CodePane({
      kind: 'source',
      path: file.path,
      lang: spec.lang,
      segments: spec.segments,
      rev: spec.rev,
      link: file.link,
    }, {...ctx, onLayoutChange: () => refresh()}, {head: false});
    const inner = pane.querySelector('.sc-code-inner');

    const svg = ownerDoc.createElementNS(SVG_NS, 'svg');
    svg.setAttribute('class', 'sc-ol-lines');
    svg.setAttribute('aria-hidden', 'true');

    function chips(mark) {
      const hits = figures.filter(fig =>
          (fig.spans || []).some(([start, end]) => start <= mark.end && end >= mark.start));
      if (!hits.length) return null;
      const shown = hits.slice(0, MAX_CHIPS).map(fig => h('a', {
        class: 'sc-cov-chip',
        href: `#${fig.id}`,
        title: `Jump to figure: ${fig.title}`,
        onclick: e => { if (options.onJump) options.onJump(fig.id, e); },
      }, `Fig ${fig.n}`));
      if (hits.length > MAX_CHIPS) {
        shown.push(h('span', {class: 'sc-cov-more'}, `+${hits.length - MAX_CHIPS}`));
      }
      return h('span', {class: 'sc-file-cov'}, shown);
    }

    const labels = marks.map((mark, i) => {
      const region = mark.end > mark.start;
      const el = h('div', {
        class: region ? 'sc-ol-label region' : 'sc-ol-label',
        'data-mark': i,
      }, h('span', {html: inline(mark.text)}), chips(mark));
      el.style.setProperty('--sc-c', `var(--sc-n${i % MARK_COLORS + 1})`);
      el.style.setProperty('--sc-x', `${labelX}px`);
      return el;
    });
    const side = h('div', {class: 'sc-ol-side'}, svg, labels);
    const element = h('div', {class: 'sc-outline'}, pane, side);

    // The rows each mark covers, and for each row the marks that cover it,
    // innermost first. Rows revealed by expanding a gap are picked up on
    // the next refresh.
    let rowsOf = marks.map(() => []);
    let marksOf = new Map();
    function index() {
      rowsOf = marks.map(() => []);
      marksOf = new Map();
      const rows = inner ? inner.querySelectorAll('.sc-row[data-n]') : [];
      for (const row of rows) {
        const n = Number(row.dataset.n);
        const covering = [];
        marks.forEach((m, i) => {
          if (n < m.start || n > m.end) return;
          rowsOf[i].push(row);
          covering.push(i);
        });
        if (!covering.length) continue;
        covering.sort((a, b) =>
            (marks[a].end - marks[a].start) - (marks[b].end - marks[b].start));
        marksOf.set(row, covering);
        const point = covering.find(i => marks[i].end === marks[i].start);
        row.classList.toggle('sc-ol-point', point != null);
        if (point != null) row.style.setProperty('--sc-c', `var(--sc-n${point % MARK_COLORS + 1})`);
      }
    }

    let active = null;
    function setActive(i) {
      if (i === active) return;
      if (active != null) {
        labels[active].classList.remove('on');
        for (const row of rowsOf[active]) row.classList.remove('on');
      }
      active = i;
      element.classList.toggle('active', i != null);
      if (i != null) {
        labels[i].classList.add('on');
        for (const row of rowsOf[i]) {
          row.classList.add('on');
          row.style.setProperty('--sc-on', `var(--sc-n${i % MARK_COLORS + 1})`);
        }
      }
      for (const g of svg.querySelectorAll('.sc-ol-mark')) {
        g.classList.toggle('on', i != null && Number(g.dataset.mark) === i);
      }
    }

    function path(group, d, cls) {
      const el = ownerDoc.createElementNS(SVG_NS, 'path');
      el.setAttribute('d', d);
      if (cls) el.setAttribute('class', cls);
      group.append(el);
    }

    function draw() {
      index();
      const origin = side.getBoundingClientRect();
      const spans = marks.map((m, i) => {
        const rows = rowsOf[i];
        if (!rows.length) return null;
        return {
          top: rows[0].getBoundingClientRect().top - origin.top,
          bottom: rows[rows.length - 1].getBoundingClientRect().bottom - origin.top,
        };
      });
      // Where the cusp of each region may stand: clear of the regions
      // inside it, so that it meets no other brace on its way to the label.
      const slots = marks.map((m, i) => {
        const span = spans[i];
        if (!span || m.end <= m.start) return span;
        let free = {top: span.top, bottom: span.bottom};
        const inside = marks
            .map((c, j) => (j !== i && c.end > c.start && c.start >= m.start && c.end <= m.end)
                ? spans[j] : null)
            .filter(Boolean)
            .sort((a, b) => a.top - b.top);
        for (const child of inside) {
          if (child.top - free.top >= 12) return {top: free.top, bottom: child.top};
          free = {top: Math.max(free.top, child.bottom), bottom: span.bottom};
        }
        return free.bottom - free.top >= 12 ? free : span;
      });

      const shown = marks.map((_, i) => i).filter(i => spans[i]);
      labels.forEach((el, i) => el.classList.toggle('lost', !spans[i]));
      const tops = spread(shown.map(i => ({
        center: (slots[i].top + slots[i].bottom) / 2,
        height: labels[i].offsetHeight,
      })), LABEL_SPACING);

      svg.replaceChildren();
      let floor = 0;
      // Outer braces first, leaders last: a leader may cross a stem, and
      // its halo then opens the stem around it.
      const order = shown.map((i, k) => ({i, k}))
          .sort((a, b) => (marks[a.i].end > marks[a.i].start ? depthOf[a.i] : 9) -
              (marks[b.i].end > marks[b.i].start ? depthOf[b.i] : 9));
      for (const {i, k} of order) {
        const el = labels[i];
        const height = el.offsetHeight;
        el.style.setProperty('--sc-y', `${tops[k].toFixed(1)}px`);
        floor = Math.max(floor, tops[k] + height);
        const at = tops[k] + height / 2;
        const g = ownerDoc.createElementNS(SVG_NS, 'g');
        g.setAttribute('class', 'sc-ol-mark');
        g.setAttribute('data-mark', String(i));
        g.style.setProperty('--sc-c', `var(--sc-n${i % MARK_COLORS + 1})`);
        const end = labelX - 5;
        if (marks[i].end > marks[i].start) {
          const x = STEM_X[depthOf[i]];
          const y1 = spans[i].top + 2;
          const y2 = spans[i].bottom - 2;
          const r = Math.max(2, Math.min(REACH + 1, (y2 - y1) / 4));
          const lo = Math.max(slots[i].top + 2, y1) + 2 * r;
          const hi = Math.min(slots[i].bottom - 2, y2) - 2 * r;
          const cusp = lo <= hi ? Math.min(Math.max(at, lo), hi) : (y1 + y2) / 2;
          const lead = leadPath(x + REACH, cusp, end, at);
          path(g, lead, 'halo');
          path(g, bracePath(x, y1, y2, cusp), 'brace');
          path(g, lead, 'lead');
        } else {
          const y = (spans[i].top + spans[i].bottom) / 2;
          const lead = leadPath(0, y, end, at);
          path(g, lead, 'halo');
          path(g, lead, 'lead');
        }
        svg.append(g);
      }
      side.style.setProperty('--sc-floor', `${Math.ceil(floor)}px`);
      const now = active;
      active = null;
      setActive(now);
    }
    refresh = draw;

    function markAt(target) {
      if (!target || typeof target.closest !== 'function') return null;
      const label = target.closest('.sc-ol-label');
      if (label) return Number(label.dataset.mark);
      const row = target.closest('.sc-row');
      const covering = row ? marksOf.get(row) : null;
      return covering ? covering[0] : null;
    }
    element.addEventListener('mouseover', e => setActive(markAt(e.target)));
    element.addEventListener('mouseleave', () => setActive(null));

    const cleanups = [];
    if (typeof ResizeObserver === 'function') {
      const ro = new ResizeObserver(() => draw());
      ro.observe(pane);
      ro.observe(side);
      cleanups.push(() => { if (typeof ro.disconnect === 'function') ro.disconnect(); });
    }
    let destroyed = false;
    function destroy() {
      if (destroyed) return;
      destroyed = true;
      for (const fn of cleanups) fn();
      cleanups.length = 0;
    }
    if (ctx.registerCleanup) ctx.registerCleanup(destroy);

    index();
    return {element, refresh: draw, destroy};
  }

  return {Outline};
});
