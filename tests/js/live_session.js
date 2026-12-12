// Exercise the shared state stream and plan writes with controlled connection and reply ordering.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');

const streams = [], timers = [], posts = [];
const label = {}, notice = {};
class Stream {
  static CLOSED = 2;
  constructor() { streams.push(this); this.readyState = 0; }
  addEventListener(type, cb) { this[type] = cb; }
}
const tick = () => new Promise((done) => setImmediate(done));
const ctx = vm.createContext({
  EventSource: Stream, console,
  document: { querySelector: () => label, getElementById: () => notice },
  setInterval() {}, clearTimeout() {}, setTimeout(cb, ms) { timers.push({ cb, ms }); },
  fetch(url, opts) {
    if (url === '/api/icons') return new Promise(() => {});  // never resolves
    assert.equal(url, '/api/plan');
    const comps = JSON.parse(opts.body).comps;
    return new Promise((resolve) => posts.push({ comps, reply: (ok = true) => resolve({ ok, json: async () => ({ comps }) }) }));
  },
});
const code = fs.readFileSync(process.argv[2], 'utf8');
const { T, start, staleReason, drawKey, togglePin, firstPin, unpinTarget } =
  vm.runInContext(code + '\n;({ T, start, staleReason, drawKey, togglePin, firstPin, unpinTarget })', ctx);

(async () => {
  start(() => {});
  const first = streams[0];
  first.error();
  assert.match(label.textContent, /重试/);
  assert.equal(timers.length, 0);  // native reconnect
  const now = Date.now() / 1000;
  const snapshot = (cap, offset = 0) => ({ data: JSON.stringify({ api: 3, state: {
    ts: now + offset, capture: { tick_at: now + offset, ...cap }, view: { phase: 'planning' }, plan: ['a', 'lock:x'],
  } }) });
  first.state(snapshot({}));
  assert.equal(staleReason(T.state), null);
  const key = JSON.stringify(drawKey(T.state));
  first.state(snapshot({}, 5));
  assert.equal(JSON.stringify(drawKey(T.state)), key);
  assert.equal(T.state.capture.tick_at, now + 5);
  first.state(snapshot({ read_error: true }));
  assert.match(staleReason(T.state), /识别失败/);
  first.state(snapshot({}, -20));
  assert.match(staleReason(T.state), /没在更新/);
  first.readyState = Stream.CLOSED;
  first.error();
  first.error();
  assert.equal(timers.length, 1);
  timers[0].cb();
  const next = streams[1];
  next.open?.();
  assert.equal(T.connected, false);  // no fresh state yet
  next.state({ data: 'null' });
  assert.equal(T.connected, false);
  next.state(snapshot({}));
  assert.equal(staleReason(T.state), null);

  const writes = [togglePin('b'), togglePin('c'), firstPin('b')];
  for (const [i, expected] of [['a', 'b', 'lock:x'], ['a', 'b', 'c', 'lock:x'], ['b', 'a', 'c', 'lock:x']].entries()) {
    await tick();
    assert.equal(posts.length, i + 1);
    assert.deepEqual(posts[i].comps, expected);
    posts[i].reply();
  }
  assert.deepEqual(await Promise.all(writes), [true, true, true]);
  const remove = togglePin('a');
  await tick();
  posts[3].reply(false);
  assert.equal(await remove, false);
  assert.match(notice.textContent, /保存失败/);
  assert.deepEqual([...T.plan], ['b', 'a', 'c', 'lock:x']);
  await unpinTarget({ key: 'unknown' });
  assert.equal(posts.length, 4);  // an unrecognised target cannot silently remove the first pin
})().catch((e) => { console.error(e); process.exitCode = 1; });
