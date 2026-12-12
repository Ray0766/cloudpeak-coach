// Runs the panel's scripts (cloudpeak/web/core.js + card.js + nav.js + comptable.js + home.js + app.js, or + strip.js)
// in a vm with a small DOM, renders panel states through onState and reports what was drawn; then plays clicks (lock,
// unlock, 看卡, 回到目标, copy, a pinned comp, 置顶, the nav, the 阵容表 and its rows), keys (/), typing, or the next state
// (a step's ``next``: the game moving on) and reports what was posted.
// Usage: node panel_render.js <web dir> <input.json>; input = {page: 'full'|'strip', states: {name: state},
// icons: {kind: [id]}, cards: {key: card}, card_errors: {key: error}, sheets, home (/api/home),
// clicks: [{state, plan, within, text | cls + has, nth, type, keydown, rail (a button of the strip's rail), then: {...},
// more: [{... | next: state name}]}], hash (the full view's address: location.hash), api (the server's api number),
// gone (routes the running program lacks: FastAPI's own 404), pages ({route: /api/pages/<route>, unit: {id: /api/pages/unit}}:
// the content pages' script loads too, its #/units drawn when the hash names it),
// query (the page's location.search, the strip window's "?fit=1"), window: [innerWidth, innerHeight],
// row_px (the width of the strip's first row: see Node.scrollWidth)}.
// Prints one JSON line.
'use strict';

const fs = require('fs');
const path = require('path');
const vm = require('vm');

class ClassList {
  constructor(node) { this.node = node; }
  _get() { return this.node.className.split(/\s+/).filter(Boolean); }
  add(...cs) { const l = this._get(); cs.forEach((c) => { if (!l.includes(c)) l.push(c); }); this.node.className = l.join(' '); }
  remove(...cs) { this.node.className = this._get().filter((x) => !cs.includes(x)).join(' '); }
  toggle(c, on) { if (on === undefined ? !this.contains(c) : on) this.add(c); else this.remove(c); }
  contains(c) { return this._get().includes(c); }
}

let ROOT = null;
const docHandlers = {};

class Node {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.parentNode = null;
    this.className = '';
    this.classList = new ClassList(this);
    this.dataset = {};
    this.style = { setProperty() {} };
    this.title = '';
    this.hidden = false;
    this.handlers = {};
    this._text = '';
  }
  get firstChild() { return this.children[0] || null; }
  get lastChild() { return this.children[this.children.length - 1] || null; }
  get nextSibling() { const p = this.parentNode; return p ? p.children[p.children.indexOf(this) + 1] || null : null; }
  get isConnected() { let n = this; while (n.parentNode) n = n.parentNode; return n === ROOT; }
  appendChild(c) { if (c.parentNode) c.parentNode.removeChild(c); this.children.push(c); c.parentNode = this; return c; }
  insertBefore(c, ref) {
    if (c.parentNode) c.parentNode.removeChild(c);
    const i = this.children.indexOf(ref);
    this.children.splice(i < 0 ? this.children.length : i, 0, c);
    c.parentNode = this;
    return c;
  }
  replaceChild(c, old) { const i = this.children.indexOf(old); if (c.parentNode) c.parentNode.removeChild(c); this.children[i] = c; c.parentNode = this; old.parentNode = null; return old; }
  removeChild(c) { this.children = this.children.filter((x) => x !== c); c.parentNode = null; return c; }
  remove() { if (this.parentNode) this.parentNode.removeChild(this); }
  addEventListener(name, fn) { (this.handlers[name] = this.handlers[name] || []).push(fn); }
  setAttribute(k, v) { this[k] = v; }
  // no layout here, except a made-up one for the strip's rail (the page reports where its controls are):
  // side by side from x = 400, each 50 x 30 with 4 between
  getBoundingClientRect() {
    const p = this.parentNode;
    const i = p && p.id === 'strip-rail' ? p.children.indexOf(this) : -1;
    return i < 0 ? { left: 0, top: 0, right: 0, bottom: 0 } : { left: 400 + i * 54, top: 1, right: 450 + i * 54, bottom: 31 };
  }
  // ... and, when the input gives the width of the strip's first row (row_px), a made-up one for the row that
  // holds the readings note (.s-read): every child is as wide as its text (textPx) and none gives way, 8 px
  // between them, so the row overflows by what does not fit in row_px; nothing else is ever cut
  // (the same for the row that holds the carousel's / armory's 给 … (.give))
  get scrollWidth() {
    if (!Number.isFinite(input.row_px)) return undefined;
    const kids = this.children.some((c) => c.classList.contains('s-read') || c.classList.contains('give')) ? this.children : null;
    return kids ? kids.reduce((w, c) => w + textPx(c), 8 * (kids.length - 1)) : textPx(this);
  }
  get clientWidth() {
    if (!Number.isFinite(input.row_px)) return undefined;
    return this.children.some((c) => c.classList.contains('s-read') || c.classList.contains('give')) ? input.row_px : textPx(this);
  }
  select() {}
  get textContent() { return this._text + this.children.map((c) => c.textContent).join(''); }
  set textContent(v) { this._text = String(v); this.children.forEach((c) => { c.parentNode = null; }); this.children = []; }
  click() {
    const ev = { target: this, defaultPrevented: false, preventDefault() { this.defaultPrevented = true; } };
    let n = this;
    while (n) { (n.handlers.click || []).forEach((fn) => fn(ev)); n = n.parentNode; }
    (docHandlers.click || []).forEach((fn) => fn(ev));
    // a link to a page of the full view (#comps, #/units ...) goes there unless a handler kept it: the address and the
    // hashchange the pages follow
    if (this.tagName === 'A' && String(this.href || '').startsWith('#') && !ev.defaultPrevented && win.location) {
      win.location.hash = this.href === '#' ? '' : this.href;
      win.dispatchEvent({ type: 'hashchange' });
    }
  }
  _all(out = []) { this.children.forEach((c) => { out.push(c); c._all(out); }); return out; }
  _match(sel) {
    if (sel.startsWith('.')) return this.classList.contains(sel.slice(1));
    const m = /^\[data-name="(.*)"\]$/.exec(sel);
    if (m) return this.dataset.name === m[1];
    return this.tagName === sel.toUpperCase();
  }
  querySelectorAll(sel) { return this._all().filter((n) => n._match(sel)); }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

