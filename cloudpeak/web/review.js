'use strict';

// All data is rendered with textContent / SVG attributes; nothing from the payload is parsed as HTML.

const VERDICT_LABEL = { advice: '建议对', me: '我对', unclear: '说不清' };
const QUEUE_NAME = { NORMAL_TFT: '匹配', RANKED_TFT: '排位', TURBO_TFT: '狂暴模式', DOUBLE_UP: '双人作战' };
const SVG_NS = 'http://www.w3.org/2000/svg';
// Line colours for the seven other players; the local player is drawn in the accent colour.
const LINE_COLORS = ['#5b8def', '#e0795b', '#4fb39a', '#b07fd6', '#d65a8a', '#7fb5d6', '#8fbf5a', '#a9a9a9'];
const ME_COLOR = '#c9b37e';  // the attribute's; the line itself takes style.css --review-me (a deeper gold on a light page)
const ME_STYLE = (prop) => prop + ': var(--review-me, ' + ME_COLOR + ')';

const ICONS = { champions: new Set(), items: new Set() };
let activeTab = 'games';

function el(tag, cls, text) {
  const node = document.createElement(tag);
  if (cls) node.className = cls;
  if (text !== undefined && text !== null && text !== '') node.textContent = String(text);
  return node;
}

function add(parent, ...kids) {
  kids.flat().forEach((k) => {
    if (k === null || k === undefined || k === false || k === '') return;
    parent.appendChild(typeof k === 'string' || typeof k === 'number' ? document.createTextNode(String(k)) : k);
  });
  return parent;
}

function svg(tag, attrs, text) {
  const node = document.createElementNS(SVG_NS, tag);
  Object.keys(attrs || {}).forEach((k) => node.setAttribute(k, String(attrs[k])));
  if (text !== undefined && text !== null) node.textContent = String(text);
  return node;
}

function cleanReason(s) {
  return String(s || '')
    .replace(/（Blitz\s+roll_(\d+)）/gi, '（$1 级 D 牌）')
    .replace(/（Blitz\s+fast_(\d+)）/gi, '（速 $1）')
    .replace(/（Blitz\s+standard）/gi, '（标准运营）')
    .replace(/\(Blitz\s+roll_(\d+)\)/gi, '（$1 级 D 牌）')
    .replace(/\(Blitz\s+fast_(\d+)\)/gi, '（速 $1）')
    .replace(/\(Blitz\s+standard\)/gi, '（标准运营）');
}

function summaryText(s) {
  if (!s || !s.points) return '还没有决策点记录。';
  const parts = [
    '决策点 ' + s.points + ' 个',
    '可比对 ' + s.compared + ' 个',
    '一致 ' + s.agree,
    '不一致 ' + s.disagree,
    '已标注 ' + s.marked,
  ];
  if (s.advice_share !== null && s.advice_share !== undefined) {
    parts.push('标注里建议对 ' + Math.round(s.advice_share * 100) + '%（建议对 ' + s.advice_right + ' / 我对 ' + s.me_right + '）');
  }
  return parts.join(' · ');
}

function setTab(name) {
  activeTab = name;
  document.querySelectorAll('#rev-tabs button').forEach((b) => {
    const on = b.dataset.tab === name;
    b.classList.toggle('on', on);
    b.setAttribute('aria-selected', on ? 'true' : 'false');
  });
  ['games', 'personal', 'coach'].forEach((k) => {
    const p = document.getElementById('tab-' + k);
    if (p) p.classList.toggle('rev-panel-hidden', k !== name);
  });
}

document.querySelectorAll('#rev-tabs button').forEach((b) => {
  b.addEventListener('click', () => setTab(b.dataset.tab));
});

async function mark(key, verdict) {
  await fetch('/api/review/mark', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ key: key, verdict: verdict }),
  });
  load();
}

function lobbyText(l) {
  if (!l) return '—';
  return '场面 ' + (l.strength_rank ?? '?') + '/' + l.alive + ' · 血量 ' + (l.hp_rank ?? '?') + '/' + l.alive;
}

