'use strict';

// Keep a bag while switching tools within this page. The hub caches a payload per set.
// A reload or a new payload starts a fresh session, with no writes to player data.
const recipeDrafts = new WeakMap();

function createRecipes(host, data, api) {
  const parts = new Map(data.components.map((p) => [p.id, p]));
  if (!data.recipes.length) {
    host.appendChild(el('div', 'app-msg', '当前赛季还没有可用的合成配方。'));
    return;
  }
  const fits = new Map(Object.values(api.home.fits || {}).flat().map((f) => [f.id, f.holders]));
  const draft = recipeDrafts.get(data) || { bag: [], made: [], history: [], filter: 'all', query: '' };
  recipeDrafts.set(data, draft);
  const history = draft.history;
  let { bag, made, filter } = draft;

  function button(cls, text, click, label) {
    const b = el('button', cls, text);
    b.type = 'button';
    if (label) {
      b.title = label;
      b.setAttribute('aria-label', label);
    }
    b.addEventListener('click', click);
    return b;
  }

  function icon(item, size) {
    if (!hasIcon('items', item.id)) return null;  // Every icon already has its name alongside.
    const img = ico('items', item.id, item.name, { size });
    img.loading = 'lazy';
    img.alt = '';
    return img;
  }

  // Remove one physical copy at a time. A pair of swords must never match a single sword.
  function allocate(recipe) {
    const rest = bag.slice();
    const missing = recipe.parts.map((id) => {
      const i = rest.indexOf(id);
      if (i === -1) return true;
      rest.splice(i, 1);
      return false;
    });
    return { rest, missing, need: missing.filter(Boolean).length };
  }

  function change(next, products, label) {
    history.push({ bag, made, label });
    bag = next;
    made = products;
    draw();
  }

  function adjust(part, delta) {
    const next = bag.slice();
    if (delta > 0) next.push(part.id);
    else {
      const i = next.indexOf(part.id);
      if (i < 0) return;
      next.splice(i, 1);
    }
    change(next, made, (delta > 0 ? '加入' : '移除') + part.name);
  }

  function craft(recipe) {
    const { rest, need } = allocate(recipe);
    if (need) return;  // Also protect a second click while the rows are moving.
    change(rest, made.concat(recipe), '合成' + recipe.name);
    api.notify('已合成' + recipe.name + '，剩余 ' + bag.length + ' 件散件');
  }

  const total = el('strong', 'rc-total');
  total.setAttribute('aria-live', 'polite');
  const undo = button('app-btn rc-undo', '撤销', () => {
    const prev = history.pop();
    if (!prev) return;
    bag = prev.bag;
    made = prev.made;
    draw();
    api.notify('已撤销' + prev.label);
  });
  const reset = button('app-btn rc-clear', '清空', () => change([], [], '清空背包'), '清空散件和已合成的装备');
  const picker = el('div', 'rc-picker');
  const controls = data.components.map((p) => {
    const count = el('b', 'rc-count');
    const plus = add(button('rc-add', '', () => adjust(p, 1), '加入' + p.name), icon(p, 28), el('span', '', p.name), count);
    const minus = button('rc-minus', '−', () => adjust(p, -1), '移除一件' + p.name);
    const tile = add(el('div', 'rc-tile'), plus, minus);
    picker.appendChild(tile);
    return { p, tile, count, minus, plus };
  });
  const products = el('div', 'rc-products');
  const sidebar = add(el('section', 'app-panel rc-bag'),
    add(el('div', 'rc-head'), el('h2', '', '散件背包'), total, undo, reset),
    el('div', 'rc-note', '点散件加入，点减号移除。可合成数按配方计算，选定后扣除两件散件。'), picker, products);

  const search = el('input', 'app-search rc-search');
  search.type = 'search';
  search.value = draft.query;
  search.placeholder = '查装备或散件，如 大剑 + 拳套';
  search.setAttribute('aria-label', '按装备或散件名称查配方');
  search.addEventListener('input', drawList);
  const tabs = el('div', 'app-seg rc-tabs');
  const filters = [['all', '全部'], [0, '可合成'], [1, '差一件']].map(([key, name]) => {
    const tab = button('', '', () => { filter = key; drawList(); });
    tabs.appendChild(tab);
    return { key, name, tab };
  });
  const list = el('div', 'rc-list');
  const empty = el('div', 'app-msg rc-empty');
  const results = add(el('section', 'app-panel rc-results'),
    add(el('div', 'rc-tools'), tabs, search), list, empty);
  host.appendChild(add(el('div', 'recipes'), sidebar, results));

  // A board containing a holder is a way into the comp card, not a claim about its item build.
  function related(r, holders) {
    const comps = api.comps || [];
    let comp = comps.find((c) => c.emblem && c.emblem.item === r.id);
    let reason = '关键纹章';
    if (!comp && r.trait) {
      const same = (t) => t.id === r.trait;
      comp = comps.find((c) => c.traits?.some(same));
      if (comp) reason = '羁绊 · ' + (comp.traits.find(same).name || r.name);
    }
    if (!comp) {
      const ids = new Set(holders.map((h) => h.id));
      comp = comps.find((c) => c.carry && ids.has(c.carry.id));
      if (comp) reason = '主 C · ' + comp.carry.name;
      else {
        const match = (u) => ids.has(u.id);
        comp = comps.find((c) => c.units?.some(match));
        if (comp) reason = '含' + comp.units.find(match).name;
      }
    }
    if (!comp) return el('span', 'rc-note', '暂无关联阵容');
    return add(button('rc-comp', '', () => api.openCard(comp)),
      el('span', 'rc-note', reason), el('span', 'rc-link', comp.name + '\u00a0›'));
  }

  function recommendations(r) {
    const holders = (fits.get(r.id) || []).filter((h) => h.gain > 0).slice(0, 3);
    const units = el('div', 'rc-units');
    holders.forEach((u) => {
      const portrait = hasIcon('champions', u.id) ? face(u.id, u.name, { size: 24, cost: u.cost }) : null;
      const label = u.name + ' · ' + u.games + ' 局，平均名次提升 ' + u.gain.toFixed(2) + ' 名';
      units.appendChild(add(button('rc-unit', '', () => api.openUnit(u), label), portrait, el('span', '', u.name)));
    });
    return [
      add(el('div', 'rc-holders'), el('span', 'rc-note', holders.length ? '推荐给' : '暂无适用弈子数据'), units),
      related(r, holders),
    ];
  }

  // Keep portraits, item descriptions and buttons mounted as inventory and filters change.
  const rows = data.recipes.map((r) => {
    const pair = r.parts.map((id) => parts.get(id));
    const pieces = pair.map((p) => add(el('span', 'rc-piece'), icon(p, 20), el('span', '', p.name)));
    const formula = add(el('div', 'rc-formula'), pieces[0], el('span', '', '+'), pieces[1]);
    const name = r.desc ? add(el('details', 'rc-detail'), el('summary', '', r.name), el('div', 'rc-desc', r.desc))
      : el('strong', '', r.name);
    const item = add(el('div', 'rc-item'), icon(r, 36), add(el('div', 'rc-info'), name, formula));
    const make = button('app-btn solid rc-craft', '合成', () => craft(r), '合成' + r.name);
    const status = el('span', 'rc-status');
    const node = add(el('article', 'rc-row'), item, recommendations(r), add(el('div', 'rc-action'), status, make));
    const keywords = [r.name, ...pair.map((p) => p.name)].join(' ').toLowerCase();
    return { r, pair, node, pieces, make, status, keywords };
  });

  function drawList() {
    Object.assign(draft, { bag, made, filter, query: search.value });
    const terms = search.value.toLowerCase().split(/[\s+＋,，]+/).filter(Boolean);
    const counts = { all: 0, 0: 0, 1: 0, 2: 0 };
    const groups = [[], [], []];
    rows.forEach(({ r, pair, node, pieces, make, status, keywords }) => {
      const { missing, need } = allocate(r);
      // Consume each matched word once, so "大剑 + 大剑" only returns double swords.
      let text = keywords;
      const match = terms.every((word) => {
        if (!text.includes(word)) return false;
        text = text.replace(word, ' ');
        return true;
      });
      if (match) { counts.all++; counts[need]++; }
      node.hidden = !match || (filter !== 'all' && need !== filter);
      if (node.hidden) return;
      node.classList.toggle('ready', !need);
      pieces.forEach((piece, i) => piece.classList.toggle('held', !missing[i]));
      make.hidden = !!need;
      make.disabled = !!need;
      status.hidden = !need || !bag.length;
      status.textContent = need === 1 ? '缺' + pair[missing.indexOf(true)].name : '缺两件';
      groups[need].push(node);
    });
    filters.forEach(({ key, name, tab }) => {
      tab.classList.toggle('on', key === filter);
      tab.setAttribute('aria-pressed', String(key === filter));
      tab.textContent = name + ' ' + counts[key];
    });
    groups.flat().forEach((node, i) => {
      if (list.children[i] !== node) list.insertBefore(node, list.children[i] || null);
    });
    empty.hidden = counts[filter] > 0;
    empty.textContent = !counts.all ? '没有找到匹配的配方，试试散件或装备的简称。'
      : '当前筛选下没有配方，可以加入散件或切换到全部。';
  }

  function draw() {
    total.textContent = bag.length + ' 件';
    reset.disabled = !bag.length && !made.length;
    undo.disabled = !history.length;
    undo.title = history.length ? '撤销' + history[history.length - 1].label : '暂无操作';
    controls.forEach(({ p, tile, count, minus, plus }) => {
      const n = bag.filter((id) => id === p.id).length;
      count.textContent = n ? '×' + n : '+';
      plus.setAttribute('aria-label', '加入' + p.name + '，已有 ' + n + ' 件');
      minus.disabled = !n;
      tile.classList.toggle('held', n > 0);
    });
    clear(products);
    products.hidden = !made.length;
    if (made.length) {
      products.appendChild(el('strong', '', '已合成 ' + made.length + ' 件'));
      const counts = new Map();
      made.forEach((r) => counts.set(r, (counts.get(r) || 0) + 1));
      counts.forEach((n, r) => products.appendChild(add(el('span', 'rc-made'), icon(r, 24), r.name, n > 1 ? ' ×' + n : null)));
    }
    drawList();
  }

  draw();
}
