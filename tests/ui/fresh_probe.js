// Does a browser that keeps its profile run a changed script or style at its next load? (tests/ui/test_fresh.py)
// Usage: node fresh_probe.js <job.json>; job = {edge, base, pages: ['/', '/strip'], profile, read, edits: [[{path, append}], [..]]}.
// Headless Edge on the profile folder job.profile, kept from one launch to the next the way the strip window keeps
// data/strip-profile. `read` (an expression) is evaluated on each page once it has loaded:
//   first    - every page loaded once: its scripts and styles are now in the profile's cache
//   (edits[0] is appended to the files)
//   reload   - the last page reloaded (F5)
//   visit    - every page left and opened again
//   (Edge is closed, edits[1] is appended)
//   relaunch - a new Edge on the same profile, every page opened (the strip window at the next game)
// Prints one JSON line: {first, reload, visit, relaunch}, each {<page>: {read, static: [{url, status, cache}]}} -
// static: what each /static file of that load answered, cache = taken from the browser's cache without asking.
// The profile folder is removed at the end.
'use strict';

const fs = require('fs');
const { launch, shutdown, CDP } = require('./edge_cdp');

const job = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
let RUN = null;

async function browser() {
  RUN = await launch(job.edge, job.profile);
  const cdp = new CDP(RUN.url);
  RUN.cdp = cdp;
  await cdp.open();
  const { targetId } = await cdp.send('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true });
  const S = (m, p) => cdp.send(m, p, sessionId);
  await S('Page.enable');
  await S('Runtime.enable');
  await S('Network.enable');
  let seen = [];
  cdp.listeners.push((msg) => {
    if (msg.sessionId !== sessionId || msg.method !== 'Network.responseReceived') return;
    const r = msg.params.response;
    if (r.url.startsWith(job.base + '/static/')) seen.push({ url: r.url.slice(job.base.length), status: r.status, cache: !!r.fromDiskCache });
  });
  // start(): begins a load; resolves with what the page reads once its load event fired
  const load = async (start) => {
    seen = [];
    const loaded = new Promise((resolve) => {
      const fn = (msg) => { if (msg.method === 'Page.loadEventFired' && msg.sessionId === sessionId) { cdp.listeners = cdp.listeners.filter((x) => x !== fn); resolve(); } };
      cdp.listeners.push(fn);
    });
    await start();
    await loaded;
    const r = await S('Runtime.evaluate', { expression: job.read, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) throw new Error(JSON.stringify(r.exceptionDetails).slice(0, 400));
    return { read: r.result.value, static: seen };
  };
  const open = (page) => load(() => S('Page.navigate', { url: job.base + page }));
  const leave = () => load(() => S('Page.navigate', { url: 'about:blank' }));
  return { open, leave, reload: () => load(() => S('Page.reload')) };
}

function edit(round) {
  for (const e of round || []) fs.appendFileSync(e.path, e.append);
}

(async () => {
  const out = { first: {}, reload: {}, visit: {}, relaunch: {} };
  let b = await browser();
  for (const page of job.pages) out.first[page] = await b.open(page);
  edit(job.edits[0]);
  out.reload[job.pages[job.pages.length - 1]] = await b.reload();
  for (const page of job.pages) {
    await b.leave();
    out.visit[page] = await b.open(page);
  }
  await shutdown(RUN, true);
  edit(job.edits[1]);
  b = await browser();
  for (const page of job.pages) out.relaunch[page] = await b.open(page);
  await shutdown(RUN);
  process.stdout.write(JSON.stringify(out) + '\n');
  setTimeout(() => process.exit(0), 200);
})().catch(async (e) => {
  process.stderr.write(String(e && e.stack || e) + '\n');
  await shutdown(RUN).catch(() => {});
  process.exit(1);
});
