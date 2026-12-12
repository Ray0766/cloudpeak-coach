'use strict';

// Shared by the full view (index.html + app.js) and the game strip (strip.html + strip.js): DOM helpers,
// portraits and icons (a name where no icon is cached), the state stream, the plan (pins and the in-game
// lock) and the fold that keeps a column inside the screen. Every piece of data from the API is put in
// the page with textContent or attributes - never innerHTML. The page does not take the server's
// sentences apart: the structured fields it needs come from the server (state.view, cloudpeak/view.py).

const SLOT3 = ['左', '中', '右'];
// What this page expects of the server (server.API): a server sending a smaller number with its state, or none, is an older
// running program than these pages (the pages are files on disk, the program a process started before they changed)
const PAGE_API = 4;
const LOCK_PREFIX = 'lock:';
const ICONS_EVERY_MS = 300000;  // the cached-icon list is fetched again this often (after an "icons sync")
// levelling labels in one wording: Blitz types (fast_9, roll_6), MetaTFT labels (Fast 9, Lvl 7), the server's (速 9)
const LEVELLING = {
  'fast 8': '速八', 'fast 9': '九五', 'fast 10': '速十', standard: '标准运营',
  'roll 5': '5 级 D 牌', 'roll 6': '6 级 D 牌', 'roll 7': '7 级 D 牌', 'lvl 5': '5 级 D 牌', 'lvl 6': '6 级 D 牌', 'lvl 7': '7 级 D 牌',
};
const VERB_TONE = { 'D牌': 'roll', '梭哈': 'allin', '慢搜': 'roll', '花钱': 'roll', '升级': 'level', '存钱': 'save' };

const T = {
  state: null,          // the last state from the server
  view: {},             // state.view
  connected: false,     // received a valid snapshot since the last disconnect
  plan: [],             // pins + at most one "lock:<key>"
  icons: { champions: new Set(), items: new Set(), augments: new Set(), armory_items: new Set() },
  iconsKey: '',
  names: {},
  costs: {},
  render: null,         // the page's render function (state) -> void
  api: null,            // the server's api number from its state (null: no state yet; 0: a state without one)
  apiGone: false,       // a route the page needs answered 404 without an answer of its own (the program lacks it)
};

function $(id) { return document.getElementById(id); }

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined && text !== null && text !== '') node.textContent = String(text);
  return node;
}

// append children (nodes or strings; null / false skipped); returns the parent
function add(parent, ...kids) {
  kids.flat().forEach((k) => {
    if (k === null || k === undefined || k === false || k === '') return;
    parent.appendChild(typeof k === 'string' || typeof k === 'number' ? document.createTextNode(String(k)) : k);
  });
  return parent;
}

function clear(node) { while (node.firstChild) node.removeChild(node.firstChild); }

function chip(text, cls, title) {
  const c = el('span', 'chip' + (cls ? ' ' + cls : ''), text);
  if (title) c.title = title;
  return c;
}

function btn(text, cls, onClick, title) {
  const b = el('button', 'btn' + (cls ? ' ' + cls : ''), text);
  b.type = 'button';
  if (title) b.title = title;
  if (onClick) b.addEventListener('click', onClick);
  return b;
}

// one line, cut with an ellipsis, the whole text in the tooltip (names and labels)
function line(text, cls) {
  const n = el('div', 'ell' + (cls ? ' ' + cls : ''), text);
  if (text) n.title = String(text);
  return n;
}

// a sentence: it wraps, never cut
function para(text, cls) { return el('div', 'para' + (cls ? ' ' + cls : ''), text); }

// The full view in a game keeps to one screen (no scrollbar; what does not fit folds to its title row, lowest
// priority first: fit() below, the steps in app.js and card.js) in a window 1800 - 2199 CSS px wide and at least
// 900 high, where the columns are in proportion to the window (the panel's own window on a 4K screen at 175 %:
// 2194 x 1130; a 1080p screen: 1920 x 1040, about 1920 x 945 in a maximised browser), and in one at least 2200 x 1250,
// with the second screen's columns (2560 x 1360). Wider than 2200 but under 1250 high (an ultrawide screen's
// maximised browser: about 2560 x 945) those columns and their text do not fit the height, and the page scrolls as
// it does in a smaller window (1600 x 900, a laptop, a tablet, a phone), where nothing folds: three columns of
// augment cards and a card beside them need 1800px, and below 900px the alternatives fold away. panel.css has the
// same query (its flow block: not all and ONE_SCREEN, hence the one condition in parentheses).
const ONE_SCREEN = '(((min-width: 1800px) and (max-width: 2199.98px) and (min-height: 900px)) or ((min-width: 2200px) and (min-height: 1250px)))';

