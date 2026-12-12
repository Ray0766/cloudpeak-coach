'use strict';

// The comp card (the one-image guide), drawn like a stats site's comp detail: a row of the recommended
// augments (a tooltip with the effect and the rounds it is offered at), the name centred with its tier
// letter, the planner code's copy icon and the main action top right; then the trait badges (left), the
// 4 x 7 board of pointy-top hexes (centre; a 后期 / 前期 switch shows an earlier level's lineup when the
// source has one) and the carries' builds (right: portrait + 3 x 3 items, the build first, then the other
// items they hold; under the main carry's build its best radiant item, 光装); under them the tempo / carousel boxes (the
// offer page's card: its emblems too), then 转职 (the emblems Blitz counts among the comp's win conditions: on whom, how
// much better; in a game whether I have it) and 要解锁 (the final board's units the shop shows only once unlocked, with
// the game's condition). Augments are framed and named in their tier's colour (app.css .tier-*). One component in four sizes: 'xl' (no
// game: the home page's card), 'l' (the planning screen, centre), 'm' (the augment offer, the card gallery)
// and 's' (the game strip: the board and the strip's own rows only). In a game the target's card carries
// what you have: lit stars, 有 0–2 / ✓ 2★ / 商店有 on the hexes, greyed units you lack, the next item, the
// tempo now and how to get from your board to it (转型); all of it comes structured from state.view. Out of a game
// the hexes carry only the cost outline and the items (no stars, no carry frame) and the augments are bare icons.
// The board is sized by the card's own width (panel.css: the card is a size container), never clipped.

// ctx = {state, view, size, live, key (the overlay's comp key), alt (viewing another comp: {key, name}),
//        target (state.target when this is its card), stats (out of game: 均名), actions (full view only),
//        headActs (nodes added to the head's actions: the home page's 置顶 / 取消置顶),
//        augExtra (a node under the augments: the closed offer's "这次选了？"), rows (size 's': the strip's rows)}

const CARD_TIER = { 1: 'S', 2: 'A', 3: 'B', 4: 'C', 5: 'D' };  // Blitz's tier 1-5, as the home page shows it
const AUG_CAP = { xl: 9, l: 8, m: 6 };       // augments in the row per size (decorative)
const BUILD_ROWS = { xl: 3, l: 3, m: 2 };    // item rows per carry: the build, then what else they hold
const EARLY_LEVEL = 6;                       // 前期 out of a game: this level's lineup (else the nearest below)
const TRAITS_CAP = 8;

// the 后期 / 前期 switch per comp (card key -> level shown, absent = the final board); kept across redraws
const boardPick = {};
// 后期's level per comp (card key -> a level past the final board whose lineup the board shows, absent = the final board),
// and each card's board redraw (升级补人's rows switch the board too)
const latePick = {};
const boardRedraw = {};

// ------------------------------------------------------------ augment info for the tooltip

// /api/home's augments (desc, rarity, letter, rounds) by id: home.js hands them over when it loads; a card
// drawn before that asks for them once
const AUG_INFO = { map: null, asked: false };

function setAugInfo(list) {
  const map = {};
  (list || []).forEach((a) => { if (a && a.id) map[a.id] = a; });
  AUG_INFO.map = map;
}

async function loadAugInfo() {
  if (AUG_INFO.map || AUG_INFO.asked) return;
  AUG_INFO.asked = true;
  try {
    const r = await fetch('/api/home');
    const d = r.ok ? await r.json() : null;
    if (d && Array.isArray(d.augments)) setAugInfo(d.augments);
    else AUG_INFO.asked = false;  // asked again on the next hover
  } catch (e) { AUG_INFO.asked = false; }
}

const TIP = { node: null, anchor: null };

function tipNode() {
  if (!TIP.node) {
    TIP.node = el('div', 'cc-tip');
    TIP.node.hidden = true;
    TIP.node.setAttribute('role', 'tooltip');
    document.body.appendChild(TIP.node);
  }
  return TIP.node;
}

function augTipBody(a, flags) {
  const info = (AUG_INFO.map || {})[a.id] || {};
  const box = el('div', 'cc-tip-in');
  const rarity = a.rarity || info.rarity;
  const head = add(el('div', 'cc-tip-head'), hasIcon('augments', a.id) ? augTile(a.id, a.name, rarity, 'cc-tip-ico') : null,
    el('b', 'cc-tip-name' + tierText(rarity), a.name || info.name || a.id));
  if (info.rarity_name) head.appendChild(el('span', 'cc-tip-tag tier-tag' + tierText(rarity), info.rarity_name));
  if (info.letter) head.appendChild(el('span', 'cc-tip-tag l-' + info.letter, '评级 ' + info.letter));
  box.appendChild(head);
  if (info.desc) box.appendChild(para(info.desc, 'cc-tip-desc'));
  else if (!AUG_INFO.map) box.appendChild(para('正在读取效果…', 'cc-tip-desc muted'));
  const rounds = (info.rounds || []).slice();
  if (rounds.length) {
    const r = add(el('div', 'cc-tip-rounds'), el('span', 'muted', '回合'));
    rounds.forEach((x) => {
      const l = (info.stages || {})[x] || info.letter;
      r.appendChild(el('span', 'cc-tip-round', x + (l ? ' · ' + l : '')));
    });
    box.appendChild(r);
  }
  if (flags.length) box.appendChild(el('div', 'cc-tip-flags', flags.join(' · ')));
  return box;
}

function showAugTip(anchor, a, flags) {
  if (typeof window === 'undefined' || typeof anchor.getBoundingClientRect !== 'function') return;
  const tip = tipNode();
  TIP.anchor = anchor;
  clear(tip);
  tip.appendChild(augTipBody(a, flags));
  tip.hidden = false;
  const r = anchor.getBoundingClientRect();
  const w = tip.offsetWidth;
  const h = tip.offsetHeight;
  const vw = document.documentElement.clientWidth || window.innerWidth;
  const vh = window.innerHeight;
  const left = Math.max(8, Math.min(r.left + r.width / 2 - w / 2, vw - w - 8));
  let top = r.bottom + 8;
  if (top + h > vh - 8 && r.top - h - 8 > 8) top = r.top - h - 8;
  tip.style.left = Math.round(left) + 'px';
  tip.style.top = Math.round(top) + 'px';
  if (!AUG_INFO.map) {
    loadAugInfo().then(() => { if (TIP.anchor === anchor && !tip.hidden) { clear(tip); tip.appendChild(augTipBody(a, flags)); } });
  }
}

function hideAugTip(anchor) {
  if (TIP.node && TIP.anchor === anchor) { TIP.node.hidden = true; TIP.anchor = null; }
}

// ------------------------------------------------------------ the board

function cardOverlay(ctx, card) {
  if (!ctx.live) return null;
  const v = ctx.view || {};
  const ov = (v.overlays || {})[ctx.key] || (v.overlays || {})[card.key];
  const ids = (card.units || []).map((u) => u.id);
  if (ov && ids.every((id) => id in ov)) return ov;
  // a comp the server did not rank, or a level's lineup with units the final board has not: the board's
  // stars and the shop for the units the server did not mark
  const board = {};
  (((ctx.state.match || {}).me || {}).board || []).forEach((u) => { if (u && u.id) board[u.id] = u.star || 1; });
  const shop = {};
  (v.shop || []).forEach((s) => { if (s.id) shop[s.id] = s.kind; });
  const out = Object.assign({}, ov || {});
  (card.units || []).forEach((u) => {
    if (u.id in out) return;
    const st = board[u.id] || 0;
    const t = u.star || 1;
    const tag = shop[u.id] ? 'shop' : (st >= t && st > 0 ? 'done' : (st ? 'have' : null));
    out[u.id] = { have: [st ? 1 : 0, st ? 1 : 0], star: st, target: t, tag, shop: shop[u.id] || null, none: !st && !shop[u.id],
      text: tag === 'shop' ? '商店有' : tag === 'done' ? (t > 1 ? '✓ ' + t + '★' : '✓') : null };
  });
  return out;
}

function placedIds(card) {
  const s = new Set();
  (((card.board || {}).cells) || []).forEach((row) => (row || []).forEach((id) => { if (id) s.add(id); }));
  return s;
}

// 转职 (card.emblems_needed, at most 2, each with its holder): holder id -> [{i (its place in the list), item, name, holder}]
function emblemMap(card) {
  const m = {};
  (card.emblems_needed || []).forEach((e, i) => {
    if (e && e.item && e.holder && e.holder.id) (m[e.holder.id] = m[e.holder.id] || []).push(Object.assign({ i }, e));
  });
  return m;
}

function emblemTip(e) { return '转职：' + (e.name || e.item) + ' 给 ' + ((e.holder || {}).name || uname((e.holder || {}).id)); }

// the emblem's icon as a small badge (on the holder's hex, or on its portrait in the carries column); 转 without the icon
function emblemBadge(list, cls) {
  const b = el('span', cls);
  list.forEach((e) => {
    b.appendChild(hasIcon('items', e.item) ? ico('items', e.item, e.name, { cls: 'tiny emb', title: emblemTip(e) }) : el('span', 'emb-txt', '转'));
  });
  b.title = list.map(emblemTip).join('；');
  return b;
}

// the name written on a portrait (Ray 2026-11-30: 一图流给每个弈子的头上写个名字): a name with a "·" or a "和" by its first
// part (烈娜塔·戈拉斯克 → 烈娜塔, 努努和威朗普 → 努努), any other in full (none is longer than five characters then); the
// whole name is the cell's tooltip
function hexLabel(name) {
  const s = String(name || '');
  const part = s.split(/[·・和]/)[0];
  return part && part.length < s.length && part.length >= 2 ? part : s;
}

// a unit on a card the page lets open (ctx.onUnit: 一图流 and the card over the home page open its item tables, Ray
// 2026-12-07: 一图流的时候我要点开每个弈子都能直接显示他的装备胜率): a button (Enter / Space too), the click kept from
// the card under it
function unitLink(node, u, onUnit) {
  if (!node || !u || !u.id || typeof onUnit !== 'function') return node;
  const name = u.name || uname(u.id);
  const open = (ev) => { if (ev && ev.stopPropagation) ev.stopPropagation(); onUnit({ id: u.id, name, cost: u.cost || T.costs[u.id] }); };
  node.classList.add('unit-link');
  node.tabIndex = 0;
  node.setAttribute('role', 'button');
  node.setAttribute('aria-label', name + '：看装备胜率');
  node.addEventListener('click', open);
  node.addEventListener('keydown', (ev) => {
    if (ev.target !== node || (ev.key !== 'Enter' && ev.key !== ' ')) return;
    ev.preventDefault();
    open(ev);
  });
  node.title = (node.title ? node.title + '\n' : '') + '点开看 ' + name + ' 的装备胜率';
  return node;
}