// a node's made-up width: 14 px a full-width character, 7 a Latin one, 16 of padding
const textPx = (n) => Array.from(n.textContent).reduce((w, c) => w + (c.charCodeAt(0) < 128 ? 7 : 14), 16);

const webDir = process.argv[2];
const input = JSON.parse(fs.readFileSync(process.argv[3], 'utf8'));
const page = input.page || 'full';
const byId = {};
const fetched = [];
const posts = [];
const copied = [];
const errors = [];
const body = new Node('body');
ROOT = body;
const document = {
  body,
  getElementById(id) {
    if (!byId[id]) { byId[id] = new Node('div'); byId[id].id = id; body.appendChild(byId[id]); }
    return byId[id];
  },
  createElement(tag) { return new Node(tag); },
  createTextNode(text) { const n = new Node('#text'); n._text = String(text); return n; },
  addEventListener(name, fn) { (docHandlers[name] = docHandlers[name] || []).push(fn); },
  execCommand() { return true; },
};
const reply = (data, status) => Promise.resolve({ ok: status === 200, status, json: async () => data });
let plan = (input.plan || []).slice();
function fetch(url, opts) {
  fetched.push(url);
  // a route the running program does not have (an older program than the page): FastAPI's own 404
  if ((input.gone || []).includes(url.split('?')[0])) return reply({ detail: 'Not Found' }, 404);
  if (opts && opts.method === 'POST') {
    const b = JSON.parse(opts.body);
    posts.push({ url, body: b });
    if (url === '/api/plan') { plan = b.comps; return reply({ comps: b.comps }, 200); }
    // a board saved or dropped (layouts.py): the card as the program would answer it (input.layout_reply[key])
    if (url === '/api/layout') return reply({ ok: true, key: b.key, card: (input.layout_reply || {})[b.key] || null }, 200);
    return reply({ ok: true }, 200);
  }
  if (url === '/api/icons') return reply(input.icons || {}, 200);
  if (input.pages && /^\/api\/pages\/[a-z]+$/.test(url)) return input.pages[url.slice(11)] ? reply(input.pages[url.slice(11)], 200) : reply({ error: '没有数据' }, 404);
  if (input.pages && url.startsWith('/api/pages/unit?id=')) {
    const u = (input.pages.unit || {})[decodeURIComponent(url.slice('/api/pages/unit?id='.length))];
    return u ? reply(u, 200) : reply({ error: '没有这个弈子' }, 404);
  }
  if (url === '/api/plan') return reply({ comps: plan }, 200);
  if (url === '/api/sheets') return input.sheets ? reply(input.sheets, 200) : reply({ error: '没有榜单' }, 404);
  if (url === '/api/home') return input.home ? reply(input.home, 200) : reply({ error: '没有数据' }, 404);
  if (url.startsWith('/api/compcard?key=')) {
    const key = decodeURIComponent(url.slice('/api/compcard?key='.length));
    if (input.card_errors && input.card_errors[key]) return reply({ error: input.card_errors[key] }, 500);
    return input.cards && input.cards[key] ? reply(input.cards[key], 200) : reply({ error: 'none' }, 404);
  }
  return reply({}, 404);
}
class EventSource { addEventListener() {} }
const quiet = { ...console, log: () => {}, error: (...a) => errors.push(a.map((x) => String(x && x.stack || x)).join(' ')) };
let scrolls = 0;  // window.scrollTo calls (a new layout starts at the page's top); the full view's window has nothing else here
const win = { scrollTo: () => { scrolls += 1; } };
const winHandlers = {};
const globals = { document, fetch, EventSource, console: quiet, setTimeout, clearTimeout, setInterval: () => 0, clearInterval,
  navigator: { clipboard: { writeText: async (t) => { copied.push(t); } } }, window: win };