function pointRow(p) {
  const tr = el('tr', p.agree === false ? 'disagree' : (p.agree ? 'agree' : ''));
  tr.appendChild(el('td', 'nw', p.time || ''));
  tr.appendChild(el('td', 'nw', p.stage || ''));
  tr.appendChild(el('td', 'nw', '金币 ' + (p.gold ?? '?') + ' · ' + (p.level ?? '?') + ' 级 · 血量 ' + (p.hp ?? '?')));
  tr.appendChild(el('td', 'nw', lobbyText(p.lobby)));
  const call = el('td', 'call');
  call.appendChild(el('div', '', p.call || '—'));
  if (p.reasons && p.reasons.length) call.appendChild(el('div', 'reasons', p.reasons.map(cleanReason).join('；')));
  tr.appendChild(call);
  tr.appendChild(el('td', '', p.action || ''));
  const cmp = el('td', 'nw');
  if (p.agree === null) cmp.textContent = '—';
  else cmp.appendChild(el('span', 'verdict-tag ' + (p.agree ? 'same' : 'diff'), p.agree ? '一致' : '不一致'));
  tr.appendChild(cmp);
  const marks = el('td', 'marks');
  if (p.agree === false) {
    Object.keys(VERDICT_LABEL).forEach((v) => {
      const b = el('button', p.mark === v ? 'on' : '', VERDICT_LABEL[v]);
      b.type = 'button';
      b.addEventListener('click', () => mark(p.key, p.mark === v ? null : v));
      marks.appendChild(b);
    });
  }
  if (p.frame) {
    const a = el('a', 'link', '看截图');
    a.addEventListener('click', () => {
      const existing = marks.querySelector('img');
      if (existing) { existing.remove(); return; }
      const img = el('img', 'shot');
      img.loading = 'lazy';
      img.src = '/api/frame?path=' + encodeURIComponent(p.frame);
      marks.appendChild(img);
    });
    marks.appendChild(a);
  }
  tr.appendChild(marks);
  return tr;
}

function playerLabel(p) {
  return (p.me ? '我' : (p.name || ('P' + p.slot)));
}

function writeLabel(w) {
  if (w.stage) return w.stage;
  if (typeof w.length_s === 'number') {
    const m = Math.floor(w.length_s / 60);
    const s = String(Math.floor(w.length_s % 60)).padStart(2, '0');
    return m + ':' + s;
  }
  return '#' + (w.write ?? '?');
}

// One line chart: x = the writes, one line per player for the given series ("hp" or "strength").
function lineChart(title, rounds, field, fixedMax) {
  const box = el('div', 'chart-box');
  box.appendChild(el('div', 'chart-title', title));
  const W = 640, H = 220, PL = 40, PR = 12, PT = 10, PB = 28;
  const n = rounds.writes.length;
  let max = fixedMax || 0;
  if (!fixedMax) {
    rounds.players.forEach((p) => (p[field] || []).forEach((v) => { if (typeof v === 'number' && v > max) max = v; }));
    max = Math.max(1, Math.ceil(max / 10) * 10);
  }
  const x = (i) => (n <= 1 ? (PL + (W - PR)) / 2 : PL + i * (W - PL - PR) / (n - 1));
  const y = (v) => PT + (H - PT - PB) * (1 - Math.max(0, Math.min(v, max)) / max);
  const chart = svg('svg', { viewBox: '0 0 ' + W + ' ' + H, class: 'chart', role: 'img' });
  chart.appendChild(svg('title', {}, title));
  [0, 0.25, 0.5, 0.75, 1].forEach((f) => {
    const v = max * f;
    chart.appendChild(svg('line', { x1: PL, x2: W - PR, y1: y(v), y2: y(v), class: 'grid' }));
    chart.appendChild(svg('text', { x: PL - 6, y: y(v) + 4, 'text-anchor': 'end' }, Math.round(v)));
  });
  const step = Math.max(1, Math.ceil(n / 10));
  rounds.writes.forEach((w, i) => {
    if (i % step === 0 || i === n - 1) {
      chart.appendChild(svg('text', { x: x(i), y: H - 8, 'text-anchor': 'middle' }, writeLabel(w)));
    }
  });
  let other = 0;
  rounds.players.forEach((p) => {
    const color = p.me ? ME_COLOR : LINE_COLORS[other++ % LINE_COLORS.length];
    p._color = color;
    const values = p[field] || [];
    let seg = [];
    const flush = () => {
      if (seg.length > 1) {
        chart.appendChild(svg('polyline', Object.assign({ points: seg.join(' '), fill: 'none', stroke: color, 'stroke-width': p.me ? 3 : 1.5, 'stroke-opacity': p.me ? 1 : 0.85 },
          p.me ? { style: ME_STYLE('stroke') } : {})));
      }
      seg = [];
    };
    values.forEach((v, i) => {
      if (typeof v !== 'number') { flush(); return; }
      const clamped = field === 'hp' && v < 0 ? 0 : v;
      seg.push(x(i).toFixed(1) + ',' + y(clamped).toFixed(1));
      const dot = svg('circle', Object.assign({ cx: x(i), cy: y(clamped), r: p.me ? 3.5 : 2.5, fill: color }, p.me ? { style: ME_STYLE('fill') } : {}));
      dot.appendChild(svg('title', {}, playerLabel(p) + ' · ' + writeLabel(rounds.writes[i]) + ' · ' + (field === 'hp' && v <= 0 ? '已淘汰' : v)));
      chart.appendChild(dot);
    });
    flush();
  });
  box.appendChild(chart);
  return box;
}