function hexCell(u, ov, opts) {
  const cell = el('div', 'hex-cell' + (u ? '' : ' hex-void'));
  const hex = el('div', 'hex' + (u ? ' filled ' + costClass(u.cost || T.costs[u.id]) : ''));
  cell.appendChild(hex);
  if (!u) return cell;
  if (hasIcon('champions', u.id)) {
    const img = el('img');
    img.src = iconUrl('champions', u.id);
    img.alt = u.name || u.id;
    hex.appendChild(img);
    // its name on the portrait, above the items (the stars are at the top, 有 n under the hex): not on the strip's
    // small board (opts.names false)
    const nm = hexLabel(u.name || uname(u.id));
    if (opts.names !== false) cell.appendChild(el('span', 'hex-nm' + (nm.length >= 5 ? ' long' : ''), nm));
  } else {  // the name in at most two lines, the whole name in the tooltip
    hex.classList.add('no-img');
    const label = String(u.name || uname(u.id));
    const nm = el('span', 'hex-name' + (label.length > 4 ? ' long' : ''));
    nm.appendChild(el('span', 'hex-name-text', label));
    hex.appendChild(nm);
  }
  if (u.carry && opts.live) cell.classList.add('carry');
  const h = ov ? ov[u.id] : null;
  const t = u.star || 1;
  if (h && h.shop) cell.classList.add('hit');
  if (h && h.none) cell.classList.add('none');
  if ((t > 1 || h) && opts.live) {
    const have = h ? Math.min(h.star || 0, t) : t;
    const s = el('span', 'hex-stars');
    add(s, el('span', 'on', '★'.repeat(have)), el('span', 'off', '★'.repeat(Math.max(t - have, 0))));
    cell.appendChild(s);
  }
  if ((u.items || []).length && !opts.noItems) {
    cell.classList.add('has-items');
    const its = el('span', 'hex-items');
    u.items.slice(0, 3).forEach((i) => its.appendChild(ico('items', i.id, i.name, { cls: 'tiny' + (i.fill ? ' fill' : ''), title: i.name + fillTip(i) })));
    cell.appendChild(its);
  }
  if (h && h.text && !opts.noTags) cell.appendChild(el('span', 'hex-tag tag-' + h.tag, h.text));
  const emb = (opts.emblems || {})[u.id];  // the emblem the comp needs on this unit: its badge on the hex
  if (emb) cell.appendChild(emblemBadge(emb, 'hex-emb'));
  if (u.add) {  // a level past the final board: a unit that level adds (upCard)
    cell.classList.add('added');
    cell.appendChild(el('span', 'hex-add', '补'));
  }
  if (u.fresh) {  // my board (layouts.py): a unit the comp gained since I moved its units, on its recommended hex
    cell.classList.add('fresh');
    cell.appendChild(el('span', 'hex-new', '新'));
  }
  cell.title = (u.add ? '升级补：' : '') + (u.fresh ? '阵容更新后新进来的，放在推荐位置：' : '') + (u.name || uname(u.id)) + (t > 1 ? ' ' + t + '★' : '') + (u.carry ? '（主C）' : '') +
    ((u.items || []).length ? '：' + u.items.map((i) => i.name + fillTip(i)).join(' / ') : '') + (h && h.text ? ' · ' + h.text : '') +
    (emb ? ' · ' + emb.map(emblemTip).join('；') : '') + unitAbout(u);
  return cell;
}

// a unit's role and ability under its tooltip (compcard.unit_about: the set data's role and ability, per-star numbers
// joined with "/"; Ray 2026-11-30: 所有弈子的技能应该都去搜出来)
function unitAbout(u) {
  const a = (u && u.ability) || null;
  const bits = [u && u.role ? '定位：' + u.role : '', a && (a.name || a.desc) ? '技能「' + (a.name || '') + '」：' + (a.desc || '') : ''].filter(Boolean);
  return bits.length ? '\n\n' + bits.join('\n') : '';
}

// the hex board (row 0 = the front row), or the units in a row when the source has no positions; units
// Utility fills (Ray 2026-12-05: 阵容里没有自带重伤的弈子，就先做重伤装；副C、副T 的第一件就是功能装): a holder's items in the
// order they are made, the utility item first, the item a fill adds in place of the one it replaces, marked (``fill``,
// its tag 补重伤 / 补护甲击碎 / 补魔抗击碎). Out of a game the card's own (compcard.utility_onto: the comp's); in a game, on
// the target's card, the hand's (view.craft.components.holders: items.component_plan, its own variant of an effect
// when it makes one) - names from the card's items when the plan does not name one.
function liveHolders(ctx) {
  if (!ctx || !ctx.live || ctx.alt) return null;
  const hs = (((ctx.view || {}).craft || {}).components || {}).holders;
  return Array.isArray(hs) && hs.length ? hs : null;
}

function cardItemNames(card) {
  const names = {};
  const put = (i) => { if (i && i.id && i.name && !names[i.id]) names[i.id] = i.name; };
  (card.carries || []).forEach((c) => {
    (c.items || []).forEach(put);
    (c.alternatives || []).forEach(put);
    (c.metatft_builds || []).forEach((b) => (b.items || []).forEach(put));
  });
  (card.units || []).forEach((u) => (u.items || []).forEach(put));
  (card.utility_fills || []).forEach((f) => { put({ id: f.item, name: f.item_name }); put({ id: f.replaces, name: f.replaces_name }); });
  return names;
}

function shownItems(card, ctx, uid, items) {
  const hs = liveHolders(ctx);
  const h = hs ? hs.find((x) => x.unit === uid) : null;
  if (!h || !(h.shown_build || []).length) return items || [];
  const mine = {};
  (items || []).forEach((i) => { if (i && i.id && !mine[i.id]) mine[i.id] = i; });
  const fills = {};
  (h.fills || []).forEach((f) => { fills[f.item] = f; });
  const names = cardItemNames(card);
  return h.shown_build.map((x) => {
    const it = Object.assign({}, mine[x.id] || { id: x.id }, { name: (mine[x.id] || {}).name || x.name || names[x.id] || x.id });
    delete it.fill;
    if (fills[x.id]) it.fill = fills[x.id];
    return it;
  });
}

// the fills the card shows: the hand's in a game (its target's card), else the comp's
function cardFills(card, ctx) {
  const hs = liveHolders(ctx);
  if (hs) return [].concat(...hs.map((h) => h.fills || []));
  return card.utility_fills || [];
}

function fillTip(i) { return i && i.fill ? '（' + i.fill.tag + '：' + i.fill.text + '）' : ''; }

// one line per fill under the builds: its tag, who wears what, what it replaces (the whole reason in the tooltip); the
// fill's item is marked on the board and in the build as well
function fillsBlock(card, ctx) {
  const fs = cardFills(card, ctx);
  if (!fs.length) return null;
  const box = el('div', 'cc-fills');
  fs.forEach((f) => {
    const r = add(el('div', 'cc-fill'), chip(f.tag, 'mini fill'), ico('items', f.item, f.item_name, { size: 18 }),
      el('span', '', (f.unit_name || uname(f.unit)) + ' 带 ' + (f.item_name || f.item) + (f.replaces_name ? '（替换' + f.replaces_name + '）' : '')));
    r.title = f.text || '';
    box.appendChild(r);
  });
  return box;
}

// the units off the board (另带) folded to one line, 「N 个 · 已收起」 (the offer page's card, its fold's last step); the
// words go in only then, so a page that does not fold them has none of them
function foldUnplaced(wrap) {
  wrap.classList.add('no-unplaced');
  if (!wrap.querySelectorAll) return;
  wrap.querySelectorAll('.unplaced:not(.only)').forEach((r) => {
    if (r.dataset && r.dataset.fold && !r.querySelector('.up-fold')) r.appendChild(el('span', 'up-fold', r.dataset.fold));
  });
}

// my board (Ray 2026-12-07: 一图流上的弈子我要可以自己挪动位置; cloudpeak/layouts.py): on a card whose page saves boards
// (ctx.onLayout) a unit is dragged with the mouse onto another hex of the final board - an empty one: it moves there; a
// unit's: the two swap; nothing goes on or off the board. ctx.onLayout(card, spots) gets every placed unit's [row, col]
// after it (the page saves them: /api/layout). A press that moves less than DRAG_PX is a click (the unit's item tables).
const DRAG_PX = 6;

// every placed unit's [row, col] with one unit moved to ``to`` (the unit there, if any, to its hex)
function movedSpots(card, id, to) {
  const spots = {};
  let from = null;
  (((card.board || {}).cells) || []).forEach((row, r) => (row || []).forEach((x, c) => {
    if (!x) return;
    spots[x] = [r, c];
    if (x === id) from = [r, c];
  }));
  if (!from || (from[0] === to[0] && from[1] === to[1])) return null;
  const other = ((((card.board || {}).cells) || [])[to[0]] || [])[to[1]];
  spots[id] = [to[0], to[1]];
  if (other && other !== id) spots[other] = from;
  return spots;
}

// the card with those spots, before the program has answered (layouts.apply's fields: mine, no new units)
function cardWithSpots(card, spots) {
  const b = card.board || {};
  const rows = b.rows || 4;
  const cols = b.cols || 7;
  const cells = [];
  for (let r = 0; r < rows; r += 1) cells.push(new Array(cols).fill(null));
  Object.keys(spots).forEach((id) => { cells[spots[id][0]][spots[id][1]] = id; });
  const units = (card.units || []).map((u) => (spots[u.id] && isNum(u.row)
    ? Object.assign({}, u, { row: spots[u.id][0], col: spots[u.id][1], pos: spots[u.id][0] * cols + spots[u.id][1] }) : u));
  return Object.assign({}, card, { units, board: Object.assign({}, b, { cells, mine: true, new: [] }) });
}

function dragBoard(box, card, ctx) {
  if (!box.addEventListener) return;
  box.classList.add('can-drag');
  box.querySelectorAll('img').forEach((i) => { i.draggable = false; });
  // the hex a point is on: the nearest hex's centre, within its width (the rows overlap, a hex is not its box); not the
  // one picked up (it follows the pointer, its centre is always nearest)
  const hexAt = (x, y, held) => {
    let best = null;
    let bd = Infinity;
    box.querySelectorAll('.hex-cell').forEach((c) => {
      if (c === held) return;
      const r = c.getBoundingClientRect();
      const d = Math.hypot(x - (r.left + r.width / 2), y - (r.top + r.height / 2));
      if (d < bd) { bd = d; best = c; }
    });
    return best && bd <= best.getBoundingClientRect().width * 0.6 ? best : null;
  };
  box.addEventListener('pointerdown', (ev) => {
    if (ev.button !== 0 || ev.isPrimary === false) return;
    const from = ev.target && ev.target.closest ? ev.target.closest('.hex-cell[data-id]') : null;
    if (!from || !box.contains(from)) return;
    ev.preventDefault();  // no text selection, no picture dragged off
    const doc = box.ownerDocument || document;
    const x0 = ev.clientX;
    const y0 = ev.clientY;
    let dragging = false;
    let on = null;
    const move = (e) => {
      if (e.pointerId !== ev.pointerId) return;
      const dx = e.clientX - x0;
      const dy = e.clientY - y0;
      if (!dragging && Math.hypot(dx, dy) < DRAG_PX) return;
      dragging = true;
      from.classList.add('dragging');
      box.classList.add('dragging-on');
      from.style.transform = 'translate(' + dx + 'px, ' + dy + 'px)';
      const next = hexAt(e.clientX, e.clientY, from);
      if (next !== on) {
        if (on) on.classList.remove('drop-on');
        on = next;
        if (on) on.classList.add('drop-on');
      }
    };
    const end = (e) => {
      if (e.pointerId !== ev.pointerId) return;
      doc.removeEventListener('pointermove', move);
      doc.removeEventListener('pointerup', end);
      doc.removeEventListener('pointercancel', end);
      from.classList.remove('dragging');
      box.classList.remove('dragging-on');
      from.style.transform = '';
      if (on) on.classList.remove('drop-on');
      if (!dragging) return;
      // the click the release makes is not a click on the unit (its item tables)
      const swallow = (c) => { c.stopPropagation(); c.preventDefault(); };
      box.addEventListener('click', swallow, true);
      setTimeout(() => box.removeEventListener('click', swallow, true), 0);
      if (e.type !== 'pointerup' || !on) return;
      const spots = movedSpots(card, from.dataset.id, [Number(on.dataset.r), Number(on.dataset.c)]);
      if (spots) ctx.onLayout(card, spots);
    };
    doc.addEventListener('pointermove', move);
    doc.addEventListener('pointerup', end);
    doc.addEventListener('pointercancel', end);
  });
}

