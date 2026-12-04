// Copyright 2026 The explain developers
// SPDX-License-Identifier: MIT

// StatusChip: badge showing how far a claim can be trusted.

(function (global, factory) {
  'use strict';
  const deps = typeof module === 'object' && module.exports
      ? require('../dom.js')
      : global.ExplainUI;
  const api = factory(deps);
  if (typeof module === 'object' && module.exports) module.exports = api;
  else Object.assign(global.ExplainUI, api);
})(typeof globalThis !== 'undefined' ? globalThis : this, ({createContext}) => {

  const STATUS_LABELS = Object.freeze({
    verified: 'verified',
    unverified: 'not verified',
    review: 'look here',
  });

  function StatusChip(status, context) {
    if (!status || !Object.prototype.hasOwnProperty.call(STATUS_LABELS, status)) return null;
    const {h} = createContext(context);
    return h('span', {class: `ex-chip ${status}`}, STATUS_LABELS[status]);
  }

  return {STATUS_LABELS, StatusChip};
});