win.addEventListener = (name, fn) => { (winHandlers[name] = winHandlers[name] || []).push(fn); };
if (page === 'strip') {  // the strip reads its query and its window's size, and listens for a resize
  document.documentElement = new Node('html');
  const byIdAll = document.getElementById;
  document.getElementById = (id) => (id === 'pnav' ? null : byIdAll.call(document, id));  // strip.html has no content pages' bar
  if (input.window) [win.innerWidth, win.innerHeight] = input.window;
  Object.assign(globals, { location: { search: input.query || '' }, URLSearchParams });
} else {  // the full view: its address (a page of the nav: #comps, #cards, #/units ...), the hashchange the pages follow
  win.location = { hash: input.hash || '', pathname: '/', search: '' };
  win.history = { pushState: (a, b, url) => { win.location.hash = String(url).startsWith('#') ? url : ''; },
    replaceState: (a, b, url) => { win.location.hash = String(url).startsWith('#') ? url : ''; } };
  win.dispatchEvent = (ev) => { (winHandlers[ev.type] || []).forEach((fn) => fn(ev)); return true; };
  globals.HashChangeEvent = class { constructor(type) { this.type = type; } };
  document.documentElement = new Node('html');  // the content pages mark it (html.pg-on)
  globals.CSS = { escape: (s) => String(s) };
}
const ctx = vm.createContext(globals);
const files = page === 'strip' ? ['core.js', 'card.js', 'nav.js', 'strip.js'] : ['core.js', 'card.js', 'nav.js', 'comptable.js', 'prep.js', 'hub.js', 'home.js', 'app.js'].concat(input.pages ? ['pages.js'] : []);
const src = files.map((f) => fs.readFileSync(path.join(webDir, f), 'utf8')).join('\n;\n') +
  '\n;globalThis.__t = { onState, T, getCard: () => (typeof cardView === "undefined" ? null : cardView), reset: () => { if (typeof cardView !== "undefined") cardView = null; if (typeof closeCompTable === "function") closeCompTable(); } };';
vm.runInContext(src, ctx, { filename: files.join('+') });
const H = ctx.__t;
H.T.connected = true;  // the stream is up (the states are handed to onState directly)
if (input.api !== undefined) H.T.api = input.api;  // the api number the server's state said (an older program: smaller)

const tick = () => new Promise((r) => setImmediate(r));
const rootEl = () => document.getElementById(page === 'strip' ? 'strip' : 'app');
const has = (n, c) => n.classList.contains(c);
// what shows: hidden nodes and the fold tag of a section that is not folded (CSS hides it) left out
const visible = (n) => (n.hidden || has(n, 'hidden') || (has(n, 'fold-tag') && !(n.parentNode && n.parentNode.parentNode && has(n.parentNode.parentNode, 'folded'))) ? ''
  : n._text + n.children.map(visible).join(''));
const titles = (n, out = []) => { if (n.hidden) return out; if (n.title) out.push(n.title); n.children.forEach((c) => titles(c, out)); return out; };
const texts = (n) => n ? n.textContent : null;

