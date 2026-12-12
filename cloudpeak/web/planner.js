'use strict';

// A local draft, independent of pins and the in-game target. Positions always run front to back.
function createPlanner(host, data, api) {
  const cols = 7, rows = 4, size = cols * rows;
  const units = new Map(data.units.map((u) => [u.id, u]));
  const traits = new Map(data.traits.map((t) => [t.id, t]));
  const fmt = data.code;
  const codes = new Map();
  for (const u of units.values()) {
    if (!u.code) continue;
    if (!codes.has(u.code)) codes.set(u.code, []);
    codes.get(u.code).push(u);
  }
  const presets = (api.comps || []).filter((c) => c.units && c.units.length);
  const storageKey = 'cloudpeak.planner.v1.' + data.set_key;
  const empty = () => Array(size).fill(null);
  const starOf = (s) => [1, 2, 3].includes(s) ? s : 1;
  const label = (u) => u.label || u.name;
  const traitNames = (u) => u.traits.map((t) => traits.get(t)?.name || t);
  const describe = (u) => [label(u), u.cost + ' 费', ...traitNames(u), u.unlock && '需解锁'].filter(Boolean).join(' · ');
  const control = (text, cls, fn, title) => {
    const b = el('button', cls, text);
    b.type = 'button';
    if (title) b.title = title;
    b.addEventListener('click', fn);
    return b;
  };
  const action = (text, fn, cls = '') => control(text, 'app-btn ' + cls, fn);
  const history = [];
  let cells = empty(), selected = -1, source = null, cost = 0, dragging = null, storageOK = true;
  const root = el('div', 'tp');
  clear(host);
  host.appendChild(root);
  if (!units.size) {
    root.appendChild(el('div', 'app-msg', '还没有弈子数据，请先更新赛季数据。'));
    return;
  }

  // Keep the search input and the 28 buttons mounted through edits, including keyboard moves.
  const presetsMenu = el('select', 'app-search tp-choices');
  presetsMenu.setAttribute('aria-label', '选择要载入的阵容');
  const blank = el('option', '', '选择阵容');
  blank.value = '';
  presetsMenu.appendChild(blank);
  presets.forEach((c, i) => {
    const o = el('option', '', (c.tier ? c.tier + '  ' : '') + c.name);
    o.value = String(i);
    presetsMenu.appendChild(o);
  });
  const load = action('载入阵容', () => loadPreset(presets[Number(presetsMenu.value)]));
  load.disabled = true;
  presetsMenu.addEventListener('change', () => { load.disabled = presetsMenu.value === ''; });
  const importer = el('div', 'tp-import');
  importer.hidden = true;
  const codeInput = el('input', 'app-search');
  codeInput.placeholder = '粘贴第 ' + data.set_key + ' 赛季阵容规划代码';
  codeInput.setAttribute('aria-label', '阵容规划代码');
  codeInput.spellcheck = false;
  codeInput.maxLength = 100;
  const editCode = action('导入代码', () => {
    importer.hidden = !importer.hidden;
    editCode.setAttribute('aria-expanded', String(!importer.hidden));
    if (!importer.hidden) codeInput.focus();
  });
  editCode.setAttribute('aria-expanded', 'false');
  const copy = action('复制阵容代码', exportCode, 'solid');
  add(importer, codeInput, action('导入到棋盘', importCode), el('span', 'tp-note', '代码只记录弈子名单，站位和星级需另行调整。'));
  codeInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') importCode(); });
  const message = el('div', 'tp-message');
  message.setAttribute('role', 'status');
  const bar = add(el('div', 'tp-bar'), presets.length ? add(el('div', 'tp-group tp-presets'), presetsMenu, load) : null,
    add(el('div', 'tp-group'), editCode, copy));
  const field = el('section', 'tp-field app-panel');
  const palette = el('section', 'tp-palette app-panel');
  const synergies = el('section', 'tp-traits app-panel');
  add(root, bar, importer, message, add(el('div', 'tp-layout'), field, palette, synergies));
  const score = el('div', 'tp-score');
  score.setAttribute('aria-live', 'polite');
  const undo = action('撤销', undoChange);
  const reset = action('清空', () => commit(empty(), -1, null));
  const heading = el('div', 'tp-source');
  const grid = el('div', 'tp-grid');
  grid.setAttribute('role', 'group');
  grid.setAttribute('aria-label', '棋盘，最上方是前排');
  const tools = el('div', 'tp-tools');
  const arena = add(el('div', 'tp-arena'), el('span', 'tp-end', '前排'), grid, el('span', 'tp-end', '后排'));
  add(field, add(el('div', 'tp-field-bar'), score, add(el('div', 'tp-group'), undo, reset)), heading, arena, tools);
  const hexes = Array.from({ length: size }, (_, i) => {
    const b = control('', 'tp-hex', () => pickCell(i));
    // Half-hex offset on odd rows. A clipped button has a hexagonal hit area too.
    b.style.left = (i % cols + 0.5 * (Math.floor(i / cols) % 2)) * 100 / 7.5 + '%';
    b.style.top = Math.floor(i / cols) * 100 * 3 / 13 + '%';
    b.addEventListener('dragstart', (e) => {
      if (!cells[i]) return e.preventDefault();
      dragging = { index: i };
      e.dataTransfer.setData('text/plain', label(units.get(cells[i].id)));
    });
    b.addEventListener('dragend', () => { dragging = null; });
    b.addEventListener('dragover', (e) => { if (dragging) e.preventDefault(); });
    b.addEventListener('drop', (e) => {
      e.preventDefault();
      if (dragging?.id) place(dragging.id, i);
      else if (dragging) move(dragging.index, i);
      dragging = null;
    });
    grid.appendChild(b);
    return b;
  });

  const query = el('input', 'app-search');
  query.type = 'search';
  query.placeholder = '搜索弈子、羁绊或费用';
  query.setAttribute('aria-label', query.placeholder);
  query.addEventListener('input', filterUnits);
  const total = el('span', 'app-count');
  const costBar = el('div', 'app-seg tp-costs');
  const costs = [0, ...new Set(data.units.map((u) => u.cost))].sort((a, b) => a - b);
  const costTabs = costs.map((n) => {
    const tab = control(n ? n + '费' : '全部', '', () => { cost = n; filterUnits(); });
    costBar.appendChild(tab);
    return tab;
  });
  const roster = el('div', 'tp-roster');
  const noHits = el('div', 'app-msg', '没有符合条件的弈子');
  const memory = el('span', 'tp-note');
  add(palette, add(el('div', 'tp-field-bar'), el('h3', '', '弈子库'), total),
    add(el('div', 'tp-group tp-search'), query, action('重置', () => { query.value = ''; cost = 0; filterUnits(); })),
    costBar, roster, noHits, memory);
  const normalize = (s) => s.toLowerCase().replace(/[\s/·]/g, '');
  const tiles = data.units.map((u) => {
    const tile = control('', 'tp-unit', () => place(u.id), describe(u));
    tile.draggable = true;
    tile.setAttribute('aria-label', describe(u));
    tile.addEventListener('dragstart', (e) => {
      dragging = { id: u.id };
      e.dataTransfer.setData('text/plain', label(u));
    });
    tile.addEventListener('dragend', () => { dragging = null; });
    const portrait = face(u.id, label(u), { cost: u.cost, size: 48 });
    add(tile, portrait, el('span', 'tp-unit-name', label(u)), el('span', 'tp-price', String(u.cost)));
    roster.appendChild(tile);
    return { tile, u, terms: normalize([label(u), u.id, ...traitNames(u)].join(' ')) };
  });
  function filterUnits() {
    const words = (query.value || '').trim().split(/\s+/).map(normalize).filter(Boolean);
    let count = 0;
    for (const { tile, u, terms } of tiles) {
      tile.hidden = Boolean(cost && u.cost !== cost) || !words.every((w) =>
        /^\d+费?$/.test(w) ? parseInt(w, 10) === u.cost : terms.includes(w) || (typeof nameMatches === 'function' && nameMatches(u, w)));
      if (!tile.hidden) count++;
    }
    costTabs.forEach((tab, i) => {
      tab.classList.toggle('on', costs[i] === cost);
      tab.setAttribute('aria-pressed', String(costs[i] === cost));
    });
    total.textContent = count + ' / ' + tiles.length;
    noHits.hidden = count > 0;
    roster.scrollTop = 0;
  }

  function report(text, error = false) {
    message.textContent = text;
    message.classList.toggle('error', error);
    if (text && api.notify) api.notify(text);
  }
  function save() {
    try {
      localStorage.setItem(storageKey, JSON.stringify({ cells, source: source?.key || null }));
      storageOK = true;
    } catch (_) { storageOK = false; }
  }
  function restore() {
    let raw;
    try { raw = localStorage.getItem(storageKey); } catch (_) { storageOK = false; return; }
    if (!raw) return;
    try {
      const draft = JSON.parse(raw);
      if (!Array.isArray(draft.cells) || draft.cells.length !== size) throw new Error();
      const seen = new Set();
      cells = draft.cells.map((c) => {
        if (!c || !units.has(c.id) || seen.has(c.id)) return null;
        seen.add(c.id);
        return { id: c.id, star: starOf(c.star) };
      });
      source = presets.find((c) => c.key === draft.source) || null;
      if (draft.cells.filter(Boolean).length > seen.size) report('旧草稿中有重复或已下架的弈子，已保留可用部分。', true);
    } catch (_) { report('无法读取上次草稿，可以重新排阵。', true); }
  }
  function commit(next, index = -1, from = source) {
    history.push({ cells, source, selected });
    if (history.length > 60) history.shift();
    cells = next; source = from; selected = index;
    report(''); save(); render();
  }
  function undoChange() {
    const old = history.pop();
    if (!old) return;
    ({ cells, source, selected } = old);
    report(''); save(); render();
  }
  // Preserve supplied positions. Without a position, tanks and fighters fill the front, ranged units the back.
  function freeSlot(board, u) {
    for (const r of u.front ? [0, 1, 2, 3] : [3, 2, 1, 0]) {
      for (const c of [3, 2, 4, 1, 5, 0, 6]) if (!board[r * cols + c]) return r * cols + c;
    }
    return -1;
  }
  function loadPreset(c) {
    if (!c) return;
    const next = empty(), pending = [], seen = new Set();
    let skipped = 0;
    for (const row of c.units || []) {
      const id = row.id;
      if (!units.has(id) || seen.has(id) || seen.size === size) { skipped++; continue; }
      seen.add(id);
      const cell = { id, star: starOf(row.star) };
      const pos = Number.isInteger(row.pos) ? row.pos :
        Number.isInteger(row.row) && Number.isInteger(row.col) && row.col >= 0 && row.col < cols ? row.row * cols + row.col : -1;
      if (pos >= 0 && pos < size && !next[pos]) next[pos] = cell;
      else pending.push(cell);
    }
    if (!seen.size) return report('这套阵容里没有可用的弈子，已保留当前棋盘。', true);
    for (const cell of pending) next[freeSlot(next, units.get(cell.id))] = cell;
    commit(next, -1, c.key ? c : null);
    if (skipped) report('已跳过 ' + skipped + ' 个重复或不可用的弈子。', true);
  }
  function move(a, b) {
    if (a === b || !cells[a]) return;
    const next = cells.slice();
    [next[a], next[b]] = [next[b], next[a]];
    commit(next);
  }
  function pickCell(i) {
    if (i !== selected && cells[selected]) return move(selected, i);
    selected = selected === i ? -1 : i;
    report(''); render();
  }
  function place(id, at = -1) {
    const old = cells.findIndex((c) => c?.id === id);
    if (old >= 0) {
      if (at >= 0) return move(old, at);
      selected = old; render(); return;
    }
    if (at < 0) at = selected >= 0 && !cells[selected] ? selected : freeSlot(cells, units.get(id));
    if (at < 0 || cells[at]) return report('请先选一个空格或移除弈子。', true);
    const next = cells.slice();
    next[at] = { id, star: 1 };
    commit(next, at);
  }
  function changeSelected(star) {
    if (!cells[selected] || cells[selected].star === star) return;
    const next = cells.slice();
    next[selected] = star ? { ...cells[selected], star } : null;
    commit(next, star ? selected : -1);
  }
  root.addEventListener('keydown', (e) => {
    if (['INPUT', 'SELECT', 'TEXTAREA'].includes(e.target.tagName)) return;
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'z') { e.preventDefault(); undoChange(); }
    else if (e.key === 'Escape') { selected = -1; render(); }
    else if (e.key === 'Delete' && cells[selected]) { e.preventDefault(); changeSelected(0); }
  });
  function importCode() {
    const text = codeInput.value.trim().toLowerCase();
    const suffix = fmt.suffix.toLowerCase();
    if (!text.endsWith(suffix)) return report('请使用第 ' + data.set_key + ' 赛季的阵容代码。', true);
    const body = text.slice(fmt.prefix.length, -suffix.length);
    if (!text.startsWith(fmt.prefix) || body.length !== fmt.slots * 3 || !/^[0-9a-f]+$/.test(body))
      return report('代码格式不正确，请检查是否完整复制。', true);
    const incoming = [];
    for (const code of body.match(/.{3}/g)) {
      if (code === fmt.empty) continue;
      const matches = codes.get(code);
      if (!matches) return report('无法识别弈子代码 ' + code + '，已保留当前棋盘。', true);
      if (matches.length > 1) return report('代码 ' + code + ' 对应多个弈子，请手动选择' + matches.map(label).join('或') + '。', true);
      if (incoming.includes(matches[0])) return report('代码中有重复弈子，请核对后重试。', true);
      incoming.push(matches[0]);
    }
    if (!incoming.length) return report('代码中没有弈子，已保留当前棋盘。', true);
    loadPreset({ units: incoming });
    importer.hidden = true;
    editCode.setAttribute('aria-expanded', 'false');
    codeInput.value = '';
    report('已导入 ' + incoming.length + ' 个弈子，按职业排阵，默认一星。');
  }
  async function exportCode() {
    const picked = cells.filter(Boolean).map((c) => units.get(c.id));
    if (!picked.length) return;
    if (picked.length > fmt.slots) return report('阵容规划最多支持 ' + fmt.slots + ' 个弈子，请先精简阵容。', true);
    const missing = picked.filter((u) => !u.code || codes.get(u.code).length > 1);
    if (missing.length) return report(missing.map(label).join('、') + '缺少唯一规划代码，无法完整导出。', true);
    const code = fmt.prefix + picked.map((u) => u.code).join('') + fmt.empty.repeat(fmt.slots - picked.length) + fmt.suffix;
    try {
      await navigator.clipboard.writeText(code);
      report('已复制弈子名单。规划代码不含星级和站位。');
    } catch (_) {
      importer.hidden = false;
      editCode.setAttribute('aria-expanded', 'true');
      codeInput.value = code; codeInput.focus(); codeInput.select();
      report('无法直接复制。代码已选中，请手动复制。', true);
    }
  }

  function renderTraits(picked) {
    const counts = new Map();
    for (const c of picked) {
      const ids = new Set(units.get(c.id).traits);
      if (source?.key === 'featured:sona17' && c.id === 'DA_Sona19') {
        const guest = data.traits.find(t => t.name === 'K/DA');
        if (guest) ids.add(guest.id);
      }
      for (const id of ids) {
        const t = traits.get(id);
        if (t) counts.set(t, (counts.get(t) || 0) + (t.stars ? c.star : 1));
      }
    }
    const rows = Array.from(counts, ([t, n]) => ({
      t, n, next: t.steps.find((step) => step > n), level: t.steps.filter((step) => step <= n).length,
    })).sort((a, b) => b.level - a.level || b.n - a.n || a.t.name.localeCompare(b.t.name, 'zh-CN'));
    clear(synergies);
    const list = el('div', 'tp-trait-list');
    add(synergies, add(el('div', 'tp-field-bar'), el('h3', '', '羁绊'), el('span', 'tp-note', '已激活 ' + rows.filter((r) => r.level).length + ' 个')), list);
    for (const { t, n, next, level } of rows) {
      const text = !t.steps.length ? '待核对' : n + (next ? ' / ' + next : '') + (t.stars ? ' 星' : '') + (next ? '' : ' 已满');
      const hint = t.name + (t.steps.length ? ' · ' + t.steps.join(' / ') + (t.stars ? ' 星' : ' 人') : ' · 缺少激活条件');
      const b = control('', 'tp-trait' + (level ? ' active' : ''), () => {
        query.value = query.value === t.name ? '' : t.name; cost = 0; filterUnits();
      }, hint + '，点击筛选弈子');
      add(list, add(b, el('span', '', t.name), el('strong', '', text)));
    }
    if (!rows.length) list.appendChild(el('span', 'tp-note', '添加弈子后查看羁绊进度。'));
    const caveat = String(data.set_key) === '19' ? 'K/DA 按星级累计。合奏成员、娑娜客串和转职需在对局里核对。' : '转职与临时羁绊需在对局里核对。';
    const guest = source?.key === 'featured:sona17' && picked.some(c => c.id === 'DA_Sona19');
    synergies.appendChild(el('p', 'tp-note', guest ? '此方案按娑娜客串 K/DA 计算，合奏过渡成员需按当局确认。' : '只统计弈子自身羁绊。' + caveat));
  }

  function render() {
    const picked = cells.filter(Boolean);
    const ids = new Set(picked.map((c) => c.id));
    const gold = picked.reduce((sum, c) => sum + units.get(c.id).cost * 3 ** (c.star - 1), 0);
    clear(score);
    add(score, el('strong', '', picked.length + ' 人'), el('span', '', gold + ' 金'));
    score.title = '按弈子价格计算，一星 1 张、二星 3 张、三星 9 张，不计刷新和升级费用';
    undo.disabled = !history.length;
    reset.disabled = copy.disabled = !picked.length;
    memory.textContent = storageOK ? '草稿自动保存在本机浏览器' : '浏览器无法保存，关闭页面后草稿会丢失';
    clear(heading);
    heading.hidden = !source;
    if (source) add(heading, el('span', '', '参考 ' + source.name),
      api.openCard && action('查看原阵容', () => api.openCard(source), 'small ghost'));
    hexes.forEach((b, i) => {
      const c = cells[i];
      const u = c && units.get(c.id);
      const pos = '第 ' + (Math.floor(i / cols) + 1) + ' 行第 ' + (i % cols + 1) + ' 格';
      b.className = 'tp-hex' + (u ? ' occupied cost' + u.cost : '') + (i === selected ? ' chosen' : '');
      b.draggable = Boolean(c);
      b.title = u ? describe(u) + ' · ' + c.star + ' 星' : pos + (cells[selected] ? '，移动到这里' : '，选择空位');
      b.setAttribute('aria-label', u ? pos + '，' + b.title : b.title);
      b.setAttribute('aria-pressed', String(i === selected));
      clear(b);
      if (!u) add(b, el('span', 'tp-plus', '+'));
      else {
        const name = u.name.length > 5 ? u.name.split(/[·和]/)[0] : u.name;
        add(b, face(u.id, u.name, { cost: u.cost }), el('span', 'tp-hex-name', name), el('span', 'tp-stars', '★'.repeat(c.star)));
      }
    });
    tiles.forEach(({ tile, u }) => {
      tile.classList.toggle('placed', ids.has(u.id));
      tile.setAttribute('aria-pressed', String(ids.has(u.id)));
    });
    clear(tools);
    const current = cells[selected];
    if (current) {
      const u = units.get(current.id);
      const stars = el('div', 'app-seg tp-rank');
      for (let n = 1; n <= 3; n++) {
        const b = control(n + ' 星', n === current.star ? 'on' : '', () => changeSelected(n));
        b.setAttribute('aria-pressed', String(n === current.star));
        stars.appendChild(b);
      }
      add(tools, add(el('div', 'tp-selected'), el('strong', '', label(u) + (u.unlock ? ' · 需解锁' : '')),
        el('span', 'tp-note', '点另一格移动或互换')), stars, action('移除', () => changeSelected(0), 'tp-remove'));
    } else if (selected >= 0) {
      add(tools, el('span', 'tp-note', '已选空位，点弈子添加到这里。'), action('取消选中', () => pickCell(selected), 'small'));
    } else {
      add(tools, el('span', 'tp-note', '点弈子自动上场，或先选空格再添加。点场上弈子可换位、升星或移除。'));
    }
    renderTraits(picked);
  }

  restore();
  filterUnits();
  render();
  if (api.preset) loadPreset(api.preset);
}