function legend(rounds) {
  const wrap = el('div', 'legend');
  rounds.players.forEach((p) => {
    const item = el('span', 'legend-item' + (p.me ? ' me' : ''));
    const sw = el('span', 'swatch');
    sw.style.background = p.me ? 'var(--review-me, ' + ME_COLOR + ')' : (p._color || '#888');
    item.appendChild(sw);
    item.appendChild(el('span', '', playerLabel(p)));
    wrap.appendChild(item);
  });
  return wrap;
}

function costCls(c) { return 'c' + Math.min(Math.max(c || 1, 1), 5); }

function champFace(u, sm) {
  const box = el('span', 'rev-face ' + costCls(u.cost) + (sm ? ' sm' : ''));
  box.title = u.name + (u.star > 1 ? ' ' + u.star + '★' : '') + ((u.items || []).length ? '：' + u.items.map((i) => i.name).join(' / ') : '');
  if (u.id && ICONS.champions.has(u.id)) {
    const img = el('img');
    img.loading = 'lazy';
    img.alt = u.name || u.id;
    img.src = '/api/icon/champions/' + encodeURIComponent(u.id);
    box.appendChild(img);
  } else {
    box.classList.add('no-icon');
    box.textContent = u.name || '?';
  }
  return box;
}

function unitCard(u) {
  const wrap = el('div', 'rev-u');
  const pic = add(el('div', 'rev-u-pic'), champFace(u, false),
    u.star > 1 ? el('span', 'rev-stars', '★'.repeat(Math.min(u.star, 4))) : null);
  const items = el('div', 'rev-u-items');
  (u.items || []).slice(0, 3).forEach((it) => {
    if (it.id && ICONS.items.has(it.id)) {
      const img = el('img', 'rev-ico');
      img.loading = 'lazy';
      img.alt = it.name || it.id;
      img.title = it.name || it.id;
      img.src = '/api/icon/items/' + encodeURIComponent(it.id);
      items.appendChild(img);
    }
  });
  const nm = el('span', 'rev-u-name', u.name);
  nm.title = u.name;
  add(wrap, pic, items, nm);
  wrap.title = u.name + (u.star > 1 ? ' ' + u.star + '★' : '') + ((u.items || []).length ? '：' + u.items.map((i) => i.name).join(' / ') : '');
  return wrap;
}

function hpLabel(b) {
  if (!b.alive || (typeof b.health === 'number' && b.health <= 0)) return '已淘汰';
  return '血量 ' + (b.health ?? '?');
}