function report() {
  const root = rootEl();
  const all = root._all();
  const card = root.querySelector('.ccard');
  const imgs = all.filter((n) => n.tagName === 'IMG');
  const buttons = (within) => (within ? within.querySelectorAll('BUTTON') : []).map((b) => b.textContent);
  return {
    mode: body.className,
    html: page === 'strip' ? document.documentElement.className : null,
    frame: page === 'strip' ? (({ width, height, transform }) => ({ width, height, transform }))(document.getElementById('strip-frame').style) : null,
    // the strip's rail (outside the strip's own box): its controls, and whether it is shown at all
    rail: page === 'strip' ? document.getElementById('strip-rail').children.map((b) => ({ tag: b.tagName, text: b.textContent, ctl: b.dataset.ctl || null,
      key: b.dataset.key || null, cls: b.className, title: b.title })) : null,
    no_rail: page === 'strip' ? has(document.getElementById('strip-frame'), 'no-rail') : null,
    name_chips: root.querySelectorAll('.s-name').flatMap((n) => n.querySelectorAll('.chip').map(texts)),
    // the strip's readings note: its text, and whether it is in the first row or a line of its own under it
    read_note: (() => {
      const n = root.querySelector('.s-read');
      return n ? { text: n.textContent, title: n.title, own: n.parentNode === root && has(n, 'own'), after: root.children.indexOf(n),
        row: n.parentNode === root ? null : n.parentNode.className } : null;
    })(),
    text: visible(root),
    titles: titles(root).join('\n'),
    portraits: [...new Set(imgs.filter((n) => String(n.src).startsWith('/api/icon/champions/')).map((n) => decodeURIComponent(n.src.split('/').pop())))].sort(),
    name_fallbacks: all.filter((n) => has(n, 'no-icon')).map((n) => n.textContent),
    buttons: all.filter((n) => n.tagName === 'BUTTON').length,
    card: card ? {
      name: texts(card.querySelector('.cc-name')) || texts((card.querySelector('.s-name') || card).querySelector('.ell')),
      hexes: card.querySelectorAll('.hex-cell').length,
      filled: card.querySelectorAll('.filled').length,
      // 转职 on the board: the badges on the hexes (their tooltips), the board column's emb-miss-N marks, the carries' badges
      hex_emb: card.querySelectorAll('.hex-emb').map((n) => n.title),
      board_marks: (() => { const b = card.querySelector('.cc-board'); return b ? b.className.split(' ').filter((c) => c.startsWith('emb-miss-')) : []; })(),
      carry_emb: card.querySelectorAll('.cc-emb-badge').map((n) => ({ cls: n.className, title: n.title })),
      unplaced: card.querySelectorAll('.up-unit').length,
      hex_names: card.querySelectorAll('.hex-name').map((n) => ({ cls: n.className, text: n.textContent })),
      // the names on the portraits (card.js hexLabel), with the cell they are on (its classes) and the cell's tooltip
      hex_nms: card.querySelectorAll('.hex-nm').map((n) => ({ cls: n.className, text: n.textContent, cell: n.parentNode.className, title: n.parentNode.title })),
      // 其他配法 (card.js variantRows): each row's text and whether it opens a card
      variants: card.querySelectorAll('.var-row').map((n) => ({ text: texts(n), pick: has(n, 'pick') })),
      hex_tags: card.querySelectorAll('.hex-tag').map((n) => n.textContent),
      sections: card.querySelectorAll('.cc-sec').map((n) => n.dataset.name),
      head_buttons: buttons(card.querySelector('.cc-head')).filter(Boolean),  // the copy icon has no text
      head_chips: card.querySelectorAll('.cc-chips').flatMap((c) => c.querySelectorAll('.chip').map(texts)),
      // the line about the target under the card's head, and its buttons (none: the comp it names is in the alternatives)
      status: (() => { const n = card.querySelector('.status'); return n ? { text: texts(n), buttons: buttons(n) } : null; })(),
      gear_line: texts(card.querySelector('.gear-line')),  // the item moves in words, under the line about the target
      copy: !!card.querySelector('.cc-copy'),
      tier: texts(card.querySelector('.cc-tier')),
      augs: card.querySelectorAll('.cc-aug').map((n) => n['aria-label']),
      traits: card.querySelectorAll('.cc-trait').map((n) => n.className.replace('cc-trait ', '') + ' ' + n.title),
      builds: card.querySelectorAll('.cc-build-items').map((g) => g.querySelectorAll('.cc-build-row').map((r) => r.children.length)),
      // 光装推荐 (card.js radiantBlock): its head, the table's rows (6 cells, the header first), its tooltip, the items'
      // tooltips, the portraits that open the unit's tables, how many blocks
      special: (() => {
        const s = card.querySelectorAll('.cc-special');
        if (!s.length) return null;
        const g = s[0].querySelector('.cc-rad-grid');
        const cells = g ? g.children.map(texts) : [];
        const rows = [];
        for (let i = 0; i < cells.length; i += 6) rows.push(cells.slice(i, i + 6));
        return { head: texts(s[0].querySelector('.cc-rad-head')), rows, title: s[0].title, tips: s[0].querySelectorAll('.cc-rad-item').map((n) => n.title),
                 links: s[0].querySelectorAll('.unit-link').length, n: s.length };
      })(),
      // a main tank's build by his statistics (card.js tankNote): each note's rows, its last line, its tooltip, the guide's
      // icons; the portraits of the builds shown, their tooltips
      tank: card.querySelectorAll('.cc-tanknote').map((n) => ({ rows: n.querySelectorAll('.cc-tank-row').map(texts), foot: texts(n.querySelector('.cc-tank-foot')),
        title: n.title, icons: n.querySelectorAll('.cc-tank-ico').length })),
      build_faces: card.querySelectorAll('.cc-build-face').map((n) => n.title),
      // the items the comp's effect rules left out of a build (card.js droppedNote): each note's rows and tooltip
      dropped: card.querySelectorAll('.cc-dropped').map((n) => ({ rows: n.querySelectorAll('.cc-drop-row').map(texts), title: n.title })),
      // an augment's tier on the card: the classes of the augment row's icons (the frame) and of the text-only ones
      aug_classes: card.querySelectorAll('.cc-aug').map((n) => n.children[0].className),
      // 转职 and 要解锁 (their sections' lines), and the 转职 status chips
      emblem: (() => { const s = card.querySelector('[data-name="card-emblem"]'); return s ? s.querySelectorAll('.para').map(texts).concat(s.querySelectorAll('.emb-need-head').map(texts)) : null; })(),
      emblem_status: card.querySelectorAll('.emb-need-st').map((n) => ({ text: texts(n), cls: n.className })),
      unlock: (() => { const s = card.querySelector('[data-name="card-unlock"]'); return s ? s.querySelectorAll('.unlock-row').map((r) => r.children.map(texts)) : null; })(),
      // 升级补人 (its rows and notes, as text) and the units a level past the final board adds on the board (their tooltips)
      levelup: (() => { const s = card.querySelector('[data-name="card-levelup"]'); return s ? s.querySelectorAll('.lvup-row').map(texts).concat(s.querySelectorAll('.lvup-note').map(texts)) : null; })(),
      added: card.querySelectorAll('.added').map((n) => n.title),
      switch: texts(card.querySelector('.cc-phase')),
      levels: card.querySelectorAll('.cc-lv').map(texts),
      planner_note: (() => { const b = card.querySelector('.cc-copy'); return b && b.title.includes('\n') ? b.title.split('\n').slice(1).join('\n') : null; })(),  // the import warning: in the copy icon's tooltip
      alt: has(card, 'view-alt'),
    } : null,
    alt_rows: root.querySelectorAll('.alt').map((a) => buttons(a)),
    alt_tags: root.querySelectorAll('.why-tag').map((n) => ({ text: texts(n), cls: n.className, title: n.title })),
    items_block: !!root.querySelector('[data-name="items"]'),  // the 按你的装备 block (gone)
    // the game page's columns: the blocks of each, top to bottom (their data-name), and the folded ones
    columns: ['left', 'mid', 'right'].reduce((o, c) => { const col = root.querySelector('.' + c); o[c] = col ? col.querySelectorAll('SECTION').filter((n) => n.dataset.name && !n.dataset.name.startsWith('card-')).map((n) => n.dataset.name) : null; return o; }, {}),
    // the left column's 装备 block (view.actions_gear): each line's kind and text, the +N line
    gear_block: (() => {
      const p = root.querySelector('[data-name="gear"]');
      return p ? { lines: p.querySelectorAll('.gear-act').map((n) => ({ cls: n.className, text: texts(n) })), more: texts(p.querySelector('.gear-more')),
        more_title: (p.querySelector('.gear-more') || {}).title || null, buttons: buttons(p) } : null;
    })(),
    emblems: (() => { const p = root.querySelector('[data-name="emblems"]'); return p ? p.querySelectorAll('.emb-row').map(texts) : null; })(),
    ladder: (() => { const p = root.querySelector('[data-name="ladder"]'); return p ? { title: texts(p.querySelector('.sec-title')), lines: p.querySelectorAll('.para').map(texts), buttons: buttons(p) } : null; })(),
    uses_line: texts(root.querySelector('.uses-line')),
    offer_turns: root.querySelectorAll('.acard').map((c) => texts(c.querySelector('.turn'))),
    // each offer card's augment tier: the classes of its icon (or its name in its place) and of its name
    offer_tiers: root.querySelectorAll('.acard').map((c) => { const n = c.querySelector('.a-name'); return n ? n.children.slice(0, 2).map((x) => x.className) : null; }),
    // the augment tiles anywhere on the page (core.js augTile): the tile's class and its icon's
    aug_tiles: all.filter((n) => has(n, 'aug-tile')).map((n) => n.className + ' > ' + (n.children[0] || {}).className),
    aug_srcs: all.filter((n) => has(n, 'aug-tile')).map((n) => String((n.children[0] || {}).src || '')),  // the icon each asks for
    // the left column's 要解锁 block: each row's parts
    unlock_block: (() => { const p = root.querySelector('[data-name="unlocks"]'); return p ? p.querySelectorAll('.unlock-row').map((r) => r.children.map(texts)) : null; })(),
    // the content pages (#pages, pages.js): 弈子's rows (name, 推荐光装 / 推荐神器: text and tooltip), its head, the opened
    // unit's 推荐光装 / 推荐神器 line
    pages: input.pages ? (() => {
      const pg = document.getElementById('pages');
      const cell = (r, cls) => { const c = r.querySelector('.' + cls); return c ? { text: texts(c), title: c.title, label: c.dataset.label } : null; };
      const head = pg.querySelectorAll('.pg-urow').find((r) => has(r, 'head'));
      return {
        head: head ? head.children.map(texts) : null,
        rows: pg.querySelectorAll('.pg-urow').filter((r) => has(r, 'body')).map((r) => ({ name: texts(r.querySelector('B')), radiant: cell(r, 'a-radiant'), artifact: cell(r, 'a-artifact'),
          rec_label: (r.querySelector('.a-rec') || { dataset: {} }).dataset.label })),
        specials: pg.querySelectorAll('.pg-special').map((n) => ({ text: texts(n), title: n.title })),
        tiles: pg.querySelectorAll('.pg-tile').map((t) => t.children.map((c) => c.className)),  // 强化评级: an augment's icon and name classes
      };
    })() : null,
    offer_ladder: root.querySelectorAll('.acard').map((c) => (c.querySelector('.a-ladder') ? c.querySelector('.a-ladder').querySelectorAll('.para').map(texts) : null)),
    table: tableReport(body.querySelector('.ct-ov')),  // the 阵容表's layer (a child of body)
    fit_line: texts(root.querySelector('.fit-line')),  // another comp's card in a game: 这局：...
    // the content pages' bar (#pnav, nav.js): where the game stands, as the home page's bar says it
    // the theme: html[data-theme] (nav.js applyTheme, from state.ui_theme or the switch), the switch's buttons (* = on)
    theme: document.documentElement ? document.documentElement.dataset.theme || null : null,
    theme_opts: root.querySelectorAll('.theme-opt').map((b) => b.textContent + (has(b, 'on') ? '*' : '')),  // the page's own bar
    pnav_where: page === 'strip' ? null : (() => { const w = document.getElementById('pnav').querySelector('.app-where'); return w && !w.hidden ? w.textContent : null; })(),
    old: (() => { const o = root.querySelector('.old-program'); return o && !o.hidden ? o.textContent : null; })(),  // the program is older than the page
    // the game page's top bar: its nav (the items, 回到对局 first while a page is open during a game), the address
    top_nav: (() => { const n = root.querySelector('.top-nav'); return n ? n.children.filter((c) => !has(c, 'nav-sep')).map((c) => c.textContent) : null; })(),
    hash: win.location ? win.location.hash : null,
    gear: (() => {  // the card's 装备 section: my items, who takes what in the comp on show
      const p = root.querySelector('[data-name="card-gear"]');
      return p ? {
        held: texts(p.querySelector('.ih')),
        notes: p.querySelectorAll('.ih-note').map(texts),
        off: texts(p.querySelector('.ih-off')),
        holders: p.querySelectorAll('.ic-holder').map((h) => h.querySelectorAll('.ic-item').length), core: p.querySelectorAll('.core').length,
        moves: p.querySelectorAll('.move').map((n) => n.title), miss: texts(p.querySelector('.ic-miss')), far: texts(p.querySelector('.ic-far')),
        buttons: buttons(p),
      } : null;
    })(),
    strip_items: texts(root.querySelectorAll('.s-row').find((r) => (r.children[0] || {}).textContent === '装备') || null),
    strip_status: (() => { const r = root.querySelectorAll('.s-row').find((x) => (x.children[0] || {}).textContent === '目标'); return r ? { text: texts(r), title: r.title } : null; })(),
    // the strip's buy row: the units to buy (gold = the copies complete a star, blue = on the card), their notes, the +N
    buy_row: (() => {
      const b = root.querySelector('.s-buy');
      return b ? { text: visible(b), hits: b.querySelectorAll('B').map((n) => ({ name: n.textContent, cls: n.className })),
        notes: b.querySelectorAll('.soft').map(texts), more: texts(b.querySelector('.more-n')) } : null;
    })(),
    // the full view's shop row: each slot's class (target / completes / other), name and tag
    shop: (() => {
      const g = root.querySelector('.shop-grid');
      return g ? g.querySelectorAll('.slot').map((n) => ({ cls: n.className, name: texts(n.querySelector('.nm')), tag: texts(n.querySelector('.tag')) })) : null;
    })(),
    // the full view's line over the columns when the data stopped, where it is (the child of #app after the top bar), the top bar's text
    stale_banner: (() => { const b = root.querySelector('.stale-banner'); return b ? { text: texts(b), at: root.children.indexOf(b) } : null; })(),
    topbar: texts(root.querySelector('.topbar')),
    verb: texts(root.querySelector('.verb')),
    action: texts(root.querySelector('.call-action')) || texts(root.querySelector('.t')),
    offer_cards: root.querySelectorAll('.acard').length,
    pick_buttons: root.querySelectorAll('.pick-btn').length,
    craft_tags: root.querySelectorAll('.craft-opt').map((n) => texts(n)),
    cut_lines: all.filter((n) => has(n, 'ell')).map((n) => n.className),  // one-line cuts (names); sentences are .para
    paras: all.filter((n) => has(n, 'para')).map((n) => n.className),
    stop: root.querySelectorAll('.go').map(texts),
    error: texts(root.querySelector('.block-error')),
    home: homeReport(root.querySelector('.home')),
    scrolls,
    errors: errors.splice(0),
  };
}

