// Copyright 2026 The sidecar developers
// SPDX-License-Identifier: MIT

const {chromium} = require(process.env.PW_MODULE || 'playwright');
(async () => {
  const [,, url, theme, out, w, h] = process.argv;
  const browser = await chromium.launch({executablePath: process.env.PW_CHROME || undefined});
  const page = await browser.newPage({viewport: {width: +w, height: +h}, deviceScaleFactor: 1, colorScheme: theme});
  const errors = [];
  page.on('pageerror', e => errors.push(String(e)));
  page.on('console', m => { if (m.type() === 'error') errors.push(m.text()); });
  await page.goto(url);
  await page.waitForTimeout(300);
  await page.screenshot({path: out + '-top.png'});
  for (const id of process.argv.slice(7)) {
    const [fig, note] = id.split(':');
    await page.locator('#' + fig).scrollIntoViewIfNeeded();
    await page.evaluate(f => document.getElementById(f).scrollIntoView({block: 'start'}), fig);
    if (note) await page.locator('#' + fig + ' .sc-note').nth(+note - 1).click();
    await page.waitForTimeout(700);
    await page.screenshot({path: out + '-' + fig + (note ? '-n' + note : '') + '.png'});
    if (note) await page.keyboard.press('Escape');
  }
  console.log(JSON.stringify({errors}));
  await browser.close();
})();