// under my board: 我的站位, the units the comp gained since (on their recommended hexes), 恢复推荐站位 (ctx.onLayoutReset)
function mineLine(card, ctx, fresh) {
  const line = el('div', 'board-mine');
  const tag = el('span', 'mine-tag', '我的站位');
  tag.title = '你拖动调整过的站位（每套阵容单独存）；推荐站位还在，点「恢复推荐站位」换回';
  line.appendChild(tag);
  if (fresh.size) {
    const names = (card.units || []).filter((u) => fresh.has(u.id)).map((u) => u.name || uname(u.id));
    line.appendChild(el('span', 'mine-new', '新进阵容：' + names.join('、') + '（放在推荐位置）'));
  }
  if (ctx && typeof ctx.onLayoutReset === 'function') line.appendChild(btn('恢复推荐站位', 'mine-reset', () => ctx.onLayoutReset(card), '换回数据给的推荐站位（你的站位会删掉）'));
  return line;
}

// a board saved here reaches the other pages' cards (home.js saves it; app.js keeps cards it fetched)
T.layoutHooks = T.layoutHooks || [];
function layoutSaved(card) { T.layoutHooks.forEach((f) => { try { f(card); } catch (e) { console.error(e); } }); }

// the source lists without a position (higher-level Blitz lineups) follow in a row of their own
function boardBlock(card, ctx, opts) {
  const o = opts || {};
  const ov = cardOverlay(ctx, card);
  const byId = {};
  (card.units || []).forEach((u) => { byId[u.id] = liveHolders(ctx) ? Object.assign({}, u, { items: shownItems(card, ctx, u.id, u.items) }) : u; });
  const cells = (card.board || {}).cells;
  const wrap = el('div', 'board-wrap');
  const placed = placedIds(card);
  if (Array.isArray(cells) && placed.size) {
    const shifted = new Set((card.board || {}).shifted_rows || []);
    const mine = !!(o.own && (card.board || {}).mine);
    const fresh = new Set(mine ? (card.board || {}).new || [] : []);
    const box = el('div', 'hex-board');
    if (!o.noLabels) box.appendChild(el('div', 'hex-label', '前排'));
    cells.forEach((row, r) => {
      const ln = el('div', 'hex-row' + (shifted.has(r) ? ' shifted' : ''));
      (row || []).forEach((id, c) => {
        let u = id ? (byId[id] || { id, name: uname(id) }) : null;
        if (u && fresh.has(u.id)) u = Object.assign({}, u, { fresh: true });
        const cell = u && ctx && ctx.onUnit ? unitLink(hexCell(u, ov, o), u, ctx.onUnit) : hexCell(u, ov, o);
        cell.dataset.r = String(r);
        cell.dataset.c = String(c);
        if (u) cell.dataset.id = u.id;
        ln.appendChild(cell);
      });
      box.appendChild(ln);
    });
    if (!o.noLabels) box.appendChild(el('div', 'hex-label', '后排'));
    wrap.appendChild(box);
    const canMove = !!(o.own && ctx && typeof ctx.onLayout === 'function');
    if (canMove) dragBoard(box, card, ctx);
    if (mine && !o.noLabels) wrap.appendChild(mineLine(card, ctx, fresh));
    else if (canMove && !o.noLabels) wrap.appendChild(el('div', 'board-mine hint', '按住弈子拖到别的格子可调整站位'));
    if (o.own && (card.board || {}).layout_error) wrap.appendChild(el('div', 'board-mine error block-error', card.board.layout_error));
  }
  const rest = (card.units || []).filter((u) => !placed.has(u.id));
  if (rest.length) {
    const row = el('div', 'unplaced' + (placed.size ? '' : ' only'));
    if (placed.size) row.appendChild(el('span', 'up-label', '另带'));
    rest.forEach((u) => {
      const h = ov ? ov[u.id] : null;
      const c = el('span', 'up-unit' + (h && h.shop ? ' hit' : '') + (h && h.none ? ' none' : ''));
      c.appendChild(face(u.id, u.name, { cost: u.cost, size: o.faceSize || 40, cls: u.carry ? 'carry' : '' }));
      const t = u.star || 1;
      if (t > 1 || h) {
        const have = h ? Math.min(h.star || 0, t) : t;
        add(c, add(el('span', 'up-stars'), el('span', 'on', '★'.repeat(have)), el('span', 'off', '★'.repeat(Math.max(t - have, 0)))));
      }
      if (h && h.text && !o.noTags) c.appendChild(el('span', 'up-tag tag-' + h.tag, h.text));
      if (ctx && ctx.onUnit) unitLink(c, u, ctx.onUnit);
      row.appendChild(c);
    });
    if (placed.size) {  // folded (the offer page's card in a short window, foldUnplaced): one short line, the names on hover
      row.dataset.fold = rest.length + ' 个 · 已收起';
      row.title = '另带：' + rest.map((u) => u.name || uname(u.id)).join('、');
    }
    wrap.appendChild(row);
  }
  return wrap;
}

// the levels' lineups shown under 前期: the source's lineups below the final board's size (thin ones, seen on
// too few boards, left out as before)
function earlyLineups(card) {
  const n = (card.units || []).length;
  return (card.lineups || []).filter((x) => !x.thin && isNum(x.level) && x.level < n && (x.units || []).length);
}

// 前期's first level: in a game the level you are at (else the nearest below it), out of one EARLY_LEVEL
function defaultEarly(early, ctx) {
  const lv = ctx.live && !ctx.alt ? (ctx.view.tempo || {}).level : null;
  const want = isNum(lv) ? lv : EARLY_LEVEL;
  const below = early.filter((x) => x.level <= want);
  return (below.length ? below[below.length - 1] : early[0]).level;
}

// a level's lineup as a card the board can draw: its units (the final board's carries marked), its cells
function lineupCard(card, lu) {
  const carries = new Set((card.units || []).filter((u) => u.carry).map((u) => u.id));
  return { key: card.key, board: Object.assign({}, card.board || {}, { cells: lu.cells }),
    units: (lu.units || []).map((u) => ({ id: u.id, name: u.name, cost: u.cost, star: 1, carry: carries.has(u.id), items: [] })) };
}

// levelling past the final board (compcard.level_ups: a reroll comp's 7 units at 8, 9, 10): the levels the data has a
// lineup for, seen on enough boards, that change the board
function upLevels(card) {
  return ((card.level_ups || {}).levels || []).filter((x) => x && !x.missing && !x.thin && ((x.adds || []).length || (x.drops || []).length));
}

// such a level as a card the board can draw: that level's lineup and spots, the final board's units as they are (stars,
// items, carry), the ones it adds marked (hexCell: 补)
function upCard(card, x) {
  const lu = (card.lineups || []).find((l) => l.level === x.level);
  if (!lu) return card;
  const mine = {};
  (card.units || []).forEach((u) => { mine[u.id] = u; });
  const seen = new Set();
  const units = [];
  (lu.units || []).forEach((u) => {
    if (seen.has(u.id)) return;
    seen.add(u.id);
    units.push(mine[u.id] || { id: u.id, name: u.name, cost: u.cost, star: 1, items: [], add: true });
  });
  return { key: card.key, board: Object.assign({}, card.board || {}, { cells: lu.cells }), units };
}

function boardOpts(ctx) {
  const s = ctx.size;
  return { faceSize: s === 'xl' ? 48 : s === 'm' ? 32 : 40, live: !!ctx.live };
}

// the board column: the 后期 / 前期 switch (only when the source has earlier lineups), under 后期 the final board's level
// and the levels past it (upLevels: a reroll comp's 8 / 9 / 10), and the board; both redraw the board in place
function boardCol(card, ctx) {
  const col = el('div', 'cc-board');
  const early = earlyLineups(card);
  const ups = upLevels(card);
  const host = el('div', 'cc-board-host');
  const inferred = !!(card.board || {}).inferred;
  const bar = early.length || inferred || ups.length ? el('div', 'cc-phase') : null;
  const key = card.key || '';
  const emblems = emblemMap(card);
  const draw = () => {
    const pick = early.find((x) => x.level === boardPick[key]) || null;
    const up = pick ? null : ups.find((x) => x.level === latePick[key]) || null;
    clear(host);
    const shown = pick ? lineupCard(card, pick) : up ? upCard(card, up) : card;
    host.appendChild(boardBlock(shown, ctx, Object.assign(boardOpts(ctx), { emblems, own: shown === card })));
    col.classList.toggle('early', !!pick);
    col.classList.toggle('level-up', !!up);
    // an emblem whose holder this board does not show (an early lineup): its badge goes on the holder in the carries
    // column (buildsCol; panel.css shows .cc-emb-badge.emb-iN while the board column says emb-miss-N)
    const onBoard = placedIds(shown);
    (card.emblems_needed || []).forEach((e, i) => col.classList.toggle('emb-miss-' + i, !!(e && e.holder && e.holder.id && !onBoard.has(e.holder.id))));
    if (!bar) return;
    clear(bar);
    if (inferred) {
      const tag = el('span', 'cc-inferred', '推断站位');
      tag.title = '这套阵容的数据没有站位：按棋子最相近的阵容和各棋子常站的位置摆的';
      bar.appendChild(tag);
    }
    if (!early.length) { lateLevels(); return; }  // no earlier lineups: still the level-ups' buttons under 后期
    const seg = el('div', 'cc-seg');
    seg.setAttribute('role', 'group');
    seg.setAttribute('aria-label', '后期 / 前期站位');
    const bLate = el('button', 'cc-seg-btn' + (pick ? ' cc-switch' : ' on'), '后期');
    bLate.type = 'button';
    bLate.title = '看最终成型阵容';
    bLate.setAttribute('aria-pressed', pick ? 'false' : 'true');
    bLate.addEventListener('click', () => { if (boardPick[key]) { delete boardPick[key]; draw(); } });
    const bEarly = el('button', 'cc-seg-btn' + (pick ? ' on' : ' cc-switch'), '前期');
    bEarly.type = 'button';
    bEarly.title = '看前期过渡阵容';
    bEarly.setAttribute('aria-pressed', pick ? 'true' : 'false');
    bEarly.addEventListener('click', () => { if (!boardPick[key]) { boardPick[key] = defaultEarly(early, ctx); draw(); } });
    add(seg, bLate, bEarly);
    bar.appendChild(seg);
    if (pick) {
      const lv = el('div', 'cc-levels');
      early.forEach((x) => {
        const b = btn(x.level + ' 级' + (x.stage ? ' ' + x.stage : ''), 'cc-lv' + (x.level === pick.level ? ' on' : ''), () => { boardPick[key] = x.level; draw(); },
          x.level + ' 级的阵容' + (x.stage ? '（约 ' + x.stage + ' 到这个等级）' : ''));
        lv.appendChild(b);
      });
      bar.appendChild(lv);
    }
    lateLevels();
  };
  // under 后期: the final board's level, then each level past it with a lineup; one picked: its lineup, the added units 补
  const lateLevels = () => {
    if (boardPick[key] && early.some((x) => x.level === boardPick[key])) return;
    if (!ups.length) return;
    const n = (card.level_ups || {}).final;
    const on = latePick[key];
    const lv = el('div', 'cc-levels cc-up-levels');
    lv.appendChild(btn(n + ' 级', 'cc-lv' + (ups.some((x) => x.level === on) ? '' : ' on'), () => { delete latePick[key]; draw(); },
      '成型的阵容（' + n + ' 个弈子）'));
    ups.forEach((x) => lv.appendChild(btn(x.level + ' 级', 'cc-lv' + (x.level === on ? ' on' : ''), () => { latePick[key] = x.level; draw(); },
      '升到 ' + x.level + ' 级：' + upText(x))));
    bar.appendChild(lv);
  };
  boardRedraw[key] = draw;
  draw();
  if (bar) col.appendChild(bar);
  col.appendChild(host);
  return col;
}