// where a click looks: the page's root, and on the full view the whole body (搜阵容's layer is a child of body)
const clickRoot = () => (page === 'strip' ? rootEl() : body);

function findButton(within, text, nth) {
  const root = clickRoot();
  const scope = within ? root.querySelectorAll(within) : [root];
  const list = scope.flatMap((s) => s.querySelectorAll('BUTTON')).filter((b) => b.textContent === text);
  return list[nth || 0] || null;
}

// a click / typing target: {within, text, nth} a button by its text; {within, cls, has, nth} any node by class
// (whose text contains ``has``)
function findTarget(c) {
  if (c.rail) return document.getElementById('strip-rail').querySelectorAll('BUTTON').filter((b) => b.textContent === c.text)[c.nth || 0] || null;
  if (c.keydown) return c.cls || c.text ? (c.cls ? findTarget(Object.assign({}, c, { keydown: null })) : findButton(c.within, c.text, c.nth)) : body;
  if (!c.cls) return findButton(c.within, c.text, c.nth);
  const root = clickRoot();
  const scope = c.within ? root.querySelectorAll(c.within) : [root];
  const list = scope.flatMap((s) => s.querySelectorAll('.' + c.cls)).filter((n) => !c.has || n.textContent.includes(c.has));
  return list[c.nth || 0] || null;
}

