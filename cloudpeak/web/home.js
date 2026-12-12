'use strict';

// The home page: the full view out of a game (phase none, and once you are out), drawn by app.js through
// renderHome(root, state, phase, stale, opts). 开局准备: the app's bar (nav.js appBar: 云巅教练, where the game stands, the nav
// of nine items) and the preparation workspace (prep.js) - 上一局 (once out, or after a game: the place and the review page), 准备好了没有 (how fresh
// the data is, the connection, the screen readings) and 赛前置顶 (the pins, in order). Its lists: 阵容表 #comps (the comps by
// tier as square carry portraits: the 统计 list - Blitz's tiers and the MetaTFT comps no Blitz comp links to, placed by
// their average place - and the 专家梯度 list; a portrait opens its card under the tiers, 置顶 there), 一图流 #cards,
// 海克斯评级 #augments, 装备 #items; the content pages (#/comps ...) are pages.js's. During a game app.js draws a list here too
// (opts.game: the bar starts with 回到对局), and the same portrait table opens over the game page (comptable.js through
// renderHome.compsTable: a portrait shows its card in the middle column; 目标 / 备选 on the portraits). The lists' data is
// /api/home (cloudpeak/home.py); a comp opens in card.js's card (renderCard) over the page, with 置顶 / 取消置顶.
// The page scrolls and never folds. Its DOM stays between draws; each part is drawn again only when what it shows
// changed. Everything from the API goes in with textContent. Only renderHome is global: the rest lives in this
// closure (app.js / core.js share the global scope).

