// Copyright 2026 The sidecar developers
// SPDX-License-Identifier: MIT

// DiagramPane: a declarative box-and-arrow SVG pane laid out with Dagre.
// Styled natively with --sc-* tokens, CSP-clean, and anchorable by Figure notes
// via `data-node` on each node group.

(function (global, factory) {
  'use strict';
  const deps = typeof module === 'object' && module.exports
      ? {...require('../dom.js'), dagre: require('../vendor/dagre.min.js')}
      : {...global.SidecarUI, dagre: global.dagre};
  const api = factory(deps);
  if (typeof module === 'object' && module.exports) module.exports = api;
  else Object.assign(global.SidecarUI, api);
})(typeof globalThis !== 'undefined' ? globalThis : this, ({createContext, dagre}) => {

  const SVG_NS = 'http://www.w3.org/2000/svg';
  const VALID_TONES = new Set(['default', 'accent', 'good', 'warn', 'muted']);
  const VALID_DIRS = new Set(['TB', 'LR']);
  const PAD = 20;
  let markerSeq = 0;

  function svgEl(doc, tag, attrs, text) {
    const el = doc.createElementNS(SVG_NS, tag);
    for (const [k, v] of Object.entries(attrs || {})) {
      if (v != null && v !== false) el.setAttribute(k, String(v));
    }
    if (text != null) el.textContent = String(text);
    return el;
  }

  function smoothPath(points) {
    if (!points || !points.length) return '';
    if (points.length === 1) return `M${points[0].x},${points[0].y}`;
    if (points.length === 2) return `M${points[0].x},${points[0].y} L${points[1].x},${points[1].y}`;
    let d = `M${points[0].x.toFixed(1)},${points[0].y.toFixed(1)}`;
    for (let i = 1; i < points.length - 1; i++) {
      const p = points[i];
      const next = points[i + 1];
      const mx = (p.x + next.x) / 2;
      const my = (p.y + next.y) / 2;
      d += ` Q${p.x.toFixed(1)},${p.y.toFixed(1)} ${mx.toFixed(1)},${my.toFixed(1)}`;
    }
    const last = points[points.length - 1];
    return `${d} L${last.x.toFixed(1)},${last.y.toFixed(1)}`;
  }

  function measureNode(node) {
    const labelLen = String(node.label || '').length;
    const subLen = String(node.sub || '').length;
    const width = Math.max(114, Math.min(240, Math.round(Math.max(labelLen * 7.8, subLen * 6.7) + 34)));
    const height = node.sub ? 52 : 36;
    return {width, height};
  }

  function buildGraphSvg(graph, defaultDir, ariaLabel, ownerDoc) {
    const nodes = Array.isArray(graph.nodes) ? graph.nodes : [];
    const edges = Array.isArray(graph.edges) ? graph.edges : [];
    const dir = VALID_DIRS.has(graph.direction) ? graph.direction : defaultDir;
    const hasGroups = nodes.some(n => n.group);

    if (!dagre) throw new Error('Diagrams need the dagre library, which did not load.');
    const g = new dagre.graphlib.Graph({compound: hasGroups, multigraph: true});
    g.setGraph({
      rankdir: dir,
      nodesep: dir === 'LR' ? 24 : 28,
      ranksep: dir === 'LR' ? 44 : 38,
      edgesep: 14,
      marginx: PAD,
      marginy: PAD,
    });
    g.setDefaultEdgeLabel(() => ({}));

    const groupIds = new Map();
    for (const node of nodes) {
      const size = measureNode(node);
      g.setNode(node.id, {...size, data: node});
      if (node.group) {
        if (!groupIds.has(node.group)) {
          const cid = `__grp_${groupIds.size}`;
          groupIds.set(node.group, cid);
          g.setNode(cid, {label: node.group, clusterLabelPos: 'top', paddingTop: 22});
        }
        g.setParent(node.id, groupIds.get(node.group));
      }
    }
    edges.forEach((edge, i) => {
      g.setEdge(edge.from, edge.to, {
        data: edge,
        width: edge.label ? Math.max(36, edge.label.length * 6.5 + 12) : 0,
        height: edge.label ? 18 : 0,
        labelpos: 'c',
      }, `e${i}`);
    });
    dagre.layout(g);

    const graphMeta = g.graph();
    const width = Math.max(220, Math.ceil((graphMeta.width || 220) + PAD * 0.5));
    const height = Math.max(110, Math.ceil((graphMeta.height || 110) + PAD * 0.5));
    const markerId = `sc-darr-${++markerSeq}`;

    const svg = svgEl(ownerDoc, 'svg', {
      class: 'sc-diagram-svg',
      viewBox: `0 0 ${width} ${height}`,
      width,
      height,
      role: 'img',
      'aria-label': ariaLabel || 'Diagram',
    });

    const defs = svgEl(ownerDoc, 'defs');
    const marker = svgEl(ownerDoc, 'marker', {
      id: markerId,
      viewBox: '0 0 10 10',
      refX: '8.5',
      refY: '5',
      markerWidth: '6.5',
      markerHeight: '6.5',
      orient: 'auto-start-reverse',
    });
    marker.append(svgEl(ownerDoc, 'path', {class: 'sc-darrow', d: 'M1,1.5 L8.5,5 L1,8.5 z'}));
    defs.append(marker);
    svg.append(defs);

    // 1. Optional group boxes behind edges and nodes.
    for (const [groupLabel, cid] of groupIds.entries()) {
      const box = g.node(cid);
      if (!box || !box.width || !box.height) continue;
      const x = box.x - box.width / 2;
      const y = box.y - box.height / 2;
      const grp = svgEl(ownerDoc, 'g', {class: 'sc-dgroup'});
      grp.append(
          svgEl(ownerDoc, 'rect', {x, y, width: box.width, height: box.height, rx: 10}),
          svgEl(ownerDoc, 'text', {x: x + 10, y: y + 14}, groupLabel));
      svg.append(grp);
    }

    // 2. Edges and edge labels.
    for (const eObj of g.edges()) {
      const layout = g.edge(eObj);
      const edge = layout.data || {};
      const dashed = edge.style === 'dashed';
      const eg = svgEl(ownerDoc, 'g', {class: dashed ? 'sc-dedge dashed' : 'sc-dedge'});
      eg.append(svgEl(ownerDoc, 'path', {
        d: smoothPath(layout.points),
        'marker-end': `url(#${markerId})`,
      }));
      if (edge.label && layout.x != null && layout.y != null) {
        const lw = Math.max(32, edge.label.length * 6.4 + 12);
        eg.append(
            svgEl(ownerDoc, 'rect', {
              class: 'sc-dedge-pill',
              x: (layout.x - lw / 2).toFixed(1),
              y: (layout.y - 9).toFixed(1),
              width: lw.toFixed(1),
              height: 18,
              rx: 9,
            }),
            svgEl(ownerDoc, 'text', {
              class: 'sc-dedge-label',
              x: layout.x.toFixed(1),
              y: (layout.y + 3.5).toFixed(1),
              'text-anchor': 'middle',
            }, edge.label));
      }
      svg.append(eg);
    }

    // 3. Nodes (anchorable via `data-node`).
    for (const node of nodes) {
      const box = g.node(node.id);
      if (!box) continue;
      const tone = VALID_TONES.has(node.tone) ? node.tone : 'default';
      const x = box.x - box.width / 2;
      const y = box.y - box.height / 2;
      const ng = svgEl(ownerDoc, 'g', {
        class: `sc-dnode tone-${tone}`,
        'data-node': node.id,
        'data-right': (x + box.width).toFixed(1),
        'data-top': y.toFixed(1),
      });
      ng.append(svgEl(ownerDoc, 'rect', {
        class: 'sc-dnode-box',
        x: x.toFixed(1),
        y: y.toFixed(1),
        width: box.width,
        height: box.height,
        rx: 9,
      }));
      ng.append(svgEl(ownerDoc, 'text', {
        class: 'sc-dnode-label',
        x: box.x.toFixed(1),
        y: (node.sub ? y + 21 : box.y + 4.5).toFixed(1),
        'text-anchor': 'middle',
      }, node.label));
      if (node.sub) {
        ng.append(svgEl(ownerDoc, 'text', {
          class: 'sc-dnode-sub',
          x: box.x.toFixed(1),
          y: (y + 39).toFixed(1),
          'text-anchor': 'middle',
        }, node.sub));
      }
      svg.append(ng);
    }
    return svg;
  }

  function DiagramPane(pane, context) {
    const ctx = createContext(context);
    const {h, document: ownerDoc} = ctx;
    const defaultDir = VALID_DIRS.has(pane.direction) ? pane.direction : 'TB';
    const frames = Array.isArray(pane.frames) && pane.frames.length ? pane.frames : null;

    const head = h('div', {class: 'sc-pane-head'},
        pane.label && h('span', {class: 'sc-label'}, pane.label),
        h('span', {class: 'sc-where'}, pane.label ? '' : 'Diagram'),
        h('span', {class: 'sc-src'}, frames ? `${frames.length} steps` : 'diagram'));

    if (!frames) {
      const svg = buildGraphSvg(pane, defaultDir, pane.label || 'Diagram', ownerDoc);
      const body = h('div', {class: 'sc-diagram-body'}, svg);
      return h('div', {class: 'sc-pane sc-diagram-pane'}, head, body);
    }

    const frameEls = frames.map((frame, i) => {
      const label = frame.label ? `${pane.label || 'Diagram'} — ${frame.label}` : `${pane.label || 'Diagram'} (step ${i + 1})`;
      const svg = buildGraphSvg(frame, defaultDir, label, ownerDoc);
      return h('div', {class: i === 0 ? 'sc-dframe on' : 'sc-dframe', 'data-frame': i}, svg);
    });
    const tabBtns = [];
    let current = 0;
    let manual = 0;

    function setFrame(idx, isManual = false) {
      if (!Number.isInteger(idx) || idx < 0 || idx >= frameEls.length) return;
      if (isManual) manual = idx;
      if (idx === current) return;
      current = idx;
      frameEls.forEach((el, i) => el.classList.toggle('on', i === idx));
      tabBtns.forEach((btn, i) => {
        btn.classList.toggle('on', i === idx);
        btn.setAttribute('aria-pressed', i === idx ? 'true' : 'false');
      });
    }

    const tabs = h('div', {class: 'sc-dsteps', role: 'group', 'aria-label': 'Diagram steps'},
        frames.map((frame, i) => {
          const text = frame.label ? `${i + 1}. ${frame.label}` : `Step ${i + 1}`;
          const btn = h('button', {
            type: 'button',
            class: i === 0 ? 'sc-dstep on' : 'sc-dstep',
            'data-frame': i,
            'aria-pressed': i === 0 ? 'true' : 'false',
            onclick: () => {
              setFrame(i, true);
              if (typeof context?.onSelectFrame === 'function') context.onSelectFrame(i);
              if (ctx.onLayoutChange) ctx.onLayoutChange();
            },
          }, text);
          tabBtns.push(btn);
          return btn;
        }));

    const body = h('div', {class: 'sc-diagram-body framed'}, frameEls);
    const el = h('div', {class: 'sc-pane sc-diagram-pane'}, head, tabs, body);
    el._setFrame = idx => setFrame(idx, false);
    el._resetFrame = () => setFrame(manual, false);
    return el;
  }

  return {DiagramPane};
});