// ------------------------------------------------------------ traits, builds, augments

// a trait's badge colour: Blitz's style (1 bronze, 2 silver, 3 unique, 4 gold, 5 prismatic), else by the
// breakpoints reached (one unit at its first breakpoint: a unique trait)
function traitStyle(t) {
  const st = t.style;
  if (isNum(st) && st > 0) return st >= 5 ? 'prism' : st === 4 ? 'gold' : st === 3 ? 'unique' : st === 2 ? 'silver' : 'bronze';
  const tier = t.tier || 0;
  if (t.count === 1 && tier >= 1) return 'unique';
  return tier >= 3 ? 'gold' : tier === 2 ? 'silver' : 'bronze';
}

// the traits as badges (the card lists them most units first); with ``cap`` the first cap - 1 and a "+N" chip
// (the rest in its tooltip)
function traitsCol(card, cap) {
  const box = el('div', 'cc-traits');
  const list = card.traits || [];
  const n = cap && list.length > cap ? cap - 1 : list.length;
  list.slice(0, n).forEach((t) => {
    const b = add(el('span', 'cc-trait st-' + traitStyle(t)), el('span', 'cc-trait-hex', Array.from(String(t.name || '?'))[0]),
      el('span', 'cc-trait-n', String(t.count)), el('span', 'cc-trait-name', t.name));
    b.title = t.name + ' ' + t.count + (t.desc ? '\n\n' + t.desc : '');  // the trait's own text with its tiers (compcard._traits)
    box.appendChild(b);
  });
  if (n < list.length) {
    const more = el('span', 'cc-trait more', '+' + (list.length - n));
    more.title = list.slice(n).map((t) => t.name + ' ' + t.count).join('、');
    box.appendChild(more);
  }
  return box;
}

// 光装推荐 (Ray 2026-12-07: 我还要一个阵容里谁带光明装胜率最高的推荐; compcard: card.radiant, pages.radiant_picks): the
// comp's units that gain most from a radiant item, each with its best one or two - a small table under the builds:
// the unit (a click opens its item tables, the same numbers), the item, 名次差 (the sort), 登顶率, 前四率, 局数. Sorted by
// 名次差, not by 登顶率: the head says so, the rule is in its tooltip. Folded with the other specials (no-special).
function radPct(v) { return isNum(v) ? (Math.round(v * 1000) / 10) + '%' : '—'; }
function radiantBlock(card, ctx) {
  const rp = card.radiant;
  if (!rp || !Array.isArray(rp.units) || !rp.units.length) return null;
  const box = el('div', 'cc-special cc-radiant');
  box.title = rp.rule || '';
  box.appendChild(add(el('div', 'cc-rad-head'), el('span', 'cc-special-lab', '光装推荐'), el('span', 'cc-rad-sort', '按名次差排')));
  const grid = el('div', 'cc-rad-grid');
  ['', '光明装', '名次差', '登顶率', '前四率', '局数'].forEach((h) => grid.appendChild(el('span', 'cc-rad-th', h)));
  rp.units.forEach((u) => {
    (u.items || []).forEach((r, k) => {
      const who = el('span', 'cc-rad-unit');
      if (k === 0) {
        const f = face(u.id, u.name, { cost: u.cost, size: 24, cls: 'cc-rad-face' });
        who.appendChild(ctx.onUnit ? unitLink(f, u, ctx.onUnit) : f);
        who.appendChild(el('span', 'cc-rad-uname', u.name || uname(u.id)));
        who.title = u.name || uname(u.id);
      }
      const name = String((r.item || {}).name || '').replace(/^光明版/, '');
      const tip = (u.name || uname(u.id)) + ' 带 ' + ((r.item || {}).name || '') + '：名次差 ' + (isNum(r.diff) ? r.diff.toFixed(2) : '?') +
        '（带它的局比这个弈子不带它的局' + (isNum(r.diff) && r.diff < 0 ? '好 ' : '差 ') + (isNum(r.diff) ? Math.abs(r.diff).toFixed(2) : '?') + ' 名）' +
        (r.letter ? '，评级 ' + r.letter : '') + '，登顶率 ' + radPct(r.win) + '，前四率 ' + radPct(r.top4) +
        (isNum(r.avg) ? '，平均第 ' + r.avg.toFixed(2) + ' 名' : '') + (isNum(r.games) ? '，' + r.games + ' 局' : '');
      const item = add(el('span', 'cc-rad-item'), ico('items', (r.item || {}).id, (r.item || {}).name, { size: 22, cls: 'cc-rad-ico', title: tip }),
        el('span', 'cc-rad-iname', name));
      item.title = tip;
      const diff = el('span', 'cc-rad-num cc-rad-diff' + (r.letter ? ' l-' + r.letter : ''), isNum(r.diff) ? r.diff.toFixed(2) : '—');
      diff.title = tip;
      add(grid, who, item, diff, el('span', 'cc-rad-num', radPct(r.win)), el('span', 'cc-rad-num', radPct(r.top4)),
        el('span', 'cc-rad-num cc-rad-games', isNum(r.games) ? String(r.games) : '—'));
    });
  });
  box.appendChild(grid);
  return box;
}

// 转职: the emblems Blitz counts among the comp's win conditions (compcard.emblems_needed, at most 2): the emblem, who
// wears it (给 Y), Blitz's own difference (平均名次好 Z 名, 出现在 P% 的这套棋盘); on the target's card in a game where I
// stand (view.emblem_need: 有 / 能合 / 缺); one plain note on why part of that difference is not the emblem's, and the TFT
// Academy authors' sentences about emblems (English, as written)
const EMBLEM_STATUS = { 有: ['手里有', 'good'], 能合: ['能合', 'blue'], 缺: ['这套缺转职', 'warn'] };

function enTipsBox(tips, cls) {
  const d = el('details', 'cc-en-tips' + (cls ? ' ' + cls : ''));
  d.appendChild(el('summary', '', '英文攻略原文'));
  d.appendChild(para('TFT Academy 攻略原文：' + tips.join(' '), 'muted'));
  return d;
}

function emblemRows(card, ctx) {
  const need = card.emblems_needed || [];
  const mine = ctx.live && !ctx.alt && Array.isArray(ctx.view.emblem_need) ? ctx.view.emblem_need : [];
  const rows = need.filter((e) => e && e.item).map((e) => {
    const head = add(el('div', 'emb-need-head'), hasIcon('items', e.item) ? ico('items', e.item, e.name, { cls: 'emb-need-ico' }) : null,
      el('span', 'emb-need-name', e.name || e.item));
    if (e.holder && e.holder.id) add(head, el('span', 'muted', '给'), face(e.holder.id, e.holder.name, { size: 24 }), el('span', 'emb-need-holder', e.holder.name || uname(e.holder.id)));
    const st = (mine.find((m) => m && m.item === e.item) || {}).status;
    if (EMBLEM_STATUS[st]) head.appendChild(el('span', 'emb-need-st st-' + EMBLEM_STATUS[st][1], EMBLEM_STATUS[st][0]));
    const bits = [];
    if (isNum(e.better)) bits.push('带上平均名次' + (e.better >= 0 ? '好 ' : '差 ') + Math.abs(e.better).toFixed(2) + ' 名');
    if (isNum(e.pick_rate)) bits.push('出现在 ' + Math.round(e.pick_rate * 100) + '% 的这套棋盘');
    const row = add(el('div', 'emb-need'), head);
    if (bits.length) row.appendChild(para('Blitz：' + bits[0] + (bits[1] ? '（' + bits[1] + '）' : ''), 'emb-need-stat'));
    return row;
  });
  if (!rows.length) return [];
  if (need.some((e) => e && isNum(e.better))) rows.push(para('这个差距有一部分是因为装备多的棋盘本来就在赢', 'emb-need-note muted'));
  if ((card.emblem_tips || []).length) rows.push(enTipsBox(card.emblem_tips, 'emb-need-tips'));
  return rows;
}

// the units to unlock before the shop shows them (compcard.unlocks_of; in a game the left column's view.unlocks): each
// its portrait and name, the game's condition (and the player level the data gives with it, as the data says it), the
// TFT Academy authors' own sentences about it under that, in English as they wrote them
const UNLOCK_NO_TEXT = '解锁条件要重新取一次数据才显示（托盘「重新取数据」）';

function unlockRows(list) {
  return (list || []).filter((u) => u && u.id).map((u) => {
    const head = add(el('div', 'unlock-head'), face(u.id, u.name, { cost: u.cost, size: 28 }), el('span', 'unlock-name', u.name || uname(u.id)));
    const text = u.text ? u.text + (isNum(u.level) ? '（数据标注：' + u.level + ' 级）' : '') : UNLOCK_NO_TEXT;
    const row = add(el('div', 'unlock-row'), head, para(text, 'unlock-text' + (u.text ? '' : ' muted')));
    if ((u.tips || []).length) row.appendChild(enTipsBox(u.tips, 'unlock-tips'));
    return row;
  });
}

// 升级补人 (compcard.level_ups): past the final board (a reroll comp's 7 units), what the data's most-played lineup adds
// at each level - who and on which row, whom it does without, the traits it moves, Blitz's boards and placement; a level
// the data has no lineup for, or too few boards, said so; TFT Academy's 封顶可加 (no level); without per-level data, why.
// A level's row shows its lineup on the board (boardCol) when clicked.
function traitStep(t) {
  const up = t.tier_to > t.tier_from;
  const down = t.tier_to < t.tier_from;
  return t.name + ' ' + t.from + '→' + t.to + (up ? (t.tier_from ? '（多一档）' : '（新激活）') : down ? '（少一档）' : '');
}

function upText(x) {
  const adds = (x.adds || []).map((a) => a.name + (a.where ? '（' + a.where + '）' : ''));
  const drops = (x.drops || []).map((d) => d.name);
  return [adds.length ? '补 ' + adds.join('、') : '不补人', drops.length ? '换下 ' + drops.join('、') : ''].filter(Boolean).join('，');
}

function levelRows(card) {
  const lu = card.level_ups;
  if (!lu || !isNum(lu.final) || lu.final >= 10) return [];
  const key = card.key || '';
  const rows = (lu.levels || []).map((x) => {
    const row = add(el('div', 'lvup-row'), el('span', 'lvup-lv', x.level + ' 级'));
    if (x.missing) return add(row, para('数据里没有 ' + x.level + ' 级的棋盘', 'lvup-text muted'));
    if (x.thin) return add(row, para('数据里 ' + x.level + ' 级只有 ' + (x.boards || 0) + ' 场，太少，不给', 'lvup-text muted'));
    const what = el('div', 'lvup-text');
    (x.adds || []).forEach((a) => what.appendChild(add(el('span', 'lvup-unit'), face(a.id, a.name, { cost: a.cost, size: 24 }),
      el('b', '', a.name), a.where ? el('span', 'muted', a.where) : null)));
    if (!(x.adds || []).length) what.appendChild(el('span', '', '不补人'));
    if ((x.drops || []).length) what.appendChild(el('span', 'lvup-drop', '换下 ' + x.drops.map((d) => d.name).join('、')));
    row.appendChild(what);
    const tr = (x.traits || []).slice(0, 3).map(traitStep);
    if (tr.length) row.appendChild(para('羁绊：' + tr.join(' · '), 'lvup-traits'));
    row.appendChild(para('Blitz ' + (x.boards || 0) + ' 场' + (isNum(x.avg_place) ? ' · 平均 ' + x.avg_place.toFixed(2) + ' 名' : '') +
      (x.stage ? ' · 约 ' + x.stage + ' 到这级' : ''), 'lvup-stat muted'));
    if (upLevels(card).some((u) => u.level === x.level)) {
      row.classList.add('pick');
      row.title = '在棋盘上看 ' + x.level + ' 级的站位';
      row.addEventListener('click', () => { delete boardPick[key]; latePick[key] = x.level; (boardRedraw[key] || (() => {}))(); });
    }
    return row;
  });
  if (!rows.length && lu.note) rows.push(para(lu.note, 'lvup-note muted'));
  if ((lu.capped || []).length) rows.push(para('TFT Academy 封顶可加：' + lu.capped.map((u) => u.name).join('、') + '（没分等级，也没给站位）', 'lvup-note muted'));
  return rows;
}