function oneScreen() {
  if (typeof window === 'undefined' || !window.matchMedia) return true;  // no browser (the Node tests): the fold runs
  return window.matchMedia(ONE_SCREEN).matches;
}

function isNum(v) { return typeof v === 'number' && isFinite(v); }

function span(lo, hi) {
  if (!isNum(lo) && !isNum(hi)) return '';
  if (!isNum(hi) || lo === hi) return String(isNum(lo) ? lo : hi);
  if (!isNum(lo)) return String(hi);
  return lo + '–' + hi;
}

function pctSpan(p) {
  if (!p || !isNum(p[0])) return '';
  const f = (v) => (v < 0.01 ? '<1' : String(Math.round(v * 100)));
  const a = f(p[0]);
  const b = isNum(p[1]) ? f(p[1]) : a;
  return (a === b ? a : a + '–' + b) + '%';
}

function stars(n) { return n && n > 1 ? '★'.repeat(Math.min(n, 4)) : ''; }

function costClass(c) { return 'c' + Math.min(Math.max(c || 1, 1), 5); }  // 6/7-cost specials share the 5-cost colour

function uname(id) { return T.names[id] || id; }

function levelName(s) {
  if (s === undefined || s === null || s === '') return '';
  const pre = /^(\d)\s*(?:-\s*cost|费)\s+(.+)$/i.exec(String(s).trim());  // a sheet's "4-Cost 速8": 4 费 速八
  if (pre) return pre[1] + ' 费 ' + levelName(pre[2]);
  const k = String(s).trim().toLowerCase().replace(/[_\s]+/g, ' ').replace(/^速 ?(\d+)$/, 'fast $1');
  return LEVELLING[k] || String(s);
}

// "国风·霞·加里奥" -> "国风 · 霞 · 加里奥"; a champion whose own name has the dot (烈娜塔·戈拉斯克) stays one part
function spaced(name) {
  const s = name === undefined || name === null ? '' : String(name);
  if (!s.includes('·') || s.includes(' · ')) return s;
  const dotted = new Set(Object.values(T.names).filter((n) => String(n).includes('·')));
  const parts = s.split('·');
  const out = [];
  for (let i = 0; i < parts.length; i += 1) {
    if (i + 1 < parts.length && dotted.has(parts[i] + '·' + parts[i + 1])) {
      out.push(parts[i] + '·' + parts[i + 1]);
      i += 1;
    } else {
      out.push(parts[i]);
    }
  }
  return out.join(' · ');
}

function hasCJK(s) { return /[一-鿿]/.test(String(s || '')); }

// ------------------------------------------------------------ portraits and icons

function iconUrl(kind, id) { return '/api/icon/' + kind + '/' + encodeURIComponent(id); }

function hasIcon(kind, id) { return !!id && T.icons[kind] instanceof Set && T.icons[kind].has(id); }

// A champion: its portrait when cached (cost-coloured frame, name as tooltip), else the name text.
function face(id, name, opts) {
  const o = opts || {};
  const label = name || uname(id) || id || '?';
  const c = isNum(o.cost) ? o.cost : T.costs[id];
  const box = el('span', 'face' + (o.size ? ' s' + o.size : '') + (isNum(c) ? ' ' + costClass(c) : '') + (o.cls ? ' ' + o.cls : ''));
  box.title = o.title || label;
  if (hasIcon('champions', id)) {
    const img = el('img');
    img.src = iconUrl('champions', id);
    img.alt = label;
    box.appendChild(img);
  } else {
    box.classList.add('no-icon');
    box.appendChild(el('span', 'face-name', label));
  }
  return box;
}

// a portrait and the name next to it
function faceName(id, name, opts) {
  return add(el('span', 'fn'), face(id, name, opts), el('span', 'fn-name', name || uname(id)));
}

