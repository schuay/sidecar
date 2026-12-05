// Copyright 2026 The sidecar developers
// SPDX-License-Identifier: MIT

// CommonJS entry point re-exporting all reusable UI elements and Walkthrough.

'use strict';

module.exports = Object.freeze({
  ...require('./dom.js'),
  ...require('./highlight.js'),
  ...require('./elements/chip.js'),
  ...require('./elements/path.js'),
  ...require('./elements/pane.js'),
  ...require('./elements/diagram.js'),
  ...require('./elements/figure.js'),
  ...require('./elements/change-map.js'),
  ...require('./elements/hero.js'),
  ...require('./elements/blocks.js'),
  ...require('./walkthrough.js'),
});