// 其他配法 (the same comp's other copies; Ray 2026-11-30 一样的阵容只保留一个; comps.same_comps): the copies of this comp the lists merged into
// one entry - another source's copy, or the same main carry and main trait with a flex unit or two of its own. Each row:
// its letter, name, source, average place and games, and what its board has (+) and lacks (−) against this card's;
// ``ctx.seeVariant(v)`` (the page's 看卡) opens its own card.
const SOURCE_NAME = { blitz: 'Blitz', metatft: 'MetaTFT', academy: 'TFT Academy', featured: '攻略快照' };

function variantRows(card, ctx) {
  return (card.variants || []).filter((v) => v && v.key).map((v) => {
    const name = add(el('span', 'var-name'), v.tier ? el('span', 'cc-tier small t-' + v.tier, v.tier) : null, el('b', '', spaced(v.name || v.key)));
    const stat = [SOURCE_NAME[v.source] || v.source || '', isNum(v.avg_place) ? '均名 ' + v.avg_place.toFixed(2) : '',
      isNum(v.games) ? v.games + ' 局' : ''].filter(Boolean).join(' · ');
    const diff = [(v.plus || []).length ? '多 ' + v.plus.join('、') : '', (v.minus || []).length ? '少 ' + v.minus.join('、') : ''].filter(Boolean).join('；');
    const row = add(el('div', 'var-row'), name, el('span', 'var-stat muted', stat), diff ? el('span', 'var-diff', diff) : null);
    if (ctx && typeof ctx.seeVariant === 'function') {
      row.classList.add('pick');
      row.title = '看「' + spaced(v.name || v.key) + '」的阵容卡';
      row.addEventListener('click', () => ctx.seeVariant(v));
    }
    return row;
  });
}

// in a game 升级补人 shows once you are at the final board's level (a reroll comp's 7) or past it; out of one always
function levelUpNow(card, ctx) {
  if (!ctx.live) return true;
  const lv = (ctx.view.tempo || {}).level;
  return isNum(lv) && isNum((card.level_ups || {}).final) && lv >= card.level_ups.final;
}

// the builds the column shows: the first three carries, and the comp's main tank when he is not one of them (tanks.py:
// his build is by his own statistics, Ray 2026-12-07: 肯定是优先带他胜率最高的那几件装备 - it shows wherever the guide
// lists him)
function shownCarries(card) {
  const cs = card.carries || [];
  if (card.guide_equipment) return cs;
  const out = cs.slice(0, 3);
  const main = cs.find((c) => c.tank && c.tank.rank === 0);
  if (main && !out.includes(main)) out.push(main);
  return out;
}

// under a main tank's build: its numbers by his statistics and the guide's own build with its numbers, both over all his
// boards (every comp, not only this one: the last line says so); the rule in the tooltip. A short window folds the
// guide's row and the last line (no-tanknote), the face keeps all of it in its tooltip
function tankNums(x) {
  const parts = [];
  if (isNum(x.avg)) parts.push('均名 ' + x.avg.toFixed(2));
  if (isNum(x.games)) parts.push(x.games + ' 局');
  return parts.join(' · ');
}
function tankNote(c) {
  const t = c.tank;
  if (!t || !t.build) return null;
  const who = c.name || uname(c.id);
  const src = SOURCE_NAME[(t.was || {}).source] || '攻略';
  const was = t.was || {};
  const wasNums = tankNums(was) || '不到 100 局，没有它的统计';
  const singles = (t.build.rows || []).map((r) => ((r.item || {}).name || '') + (isNum(r.avg) ? ' ' + r.avg.toFixed(2) : '')).join(' · ');
  const box = el('div', 'cc-tanknote');
  let text;
  if (t.same) {
    box.appendChild(add(el('div', 'cc-tank-row'), el('span', 'cc-tank-k', '主坦'), el('span', 'cc-tank-v', src + '这套也是他统计最好的 · ' + tankNums(t.build))));
    text = who + '是主坦，' + src + '这套也是他按统计最好的一套：' + tankNums(t.build);
  } else {
    const head = t.source === 'items' ? '按单件统计' : '按统计';
    box.appendChild(add(el('div', 'cc-tank-row'), el('span', 'cc-tank-k', '主坦' + head),
      el('span', 'cc-tank-v', t.source === 'items' ? singles : tankNums(t.build))));
    const row = add(el('div', 'cc-tank-row was'), el('span', 'cc-tank-k', src + '原配'));
    const icons = el('span', 'cc-tank-icos');
    (was.items || []).forEach((i) => icons.appendChild(ico('items', i.id, i.name, { size: 20, cls: 'cc-tank-ico', title: i.name })));
    add(row, icons, el('span', 'cc-tank-v', wasNums));
    box.appendChild(row);
    text = who + '是主坦，装备按他自己的统计：' + (t.build.items || []).map((i) => i.name).join('、') + '（' +
      (t.source === 'items' ? '没有够局数的三件套，取单件前三：' + singles : tankNums(t.build)) + '）；' + src + '原配 ' +
      (was.items || []).map((i) => i.name).join('、') + '（' + wasNums + '）';
  }
  box.appendChild(el('div', 'cc-tank-foot', '统计是' + who + '在所有阵容里的，不只这套'));
  text += '。统计是' + who + '在所有阵容里的，不只这套';
  box.title = text + '\n' + (t.rule || '');
  box.text = text;
  return box;
}

// the items the comp's effect rules left out of a build (tanks.py, items.effect_reason; Ray 2026-12-07: 主C是法伤，主T为什么
// 要带薄暮), a line each with its reason; what took their place (by the unit's statistics) and the rule in the tooltip. A
// short window folds them (no-dropped), the face keeps them in its tooltip
function droppedNote(c) {
  const rows = (c.dropped || []).filter((r) => r && r.text);
  if (!rows.length) return null;
  const box = el('div', 'cc-dropped');
  rows.forEach((r) => box.appendChild(add(el('div', 'cc-drop-row'), el('span', 'cc-drop-k', '不带'), el('span', 'cc-drop-v', r.text))));
  const fit = c.refit;
  let text = '不带' + rows.map((r) => r.text).join('；不带');
  if (fit) {
    text += '。空出的位置' + (fit.source === 'items' ? '补他单件统计最好的' : '换成他带着其余几件的最好三件套') +
      (isNum(fit.avg) ? '（均名 ' + fit.avg.toFixed(2) + (isNum(fit.games) ? ' · ' + fit.games + ' 局' : '') + '）' : '');
  }
  box.title = text + '\n' + (c.dropped_rule || '') + (fit && fit.rule ? '\n' + fit.rule : '');
  box.text = text;
  return box;
}

// a carry's builds: the portrait and up to 3 rows of 3 items - its build (core items framed), then the other items
// it holds most (the server's alternatives: the source's, then its most played), a row of them only when it is full;
// a main tank's build by his statistics with the guide's under it (tankNote); 光装推荐 and the fills under the builds
function buildsCol(card, ctx) {
  const col = el('div', 'cc-builds');
  const live = ctx.live ? (ctx.view.carries || {}) : {};
  const rows = BUILD_ROWS[ctx.size] || 3;
  shownCarries(card).forEach((c, ci) => {
    const lv = live[c.id] || {};
    const next = lv.next;
    const held = new Set(lv.held || []);
    const b = el('div', 'cc-build');
    const bf = face(c.id, c.name, { cost: c.cost, size: ctx.size === 'm' ? 36 : 44, cls: 'cc-build-face', title: c.name + unitAbout(c) });
    b.appendChild(ctx.onUnit ? unitLink(bf, c, ctx.onUnit) : bf);
    (emblemMap(card)[c.id] || []).forEach((e) => b.appendChild(emblemBadge([e], 'cc-emb-badge emb-i' + e.i)));  // shown when the board lacks it
    const grid = el('div', 'cc-build-items');
    const seen = new Set();
    const build = shownItems(card, ctx, c.id, c.items).slice(0, 3);
    build.forEach((i) => seen.add(i.id));
    const more = [];
    (c.alternatives || []).concat(...(c.metatft_builds || []).map((bd) => bd.items || [])).forEach((i) => {
      if (i && i.id && !seen.has(i.id)) { seen.add(i.id); more.push(i); }
    });
    const shown = new Set();
    // The two published builds are independent sets. Repeated items are intentional.
    const sets = card.guide_equipment ? [build, c.alternatives || []] : [build, more.slice(0, 3), more.slice(3, 6)].slice(0, rows);
    sets.forEach((list, r) => {
      if (!list.length || (!card.guide_equipment && r > 0 && list.length < 3)) return;
      const row = el('div', 'cc-build-row r' + (r + 1));
      if (card.guide_equipment) {
        row.classList.add('guide-set');
        row.dataset.source = r === 0 ? '一图流' : '榜单';
      }
      list.forEach((i) => {
        shown.add(i.id);
        const cls = (r === 0 && i.core ? 'core' : '') + (r === 0 && i.fill ? ' fill' : '') + (next && next.item === i.id ? ' next' : '') + (held.has(i.id) ? ' held' : '');
        const what = i.fill ? fillTip(i) : i.core ? '（核心）' : c.tank && !c.tank.same ? '（主坦按统计）' : '（成装）';
        row.appendChild(ico('items', i.id, i.name, { cls: ('cc-item ' + cls).trim(),
          title: i.name + (card.guide_equipment ? '（' + row.dataset.source + '）' : r === 0 ? what : '（也常带）') + (held.has(i.id) ? '（已有）' : '') }));
      });
      grid.appendChild(row);
    });
    b.appendChild(grid);
    // the main tank drawn past the first three (shownCarries) is the "extra" build a window too short for the rest folds last
    // (no-extra, with the first line of his note)
    const carry = add(el('div', 'cc-carry' + (c.tank ? ' main-tank' : '') + (ci >= 3 ? ' extra' : '')), b);  // the build and its next item stay together when the builds go under the board
    const tn = tankNote(c);
    if (tn) {
      carry.appendChild(tn);
      const f = b.querySelector ? b.querySelector('.cc-build-face') : null;
      if (f) f.title = (c.name || uname(c.id)) + '（主坦）：' + tn.text;
    }
    const dn = droppedNote(c);
    if (dn) {
      carry.appendChild(dn);
      const f = b.querySelector ? b.querySelector('.cc-build-face') : null;
      if (f) f.title = (f.title || c.name || uname(c.id)) + '\n' + dn.text;
    }
    // a build off the unit's usual role (compcard.off_role_notes: a tank's damage build, Ray 2026-11-30) says why under it;
    // folded in a short window, its face keeps it in the tooltip
    if (c.off_role && c.off_role.text) {
      carry.appendChild(para(c.off_role.text, 'cc-offrole'));
      const f = b.querySelector ? b.querySelector('.cc-build-face') : null;
      if (f) f.title = c.off_role.text;
    }
    if (next && ctx.size === 'l') {
      const n = add(el('div', 'next-item'), '先做 ');
      if (!shown.has(next.item)) n.appendChild(ico('items', next.item, next.name, { size: 22, cls: 'next' }));
      add(n, next.name);
      carry.appendChild(n);
    }
    col.appendChild(carry);
  });
  const rad = radiantBlock(card, ctx);  // 光装推荐 with the builds (it took the place of the main carry's 光装 row)
  if (rad) col.appendChild(rad);
  const fills = fillsBlock(card, ctx);
  if (fills) col.appendChild(fills);
  return col;
}