function finalBoards(rounds) {
  const wrap = el('div', 'boards');
  rounds.final_boards.forEach((b) => {
    const card = el('div', 'board' + (b.me ? ' me' : ''));
    const place = typeof b.standing === 'number' ? ('第 ' + b.standing + ' 名' + (b.alive ? '（在场）' : '')) : '名次未知';
    const top = add(el('div', 'board-top'),
      el('div', 'board-head', place + ' · ' + playerLabel(b)),
      el('div', 'board-meta', hpLabel(b) + ' · 强度 ' + b.strength + ' · ' + b.unit_count + ' 弈子'));
    const units = el('div', 'board-units');
    (b.units || []).forEach((u) => units.appendChild(unitCard(u)));
    add(card, top, units);
    wrap.appendChild(card);
  });
  return wrap;
}

function roundsBlock(rounds) {
  const box = el('div', 'rounds');
  box.appendChild(el('h3', '', '全场逐回合'));
  box.appendChild(el('div', 'small muted', rounds.note || ''));
  if (rounds.writes.length > 1) {
    const charts = el('div', 'charts');
    charts.appendChild(lineChart('血量曲线', rounds, 'hp', 100));
    charts.appendChild(lineChart('棋盘强度（启发式）', rounds, 'strength', 0));
    box.appendChild(charts);
    box.appendChild(legend(rounds));
  }
  box.appendChild(el('h3', '', '终局 8 个棋盘'));
  box.appendChild(finalBoards(rounds));
  return box;
}

function queueLabel(info) {
  if (!info) return '';
  if (info.ranked) return '排位';
  return QUEUE_NAME[info.queue] || info.queue || '';
}

function gameTitle(g) {
  const info = g.game;
  if (!info) return '未归档的决策点（对局还没结束，或没记到结算）';
  let place = '第 ' + (info.placement || '?') + ' 名';
  if (!info.placement && info.placement_range) place = '第 ' + info.placement_range[0] + '–' + info.placement_range[1] + ' 名';
  return [info.ended_at_text || '', queueLabel(info), place].filter(Boolean).join(' · ');
}

function placeBadge(info) {
  if (!info) return el('span', 'rev-place bot4', '进行中');
  const p = info.placement;
  if (p === 1) return el('span', 'rev-place p1', '第 1 名');
  if (typeof p === 'number' && p >= 2 && p <= 4) return el('span', 'rev-place top4', '第 ' + p + ' 名');
  if (typeof p === 'number') return el('span', 'rev-place bot4', '第 ' + p + ' 名');
  if (info.placement_range) return el('span', 'rev-place bot4', '第 ' + info.placement_range[0] + '–' + info.placement_range[1] + ' 名');
  return el('span', 'rev-place bot4', '未知');
}

// Keep the last snapshot of each offer round (deduping rapid reroll intermediate entries that share the same minute)
function compactOffers(offers) {
  const out = [];
  (offers || []).forEach((o) => {
    const sig = (o.options || []).join(' / ');
    if (out.length && out[out.length - 1].sig === sig) return;
    out.push({ time: o.time || '', sig });
  });
  return out;
}

