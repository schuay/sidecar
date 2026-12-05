// Copyright 2026 The sidecar developers
// SPDX-License-Identifier: MIT

// Line-oriented syntax highlighters for source code, assembly, IR, Maglev
// graphs, and diffs, plus terminal colors of captured lines. Matchable tokens
// carry `data-tok` so CodePane can highlight occurrences on hover.

(function (global, factory) {
  'use strict';
  const deps = typeof module === 'object' && module.exports
      ? require('./dom.js')
      : global.SidecarUI;
  const api = factory(deps);
  if (typeof module === 'object' && module.exports) module.exports = api;
  else Object.assign(global.SidecarUI, api);
})(typeof globalThis !== 'undefined' ? globalThis : this, ({esc}) => {

  function escAttr(s) {
    return esc(s).replace(/"/g, '&quot;');
  }

  function span(cls, text, tok) {
    const attr = tok ? ` data-tok="${escAttr(tok)}"` : '';
    if (!cls && !attr) return esc(text);
    const clsAttr = cls ? ` class="sc-tok-${cls}"` : '';
    return `<span${clsAttr}${attr}>${esc(text)}</span>`;
  }

  const wordSet = s => new Set(s.split(' '));

  const JS_KW = 'async await break case catch class const continue debugger default delete do else export extends false finally for from function if import in instanceof let new null of return static super switch this throw true try typeof undefined var void while with yield';
  const LANG_SPECS = {
    cpp: {
      kw: wordSet('alignas alignof auto bool break case catch char class const constexpr consteval constinit continue decltype default delete do double else enum explicit extern false float for friend goto if inline int int8_t int16_t int32_t int64_t long mutable namespace new noexcept nullptr operator override private protected public return short signed sizeof static static_assert struct switch template this throw true try typedef typename uint8_t uint16_t uint32_t uint64_t union unsigned using virtual void volatile while size_t'),
      hashDirective: true,
      cStyleComments: true,
      pascalTypes: true,
    },
    js: {kw: wordSet(JS_KW), cStyleComments: true, backticks: true},
    ts: {
      kw: wordSet(`${JS_KW} abstract any as assert asserts boolean declare enum implements infer interface is keyof never number override private protected public readonly satisfies string symbol type unique unknown`),
      cStyleComments: true,
      backticks: true,
      pascalTypes: true,
    },
    py: {
      kw: wordSet('False None True and as assert async await break class continue def del elif else except finally for from global if import in is lambda nonlocal not or pass raise return try while with yield match case self'),
      hashComments: true,
      pascalTypes: true,
    },
    rs: {
      kw: wordSet('as async await break const continue crate dyn else enum extern false fn for if impl in let loop match mod move mut pub ref return self Self static struct super trait true type unsafe use where while i8 i16 i32 i64 i128 isize u8 u16 u32 u64 u128 usize f32 f64 bool str char'),
      cStyleComments: true,
      pascalTypes: true,
    },
    go: {
      kw: wordSet('break case chan const continue default defer else fallthrough for func go goto if import interface map package range return select struct switch type var bool byte error float32 float64 int int8 int16 int32 int64 rune string uint uint8 uint16 uint32 uint64 uintptr true false nil iota'),
      cStyleComments: true,
      backticks: true,
    },
    sh: {
      kw: wordSet('case do done elif else esac fi for function if in local export readonly return exit set unset shift then until while true false'),
      hashComments: true,
      shellVars: true,
    },
  };

  function makeCodeRe(spec) {
    const parts = [];
    if (spec.cStyleComments) parts.push('(\\/\\/.*$|\\/\\*[^*]*(?:\\*(?!\\/)[^*]*)*\\*\\/)');
    else if (spec.hashComments) parts.push('(#.*$)');
    else parts.push('((?!))');
    parts.push(spec.backticks
        ? '("(?:[^"\\\\]|\\\\.)*"|\'(?:[^\'\\\\]|\\\\.)*\'|`(?:[^`\\\\]|\\\\.)*`)'
        : '("(?:[^"\\\\]|\\\\.)*"|\'(?:[^\'\\\\]|\\\\.)*\')');
    parts.push(spec.hashDirective ? '(^\\s*#[a-z]+)' : '((?!))');
    parts.push(spec.shellVars ? '(\\$\\{[A-Za-z_][A-Za-z0-9_]*\\}|\\$[A-Za-z_][A-Za-z0-9_]*)' : '((?!))');
    parts.push('(\\b0x[0-9a-fA-F_]+\\b|\\b\\d+(?:\\.\\d+)?\\b)');
    parts.push('(%?[A-Za-z_][A-Za-z0-9_]*)');
    parts.push('([\\s\\S])');
    return new RegExp(parts.join('|'), 'g');
  }

  for (const spec of Object.values(LANG_SPECS)) spec.re = makeCodeRe(spec);

  function highlightCode(text, lang) {
    const spec = LANG_SPECS[lang];
    if (!spec) return esc(text);
    const re = spec.re;
    re.lastIndex = 0;
    let out = '';
    let m;
    while ((m = re.exec(text))) {
      if (m[1]) out += span('com', m[1]);
      else if (m[2]) out += span('str', m[2]);
      else if (m[3]) out += span('kw', m[3]);
      else if (m[4]) {
        const name = m[4].replace(/^\$\{?|\}$/g, '');
        out += span('ref', m[4], name.length >= 2 ? name : null);
      } else if (m[5]) out += span('num', m[5]);
      else if (m[6]) {
        const id = m[6];
        const next = text[re.lastIndex];
        let cls = '';
        let tok = null;
        if (spec.kw.has(id)) cls = 'kw';
        else {
          if (/^k[A-Z]/.test(id) || /^[A-Z][A-Z0-9_]{2,}$/.test(id)) cls = 'const';
          else if (next === '(') cls = 'fn';
          else if (spec.pascalTypes && /^[A-Z][A-Za-z0-9]*[a-z]/.test(id)) cls = 'type';
          if (id.length >= 2) tok = id;
        }
        out += span(cls, id, tok);
      } else out += esc(m[7]);
    }
    return out;
  }

  // Maglev graphs: tag both `20:` definitions and `n20` references with the
  // same `n20` token, and tag block labels (`b4`) and registers (`r0`), so
  // hovering any def or use highlights every matching occurrence in the pane.
  const GRAPH_RE = /(\bn\d+\b)|(\bb\d+\b)|(\br\d+\b)|(φ[ᶠᴵᵀ]?)|(\[-?[\d∞+]+, -?[\d∞+]+\])|(\b[A-Z][A-Za-z0-9]+)|([│╭╰─►▼↓├╮╯┤↱↳]+)|(\b\d+(?=:))|(, \d+ uses|, cannot truncate to int32|, can truncate to int32)|([\s\S])/g;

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
      if (m[1]) out += span('ref', m[1], m[1]);
      else if (m[2]) out += span('const', m[2], m[2]);
      else if (m[3]) out += span('type', m[3], m[3]);
      else if (m[4]) out += span('phi', m[4]);
      else if (m[5]) out += span('num', m[5]);
      else if (m[6]) out += span(m[6] === 'Block' ? 'kw' : 'op', m[6], m[6] === 'Block' ? null : m[6]);
      else if (m[7]) out += span('dim', m[7]);
      else if (m[8]) out += span('id', m[8], `n${m[8]}`);
      else if (m[9]) out += span('dim', m[9]);
      else out += esc(m[10]);
    }
    return out;
  }

  const ASM_REG_RE = /^(?:[er]?[abcd]x|[er]?[sd]i|[er]?[bs]p|r(?:1[0-5]|[89])[dwb]?|x(?:[12]?\d|30)|w(?:[12]?\d|30)|[vqds](?:[12]?\d|3[01])(?:\.\d+[bhsdq])?|sp|lr|pc|fp|xzr|wzr|[xyz]mm\d+|al|ah|bl|bh|cl|ch|dl|dh|sil|dil|bpl|spl)$/i;
  const ASM_PREFIX_RE = /^(\s*(?:0x(?:\u2026|[0-9a-f]+)\s+)?[0-9a-f]+\s+[0-9a-f]{8}\s+)/i;
  const ASM_RE = /(;.*$|\/\/.*$)|("(?:[^"\\]|\\.)*")|(#?[+-]?0x[0-9a-fA-F]+\b|#?-?\b\d+\b)|(\.[A-Za-z_][A-Za-z0-9_]*)|([A-Za-z_][A-Za-z0-9_.]*)|([\s\S])/g;

  function highlightAsm(text) {
    let out = '';
    let rest = text;
    const prefix = ASM_PREFIX_RE.exec(text);
    if (prefix) {
      out += span('dim', prefix[1]);
      rest = text.slice(prefix[1].length);
    }
    let seenWord = false;
    ASM_RE.lastIndex = 0;
    let m;
    while ((m = ASM_RE.exec(rest))) {
      if (m[1]) out += span('com', m[1]);
      else if (m[2]) out += span('str', m[2]);
      else if (m[3]) out += span('num', m[3]);
      else if (m[4]) {
        const isLabel = rest[ASM_RE.lastIndex] === ':';
        out += span(isLabel ? 'fn' : 'const', m[4], m[4]);
      } else if (m[5]) {
        const w = m[5];
        const isLabel = rest[ASM_RE.lastIndex] === ':';
        if (isLabel) {
          out += span('fn', w, w);
        } else if (ASM_REG_RE.test(w)) {
          const baseReg = w.split('.')[0].toLowerCase();
          out += span('ref', w, baseReg);
        } else if (!seenWord) {
          seenWord = true;
          out += span('kw', w, w.length >= 2 ? w : null);
        } else {
          out += span('type', w, w.length >= 2 ? w : null);
        }
      } else out += esc(m[6]);
    }
    return out;
  }

  const IR_TYPES = wordSet('void ptr label token metadata half float double int32 int64 float32 float64 tagged word32 word64');
  const IR_RE = /(;.*$|\/\/.*$)|("(?:[^"\\]|\\.)*")|(%[A-Za-z0-9_.-]+|\b[vn]\d+\b)|(\b(?:bb?|B)\d+\b)|(\b(?:i\d+|f\d+)\b)|(\b0x[0-9a-fA-F]+\b|\b-?\d+(?:\.\d+)?\b)|([A-Za-z_][A-Za-z0-9_.-]*)|([\s\S])/g;

  function highlightIr(text) {
    let out = '';
    IR_RE.lastIndex = 0;
    let m;
    while ((m = IR_RE.exec(text))) {
      if (m[1]) out += span('com', m[1]);
      else if (m[2]) out += span('str', m[2]);
      else if (m[3]) out += span('ref', m[3], m[3]);
      else if (m[4]) out += span('const', m[4], m[4]);
      else if (m[5]) out += span('type', m[5]);
      else if (m[6]) out += span('num', m[6]);
      else if (m[7]) {
        const w = m[7];
        if (IR_TYPES.has(w)) out += span('type', w);
        else if (text[IR_RE.lastIndex] === ':') out += span('fn', w, w);
        else out += span(/^[A-Z]/.test(w) ? 'op' : 'kw', w, w.length >= 2 ? w : null);
      } else out += esc(m[8]);
    }
    return out;
  }

  function highlightDiff(text) {
    if (text.startsWith('@@')) return span('kw', text);
    if (text.startsWith('+++') || text.startsWith('---')) return span('const', text);
    if (text.startsWith('+')) return `<span class="sc-ansi-green">${esc(text)}</span>`;
    if (text.startsWith('-')) return `<span class="sc-ansi-red">${esc(text)}</span>`;
    return esc(text);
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
    if (lang === 'maglev') return highlightGraph(value);
    if (lang === 'asm') return highlightAsm(value);
    if (lang === 'ir') return highlightIr(value);
    if (lang === 'diff') return highlightDiff(value);
    return lang ? highlightCode(value, lang) : esc(value);
  }

  return {highlight};
});