// An item or augment icon when cached, else its name (kind: 'items' | 'augments' | 'armory_items')
function ico(kind, id, name, opts) {
  const o = opts || {};
  const label = name || id || '?';
  if (hasIcon(kind, id)) {
    const img = el('img', 'ico' + (o.size ? ' s' + o.size : '') + (o.cls ? ' ' + o.cls : ''));
    img.src = iconUrl(kind, id);
    img.alt = label;
    img.title = o.title || label;
    return img;
  }
  const t = el('span', 'ico-name' + (o.cls ? ' ' + o.cls : ''), label);
  t.title = o.title || label;
  return t;
}

// An augment's tier (set data: silver / gold / prismatic, the game's 银色 / 金色 / 彩色) as the app's colour classes
// (app.css): tierFrame for its icon's frame, tierText for its name or tag; '' for anything else
const AUG_TIERS = ['silver', 'gold', 'prismatic'];
function tierFrame(t) { return AUG_TIERS.includes(t) ? ' tier-' + t : ''; }
function tierText(t) { return AUG_TIERS.includes(t) ? ' tier-text-' + t : ''; }

// A comp's tier (panel.tier_view: {tier, source, expert}): its letter as the card's head draws it (panel.css .cc-tier),
// the one the ranking uses (by statistics); TFT Academy's beside it when the two differ; where each comes from in the tooltip
// an augment's family across the rounds' versions, as cloudpeak/augments.py augment_family: the id without its trailing
// Plus / roman numeral (DA_HeroicGrabBagPlus and ...PlusPlus are one)
function augFamily(id) { return String(id || '').replace(/(?:Plus)+$|_?(?:IV|I{1,3})$/, ''); }

function compTier(tv) {
  if (!tv || !tv.tier) return null;
  const src = tv.source === 'metatft_avg' ? '按统计：MetaTFT 均名折成阵容表的档' : '按统计：Blitz 的档';
  const c = el('span', 'cc-tier comp-tier t-' + tv.tier, tv.tier + ' 级');
  c.title = tv.tier + ' 级（' + src + '）' + (tv.expert ? '；专家（TFT Academy）给 ' + tv.expert : '；专家（TFT Academy）没有这套') +
    '。推荐先按这个档排';
  const wrap = add(el('span', 'comp-tiers'), c);
  if (tv.expert && tv.expert !== tv.tier) wrap.appendChild(el('span', 'muted tier-expert', '专家 ' + tv.expert));
  return wrap;
}

// An augment's icon as the game's choice card shows it (app.css .aug-tile): the glyph in its tier's colours - silver,
// gold, prismatic, coloured by the server (augicon.py) - on a dark tile; ``imgCls`` the classes its img had (its size),
// ``opts`` {title, lazy, txtCls}; no cached icon: its name in its tier's colour, framed (txtCls: that span's own class)
function augTile(id, name, tier, imgCls, opts) {
  const o = opts || {};
  const label = name || id || '?';
  if (!hasIcon('augments', id)) {
    const t = el('span', (o.txtCls || 'ico-name') + tierFrame(tier) + tierText(tier), label);
    t.title = o.title || label;
    return t;
  }
  const tile = el('span', 'aug-tile' + (AUG_TIERS.includes(tier) ? ' tile-' + tier : ''));
  const img = el('img', imgCls || '');
  if (o.lazy) img.loading = 'lazy';
  img.src = iconUrl('augments', id) + '?tier=' + (AUG_TIERS.includes(tier) ? tier : 'plain');  // the glyph in its tier's colours (server augicon.py)
  img.alt = label;
  if (o.title !== false) img.title = o.title || label;
  tile.appendChild(img);
  return tile;
}

// an armory option: its armory icon, else the item's, else the name
function armoryIco(id, name, opts) { return ico(hasIcon('armory_items', id) ? 'armory_items' : 'items', id, name, opts); }

async function loadIcons() {
  try {
    const r = await fetch('/api/icons');
    if (!r.ok) return;
    const data = await r.json();
    const key = JSON.stringify(data);
    if (key === T.iconsKey) return;
    T.iconsKey = key;
    const next = {};
    Object.keys(T.icons).forEach((k) => { next[k] = new Set(Array.isArray(data[k]) ? data[k] : []); });
    T.icons = next;
    redraw();  // draw the portraits that just became available
  } catch (e) { /* the names stay; retried later */ }
}

