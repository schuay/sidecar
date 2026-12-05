// Copyright 2026 The sidecar developers
// SPDX-License-Identifier: MIT

// PathLabel: left-truncating repository path with emphasized basename.

(function (global, factory) {
  'use strict';
  const deps = typeof module === 'object' && module.exports
      ? require('../dom.js')
      : global.SidecarUI;
  const api = factory(deps);
  if (typeof module === 'object' && module.exports) module.exports = api;
  else Object.assign(global.SidecarUI, api);
})(typeof globalThis !== 'undefined' ? globalThis : this, ({createContext, pathParts}) => {

  function PathLabel(path, context) {
    const {h} = createContext(context);
    const [dir, base] = pathParts(path);
    // The container is rtl so that long paths truncate on the left; the text
    // itself stays ltr.
    return h('span', {class: 'sc-path', title: path},
             h('bdi', {dir: 'ltr'}, dir, h('b', {}, base)));
  }

  return {PathLabel};
});