function gameBlock(g, idx) {
  const box = el('details', 'rev-game app-panel');
  if (idx === 0) box.open = true;
  const info = g.game;
  const head = el('summary', 'rev-ghead');
  head.appendChild(placeBadge(info));
  const titleBits = info ? [info.ended_at_text || '', queueLabel(info)].filter(Boolean).join(' · ') : '未归档的决策点';
  const subBits = [];
  if (g.advice_shown) subBits.push('局内开启了建议');
  if (g.points && g.points.length) subBits.push('决策点 ' + g.points.length + '（一致 ' + g.summary.agree + ' / 不一致 ' + g.summary.disagree + '）');
  if (g.ledger && g.ledger.totals) subBits.push('买牌 ' + g.ledger.totals.bought + ' · 二星 ' + g.ledger.totals.star2 + (g.ledger.totals.star3 ? ' · 三星 ' + g.ledger.totals.star3 : ''));
  head.appendChild(add(el('div', 'rev-gmeta'), el('div', 'rev-gtitle', titleBits || '对局记录'),
    subBits.length ? el('div', 'rev-gsub', subBits.join(' · ')) : null));
  // compact preview of my final board right in the collapsed header
  const myBoard = g.rounds && (g.rounds.final_boards || []).find((b) => b.me);
  if (myBoard && (myBoard.units || []).length) {
    const prev = el('div', 'rev-preview');
    myBoard.units.slice(0, 7).forEach((u) => prev.appendChild(champFace(u, true)));
    head.appendChild(prev);
  }
  head.appendChild(el('span', 'rev-chev', '▾'));
  box.appendChild(head);

  const body = el('div', 'rev-gbody');
  const gid = info && info.game_id;
  const tools = el('div', 'rev-gtools');
  if (g.points && g.points.length) tools.appendChild(el('div', 'sum', summaryText(g.summary)));
  else tools.appendChild(el('div', 'small muted', '这局没有决策点记录（live 没开，或没读到 HUD）'));
  if (gid !== undefined && gid !== null && !coachOff) {
    const ask = el('button', 'ask-game app-btn small', '问 AI 教练这局');
    ask.type = 'button';
    ask.addEventListener('click', () => focusCoach(String(gid)));
    tools.appendChild(ask);
  }
  body.appendChild(tools);
  if (info && info.placement_note) body.appendChild(el('div', 'small muted', info.placement_note));

  const offers = compactOffers(g.offers);
  if (offers.length) {
    const row = add(el('div', 'rev-offers'), el('span', 'small muted', '海克斯三选一'));
    offers.slice(-6).forEach((o) => row.appendChild(add(el('span', 'rev-offer-chip'), o.time ? el('b', '', o.time) : null, el('span', '', o.sig))));
    body.appendChild(row);
  }
  if (g.rounds) body.appendChild(roundsBlock(g.rounds));
  if (g.points && g.points.length) {
    body.appendChild(el('h3', '', '决策点对账'));
    const table = el('table', 'points');
    const tr = el('tr');
    ['时间', '阶段', '局面', '全场', '建议', '实际操作', '比对', '标注'].forEach((h) => tr.appendChild(el('th', '', h)));
    table.appendChild(tr);
    g.points.forEach((p) => table.appendChild(pointRow(p)));
    const scroll = el('div', 'table-scroll');
    scroll.appendChild(table);
    body.appendChild(scroll);
  }
  box.appendChild(body);
  return box;
}

function personalTable(title, rows) {
  const box = el('div', 'personal-part');
  box.appendChild(el('h3', '', title));
  if (!rows || !rows.length) { box.appendChild(el('div', 'small muted', '没有数据')); return box; }
  const table = el('table', 'points');
  const head = el('tr');
  ['项目', '我的局数', '我的均名', '大盘均名（局数）', '名次差', '结论'].forEach((h) => head.appendChild(el('th', '', h)));
  table.appendChild(head);
  rows.forEach((r) => {
    const tr = el('tr', r.flag ? 'disagree' : '');
    tr.appendChild(el('td', 'nw', r.name));
    tr.appendChild(el('td', 'nw', r.games));
    tr.appendChild(el('td', 'nw', r.avg_place));
    tr.appendChild(el('td', 'nw', r.field_avg === null ? '—' : (r.field_avg + '（' + (r.field_games ?? '?') + '）')));
    tr.appendChild(el('td', 'nw', r.gap === null ? '—' : (r.gap > 0 ? '+' : '') + r.gap));
    tr.appendChild(el('td', 'call', r.flag_text || ''));
    table.appendChild(tr);
  });
  const scroll = el('div', 'table-scroll');
  scroll.appendChild(table);
  box.appendChild(scroll);
  return box;
}