// id -> Chinese name / cost from every block that carries them (the target block only has ids)
function collectNames(state) {
  const names = {};
  const costs = {};
  const put = (id, name, cost) => {
    if (!id) return;
    if (name && !names[id]) names[id] = name;
    if (isNum(cost) && !costs[id]) costs[id] = cost;
  };
  ((state.compcard || {}).units || []).forEach((u) => put(u.id, u.name, u.cost));
  ((state.comps || {}).ranked || []).forEach((c) => (c.units || []).forEach((u) => put(u.id, u.name, u.cost)));
  ((state.pool || {}).units || []).forEach((u) => put(u.id, u.name, u.cost));
  ((state.recommend || {}).comps || []).forEach((c) => (c.units || []).forEach((u) => put(u.id, u.name, u.cost)));
  ((state.scout || {}).players || []).forEach((p) => (p.units || []).forEach((u) => put(u.id, u.name, u.cost)));
  ((state.items || {}).carries || []).forEach((c) => put(c.unit, c.name, c.cost));
  T.names = names;
  T.costs = costs;
}

// ------------------------------------------------------------ phase and freshness

function phaseOf(state) {
  if (state?.live_enabled === false) return 'none';
  const v = (state || {}).view || {};
  return v.phase || ((state || {}).match ? 'planning' : 'none');
}

function inGame(phase) { return ['carousel', 'offer', 'armory', 'planning', 'combat'].includes(phase); }

// The data is stale: the stream is down, or (in a game) the screen is not being read. The advice on show
// is then old: the page says so and greys it out.
// The capture loop's last round (capture.tick_at, rounded down to 5 s by live) older than this: the loop
// is stuck (a hung read) while the stream itself still pings.
const STALL_S = 12;
const STALLED = '数据停了：截屏循环没在更新';

function staleReason(state) {
  if (!T.connected) return '数据停了：和面板的连接断了，重连中';
  const cap = (state || {}).capture || {};
  if (!inGame(phaseOf(state))) return null;
  if (cap.read_error) return '数据停了：截图或识别失败，正在重试';
  if (cap.window === false) return '数据停了：找不到游戏窗口';
  if (cap.visible === false) return '数据停了：游戏画面被挡住或最小化';
  if (cap.black === true) return '数据停了：游戏画面是黑的';
  if (isNum(cap.tick_at) && Date.now() / 1000 - cap.tick_at > STALL_S) return STALLED;
  return null;
}

// Since when the data is stopped for the reason on show (ms): for a stalled loop the loop's own last round
// (capture.tick_at), else the moment this page first got that reason; null when the page had it with the first
// state it drew (the panel was opened while the data was stopped). Forgotten once the data flows again.
const STALE = { reason: null, at: null, flowed: false };

function staleSince(state, reason) {
  if (!reason) {
    Object.assign(STALE, { reason: null, at: null, flowed: true });
    return null;
  }
  if (reason !== STALE.reason) Object.assign(STALE, { reason, at: STALE.flowed ? Date.now() : null });
  const cap = (state || {}).capture || {};
  return reason === STALLED && isNum(cap.tick_at) ? cap.tick_at * 1000 : STALE.at;
}

function clock(ms) {
  const d = new Date(ms);
  return [d.getHours(), d.getMinutes(), d.getSeconds()].map((n) => String(n).padStart(2, '0')).join(':');
}

// The full view's line over a game page whose data stopped: the reason as the strip says it (staleReason), since
// when, and that what is under it is the advice from before. Whole minutes: the line changes once a minute.
function staleLine(reason, since) {
  const mins = isNum(since) ? Math.floor((Date.now() - since) / 60000) : null;
  const when = isNum(since) ? clock(since) + ' 起' + (mins >= 1 ? '，已 ' + mins + ' 分钟' : '') : '打开面板时已经停了';
  return [reason, when, '下面是停之前的建议'].join(' · ');
}

// the state without the loop's heartbeat: what a page compares to know whether to draw again
function drawKey(state) {
  // Both timestamps advance on a heartbeat. Keep the original for stall detection and other timers.
  const { ts, capture, ...data } = state || {};
  if (capture) data.capture = { ...capture, tick_at: undefined };
  return data;
}

// ------------------------------------------------------------ plan: pins and the in-game lock

async function postJSON(url, body) {
  const r = await fetch(url, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) });
  let data = null;
  try { data = await r.json(); } catch (e) { data = null; }
  return { ok: r.ok, status: r.status, data: data || {} };
}