// the row of recommended augments; ``bare``: without them (no augment pick ahead in this game), only the closed offer's
// "这次选了？" when there is one
function augsRow(card, ctx, bare) {
  const list = bare ? [] : (card.augments || []).slice(0, AUG_CAP[ctx.size] || 8);
  const picked = new Set(((ctx.state.augments || {}).picks || []).map((p) => p.id));
  // what is on offer, by family (core.js augFamily: 英勇福袋+ on offer marks a listed 英勇福袋++)
  const offeredIds = ctx.live && (ctx.state.offer || {}).options ? ctx.state.offer.options.map((x) => x.id) : [];
  const families = new Set(offeredIds.map(augFamily));
  const offered = { size: offeredIds.length, has: (id) => families.has(augFamily(id)) };
  const none = !bare && ctx.size === 'm' && ctx.live && offered.size && !list.some((a) => offered.has(a.id));
  if (!list.length && !none && !ctx.augExtra) return null;
  const s = section('card-augs', '推荐海克斯', null, 'cc-augs');
  const row = el('div', 'cc-aug-row');
  list.forEach((a) => {
    const flags = [ctx.live && picked.has(a.id) ? '已选' : '', offered.has(a.id) ? '这次出了' : ''].filter(Boolean);
    const it = el('span', 'cc-aug' + (offered.has(a.id) ? ' offered' : '') + (ctx.live && picked.has(a.id) ? ' picked' : ''));
    it.tabIndex = 0;
    it.setAttribute('aria-label', a.name + (flags.length ? '（' + flags.join('，') + '）' : ''));
    const rarity = a.rarity || ((AUG_INFO.map || {})[a.id] || {}).rarity;  // silver / gold / prismatic: the tile's colours
    if (hasIcon('augments', a.id)) {
      add(it, augTile(a.id, a.name, rarity, 'cc-aug-ico', { title: false }), el('span', 'cc-aug-name', a.name));  // the tooltip is the card's own
    } else {
      it.appendChild(el('span', 'cc-aug-txt' + tierText(rarity), a.name));
    }
    if (flags.length) it.appendChild(el('span', 'cc-aug-flag', flags[flags.length - 1] === '这次出了' ? '出了' : '已选'));
    it.addEventListener('mouseenter', () => showAugTip(it, a, flags));
    it.addEventListener('focus', () => showAugTip(it, a, flags));
    it.addEventListener('mouseleave', () => hideAugTip(it));
    it.addEventListener('blur', () => hideAugTip(it));
    row.appendChild(it);
  });
  if (row.firstChild) s.body.appendChild(add(el('div', 'cc-aug-bar'), el('span', 'cc-aug-lab', '推荐海克斯'), row));
  if (none) s.body.appendChild(para('这次三张都不在阵容卡推荐里：按评级和局势选', 'warn-t cc-aug-none'));
  if (ctx.augExtra) s.body.appendChild(ctx.augExtra);
  if (list.length && typeof window !== 'undefined' && window.addEventListener) loadAugInfo();  // the tooltips' effects, once
  return s;
}

// ------------------------------------------------------------ the boxes under the board

// my emblems (view.craft.emblems): where each is, what it opens in the target, or the alternative that plays it (text);
// the game page's left column (app.js emblemPanel) and the offer page's card (its 纹章 box)
function craftRows(ctx) {
  const craft = ctx.view.craft;
  if (!craft || !(craft.emblems || []).length) return [];
  return craft.emblems.map((e) => {
    const row = add(el('div', 'emb-row'), ico('items', e.item, e.name, { size: 24 }), el('b', '', e.name));
    if (e.where) row.appendChild(el('span', 'muted', e.where));
    if (e.in_target) {
      if (e.effect) row.appendChild(el('span', 'green-t', '→ ' + e.effect));
    } else {
      row.appendChild(el('span', 'muted', '这套不打' + (e.trait || '')));
      if (e.play && e.play.name) row.appendChild(el('span', 'soft', '备选「' + spaced(e.play.name) + '」用得上'));  // text: the alternatives row has its controls
    }
    return row;
  });
}

// a carousel's kind as the page says it (cloudpeak/carousel.py carousel_block): 「5-4 选秀是成装（读屏）」, null when
// not known
// a comp MetaTFT clustered on a hero augment (compcard.needs_hero_note): what the augment makes of its hero; in a game
// without it, what the hero is then and whether the comp still works (orange); with it, said so; out of a game, both
function needsHeroLine(card) {
  const n = card && card.needs_hero;
  if (!n || !n.text) return null;
  if (n.held === true) return para('已拿到「' + n.name + '」：' + n.text.replace(/^这套要[^：]*：/, ''), 'cc-needs held');
  return para(n.text + '。' + (n.held === false ? '你没拿到：' : '') + n.without, 'cc-needs' + (n.held === false ? ' warn' : ''));
}

function carouselKind(c) {
  if (!c || !c.kind_name) return null;
  const src = c.kind_source === 'screen' ? '（读屏）' : c.kind_source === 'rule' ? '（按阶段）' : '';
  return (c.stage ? c.stage + ' ' : '') + '选秀是' + c.kind_name + src;
}

function carouselBlock(card, ctx) {
  // in a game at a carousel of completed (or mixed) items: what to take now (cloudpeak/carousel.py carousel_block's
  // order: the completed picks, for whom), its kind over it; else the comp's component order as before
  const cs = ctx.live ? ((ctx.state.items || {}).carousel || {}) : {};
  // nothing to take at this carousel (1-1 holds no items - a unit gives a fixed reward - or nothing read on it is for
  // the comp): its headline, not the comp's component order as if they were on it
  if (cs.headline && Array.isArray(cs.order) && !cs.order.length) {
    const t = para(cs.headline, 'carousel-kind muted');
    if (cs.note) t.title = cs.note;
    return t;
  }
  if ((cs.kind === 'completed' || cs.kind === 'mixed') && (cs.order || []).length) {
    const box = el('div', 'carousel-now');
    const kind = carouselKind(cs);
    if (kind) box.appendChild(para(kind, 'carousel-kind muted'));
    const row = el('div', 'carousel-row');
    cs.order.slice(0, 3).forEach((o, n) => {
      if (n) row.appendChild(el('span', 'arrow', '›'));
      const who = o.why ? (o.unit_name ? '（给 ' + o.unit_name + '）' : '') : (((o.starts || [])[0] || {}).unit_name ? '（' + o.starts[0].unit_name + ' ' + o.starts[0].name + '）' : '');
      const it = add(el('span', 'carousel-it'), ico('items', o.id || o.component, o.name, { size: 28 }), el('span', '', o.name), who ? el('span', 'muted', who) : null);
      if (o.text) it.title = o.name + '：' + o.text;
      row.appendChild(it);
    });
    box.appendChild(row);
    return box;
  }
  if (!(card.carousel || []).length) return null;
  const row = el('div', 'carousel-row');
  const order = ctx.live ? (cs.order || []) : [];
  (card.carousel || []).slice(0, 3).forEach((i, n) => {
    if (n) row.appendChild(el('span', 'arrow', '›'));
    const o = order.find((x) => x.component === i.id);
    const s = o && (o.starts || [])[0];
    add(row, ico('items', i.id, i.name, { size: 28 }), el('span', '', i.name), s ? el('span', 'muted', '（' + s.unit_name + ' ' + s.name + '）') : null);
  });
  return row;
}

function tempoBlock(card, ctx) {
  const tp = card.tempo || {};
  const ls = tp.level_stage || {};
  const tv = ctx.live && !ctx.alt ? (ctx.view.tempo || null) : null;
  const box = el('div', 'tempo');
  const now = tv && tv.stage ? stageKey(tv.stage) : null;
  let placed = now === null;
  Object.keys(ls).sort((a, b) => Number(a) - Number(b)).forEach((k) => {
    const sk = stageKey(ls[k]);
    if (!placed && sk !== null && sk > now) {
      box.appendChild(el('span', 'now', '现在 ' + tv.stage + (isNum(tv.level) ? ' · ' + tv.level + ' 级' : '')));
      placed = true;
    }
    box.appendChild(el('span', 'lv' + (String(tp.roll_level) === k ? ' roll' : '') + (now !== null && sk !== null && sk <= now ? ' past' : ''), k + ' 级 ' + ls[k]));
  });
  if (!placed) box.appendChild(el('span', 'now', '现在 ' + tv.stage + (isNum(tv.level) ? ' · ' + tv.level + ' 级' : '')));
  const out = [box.firstChild ? box : null];
  if (tp.roll_level) {
    const gold = (tp.level_rolling_gold || {})[String(tp.roll_level)];
    let txt = '在 ' + tp.roll_level + ' 级 D' + (tp.roll_stage ? '（' + tp.roll_stage + '）' : '') + (isNum(gold) && gold > 0 ? ' 约 ' + gold + ' 金' : '');
    if (tv && isNum(tv.level) && tv.pace) txt += ' · 现在 ' + tv.level + ' 级，' + tv.pace;
    out.push(para(txt, 'tempo-line'));
  }
  return out;
}

function stageKey(s) { const m = /^(\d+)-(\d+)$/.exec(s || ''); return m ? Number(m[1]) * 100 + Number(m[2]) : null; }

// the planner code's import warning (the units that may import as another one first, then the other notes)
function plannerNote(card) {
  const pl = card.planner || {};
  if (!pl.code) return null;
  const dup = Array.isArray(pl.dup) ? pl.dup : null;
  return (dup ? [dup.length ? '导入后 ' + dup.join('、') + ' 可能显示成别的棋子' : '', pl.note_other || ''].filter(Boolean).join('；') : pl.note) || null;
}

// out of a game, the reference's two boxes: 核心 (the main carry and its build) and 选秀 | 前期 / 中期 / 后期 (the
// levels before the roll, the roll, the levels after it and the carries' stars)
function coreLine(card) {
  const c = (card.carries || [])[0];
  if (!c) return null;
  const items = (c.items || []).map((i) => i.name).filter(Boolean);
  return add(el('div', 'cc-line'), face(c.id, c.name, { cost: c.cost, size: 24 }), el('b', '', c.name), items.length ? el('span', 'soft', items.join(' · ')) : null);
}

