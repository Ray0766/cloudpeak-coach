'use strict';

// Between games: the first pin drives the next game. The finder, pins and diagnostics refresh independently
// so the player keeps the search caret while live status or the data changes.
function createPrep({ S, pageHead, statLine, textFilter, compsMatch, openCard, compFor, isPinned, togglePins }) {
  const DIFF = { 1: '简单', 2: '中等', 3: '困难' };
  const OLD_H = 24;  // a source's data older than this many hours is said as 偏旧 (the panel refreshes MetaTFT / Blitz every 6 h)

  // every id a pin may hold -> the comp (the stats comps first, then the sheet's; a sheet comp also by "academy:<id>",
  // as the comps table pins it)
  function compIndex() {
    if (S.index) return S.index;
    const map = {};
    const d = S.data || {};
    (d.comps || []).forEach((c) => c.ids.forEach((id) => { map[id] = c; }));
    // a pinned copy merged into another comp's entry (stat_comps' variants) is still found, as itself
    (d.comps || []).forEach((c) => (c.variants || []).forEach((v) => (v.ids || [v.key]).forEach((id) => { if (!map[id]) map[id] = Object.assign({ units: [], traits: [], variants: [] }, v); })));
    (d.sheet || []).forEach((c) => c.ids.concat(c.card ? [c.card] : []).forEach((id) => { if (!map[id]) map[id] = c; }));
    S.index = map;
    return map;
  }

  function styleName(s) { return levelName(String(s || '').replace(/(\d)-Cost/gi, '$1 费')); }

  // a champion in a hexagon (the carry on a tile); its name when no portrait is cached
  function hexFace(u, cls) {
    const box = el('span', 'h-hex ' + costClass(u && u.cost) + (cls ? ' ' + cls : ''));
    const name = (u && u.name) || '';
    box.title = name;
    if (u && hasIcon('champions', u.id)) {
      const img = el('img');
      img.alt = name;
      img.src = iconUrl('champions', u.id);
      box.appendChild(img);
    } else {
      box.classList.add('no-icon');
      box.appendChild(el('span', 'h-hex-name', name || '?'));
    }
    return box;
  }

  function badge(text, cls) { return el('span', 'h-badge' + (cls ? ' ' + cls : ''), text); }

  // a panel (app.css app-panel): title, badge, subtitle, a link on the right
  function panel(cls, title, badgeText, sub, right) {
    const p = el('section', 'h-panel ' + cls + ' app-panel');
    const head = el('div', 'h-phead');
    const t = add(el('div', 'h-ptitle'), el('h2', '', title), badgeText ? badge(badgeText) : null);
    add(head, add(el('div', 'h-pleft'), t, sub ? el('div', 'h-psub', sub) : null), right || null);
    p.appendChild(head);
    p.body = el('div', 'h-pbody');
    p.appendChild(p.body);
    return p;
  }

  // ------------------------------------------------------------ the front page: 开局准备

  // a comp's name without its carry (the tile's portrait shows the carry): 国风 · 霞 · 加里奥 -> 国风·加里奥
  function shortName(c) {
    const parts = String(c.name || '').split(/\s*·\s*/).filter(Boolean);
    const carry = (c.carry || {}).name;
    const rest = parts.length > 1 && carry ? parts.filter((x) => x !== carry) : parts;
    return (rest.length ? rest : parts).join('·');
  }

  function compTile(c, opts) {
    const o = opts || {};
    const t = el('button', 'h-tile' + (isPinned(c.ids) ? ' pinned' : '') + (o.cls ? ' ' + o.cls : ''));
    t.type = 'button';
    t.title = c.name + (statLine(c) ? '：' + statLine(c) : '') + ' · 点开看阵容卡';
    const nm = el('span', 'h-tile-name', shortName(c));
    nm.title = c.name;
    const txt = add(el('span', 'h-tile-txt'), nm,
      el('span', 'h-tile-meta', statLine(c) || [c.style ? styleName(c.style) : '', c.difficulty ? '难度 ' + (DIFF[c.difficulty] || c.difficulty) : ''].filter(Boolean).join(' · ')));
    add(t, o.rank ? el('span', 'h-rank', o.rank) : null, hexFace(c.carry || (c.units || [])[0]), txt,
      o.rank === '1' ? el('span', 'h-pin', '首选') : null, el('span', 'h-chev', '›'));
    t.addEventListener('click', () => openCard(compFor(c)));
    return t;
  }

  // 上一局: once out (the place, why the game is over for the panel) or after a game (state.last_game), the review page
  function lastPanel() {
    const out = S.phase === 'out' ? (T.view.out || {}) : null;
    const lg = S.st.last_game || null;
    const place = out ? out.standing : (lg && isNum(lg.placement) ? lg.placement : null);
    if (!out && !isNum(place)) return null;
    const p = panel('h-last', '上一局', null, null, null);
    const a = el('a', 'app-btn solid', '赛后对账');
    a.href = '/review';
    const head = out ? '已出局' + (isNum(place) ? ' · 第 ' + place + ' 名' : '') : '第 ' + place + ' 名';
    const note = out ? out.note : (lg && lg.ended_at_text ? lg.ended_at_text + ' 结束' : null);
    p.body.appendChild(add(el('div', 'h-last-row'), add(el('div', 'h-out-txt'), el('b', '', head), note ? el('span', '', note) : null), a));
    return p;
  }

  function ago(t) {
    const s = Date.now() / 1000 - t;
    if (s < 60) return '刚刚';
    if (s < 3600) return Math.round(s / 60) + ' 分钟前';
    if (s < 48 * 3600) return Math.round(s / 3600) + ' 小时前';
    return Math.round(s / 86400) + ' 天前';
  }

  // a source's row: when it was fetched (or its sheet's date), whether a refresh runs or failed; [label, text, tone, title]
  function dataRow(label, at, sync, day, fix) {
    const sy = sync || {};
    const when = isNum(at) ? ago(at) + '取的' : (day ? day + ' 更新的' : null);
    const old = isNum(at) && Date.now() / 1000 - at > OLD_H * 3600;
    if (sy.state === 'running') return [label, '正在更新' + (when ? '（现在用的是' + when + '）' : ''), 'warn'];
    if (sy.state === 'error') return [label, '更新失败' + (sy.error ? '：' + sy.error : '') + (when ? '；现在用的是' + when : ''), 'bad', fix];
    if (!when) return [label, '没有数据' + (fix ? '：' + fix : ''), 'bad'];
    return [label, when + (old ? '，偏旧' : ''), old ? 'warn' : 'ok', old && fix ? fix : null];
  }

  function readyRows() {
    const st = S.st;
    const rows = [];
    rows.push(['面板连接', T.connected ? '已连接' : '断了，重连中', T.connected ? 'ok' : 'bad']);
    const rec = st.recommend || {};
    // A state with no recommendation can still have local stats in /api/home.
    const fetched = S.data?.fetched_at || {};
    const auto = '面板开着时会自动去取';
    rows.push(dataRow('MetaTFT 统计', rec.fetched_at ?? fetched.metatft, rec.sync, null, auto));
    const bz = st.blitz || {};  // live's summary; without it the recommend block's copy of the date
    rows.push(dataRow('Blitz 阵容', bz.fetched_at ?? rec.blitz?.fetched_at ?? fetched.blitz, bz, null, auto));
    const set = st.set || {};
    rows.push(dataRow('TFT Academy 榜单', null, st.sheets_sync, set.sheets_updated || null, (S.data && S.data.refetch) || null));
    if (S.error) rows.push(['阵容和装备数据', S.error, 'bad']);
    const cap = st.capture || {};
    if (cap.read_error) rows.push(['截图', '截图或识别失败，正在重试', 'bad']);
    else if (cap.message) rows.push(['截图', cap.message, cap.message === '正常' ? 'ok' : 'muted']);
    const rd = T.view.readings;
    if (rd && rd.line) rows.push(['读数', rd.line, 'warn', rd.title]);
    else if (!cap.read_error) rows.push(['读数', '进对局后检查', 'muted']);
    if (st.live_error) rows.push(['云巅辅助', st.live_error, 'bad']);
    return rows;
  }

  // 准备好了没有: what the state says of the data (state.recommend: MetaTFT, state.blitz, state.set / state.sheets_sync:
  // TFT Academy), the connection, the capture's own message and the readings named between games
  function readyPanel(rows) {
    const listRows = rows || readyRows();
    const bad = listRows.filter((r) => r[2] === 'bad').length;
    const p = panel('h-ready', '数据与连接', bad ? bad + ' 项异常' : null);
    const list = el('div', 'h-ready-list');
    listRows.forEach(([label, text, tone, title]) => {
      const val = add(el('span', 'h-ready-v'), el('i', 'h-dot'), el('span', '', text));
      const row = add(el('div', 'h-ready-row t-' + (tone || 'ok')), el('span', 'h-ready-k', label), val);
      if (title) row.title = title;
      list.appendChild(row);
    });
    p.body.appendChild(list);
    return p;
  }

  // 赛前置顶: the pins in order (the first one is the next game's target), 取消置顶 on each; none: how to add one
  function pinsPanel() {
    const pins = planPins();
    const sub = pins.length ? '首选用于下一局，局内锁定只对当局生效' : null;
    const p = panel('h-pins', '赛前置顶', pins.length ? pins.length + ' 套' : null, sub, null);
    if (!pins.length) {
      p.body.appendChild(add(el('div', 'h-pin-empty'), el('span', 'h-msg', S.st.advice_enabled === false ? '尚未置顶阵容，局内建议已关闭' : '暂未置顶，开局后根据来牌和装备推荐阵容'), tableLink('app-btn solid')));
      return p;
    }
    const idx = compIndex();
    const t = S.st.target || {};
    const list = el('div', 'h-pin-list');
    pins.forEach((id, i) => {
      const c = idx[id];
      const row = el('div', 'h-pin-row' + (i === 0 ? ' first' : ''));
      if (c) row.appendChild(compTile(c, { rank: String(i + 1) }));
      else {  // a comp the data no longer has (or a MetaTFT-only comp): its name from the target block if it is there
        const alt = (t.alternatives || []).find((a) => a.key === id);
        const name = [t.key, t.id, t.blitz_id, t.metatft_id].includes(id) ? t.name : alt ? alt.name : null;
        const tile = add(el('button', 'h-tile pinned'), el('span', 'h-rank', String(i + 1)), add(el('span', 'h-tile-txt'),
          el('span', 'h-tile-name', name ? spaced(name) : (S.data ? '这套阵容不在当前数据里' : id)), el('span', 'h-tile-meta', name || !S.data ? '点开看阵容卡' : '可以取消置顶')), el('span', 'h-chev', '›'));
        tile.type = 'button';
        tile.addEventListener('click', () => openCard({ cardKey: id, pinIds: [id], pinKey: id, name: name || id }));
        row.appendChild(tile);
      }
      const actions = el('div', 'h-pin-actions');
      if (i && c) actions.appendChild(btn('设为首选', 'app-btn small', () => firstPin(id), '移到第一位，作为下一局的目标'));
      actions.appendChild(btn('取消置顶', 'app-btn small ghost', () => togglePins((c ? c.ids : []).concat([id]), id), '从赛前置顶里移除'));
      row.appendChild(actions);
      list.appendChild(row);
    });
    p.body.appendChild(list);
    p.querySelector('.h-phead').appendChild(tableLink('app-btn small'));
    return p;
  }

  // the way to the 阵容表 page (#comps)
  function tableLink(cls) {
    const a = el('a', cls + ' h-table-link', '阵容表');
    a.href = '#comps';
    a.title = '按评级排的全部阵容：点头像看阵容卡、置顶';
    return a;
  }

  const PAGE_SIZE = 5;
  let host, heading, status, pins, finder, search, results, count, previous, next;
  let query = '', page = 0, statusKey, planKey;

  function quickRow(c) {
    const pinned = isPinned(c.ids);
    const row = el('div', 'h-quick-row');
    const open = el('button', 'h-quick-open');
    open.type = 'button';
    const stats = statLine(c);
    const units = c.units || [];
    const u = c.carry || units[0];
    const note = [stats, c.emblem?.name ? '需' + c.emblem.name : '', !stats && c.style ? styleName(c.style) : ''].filter(Boolean);
    const source = c.source === 'metatft' ? 'MetaTFT' : c.source === 'blitz' ? 'Blitz' : '专家榜单';
    open.title = [c.name, units.map((x) => x.name).join('、'), source, c.games ? c.games + ' 局' : '', ...note].filter(Boolean).join('\n');
    open.setAttribute('aria-label', '查看' + c.name + '阵容卡');
    open.addEventListener('click', () => openCard(compFor(c)));
    const copy = add(el('span', 'h-quick-copy'), el('b', '', spaced(c.name)),
      el('span', 'h-quick-stats', note.join(' · ') || source));
    const faces = el('span', 'h-quick-units');
    units.filter((x) => x.id !== u?.id).forEach((x) => {
      faces.appendChild(face(x.id, x.name, { cost: x.cost, size: 28 }));
    });
    const tier = ['S', 'A', 'B', 'C', 'D'].includes(c.tier) ? c.tier : '–';
    add(open, el('span', 'h-quick-tier t-' + tier, tier), hexFace(u), copy, faces);
    const pin = btn(pinned ? '已置顶' : '置顶', 'app-btn small' + (pinned ? ' solid' : ''),
      () => togglePins(c.ids, c.key), (pinned ? '取消置顶' : '置顶') + c.name);
    pin.setAttribute('aria-pressed', String(pinned));
    pin.setAttribute('aria-label', pin.title);
    return add(row, open, pin);
  }

  function drawResults() {
    const data = S.data;
    const stats = !!data?.comps.length;
    const all = (stats ? data.comps : data?.sheet) || [];
    const matches = all.filter((c) => compsMatch(c, { text: query }, stats));
    page = Math.min(page, Math.max(0, Math.ceil(matches.length / PAGE_SIZE) - 1));
    const start = page * PAGE_SIZE;
    const shown = matches.slice(start, start + PAGE_SIZE);
    clear(results);
    if (!data) results.appendChild(para(S.error ? '阵容加载失败，稍后自动重试' : '正在载入阵容…', 'h-msg'));
    else if (!all.length) results.appendChild(para('还没有阵容数据' + (data.refetch ? '，' + data.refetch : ''), 'h-msg'));
    else if (!shown.length) results.appendChild(add(el('div', 'h-pin-empty'), el('span', 'h-msg', '没有匹配的阵容'),
      btn('清空搜索', 'app-btn small', () => { search.value = ''; query = ''; drawResults(); search.focus(); })));
    else shown.forEach((c) => results.appendChild(quickRow(c)));
    count.textContent = matches.length ? (stats ? '按评级' : '专家榜单') + '　' + (start + 1) + '–' + (start + shown.length) + ' / ' + matches.length + ' 套' : '';
    previous.disabled = !page;
    next.disabled = start + shown.length >= matches.length;
  }

  function mount(main) {
    host = main;
    statusKey = planKey = null;
    heading = el('div', 'h-prep-head');
    status = el('aside', 'h-prep-col h-prep-side');
    pins = el('div', 'h-prep-pins');
    search = textFilter('搜索阵容、棋子或羁绊', query, (text) => { query = text; page = 0; drawResults(); });
    search.setAttribute('aria-label', '搜索阵容、棋子或羁绊');
    search.addEventListener('keydown', (ev) => {
      if (ev.key === 'Enter' && !ev.isComposing) results.querySelector('.h-quick-open')?.click();
    });
    results = el('div', 'h-quick-results');
    count = el('span', 'h-quick-count');
    count.setAttribute('aria-live', 'polite');
    previous = btn('上一页', 'app-btn small', () => { if (page > 0) { page -= 1; drawResults(); } });
    next = btn('下一页', 'app-btn small', () => { page += 1; drawResults(); });
    finder = panel('h-finder', '阵容速查', null, null, search);
    add(finder.body, results, add(el('div', 'h-quick-pages'), count, previous, next));
    add(main, heading, add(el('div', 'h-prep'), add(el('div', 'h-prep-col'), pins, finder), status));
  }

  return function drawPrep(main) {
    if (main !== host) mount(main);
    const rows = readyRows();
    const st = S.st;
    const season = st.set?.key || S.data?.set?.key;
    const info = JSON.stringify([rows, season, st.last_game, T.view.out, S.phase, st.advice_enabled]);
    if (statusKey !== info) {
      statusKey = info;
      const bad = rows.filter((r) => r[2] === 'bad');
      const alerts = rows.filter((r) => r[2] === 'warn');
      const desc = !T.connected ? '连接中断，正在重连' : st.advice_enabled === false ? '局内建议已关闭'
        : S.phase === 'out' ? '已出局，等待下一局' : '等待进入对局';
      const summary = el('span', 'h-prep-state' + (!T.connected ? ' bad' : ''), desc);
      const right = add(el('div', 'h-prep-summary'), season ? el('span', 'h-season', '第 ' + season + ' 赛季') : null, summary);
      if (bad.length || alerts.length) {
        const note = btn(bad.length ? bad.length + ' 项异常' : alerts.length + ' 项提醒',
          'h-check-link' + (bad.length ? ' bad' : ''), () => status.querySelector('.h-ready')?.scrollIntoView({ block: 'center' }));
        right.appendChild(note);
      }
      clear(heading);
      heading.appendChild(pageHead('开局准备', null, right));
      clear(status);
      add(status, lastPanel(), readyPanel(rows));
    }
    const selection = JSON.stringify([S.ver, planPins(), T.iconsKey, st.advice_enabled, st.target?.name]);
    if (selection !== planKey) {
      planKey = selection;
      clear(pins);
      pins.appendChild(pinsPanel());
      drawResults();
    }
  };
}