// The API replaces the whole list. Apply each click to the last confirmed plan, even if two clicks
// arrived before the first reply. A lock stays separate from the ordered pre-game pins.
let pendingPlan = Promise.resolve();
let noticeTimer;

function planNotice(text, transient = true) {
  const notice = $('plan-status');
  if (!notice) return;
  clearTimeout(noticeTimer);
  notice.textContent = text;
  notice.hidden = !text;
  if (text && transient) noticeTimer = setTimeout(() => { notice.hidden = true; }, 6000);
}

async function writePlan(change) {
  const next = change(T.plan);
  if (!next) return false;
  if (next.length === T.plan.length && next.every((x, i) => T.plan[i] === x)) return true;
  planNotice('正在保存阵容…', false);
  try {
    const r = await postJSON('/api/plan', { comps: next });
    if (!r.ok || !Array.isArray(r.data.comps)) {
      planNotice('阵容保存失败，' + (r.data.error || '请重试'));
      return false;
    }
    T.plan = r.data.comps;
    const complete = next.every((id) => T.plan.includes(id));
    planNotice(complete ? '' : '部分阵容已不在当前数据中，已按可用阵容更新');
    redraw();
    return complete;
  } catch (e) { planNotice('未收到保存结果，请在面板重新连接后核对阵容'); return false; }
}

function savePlan(change) {
  pendingPlan = pendingPlan.then(() => writePlan(change));
  return pendingPlan;
}

function planPins(plan = T.plan) { return plan.filter((x) => !String(x).startsWith(LOCK_PREFIX)); }

function firstPin(id) {
  return savePlan((plan) => planPins(plan).includes(id) ? [id, ...plan.filter((x) => x !== id)] : null);
}

// The plan holds the pre-game pins plus at most one "lock:<key>": the comp locked in this game (the server
// clears it when the next game starts). A lock replaces the old lock and never touches the pins.
function setTarget(key) { return savePlan((plan) => planPins(plan).concat([LOCK_PREFIX + key])); }

// unlock: an in-game lock goes (the first pin, else the suggestion, takes over); a pinned target is taken
// off the pins (its button says 取消置顶)
function unpinTarget(t) {
  if (t.lock === 'game') return savePlan(planPins);
  const ids = [t.key, t.id, t.blitz_id, t.metatft_id, t.academy_id].filter(Boolean);
  return savePlan((plan) => plan.filter((x) => !ids.includes(x)));
}

function togglePin(id, ids = [id]) {
  const matches = (x) => x === id || ids.includes(x);
  const remove = planPins().some(matches);
  return savePlan((plan) => remove ? plan.filter((x) => !matches(x)) :
    plan.some(matches) ? plan : [...planPins(plan), id, ...plan.filter((x) => x.startsWith(LOCK_PREFIX))]);
}

async function copyText(text, status) {
  try {
    await navigator.clipboard.writeText(text);
    status.textContent = '已复制，在客户端阵容规划里粘贴导入';
  } catch (e) {
    const area = document.createElement('textarea');
    area.value = text;
    document.body.appendChild(area);
    area.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch (err) { ok = false; }
    area.remove();
    status.textContent = ok ? '已复制' : '复制失败';
  }
}

// ------------------------------------------------------------ fold: one screen, no scrollbar

// a box whose content is taller than the box (widths are kept by ellipsis and fixed columns instead)
function overflowing(...boxes) {
  return boxes.some((b) => b && isNum(b.scrollHeight) && isNum(b.clientHeight) && b.scrollHeight > b.clientHeight + 1);
}

// Applies ``steps`` (lowest priority first) one at a time while any of ``boxes`` overflows; returns how
// many it took. A step folds a section to its title row, caps a list (+N) or drops a line.
function fit(boxes, steps) {
  let n = 0;
  while (n < steps.length && overflowing(...boxes)) {
    try { steps[n](); } catch (e) { console.error('fit', e); }
    n += 1;
  }
  return n;
}

// a box whose content is wider than the box (a one-line row that clips its overflow)
function overflowingX(box) {
  return !!box && isNum(box.scrollWidth) && isNum(box.clientWidth) && box.scrollWidth > box.clientWidth + 1;
}

// ``fit`` for one row's width: ``steps`` one at a time while the row is wider than its box
function fitX(box, steps) {
  let n = 0;
  while (n < steps.length && overflowingX(box)) {
    try { steps[n](); } catch (e) { console.error('fitX', e); }
    n += 1;
  }
  return n;
}

