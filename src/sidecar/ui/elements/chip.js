// Copyright 2026 The sidecar developers
// SPDX-License-Identifier: MIT

// StatusChip: badge showing how far a claim can be trusted. EvidenceLink:
// link to the figure that backs a claim.

(function (global, factory) {
  'use strict';
  const deps = typeof module === 'object' && module.exports
      ? require('../dom.js')
      : global.SidecarUI;
  const api = factory(deps);
  if (typeof module === 'object' && module.exports) module.exports = api;
  else Object.assign(global.SidecarUI, api);
})(typeof globalThis !== 'undefined' ? globalThis : this, ({createContext}) => {

  const STATUS_LABELS = Object.freeze({
    verified: 'verified',
    unverified: 'not verified',
    review: 'look here',
  });

  function StatusChip(status, context) {
    if (!status || !Object.prototype.hasOwnProperty.call(STATUS_LABELS, status)) return null;
    const {h} = createContext(context);
    return h('span', {class: `sc-chip ${status}`}, STATUS_LABELS[status]);
  }

  // Links to the figure with id `target`. In a page that can focus a figure,
  // focuses it instead of following the link.
  function EvidenceLink(target, label, context) {
    if (!target) return null;
    const {h, onNavigate, focusTarget} = createContext(context);
    return h('a', {
      class: 'sc-see',
      href: `#${target}`,
      onclick: e => {
        if (onNavigate && e && typeof e.preventDefault === 'function') e.preventDefault();
        if (focusTarget) focusTarget(target);
        else if (onNavigate) onNavigate(target);
      },
    }, label);
  }

  return {STATUS_LABELS, StatusChip, EvidenceLink};
});
