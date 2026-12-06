// Headless Edge for the UI checks (fit_measure.js, fresh_probe.js): launched on a profile folder, driven with the
// Chrome DevTools Protocol over the browser's own WebSocket (no packages), and ended so that nothing of it stays.
'use strict';

const fs = require('fs');
const os = require('os');
const path = require('path');
const { spawn } = require('child_process');

function sleep(ms) { return new Promise((r) => setTimeout(r, ms)); }

// resolves once the process has ended, or after ms
function ended(proc, ms) {
  const gone = () => proc.exitCode !== null || proc.signalCode !== null;
  return Promise.race([new Promise((resolve) => { if (gone()) resolve(); else proc.once('exit', resolve); }), sleep(ms)]).then(gone);
}

// Edge on the profile folder `profile` (a new one in the temp folder without it). Returns the run: {proc, dir, url,
// cdp: null}; the caller keeps it so that shutdown(run) can end Edge however the run ends.
async function launch(edge, profile) {
  const dir = profile || fs.mkdtempSync(path.join(os.tmpdir(), 'fit-edge-'));
  // Edge's own temp files go into the profile folder too: with a new profile it leaves an empty "Importer_0_4 (N)"
  // folder and a cv_debug.log in the temp folder on every launch
  const tmp = path.join(dir, 'tmp');
  fs.mkdirSync(tmp, { recursive: true });
  const portFile = path.join(dir, 'DevToolsActivePort');
  const run = { proc: null, dir, url: null, cdp: null };
  // A start can come to nothing: while an Edge that is going away still holds the profile (a second launch on a
  // kept profile, on a busy machine), the new one hands it its command line and exits without a port. It is then
  // started again, three times in all.
  for (let attempt = 0; attempt < 3 && !run.url; attempt += 1) {
    fs.rmSync(portFile, { force: true });  // the port file of an earlier Edge on this profile is not this one's
    const proc = spawn(edge, ['--headless=new', '--remote-debugging-port=0', '--user-data-dir=' + dir, '--no-first-run', '--no-default-browser-check',
      '--disable-extensions', '--disable-sync', '--disable-background-networking', '--disable-component-update', '--mute-audio', 'about:blank'],
    { stdio: 'ignore', env: Object.assign({}, process.env, { TEMP: tmp, TMP: tmp }) });
    run.proc = proc;
    // Edge writes its port file while it starts: the file can be there and still held by Edge (the read fails with
    // EBUSY) or there and not yet written - it is read again until it has its two lines, for 20 s in all
    let lines = [];
    for (let i = 0; i < 200 && lines.length < 2 && proc.exitCode === null; i += 1) {
      try { lines = fs.readFileSync(portFile, 'utf8').split(/\r?\n/).filter(Boolean); } catch (e) { lines = []; }
      if (lines.length < 2) await sleep(100);
    }
    if (lines.length >= 2) {
      run.url = 'ws://127.0.0.1:' + lines[0] + lines[1];
    } else {
      if (!(await ended(proc, 0))) { proc.kill(); await ended(proc, 5000); }
      await sleep(500);
    }
  }
  if (!run.url) {
    await shutdown(run);
    throw new Error('Edge did not write its DevTools port to ' + portFile);
  }
  return run;
}

// The end of a run, good or bad: the browser is asked to close, its main process gets 5 s to exit (then it is
// killed, and is waited for), and the profile folder is removed - retried for 10 s while a child process that is
// still going away holds a file in it. Each run used to leave its profile (about 25 MB) in the temp folder for good.
// keep: the profile folder stays (the caller launches on it again, or removes it itself).
async function shutdown(run, keep) {
  if (!run) return true;
  if (run.cdp) await Promise.race([run.cdp.send('Browser.close').catch(() => {}), sleep(3000)]);
  const proc = run.proc;
  if (proc && !(await ended(proc, 5000))) {
    proc.kill();
    await ended(proc, 5000);
  }
  if (!run.dir || keep) return true;
  for (let i = 0; i < 50; i += 1) {
    try { fs.rmSync(run.dir, { recursive: true, force: true }); } catch (e) { /* a file still held */ }
    if (!fs.existsSync(run.dir)) return true;
    await sleep(200);
  }
  process.stderr.write('edge_cdp: could not remove the Edge profile folder ' + run.dir + '\n');
  return false;
}

class CDP {
  constructor(url) {
    this.ws = new WebSocket(url);
    this.id = 0;
    this.pending = new Map();
    this.listeners = [];
    this.ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data);
      if (msg.id && this.pending.has(msg.id)) {
        const { resolve, reject } = this.pending.get(msg.id);
        this.pending.delete(msg.id);
        if (msg.error) reject(new Error(msg.error.message)); else resolve(msg.result);
      } else if (msg.method) this.listeners.forEach((fn) => fn(msg));
    };
  }
  open() { return new Promise((resolve, reject) => { this.ws.onopen = resolve; this.ws.onerror = reject; }); }
  send(method, params, sessionId) {
    const id = ++this.id;
    this.ws.send(JSON.stringify({ id, method, params: params || {}, sessionId }));
    return new Promise((resolve, reject) => this.pending.set(id, { resolve, reject }));
  }
}

module.exports = { sleep, launch, shutdown, CDP };