const renderHome = (() => {
  const BROWSER = typeof window !== 'undefined' && typeof window.addEventListener === 'function';
  const VIEWS = { home: '首页', comps: '阵容表', cards: '一图流', augments: '海克斯评级', items: '装备' };
  const TIERS = ['S', 'A', 'B', 'C', 'D', 'X'];
  const ITEM_KINDS = [['artifact', '神器'], ['emblem', '纹章'], ['completed', '成装'], ['radiant', '光明']];
  const RETRY_MS = 30000;
  const S = {
    node: null,          // div.home while mounted in #app
    els: {},
    data: null,          // /api/home
    error: null,
    ver: 0,              // bumped when the data changes
    dataKey: null,       // the state's data stamp the data was asked for
    loading: false,
    view: 'home',
    modal: null,         // {cardKey, pinIds, pinKey, name, card | error | loading}
    unit: null,          // a card's unit whose item tables are open over the page: {id, name, ui (their tabs and filters)}
    keys: {},            // part -> what it last drew
    st: {},
    phase: 'none',
    stale: null,
    game: false,         // a list drawn during a game (app.js): the bar starts with 回到对局
    // the comps table's filters (the page's and the layer's); sel: the comp whose card shows under the tiers on the page
    // (undefined: the first pinned one, else the first; null: closed)
    comps: { text: '', cost: null, unit: null, trait: null, list: null, sel: undefined },
    compsPage: null,     // the page's table (#comps) while drawn: {tools, search, list, detail, game: false}
    compsLayer: null,    // the layer's table over a game page (comptable.js): {..., game: true, onPick}
    augs: { text: '', letter: '' },
    items: { kind: 'artifact', text: '' },
    gallery: {},         // card key -> card | {error} | null while loading
    cells: {},           // card key -> its gallery cell
    observer: null,      // the gallery's IntersectionObserver
    index: null,
    timers: false,
  };

  // ------------------------------------------------------------ data

  function dataStamp(st) {
    return dataRevision(st);
  }

  async function load(stamp) {
    S.loading = true;
    try {
      const r = await fetch('/api/home');
      let d = null;
      try { d = await r.json(); } catch (e) { d = null; }
      if (routeMissing(r, d)) noteRouteMissing();  // an older running program (core.js oldProgram)
      if (r.ok && d && Array.isArray(d.comps)) {
        if (!S.st || dataStamp(S.st) === stamp) S.data = d;
        S.error = null;
        setAugInfo(d.augments);  // the comp card's augment tooltips (card.js)
        S.gallery = {};  // new bundles: the cards are built again when shown
      } else {
        S.error = (d && d.error) || (routeMissing(r, d) ? '正在运行的程序还没有这一页的数据（见上面一行）' : '首页数据读取失败（HTTP ' + r.status + '）');
      }
    } catch (e) {
      S.error = '首页数据读取失败：' + e;
    }
    S.loading = false;
    if (S.st && dataStamp(S.st) !== stamp) { load(dataStamp(S.st)); return; }
    S.dataKey = stamp;
    S.ver += 1;
    S.index = null;
    if (S.error && BROWSER) setTimeout(() => { if (!S.loading) load(dataStamp(S.st)); }, RETRY_MS);
    redrawNow();  // app.js draws only on a new state: the page's own parts are drawn here
    if (S.compsLayer && S.compsLayer.list.isConnected) drawCompsHost(S.compsLayer);  // the layer over a game page
  }

  function isPinned(ids) { const pins = planPins(); return ids.some((id) => pins.includes(id)); }

  function togglePins(ids, key) { return togglePin(key, ids); }

  // ------------------------------------------------------------ small pieces

  function pct(v) { return isNum(v) ? Math.round(v * 100) + '%' : ''; }

  function statLine(c) {
    const bits = [];
    if (isNum(c.avg_place)) bits.push('均名 ' + c.avg_place.toFixed(2));
    if (isNum(c.top4)) bits.push('前四 ' + pct(c.top4));
    return bits.join(' · ');
  }

  // an icon that loads when scrolled to (long lists); the name when none is cached
  function lazyIco(kind, id, name, cls) {
    if (!hasIcon(kind, id)) return el('span', 'ico-name h-ico-name' + (cls ? ' ' + cls : ''), name || id || '?');
    const img = el('img', 'h-ico' + (cls ? ' ' + cls : ''));
    img.loading = 'lazy';
    img.alt = name || id;
    img.title = name || id;
    img.src = iconUrl(kind, id);
    return img;
  }

  function letter(l, cls) { return el('span', 'h-letter l-' + String(l || 'q').replace(/[^A-Za-z]/g, '') + (cls ? ' ' + cls : ''), l || '–'); }

  // a unit an item suits, its letter in the corner (装备 #items)
  function holder(h) {
    const c = add(el('span', 'h-holder'), face(h.id, h.name, { cost: h.cost, size: 36 }), letter(h.letter, 'corner'));
    c.title = h.name + ' 带它：' + h.letter + ' 级（比它平时的均名好 ' + (isNum(h.gain) ? h.gain.toFixed(2) : '?') + ' 名）';
    return c;
  }

  function msg(text, cls) { return el('div', 'h-msg' + (cls ? ' ' + cls : ''), text); }

  // ------------------------------------------------------------ navigation

  function go(view) {
    if (!VIEWS[view]) view = 'home';
    const hash = view === 'home' ? '' : '#' + view;
    if (BROWSER && window.location && window.history) {
      if ((window.location.hash || '') !== hash) window.history.pushState(null, '', hash || window.location.pathname + window.location.search);
    }
    S.view = view;
    S.keys = {};
    redrawNow();
    if (BROWSER && typeof window.scrollTo === 'function') window.scrollTo(0, 0);
  }

  function viewFromHash() {
    const h = BROWSER && window.location ? String(window.location.hash || '').replace(/^#/, '') : '';
    return VIEWS[h] ? h : 'home';
  }

  // ------------------------------------------------------------ the card over the page

  function compFor(c) { return { cardKey: c.card || c.key, pinIds: c.ids || [c.key], pinKey: c.key, name: c.name }; }

  // a copy merged into another comp's entry (其他配法, card.js variantRows): its own card, 置顶 there
  function seeVariant(v) { openCard({ cardKey: v.card || v.key, pinIds: v.ids || [v.key], pinKey: v.key, name: v.name }); }

  async function openCard(target) {
    const m = Object.assign({ loading: true }, target);
    S.modal = m;
    drawModal();
    try {
      const r = await fetch('/api/compcard?key=' + encodeURIComponent(m.cardKey));
      let d = {};
      try { d = await r.json(); } catch (e) { d = {}; }
      if (S.modal !== m) return;
      S.modal = Object.assign({}, m, { loading: false }, r.ok ? { card: d } : { error: d.error || ('HTTP ' + r.status) });
    } catch (e) {
      if (S.modal === m) S.modal = Object.assign({}, m, { loading: false, error: '请求失败：' + e });
    }
    drawModal();
  }

  function closeCard() { S.modal = null; drawModal(); }

  // a unit on a card (一图流's cards and the card over the page: ctx.onUnit, card.js unitLink) opens its item tables in a
  // layer above them - the 弈子 page's own tables (pages.js T.unitTables: 装备 / 三神装 / 信息差, by kind), not a copy
  // (Ray 2026-12-07: 一图流的时候我要点开每个弈子都能直接显示他的装备胜率). Esc or 关闭 closes it, the card stays.
  function openUnit(u) {
    S.unit = { id: u.id, name: u.name, ui: null };
    drawUnit();
  }

  function closeUnit() { S.unit = null; drawUnit(); }

  // my board (card.js dragBoard, cloudpeak/layouts.py; Ray 2026-12-07: 一图流上的弈子我要可以自己挪动位置): a unit dragged
  // on a card shows at once, then as the program saved it (/api/layout answers the card as every board now shows it);
  // 恢复推荐站位 drops the save. Every copy of the comp's board this page holds is drawn again (putBoard), and the game
  // page's cards follow (card.js layoutSaved)
  const BOARD_FIELDS = ['board', 'units', 'lineups', 'level_ups'];

  function withBoard(old, card) {
    const out = Object.assign({}, old);
    BOARD_FIELDS.forEach((f) => { if (f in card) out[f] = card[f]; });
    return out;
  }

  function putBoard(card) {
    if (!card || !card.key) return;
    const changed = new Set();
    Object.keys(S.gallery).forEach((k) => {
      const g = S.gallery[k];
      if (g && !g.error && g.key === card.key) { S.gallery[k] = withBoard(g, card); changed.add(k); }
    });
    Object.keys(S.cells || {}).forEach((k) => {
      const cell = S.cells[k];
      if (changed.has(k) && cell && cell.isConnected && cell.comp) fillCell(cell, cell.comp);
    });
    const m = S.modal;
    if (m && m.card && m.card.key === card.key) {
      const host = S.els.modal;
      const top = host ? host.scrollTop : 0;
      S.modal = Object.assign({}, m, { card: withBoard(m.card, card) });
      S.keys.modal = null;
      drawModal();
      if (host) host.scrollTop = top;
    }
    if (S.view === 'comps' && S.comps.sel && S.data) {
      const c = catalogRows(S.data).find((x) => x.key === S.comps.sel);
      if (c && changed.has(c.card)) drawRankDetail(c);
    }
    layoutSaved(card);
  }

  async function postLayout(card, body) {
    let r;
    try {
      r = await postJSON('/api/layout', body);
    } catch (e) {
      r = { ok: false, data: { error: '请求失败：' + e } };
    }
    if (r.ok && r.data.card) putBoard(r.data.card);
    else putBoard(Object.assign({}, card, { board: Object.assign({}, card.board || {}, { layout_error: '站位没存上：' + (r.data.error || ('HTTP ' + r.status)) }) }));
  }

  function saveLayout(card, spots) {
    putBoard(cardWithSpots(card, spots));
    return postLayout(card, { key: card.key, spots });
  }

  function resetLayout(card) { return postLayout(card, { key: card.key, reset: true }); }

  function drawUnit() {
    const host = S.els.unit;
    if (!host) return;
    clear(host);
    const m = S.unit;
    host.hidden = !m;
    host.classList.toggle('open', !!m);
    if (!m) return;
    const box = el('div', 'h-unit-box pg-pop');
    add(box, add(el('div', 'h-modal-bar'), el('span', 'h-unit-title', (m.name || '弈子') + ' · 装备胜率'), el('span', 'grow'),
      btn('关闭', 'app-btn ghost h-close', closeUnit, '关闭（Esc）')));
    const body = el('div', 'h-unit-body');
    box.appendChild(body);
    host.appendChild(box);
    if (T.unitTables) m.ui = T.unitTables(m.id, body, m.ui);
    else body.appendChild(msg('装备表没有加载（pages.js）', 'block-error'));
  }

  function modalBar() {
    const m = S.modal;
    const pinned = isPinned(m.pinIds);
    const bar = el('div', 'h-modal-bar');
    const hint = S.st.live_enabled === false ? (pinned ? '已收藏到数据大厅' : '置顶后同步到我的收藏') :
      (pinned ? '已在赛前置顶里' : '置顶后每局按它算');
    add(bar, el('span', 'h-modal-hint', hint), el('span', 'grow'),
      btn('关闭', 'app-btn ghost h-close', closeCard, '关闭（Esc）'));
    return bar;
  }

  // 置顶 / 取消置顶 as the card head's main action (the reference's gold button top right)
  function pinActs(ids, key) {
    const pinned = isPinned(ids);
    const act = S.st.live_enabled === false && !S.game && catalogRows(S.data).find(c => c.key === key || c.card === key);
    const simulate = act ? btn('模拟阵容', '', () => {
      const card = S.modal?.card || S.gallery[act.card];
      closeCard();
      const positions = new Map((card?.units || []).map(u => [u.id, u.pos]));
      hub.simulate({ ...act, units: act.units.map(u => ({ ...u, pos: positions.get(u.id) ?? u.pos })) });
    }) : null;
    return [simulate, btn(pinned ? '取消置顶' : '置顶', pinned ? '' : 'solid', () => togglePins(ids, key), pinned ? '从赛前置顶里移除这套' : '加入赛前置顶：下一局按它算')];
  }

  function drawModal() {
    const host = S.els.modal;
    if (!host) return;
    const m = S.modal;
    const key = m ? JSON.stringify([m.cardKey, !!m.loading, m.error || null, !!m.card, T.iconsKey, isPinned(m.pinIds)]) : null;
    if (!m) {
      S.keys.modal = null;
      clear(host);
      host.hidden = true;
      host.classList.remove('open');
      return;
    }
    host.hidden = false;
    host.classList.add('open');
    if (S.keys.modal === key && S.els.modalBar) {  // the card stays (its scroll too): only the pin button
      const bar = modalBar();
      S.els.modalBar.parentNode.replaceChild(bar, S.els.modalBar);
      S.els.modalBar = bar;
      return;
    }
    S.keys.modal = key;
    clear(host);
    const box = el('div', 'h-modal-box');
    S.els.modalBar = modalBar();
    box.appendChild(S.els.modalBar);
    if (m.loading) box.appendChild(msg('正在生成阵容卡…'));
    else if (m.error) box.appendChild(msg(String(m.error).startsWith('阵容卡生成失败') ? m.error : '阵容卡生成失败：' + m.error, 'block-error'));
    else {
      const ctx = { state: S.st, view: T.view || {}, size: 'xl', live: false, key: m.cardKey, alt: null, target: null, stats: true, actions: null, inGame: false,
        headActs: pinActs(m.pinIds, m.pinKey), seeVariant, onUnit: openUnit, onLayout: saveLayout, onLayoutReset: resetLayout };
      box.appendChild(renderCard(ctx, m.card));
    }
    host.appendChild(box);
  }

  // ------------------------------------------------------------ the skeleton

  // the page is built once; after a game it comes back as it was (view, filters), the card closed
  function mount(root) {
    clear(root);
    if (S.node) {
      root.appendChild(S.node);
      S.keys = {};
      S.modal = null;
      S.unit = null;
      drawUnit();
      return;
    }
    const node = el('div', 'home');
    // the app's bar (nav.js appBar), drawn again in drawStatus when the page on show or the game changes
    S.els.bar = el('div', 'h-barhost');
    S.els.old = oldLine();  // the running program is older than the page (core.js oldProgram)
    S.els.old.hidden = true;
    const wrap = el('div', 'h-wrap h-page');
    S.els.main = el('main', 'h-main');
    add(wrap, S.els.main);
    S.els.modal = el('div', 'h-modal');
    S.els.modal.hidden = true;
    S.els.modal.setAttribute('role', 'dialog');
    S.els.modal.setAttribute('aria-label', '阵容卡');
    S.els.modal.addEventListener('click', (ev) => { if (ev && ev.target === S.els.modal) closeCard(); });
    S.els.unit = el('div', 'h-modal h-unit-layer');
    S.els.unit.hidden = true;
    S.els.unit.setAttribute('role', 'dialog');
    S.els.unit.setAttribute('aria-label', '弈子装备胜率');
    S.els.unit.addEventListener('click', (ev) => { if (ev && ev.target === S.els.unit) closeUnit(); });
    add(node, S.els.bar, S.els.old, wrap, S.els.modal, S.els.unit);
    root.appendChild(node);
    S.node = node;
    S.keys = {};
    S.view = viewFromHash();
    startTimers();
  }

  function startTimers() {
    if (S.timers || !BROWSER) return;
    S.timers = true;
    window.addEventListener('hashchange', () => {
      const was = S.view;
      S.view = viewFromHash();
      S.keys = {};
      redrawNow();
      if (S.view !== was && S.node && S.node.isConnected && typeof window.scrollTo === 'function') window.scrollTo(0, 0);  // another list starts at its top
    });
    window.addEventListener('popstate', () => { S.view = viewFromHash(); S.keys = {}; redrawNow(); });
    document.addEventListener('keydown', (ev) => {  // the unit's tables first (they are over the card)
      if (ev.key !== 'Escape') return;
      if (S.unit) closeUnit();
      else if (S.modal) closeCard();
    });
  }

  // ------------------------------------------------------------ the bar: where the game stands, the nav

  function drawStatus() {
    const st = S.st;
    const out = S.phase === 'out' ? (T.view.out || {}) : null;
    // between games the view names one reading only: the client log, when the screen shows a game it does not name
    const unread = S.phase === 'none' ? (T.view.readings || {}) : {};
    const stage = (T.view.tempo || {}).stage || (st.advice || {}).stage || '';
    const key = JSON.stringify([S.phase, S.game, S.view, stage, S.stale, st.demo_phase || null, out, unread.line || null, oldProgram(), st.live_enabled, st.live_available]);
    if (S.keys.status === key) return;
    S.keys.status = key;
    S.els.old.hidden = !oldProgram();
    const where = S.game ? '对局中' + (stage ? ' · ' + stage : '') : out ? '已出局' + (out.standing ? ' · 第 ' + out.standing + ' 名' : '') : '不在对局中';
    const status = [el('span', 'app-where h-where' + (out ? ' out' : '') + (S.game ? ' game' : ''), st.live_enabled === false ? '数据模式' : where)];
    if (S.stale) status.push(el('span', 'h-stale', S.stale));
    if (unread.line) { const u = el('span', 'h-unread', unread.line); u.title = unread.title || unread.line; status.push(u); }
    if (st.demo_phase) status.push(el('span', 'h-pill', '演示'));
    clear(S.els.bar);
    // the brand & 实时教练: coach standby (during a game: back to the game view); the nav marks the view on show
    S.els.bar.appendChild(appBar({ cls: 'h-nav', status, current: S.view === 'home' ? '#' : '#' + S.view, back: S.game,
      onCoach: () => { if (S.game) leavePage(); else go('home'); },
      onBrand: (ev) => { if (ev && ev.preventDefault) ev.preventDefault(); if (S.game) leavePage(); else go('home'); },
      brandTitle: S.game ? '回到对局' : st.live_enabled === false ? '回到数据大厅' : '回到实时教练' }));
  }

  // ------------------------------------------------------------ the lists

  // a page's title (app.css app-head: the same on every page of the app); optional in-page view switcher (nav.js subNav)
  function pageHead(title, sub, switcher) {
    const row = add(el('div', 'app-head-row'), el('h1', 'app-title', title), switcher || null);
    return add(el('header', 'app-head'), row, sub ? el('div', 'app-sub', sub) : null);
  }

  function viewHead(title, sub, switcher) { return pageHead(title, sub, switcher); }

  function textFilter(placeholder, value, onInput) {
    const i = el('input', 'app-search');
    i.type = 'search';
    i.placeholder = placeholder;
    i.autocomplete = 'off';
    i.value = value || '';
    i.addEventListener('input', () => onInput(i.value || ''));
    return i;
  }

  function seg(options, value, onPick) {
    const box = el('div', 'app-seg');
    options.forEach(([v, t]) => box.appendChild(btn(t, v === value ? 'on' : '', () => onPick(v))));
    return box;
  }

  // ------------------------------------------------------------ 阵容表 (#comps; the layer over a game page): the comps by tier as portraits

  // Special carries keep their actual shop cost in the reference filters.
  function carryCost(c) { const u = c.carry || (c.units || [])[0] || {}; return isNum(u.cost) ? u.cost : null; }

  function compsMatch(c, f, isStats) {
    if (f.cost && carryCost(c) !== f.cost) return false;
    if (f.unit && !(c.units || []).some((u) => u.id === f.unit.id)) return false;
    if (f.trait && !(c.traits || []).some((x) => (typeof x === 'string' ? x === f.trait.name : x.id === f.trait.id))) return false;
    const t = String(f.text || '').trim().toLowerCase();
    if (!t) return true;
    const hay = [c.name, isStats ? '' : c.style, (c.units || []).map((u) => u.name).join(' '), (c.traits || []).map((x) => (typeof x === 'string' ? x : x.name)).join(' '),
      (c.variants || []).map((v) => v.name).join(' ')].join(' ').toLowerCase();
    return hay.includes(t) || matchComp(c, t);
  }

  // the table's frame in ``box``: the tool row (the search box, 按统计 / 专家梯度) and the list; game: the layer over a game
  // page (a portrait shows its card in the middle column: onPick)
  function compsHost(box, game, onPick) {
    const h = { game, onPick, tools: el('div', 'app-tools'), list: el('div', 'h-list'), detail: null };
    h.search = textFilter('搜索阵容、棋子、羁绊', S.comps.text, (v) => { S.comps.text = v; drawCompsHost(h); });
    add(h.tools, h.search);
    add(box, h.tools, h.list);
    return h;
  }

  function buildComps(main) {
    main.appendChild(viewHead('阵容表', '按梯度分行的主C头像墙：点头像展开完整阵容卡与置顶；可按主C费用快速筛选',
      typeof subNav === 'function' ? subNav('comps', '#comps') : null));
    S.compsPage = compsHost(main, false, null);
    S.els.compsSearch = S.compsPage.search;
    S.els.list = S.compsPage.list;
  }

  function drawComps() { if (S.compsPage) drawCompsHost(S.compsPage); }

  function compsTools(h) {  // the parts of the tool row that change (segment, cost pills, filter chips): rebuilt with the list
    const tools = h.tools;
    while (tools.children.length > 1) tools.removeChild(tools.lastChild);
    const lists = [['stats', '按统计'], ['sheet', '专家梯度']];
    if (S.st.live_enabled === false && !h.game) {
      if (S.data?.trends?.length) lists.unshift(['trends', '主流榜 ' + S.data.rank.patch]);
      lists.push(['library', '全部阵容']);
    }
    h.listKey = lists.some(([k]) => k === S.comps.list) ? S.comps.list : lists[0][0];
    tools.appendChild(seg(lists, h.listKey, (v) => { S.comps.list = v; S.comps.sel = undefined; drawCompsHost(h); }));
    tools.appendChild(costTabs(h));
    [['unit', '棋子'], ['trait', '羁绊']].forEach(([k, label]) => {
      const f = S.comps[k];
      if (f) tools.appendChild(btn(label + '：' + f.name + ' ×', 'h-chipbtn', () => { S.comps[k] = null; drawCompsHost(h); }, '去掉这个筛选'));
    });
  }

  // compact cost filter pills (全部 / 1费–5费) right in the tool row
  function costTabs(h) {
    const box = el('div', 'h-costtabs');
    box.setAttribute('role', 'group');
    box.setAttribute('aria-label', '按主C费用筛选');
    box.appendChild(btn('全部', 'h-costtab c0' + (S.comps.cost === null ? ' on' : ''),
      () => { S.comps.cost = null; drawCompsHost(h); }, '显示所有费用的阵容'));
    [1, 2, 3, 4, 5, 7].forEach((n) => box.appendChild(btn(n + ' 费', 'h-costtab c' + n + (S.comps.cost === n ? ' on' : ''),
      () => { S.comps.cost = S.comps.cost === n ? null : n; drawCompsHost(h); }, S.comps.cost === n ? '显示所有费用' : '只看主C是 ' + n + ' 费的阵容')));
    return box;
  }

  // the unit that tells a comp from another with the same carry and main trait: the last unit its name names other
  // than the carry, else its most expensive other unit (as the reference marks the second tile of one carry)
  function telling(c, used) {
    const carry = (c.carry || {}).id;
    const units = (c.units || []).filter((u) => u && u.id && u.id !== carry && !(used && used.has(u.id)));
    const parts = String(c.name || '').split(/\s*·\s*/).reverse();
    for (const part of parts) {
      const u = units.find((x) => x.name === part);
      if (u) return u;
    }
    return units.slice().sort((a, b) => (b.cost || 0) - (a.cost || 0))[0] || null;
  }

  function markKey(c) {
    const t = (c.traits || [])[0];
    return ((c.carry || (c.units || [])[0] || {}).id || '') + '|' + (t ? (typeof t === 'string' ? t : t.name) : '');
  }

  // the comp's main trait (its highest tier; a sheet comp: its first) as a small badge on the portrait
  function traitMark(c) {
    const t = (c.traits || [])[0];
    if (!t) return null;
    const name = typeof t === 'string' ? t : t.name;
    const tier = typeof t === 'string' ? 0 : (t.unique ? 9 : t.tier || 0);
    const m = el('span', 'h-rtile-trait ' + (tier === 9 ? 'st-unique' : tier >= 3 ? 'st-gold' : tier === 2 ? 'st-silver' : 'st-bronze'), Array.from(String(name || '?'))[0]);
    m.title = name;
    return m;
  }

  // the augments a MetaTFT comp is clustered on (home.py needs: hero augment ids), by name
  function needsNames(c) {
    const byId = {};
    ((S.data || {}).augments || []).forEach((a) => { byId[a.id] = a.name; });
    return (c.needs || []).map((id) => byId[id] || id);
  }

  // what the portrait's tooltip and its card say of a MetaTFT comp: no letter of its own, placed by its average place
  function metaNote(c) {
    if (c.source !== 'metatft') return '';
    const bits = ['MetaTFT：没有评级字母，按均名 ' + (isNum(c.avg_place) ? c.avg_place.toFixed(2) : '?') + ' 排进 ' + (c.tier || '?') + ' 档'];
    needsNames(c).forEach((n) => bits.push('要英雄海克斯「' + n + '」'));
    return bits.join('；');
  }

  // the target or one of its alternatives (during a game: 目标 / 备选 on the portrait)
  function gameRole(c) {
    const t = (T.state || {}).target || {};
    // the copies merged into this entry (stat_comps' variants) are this comp: the target may be one of them
    const ids = (c.ids || []).concat([c.key, c.card]).concat((c.variants || []).flatMap((v) => (v.ids || []).concat([v.key]))).filter(Boolean);
    if (t.key && ids.includes(t.key)) return '目标';
    return (t.alternatives || []).some((a) => ids.includes(a.key)) ? '备选' : null;
  }

  function rankTile(c, tell, h) {
    const u = c.carry || (c.units || [])[0] || {};
    const pinned = isPinned(c.ids);
    const role = h.game ? gameRole(c) : null;
    const t = el('button', 'h-rtile ' + costClass(u.cost) + (pinned ? ' pinned' : '') + (!h.game && S.comps.sel === c.key ? ' sel' : '') + (role ? ' mine' : ''));
    t.type = 'button';
    t.dataset.name = c.name;
    t.dataset.key = c.key;
    t.dataset.tier = c.tier || '–';
    const emblem = c.emblem && c.emblem.name ? c.emblem : null;  // Blitz counts an emblem among its win conditions (home.py)
    const copies = (c.variants || []).length;
    t.title = [c.name + (statLine(c) ? '：' + statLine(c) : ''), metaNote(c), emblem ? '要转职：' + emblem.name : '', role ? '这局的' + role : '',
      pinned ? '已置顶' : '', copies ? '同一套另有 ' + copies + ' 种配法（卡上「其他配法」）' : '',
      h.game ? '点开在中间看阵容卡' : '点开看阵容卡'].filter(Boolean).join(' · ');
    if (hasIcon('champions', u.id)) {
      const img = el('img');
      img.alt = u.name || '';
      img.src = iconUrl('champions', u.id);
      t.appendChild(img);
    } else {
      t.classList.add('no-icon');
      t.appendChild(el('span', 'h-rtile-name', u.name || c.name));
    }
    // tier sits once at the left of the row (.h-rank-tier), leaving each portrait cleaner: 目标 / 备选 / 顶 top left,
    // M / 转 bottom left, main trait or telling unit bottom right
    add(t, tell ? face(tell.id, tell.name, { cost: tell.cost, size: 22, cls: 'h-rtile-unit', title: tell.name }) : traitMark(c),
      role ? el('span', 'h-rtile-mine', role) : pinned ? el('span', 'h-rtile-pin', '顶') : null,
      c.source === 'metatft' ? el('span', 'h-rtile-src', 'M') : emblem ? el('span', 'h-rtile-src h-rtile-emb', '转') : null);
    t.addEventListener('click', () => (h.game ? h.onPick(c) : pickRank(c)));
    return t;
  }

  function pickRank(c) {
    S.comps.sel = c ? c.key : null;
    const h = S.compsPage;
    if (!h) return;
    if (h.list.querySelectorAll) h.list.querySelectorAll('.h-rtile').forEach((n) => n.classList.toggle('sel', n.dataset.key === S.comps.sel));
    drawRankDetail(S.comps.sel ? c : null);
    if (S.comps.sel && h.detail && typeof h.detail.scrollIntoView === 'function') h.detail.scrollIntoView({ block: 'nearest', behavior: 'smooth' });
  }

  // a comp's card for the detail under the tiers (the same cache as the gallery's)
  async function loadCard(c) {
    const gallery = S.gallery;
    if (c.card in gallery && !gallery[c.card]?.error) return;
    gallery[c.card] = null;
    try {
      const r = await fetch('/api/compcard?key=' + encodeURIComponent(c.card));
      const d = await r.json();
      gallery[c.card] = r.ok ? d : { error: d.error || ('HTTP ' + r.status) };
    } catch (e) {
      gallery[c.card] = { error: '请求失败：' + e };
    }
    if (S.gallery !== gallery) return;  // a refresh replaced this bundle while the request was in flight
    if (S.comps.sel === c.key && S.view === 'comps') drawRankDetail(c);
    const cell = (S.cells || {})[c.card];
    if (cell && cell.isConnected) fillCell(cell, c);
  }

  // the picked comp's card under the tiers, with 置顶 / 取消置顶 and 收起 (a MetaTFT comp: how it was placed, the augment it
  // needs, in the bar over the card)
  function drawRankDetail(c) {
    const host = S.compsPage && S.compsPage.detail;
    if (!host) return;
    clear(host);
    if (!c) { host.appendChild(msg('点上面的头像，这里显示那套阵容的阵容卡', 'h-rank-hint')); return; }
    const pinned = isPinned(c.ids);
    host.appendChild(add(el('div', 'h-modal-bar h-rank-bar'), el('span', 'h-modal-hint', pinned ? '已收藏' : '置顶后同步到我的收藏'),
      metaNote(c) ? el('span', 'h-modal-hint h-meta-note', metaNote(c)) : null,
      el('span', 'grow'), btn('收起', 'app-btn ghost', () => pickRank(null), '收起这张卡')));
    const got = S.gallery[c.card];
    if (got === undefined) loadCard(c);
    if (got && !got.error) {
      const ctx = { state: S.st, view: T.view || {}, size: 'xl', live: false, key: c.card, alt: null, target: null, stats: true, actions: null, inGame: false,
        headActs: pinActs(c.ids, c.key), seeVariant, onUnit: openUnit, onLayout: saveLayout, onLayoutReset: resetLayout };
      host.appendChild(renderCard(ctx, got));
    } else if (got && got.error) {
      host.appendChild(msg(String(got.error).startsWith('阵容卡生成失败') ? got.error : '阵容卡生成失败：' + got.error, 'block-error'));
    } else {
      host.appendChild(msg('正在生成阵容卡…'));
    }
  }

  // the table into its host: the tool row's segment, the cost tabs, the count, a row of portraits per tier; on the page
  // the picked comp's card under them
  function drawCompsHost(h) {
    const list = h.list;
    clear(list);
    const d = S.data;
    if (!d) {
      list.appendChild(msg(S.error ? S.error + '（30 秒后重试）' : '正在读取阵容数据…', S.error ? 'block-error' : ''));
      if (!S.loading && !S.error) load(dataStamp(S.st && Object.keys(S.st).length ? S.st : (T.state || {})));
      return;
    }
    compsTools(h);
    const trends = h.listKey === 'trends';
    const isStats = h.listKey === 'stats';
    const extra = S.st.live_enabled === false ? (d.variants || []) : [];
    const across = h.listKey === 'library' || (S.st.live_enabled === false && isStats && S.comps.text.trim().length > 0 && !h.game);
    const all = trends ? d.trends : across ? catalogRows(d) : isStats ? (d.comps || []).concat(extra) : (d.sheet || []);
    if (across) add(list, el('div', 'h-count', '跨来源检索 · 含攻略、情境阵容和独立变阵。X 为情境级，截图数据单独标注。'));
    const shown = all.filter((c) => compsMatch(c, S.comps, isStats));
    const note = trends ? '云顶大数据 · ' + d.rank.patch + ' · 原站更新 ' + d.rank.updated.slice(0,16).replace('T', ' ') +
      (d.rank.newer_patch ? ' · 其他来源已到 ' + d.rank.newer_patch : '') :
      isStats ? 'M = MetaTFT 按均名归档 · 转 = 需转职' : across ? '保留各来源评级' : '专家梯度没有均名';
    list.appendChild(el('div', 'h-count', shown.length + ' / ' + all.length + ' 套 · ' + note));
    // how to get the expert lists is the server's (d.refetch): the command from source, the tray's 重新取数据 in the app
    if (!all.length) list.appendChild(msg(isStats ? '还没有阵容统计' : '还没有阵容表' + (d.refetch ? '（' + d.refetch + '）' : '')));
    else if (!shown.length) list.appendChild(msg('没有符合筛选的阵容'));
    if (!h.game && (S.comps.sel === undefined || (S.comps.sel && !shown.some((c) => c.key === S.comps.sel)))) {  // the first pinned comp open, else the first
      const first = shown.find((c) => isPinned(c.ids)) || shown[0];
      S.comps.sel = first ? first.key : null;
    }
    const seen = {};
    shown.forEach((c) => { const k = markKey(c); seen[k] = (seen[k] || 0) + 1; });
    const tells = {};  // per look-alike group the units already shown: each tile of it a different one
    const used = {};
    shown.forEach((c) => {
      const k = markKey(c);
      if (seen[k] < 2) return;
      used[k] = used[k] || new Set();
      const u = telling(c, used[k]) || telling(c);
      if (u) { used[k].add(u.id); tells[c.key] = u; }
    });
    const rank = el('div', 'h-rank-grid');
    TIERS.concat([null]).forEach((tier) => {
      const rows = shown.filter((c) => (c.tier || null) === tier);
      if (!rows.length) return;
      const band = el('div', 'h-rank-band');
      const badge = el('div', 'h-rank-tier t-' + (tier || 'q'), tier || '–');
      badge.title = (tier ? tier + ' 级' : '未评级') + ' · ' + rows.length + ' 套';
      const row = el('div', 'h-rank-row');
      row.setAttribute('aria-label', (tier ? tier + ' 级' : '未评级') + ' ' + rows.length + ' 套');
      rows.forEach((c) => row.appendChild(rankTile(c, tells[c.key] || null, h)));
      add(band, badge, row);
      rank.appendChild(band);
    });
    if (rank.firstChild) list.appendChild(rank);
    if (h.game) return;
    h.detail = el('div', 'h-rank-detail');
    list.appendChild(h.detail);
    drawRankDetail(shown.find((c) => c.key === S.comps.sel) || null);
  }

  // ------------------------------------------------------------ the card gallery (一图流)

  function buildCards(main) {
    main.appendChild(viewHead('一图流', '阵容与独立变阵，每套一张站位与出装卡（滚动时按需生成）',
      typeof subNav === 'function' ? subNav('comps', '#cards') : null));
    S.els.list = el('div', 'h-gallery');
    main.appendChild(S.els.list);
  }

  function fillCell(cell, c) {
    clear(cell);
    const pinned = isPinned(c.ids);
    add(cell, add(el('div', 'h-gbar'), el('span', 'grow'),
      btn('大图', 'app-btn ghost small', () => openCard(compFor(c)), '放大看这张卡'),
      btn(pinned ? '取消置顶' : '置顶', pinned ? 'app-btn small' : 'app-btn small solid', () => togglePins(c.ids, c.key))));
    const got = S.gallery[c.card];
    if (got && !got.error) {
      const ctx = { state: S.st, view: T.view || {}, size: 'm', live: false, key: c.card, alt: null, target: null, stats: true, actions: null, inGame: false,
        onUnit: openUnit, onLayout: saveLayout, onLayoutReset: resetLayout };  // a unit opens its item tables; dragged, it moves
      cell.appendChild(renderCard(ctx, got));
    } else if (got && got.error) {
      cell.appendChild(msg(String(got.error).startsWith('阵容卡生成失败') ? got.error : '阵容卡生成失败：' + got.error, 'block-error'));
    } else {
      cell.appendChild(add(el('div', 'h-gwait'), el('span', 'h-gname', c.name), el('span', 'h-msg', '正在生成阵容卡…')));
    }
  }

  function drawCards(list) {
    const d = S.data;
    if (!catalogRows(d).length) { list.appendChild(msg('还没有阵容资料')); return; }
    if (S.observer) S.observer.disconnect();
    const observer = BROWSER && typeof window.IntersectionObserver === 'function'
      ? new window.IntersectionObserver((entries) => entries.forEach((e) => { if (e.isIntersecting) { observer.unobserve(e.target); loadCard(e.target.comp); } }), { rootMargin: '600px 0px' })
      : null;
    S.observer = observer;
    S.cells = {};
    catalogRows(d).forEach((c) => {
      const cell = el('div', 'h-gcard');
      cell.comp = c;
      S.cells[c.card] = cell;
      fillCell(cell, c);
      list.appendChild(cell);
      if (!(c.card in S.gallery)) {
        if (observer) observer.observe(cell); else loadCard(c);
      }
    });
  }

  // ------------------------------------------------------------ augment ratings

  function buildAugs(main) {
    main.appendChild(viewHead('海克斯效果详表', '按专家梯度浏览全部海克斯的完整效果与分阶段评级',
      typeof subNav === 'function' ? subNav('augments', '#augments') : null));
    const tools = el('div', 'app-tools');
    S.els.augSearch = textFilter('搜索海克斯名字或描述', S.augs.text, (v) => { S.augs.text = v; drawList(); });
    S.els.augTools = tools;
    tools.appendChild(S.els.augSearch);
    main.appendChild(tools);
    S.els.list = el('div', 'h-list');
    main.appendChild(S.els.list);
  }

  function drawAugs(list) {
    const tools = S.els.augTools;
    while (tools.children.length > 1) tools.removeChild(tools.lastChild);
    tools.appendChild(seg([['', '全部']].concat(['S', 'A', 'B', 'C'].map((x) => [x, x])).concat([['?', '未评级']]), S.augs.letter, (v) => { S.augs.letter = v; drawList(); }));
    const t = String(S.augs.text || '').trim().toLowerCase();
    const all = S.data.augments || [];
    const shown = all.filter((a) => (!S.augs.letter || (S.augs.letter === '?' ? !a.letter : a.letter === S.augs.letter))
      && (!t || (a.name + ' ' + (a.desc || '')).toLowerCase().includes(t)));
    list.appendChild(el('div', 'h-count', shown.length + ' / ' + all.length + ' 个'));
    if (!shown.length) list.appendChild(msg('没有符合筛选的海克斯'));
    ['S', 'A', 'B', 'C', 'D', null].forEach((l) => {
      const rows = shown.filter((a) => (a.letter || null) === l);
      if (!rows.length) return;
      list.appendChild(el('h3', 'h-group', (l ? l + ' 级' : '未评级') + ' · ' + rows.length + ' 个'));
      const grid = el('div', 'h-arows');
      rows.forEach((a) => {
        const stages = Object.keys(a.stages || {}).sort().map((k) => k + ' ' + a.stages[k]).join(' · ');
        // the augment's tier (silver / gold / prismatic): its icon's frame, its name's colour, its tag (app.css)
        grid.appendChild(add(el('div', 'h-arow'), augTile(a.id, a.name, a.rarity, 'h-ico h-arow-ico', { lazy: true, txtCls: 'ico-name h-ico-name h-arow-ico' }),
          add(el('div', 'h-arow-txt'), add(el('div', 'h-arow-head'), el('span', 'h-arow-name' + tierText(a.rarity), a.name), letter(a.letter),
            a.rarity_name ? el('span', 'tier-tag' + tierText(a.rarity), a.rarity_name) : null,
            stages ? el('span', 'h-arow-stages', '分阶段：' + stages) : null), a.desc ? el('div', 'h-arow-desc', a.desc) : null)));
      });
      list.appendChild(grid);
    });
  }

  // ------------------------------------------------------------ items

  function buildItems(main) {
    main.appendChild(viewHead('装备适用弈子', '每件装备最适合给谁：字母 = 带上后比这个棋子平时的均名好多少（S ≥ 0.6 名，A ≥ 0.3，B ≥ 0.1）',
      typeof subNav === 'function' ? subNav('items', '#items') : null));
    const tools = el('div', 'app-tools');
    S.els.itemSearch = textFilter('搜索装备或棋子', S.items.text, (v) => { S.items.text = v; drawList(); });
    S.els.itemTools = tools;
    tools.appendChild(S.els.itemSearch);
    main.appendChild(tools);
    S.els.list = el('div', 'h-list');
    main.appendChild(S.els.list);
  }

  function drawItems(list) {
    const tools = S.els.itemTools;
    while (tools.children.length > 1) tools.removeChild(tools.lastChild);
    const fits = S.data.fits || {};
    tools.appendChild(seg(ITEM_KINDS.filter(([k]) => (fits[k] || []).length), S.items.kind, (v) => { S.items.kind = v; drawList(); }));
    const t = String(S.items.text || '').trim().toLowerCase();
    const all = fits[S.items.kind] || [];
    const shown = all.filter((r) => !t || (r.name + ' ' + r.holders.map((h) => h.name).join(' ')).toLowerCase().includes(t));
    list.appendChild(el('div', 'h-count', shown.length + ' / ' + all.length + ' 件 · 按最适合的 4 个棋子平均提升排序'));
    if (!shown.length) list.appendChild(msg(all.length ? '没有符合筛选的装备' : '还没有这类装备的统计'));
    const grid = el('div', 'h-irows');
    shown.forEach((r) => {
      const hs = el('div', 'h-irow-holders');
      r.holders.forEach((h) => hs.appendChild(add(el('span', 'h-ihold'), holder(h), el('span', 'h-ihold-name', h.name))));
      grid.appendChild(add(el('div', 'h-irow'), add(el('div', 'h-irow-item'), lazyIco('items', r.id, r.name, 'h-irow-ico'),
        add(el('div', 'h-irow-txt'), el('span', 'h-irow-name', r.name), isNum(r.avg_place) ? el('span', 'h-irow-meta', '均名 ' + r.avg_place.toFixed(2)) : null)), hs));
    });
    list.appendChild(grid);
  }

  // ------------------------------------------------------------ drawing

  const prep = createPrep({ S, pageHead, statLine, textFilter, compsMatch, openCard, compFor, isPinned, togglePins });
  const hub = createDataHub({ S, pageHead, textFilter, openCard: c => openCard(compFor(c)), openUnit, isPinned, togglePins });

  function drawList() {
    const list = S.els.list;
    if (!list) return;
    if (S.view === 'home') {
      if (S.st.live_enabled === false) hub(list);
      else prep(list);
      return;
    }
    if (!S.data) return;
    const f = S.view === 'comps' ? Object.assign({}, S.comps, { sel: S.comps.sel === null ? 'closed' : null }) : S.view === 'augments' ? S.augs : S.view === 'items' ? S.items : null;
    const key = JSON.stringify([S.view, S.ver, f, planPins(), T.iconsKey, S.game]);
    if (S.keys.list === key) return;
    S.keys.list = key;
    clear(list);
    if (S.view === 'comps') drawComps();
    else if (S.view === 'cards') drawCards(list);
    else if (S.view === 'augments') drawAugs(list);
    else if (S.view === 'items') drawItems(list);
  }

  function drawMain() {
    const vkey = S.view === 'home' ? (S.st.live_enabled === false ? 'hub' : 'home') : S.view + '|' + S.ver + '|' + (S.data ? 1 : 0) + '|' + (S.error || '') + '|' + S.game;
    if (S.keys.view === vkey) { drawList(); return; }
    S.keys.view = vkey;
    S.keys.list = null;
    S.els.list = null;
    const main = S.els.main;
    clear(main);
    S.node.className = 'home v-' + S.view;
    if (S.view === 'home') {  // 开局准备 needs no list data (a pin is named by it once it is there)
      S.els.list = el('div', vkey === 'hub' ? 'data-hub' : 'h-front');
      main.appendChild(S.els.list);
      drawList();
      return;
    }
    if (!S.data) {
      main.appendChild(msg(S.error ? S.error + '（30 秒后重试）' : '正在读取阵容和装备数据…', S.error ? 'block-error' : ''));
      return;
    }
    if (S.view === 'comps') buildComps(main);
    else if (S.view === 'cards') buildCards(main);
    else if (S.view === 'augments') buildAugs(main);
    else if (S.view === 'items') buildItems(main);
    else { S.els.list = el('div', 'h-front'); main.appendChild(S.els.list); }
    drawList();
  }

  function redrawNow() {
    if (!S.node || !S.node.isConnected) return;
    drawStatus();
    drawMain();
    drawModal();
  }

  function render(root, st, phase, stale, opts) {
    S.st = st || {};
    S.phase = phase;
    S.stale = stale || null;
    S.game = !!(opts && opts.game);
    if (!S.node || S.node.parentNode !== root) mount(root);
    const stamp = dataStamp(S.st);
    if (stamp !== S.dataKey && !S.loading) load(stamp);
    redrawNow();
  }
  // the 阵容表's 看卡 out of a game (comptable.js): the card over the page, with 置顶 / 取消置顶
  render.findComp = text => {
    if (S.st?.live_enabled !== false) return;
    hub.search(text);
    leavePage();
    go('home');
  };
  render.openCard = (target) => { if (S.node && S.node.isConnected) openCard(target); };
  // the comps table over a game page (comptable.js): drawn into ``box``; a portrait calls onPick(comp)
  render.compsTable = (box, onPick) => {
    S.compsLayer = compsHost(box, true, onPick);
    drawCompsHost(S.compsLayer);
  };
  return render;
})();
