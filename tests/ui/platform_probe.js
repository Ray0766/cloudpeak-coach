// Edge integration inside fit_check. All POSTs hit the isolated in-memory fixture or its scratch plan.
(async () => {
  const one = selector => document.querySelector(selector);
  const count = selector => document.querySelectorAll(selector).length;
  const wait = async test => {
    for (let i = 0; i < 125; i++) {
      if (test()) return;
      await new Promise(resolve => setTimeout(resolve, 30));
    }
    throw new Error('Timeout: ' + test + ' at ' + location.hash + ' ' + JSON.stringify([one('.h-modal.open')?.textContent.slice(0,130), T.plan, document.body.innerText.slice(-80)]));
  };
  const click = selector => {
    const button = one(selector);
    if (!button || button.disabled) throw new Error('Missing or disabled ' + selector);
    button.click();
  };
  const set = (selector, value, event = 'input') => {
    const input = one(selector);
    input.value = value;
    input.dispatchEvent(new Event(event, { bubbles: true }));
  };
  const mode = () => one('#app .mode-toggle').getAttribute('aria-checked');
  const state = async () => (await (await fetch('/api/state')).json()).state;
  if (mode() !== 'false') throw new Error('Not in data mode');
  click('#app .mode-toggle');
  if (!one('dialog[open] .mode-risk') || !one('.mode-actions button:first-child:focus')) throw new Error('Missing consent');
  click('.mode-actions button:first-child');
  await wait(() => !one('.mode-dialog'));
  if ((await state()).live_enabled !== false) throw new Error('Enabled on cancel');
  click('#app .mode-toggle');
  click('.mode-accept');
  await wait(() => one('.h-front') && mode() === 'true' && !one('#app .mode-toggle').disabled);
  if (!(await state()).live_enabled) throw new Error('Did not activate');
  click('#app .mode-toggle');
  await wait(() => one('.db-open') && mode() === 'false' && !one('#app .mode-toggle').disabled);
  if ((await state()).live_enabled !== false) throw new Error('Did not deactivate');
  set('.db-explore .app-search', 'no-such-composition-xyz');
  await wait(() => one('.db-empty'));
  click('.db-empty button');
  const grades = (await (await fetch('/api/home')).json());
  if (grades.comps.concat(grades.sheet).some(c => c.tier === 'S') && one('.db-grade').textContent !== 'S') {
    throw new Error('S-tier rows should be first');
  }
  set('.db-tools select:last-of-type', 'games', 'change');
  click('.db-row-actions button:first-child');
  click('.db-row:nth-child(2) .db-row-actions button:first-child');
  click('.db-selections .db-heading button');
  await wait(() => count('.db-compcol') === 2);
  click('.db-selections .db-heading button');
  click('.db-row-actions button:nth-child(2)');
  await wait(() => one('.db-side .db-pin'));
  click('.db-open');
  await wait(() => one('.h-modal:not([hidden])')?.textContent.includes('取消置顶'));
  document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}));
  click('.db-row-actions button:last-child');
  await wait(() => count('.tp-hex.occupied') > 0);
  const units = count('.tp-hex.occupied');
  click('.db-tabs a[href="#recipes"]');
  await wait(() => one('.rc-add'));
  click('.rc-add'); click('.rc-add');
  click('.rc-craft:not([hidden])');
  click('.rc-undo');
  await wait(() => one('.rc-craft:not([hidden])'));
  click('.db-tabs a[href="#traits"]');
  await wait(() => one('.db-trait-info .db-group button'));
  click('.db-trait-info .db-group button');
  await wait(() => one('.h-unit-layer:not([hidden])'));
  document.dispatchEvent(new KeyboardEvent('keydown', {key: 'Escape'}));
  click('.db-tabs a[href="#odds"]');
  await wait(() => one('.db-prob'));
  set('.db-params input', 3);
  await wait(() => one('.db-prob-value')?.textContent === '100.0%');
  set('.db-params input', 0);
  set('.db-params label:last-child input', 0);
  await wait(() => one('.db-prob-value')?.textContent === '0.0%');
  click('.db-tabs a[href="#"]');
  await wait(() => one('.db-side .db-pin'));
  click('.db-row-actions button:nth-child(2)');
  await wait(() => !one('.db-side .db-pin'));
  return { ok: true, units, live: (await state()).live_enabled, compare: count('.db-row-actions .db-checked') };
})()