// c.type: the target is an input, typed into (its input handlers run); c.keydown: that key pressed on the target (the
// document's keydown handlers run); else it is clicked
function act(node, c) {
  if (c.keydown) { (docHandlers.keydown || []).forEach((fn) => fn({ key: c.keydown, target: node, preventDefault() {} })); return; }
  if (c.type === undefined) { node.click(); return; }
  node.value = c.type;
  (node.handlers.input || []).forEach((fn) => fn({ target: node }));
}

// the comps table's portraits (home.js rankTile: the #comps page and the layer over a game page): each one's name, its
// tier, its corners (目标 / 备选, 顶, M = MetaTFT placed by its average place), its tooltip
function tiles(n) {
  return n ? n.querySelectorAll('.h-rtile').map((t) => ({ name: t.dataset.name, tier: t.dataset.tier || texts(t.querySelector('.h-rtile-tier')),
    mine: texts(t.querySelector('.h-rtile-mine')), pin: !!t.querySelector('.h-rtile-pin'), src: texts(t.querySelector('.h-rtile-src')),
    emb: !!t.querySelector('.h-rtile-emb'),
    sel: has(t, 'sel'), title: t.title })) : [];
}

// the 阵容表's layer over a game page (comptable.js, a child of body)
function tableReport(t) {
  if (!t) return null;
  return { open: !t.hidden, tiles: tiles(t), count: texts(t.querySelector('.h-count')), cost_tabs: t.querySelectorAll('.h-costtab').map((n) => n.textContent + (has(n, 'on') ? '*' : '')) };
}