function phaseLines(card) {
  const tp = card.tempo || {};
  const ls = tp.level_stage || {};
  const roll = tp.roll_level;
  const lv = Object.keys(ls).map(Number).filter((k) => isNum(k)).sort((a, b) => a - b);
  const txt = (ks) => ks.map((k) => k + ' 级 ' + ls[String(k)]).join(' · ');
  const before = isNum(roll) ? lv.filter((k) => k < roll) : lv.slice(0, Math.ceil(lv.length / 2));
  const after = isNum(roll) ? lv.filter((k) => k > roll) : lv.slice(Math.ceil(lv.length / 2));
  const gold = isNum(roll) ? (tp.level_rolling_gold || {})[String(roll)] : null;
  const stars = (card.units || []).filter((u) => u.carry && (u.star || 0) >= 2).map((u) => u.name + ' ' + u.star + '★');
  const early = before.length ? txt(before) : (tp.type || tp.label ? levelName(tp.type || tp.label) : '');
  const mid = isNum(roll) ? '在 ' + roll + ' 级 D' + (tp.roll_stage ? '（' + tp.roll_stage + '）' : '') + (isNum(gold) && gold > 0 ? ' 约 ' + gold + ' 金' : '') : '';
  const late = [after.length ? txt(after) : '', stars.length ? '主C ' + stars.join('、') : ''].filter(Boolean).join(' · ');
  return { early: early ? para(early, 'cc-line') : null, mid: mid ? para(mid, 'cc-line') : null, late: late ? para(late, 'cc-line') : null };
}

// ------------------------------------------------------------ the head

function lockChip(t) {
  if (!t) return null;
  if (t.pinned && t.lock === 'game') return chip('本局锁定', 'gold', '不会自动换，直到你解锁；下一局自动解除，赛前置顶不变');
  if (t.pinned) return chip('赛前置顶', 'acc', '每局按它算，直到取消置顶');
  // nothing of my board sunk in it yet (target.commit): the closest comp, not a direction taken
  if (t.commit && t.commit.held === false) {
    return chip('暂定', 'orange', '方向未定：场上不到 3 个这套的棋子、没有 2★ 招牌、主C 没带 2 件成装；暂按这套，别的阵容连续两回合更合就会换');
  }
  return chip('建议', 'blue', '没锁定：按你的棋盘和装备建议，别的阵容连续两回合更合才会换');
}

function tierOf(card) {
  const s = card.stats || {};
  if (isNum(s.tier) && CARD_TIER[s.tier]) return CARD_TIER[s.tier];
  return /^[SABCDX]$/.test(String(s.rating || '')) ? s.rating : null;
}

// the copy icon (two sheets, drawn in CSS) and its status; the import warning is in its tooltip and after a copy
function copyButton(card) {
  const pl = card.planner || {};
  if (!pl.code) return [];
  const note = plannerNote(card);
  const status = el('span', 'copy-status');
  const b = el('button', 'cc-copy');
  b.type = 'button';
  b.title = '复制阵容规划代码（在客户端阵容规划里粘贴导入）' + (note ? '\n' + note : '');
  b.setAttribute('aria-label', '复制阵容规划代码');
  b.appendChild(el('i', 'cc-copy-ico'));
  b.addEventListener('click', () => Promise.resolve(copyText(pl.code, status)).then(() => {
    if (note && status.textContent.startsWith('已复制')) status.textContent += '；' + note;
  }));
  return [b, status];
}

// a 合奏 comp's card (source "collab", cloudpeak/collab.py): the group's op.gg numbers and their date, why 3 or 5 合奏, and
// which units are the group's, op.gg's Often added and the fill
function collabLines(card) {
  const c = card.collab;
  if (!c) return null;
  const bits = [c.label];
  if (isNum(c.avg)) bits.push('均名 ' + c.avg.toFixed(2));
  if (isNum(c.top4)) bits.push('前四 ' + Math.round(c.top4 * 100) + '%');
  if (isNum(c.boards)) bits.push(c.boards + ' 局');
  const date = c.date ? String(c.date).slice(0, 10) : '';
  bits.push(c.source === 'op.gg' ? 'op.gg ' + date + (c.patch ? '（' + c.patch + '）' : '') : '程序自带的名单，没有 op.gg 统计');
  const box = el('div', 'cc-sub collab-sub');
  const head = para('合奏数据：' + bits.join(' · '), 'sub-line collab-head');
  if (c.thin) head.appendChild(chip('样本少', 'orange', '少于 ' + c.thin_boards + ' 局：均名误差大'));
  box.appendChild(head);
  if (c.why) box.appendChild(para(c.why, 'sub-line soft'));
  if (c.jazz) jazzLines(c.jazz).forEach((x) => box.appendChild(x));
  const names = (rows) => (rows || []).filter((u) => u.on !== false).map((u) => u.name).join('、');
  const parts = ['合奏：' + names(c.group)];
  if ((c.often || []).some((u) => u.on)) parts.push('op.gg 常带：' + names(c.often));
  const jazz = (card.units || []).filter((u) => u.why === 'jazz');
  if (jazz.length) parts.push('爵士乐：' + names(jazz));
  if ((c.fill || []).length) parts.push((c.jazz ? '按羁绊补：' : '按羁绊和弈子统计补：') + names(c.fill));
  box.appendChild(para(parts.join(' · '), 'sub-line soft'));
  return box;
}

// a 合奏 group's 爵士乐 board (collab.jazz_plan; Ray 2026-12-07: 有转职的时候应该搭配爵士乐尽可能开更多的羁绊): how many traits
// it opens and 爵士乐's bonus, first or not by the statistics, the emblems' holders and 娑娜's band, why
function jazzLines(j) {
  const bits = ['开 ' + j.active + ' 个羁绊', '爵士乐 ' + j.count + ' 个' + (j.tier ? '（' + j.tier + ' 档）' : '')];
  if (isNum(j.hp)) bits.push('生命值 +' + j.hp + '%', '伤害增幅 +' + j.amp + '%');
  const head = para('爵士乐多羁绊：' + bits.join(' · '), 'sub-line collab-head');
  head.appendChild(j.first == null ? chip('统计不足', '', j.rank) :
    j.first ? chip('首推', 'green', j.rank) : chip('不是首推', 'orange', j.rank));
  const where = (j.emblems || []).map((e) => e.name + '纹章给' + e.unit_name);
  if (j.band) where.push('娑娜客串' + j.band.name);
  const out = [head, para(j.why, 'sub-line soft')];
  if (where.length) out.push(para(where.join(' · '), 'sub-line soft'));
  out.push(para(j.rank, 'sub-line soft'));
  out.push(para('开的羁绊：' + (j.traits || []).map((x) => x.name + ' ' + x.count).join('、'), 'sub-line soft'));
  return out;
}

function cardHead(card, ctx) {
  const head = el('div', 'cc-head');
  const chips = el('div', 'cc-chips');
  if (ctx.target && !ctx.alt) chips.appendChild(lockChip(ctx.target));
  const tp = card.tempo || {};
  if (tp.type || tp.label) chips.appendChild(chip(levelName(tp.type || tp.label), 'blue'));
  const s = card.stats || {};
  if (ctx.stats && isNum(s.avg_place)) {
    chips.appendChild(el('span', 'soft cc-stat', '均名 ' + s.avg_place.toFixed(2) + (isNum(s.top4) ? ' · 前四 ' + Math.round(s.top4 * 100) + '%' : '')));
  }
  const title = add(el('div', 'cc-title'), line(spaced(card.name || card.key), 'cc-name'));
  const tier = tierOf(card);
  if (tier) {
    const tg = el('span', 'cc-tier t-' + tier, tier);
    tg.title = '评级 ' + tier;
    title.appendChild(tg);
  }
  const acts = add(el('span', 'acts'), copyButton(card), ctx.headActs || null);
  const a = ctx.actions;
  if (a) {
    const t = ctx.target;
    if (ctx.alt) {
      acts.appendChild(btn(ctx.backLabel || '回到目标', 'ghost', a.back, ctx.backLabel ? '回到推荐的三套阵容' : '显示当前目标阵容的卡'));
      // the key the plan takes (a comp picked in the comps table may name its card by another key than its lock)
      const lockKey = ctx.alt.lock || ctx.alt.key;
      // a 合奏 comp (collab:<n>) is no comp of the sources the target follows: it has no lock or pin
      if (ctx.alt.key && !/^collab:/.test(ctx.alt.key)) acts.appendChild(btn(ctx.inGame ? '锁定这套' : '置顶', 'solid', () => (ctx.inGame ? a.lock(lockKey) : a.pin(lockKey)),
        ctx.inGame ? '本局固定为目标，直到你解锁或下一局开始；赛前置顶不变' : '加入赛前置顶'));
    } else if (t && t.pinned && t.lock === 'game') {
      acts.appendChild(btn('解锁', '', () => a.unpin(t), '解锁后按第一套置顶，没有就按分数建议'));
    } else if (t && t.pinned) {
      acts.appendChild(btn('取消置顶', '', () => a.unpin(t), '从赛前置顶里移除这套'));
    } else if (t && ctx.inGame) {
      acts.appendChild(btn('锁定这套', 'solid', () => a.lock(t.key), '本局固定为目标，直到你解锁或下一局开始；赛前置顶不变'));
    } else if (t) {  // out of a game a lock has no game to hold: pin it for the next ones
      acts.appendChild(btn('置顶', 'solid', () => a.pin(t.key), '加入赛前置顶：下一局按它算'));
    }
  }
  add(head, chips, title, acts);
  return head;
}

// the one line about the target (view.status, the server's sentence as it is); the comp it names is the first row of
// the alternatives, with its own controls there; under it, in a smaller line, what of mine the target uses
// (view.status.uses: the augment / emblem the suggestion turned on). What to do with my items is the game page's left
// column (app.js gearPanel), not the card's.
function cardSub(ctx) {
  const box = el('div', 'cc-sub');
  const t = ctx.target || {};
  const s = ctx.view.status;
  if (s && s.text) {
    const tone = s.standing === 'behind' || (s.standing === 'locked') ? ' warn-t' : '';
    box.appendChild(add(el('div', 'sub-line status s-' + (s.state || '') + tone), el('span', 'para', s.text)));
  }
  if (s && s.uses && s.uses.text) box.appendChild(para(s.uses.text, 'sub-line uses-line'));
  if (ctx.view.core_need) box.appendChild(para(ctx.view.core_need, 'sub-line warn-t core-need'));  // 缺核心装：X（需要 A和B）
  if (t.note) box.appendChild(para(t.note, 'sub-line warn-t'));
  (ctx.view.carry_warn || []).forEach((r) => box.appendChild(para(r, 'sub-line warn-t')));
  return box.firstChild ? box : null;
}

// a comp viewed during a game (看卡: an alternative, an augment's 搭配, a portrait of the 阵容表): what it is to this game, in
// one line under its head (state.fit, catalog.py fit_view): 这局：场上 a/b · 可能在手 n · 装备合 a/b · 用得上「X」 · 要「X」
function fitLine(ctx) {
  const fit = (ctx.state || {}).fit || {};
  const f = fit[ctx.alt.key] || (ctx.alt.lock ? fit[ctx.alt.lock] : null);
  if (!f) return null;
  const num = (v) => (Number.isInteger(v) ? String(v) : String(Math.round(v * 10) / 10));
  const bits = [];
  if (isNum(f.of) && f.of > 0) bits.push('场上 ' + (f.on || 0) + '/' + f.of);
  if (f.maybe) bits.push('可能在手 ' + f.maybe);
  if (Array.isArray(f.items) && isNum(f.items[0]) && isNum(f.items[1]) && f.items[1] > 0) bits.push('装备合 ' + num(f.items[0]) + '/' + num(f.items[1]));
  // what of mine its score counts (海克斯「X」, 纹章 X / 可合 X), the augment it is clustered on (an id: its name once read)
  (f.uses || []).forEach((u) => bits.push(/^可合 /.test(u) ? u : '用得上' + String(u).replace(/^海克斯/, '').replace(/^纹章 /, ' ')));
  if ((f.needs || []).length && !AUG_INFO.map && typeof window !== 'undefined' && window.addEventListener) loadAugInfo();
  (f.needs || []).forEach((id) => bits.push('要「' + (((AUG_INFO.map || {})[id] || {}).name || id) + '」'));
  return bits.length ? add(el('div', 'cc-sub'), para('这局：' + bits.join(' · '), 'sub-line fit-line')) : null;
}