// A one-line list (class cap-row: nowrap, overflow hidden) wider than its box: its last items go (at least
// one stays; a child with class keep, a label, always stays) and a "+N" takes their place, their names in
// its tooltip. Returns how many went.
function capRow(row) {
  if (!overflowingX(row)) return 0;
  const items = Array.from(row.children).filter((c) => !c.classList.contains('keep') && !c.classList.contains('more-n'));
  const more = el('span', 'more-n more');
  row.appendChild(more);
  const gone = [];
  while (items.length > 1 && (gone.length === 0 || overflowingX(row))) {
    const it = items.pop();
    gone.unshift((it.tagName === 'BUTTON' ? it.textContent : it.title || it.textContent) || '');  // a button's title is what it does
    it.remove();
    more.textContent = '+' + gone.length;
  }
  more.title = gone.filter(Boolean).join('、');
  return gone.length;
}

function capRows(root) {
  if (root && root.querySelectorAll) root.querySelectorAll('.cap-row').forEach((r) => capRow(r));
}

// sections the viewer opened by hand stay open (the fold takes another one)
const opened = new Set();

// a block with a title row; folding hides the body, the title row stays (click: open / fold)
function section(name, title, right, cls) {
  const box = el('section', 'sec' + (cls ? ' ' + cls : ''));
  box.dataset.name = name;
  const head = el('div', 'sec-head');
  add(head, el('span', 'sec-title', title));
  if (right) add(head, typeof right === 'string' ? el('span', 'sec-right', right) : right);
  const fold = el('span', 'fold-tag', '已收起 · 点开');
  head.appendChild(fold);
  head.addEventListener('click', (ev) => {
    if (ev && ev.target && ev.target.tagName === 'BUTTON') return;
    if (!box.classList.contains('folded')) return;
    opened.add(name);
    redraw();
  });
  box.appendChild(head);
  const body = el('div', 'sec-body');
  box.appendChild(body);
  box.body = body;
  return box;
}

function foldSection(box) {
  if (!box || opened.has(box.dataset.name)) return false;
  box.classList.add('folded');
  return true;
}

// ------------------------------------------------------------ the state stream

function redraw() {
  if (!T.render || !T.state) return;
  try { T.render(T.state); } catch (e) { console.error('render', e); }
}

function onState(state) {
  T.state = state || {};
  T.view = T.state.view || {};
  if (typeof applyTheme === 'function' && T.state.ui_theme) applyTheme(T.state.ui_theme);  // the nav's theme switch (nav.js), every window
  collectNames(T.state);
  if (Array.isArray(T.state.plan)) T.plan = T.state.plan;
  redraw();
}

// The running program is older than these pages: its state says a smaller api number (or none), or a route the page
// needs is not there (FastAPI's own 404, {"detail": "Not Found"}; a route that is there and says no answers with its
// own error). The pages then say so in one red line under the bar (nav.js OLD_PROGRAM) instead of an HTTP 404.
function oldProgram() { return T.apiGone || (T.api !== null && T.api !== undefined && T.api < PAGE_API); }

function routeMissing(r, data) { return !!r && r.status === 404 && !(data && data.error); }

function noteRouteMissing() {
  if (T.apiGone) return;
  T.apiGone = true;
  redraw();
}

function connect() {
  const es = new EventSource('/api/events');
  let retry = false;
  function disconnected() {
    T.connected = false;
    if (!T.state) {
      const box = document.querySelector('.s-idle, #app .phase');
      if (box) box.textContent = '面板连接中断，正在重试…';
    }
    redraw();
  }
  es.addEventListener('state', (ev) => {
    let msg;
    try { msg = JSON.parse(ev.data); } catch (e) { disconnected(); return; }
    if (!msg || !msg.state || typeof msg.state !== 'object' || Array.isArray(msg.state)) { disconnected(); return; }
    T.connected = true;
    T.api = isNum(msg.api) ? msg.api : 0;
    onState(msg.state);
  });
  es.addEventListener('error', () => {
    disconnected();
    // Browser retries CONNECTING itself. A terminal error (e.g. panel still starting) needs a new stream.
    if (es.readyState === EventSource.CLOSED && !retry) {
      retry = true;
      setTimeout(connect, 3000);
    }
  });
}