function personalBlock(p) {
  const box = el('section', 'block app-panel');
  box.appendChild(el('h2', '', '我 vs 大盘'));
  if (!p.available) {
    box.appendChild(el('div', 'small muted', p.note || '还没有数据'));
  } else {
    const o = p.overall;
    box.appendChild(el('div', 'sum', o.games + ' 局 · 均名 ' + o.avg_place + ' · 前四 ' + Math.round(o.top4 * 100) + '% · 吃鸡 ' + Math.round(o.win * 100) + '%'));
    box.appendChild(el('div', 'small muted', p.note));
    box.appendChild(personalTable('按阵容（未归类 ' + p.unclassified + ' 局）', p.by_comp));
    box.appendChild(personalTable('按主 C', p.by_carry));
    box.appendChild(personalTable('按装备', p.by_item));
    if (p.source) {
      [p.source.comp_note, p.source.carry_note, p.source.field_note].forEach((t) => { if (t) box.appendChild(el('div', 'small muted', t)); });
    }
  }
  (p.missing || []).forEach((m) => box.appendChild(el('div', 'small muted', m)));
  if (p.lp) box.appendChild(el('div', 'small muted', 'LP：' + p.lp.note));
  return box;
}

function renderKpis(data) {
  const host = $('rev-kpis');
  if (!host) return;
  while (host.firstChild) host.removeChild(host.firstChild);
  const kpi = (k, v, cls, sub) => add(el('div', 'rev-kpi app-panel'),
    el('span', 'rev-kpi-k', k), el('span', 'rev-kpi-v' + (cls ? ' ' + cls : ''), v), sub ? el('span', 'rev-kpi-sub', sub) : null);
  const o = data.personal && data.personal.available ? data.personal.overall : null;
  if (o) {
    add(host,
      kpi('已记录对局', String(o.games), '', '按确定名次统计'),
      kpi('平均名次', typeof o.avg_place === 'number' ? o.avg_place.toFixed(1) : String(o.avg_place), o.avg_place <= 4.2 ? 'good' : '', '前四线 4.50'),
      kpi('前四率', Math.round(o.top4 * 100) + '%', o.top4 >= 0.5 ? 'good' : '', '稳定上分'),
      kpi('吃鸡率', Math.round(o.win * 100) + '%', 'gold', '登顶比例'));
  } else {
    const sh = data.overall_shadow || {};
    const sw = data.overall_shown || {};
    const totalPts = (sh.points || 0) + (sw.points || 0);
    add(host,
      kpi('已记录对局', String((data.games || []).length), '', '包含对局时间线与终局棋盘'),
      kpi('累计决策点', String(totalPts), '', '局内 ' + (sw.points || 0) + ' · 仅日志 ' + (sh.points || 0)));
  }
}

// ------------------------------------------------------------ AI coach

const COACH_TURNS = 10;  // the route takes at most 10 earlier turns
const COACH_ANSWER_MAX = 8000;  // and at most 8000 characters per earlier answer
const coachTurns = {};  // game id -> [{q, a, meta}], also kept in sessionStorage for this tab
let coachBusy = false;
// The server's line when there is no coach to ask (/api/review's coach_off: the packaged app does not carry it, or
// coach.enabled is off): the coach's box is that line, and no game has a button to ask about it
let coachOff = null;

function $(id) { return document.getElementById(id); }

function showCoachOff(text) {
  coachOff = text || null;
  const tabBtn = $('rev-tab-coach');
  const box = $('coach-block');
  if (tabBtn) tabBtn.hidden = !!coachOff;
  if (!coachOff || !box) return;
  if (activeTab === 'coach') setTab('games');
  const said = box.querySelector('.block-head .muted');
  if (said) said.textContent = coachOff;
  // style, not the hidden attribute: .coach-form and .coach-history are display: flex
  box.querySelectorAll('.coach-form, .coach-answer, .coach-meta, .coach-history').forEach((n) => { n.style.display = 'none'; });
}

function turnsFor(gid) {
  if (!coachTurns[gid]) {
    let saved = [];
    try { saved = JSON.parse(sessionStorage.getItem('cloudpeak-coach-' + gid) || '[]'); } catch (e) { saved = []; }
    coachTurns[gid] = Array.isArray(saved) ? saved.filter((t) => t && typeof t.q === 'string' && typeof t.a === 'string') : [];
  }
  return coachTurns[gid];
}

function saveTurns(gid) {
  try { sessionStorage.setItem('cloudpeak-coach-' + gid, JSON.stringify(coachTurns[gid] || [])); } catch (e) { /* private mode */ }
}

