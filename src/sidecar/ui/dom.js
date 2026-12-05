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

  function escAttr(s) {
    return esc(s).replace(/"/g, '&quot;');
  }

  function formatPlain(s) {
    return esc(s)
        .replace(/\*\*((?:[^*]|\*(?!\*))+)\*\*/g, '<b>$1</b>')
        .replace(/(^|[^\w*])\*([^\s*](?:[^*]*[^\s*])?)\*(?!\*)/g, '$1<i>$2</i>')
        .replace(/\^(\d+)/g, '<sup>$1</sup>');
  }

  function inlineSegment(s) {
    let out = '';
    let last = 0;
    const re = /\[([^\]\n]+)\]\((https:\/\/[^\s"'<>\\)\uE000]+)\)/g;
    let m;
    while ((m = re.exec(s))) {
      out += formatPlain(s.slice(last, m.index));
      out += `<a class="sc-link" href="${escAttr(m[2])}" target="_blank" rel="noopener noreferrer">${formatPlain(m[1])}</a>`;
      last = re.lastIndex;
    }
    return out + formatPlain(s.slice(last));
  }

  // Inline markdown: code spans are protected first so *, **, ^, and links
  // inside backticks are never interpreted, while allowing bold/italic/links
  // to wrap around inline code spans.
  function inline(md) {
    const text = String(md ?? '');
    const codes = [];
    let marker = '\uE000';
    while (text.includes(marker)) marker += '\uE000';
    const masked = text.replace(/`([^`]+)`/g, (_, code) => {
      const idx = codes.length;
      codes.push(`<code>${esc(code)}</code>`);
      return `${marker}${idx}${marker}`;
    });
    const rendered = inlineSegment(masked);
    if (!codes.length) return rendered;
    const restore = new RegExp(`${marker}(\\d+)${marker}`, 'g');
    return rendered.replace(restore, (_, idx) => codes[Number(idx)]);
  }

  function pathParts(path) {
    const text = String(path ?? '');
    const i = text.lastIndexOf('/');
    return [text.slice(0, i + 1), text.slice(i + 1)];
  }

  // Collapse middle segments of deep directories (e.g. a/b/c/d/ -> a/…/d/)
  // so narrow headers keep the filename readable without mid-word clipping.
  function shortDir(dir) {
    const parts = String(dir ?? '').split('/').filter(Boolean);
    if (parts.length <= 2) return dir;
    return `${parts[0]}/\u2026/${parts[parts.length - 1]}/`;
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

    const UL_RE = /^\s*[-*]\s+(.*)$/;
    const OL_RE = /^\s*\d+\.\s+(.*)$/;

    function paragraphs(md) {
      const out = [];
      for (const block of String(md ?? '').split(/\n\n+/)) {
        const lines = block.split('\n').filter(l => l.trim() !== '');
        if (!lines.length) continue;
        let i = 0;
        while (i < lines.length) {
          const isUl = UL_RE.test(lines[i]);
          const isOl = !isUl && OL_RE.test(lines[i]);
          if (isUl || isOl) {
            const re = isUl ? UL_RE : OL_RE;
            const items = [];
            while (i < lines.length) {
              const m = lines[i].match(re);
              if (m) {
                items.push(m[1]);
                i++;
              } else if (
                items.length &&
                /^\s+\S/.test(lines[i]) &&
                !UL_RE.test(lines[i]) &&
                !OL_RE.test(lines[i])
              ) {
                items[items.length - 1] += ` ${lines[i].trim()}`;
                i++;
              } else {
                break;
              }
            }
            out.push(h(isUl ? 'ul' : 'ol', {}, items.map(it => h('li', {html: inline(it)}))));
          } else {
            const para = [];
            while (i < lines.length && !UL_RE.test(lines[i]) && !OL_RE.test(lines[i])) {
              para.push(lines[i]);
              i++;
            }
            out.push(h('p', {html: inline(para.join('\n'))}));
          }
        }
      }
      return out;
    }

    function copyAnchorButton({className, title, ariaLabel, getUrl, onCopy}) {
      const btn = h('button', {
        type: 'button',
        class: className,
        title,
        'aria-label': ariaLabel,
        onclick: e => {
          if (e && typeof e.stopPropagation === 'function') e.stopPropagation();
          if (onCopy) onCopy();
          const url = getUrl();
          const clip = typeof navigator !== 'undefined' && navigator.clipboard;
          if (clip && typeof clip.writeText === 'function') {
            clip.writeText(url).catch(() => {});
          }
          btn.textContent = '\u2713';
          if (typeof setTimeout === 'function') {
            setTimeout(() => { btn.textContent = '#'; }, 1200);
          }
        },
      }, '#');
      return btn;
    }

    return {h, paragraphs, copyAnchorButton};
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
      copyAnchorButton: dom.copyAnchorButton,
      onOpenLocation: typeof opts.onOpenLocation === 'function' ? opts.onOpenLocation : null,
      onNavigate: typeof opts.onNavigate === 'function' ? opts.onNavigate : null,
      onPinNote: typeof opts.onPinNote === 'function' ? opts.onPinNote : null,
      getNoteUrl: typeof opts.getNoteUrl === 'function' ? opts.getNoteUrl : null,
      getTargetUrl: typeof opts.getTargetUrl === 'function' ? opts.getTargetUrl : null,
      onLayoutChange: typeof opts.onLayoutChange === 'function' ? opts.onLayoutChange : null,
      focusTarget: typeof opts.focusTarget === 'function' ? opts.focusTarget : null,
      registerTarget: typeof opts.registerTarget === 'function' ? opts.registerTarget : null,
      registerFigure: typeof opts.registerFigure === 'function' ? opts.registerFigure : null,
      registerUnpinner: typeof opts.registerUnpinner === 'function' ? opts.registerUnpinner : null,
      registerCleanup: typeof opts.registerCleanup === 'function' ? opts.registerCleanup : null,
    };
  }

  return {isSafeHref, isExternalHttps, esc, inline, pathParts, shortDir, createDom, createContext};
});
