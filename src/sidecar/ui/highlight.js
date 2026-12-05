// Copyright 2026 The sidecar developers
// SPDX-License-Identifier: MIT

// Line-oriented syntax highlighters for source code and Maglev graphs, and
// terminal colors of captured lines.

(function (global, factory) {
  'use strict';
  const deps = typeof module === 'object' && module.exports
      ? require('./dom.js')
      : global.SidecarUI;
  const api = factory(deps);
  if (typeof module === 'object' && module.exports) module.exports = api;
  else Object.assign(global.SidecarUI, api);
})(typeof globalThis !== 'undefined' ? globalThis : this, ({esc}) => {

  const KEYWORDS = {
    cpp: new Set(('auto bool break case class const constexpr continue define else for if ' +
                  'inline int namespace nullptr return static struct template typename using ' +
                  'void while true false double int32_t int64_t size_t').split(' ')),
    js: new Set('function let const var for if else return new of in true false'.split(' ')),
  };
  const CODE_RE = /(\/\/.*$)|("(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')|(\b0x[0-9a-fA-F]+\b|\b\d+(?:\.\d+)?\b)|(%?[A-Za-z_][A-Za-z0-9_]*)|([\s\S])/g;

  function span(cls, text) {
    return cls ? `<span class="sc-tok-${cls}">${esc(text)}</span>` : esc(text);
  }

  function highlightCode(text, lang) {
    const keywords = KEYWORDS[lang] || KEYWORDS.cpp;
    let out = '';
    CODE_RE.lastIndex = 0;
    let m;
    while ((m = CODE_RE.exec(text))) {
      if (m[1]) out += span('com', m[1]);
      else if (m[2]) out += span('str', m[2]);
      else if (m[3]) out += span('num', m[3]);
      else if (m[4]) {
        const id = m[4];
        const next = text[CODE_RE.lastIndex];
        let cls = '';
        if (keywords.has(id)) cls = 'kw';
        else if (/^k[A-Z]/.test(id) || /^[A-Z][A-Z0-9_]{2,}$/.test(id)) cls = 'const';
        else if (next === '(') cls = 'fn';
        else if (lang === 'cpp' && /^[A-Z][A-Za-z0-9]*[a-z]/.test(id)) cls = 'type';
        out += span(cls, id);
      } else out += esc(m[5]);
    }
    return out;
  }

  const GRAPH_RE = /(n\d+)|(φ[ᶠᴵᵀ]?)|(\[-?[\d∞+]+, -?[\d∞+]+\])|(\b[A-Z][A-Za-z0-9]+)|([│╭╰─►▼↓├╮╯┤↱↳]+)|(\b\d+(?=:))|(, \d+ uses|, cannot truncate to int32|, can truncate to int32)|([\s\S])/g;

  function highlightGraph(text) {
    if (/^[\s│╭╰─►▼]*\d+ : [0-9a-f]{2} /.test(text)) {
      return span('dim', text).replace(
          /EmbeddedFeedback\[[A-Za-z]+\]/,
          s => `</span>${span('const', s)}<span class="sc-tok-dim">`);
    }
    if (/[↱↳] (eager|lazy)/.test(text)) {
      return span('soft', text).replace(
          /@-?\d+/,
          s => `</span>${span('num', s)}<span class="sc-tok-soft">`);
    }
    let out = '';
    GRAPH_RE.lastIndex = 0;
    let m;
    while ((m = GRAPH_RE.exec(text))) {
      if (m[1]) out += span('ref', m[1]);
      else if (m[2]) out += span('phi', m[2]);
      else if (m[3]) out += span('num', m[3]);
      else if (m[4]) out += span(m[4] === 'Block' ? 'kw' : 'op', m[4]);
      else if (m[5]) out += span('dim', m[5]);
      else if (m[6]) out += span('id', m[6]);
      else if (m[7]) out += span('dim', m[7]);
      else out += esc(m[8]);
    }
    return out;
  }

  const STYLES = new Set(['black', 'red', 'green', 'yellow', 'blue', 'magenta', 'cyan', 'white',
                          'bold', 'dim']);

  // Colored runs ({start, end, style}) over `text`. Runs that overlap, leave
  // the text, or name no known style show the text uncolored.
  function colored(text, runs) {
    let out = '';
    let pos = 0;
    for (const run of runs) {
      const ok = run && Number.isInteger(run.start) && Number.isInteger(run.end) &&
          pos <= run.start && run.start < run.end && run.end <= text.length &&
          Array.isArray(run.style);
      if (!ok) return esc(text);
      const classes = run.style.filter(s => STYLES.has(s)).map(s => `sc-ansi-${s}`).join(' ');
      out += esc(text.slice(pos, run.start));
      const part = esc(text.slice(run.start, run.end));
      out += classes ? `<span class="${classes}">${part}</span>` : part;
      pos = run.end;
    }
    return out + esc(text.slice(pos));
  }

  // `style` holds a captured line's colored runs; such a line keeps the
  // colors its tool printed instead of being highlighted.
  function highlight(text, lang, style) {
    const value = String(text ?? '');
    if (Array.isArray(style) && style.length) return colored(value, style);
    return lang === 'maglev' ? highlightGraph(value) : highlightCode(value, lang);
  }

  return {highlight};
});