// the home page (home.js): what it shows
function homeReport(h) {
  if (!h) return null;
  const btns = (n) => (n ? n.querySelectorAll('BUTTON').map((b) => b.textContent) : []);
  const modal = h.querySelector('.h-modal');
  const pins = h.querySelector('.h-pins');
  return {
    view: h.className,
    tiers: h.querySelectorAll('.h-tier-row').map((row) => [texts(row.querySelector('.h-ribbon'))].concat(row.querySelectorAll('.h-tile-name').map(texts))),
    metas: h.querySelectorAll('.h-tile-meta').map(texts),
    pins: pins ? pins.querySelectorAll('.h-tile-name').map(texts) : [],
    fits: h.querySelectorAll('.h-fit-name').map(texts),
    ladder: h.querySelectorAll('.h-lad-name').map(texts),
    augs: h.querySelectorAll('.h-aug-name').map(texts),
    // 海克斯评级 (#augments): each row's icon and name classes (the tier's colour) and its tag
    arows: h.querySelectorAll('.h-arow').map((r) => ({ ico: (r.children[0] || {}).className, name: (r.querySelector('.h-arow-name') || {}).className,
      tag: texts(r.querySelector('.tier-tag')) })),
    modal_open: !!modal && !modal.hidden,
    // a card's unit opened over the page (home.js openUnit, pages.js T.unitTables): its title, head, tabs (* = on), the
    // table's rows and notes; null while closed
    unit_layer: (() => {
      const l = h.querySelector('.h-unit-layer');
      if (!l || l.hidden) return null;
      const tabBox = l.querySelector('.app-tabs');
      return { title: texts(l.querySelector('.h-unit-title')), head: texts(l.querySelector('.pg-uhead')),
        tabs: tabBox ? tabBox.querySelectorAll('BUTTON').map((b) => b.textContent + (has(b, 'on') ? '*' : '')) : [],
        rows: Math.max(0, l.querySelectorAll('TR').length - 1), notes: l.querySelectorAll('.pg-note').map(texts) };
    })(),
    unit_links: h.querySelectorAll('.unit-link').length,
    // my board (card.js mineLine / dragBoard): the line under each card's board, the units marked 新 (gained since), the
    // boards a unit can be dragged on
    boards_mine: h.querySelectorAll('.board-mine').map(texts),
    fresh: h.querySelectorAll('.fresh').map((n) => n.dataset.id + ':' + texts(n.querySelector('.hex-new'))),
    can_drag: h.querySelectorAll('.can-drag').length,
    // the card head's actions (置顶 / 取消置顶, text buttons) and the bar's (关闭)
    modal_buttons: (() => { const head = modal ? modal.querySelector('.cc-head') : null; const acts = head ? head.querySelector('.acts') : null;
      return btns(acts).filter(Boolean).concat(btns(h.querySelector('.h-modal-bar'))); })(),
    tile_titles: h.querySelectorAll('.h-tier-row').flatMap((row) => row.querySelectorAll('.h-tile-name').map((n) => n.title)),
    // 阵容表 (#comps): its portraits by tier, the picked one's card under them, the cost tabs, the filter chips
    crows: h.querySelectorAll('.h-rtile').map((n) => n.dataset.name),
    tiles: tiles(h.querySelector('.h-main')),
    rank_rows: h.querySelectorAll('.h-rank-row').map((r) => r['aria-label']),
    rank_sel: h.querySelectorAll('.h-rtile').filter((n) => has(n, 'sel')).map((n) => n.dataset.name),
    rank_detail: (() => { const d = h.querySelector('.h-rank-detail'); return d ? texts(d.querySelector('.cc-name')) || texts(d) : null; })(),
    rank_bar: texts(h.querySelector('.h-rank-bar')),
    cost_tabs: h.querySelectorAll('.h-costtab').map((n) => n.textContent + (has(n, 'on') ? '*' : '')),
    out: texts(h.querySelector('.h-out-txt')),
    old: (() => { const o = h.querySelector('.old-program'); return o && !o.hidden ? texts(o) : null; })(),
    title: texts(h.querySelector('.app-title')),
    // 开局准备: its blocks (the panels' classes), the ready rows (label, text, tone), the bar's buttons, where the game
    // stands, the nav's items ([text, href | null for a button, on]), the 阵容表 page
    blocks: h.querySelectorAll('SECTION').map((n) => n.className.replace('h-panel ', '').replace(' app-panel', '')),
    ready: h.querySelectorAll('.h-ready-row').map((n) => [texts(n.querySelector('.h-ready-k')), texts(n.querySelector('.h-ready-v')), n.className.replace('h-ready-row ', '')]),
    nav: btns(h.querySelector('.h-nav')),
    where: texts(h.querySelector('.h-where')),
    nav_items: h.querySelectorAll('.nav-item').map((a) => [a.textContent, a.tagName === 'A' ? a.href : null, has(a, 'on')]),
    nav_seps: h.querySelectorAll('.nav-sep').length,
    pin_empty: texts(h.querySelector('.h-pin-empty')),
    table_links: h.querySelectorAll('.h-table-link').map((a) => a.href),
  };
}

