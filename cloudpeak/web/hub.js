'use strict';

// The data hub is independent of the live monitor. Keep the filters and comparison when a player
// opens a board, looks up a trait or visits one of the other views, including across bundle refreshes.
function createDataHub({ S, pageHead, textFilter, openCard, openUnit, isPinned, togglePins }) {
  const tabs = { explore: '阵容探索', collab: '合奏组合', planner: '阵容模拟', recipes: '装备合成', traits: '羁绊图鉴', odds: '搜牌概率' };
  const sources = { datatft: '云顶大数据', blitz: 'Blitz', metatft: 'MetaTFT', academy: 'TFT Academy', featured: '攻略快照' };
  const grades = ['S', 'A', 'B', 'C', 'D', 'X'];
  const rank = c => grades.includes(c.tier) ? grades.indexOf(c.tier) : grades.length;
  const orders = { tier: '来源梯度', avg_place: '平均名次', top4: '前四率', win: '登顶率', pick: '出场率', games: '样本量' };
  const defaults = { q: '', tier: '', cost: '', source: '', sort: 'tier', min: '', page: 0 };
  const f = { ...defaults };
  const cache = {};
  const perPage = 7;
  let host, route, panel, redraw, revision, status, preset, selectedTrait, oddsUnit, owner, compare = [], compareOpen = false;
  const pct = v => isNum(v) ? (100 * v).toFixed(1) + '%' : '—';
  const fmt = (c, key) => {
    const val = c[key];
    if (key === 'tier') return val === 'X' ? 'X · 情境' : val || '—';
    if (!isNum(val)) return '—';
    if (key === 'avg_place') return val.toFixed(2);
    return key === 'games' ? val.toLocaleString('zh-CN') : pct(val);
  };
  const normalized = v => String(v || '').toLowerCase().replace(/[\s·/]/g, '');
  const traitName = t => typeof t === 'string' ? t : t.name;
  const portrait = (u, size = 28) => u && face(u.id, u.name, { cost: u.cost, size });
  const action = (text, fn, cls = '') => btn(text, 'app-btn small ' + cls, fn);
  const link = (text, href, cls) => Object.assign(el('a', cls, text), { href });
  const allComps = () => catalogRows(S.data);
  const source = c => c.source || 'academy';
  const ranked = () => !!S.data?.trends?.length;
  const requiresSample = () => !!f.min || ['games', 'pick'].includes(f.sort);
  const mainList = () => ranked() && !f.source && !f.q.trim() && !requiresSample();
  const originTime = stamp => stamp ? stamp.slice(0,16).replace('T', ' ') : '时间未标';
  function showRanks() {
    Object.assign(S.comps, {list: 'trends', sel: undefined, text: '', trait: null, unit: null, cost: null});
    navigate('comps');
  }
  const byKey = id => allComps().find(c => c.key === id || c.ids.includes(id) || c.card === id) ||
    allComps().find(c => (c.variants || []).some(v => v.key === id || v.ids?.includes(id)));
  function select(label, options, value, change) {
    const box = el('select', 'db-select');
    box.setAttribute('aria-label', label);
    box.title = label;
    for (const [key, text] of options) {
      const opt = el('option', '', text);
      opt.value = String(key);
      box.appendChild(opt);
    }
    box.value = String(value);
    box.addEventListener('change', () => change(box.value));
    return box;
  }

  function navigate(next) {
    if (next === 'explore') leavePage();
    else window.location.hash = next;
  }
  function simulate(c) { preset = c; navigate('planner'); }
  function pinButton(c) {
    const active = isPinned(c.ids);
    const b = action(active ? '已收藏' : '收藏', () => togglePins(c.ids, c.key), active ? 'solid' : '');
    b.setAttribute('aria-pressed', String(active));
    b.title = (active ? '取消收藏 ' : '收藏 ') + c.name;
    return b;
  }

  function filterComps() {
    const terms = f.q.trim().split(/\s+/).map(normalized).filter(Boolean);
    const stats = (S.data.comps || []).concat(S.data.variants || []);
    // A source's S and another source's S are independent judgements. Keep the
    // default poll in upstream order, and use the whole catalog for free text.
    const rows = mainList() ? S.data.trends : !f.source && requiresSample() ? stats : f.source === 'saved' ? planPins().map(byKey).filter(Boolean) :
      f.source === 'variants' ? S.data.variants || [] : f.source === 'stats' ? stats : allComps();
    const hits = rows.filter(c => {
      if (Object.hasOwn(sources, f.source) && source(c) !== f.source) return false;
      if ((f.cost && String(c.carry?.cost) !== f.cost) || (f.tier && c.tier !== f.tier)) return false;
      if (f.min && !(c.games >= Number(f.min))) return false;
      const tags = [c.name, c.emblem?.name, levelName(c.levelling || c.style), ...c.units.map(u => u.name),
        ...c.traits.map(traitName), ...(c.variants || []).map(v => v.name)].map(normalized);
      return terms.every(term => tags.some(t => t.includes(term)) || matchComp(c, term));
    });
    if (f.sort === 'tier' && (!f.source || f.source === 'all') && !mainList()) {
      hits.sort((a, b) => Number(b.source === 'datatft') - Number(a.source === 'datatft') || rank(a) - rank(b) || Number(!!a.snapshot) - Number(!!b.snapshot));
    } else if (f.sort !== 'tier') {
      const key = f.sort;
      hits.sort((a, b) => {
        if (!isNum(a[key]) || !isNum(b[key])) return Number(isNum(b[key])) - Number(isNum(a[key]));
        return (a[key] - b[key]) * (key === 'avg_place' ? 1 : -1);
      });
    }
    if (terms.length) {
      const relevance = c => {
        const targets = [c.name, c.original, c.carry, ...(c.tags || [])];
        const direct = terms.filter(t => [c.name, c.carry].some(x => nameMatches(x, t))).length;
        return 4 * direct + 2 * terms.filter(t => targets.some(x => nameMatches(x, t))).length + Number(c.source === 'datatft');
      };
      if (f.sort === 'tier') hits.sort((a, b) => relevance(b) - relevance(a));
    }
    return hits;
  }

  function compareToggle(c) {
    if (compare.includes(c.key)) compare = compare.filter(k => k !== c.key);
    else if (compare.length < 3) compare.push(c.key);
    else { planNotice('最多同时对比 3 套，请先移除一套'); return; }
    if (compare.length < 2) compareOpen = false;
    redraw();
  }

  function comparison() {
    const list = compare.map(byKey).filter(Boolean);
    if (list.length < 2 || !compareOpen) return null;
    const grid = el('div', 'db-comparison');
    const shared = list[0].units.filter(u => list.every(c => c.units.some(x => x.id === u.id)));
    for (const c of list) {
      const col = el('section', 'db-compcol');
      add(col, el('b', '', c.name), el('small', '', sources[source(c)] + ' · ' + (levelName(c.levelling || c.style) || '运营未标注')));
      for (const [key, label] of Object.entries(orders)) {
        const best = isNum(c[key]) && list.every(other => isNum(other[key]) &&
          (key === 'avg_place' ? c[key] <= other[key] : c[key] >= other[key]));
        const highlight = best && ['avg_place', 'top4', 'win'].includes(key);
        add(col, add(el('div', 'db-fact'), el('span', '', label), el('strong', highlight ? 'db-best' : '', fmt(c, key))));
      }
      const swaps = c.units.filter(u => !shared.some(x => x.id === u.id));
      add(col, el('small', '', '差异弈子'), add(el('div', 'db-group'), swaps.map(u => portrait(u))),
        el('span', '', swaps.map(u => u.name).join('、') || '无'), action('放入模拟器', () => simulate(c)));
      grid.appendChild(col);
    }
    return add(el('section', 'db-compare'), el('div', 'db-note', '共同弈子　' + (shared.map(u => u.name).join('、') || '无')),
      grid, el('div', 'db-note', '各来源统计范围不同，缺失的指标保留为空。仅在数值齐全时标出较优名次与胜率。'));
  }

  function compRow(c) {
    const open = btn('', 'db-open', () => openCard(c));
    const info = [sources[source(c)], c.snapshot && '十级终盘', c.tier === 'X' && '情境', c.variant_of && '变阵', levelName(c.levelling || c.style), c.emblem?.name && '需' + c.emblem.name].filter(Boolean);
    const badges = add(el('div', 'db-group'), c.units.filter(u => u.id !== c.carry?.id).map(u => portrait(u, 26)));
    const metrics = el('span', 'db-metrics');
    for (const k of ['avg_place', 'top4', 'win', 'games']) {
      if (k === 'games' && c.source === 'datatft') {
        const field = add(el('span'), el('b', '', isNum(c.pick_raw) ? String(c.pick_raw) : '—'), el('small', '', '出场率原值'));
        field.title = '原站未标单位或样本量，保留原始数字';
        add(metrics, field);
      } else add(metrics, add(el('span'), el('b', '', fmt(c, k)), el('small', '', orders[k])));
    }
    if (c.snapshot_stats) {
      clear(metrics);
      add(metrics, el('b', '', '截图参考'), el('small', '', '时间及样本未知 · 查看原值'));
      metrics.classList.add('db-snapshot');
    }
    const mark = el('span', 'db-grade', c.tier || '–');
    mark.dataset.tier = c.tier || '';
    mark.title = c.tier_from ? '根据平均名次换算的梯度' : sources[source(c)] + ' 梯度';
    add(open, mark, portrait(c.carry || c.units[0], 36) || el('span'),
      add(el('span', 'db-comp-name'), el('b', '', spaced(c.name)), el('small', '', info.join(' · '))), badges, metrics);
    open.title = '查看阵容卡 · ' + c.units.map(u => u.name).join('、') +
      (c.source === 'datatft' ? '　主 C ' + c.carry.name + ' · ' + c.patch : '　出场率 ' + fmt(c, 'pick'));
    open.dataset.card = c.card;
    const picked = compare.includes(c.key);
    const choose = action(picked ? '已选' : '对比', () => compareToggle(c), picked ? 'db-checked' : '');
    choose.setAttribute('aria-pressed', String(picked));
    return add(el('div', 'db-row'), open, add(el('div', 'db-row-actions'), choose, pinButton(c), action('模拟', () => simulate(c))));
  }

  function explore() {
    const card = el('section', 'app-panel db-explore');
    const aside = el('aside', 'db-side');
    const input = textFilter('搜阵容、弈子、羁绊、装备或强化', f.q, text => { f.q = text; f.page = 0; redraw(); });
    input.setAttribute('aria-label', input.placeholder);
    const tools = el('div', 'db-tools');
    const related = el('div', 'db-related');
    const table = el('div', 'db-table');
    const pager = el('div', 'db-pager');
    function dropdown(key, title, pairs) {
      return select(title, pairs, f[key], val => { f[key] = val; f.page = 0; redraw(); });
    }
    function reset() {
      Object.assign(f, defaults);
      input.value = '';
      filters();
      redraw();
      input.focus();
    }
    function filters() {
      clear(tools);
      add(tools, dropdown('source', '数据来源', [['', ranked() ? '主流榜' : '综合榜'], ['all', '全部来源'], ['stats', '海外统计'], ['variants', '独立变阵'], ['saved', '我的收藏'], ...Object.entries(sources)]),
        dropdown('tier', '阵容梯度', [['', '全部梯度'], ...grades.map(k => [k, k === 'X' ? 'X · 情境阵容' : k + ' 级'])]),
        dropdown('cost', '主 C 费用', [['', '主 C 费用'], ...[1, 2, 3, 4, 5, 7].map(k => [k, k + ' 费'])]),
        dropdown('min', '最低样本', [['', '不限样本'], [1000, '≥ 1 千局'], [10000, '≥ 1 万局'], [50000, '≥ 5 万局']]),
        dropdown('sort', '排序', Object.entries(orders).map(([key, name]) => [key, '按' + name])), action('重置', reset, 'ghost'));
    }
    filters();
    const title = el('h2', '', '阵容探索');
    title.title = '包含数据榜、独立变阵、专家攻略和已标明来源的快照。';
    const sub = el('span','db-rank-label');
    const head = add(el('div', 'db-heading'), add(el('div','db-rank-head'),title,sub), input);
    const compBox = el('div');
    add(card, head, tools, related, compBox, table, pager);
    panel.appendChild(add(el('div', 'db-columns'), card, aside));
    input.addEventListener('keydown', e => {
      if (e.key === 'Enter' && !e.isComposing) (table.querySelector('.db-open') || related.querySelector('button'))?.click();
    });
    redraw = () => {
      const d = S.data;
      const items = filterComps();
      const primary = mainList() || f.source === 'datatft';
      title.textContent = primary ? '主流阵容' : !f.source && f.q.trim() ? '跨来源搜索' : '阵容探索';
      sub.textContent = primary && d.rank ? '云顶大数据 · ' + d.rank.patch :
        !f.source && requiresSample() ? '仅显示有对应统计的来源' : '';
      if (ranked() && !f.source) tools.firstChild.firstChild.textContent =
        requiresSample() ? '海外统计' : f.q.trim() ? '跨来源' : '主流榜';
      f.page = Math.min(f.page, Math.max(0, Math.ceil(items.length / perPage) - 1));
      const start = f.page * perPage;
      compare = compare.filter(k => byKey(k));
      clear(related);
      const q = normalized(f.q);
      if (primary && d.rank?.newer_patch) add(related, el('span', 'red-t', '其他来源已到 ' + d.rank.newer_patch + '，此榜仍为 ' + d.rank.patch + '。'));
      if (primary && requiresSample()) add(related, el('span','db-note','原站未标样本量及出场率单位，按这些指标筛选请切换到海外统计。'));
      if (!d.trends?.length && d.rank_available && !f.source && !q) add(related, el('span','db-note',
        S.st.rank_sync?.state === 'running' ? '正在同步主流榜，先展示其他来源。' : '尚无主流榜缓存，暂时展示其他来源。'));
      if (q) {
        const matches = rows => (rows || []).filter(x => nameMatches(x, q)).slice(0, 3);
        if (/合奏|琴女|娑娜|sona|collab/i.test(q)) add(related, action('查合奏组合 · ' + (d.groups || []).length + ' 组', () => navigate('collab')));
        for (const u of matches(d.units)) add(related, action('弈子 · ' + u.name, () => openUnit(u)));
        for (const t of matches(d.atlas)) add(related, action('羁绊 · ' + t.name, () => { selectedTrait = t.id; navigate('traits'); }));
        for (const it of matches(Object.values(d.fits || {}).flat())) add(related, action('装备 · ' + it.name, () => {
          clear(related);
          add(related, el('b', '', it.name + '  适用弈子'), it.holders.map(u => action(u.name, () => openUnit(u))), action('返回搜索', redraw));
        }));
        for (const a of matches(d.augments)) add(related, action('强化 · ' + a.name, () => {
          clear(related);
          add(related, el('b', '', [a.name, a.letter, a.rarity_name].filter(Boolean).join(' · ')), el('span', '', a.desc || '暂无说明'), action('返回搜索', redraw));
        }));
      }
      clear(compBox);
      add(compBox, comparison());
      clear(table);
      items.slice(start, start + perPage).forEach(c => add(table, compRow(c)));
      if (!items.length) add(table, add(el('div', 'db-empty'), el('span', '', allComps().length ? '没有符合条件的阵容' : '暂时没有阵容数据，请在托盘重新取数据'), action('重置筛选', reset)));
      clear(pager);
      const prev = action('上一页', () => { f.page--; redraw(); });
      const next = action('下一页', () => { f.page++; redraw(); });
      prev.disabled = f.page === 0;
      next.disabled = start + perPage >= items.length;
      add(pager, el('span', '', (items.length ? (start + 1) + '–' + Math.min(start + perPage, items.length) + ' / ' : '') + items.length + ' 套'), prev, next);
      clear(aside);
      if (ranked()) {
        const summary = el('section','app-panel db-box db-rank-summary');
        const view = action('梯度图 ›', showRanks, 'ghost');
        add(summary, add(el('div', 'db-heading'), el('h2', '', '主流榜 · ' + d.rank.patch), view));
        const band = el('div','db-tiers');
        for (const tier of grades) {
          const n = d.trends.filter(c => c.tier === tier).length;
          if (!n) continue;
          const active = primary && f.tier === tier;
          const b = action('', () => {
            Object.assign(f, defaults, {tier: active ? '' : tier});
            input.value = ''; filters(); redraw(); card.scrollIntoView({block:'start'});
          }, 'db-tier' + (active ? ' db-checked' : ''));
          b.setAttribute('aria-pressed', String(active));
          b.title = tier + ' 级 · ' + n + ' 套';
          b.dataset.tier = tier;
          add(b, el('b', '', tier), el('span','',String(n)));
          add(band, b);
        }
        add(summary, band, el('small','','原站更新 ' + originTime(d.rank.updated) + ' · 共 ' + d.trends.length + ' 套'));
        if (S.st.rank_sync?.state === 'error') add(summary, el('small','red-t','同步失败，正在显示上次缓存'));
        else if (d.rank.detail_errors) add(summary, el('small','red-t',d.rank.detail_errors + ' 套明细未更新'));
        add(aside, summary);
      }
      const selected = el('section', 'app-panel db-box db-selections');
      const show = action(compareOpen ? '收起对比' : '查看对比', () => { compareOpen = !compareOpen; redraw(); card.scrollIntoView({block: 'start'}); }, 'solid');
      show.disabled = compare.length < 2;
      add(selected, add(el('div', 'db-heading'), el('h2', '', '阵容对比　' + compare.length + '/3'), show));
      if (!compare.length) add(selected, el('div', 'db-note', '选 2–3 套，比较战绩和换阵差异。'));
      if (compare.length >= 2) {
        const quick = action(compareOpen ? '收起对比' : '查看对比 · ' + compare.length + ' 套', () => show.click(), 'solid db-quick');
        add(table, quick);
      }
      compare.map(byKey).forEach(c => add(selected, add(el('div', 'db-line'), el('b', '', c.name), action('移除', () => compareToggle(c), 'ghost'))));
      add(aside, selected);
      const pins = planPins();
      const saved = el('section', 'app-panel db-box');
      add(saved, add(el('div', 'db-heading'), el('h2', '', '我的收藏'), action('查看全部 ' + pins.length, () => {
        Object.assign(f, defaults, {source:'saved'}); input.value = ''; filters(); redraw(); card.scrollIntoView({block: 'start'});
      })));
      if (!pins.length) add(saved, el('div', 'db-note', '收藏的阵容也会同步到赛前置顶。'));
      pins.slice(0, 3).forEach((id, i) => {
        const c = byKey(id);
        const name = c ? action(c.name, () => openCard(c), 'ghost db-pin') : el('span', '', '已下架阵容');
        add(saved, add(el('div', 'db-line'), name, c && i ? action('首选', () => firstPin(id)) : null,
          action('移除', () => togglePins((c?.ids || []).concat(id), id), 'ghost')));
      });
      add(aside, saved);
      const extra = d.variants?.length || 0, expert = d.sheet?.length || 0;
      const note = add(el('div', 'db-inventory'), el('span', '', (d.comps?.length || 0) + ' 统计主阵 · ' + extra + ' 变阵 · ' + expert + ' 专家攻略'));
      if (d.featured?.length) {
        const jump = action('合奏十七 · 娑娜  ›', () => {
          Object.assign(f, defaults, { q: '合奏十七' });
          input.value = f.q; filters(); redraw(); card.scrollIntoView({block: 'start'});
        }, 'ghost db-sonalink');
        add(note, add(el('div', 'db-fact'), el('span', '', '攻略快照'), jump));
      }
      add(aside, note);
    };
    redraw();
  }

  function collabReference() {
    const groups = S.data.groups || [];
    const input = textFilter('输入组号或多个弈子，空格分开', '', () => redraw());
    const table = el('div', 'db-rosters');
    const count = el('span', 'db-note');
    const sort = select('组合排序', [['no', '按编号'], ['tier1', '3 合奏均名'], ['tier2', '5 合奏均名']], 'no', () => redraw());
    add(panel, add(el('section', 'app-panel db-box'),
      add(el('div', 'db-heading'), el('h2', '', '合奏组合'), count, input, sort),
      el('div', 'db-note', '按同局随机获得合奏的弈子查组合。娑娜始终计入。OP.GG 统计含该组合的全部样本，不能代表某套终盘。'),
      add(el('div', 'db-related'), el('b', '', '查看十级终盘'),
        allComps().filter(c => c.carry?.id === 'DA_Sona19').map(c => action(c.name, () => openCard(c)))),
      table));
    redraw = () => {
      const words = input.value.trim().split(/\s+/).filter(Boolean);
      const rows = groups.filter(c => words.every(w => /^#?\d+$/.test(w) ? c.no === Number(w.replace('#', '')) :
        c.members.some(x => nameMatches(x, w)) || nameMatches('娑娜', w)));
      if (sort.value !== 'no') rows.sort((a,b) => (a.views[sort.value]?.avg ?? 10) - (b.views[sort.value]?.avg ?? 10));
      count.textContent = rows.length + ' / ' + groups.length + ' 组';
      clear(table);
      if (!rows.length) add(table, el('p', 'db-note', groups.length ? '没有同时包含这些弈子的组合' : '当前赛季没有合奏资料'));
      rows.forEach(c => {
        const lineup = el('div', 'db-group');
        c.members.forEach(u => {
          const b = action(u.name, () => openUnit(u), 'ghost');
          b.insertBefore(portrait(u, 28), b.firstChild);
          add(lineup, b);
        });
        const metrics = (key,label) => {
          const v = c.views[key];
          const box = el('div', 'db-roster-metric');
          add(box, el('b', '', label + (isNum(v?.avg) ? '　均名 ' + v.avg.toFixed(2) : '　暂无样本')));
          if (v?.boards) add(box, el('small', '', v.boards.toLocaleString() + ' 局 · 前四 ' + pct(v.top4) + ' · 登顶 ' + pct(v.win)));
          return box;
        };
        add(table, add(el('div','db-roster'), el('b','gold-t','#' + c.no), lineup, metrics('tier1','3 合奏'), metrics('tier2','5 合奏')));
      });
    };
    redraw();
  }

  function traits() {
    const d = S.data;
    const list = el('div', 'db-trait-list');
    const detail = el('div', 'db-trait-info');
    const search = textFilter('搜索羁绊或弈子', '', () => { selectedTrait = null; redraw(); });
    search.setAttribute('aria-label', search.placeholder);
    const groups = (d.atlas || []).map(t => ({ ...t, units: d.units.filter(u => u.traits?.includes(t.id)) }));
    const nav = add(el('div', 'db-trait-nav'), search, list);
    add(panel, add(el('div', 'app-panel db-atlas'), nav, detail));
    redraw = () => {
      const q = normalized(search.value);
      const shown = groups.filter(t => [t.name, ...t.units.map(u => u.name)].some(x => !q || nameMatches(x, q)));
      const cur = shown.find(t => t.id === selectedTrait) || shown[0];
      clear(list); clear(detail);
      if (!cur) { add(detail, el('p', '', '没有匹配的羁绊')); return; }
      shown.forEach(t => {
        const opt = action(t.name, () => { selectedTrait = t.id; redraw(); }, t === cur ? 'solid' : 'ghost');
        add(opt, el('small', '', t.units.length + ' 人'));
        opt.setAttribute('aria-pressed', String(t === cur));
        add(list, opt);
      });
      const related = allComps().filter(c => c.traits.some(t => t.id === cur.id || traitName(t) === cur.name));
      add(detail, add(el('div', 'db-heading'), el('h2', '', cur.name), el('b', 'gold-t', cur.steps.join(' / '))),
        el('p', 'db-description', cur.description || '本赛季暂缺效果说明'),
        el('h3', '', '羁绊弈子'));
      const units = el('div', 'db-group');
      cur.units.forEach(u => {
        const b = action(u.name + ' · ' + u.cost + ' 费', () => openUnit(u));
        b.insertBefore(portrait(u), b.firstChild);
        b.title = [u.skill, u.description, u.unlock].filter(Boolean).join('\n');
        add(units, b);
      });
      add(detail, units, el('h3', '', '关联阵容　' + related.length));
      if (!related.length) add(detail, el('p', 'db-note', '当前没有标注该羁绊的阵容'));
      related.forEach(c => add(detail, add(el('div', 'db-line'), portrait(c.carry),
        action(c.name, () => openCard(c), 'ghost db-pin'), el('small', '', sources[source(c)]), action('模拟', () => simulate(c)))));
    };
    redraw();
  }

  function odds() {
    const units = S.data.units.filter(u => u.pool && u.tier);
    if (!units.length) { add(panel, el('p', 'app-panel db-box', '缺少卡池数据，请从托盘重新取数据')); return; }
    const form = el('div', 'db-params');
    const output = el('div', 'db-roll-output');
    const note = el('p', 'db-note');
    const grid = add(el('div', 'app-panel db-roll'), add(el('div', 'db-roll-side'), el('h2', '', '手动估算'), form, note), output);
    panel.appendChild(grid);
    let seq = 0;
    const query = { unit: oddsUnit || units.find(u => u.cost === 3 && !u.unlockable)?.id || units[0].id, held: 1, other: 0, target: 3, gold: 40 };
    const field = (name, input) => add(form, add(el('label'), el('span', '', name), input));
    const label = u => {
      const other = units.filter(x => x.name === u.name && x.id !== u.id);
      const trait = other.length && S.data.atlas.find(t => u.traits.includes(t.id) && other.every(x => !x.traits.includes(t.id)));
      return u.cost + ' 费 · ' + u.name + (other.length ? ' · ' + (trait?.name || u.id) : '');
    };
    const render = async () => {
      const id = ++seq;
      const u = units.find(v => v.id === query.unit);
      oddsUnit = query.unit;
      note.textContent = '每局按 ' + u.pool + ' 张、' + u.tier + ' 费卡池估算。' + (u.unlockable ? '假设已解锁该弈子。' + (u.unlock || '') : '');
      clear(output);
      if (![query.held, query.other, query.gold].every(Number.isInteger) || !Array.from(form.querySelectorAll('input')).every(i => i.validity.valid)) {
        add(output, el('p', '', '请在输入范围内填写整数。')); return;
      }
      try {
        const r = await fetch('/api/pages/odds?' + new URLSearchParams(query));
        const d = await r.json();
        if (seq !== id) return;
        if (!r.ok || d.error) throw new Error(d.error || '无法计算');
        add(output, add(el('div', 'db-heading'), portrait(u, 36), el('h2', '', u.name), el('span', '', '余 ' + d.left + ' / ' + u.pool + ' 张 · 同费池 ' + d.total + ' 张')),
          el('p', 'db-note', !d.need ? '已达到目标' : d.need > d.left ? '池内剩余张数不足' :
            '还需 ' + d.need + ' 张。预算包含每次刷新 ' + d.refresh + ' 金和每张 ' + d.cost + ' 金购牌费。'));
        const table = el('table', 'db-prob');
        const header = el('tr');
        ['等级', '每格同费率', '下次刷新出牌', '预算内达标'].forEach(t => add(header, el('th', '', t)));
        add(table, header);
        for (const row of d.rows) {
          const bar = el('td', 'db-prob-value', pct(row.finish));
          bar.style.setProperty('--chance', pct(row.finish));
          add(table, add(el('tr'), el('td', '', row.level + (row.verified ? '' : ' *')), el('td', '', pct(row.rate)), el('td', '', pct(row.next)), bar));
        }
        add(output, table, el('p', 'db-note', '按当前等级固定搜牌，假设每次刷出目标都买，其他同费弈子均未被拿走，其他需解锁弈子均未解锁。未计自然刷新、升人口或特殊效果。* 为未经本赛季核对的等级概率。'));
      } catch (e) { if (seq === id) add(output, el('p', '', e.message), action('重试', render)); }
    };
    field('目标弈子', select('目标弈子', units.map(u => [u.id, label(u)]), query.unit, key => { query.unit = key; render(); }));
    field('追到', select('目标星级', [[1, '一星'], [3, '二星'], [9, '三星']], 3, n => { query.target = Number(n); render(); }));
    for (const [key, label, max] of [['held', '已有张数', 9], ['other', '其他人共持有', 100], ['gold', '搜牌总预算', 300]]) {
      const input = Object.assign(el('input', 'db-select'), { type: 'number', min: 0, max, required: true, value: query[key] });
      input.addEventListener('input', () => { query[key] = input.valueAsNumber; render(); });
      field(label, input);
    }
    render();
  }

  async function tool(name, target) {
    target.textContent = '正在加载…';
    try {
      if (!cache[name]) {
        const r = await fetch('/api/pages/' + name);
        const data = await r.json();
        if (!r.ok || data.error) throw new Error(data.error || '资料加载失败');
        cache[name] = data;
      }
      if (target !== panel) return;
      clear(target);
      const api = { home: S.data, comps: allComps(), openCard, openUnit, preset, notify: planNotice };
      if (name === 'planner') { createPlanner(target, cache[name], api); preset = null; }
      else createRecipes(target, cache[name], api);
    } catch (e) {
      target.textContent = '加载失败，' + e.message + ' ';
      add(target, action('重试', () => tool(name, target)));
    }
  }

  // Data age belongs to the actual snapshot. The set's patch is the rule version, not a guarantee
  // that outside providers refreshed together.
  let refreshing = false;
  async function requestRefresh() {
    if (refreshing) return;
    refreshing = true;
    updateStatus();
    try {
      const result = await postJSON('/api/data/refresh', {});
      if (!result.ok) throw new Error(result.data.error || '请求失败');
      planNotice(result.data.started?.length ? '已开始更新公开榜单，可继续浏览。' : '榜单正在更新。');
    } catch(e) { planNotice('更新请求失败，' + e.message); }
    finally { refreshing = false; updateStatus(); }
  }

  function updateStatus() {
    const fetched = S.data?.fetched_at || {};
    const st = S.st;
    const facts = [
      ...(S.data?.rank_available ? [['云顶大数据', fetched.datatft, st.rank_sync, S.data.rank?.patch]] : []),
      ['Blitz', fetched.blitz, st.blitz, ''],
      ['MetaTFT', fetched.metatft, st.recommend?.sync, S.data?.meta_patch && '弈子 ' + S.data.meta_patch],
      ['TFT Academy', st.sheets_sync?.fetched_at, st.sheets_sync, st.sheets_sync?.academy_updated || st.set?.sheets_updated],
      ['OP.GG 合奏', fetched.opgg, st.collab_sync, S.data?.opgg_patch],
    ];
    let warn = false, busy = refreshing;
    const lines = facts.map(([name, ts, sync, version]) => {
      const when = isNum(ts) ? ts : sync?.fetched_at;
      const age = Date.now()/1000 - when;
      const interval = sync?.refresh_hours;
      const delay = !isNum(when) || age > (interval || 24)*3600 || age < -300;
      const running = sync?.state === 'running', error = sync?.state === 'error';
      busy ||= running;
      warn ||= delay || error || !!sync?.detail_errors || (name === '云顶大数据' && !!S.data?.rank?.newer_patch);
      const time = isNum(when) ? '本机 ' + new Date(when * 1000).toLocaleString('zh-CN', {hour12:false}) : '暂无成功记录';
      const state = running ? '更新中' : error ? '失败 · 保留可用缓存' : delay ? '待更新' : '已缓存';
      const detail = name === '云顶大数据' && S.data?.rank?.updated ? '原站更新 ' + originTime(S.data.rank.updated) + ' · ' : '';
      return [name + (version ? ' · ' + version : ''), state, detail + time, error ? sync.error : '', interval];
    });
    const issue = st.live_error || S.error;
    const key = JSON.stringify([lines, issue, S.data?.set, S.data?.refreshable, busy]);
    if (status.dataset.stamp === key) return;
    const opened = status.querySelector('.db-fresh')?.open;
    status.dataset.stamp = key;
    clear(status);
    const info = S.data?.set || st.set || {};
    const details = el('details', 'db-fresh');
    const box = el('div', 'app-panel');
    const title = busy ? '更新中' : warn ? '数据提醒' : '数据来源';
    add(details, el('summary', warn ? 'gold-t' : '', title), box);
    details.open = !!opened;
    add(box, el('b', '', '公开榜单 · 本机取数时间'));
    for (const [name,state,time,error,interval] of lines) {
      const row = el('div', 'db-provider');
      add(row, add(el('div', 'db-fact'), el('strong','',name), el('span', error ? 'red-t' : '', state)),
        el('small','',time + (isNum(interval) ? interval ? ' · 每 ' + (interval < 1 ? Math.round(interval * 60) + ' 分钟' : interval + ' 小时') + '检查' : ' · 手动更新' : '')));
      if (error) add(row, el('small', 'red-t', String(error).slice(0, 150)));
      add(box, row);
    }
    if (S.data?.refreshable) {
      const button = action(busy ? '正在更新…' : '立即更新榜单', requestRefresh, 'solid db-refresh');
      button.disabled = busy;
      add(box, button);
    }
    add(box, el('small','', '静态规则和图标随托盘「重新取数据」更新。攻略快照独立标注。'));
    add(status, el('span', '', [info.key && '第 ' + info.key + ' 赛季', info.patch && '规则 ' + info.patch].filter(Boolean).join(' · ')), details);
    if (issue) add(status, el('span', 'red-t', issue));
  }

  draw.search = text => { Object.assign(f, defaults, {q: text}); };
  draw.simulate = c => {
    preset = c;
    if (window.location.hash === '#planner') { owner = null; draw(host); }
    else navigate('planner');
  };
  return draw;
  function draw(root) {
    const raw = (typeof window === 'undefined' ? '' : window.location?.hash || '').slice(1);
    const next = Object.hasOwn(tabs, raw) ? raw : 'explore';
    const stamp = JSON.stringify([next, S.ver, T.iconsKey, planPins(), S.st.rank_sync?.state]);
    if (root === host && route === next && owner === S.data) {
      updateStatus();
      if (revision !== stamp && redraw) redraw();
      if (!S.data && S.error && panel.firstChild) panel.firstChild.textContent = S.error + '（30 秒后重试）';
      revision = stamp;
      return;
    }
    if (route && route !== next && typeof window !== 'undefined' && window.scrollTo) window.scrollTo(0, 0);
    const expanded = status?.querySelector('.db-fresh')?.open;
    owner = S.data;
    revision = stamp;
    host = root;
    route = next;
    redraw = null;
    clear(host);
    const links = el('nav', 'db-tabs');
    links.setAttribute('aria-label', '数据工具');
    Object.entries(tabs).forEach(([key, label]) => {
      const a = link(label, key === 'explore' ? '#' : '#' + key, key === route ? 'on' : '');
      if (key === route) a.setAttribute('aria-current', 'page');
      add(links, a);
    });
    status = el('div', 'db-status');
    updateStatus();
    if (expanded) status.querySelector('.db-fresh').open = true;
    panel = el('div', 'db-content db-view-' + route);
    add(host, add(el('div', 'db-top'), pageHead('云顶数据', null, links), status), panel);
    if (!S.data) { add(panel, el('p', 'app-panel db-box', S.error || '正在读取赛季数据…')); return; }
    if (next === 'explore') explore();
    else if (next === 'collab') collabReference();
    else if (next === 'traits') traits();
    else if (next === 'odds') odds();
    else tool(next, panel);
  };
}
