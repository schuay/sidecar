// Copyright 2026 The sidecar developers
// SPDX-License-Identifier: MIT

// Tests the Antigravity plugin without the host: the backend against a
// stand-in for sidecar_sdk that records routes, and the page scripts against
// a stand-in window.
//
// Usage: node tests/test_plugin.cjs

const assert = require('assert');
const fs = require('fs');
const os = require('os');
const path = require('path');
const vm = require('vm');
const {pathToFileURL} = require('url');

const SRC = path.join(__dirname, '..', 'src', 'sidecar');
const SDK = `
export class Response {
  constructor(body, options) { Object.assign(this, options, {body}); }
}
export class SidecarApp {
  api(path, handler, method = 'POST') { globalThis.routes[method + ' ' + path] = handler; }
  run() {}
}
`;

async function backend() {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'sidecar-plugin-'));
  const plugin = path.join(tmp, 'plugin');
  // The pages folder is fixed under the home directory.
  const pages = path.join(tmp, '.local', 'share', 'sidecar', 'pages');
  const sdk = path.join(plugin, 'node_modules', 'sidecar_sdk');
  for (const dir of [path.join(plugin, 'static'), pages, sdk]) fs.mkdirSync(dir, {recursive: true});
  fs.copyFileSync(path.join(SRC, 'antigravity', 'sidecars', 'viewer', 'main.mjs'),
      path.join(plugin, 'main.mjs'));
  fs.writeFileSync(path.join(sdk, 'package.json'), '{"type": "module", "main": "index.mjs"}');
  fs.writeFileSync(path.join(sdk, 'index.mjs'), SDK);
  fs.writeFileSync(path.join(plugin, 'static', 'index.html'), '<!doctype html>');
  fs.writeFileSync(path.join(plugin, 'static', 'ui.css'), 'a {}');
  fs.writeFileSync(path.join(plugin, 'static', 'ui.js'), '1;');
  const page = path.join(pages, 'abcdef0123456789.json');
  fs.writeFileSync(page, '{"title": "T"}');
  // Outside the pages folder; "../outside1" would name it.
  fs.writeFileSync(path.join(pages, '..', 'outside1.json'), '{"title": "secret"}');

  // static/ has no vendor.js: the first argument that exists is served.
  const vendor = path.join(tmp, 'lib.js');
  fs.writeFileSync(vendor, 'lib;');
  process.argv.splice(2, Infinity, path.join(tmp, 'missing.js'), vendor);

  globalThis.routes = {};
  process.env.HOME = tmp;
  await import(pathToFileURL(path.join(plugin, 'main.mjs')));
  const routes = globalThis.routes;

  const index = routes['GET /']({});
  assert.strictEqual(index.body, '<!doctype html>');
  assert.strictEqual(index.contentType, 'text/html; charset=utf-8');
  const csp = index.headers['Content-Security-Policy'];
  assert.match(csp, /script-src 'self'; style-src 'self'/);
  assert.doesNotMatch(csp, /frame-ancestors|unsafe/);
  assert.strictEqual(routes['GET /static/ui.css']({}).contentType, 'text/css; charset=utf-8');
  assert.strictEqual(routes['GET /static/ui.js']({}).contentType, 'text/javascript; charset=utf-8');

  assert.strictEqual(routes['GET /static/vendor.js']({}).body, 'lib;');

  // Documents are served on POST only, which the SDK authenticates.
  assert.deepStrictEqual(
      Object.keys(routes).filter(r => r.startsWith('POST ')).sort(),
      ['POST /watch-version', 'POST /watch.json']);
  const first = routes['POST /watch.json']({doc: 'abcdef0123456789'});
  assert.deepStrictEqual(first.resolved, {title: 'T'});
  assert.deepStrictEqual(routes['POST /watch-version']({doc: 'abcdef0123456789'}),
      {version: first.version});
  fs.writeFileSync(page, '{"title": "Changed"}');
  assert.notStrictEqual(routes['POST /watch-version']({doc: 'abcdef0123456789'}).version,
      first.version);

  // Only an id names a page; an unknown one does not leak a path.
  const bad = ['../outside1', '/etc/passwd', 'ABCDEF0123456789', 'abcdef0123456789.json',
    'nosuchpage0', '', undefined, ['abcdef0123456789'], {}];
  for (const doc of bad) {
    for (const route of ['POST /watch.json', 'POST /watch-version']) {
      assert.throws(() => routes[route]({doc}), e => !e.message.includes(tmp),
          `${route} ${JSON.stringify(doc)}`);
    }
  }
  fs.rmSync(tmp, {recursive: true});
}

async function pageScripts(injected) {
  const listeners = {};
  const calls = [];
  const mounted = [];
  const html = {dataset: {}};
  const pixel = {'#101010': [16, 16, 16, 255], 'oklch(98% 0 0)': [250, 250, 250, 255]};
  const canvas = () => {
    const ctx = {fillRect() {}, getImageData: () => ({data: pixel[ctx.fillStyle]})};
    return {getContext: () => ctx};
  };
  const window = {
    location: {search: injected ? '' : '?token=t&doc=abcdef0123456789'},
    __ANTIGRAVITY_SIDECAR_SEARCH__: injected ? 'doc=abcdef0123456789' : undefined,
    URLSearchParams,
    document: {documentElement: html, createElement: canvas},
    scrollY: 0,
    scrollTo() {},
    setInterval() {},
    addEventListener: (type, fn) => { listeners[type] = fn; },
    SidecarHost: {mount: data => mounted.push(data), showError: m => mounted.push(m)},
    sidecar: {
      fetch: async (url, options) => {
        calls.push({url, ...options});
        return {ok: true, json: async () => ({version: 'v1', resolved: {title: 'T'}})};
      },
    },
  };
  window.window = window;
  for (const name of ['antigravity.js', 'watch.js']) {
    vm.runInNewContext(fs.readFileSync(path.join(SRC, 'host', name), 'utf8'), window);
  }
  await new Promise(resolve => setImmediate(resolve));

  assert.strictEqual(calls.length, 1);
  assert.strictEqual(calls[0].url, '/watch.json');
  assert.strictEqual(calls[0].method, 'POST');
  assert.strictEqual(calls[0].body, '{"doc":"abcdef0123456789"}');
  assert.deepStrictEqual(mounted, [{title: 'T'}]);

  const theme = cssVariables => listeners.message({data: {type: 'theme-change', payload: {cssVariables}}});
  assert.deepStrictEqual(html.dataset, {});
  theme({'--background': '#101010'});
  assert.deepStrictEqual(html.dataset, {theme: 'dark', host: 'antigravity'});
  theme({'--background': 'oklch(98% 0 0)'});
  assert.strictEqual(html.dataset.theme, 'light');
  listeners.message({data: {type: 'workspace-change', payload: {}}});
  assert.strictEqual(html.dataset.theme, 'light');
}

backend().then(() => pageScripts(false)).then(() => pageScripts(true)).then(() => console.log('ok'), err => {
  console.error(err);
  process.exit(1);
});