function fillCoachGames(games) {
  const sel = $('coach-game');
  const keep = sel.value;
  while (sel.firstChild) sel.removeChild(sel.firstChild);
  const usable = (games || []).filter((g) => g.game && g.game.game_id !== undefined && g.game.game_id !== null);
  usable.forEach((g) => {
    const opt = el('option', '', gameTitle(g));
    opt.value = String(g.game.game_id);
    sel.appendChild(opt);
  });
  if (!usable.length) {
    const opt = el('option', '', '还没有结束并记下的对局');
    opt.value = '';
    sel.appendChild(opt);
  }
  if (keep && usable.some((g) => String(g.game.game_id) === keep)) sel.value = keep;
  sel.disabled = !usable.length;
  $('coach-ask').disabled = !usable.length || coachBusy;
  renderCoach();
}

function setAnswer(text, isError, meta) {
  const box = $('coach-answer');
  box.className = 'coach-answer' + (isError ? ' error' : '');
  box.textContent = text || '';
  $('coach-meta').textContent = meta || '';
}

function answerMeta(res) {
  const bits = [];
  if (res.model) bits.push('模型 ' + res.model);
  const u = res.usage || {};
  if (typeof u.input_tokens === 'number') bits.push('输入 ' + u.input_tokens + ' tokens' + (u.cache_read_input_tokens ? '（缓存命中 ' + u.cache_read_input_tokens + '）' : ''));
  if (typeof u.output_tokens === 'number') bits.push('输出 ' + u.output_tokens);
  if (res.truncated) bits.push('回答被截断（到了长度上限）');
  return bits.join(' · ');
}

function renderCoach() {
  const gid = $('coach-game').value;
  const hist = $('coach-history');
  while (hist.firstChild) hist.removeChild(hist.firstChild);
  if (!gid) { setAnswer('', false, ''); return; }
  const turns = turnsFor(gid);
  const last = turns[turns.length - 1];
  if (last) setAnswer('问：' + last.q + '\n\n' + last.a, false, last.meta || '');
  else setAnswer('', false, '');
  turns.slice(0, -1).reverse().forEach((t) => {
    const d = el('details', 'coach-turn');
    d.appendChild(el('summary', '', t.q));
    d.appendChild(el('div', 'a', t.a));
    hist.appendChild(d);
  });
}

function focusCoach(gid) {
  setTab('coach');
  const sel = $('coach-game');
  if ([...sel.options].some((o) => o.value === gid)) sel.value = gid;
  renderCoach();
  $('coach-block').scrollIntoView({ behavior: 'smooth', block: 'start' });
  $('coach-q').focus();
}

async function askCoach() {
  const gid = $('coach-game').value;
  const q = $('coach-q').value.trim();
  const status = $('coach-status');
  if (!gid || coachBusy) return;
  if (!q) { status.textContent = '先写一个问题'; return; }
  const turns = turnsFor(gid);
  const history = turns.slice(-COACH_TURNS).map((t) => [t.q, t.a.slice(0, COACH_ANSWER_MAX)]);
  coachBusy = true;
  $('coach-ask').disabled = true;
  status.textContent = '正在分析（大约 10 秒）…';
  try {
    const r = await fetch('/api/coach', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ game_id: gid, question: q, history: history }),
    });
    let res = {};
    try { res = await r.json(); } catch (e) { res = {}; }
    if (!r.ok || res.ok === false || typeof res.answer !== 'string') {
      setAnswer(res.error || ('请求失败（HTTP ' + r.status + '）'), true, '');
      status.textContent = '';
    } else {
      turns.push({ q: q, a: res.answer, meta: answerMeta(res) });
      while (turns.length > COACH_TURNS + 1) turns.shift();
      saveTurns(gid);
      $('coach-q').value = '';
      status.textContent = '';
      renderCoach();
    }
  } catch (e) {
    setAnswer('请求失败：' + e, true, '');
    status.textContent = '';
  } finally {
    coachBusy = false;
    $('coach-ask').disabled = !$('coach-game').value;
  }
}

