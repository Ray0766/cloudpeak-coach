'use strict';

// The content pages, laid out like a stats site's: #/comps 热门阵容 (comp rows; a row opens its tabs 弈子 / 装备 /
// 三神装 / 变阵), #/units 弈子 (every unit, its recommended ordinary items and best build, its best radiant item and
// best artifact; a unit opens its item and build tables), #/items 装备评级 and #/augments 强化评级 (tier rows S-D). They are drawn into #pages while #app (the
// full view, app.js) is hidden: html.pg-on. Data: /api/pages/* (cloudpeak/pages.py; the rules are there). Their bar
// (#pnav) is nav.js's: the panel's nav, and 回到对局 while a game is on. A page opens during a game too, in place of the
// game view; the game view comes back with 回到对局, or by itself when the game moves on (app.js gameMoved drops the
// address, the hashchange closes the page). Pins are the plan's pre-game pins (core.js savePlan). Everything from the API
// goes in with textContent; nothing global but what core.js (and nav.js) has.

(() => {
  if (typeof window === 'undefined' || typeof document === 'undefined' || !document.getElementById) return;
  const ROUTES = { comps: '热门阵容', units: '弈子', items: '装备评级', augments: '强化评级' };
  const SUBS = {
    comps: '按统计评级的阵容：点开一行看弈子、装备、三神装和变阵；置顶会进赛前置顶',
    units: '每个弈子的出场率、排名、推荐的普通装备、光明装备和神器：点开一行看它的全部装备和三件套',
    items: '装备的名次差：放在它的使用者身上，和这些弈子不带它时相比的平均排名变化，按全部装备的中位数分档',
    augments: '强化的评级，可按出现阶段看：同一个强化在 2-1、3-2、4-2 可能评级不同',
  };
  const STALE_MS = 300000;  // a page's data is fetched again when entered this long after it was
  const LETTERS = ['S', 'A', 'B', 'C', 'D'];
  const L_ORDER = { S: 0, A: 1, B: 2, C: 3, D: 4 };
  const RARITIES = [['', '全部'], ['silver', '白银'], ['gold', '黄金'], ['prismatic', '棱彩']];
  const CONTEST = '出场率：全部玩家的棋盘里用这套的比例，越高越容易和别人抢同一批棋子';
  // 热门阵容 in two columns from this width (pages.css): an opened comp's tables go under its row, both columns wide
  const WIDE = window.matchMedia ? window.matchMedia('(min-width: 1900px)') : null;
  const BY_LETTER = () => ({ key: 'letter', dir: 1 });  // tables open best letter first (S, then by 名次差)

  const P = {
    route: null,
    data: {}, error: {}, at: {}, loading: {},
    detail: {},          // 'comp:<key>' | 'unit:<id>' -> payload | {error} | {loading: true}
    els: {},
    pins: '',
    ui: {
      comps: { text: '', tier: '', style: '', open: null, tab: 'units', stars: true, carrier: true, q: '', sort: BY_LETTER(), copies: {} },
      units: { text: '', cost: '', sort: { key: 'pick', dir: -1 }, open: null, tab: 'items', kind: '', q: '', tsort: BY_LETTER() },
      items: { kind: '', text: '', sel: null },
      augments: { rarity: 'silver', stage: '', text: '', sel: null },
    },
  };

  // ------------------------------------------------------------ small pieces

  function pct(v) { return isNum(v) ? (Math.round(v * 1000) / 10) + '%' : '—'; }
  function fix2(v) { return isNum(v) ? v.toFixed(2) : '—'; }
  function signed(v) { return isNum(v) ? (v > 0 ? '+' : '') + v.toFixed(2) : '—'; }
  function cost(c) { return 'c' + Math.min(Math.max(isNum(c) ? c : 1, 1), 5); }
  function lower(s) { return String(s || '').toLowerCase(); }

  function letter(l) { return el('span', 'pg-l ' + (l ? 'l-' + l : 'l-none'), l || '—'); }

  function face(u, size, cls) {
    const name = (u && u.name) || '?';
    const box = el('span', 'pg-face ' + cost(u && u.cost) + (size ? ' s' + size : '') + (cls ? ' ' + cls : ''));
    box.title = name;
    if (u && hasIcon('champions', u.id)) {
      const img = el('img');
      img.alt = name;
      img.src = iconUrl('champions', u.id);
      box.appendChild(img);
    } else {
      box.classList.add('no-icon');
      box.appendChild(el('span', '', name));
    }
    return box;
  }

  function icon(kind, it, size) {
    const name = (it && it.name) || (it && it.id) || '?';
    if (!it || !hasIcon(kind, it.id)) {
      const t = el('span', 'pg-ico-name', name);
      t.title = name;
      return t;
    }
    const img = el('img', 'pg-ico' + (size ? ' s' + size : ''));
    img.alt = name;
    img.title = name;
    img.src = iconUrl(kind, it.id);
    return img;
  }

  function stars(n) { return el('span', 'pg-stars' + (n >= 3 ? ' s3' : ''), n ? '★'.repeat(Math.min(n, 4)) : ''); }

  // Enter / Space on a focusable row does what a click does
  function pressable(node, label, expanded, onPress) {
    node.tabIndex = 0;
    node.setAttribute('role', 'button');
    node.setAttribute('aria-expanded', expanded ? 'true' : 'false');
    if (label) node.setAttribute('aria-label', label);
    node.addEventListener('keydown', (ev) => {
      if (ev.target !== node || (ev.key !== 'Enter' && ev.key !== ' ')) return;
      ev.preventDefault();
      onPress();
    });
  }

  // a 名次差 relative to a median, in words: -0.25 -> 好 0.25 名, 0.05 -> 差 0.05 名
  function rel(x) { return x < 0 ? '好 ' + (-x).toFixed(2) + ' 名' : '差 ' + x.toFixed(2) + ' 名'; }

  // the item tiers' captions from the server's edges ([[letter, at most this over the median], ...]; the last
  // letter is the rest)
  function itemCaption(t, edges) {
    const i = (edges || []).findIndex((e) => e[0] === t);
    const lo = i > 0 ? edges[i - 1][1] : (i < 0 && edges && edges.length ? edges[edges.length - 1][1] : null);
    const hi = i >= 0 ? edges[i][1] : null;
    if (lo === null && hi === null) return '';
    if (lo === null) return '比全部装备的中位数' + rel(hi) + (hi < 0 ? '以上' : '以内');
    if (hi === null) return '比中位数' + rel(lo) + (lo > 0 ? '以上' : '以内');
    if (lo < 0 && hi <= 0) return '比中位数好 ' + (-hi).toFixed(2) + '–' + (-lo).toFixed(2) + ' 名';
    if (lo >= 0) return '比中位数差 ' + lo.toFixed(2) + '–' + hi.toFixed(2) + ' 名';
    return '在中位数上下（' + rel(lo) + '到' + rel(hi) + '）';
  }

  function hex(u) {
    const box = el('span', 'pg-hex ' + cost(u && u.cost));
    if (u && hasIcon('champions', u.id)) {
      const img = el('img');
      img.alt = u.name || '';
      img.src = iconUrl('champions', u.id);
      box.appendChild(img);
    } else box.appendChild(el('span', 'pg-hex-in', (u && u.name) || '?'));
    if (u) box.title = u.name || '';
    return box;
  }

  function seg(options, value, onPick) {
    const box = el('div', 'app-seg');
    options.forEach(([v, t]) => box.appendChild(btn(t, v === value ? 'on' : '', () => onPick(v))));
    return box;
  }

  function tabs(options, value, onPick) {
    const box = el('div', 'app-tabs');
    options.forEach(([v, t]) => {
      const b = el('button', v === value ? 'on' : '', t);
      b.type = 'button';
      b.dataset.tab = v;
      b.addEventListener('click', () => onPick(v));
      box.appendChild(b);
    });
    return box;
  }

  function search(placeholder, value, onInput, cls) {
    const wrap = el('label', 'pg-search' + (cls ? ' ' + cls : ''));
    const i = el('input');
    i.type = 'search';
    i.placeholder = placeholder;
    i.autocomplete = 'off';
    i.value = value || '';
    i.addEventListener('input', () => onInput(i.value || ''));
    wrap.appendChild(i);
    return wrap;
  }

  function toggle(label, on, onChange) {
    const l = el('label', 'pg-toggle');
    const c = el('input');
    c.type = 'checkbox';
    c.checked = !!on;
    c.addEventListener('change', () => onChange(c.checked));
    add(l, c, label);
    return l;
  }

  function msg(text, isError, retry) {
    const m = el('div', 'pg-msg' + (isError ? ' error' : ''), text);
    if (retry) m.appendChild(add(el('span', ''), ' ', btn('重试', 'app-btn', retry)));
    return m;
  }

  function diffCell(v) {
    return el('span', 'pg-num ' + (isNum(v) ? (v <= -0.1 ? 'pg-good' : v >= 0.1 ? 'pg-bad' : '') : 'pg-dim'), signed(v));
  }

  async function copy(text, button) {
    let ok = false;
    try {
      await navigator.clipboard.writeText(text);
      ok = true;
    } catch (e) {
      const area = document.createElement('textarea');
      area.value = text;
      document.body.appendChild(area);
      area.select();
      try { ok = document.execCommand('copy'); } catch (err) { ok = false; }
      area.remove();
    }
    const was = button.textContent;
    button.textContent = ok ? '已复制' : '复制失败';
    button.title = ok ? '在客户端的阵容规划里粘贴导入' : '';
    setTimeout(() => { button.textContent = was; }, 2200);
  }

  // ------------------------------------------------------------ a sortable table

  // cols: [{key, label, cell(row) -> node, value(row) -> number|null (sortable), dir (first click), title, subj}]
  function sortValue(col, r) {
    if (col.key === 'letter') return r.letter ? L_ORDER[r.letter] * 100 + (isNum(r.diff) ? r.diff : 50) : null;
    return col.value ? col.value(r) : null;
  }

  function sortRows(rows, cols, sort) {
    const col = cols.find((c) => c.key === sort.key);
    if (!col) return rows;
    return rows.map((r, i) => [r, i]).sort((a, b) => {
      const va = sortValue(col, a[0]);
      const vb = sortValue(col, b[0]);
      if (va === null && vb === null) return a[1] - b[1];
      if (va === null) return 1;
      if (vb === null) return -1;
      return (va - vb) * sort.dir || a[1] - b[1];
    }).map((x) => x[0]);
  }

  function statCols(rows, keys) {
    const all = {
      letter: { key: 'letter', label: '评级', dir: 1, cell: (r) => letter(r.letter), title: '评级按名次差' },
      avg: { key: 'avg', label: '排名', dir: 1, value: (r) => r.avg, cell: (r) => el('span', 'pg-num', fix2(r.avg)), title: '带上它时的平均排名' },
      diff: { key: 'diff', label: '名次差', dir: 1, value: (r) => r.diff, cell: (r) => diffCell(r.diff), title: '带上它的平均排名 − 不带它的平均排名，负数更好' },
      top4: { key: 'top4', label: '前四率', dir: -1, value: (r) => r.top4, cell: (r) => el('span', 'pg-num', pct(r.top4)) },
      win: { key: 'win', label: '登顶率', dir: -1, value: (r) => r.win, cell: (r) => el('span', 'pg-num', pct(r.win)) },
      pick: { key: 'pick', label: '出场率', dir: -1, value: (r) => r.pick, cell: (r) => el('span', 'pg-num', pct(r.pick)) },
    };
    // a column no row has a value for is left out (the source has none for this table)
    return keys.map((k) => all[k]).filter((c) => c.key === 'letter' || rows.some((r) => isNum(r[c.key])));
  }

  function table(rows, cols, sort, onSort) {
    const box = el('div', 'pg-tbox');
    const t = el('table', 'pg-table');
    const head = el('tr');
    cols.forEach((c) => {
      const th = el('th', (c.subj ? '' : 'sortable') + (sort.key === c.key ? ' sorted' : ''), c.label);
      if (c.title) th.title = c.title;
      if (!c.subj) {
        if (sort.key === c.key) th.appendChild(el('span', 'arrow', sort.dir > 0 ? '▲' : '▼'));
        th.addEventListener('click', () => onSort(sort.key === c.key ? { key: c.key, dir: -sort.dir } : { key: c.key, dir: c.dir || 1 }));
      }
      head.appendChild(th);
    });
    t.appendChild(add(el('thead'), head));
    const body = el('tbody');
    sortRows(rows, cols, sort).forEach((r) => {
      const tr = el('tr');
      cols.forEach((c) => tr.appendChild(add(el('td', c.subj ? 'subj' : ''), c.cell(r))));
      body.appendChild(tr);
    });
    t.appendChild(body);
    box.appendChild(t);
    return box;
  }

  function unitCell(u, star) {
    return add(el('div', 'pg-cell'), face(u, 28), star ? stars(star) : null, el('span', 'pg-cell-name', u.name));
  }

  function itemCell(it) { return add(el('div', 'pg-cell'), icon('items', it, 28), el('span', 'pg-cell-name', it.name)); }

  function matches(text, ...names) {
    const q = lower(text).trim();
    return !q || names.flat(2).some((n) => lower(n).includes(q) || nameMatches(n, q));
  }

  // ------------------------------------------------------------ data

  async function getJSON(url) {
    const r = await fetch(url);
    let d = null;
    try { d = await r.json(); } catch (e) { d = null; }
    if (routeMissing(r, d)) {  // the running program has no such route: it is older than this page (core.js; the line under the bar)
      noteRouteMissing();
      if (typeof syncPnav === 'function') syncPnav();
      throw new Error('正在运行的程序还没有这一页的数据（见上面一行）');
    }
    if (!r.ok || !d || d.error) throw new Error((d && d.error) || ('读取失败（HTTP ' + r.status + '）'));
    return d;
  }

  async function load(route) {
    if (P.loading[route]) return;
    P.loading[route] = true;
    const version = revision;
    try {
      const result = await getJSON('/api/pages/' + route);
      if (version !== revision) { P.loading[route] = false; load(route); return; }
      P.data[route] = result;
      P.error[route] = null;
    } catch (e) {
      P.error[route] = String(e.message || e);
    }
    P.loading[route] = false;
    P.at[route] = Date.now();
    if (P.route === route) drawList();
  }

  async function loadDetail(key, url, redraw) {
    if (P.detail[key] && !P.detail[key].error) return;
    P.detail[key] = { loading: true };
    const detail = P.detail;
    try { detail[key] = await getJSON(url); } catch (e) { detail[key] = { error: String(e.message || e) }; }
    if (detail !== P.detail) return;
    redraw();
  }

  // ------------------------------------------------------------ the shell: route, nav, skeleton

  function routeFromHash() {
    const m = /^#\/([a-z]+)/.exec(window.location.hash || '');
    return m && ROUTES[m[1]] ? m[1] : null;
  }

  function markNav() {
    const nav = document.getElementById('pnav');
    if (!nav) return;
    nav.querySelectorAll('.pn-link').forEach((a) => a.classList.toggle('on', a.dataset.route === (P.route || 'home')));
    if (typeof syncPnav === 'function') syncPnav();  // 回到对局 while a game is on
  }

  function show() {
    const route = routeFromHash();
    const root = document.getElementById('pages');
    const was = P.route;
    P.route = route;
    document.documentElement.classList.toggle('pg-on', !!route);
    if (route) document.documentElement.dataset.pg = route;
    else delete document.documentElement.dataset.pg;
    markNav();
    if (!root) return;
    if (!route) { clear(root); P.els = {}; return; }
    if (route !== was) {
      mount(root, route);
      window.scrollTo(0, 0);
    }
    if (!P.data[route] || Date.now() - (P.at[route] || 0) > STALE_MS) load(route);
  }

  function mount(root, route) {
    clear(root);
    P.els = {};
    const wrap = el('div', 'pg-wrap pg-page-' + route);  // its title and tool row: the app's (app.css app-head, app-seg, app-tabs, app-btn)
    const switcher = typeof subNav === 'function' ? subNav(route, '#/' + route) : null;
    const headRow = add(el('div', 'app-head-row'), el('h1', 'app-title', ROUTES[route]), switcher);
    const head = add(el('header', 'app-head'), headRow, el('div', 'app-sub', SUBS[route]));
    P.els.tools = el('div', 'pg-tools');
    P.els.list = el('div', 'pg-main');
    add(wrap, head, P.els.tools, P.els.list);
    root.appendChild(wrap);
    buildTools(route);
    drawList();
  }

  function buildTools(route) {
    const tools = P.els.tools;
    clear(tools);
    if (route === 'comps') {
      const u = P.ui.comps;
      add(tools, search('支持搜索 弈子 / 装备 / 羁绊', u.text, (v) => { u.text = v; drawList(); }));
      P.els.toolsRest = el('div', 'pg-tools-rest');
      P.els.toolsRest.style.display = 'contents';
      tools.appendChild(P.els.toolsRest);
    } else if (route === 'units') {
      const u = P.ui.units;
      add(tools, search('搜索弈子或羁绊', u.text, (v) => { u.text = v; drawList(); }));
      P.els.toolsRest = el('div', '');
      P.els.toolsRest.style.display = 'contents';
      tools.appendChild(P.els.toolsRest);
    } else if (route === 'items') {
      const u = P.ui.items;
      P.els.toolsRest = el('div', '');
      P.els.toolsRest.style.display = 'contents';
      add(tools, P.els.toolsRest, search('搜索装备', u.text, (v) => { u.text = v; drawList(); }));
    } else {
      const u = P.ui.augments;
      P.els.toolsRest = el('div', '');
      P.els.toolsRest.style.display = 'contents';
      add(tools, P.els.toolsRest, search('搜索强化', u.text, (v) => { u.text = v; drawList(); }));
    }
  }

  // the parts of the tool row that depend on the data (tier / style / cost / kind options), redrawn with the list
  function drawToolsRest(route, d) {
    const rest = P.els.toolsRest;
    if (!rest) return;
    clear(rest);
    if (route === 'comps') {
      const u = P.ui.comps;
      const styles = [];
      d.comps.forEach((c) => { if (c.style && !styles.includes(c.style)) styles.push(c.style); });
      add(rest, seg([['', '全部']].concat(LETTERS.filter((t) => d.comps.some((c) => c.tier === t)).map((t) => [t, t])), u.tier, (v) => { u.tier = v; drawList(); }));
      const sel = el('select', 'pg-select');
      [['', '全部节奏']].concat(styles.map((s) => [s, s])).forEach(([v, t]) => { const o = el('option', '', t); o.value = v; sel.appendChild(o); });
      sel.value = u.style;
      sel.addEventListener('change', () => { u.style = sel.value; drawList(); });
      rest.appendChild(sel);
    } else if (route === 'units') {
      const u = P.ui.units;
      const costs = [];
      d.units.forEach((x) => { if (isNum(x.cost) && !costs.includes(x.cost)) costs.push(x.cost); });
      costs.sort((a, b) => a - b);
      add(rest, seg([['', '全部费用']].concat(costs.map((c) => [String(c), c + ' 费'])), u.cost, (v) => { u.cost = v; drawList(); }));
      const sel = el('select', 'pg-select pg-sortsel');
      [['pick', '按出场率'], ['avg', '按平均排名'], ['top4', '按前四率'], ['win', '按登顶率']].forEach(([v, t]) => { const o = el('option', '', t); o.value = v; sel.appendChild(o); });
      sel.value = u.sort.key;
      sel.addEventListener('change', () => { u.sort = { key: sel.value, dir: sel.value === 'avg' ? 1 : -1 }; drawList(); });
      rest.appendChild(sel);
    } else if (route === 'items') {
      const u = P.ui.items;
      rest.appendChild(tabs([['', '全部']].concat(d.kinds || []), u.kind, (v) => { u.kind = v; u.sel = null; drawList(); }));
    } else {
      const u = P.ui.augments;
      rest.appendChild(tabs(RARITIES, u.rarity, (v) => { u.rarity = v; u.sel = null; drawList(); }));
      rest.appendChild(seg([['', '全部阶段']].concat((d.stages || []).map((s) => [s, s])), u.stage, (v) => { u.stage = v; u.sel = null; drawList(); }));
    }
  }

  // the row that has the keyboard focus, as a selector that finds it again once the list is drawn anew
  function focusedRow(box) {
    const a = document.activeElement;
    if (!a || !box.contains(a)) return null;
    if (a.classList.contains('pg-urow') && a.dataset.unit) return '.pg-urow[data-unit="' + CSS.escape(a.dataset.unit) + '"]';
    const card = a.classList.contains('pg-chead') && a.closest('.pg-comp');
    return card ? '.pg-comp[data-key="' + CSS.escape(card.dataset.key) + '"] .pg-chead' : null;
  }

  function drawList() {
    const route = P.route;
    const box = P.els.list;
    if (!route || !box) return;
    const focus = focusedRow(box);
    drawListInto(route, box);
    const again = focus && box.querySelector(focus);
    if (again) again.focus({ preventScroll: true });
  }

  function drawListInto(route, box) {
    clear(box);
    const d = P.data[route];
    if (!d) {
      box.appendChild(P.error[route] ? msg(P.error[route], true, () => load(route)) : msg('正在读取…'));
      return;
    }
    drawToolsRest(route, d);
    if (P.error[route]) box.appendChild(msg('刷新失败，显示的是上一次的数据：' + P.error[route], true, () => load(route)));
    if (route === 'comps') drawComps(box, d);
    else if (route === 'units') drawUnits(box, d);
    else if (route === 'items') drawItems(box, d);
    else drawAugments(box, d);
    box.appendChild(el('div', 'pg-ready'));
  }

  // ------------------------------------------------------------ 热门阵容

  function isPinned(c) { const pins = planPins(); return c.ids.some((id) => pins.includes(id)); }

  async function toggleCompPin(c, button) {
    button.disabled = true;
    await togglePin(c.key, c.ids);
    button.disabled = false;
    refreshPins();
  }

  function pinButton(c) {
    const on = isPinned(c);
    const b = btn(on ? '已置顶' : '置顶', 'app-btn' + (on ? ' solid' : ''), (ev) => { ev.stopPropagation(); toggleCompPin(c, b); },
      on ? '从赛前置顶里移除' : '加入赛前置顶（进游戏后优先推荐）');
    b.dataset.pin = c.key;
    return b;
  }

  function refreshPins() {
    P.pins = JSON.stringify(planPins());
    if (P.route !== 'comps' || !P.data.comps || !P.els.list) return;
    P.els.list.querySelectorAll('[data-pin]').forEach((b) => {
      const c = P.data.comps.comps.find((x) => x.key === b.dataset.pin);
      if (!c) return;
      const on = isPinned(c);
      b.textContent = on ? '已置顶' : '置顶';
      b.classList.toggle('solid', on);
      b.title = on ? '从赛前置顶里移除' : '加入赛前置顶（进游戏后优先推荐）';
      const card = b.closest('.pg-comp');
      if (card) card.classList.toggle('pinned', on);
    });
  }

  function compMatches(c, u) {
    if (u.tier && c.tier !== u.tier) return false;
    if (u.style && c.style !== u.style) return false;
    return matchComp(c, u.text) || matches(u.text, c.name, c.units.map((x) => x.name), c.units.map((x) => x.items.map((i) => i.name)), c.traits.map((t) => t.name));
  }

  // how the player gets the statistics an empty page lacks is the server's (pages.refetch): the command from source,
  // the tray's 重新取数据 in the packaged app
  function refetchSaid(d) { return d && d.refetch ? '：' + d.refetch : ''; }

  // one row per comp (pages.comp_rows: a copy merged into another row has ``of``, its row lists them in ``copies``): the
  // copies show right under their row while its 同一套 button is open, or on their own when only they match the filter
  function listed(d, u) {
    const hits = d.comps.filter((c) => compMatches(c, u));
    const hit = new Set(hits.map((c) => c.key));
    const by = new Map(d.comps.map((c) => [c.key, c]));
    const out = [];
    hits.forEach((c) => {
      if (c.of && hit.has(c.of)) return;  // shown under its row (when open)
      out.push(c);
      if (!c.of && u.copies[c.key]) (c.copies || []).forEach((k) => { if (hit.has(k)) out.push(by.get(k)); });
    });
    return out;
  }

  function drawComps(box, d) {
    const u = P.ui.comps;
    const shown = listed(d, u);
    const count = el('div', 'app-count', shown.filter((c) => !c.of).length + ' / ' + d.comps.filter((c) => !c.of).length + ' 套');
    if (P.els.toolsRest) P.els.toolsRest.appendChild(count);
    if (u.text.trim() && T.state?.live_enabled === false) {
      const find = btn('在数据大厅搜索「' + u.text.slice(0, 28) + '」· 含攻略和独立变阵', 'app-btn', () => {
        renderHome.findComp(u.text);
      });
      box.appendChild(find);
    }
    if (!d.comps.length) { box.appendChild(msg('还没有阵容统计' + refetchSaid(d))); return; }
    if (!shown.length) { box.appendChild(msg('没有符合筛选的阵容')); return; }
    const list = el('div', 'pg-list');
    const two = !!(WIDE && WIDE.matches);
    const at = shown.findIndex((c) => c.key === u.open);
    // the open comp's tables: right under its card; in two columns under its row (after the row's second card)
    const after = at < 0 ? -1 : (two ? Math.min(at - (at % 2) + 1, shown.length - 1) : at);
    shown.forEach((c, i) => {
      list.appendChild(compRow(c));
      if (i === after) list.appendChild(compDetailBox(shown[at], two ? (at % 2 ? 'right' : 'left') : ''));
    });
    box.appendChild(list);
    if (d.rules) box.appendChild(el('div', 'pg-note', d.rules.diff + '；' + d.rules.letter));
  }

  function compRow(c) {
    const u = P.ui.comps;
    const open = u.open === c.key;
    const card = el('article', 'pg-comp' + (isPinned(c) ? ' pinned' : '') + (open ? ' open' : '') + (c.of ? ' copy' : ''));
    card.dataset.key = c.key;
    const head = el('div', 'pg-chead');
    head.addEventListener('click', (ev) => {
      if (ev.target && ev.target.closest && ev.target.closest('button')) return;
      openComp(c);
    });
    pressable(head, c.name + (open ? '，收起' : '，展开'), open, () => openComp(c));
    // left: the carry in a hexagon over its faded portrait, the tier dot on the hexagon's foot
    const art = el('div', 'pg-art');
    if (c.carry && hasIcon('champions', c.carry.id)) {
      const bg = el('div', 'pg-art-bg');
      bg.style.backgroundImage = 'url("' + iconUrl('champions', c.carry.id) + '")';
      art.appendChild(bg);
    }
    art.appendChild(add(el('div', 'pg-hexwrap'), hex(c.carry), c.tier ? letter(c.tier) : null));
    // middle: title, play style, difficulty; traits; units
    const head0 = c.of ? (P.data.comps.comps || []).find((x) => x.key === c.of) : null;
    const title = add(el('div', 'pg-ctitle'), el('span', 'pg-cname', c.name),
      head0 ? el('span', 'pg-tag pg-copy-of', '同一套：并入「' + head0.name + '」') : null, c.style ? el('span', 'pg-tag', c.style) : null,
      c.difficulty ? el('span', 'pg-tag d-' + c.difficulty, c.difficulty) : null);
    const traits = el('div', 'pg-traits');
    c.traits.forEach((t) => {
      // the count the row's units give; "+" when the comp's statistics reach a higher tier (an emblem or another source)
      const chip = add(el('span', 'pg-trait st' + Math.min(Math.max(t.style || 1, 1), 4)),
        el('b', '', (isNum(t.count) ? String(t.count) : '·') + (isNum(t.need) ? '+' : '')), el('span', '', t.name));
      chip.title = t.name + (isNum(t.count) ? ' ' + t.count : '') + (isNum(t.need) ? '（成型时到 ' + t.need + '，差的要靠纹章等补上）' : '');
      traits.appendChild(chip);
    });
    const units = el('div', 'pg-units');
    c.units.forEach((x) => {
      const items = el('div', 'pg-u-items');
      x.items.forEach((it) => items.appendChild(icon('items', it, 16)));
      const pic = add(el('div', 'pg-u-pic'), face(x, 36), x.star >= 3 ? stars(x.star) : null);
      const unit = add(el('div', 'pg-u' + (x.items.length ? ' has-items' : '')), pic, items, el('span', 'pg-u-name', x.name));
      unit.title = x.name + (x.star >= 3 ? ' ' + x.star + '星' : '') + (x.items.length ? '：' + x.items.map((i) => i.name).join('、') : '');
      units.appendChild(unit);
    });
    const main = add(el('div', 'pg-cmain'), title, traits, units);
    // right: pin, copy and open; the four stats
    const copies = (c.copies || []).length;
    const acts = add(el('div', 'pg-acts'), pinButton(c),
      copies ? btn('同一套 +' + copies + (u.copies[c.key] ? ' ▴' : ' ▾'), 'app-btn pg-copies', (ev) => { ev.stopPropagation(); u.copies[c.key] = !u.copies[c.key]; drawList(); },
        '同一套阵容的其他 ' + copies + ' 种配法（同主C、同主羁绊、大部分棋子一样，或同名），列表里只留这一条') : null,
      c.code ? btn('复制代码', 'app-btn', (ev) => { ev.stopPropagation(); copy(c.code, ev.currentTarget); }, '复制阵容规划代码，在客户端粘贴导入') : null,
      btn(open ? '收起 ▴' : '展开 ▾', 'pg-chev', (ev) => { ev.stopPropagation(); openComp(c); }));
    const stat = (label, value, tip) => { const s = add(el('div', 'pg-stat'), el('span', '', label), el('b', '', value)); if (tip) s.title = tip; return s; };
    const side = add(el('div', 'pg-side'), acts, stat('出场率', pct(c.pick), CONTEST), stat('前四率', pct(c.top4)), stat('登顶率', pct(c.win)),
      stat('平均排名', fix2(c.avg)));
    add(head, art, main, side);
    card.appendChild(head);
    return card;
  }

  // the open comp's tables: a box under its card (side '') or, two columns wide, under its row (side 'left' /
  // 'right': the column of the card it belongs to)
  function compDetailBox(c, side) {
    const det = el('div', 'pg-cdetail' + (side ? ' wide from-' + side : ''));
    det.dataset.key = c.key;
    drawCompDetail(c, det);
    return det;
  }

  function openComp(c) {
    const u = P.ui.comps;
    u.open = u.open === c.key ? null : c.key;
    u.q = '';
    drawList();
    const card = P.els.list && P.els.list.querySelector('.pg-comp[data-key="' + CSS.escape(c.key) + '"]');
    if (u.open && card && card.getBoundingClientRect().top < 56) card.scrollIntoView({ block: 'start' });
  }

  const COMP_TABS = [['units', '弈子'], ['items', '装备'], ['trios', '三神装'], ['variants', '变阵']];
  const COMP_NOTES = {
    units: '出场率 = 这套阵容的对局里有它的比例（区分星级时是这个星级的它）；名次差 = 有它的对局 vs 这套阵容的其他对局',
    items: '名次差和出场率都在这个弈子自己的对局里算：它带这件装备 vs 不带',
    items_all: '名次差和出场率在这套阵容的全部对局里算：场上有这件装备 vs 没有',
    trios: '名次差和出场率都在这个弈子自己的对局里算：正好这三件 vs 其他',
    variants: '名次差：这个变阵的平均排名 − 这套阵容其他对局的平均排名',
  };

  function drawCompDetail(c, box) {
    const key = 'comp:' + c.key;
    const redraw = () => {
      const det = P.els.list && P.els.list.querySelector('.pg-cdetail[data-key="' + CSS.escape(c.key) + '"]');
      if (det) drawCompDetail(c, det);
    };
    clear(box);
    const d = P.detail[key];
    if (!d) { loadDetail(key, '/api/pages/comp?key=' + encodeURIComponent(c.key), redraw); box.appendChild(msg('正在读取…')); return; }
    if (d.loading) { box.appendChild(msg('正在读取…')); return; }
    if (d.error) { box.appendChild(msg(d.error, true, () => { P.detail[key] = null; redraw(); })); return; }
    const u = P.ui.comps;
    const have = COMP_TABS.filter(([k]) => (d[k] || []).length || (k === 'units' && d.units_any.length) || (k === 'items' && d.items_all.length));
    if (!have.length) { box.appendChild(msg('这套阵容还没有细分数据')); return; }
    // the tab chosen on another comp may have no data here: the first tab this comp has
    if (!have.some(([k]) => k === u.tab)) u.tab = have[0][0];
    const tools = el('div', 'pg-detail-tools');
    tools.appendChild(tabs(have, u.tab, (v) => { u.tab = v; u.q = ''; u.sort = BY_LETTER(); redraw(); }));
    const s = search('搜索弈子或装备', u.q, (v) => { u.q = v; drawRows(); }, 'small');
    tools.appendChild(s);
    if (u.tab === 'units') tools.appendChild(toggle('区分星级', u.stars, (v) => { u.stars = v; drawRows(); }));
    if (u.tab === 'items') tools.appendChild(toggle('区分装备携带者', u.carrier, (v) => { u.carrier = v; drawRows(); }));
    box.appendChild(tools);
    const holder = el('div', 'pg-tholder');
    box.appendChild(holder);
    function drawRows() {
      clear(holder);
      let rows;
      let cols;
      const STATS = ['letter', 'pick', 'avg', 'diff', 'top4', 'win'];  // the reference's order: 评级, 出场率, 排名, 名次差, 前四率, 登顶率
      if (u.tab === 'units') {
        rows = (u.stars ? d.units : d.units_any).filter((r) => matches(u.q, r.unit.name));
        cols = [{ key: 'subj', label: '弈子', subj: true, cell: (r) => unitCell(r.unit, r.star) }].concat(statCols(rows, STATS));
      } else if (u.tab === 'items') {
        if (u.carrier) {
          rows = d.items.filter((r) => matches(u.q, r.unit.name, r.item.name));
          cols = [{ key: 'subj', label: '装备', subj: true, cell: (r) => add(el('div', 'pg-cell'), face(r.unit, 28), icon('items', r.item, 28), el('span', 'pg-cell-name', r.item.name)) }];
        } else {
          rows = d.items_all.filter((r) => matches(u.q, r.item.name));
          cols = [{ key: 'subj', label: '装备', subj: true, cell: (r) => itemCell(r.item) }];
        }
        cols = cols.concat(statCols(rows, STATS));
      } else if (u.tab === 'trios') {
        rows = d.trios.filter((r) => matches(u.q, r.unit.name, r.items.map((i) => i.name)));
        cols = [{ key: 'subj', label: '三神装', subj: true,
          cell: (r) => add(el('div', 'pg-cell'), face(r.unit, 28), el('span', 'sep', '·'), r.items.map((i) => icon('items', i, 28))) }]
          .concat(statCols(rows, STATS));
      } else {
        rows = d.variants.filter((r) => matches(u.q, r.units.map((x) => x.name), r.dropped.map((x) => x.name)));
        cols = [{ key: 'subj', label: '阵容（绿框 = 多出的弈子，灰 = 少了的）', subj: true,
          cell: (r) => add(el('div', 'pg-faces'), r.units.map((x) => face(x, 28, x.added ? 'added' : '')), r.dropped.map((x) => face(x, 28, 'dropped'))) }]
          .concat(statCols(rows, STATS));
      }
      if (!rows.length) { holder.appendChild(msg(u.q ? '没有符合搜索的行' : '这套阵容没有这项数据')); return; }
      holder.appendChild(table(rows, cols, u.sort, (sort) => { u.sort = sort; drawRows(); }));
      const note = COMP_NOTES[u.tab === 'items' && !u.carrier ? 'items_all' : u.tab];
      if (note) holder.appendChild(el('div', 'pg-note', note));
    }
    drawRows();
  }

  // ------------------------------------------------------------ 弈子

  const UNIT_COLS = [['pick', '出场率', -1], ['avg', '平均排名', 1], ['top4', '前四率', -1], ['win', '登顶率', -1]];

  // a recommended item: its icon, its 名次差 inside the unit's three-item boards in the tooltip; the ones only
  // there because the unit carries them most (fewer than three better ones) after a 常用 mark
  function recCell(x) {
    const rec = el('div', 'a-rec');
    rec.dataset.label = '推荐普通装备';
    const better = x.rec.filter((it) => !it.common);
    const common = x.rec.filter((it) => it.common);
    better.forEach((it) => {
      const i = icon('items', it, 28);
      i.title = it.name + '：名次差 ' + signed(it.diff) + '（在它带满三件装备的对局里，带它 vs 不带）';
      rec.appendChild(i);
    });
    if (common.length) {
      const mark = el('span', 'pg-common', '常用');
      mark.title = '带上更好的装备不足三件，补上它最常带的成装';
      rec.appendChild(mark);
      common.forEach((it) => {
        const i = icon('items', it, 28);
        i.classList.add('common');
        i.title = it.name + '：常用（它最常带的成装之一）';
        rec.appendChild(i);
      });
    }
    if (!x.rec.length) rec.appendChild(el('span', 'pg-dim', '—'));
    return rec;
  }

  function buildCell(x) {
    const build = el('div', 'a-build');
    build.dataset.label = '最佳三件';
    if (!x.build) { build.appendChild(el('span', 'pg-dim', '—')); return build; }
    x.build.items.forEach((it) => build.appendChild(icon('items', it, 28)));
    if (x.build.common) build.appendChild(el('span', 'pg-common', '常用'));
    build.title = x.build.items.map((i) => i.name).join(' + ') + (isNum(x.build.diff) ? '：名次差 ' + signed(x.build.diff) + '（和它其他三件套相比）' : '')
      + (x.build.common ? '；没有足够常见的三件套可比，这是最常见的一套' : '');
    return build;
  }

  // its best radiant item / artifact (pages.special_items: over all its boards, better with it than without; null when
  // none is): the icon and the name, how much better and over how many games in the tooltip, 「—」 when there is none
  const SPECIAL = { radiant: '推荐光装', artifact: '推荐神器' };

  function specialTip(s) {
    return s.item.name + '：这个弈子带它时平均名次好 ' + (isNum(s.diff) ? Math.abs(s.diff).toFixed(2) : '?') + ' 名'
      + (isNum(s.games) ? '（' + s.games + ' 局）' : '') + (s.letter ? '，评级 ' + s.letter : '');
  }

  function specialCell(x, kind) {
    const c = el('div', 'a-' + kind + ' a-special');
    c.dataset.label = SPECIAL[kind];
    const s = x[kind];
    if (!s || !s.item) { c.appendChild(el('span', 'pg-dim', '—')); return c; }
    add(c, hasIcon('items', s.item.id) ? icon('items', s.item, 28) : null, el('span', 'pg-sp-name', s.item.name));
    c.title = specialTip(s);
    return c;
  }

  // the opened unit's 推荐光装 / 推荐神器 above its tables
  function specialLine(x) {
    const line = el('div', 'pg-specials');
    Object.keys(SPECIAL).forEach((kind) => {
      const s = x[kind];
      const part = add(el('span', 'pg-special'), el('span', 'pg-special-lab', SPECIAL[kind]));
      if (s && s.item) {
        add(part, hasIcon('items', s.item.id) ? icon('items', s.item, 28) : null, el('b', '', s.item.name),
          el('span', 'pg-dim', '名次好 ' + (isNum(s.diff) ? Math.abs(s.diff).toFixed(2) : '?') + (isNum(s.games) ? ' · ' + s.games + ' 局' : '')));
        part.title = specialTip(s);
      } else {
        add(part, el('span', 'pg-dim', '—'));
        part.title = '没有带上后名次更好的' + (kind === 'radiant' ? '光明装备' : '神器');
      }
      line.appendChild(part);
    });
    return line;
  }

  function drawUnits(box, d) {
    const u = P.ui.units;
    const shown = d.units.filter((x) => (!u.cost || String(x.cost) === u.cost) && matches(u.text, x.name, x.traits));
    if (P.els.toolsRest) P.els.toolsRest.appendChild(el('div', 'app-count', shown.length + ' / ' + d.units.length + ' 个'));
    if (!d.units.length) { box.appendChild(msg('还没有弈子统计' + refetchSaid(d))); return; }
    const list = el('div', 'pg-ulist');
    const head = el('div', 'pg-urow head');
    const hcell = (cls, label, key, dir) => {
      const c = el('div', cls + (u.sort.key === key ? ' sorted' : ''), label + (u.sort.key === key ? (u.sort.dir > 0 ? ' ▲' : ' ▼') : ''));
      if (key) c.addEventListener('click', () => { u.sort = u.sort.key === key ? { key, dir: -u.sort.dir } : { key, dir }; drawList(); });
      if (key === 'pick') c.title = '全部玩家的棋盘里有这个弈子的比例';
      return c;
    };
    const hRec = el('div', 'a-rec', '推荐普通装备');
    const hBuild = el('div', 'a-build', '最佳三件');
    const hRad = el('div', 'a-radiant a-special', SPECIAL.radiant);
    const hArt = el('div', 'a-artifact a-special', SPECIAL.artifact);
    add(head, hcell('a-unit', '弈子'), UNIT_COLS.map(([k, label, dir]) => hcell('a-' + k, label, k, dir)), hRec, hBuild, hRad, hArt);
    hBuild.title = '它带满三件装备的对局里，常见（至少 3%）的成装三件套中名次差最好的一套（和它其他三件套相比）';
    hRec.title = '普通装备（成装）：它带满三件装备的对局里，带上更好（名次差为负）的，最好的在前；不算窃贼手套、冠冕和辅助装备';
    hRad.title = '光明装备：它的全部对局里，带上后平均名次最好的一件（只列带上比不带好的）';
    hArt.title = '神器：它的全部对局里，带上后平均名次最好的一件（只列带上比不带好的）';
    list.appendChild(head);
    if (!shown.length) list.appendChild(msg('没有符合筛选的弈子'));
    const sorted = shown.slice().sort((a, b) => {
      const va = a[u.sort.key];
      const vb = b[u.sort.key];
      if (!isNum(va) || !isNum(vb)) return isNum(va) ? -1 : isNum(vb) ? 1 : 0;
      return (va - vb) * u.sort.dir;
    });
    sorted.forEach((x) => {
      const open = u.open === x.id;
      const row = el('div', 'pg-urow body' + (open ? ' open' : ''));
      row.dataset.unit = x.id;
      const toggleOpen = () => { u.open = open ? null : x.id; u.q = ''; drawList(); };
      row.addEventListener('click', toggleOpen);
      pressable(row, x.name + (open ? '，收起' : '，展开装备表'), open, toggleOpen);
      const stat = (k, text) => { const c = el('div', 'a-' + k + ' pg-num', text); c.dataset.label = UNIT_COLS.find((col) => col[0] === k)[1]; return c; };
      // its role (compcard.unit_about: the set data's) with its cost and traits; its ability in the tooltip and the open detail
      const about = (isNum(x.cost) ? x.cost + ' 费 · ' : '') + (x.role ? x.role + ' · ' : '') + x.traits.join(' · ');
      const name = add(el('div', 'pg-uname'), el('b', '', x.name), el('span', '', about));
      name.title = x.name + '（' + about + '）' + (x.ability ? '\n技能「' + x.ability.name + '」：' + x.ability.desc : '');
      add(row, add(el('div', 'a-unit'), face(x, 34), name),
        stat('pick', pct(x.pick)), stat('avg', fix2(x.avg)), stat('top4', pct(x.top4)), stat('win', pct(x.win)), recCell(x), buildCell(x),
        specialCell(x, 'radiant'), specialCell(x, 'artifact'));
      list.appendChild(row);
      if (open) {
        const det = el('div', 'pg-udetail');
        list.appendChild(det);
        drawUnitDetail(x, det);
      }
    });
    box.appendChild(list);
    if (d.rules) {
      box.appendChild(el('div', 'pg-note', d.rules.diff + '；' + d.rules.letter));
      box.appendChild(el('div', 'pg-note', '推荐普通装备和最佳三件只在它带满三件装备的对局里比（不和它没拿装备、只当挂件的对局比）；'
        + '带上更好的不足三件时补上它最常带的成装，标「常用」；窃贼手套、冠冕和辅助装备不推荐'));
      box.appendChild(el('div', 'pg-note', '推荐光装、推荐神器：它的全部对局里带上后平均名次最好的一件光明装备、一件神器，只列带上比不带好的（局数少的先向 0 收缩再比）；没有就是「—」'));
    }
  }

  function drawUnitDetail(x, box) {
    const key = 'unit:' + x.id;
    const redraw = () => {
      const det = P.els.list && P.els.list.querySelector('.pg-urow[data-unit="' + CSS.escape(x.id) + '"] + .pg-udetail');
      if (det) drawUnitDetail(x, det);
    };
    clear(box);
    const d = P.detail[key];
    if (!d) { loadDetail(key, '/api/pages/unit?id=' + encodeURIComponent(x.id), redraw); box.appendChild(msg('正在读取…')); return; }
    if (d.loading) { box.appendChild(msg('正在读取…')); return; }
    if (d.error) { box.appendChild(msg(d.error, true, () => { P.detail[key] = null; redraw(); })); return; }
    unitTables(x, d, box, P.ui.units, redraw);
  }

  // a unit's ability, its best radiant item / artifact and its item tables - 装备 (each item), 三神装 (each three-item
  // build), 信息差 (the builds rated S / A that few play: pages.info_gaps), by kind - with the tables' tabs and filters in
  // ``u``: the 弈子 page's open row (P.ui.units) and the layer a unit on a card opens (T.unitTables, its own ``u``)
  function unitTables(x, d, box, u, redraw) {
    // its ability (the set data's text, per-star numbers joined with "/")
    if (x.ability && (x.ability.name || x.ability.desc)) {
      box.appendChild(add(el('div', 'pg-ability'), el('b', '', '技能「' + (x.ability.name || '') + '」'), el('span', 'pg-ability-text', x.ability.desc || '')));
    }
    // its best radiant item and artifact (the detail's own, else the list row's)
    box.appendChild(specialLine({ radiant: d.radiant !== undefined ? d.radiant : x.radiant, artifact: d.artifact !== undefined ? d.artifact : x.artifact }));
    const tools = el('div', 'pg-detail-tools');
    const tabList = [['items', '装备'], ['builds', '三神装']].concat(d.gaps ? [['gaps', '信息差']] : []);
    if (!tabList.some(([k]) => k === u.tab)) u.tab = 'items';
    tools.appendChild(tabs(tabList, u.tab, (v) => { u.tab = v; u.q = ''; u.tsort = BY_LETTER(); redraw(); }));
    const kinds = [['', '全部'], ['completed', '普通装备'], ['artifact', '神器'], ['emblem', '纹章'], ['radiant', '光明']]
      .filter(([k]) => !k || d.items.some((r) => r.item.kind === k));
    tools.appendChild(seg(kinds, u.kind, (v) => { u.kind = v; drawRows(); }));
    tools.appendChild(search('搜索装备', u.q, (v) => { u.q = v; drawRows(); }, 'small'));
    box.appendChild(tools);
    const holder = el('div', 'pg-tholder');
    box.appendChild(holder);
    function drawRows() {
      clear(holder);
      tools.querySelectorAll('.app-seg button').forEach((b, i) => b.classList.toggle('on', kinds[i] && kinds[i][0] === u.kind));
      const kindOk = (it) => !u.kind || it.kind === u.kind;
      let rows;
      let cols;
      if (u.tab === 'items') {
        rows = d.items.filter((r) => kindOk(r.item) && matches(u.q, r.item.name));
        cols = [{ key: 'subj', label: '装备', subj: true, cell: (r) => itemCell(r.item) }];
      } else {
        rows = (u.tab === 'gaps' ? d.gaps : d.builds).filter((r) => (!u.kind || r.items.some(kindOk)) && matches(u.q, r.items.map((i) => i.name)));
        cols = [{ key: 'subj', label: '三神装', subj: true, cell: (r) => add(el('div', 'pg-cell'), r.items.map((i) => icon('items', i, 28)),
          el('span', 'pg-cell-name pg-dim', r.items.map((i) => i.name).join(' + '))) }];
      }
      cols = cols.concat(statCols(rows, ['letter', 'pick', 'avg', 'diff', 'top4', 'win']));
      if (!rows.length) { holder.appendChild(msg(u.q || u.kind ? '没有符合筛选的行' : u.tab === 'gaps' ? '没有评级 S / A 而用的人少的三件套' : '没有这项数据')); return; }
      holder.appendChild(table(rows, cols, u.tsort, (sort) => { u.tsort = sort; drawRows(); }));
      holder.appendChild(el('div', 'pg-note', u.tab === 'items'
        ? '名次差和出场率在这个弈子的全部对局里算：带它 vs 不带（不带的对局里也有它没拿装备的，所以前排、挂件的装备常是正数）'
        : '名次差和出场率在它带满三件装备的对局里算：正好这三件 vs 它的其他三件套'));
      if (u.tab === 'gaps' && d.rules && d.rules.gap) holder.appendChild(el('div', 'pg-note', d.rules.gap));
    }
    drawRows();
  }

  // a unit on a card (一图流, the card over the home page: home.js openUnit) opens its tables in a box of its own: its
  // head (name, cost / role / traits, its own average place and pick, which the 名次差 is against), then unitTables
  // with ``ui`` (its tabs and filters: kept by the caller across redraws, returned). One drawing with the 弈子 page.
  T.unitTables = (id, box, ui) => {
    const u = ui || { tab: 'items', kind: '', q: '', tsort: BY_LETTER() };
    const key = 'unit:' + id;
    const redraw = () => { if (box.isConnected) T.unitTables(id, box, u); };
    clear(box);
    const d = P.detail[key];
    if (!d) { loadDetail(key, '/api/pages/unit?id=' + encodeURIComponent(id), redraw); box.appendChild(msg('正在读取…')); return u; }
    if (d.loading) { box.appendChild(msg('正在读取…')); return u; }
    if (d.error) { box.appendChild(msg(d.error, true, () => { P.detail[key] = null; redraw(); })); return u; }
    if (!d.name) {  // a detail the 弈子 page fetched from an older server (no row): fetched again
      P.detail[key] = null;
      loadDetail(key, '/api/pages/unit?id=' + encodeURIComponent(id), redraw);
      box.appendChild(msg('正在读取…'));
      return u;
    }
    const about = (isNum(d.cost) ? d.cost + ' 费 · ' : '') + (d.role ? d.role + ' · ' : '') + (d.traits || []).join(' · ');
    const nums = [['平均排名', fix2(d.avg)], ['登场率', pct(d.pick)], ['前四率', pct(d.top4)], ['登顶率', pct(d.win)]]
      .map(([k, v]) => add(el('span', 'pg-uhead-num'), el('span', 'pg-dim', k), el('b', '', v)));
    box.appendChild(add(el('div', 'pg-uhead'), face(d, 44), add(el('div', 'pg-uname'), el('b', '', d.name), el('span', '', about)),
      add(el('div', 'pg-uhead-nums'), nums)));
    unitTables(d, d, box, u, redraw);
    return u;
  };

  // ------------------------------------------------------------ 装备评级 / 强化评级: tier rows

  function tierRows(box, groups, caption, tileOf, selKey, onSel, detailOf) {
    const wrap = el('div', 'pg-tiers');
    LETTERS.forEach((t) => {
      const rows = groups[t] || [];
      if (!rows.length) return;
      const tiles = el('div', 'pg-tiles');
      let selRow = null;
      rows.forEach((r) => {
        const b = tileOf(r);
        b.classList.toggle('sel', r.id === selKey);
        b.addEventListener('click', () => onSel(r.id === selKey ? null : r.id));
        if (r.id === selKey) selRow = r;
        tiles.appendChild(b);
      });
      const body = add(el('div', 'pg-tbody'), caption(t) ? el('div', 'pg-tcap', caption(t)) : null, tiles, selRow ? detailOf(selRow) : null);
      wrap.appendChild(add(el('div', 'pg-trow'), el('div', 'pg-tier t-' + t, t), body));
    });
    box.appendChild(wrap);
  }

  // an item or augment as a tile; an augment's tier (silver / gold / prismatic): its icon's frame and its name's colour
  function tile(kind, r) {
    const b = el('button', 'pg-tile');
    b.type = 'button';
    b.dataset.id = r.id;
    const ic = kind === 'augments' ? augTile(r.id, r.name, r.rarity, 'pg-ico s44', { txtCls: 'pg-ico-name' }) : icon(kind, r, 44);
    add(b, ic, el('span', tierText(r.rarity).trim(), r.name));
    return b;
  }

  function drawItems(box, d) {
    const u = P.ui.items;
    const shown = d.items.filter((r) => (!u.kind || r.kind === u.kind) && matches(u.text, r.name));
    if (!d.items.length) { box.appendChild(msg('还没有装备统计' + refetchSaid(d))); return; }
    if (!shown.length) { box.appendChild(msg('没有符合筛选的装备')); return; }
    const groups = {};
    shown.forEach((r) => { (groups[r.tier] = groups[r.tier] || []).push(r); });
    // the tier is cut on the 名次差 shrunk toward 0 (rated): where the 名次差 shown would read as another tier, or
    // the two differ by 0.05 or more, both are shown
    const edges = d.edges || [];
    const tierOf = (v) => { const e = edges.find((x) => v - d.median <= x[1]); return e ? e[0] : 'D'; };
    const shrunkNote = (r) => (isNum(r.rated) && isNum(r.diff) && isNum(d.median) && (tierOf(r.diff) !== r.tier || Math.abs(r.rated - r.diff) >= 0.05)
      ? '（用得少，分档按 ' + signed(r.rated) + '）' : '');
    tierRows(box, groups, (t) => itemCaption(t, d.edges), (r) => {
      const b = tile('items', r);
      b.title = r.name + ' · 名次差 ' + signed(r.diff) + shrunkNote(r) + (r.holders.length ? ' · 最适合：' + r.holders.map((h) => h.name).join('、') : '');
      return b;
    }, u.sel, (id) => { u.sel = id; drawList(); }, (r) => {
      const holders = el('div', 'pg-holders');
      r.holders.forEach((h) => holders.appendChild(add(el('span', 'pg-holder'), face(h, 32), el('span', '', h.name), diffCell(h.diff), letter(h.letter))));
      return add(el('div', 'pg-sel'), icon('items', r, 44), add(el('div', ''),
        add(el('div', 'pg-sel-head'), el('b', '', r.name), r.kind_name ? el('span', 'pg-tag', r.kind_name) : null),
        add(el('div', 'pg-sel-stats'), add(el('span', ''), '名次差 ', diffCell(r.diff), shrunkNote(r) ? el('span', 'pg-dim', shrunkNote(r)) : null),
          add(el('span', ''), '平均排名 ', el('b', '', fix2(r.avg))), add(el('span', ''), '前四率 ', el('b', '', pct(r.top4)))),
        r.holders.length ? add(el('div', 'pg-sel-stats'), '最适合（名次差最好的弈子）：') : null, holders));
    });
    box.appendChild(el('div', 'pg-note', '名次差：每个带这件装备的弈子“带它 vs 不带它”的平均排名差的平均（用它越多的弈子占比越大）；'
      + '分档按全部装备名次差的中位数' + (isNum(d.median) ? '（' + signed(d.median) + '）' : '') + '，用它的对局少的装备先向 0 收缩再分档；点一件看它最适合的弈子'));
  }

  function drawAugments(box, d) {
    const u = P.ui.augments;
    const letterAt = (a) => (u.stage ? a.stages[u.stage] : a.letter);
    const shown = d.augments.filter((a) => (!u.rarity || a.rarity === u.rarity) && (!u.stage || a.stages[u.stage]) && matches(u.text, a.name));
    if (!d.augments.length) { box.appendChild(msg('还没有强化评级：先导入赛前笔记')); return; }
    if (!shown.length) { box.appendChild(msg('没有符合筛选的强化')); return; }
    const groups = {};
    shown.forEach((a) => { const l = letterAt(a); (groups[l] = groups[l] || []).push(a); });
    tierRows(box, groups, (t) => (d.captions || {})[t], (a) => {
      const b = tile('augments', a);
      b.title = a.name + (a.rarity_name ? ' · ' + a.rarity_name : '') + (a.desc ? '\n' + a.desc : '');
      return b;
    }, u.sel, (id) => { u.sel = id; drawList(); }, (a) => {
      const letters = el('div', 'pg-stage-letters');
      Object.keys(a.stages).forEach((s) => letters.appendChild(add(el('span', 'pg-cell'), s, letter(a.stages[s]))));
      const ic = augTile(a.id, a.name, a.rarity, 'pg-ico s44', { txtCls: 'pg-ico-name' });
      return add(el('div', 'pg-sel'), ic, add(el('div', ''),
        add(el('div', 'pg-sel-head'), el('b', tierText(a.rarity).trim(), a.name), a.rarity_name ? el('span', 'tier-tag' + tierText(a.rarity), a.rarity_name) : null, letter(a.letter)),
        letters, a.desc ? el('div', 'pg-desc', a.desc) : null));
    });
    box.appendChild(el('div', 'pg-note', u.stage ? '按 ' + u.stage + ' 的评级分档，只列这个阶段会出现的强化' : '按总评级分档；选一个阶段看那个阶段的评级'));
  }

  // ------------------------------------------------------------ wiring

  // a page opened or left; during a game app.js drops the address when the game moves on, which lands here too
  window.addEventListener('hashchange', show);
  // 热门阵容 switches between one and two columns: the open comp's tables move with it
  if (WIDE && WIDE.addEventListener) WIDE.addEventListener('change', () => { if (P.route === 'comps' && P.ui.comps.open) drawList(); });
  // the pins may change elsewhere (the home page, another device): the buttons follow
  setInterval(() => { if (P.route === 'comps' && JSON.stringify(planPins()) !== P.pins) refreshPins(); }, 2000);
  // icons cached after the page was drawn (core.js loadIcons) show on the next draw
  let iconsKey = '';
  setInterval(() => { if (P.route && T.iconsKey !== iconsKey) { iconsKey = T.iconsKey; drawList(); } }, 500);
  iconsKey = T.iconsKey;
  let revision = dataRevision(T.state);
  setInterval(() => {
    const current = dataRevision(T.state);
    if (revision === current) return;
    revision = current;
    P.detail = {}; P.at = {};
    if (P.route) load(P.route);
  }, 1500);
  show();
})();