(async () => {
  for (let i = 0; i < 8; i += 1) await tick();  // let startup requests settle
  const out = { _states: {}, _startup: fetched.slice() };
  for (const [name, state] of Object.entries(input.states || {})) {
    H.reset();
    posts.splice(0);
    H.onState(JSON.parse(JSON.stringify(state)));
    for (let i = 0; i < 3; i += 1) await tick();
    out._states[name] = Object.assign(report(), { posted: posts.splice(0) });  // what drawing it posted (the strip's controls)
  }
  out._clicks = [];
  for (const c of input.clicks || []) {
    H.reset();
    if (c.plan) { H.T.plan = c.plan.slice(); plan = c.plan.slice(); }
    H.onState(JSON.parse(JSON.stringify(input.states[c.state])));
    if (c.plan) { H.T.plan = c.plan.slice(); plan = c.plan.slice(); }
    const b = findTarget(c);
    const res = { label: c.label || c.text, found: !!b };
    if (b) {
      posts.splice(0);
      act(b, c);
      for (let i = 0; i < 8; i += 1) await tick();
      res.posts = posts.splice(0);
      res.after = report();
      if (c.then) {
        const b2 = findTarget(c.then);
        res.then_found = !!b2;
        if (b2) { act(b2, c.then); for (let i = 0; i < 8; i += 1) await tick(); res.then = report(); res.then_posts = posts.splice(0); }
      }
      // further steps after then: [{found, after, posts}]
      res.more = [];
      for (const m of c.more || []) {
        if (m.next) {  // the next state (the game moves on)
          H.onState(JSON.parse(JSON.stringify(input.states[m.next])));
          for (let i = 0; i < 8; i += 1) await tick();
          res.more.push({ found: true, after: report(), posts: posts.splice(0) });
          continue;
        }
        const b3 = findTarget(m);
        const r3 = { found: !!b3 };
        if (b3) { act(b3, m); for (let i = 0; i < 8; i += 1) await tick(); r3.after = report(); r3.posts = posts.splice(0); }
        res.more.push(r3);
      }
    }
    out._clicks.push(res);
  }
  out._copied = copied;
  out._fetched = [...new Set(fetched.map((u) => u.split('?')[0]))].sort();
  out._errors = errors.splice(0);
  process.stdout.write(JSON.stringify(out) + '\n', () => process.exit(0));  // the page's own timers (a retry in 30 s) do not hold the run
})().catch((e) => { process.stderr.write(String(e && e.stack || e)); process.exit(1); });