function transformFoot(ctx, key) {
  const tr = ((ctx.view.transform || {})[key]);
  if (!tr || !(tr.add.length || tr.sell.length)) return null;
  const foot = el('div', 'cc-foot');
  const full = el('div', 'tf-full');
  if (tr.add.length) {
    const ln = add(el('div', 'tf-line'), el('span', 'lab', '补'));
    tr.add.forEach((u) => ln.appendChild(faceName(u.id, u.name + (u.star > 1 ? ' ' + u.star + '★' : ''), { size: 24 })));
    full.appendChild(ln);
  }
  if (tr.sell.length) {
    const ln = add(el('div', 'tf-line'), el('span', 'lab', '卖'));
    tr.sell.forEach((u) => ln.appendChild(faceName(u.id, u.name, { size: 24 })));
    full.appendChild(ln);
  }
  foot.appendChild(full);
  const c = tr.counts;
  const short = add(el('div', 'tf-short'), el('span', 'lab', '转型'), el('span', '', '补 ' + c.add + ' · 卖 ' + c.sell));
  short.title = [tr.add.length ? '补：' + tr.add.map((u) => u.name + (u.star > 1 ? ' ' + u.star + '★' : '')).join('、') : '',
    tr.sell.length ? '卖：' + tr.sell.map((u) => u.name).join('、') : ''].filter(Boolean).join('\n');
  foot.appendChild(short);
  return foot;
}

// ------------------------------------------------------------ the card

// the strip's card: the board on the left, the name and the strip's own rows (ctx.rows) on the right
function stripCard(ctx, card, wrap) {
  const body = el('div', 'cc-body');
  body.appendChild(boardBlock(card, ctx, { noLabels: true, noItems: true, noTags: true, names: false, faceSize: 24, live: !!ctx.live, emblems: emblemMap(card) }));
  const right = el('div', 'cc-right');
  const nm = el('span', 'ell', spaced(card.name || card.key));
  nm.title = spaced(card.name || card.key);  // cut to one line in the strip's window: the whole name in its tooltip
  right.appendChild(add(el('div', 's-name'), nm));  // read-only: no lock chip
  (ctx.rows || []).forEach((r) => right.appendChild(r));
  body.appendChild(right);
  wrap.appendChild(body);
  wrap.fold = [];
  wrap.boxes = [wrap, body, right];
  return wrap;
}

// the comp card; returns the node with .fold (the one-screen fold's steps, lowest priority first) and .boxes
// (what the fold watches)
function renderCard(ctx, card) {
  const size = ctx.size || 'l';
  const wrap = el('article', 'ccard size-' + size + (ctx.alt ? ' view-alt' : '') + (ctx.live ? ' live' : ''));
  if (!card) return wrap;
  if (size === 's') return stripCard(ctx, card, wrap);
  const secs = {};
  const sec = (name, label, kids, parent) => {
    const list = (kids || []).filter(Boolean);
    if (!list.length) return null;
    const s = section('card-' + name, label, null, 'cc-sec');
    add(s.body, list);
    parent.appendChild(s);
    secs[name] = s;
    return s;
  };
  // in a game the card's situational boxes come and go with the game (view.situation, cloudpeak/situation.py): the
  // augment row while an augment pick is still ahead (and on the offer page), the 选秀 box in the round before a shared
  // carousel and in it; without that field (out of a game, an older server) they show as before
  const sit = ctx.live ? ctx.view.situation : null;
  const phase = ctx.view.phase;
  const augRow = !sit || phase === 'offer' || ctx.size === 'm' || !!sit.aug_row;
  const carouselBox = !sit || phase === 'carousel' || !!sit.carousel_soon;
  // Title and status first so the player instantly knows which comp the card shows; board & builds right underneath,
  // then the recommended augments strip and the tempo / carousel / emblem boxes.
  wrap.appendChild(cardHead(card, ctx));
  if (card.source === 'datatft') {
    const info = el('div', 'db-source-note');
    const stats = card.stats || {};
    const metrics = [isNum(stats.avg_place) && '均名 ' + stats.avg_place.toFixed(2),
      isNum(stats.top4) && '前四 ' + (100 * stats.top4).toFixed(1) + '%',
      isNum(stats.win) && '登顶 ' + (100 * stats.win).toFixed(1) + '%',
      isNum(stats.pick_raw) && '出场率原值 ' + stats.pick_raw + '（单位未标）'].filter(Boolean);
    const when = (card.detail_updated || card.updated || '').replace('T',' ').slice(0,16);
    add(info, el('b', '', '云顶大数据 · ' + card.patch + (card.detail_updated ? ' · 明细更新 ' : ' · 榜单更新 ') + when),
      el('span', '', metrics.join('　') || '暂未取得明细指标'));
    if (card.board?.mine) add(info, el('span','','正在显示你保存的站位'));
    else if (card.board?.source === 'datatft') add(info, el('span','', card.guide_equipment ?
      '棋盘按一图流摆放。榜单另有推荐时，配装栏会分行标出。' : '站位来自一图流，装备采用榜单推荐。'));
    for (const line of card.notes || []) add(info, el('span', '', line));
    wrap.appendChild(info);
  } else if (card.snapshot_stats) {
    const s = card.snapshot_stats;
    const snapshot = el('div', 'db-source-note');
    add(snapshot, el('b', '', card.snapshot), el('span', '', '原图均名 ' + s.avg_place.toFixed(2) +
      '　前四 ' + (100 * s.top4).toFixed(1) + '%　登顶 ' + (100 * s.win).toFixed(1) + '%　出场率原值 ' + s.pick_raw + '（单位未标）'));
    for (const line of card.tips || []) add(snapshot, el('span', '', line));
    wrap.appendChild(snapshot);
  } else if (card.id === 'sona_max_cap') {
    add(wrap, el('div', 'db-source-note', 'TFT Academy · 情境阵容。前期用合奏过渡，9 级稳住后上 10 找娑娜。洛的两个复制体仅占棋盘格，规划代码只计本体。'));
  }
  const needs = needsHeroLine(card);
  if (needs) wrap.appendChild(needs);
  const co = collabLines(card);
  if (co) wrap.appendChild(co);
  if (ctx.live && !ctx.alt) {
    const sub = cardSub(ctx);
    if (sub) wrap.appendChild(sub);
  }
  if (ctx.live && ctx.alt) {  // another comp's card during a game: what it is to this game
    const fl = fitLine(ctx);
    if (fl) wrap.appendChild(fl);
  }
  const body = el('div', 'cc-body');
  let traits = traitsCol(card);
  add(body, traits, boardCol(card, ctx), buildsCol(card, ctx));
  wrap.appendChild(body);
  const augs = augsRow(card, ctx, !augRow);
  if (augs) { wrap.appendChild(augs); secs.augs = augs; }
  const capTraits = () => {
    const t2 = traitsCol(card, TRAITS_CAP);
    if (traits.parentNode) { traits.parentNode.replaceChild(t2, traits); traits = t2; }
  };
  const boxes = el('div', 'cc-boxes');
  const boxA = el('div', 'cc-box');
  const boxB = el('div', 'cc-box');
  const boxC = el('div', 'cc-box cc-need-box');  // 转职 and 要解锁: next to 节奏 / 前期
  if (ctx.live) {
    // the game page's card: 节奏 and, around a carousel, 选秀; what to do with my items, emblems and pending unlocks is
    // the left column's (app.js) so the target card doesn't duplicate 要解锁 beside it (still shown on 看卡 and on the
    // offer page, which has no left column).
    sec('tempo', '节奏', tempoBlock(card, ctx), boxA);
    if (carouselBox) sec('carousel', '选秀', [carouselBlock(card, ctx)], size === 'm' ? boxA : boxB);
    if (!ctx.alt && size === 'm') sec('craft', '纹章', craftRows(ctx), boxB);
    sec('emblem', '转职', emblemRows(card, ctx), boxC);
    if (ctx.alt || size === 'm') sec('unlock', '要解锁', unlockRows(card.unlocks), boxC);
    if (levelUpNow(card, ctx)) sec('levelup', '升级补人', levelRows(card), boxB);
    if (size !== 'm') sec('variants', '其他配法', variantRows(card, ctx), boxC);
  } else {  // out of a game: 核心 / 选秀 | 前期 / 中期 / 后期, as the reference's two boxes
    sec('core', '核心', [coreLine(card)], boxA);
    sec('carousel', '选秀', [carouselBlock(card, ctx)], boxA);
    const ph = phaseLines(card);
    sec('early', '前期', [ph.early], boxB);
    sec('mid', '中期', [ph.mid], boxB);
    sec('late', '后期', [ph.late], boxB);
    sec('levelup', '升级补人', levelRows(card), boxB);
    sec('emblem', '转职', emblemRows(card, ctx), boxC);
    sec('unlock', '要解锁', unlockRows(card.unlocks), boxC);
    if (size !== 'm') sec('variants', '其他配法', variantRows(card, ctx), boxC);
  }
  [boxA, boxB, boxC].forEach((b) => { if (b.firstChild) boxes.appendChild(b); });
  if (boxes.firstChild) wrap.appendChild(boxes);
  if (ctx.live && size !== 'm') {
    const f = transformFoot(ctx, ctx.alt ? ctx.alt.key : ctx.key);
    if (f) wrap.appendChild(f);
  }
  if (!ctx.live && size === 'xl') wrap.classList.add('aug-bare');  // out of a game the reference's bare icons, names in the tooltip
  const steps = [];
  if (size === 'm') {
    // the offer page's card; in a short window the 纹章 box and the augment row fold last, then the board's hexes shrink,
    // then the units off the board (另带) fold to one line
    steps.push(capTraits, () => foldSection(secs.carousel), () => foldSection(secs.unlock), () => foldSection(secs.levelup), () => wrap.classList.add('no-special'),
      () => foldSection(secs.emblem), () => wrap.classList.add('no-alts'), () => wrap.classList.add('no-fills'), () => wrap.classList.add('no-offrole'),
      () => wrap.classList.add('no-tanknote'), () => wrap.classList.add('no-dropped'), () => foldSection(secs.tempo),
      () => wrap.classList.add('aug-bare'), () => foldSection(secs.craft), () => foldSection(secs.augs), () => wrap.classList.add('no-extra'),
      () => wrap.classList.add('small-board'), () => foldUnplaced(wrap));
  } else {
    // the game page's card: the augments' names, the traits past 8, 要解锁 (the left column says it for the units still
    // to get), the 选秀 box, 转型 to its counts, the augment row, the main carry's 光装, 转职, the carries' other items
    // (rows 2 and 3 of a build), and 节奏 last
    steps.push(() => wrap.classList.add('aug-bare'), capTraits, () => foldSection(secs.variants), () => foldSection(secs.unlock), () => foldSection(secs.levelup), () => foldSection(secs.carousel),
      () => wrap.classList.add('tf-folded'), () => foldSection(secs.augs), () => wrap.classList.add('no-special'), () => foldSection(secs.emblem),
      () => wrap.classList.add('no-alts'), () => wrap.classList.add('no-fills'), () => wrap.classList.add('no-offrole'), () => wrap.classList.add('no-tanknote'), () => wrap.classList.add('no-dropped'),
      () => foldSection(secs.tempo), () => wrap.classList.add('no-extra'));
  }
  wrap.fold = steps;
  wrap.boxes = [wrap];
  return wrap;
}