$('coach-ask').addEventListener('click', askCoach);
$('coach-q').addEventListener('keydown', (ev) => { if (ev.key === 'Enter' && (ev.ctrlKey || ev.metaKey)) askCoach(); });
$('coach-game').addEventListener('change', renderCoach);
$('coach-clear').addEventListener('click', () => {
  const gid = $('coach-game').value;
  if (!gid) return;
  coachTurns[gid] = [];
  saveTurns(gid);
  renderCoach();
});

// ------------------------------------------------------------ the app's bar, and a running program older than this page

function mountBar() {
  const host = document.getElementById('appbar-host');
  if (!host || typeof appBar !== 'function') return;
  while (host.firstChild) host.removeChild(host.firstChild);
  host.appendChild(appBar({ base: '/', current: '/review', brandHref: '/', brandTitle: '回到面板' }));
}

function sayOldProgram() {
  const host = document.getElementById('appbar-host');
  if (!host || typeof oldLine !== 'function' || document.querySelector('.old-program')) return;
  host.appendChild(oldLine());
}

const REVIEW_API = 4;

async function checkProgram() {
  try {
    const r = await fetch('/api/state');
    const d = await r.json();
    if (!(d && typeof d.api === 'number' && d.api >= REVIEW_API)) sayOldProgram();
    if (d?.state && typeof syncMode === 'function') syncMode(d.state);
    if (d && d.state && d.state.ui_theme && typeof applyTheme === 'function') applyTheme(d.state.ui_theme);
  } catch (e) { /* not reached: load() says what failed */ }
}

async function loadIcons() {
  try {
    const r = await fetch('/api/icons');
    if (!r.ok) return;
    const d = await r.json();
    ICONS.champions = new Set(Array.isArray(d.champions) ? d.champions : []);
    ICONS.items = new Set(Array.isArray(d.items) ? d.items : []);
  } catch (e) { /* names fall back cleanly */ }
}

// ------------------------------------------------------------ load

async function load() {
  const overall = document.getElementById('overall');
  await loadIcons();
  let r;
  try {
    r = await fetch('/api/review');
  } catch (e) {
    overall.textContent = '复盘数据加载失败：连不上教练程序（' + e + '）';
    return;
  }
  if (!r.ok) {
    let msg = 'HTTP ' + r.status;
    let body = null;
    try {
      body = await r.json();
      if (body && body.error) msg = body.error + '（HTTP ' + r.status + '）';
    } catch (e) { /* not JSON: keep the status */ }
    if (r.status === 404 && !(body && body.error)) {
      sayOldProgram();
      overall.textContent = '复盘数据加载失败：正在运行的程序还没有这一页要的数据（见上面一行）';
      return;
    }
    overall.textContent = '复盘数据加载失败：' + msg;
    return;
  }
  const data = await r.json();
  showCoachOff(data.coach_off);
  fillCoachGames(data.games);
  renderKpis(data);
  while (overall.firstChild) overall.removeChild(overall.firstChild);
  overall.appendChild(el('div', '', '只记日志（局内未显示建议）：' + summaryText(data.overall_shadow)));
  overall.appendChild(el('div', '', '局内显示了建议：' + summaryText(data.overall_shown)));
  overall.appendChild(el('div', 'small muted', '两类分开统计：看着建议打的局里，“一致”可能只是照着做了；建议至少攒 10–20 局并逐条标注后再评估胜率影响。'));
  const personal = document.getElementById('personal');
  while (personal.firstChild) personal.removeChild(personal.firstChild);
  if (data.personal) personal.appendChild(personalBlock(data.personal));
  const wrap = document.getElementById('games');
  while (wrap.firstChild) wrap.removeChild(wrap.firstChild);
  if (!(data.games || []).length) {
    wrap.appendChild(el('div', 'block app-panel empty', '本机暂无完整对局记录。数据模式不录制新对局，已有记录可在这里查看。'));
  } else {
    (data.games || []).forEach((g, idx) => wrap.appendChild(gameBlock(g, idx)));
  }
}

mountBar();
checkProgram();
window.addEventListener('focus', checkProgram);
setInterval(() => { if (!document.hidden) checkProgram(); }, 5000);
load();
