// Copyright 2026 The sidecar developers
// SPDX-License-Identifier: MIT

// Backend of the Antigravity plugin. Serves the viewer from static/ and the
// resolved documents that `sidecar open` wrote to the pages folder. It
// resolves and fetches nothing itself. `sidecar_sdk` and Node come with the
// host.

import {existsSync, readFileSync, readdirSync, statSync} from 'node:fs';
import {homedir} from 'node:os';
import {join} from 'node:path';
import {fileURLToPath} from 'node:url';
import {Response, SidecarApp} from 'sidecar_sdk';

const STATIC = fileURLToPath(new URL('static/', import.meta.url));
// pages_dir() in config.py.
const PAGES = join(homedir(), '.local', 'share', 'sidecar', 'pages');
// DOC_ID_RE in document/schema.py. Nothing else may reach a file name.
const DOC_ID = /^[a-z0-9]{8,24}$/;
const TYPES = {
  css: 'text/css; charset=utf-8',
  html: 'text/html; charset=utf-8',
  js: 'text/javascript; charset=utf-8',
};
// The policy of served pages (server/app.py) without frame-ancestors, since
// the host shows the page in a frame. The cross-origin isolation headers are
// left out for the same reason.
const HEADERS = {
  'Content-Security-Policy':
      "default-src 'none'; script-src 'self'; style-src 'self'; " +
      "connect-src 'self'; img-src 'self'; form-action 'none'; base-uri 'none'",
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'no-referrer',
  'Cache-Control': 'no-store',
};

const app = new SidecarApp();

// An install without vendor.js names, as arguments, where the machine may
// have the vendored libraries; the first path that exists is served.
const files = new Map(readdirSync(STATIC).map(name => [name, join(STATIC, name)]));
if (!files.has('vendor.js')) {
  const found = process.argv.slice(2).find(file => existsSync(file));
  if (found) files.set('vendor.js', found);
  else console.error('[sidecar] no vendored libraries found; diagrams will not render');
}

// Viewer files are read once, so that a reinstall cannot mix versions.
for (const [name, file] of files) {
  const body = readFileSync(file, 'utf8');
  const contentType = TYPES[name.split('.').pop()];
  const reply = () => new Response(body, {contentType, headers: HEADERS});
  app.api(name === 'index.html' ? '/' : `/static/${name}`, reply, 'GET');
}

// Returns the document and its change token, or the token alone. The SDK
// checks the host's token on POST, and reports a throw as {error}.
function page({doc}, withDocument) {
  try {
    if (typeof doc !== 'string' || !DOC_ID.test(doc)) throw new Error('bad id');
    const file = join(PAGES, `${doc}.json`);
    const stat = statSync(file);
    const reply = {version: `${stat.mtimeMs}-${stat.size}`};
    if (withDocument) reply.resolved = JSON.parse(readFileSync(file, 'utf8'));
    return reply;
  } catch {
    throw new Error('No such walkthrough. Run `sidecar open` on its document or address.');
  }
}

app.api('/watch-version', data => page(data, false));
app.api('/watch.json', data => page(data, true));

app.run();