function start(render) {
  T.render = render;
  // Every state already carries the plan. A slow icon cache must not hold up the first call.
  connect();
  loadIcons();
  setInterval(loadIcons, ICONS_EVERY_MS);
  setInterval(redraw, 3000);  // a stalled loop sends nothing: the stale check runs on its own (a page redraws only on a change)
}

// All catalog surfaces use the same vocabulary. A group is a changing roster, never a ranked end board.
const NICKNAMES = {
  '娑娜':'琴女 琴妈 sona', '萨勒芬妮':'萨勒芬妮 歌姬 粉毛 seraphine', '阿狸':'狐狸 狐狸精 ahri',
  '蒙多医生':'蒙多 mundo', '史密奇':'老鼠 史密奇 smeech', '崔丝塔娜':'小炮', '格雷福斯':'男枪',
  '格温':'剪刀妹', '凯尔':'天使', '蕾欧娜':'日女 曙光', '奇亚娜':'琪亚娜 元素女皇', '贾克斯':'武器 武器大师',
  '伊泽瑞尔':'ez 探险家', '拉克丝':'光辉', '崔斯特':'卡牌 卡牌大师 tf', '迦娜':'风女', '金克丝':'金克斯 暴走萝莉',
  '塔莉垭':'岩雀', '阿利斯塔':'牛头', '瑟提':'腕豪', '伊莉丝':'蜘蛛', '伊芙琳':'寡妇', '斯维因':'乌鸦',
  '李青':'盲僧 瞎子', '佛耶戈':'破败王', '孙悟空':'猴子 悟空', '弗拉基米尔':'吸血鬼', '吉格斯':'炸弹人',
  '卡蜜尔':'青钢影', '奈德丽':'豹女', '纳什男爵':'大龙 男爵', '莫德凯撒':'铁男', '薇恩':'vn 暗夜猎手',
  '内瑟斯':'狗头', '艾希':'寒冰', '厄运小姐':'女枪 mf', '雷克顿':'鳄鱼', '希瓦娜':'龙女', '塔里克':'宝石',
  '玛尔扎哈':'蚂蚱', '古拉加斯':'酒桶', '悠米':'猫咪 猫', '凯南':'凯南 电耗子', '扎克':'扎克 绿皮',
  '约里克':'掘墓', '卢锡安':'卢仙 圣枪游侠', '卡尔萨斯':'死歌', '厄斐琉斯':'月男', '努努和威朗普':'努努 雪人',
  '珠光护手':'法爆', '灭世者的死亡之帽':'帽子', '巨龙之爪':'龙牙', '蓝霸符':'蓝buff 蓝霸服', '朔极之矛':'青龙刀',
  '鬼索的狂暴之刃':'羊刀', '荆棘背心':'反甲', '狂徒铠甲':'狂徒', '石像鬼石板甲':'石像鬼 板甲',
  '大天使之杖':'大天使', '莫雷洛秘典':'鬼书', '海克斯科技枪刃':'科技枪', '最后的轻语':'轻语',
};
function queryKey(v) {
  return String(v || '').toLowerCase().replace(/[\s·/_#.-]/g, '').replace(/十七/g, '17').replace(/九五/g, '95');
}
function nameMatches(x, text) {
  const q = queryKey(text);
  const name = typeof x === 'string' ? x : x?.name;
  const id = typeof x === 'object' ? String(x?.id || '').replace(/^DA_(19_)?|19$/g, '') : '';
  return !!q && [name, id, ...(NICKNAMES[name] || '').split(' ')].some(s => queryKey(s).includes(q));
}
function matchComp(c, text) {
  const tags = [c.name, c.original, c.key, c.style, c.levelling, c.emblem?.name, ...(c.tags || []),
    ...(c.units || []), ...(c.traits || []), ...(c.variants || []).map(v => v.name)];
  return String(text || '').trim().split(/\s+/).filter(Boolean).every(t => tags.some(x => nameMatches(x, t)));
}
function catalogRows(d) {
  return (d?.trends || []).concat(d?.featured || [], d?.comps || [], d?.variants || [], d?.sheet || []);
}
function dataRevision(st) {
  const set = st?.set || {};
  return JSON.stringify([set.key, st?.live_enabled, set.sheets_updated, set.sheets_status, st?.sheets_sync?.revision,
    st?.rank_sync?.fetched_at, st?.blitz?.fetched_at, st?.recommend?.fetched_at, st?.collab_sync?.fetched_at]);
}
