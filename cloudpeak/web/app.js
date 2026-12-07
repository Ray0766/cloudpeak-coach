'use strict';

// The full view, one layout per game phase:
// - in a game (planning / combat / carousel / armory), three columns 现在做什么 | 这局的计划 | 局势和备选: what to do now
//   (the call; the carousel's / armory's pick; the shop; how far to roll; what to do with my items; my emblems, the
//   spatula and the frying pan; who to field; the trait ladder - each only when it has something to say) | the
//   target's comp card | the alternatives and the opponents;
// - augment offer: the three cards on top (each says which comp leads if it is taken), the call / the lobby / the
//   alternatives below, the card on the right;
// - no game (and once you are out): the home page 开局准备, drawn by home.js (renderHome); it scrolls at every size.
// Every layout has the nav on its top bar (nav.js): 阵容表 opens the table of every comp over a game page (comptable.js),
// the other pages open in place of the game view (the home page's lists here, the content pages in pages.js) until 回到对局
// or until the game moves on (a new round, a carousel, the armory, the augment offer: gameMoved).
// In a game, in a window 1800 - 2199 wide and at least 900 high (a 1080p screen, a 4K one at 175 %) or at least
// 2200 x 1250 (the second screen; ONE_SCREEN in core.js) it is one screen with nothing to scroll, in three columns
// (in proportion to the window under 2200px): what does not fit folds (lowest
// priority first) to its title row, see fit() in core.js; a folded block opens with a click (another one folds).
// Smaller, the page scrolls, nothing folds and the columns reflow by width (panel.css): 3 columns, 2 (the now
// column with the alternatives beside the card, the opponents under the card), then one column in priority order.

const OFFER_RECENT_MS = 90000;  // a closed offer's "这次选了？" stays this long
const CARD_BACK_MS = 60000;     // an alternative's card goes back to the target's after this long untouched
const TIER_ORDER = { S: 0, A: 1, B: 2, C: 3, D: 4, '?': 5 };
const DIFFICULTY = { 1: '简单', 2: '中等', 3: '困难' };
const CLASS_TONE = { tempo: 'orange', greed: 'green', mixed: 'blue', econ: 'gold' };
const DEMO_PHASE = { idle: '空闲', offer_open: '三选一', offer_reroll: '刷新后', offer_closed: '刚选完' };
const PHASE_NAME = { carousel: '选秀', offer: '海克斯三选一', armory: '军械库', planning: '备战', combat: '战斗', none: '局外', out: '已出局' };

let sheets = null;
let sheetsKey = '';
let cardView = null;           // another comp's card in the card's place: {key, name, lock, card|loading|error, since, phase}
const altCards = {};           // key -> card (/api/compcard) for the alternatives' unit rows
const pickStatus = {};
let mode = '';                 // the skeleton on show: game | offer | nogame
let shownMode = '';            // the same, not reset by a window resize: a new skeleton starts at the page's top
const memo = {};
let lastPhase = null;

// ------------------------------------------------------------ actions

const actions = {
  back() { cardView = null; redraw(); },
  lock(key) { cardView = null; setTarget(key); },
  pin(key) { if (!T.plan.includes(key)) togglePin(key); },
  unpin(t) { unpinTarget(t); },
  show(key, name) { showCard(key, name); },
};

// another comp's card in the card's place (看卡: an alternative, an augment's 搭配, a comp picked in the comps table); ``lock``: the
// key its 锁定这套 posts when it is not ``key`` (search.js: the catalog's lock key)
async function showCard(key, name, lock) {
  const st = T.state || {};
  // during the pick of three (view.choice) the suggestion is one of the three: its card opens like the others'
  const own = !(T.view && T.view.choice) && ((st.target && st.target.key === key) || (st.compcard && st.compcard.key === key && !cardView));
  if (!key || own) {
    cardView = null;
    redraw();
    return;
  }
  cardView = { key, name: name || key, lock: lock || key, loading: true, since: Date.now(), phase: phaseOf(st) };
  redraw();
  try {
    const r = await fetch('/api/compcard?key=' + encodeURIComponent(key));
    let data = {};
    try { data = await r.json(); } catch (e) { data = {}; }
    if (!cardView || cardView.key !== key) return;  // another card was asked for meanwhile
    if (routeMissing(r, data)) noteRouteMissing();
    cardView = Object.assign({}, cardView, r.ok ? { card: data, loading: false } : { error: routeMissing(r, data) ? OLD_PROGRAM : (data.error || ('HTTP ' + r.status)), loading: false });
  } catch (e) {
    if (cardView && cardView.key === key) cardView = Object.assign({}, cardView, { error: '请求失败：' + e, loading: false });
  }
  redraw();
}

// a board moved on the home page (home.js putBoard, card.js layoutSaved): the cards fetched here are fetched again when next
// shown, the one in the card's place takes the new board; the target's own card comes with the next state
(T.layoutHooks = T.layoutHooks || []).push((card) => {
  Object.keys(altCards).forEach((k) => { if (altCards[k] && altCards[k].key === card.key) delete altCards[k]; });
  if (cardView && cardView.card && cardView.card.key === card.key) {
    cardView = Object.assign({}, cardView, { card: Object.assign({}, cardView.card, { board: card.board, units: card.units, lineups: card.lineups, level_ups: card.level_ups }) });
  }
  memo.page = null;
});

async function altCard(key) {
  if (!key || key in altCards) return;
  altCards[key] = null;
  try {
    const r = await fetch('/api/compcard?key=' + encodeURIComponent(key));
    if (r.ok) { altCards[key] = await r.json(); redraw(); }
  } catch (e) { /* the alternative keeps its faces */ }
}

// ------------------------------------------------------------ small pieces

function panel(name, title, right, cls) { return section(name, title, right, 'panel' + (cls ? ' ' + cls : '')); }

function ref(text) { return el('span', 'ref', text); }

function verbTag(verb, kind) { return el('span', 'verb tone-' + (VERB_TONE[verb] || kind || 'none'), verb || '—'); }

// ------------------------------------------------------------ the econ call ("现在")

// the picked augments' tasks (view.quests, cloudpeak/quests.py): one line each - the augment, how far it is (or that the
// readings cannot tell), and under it the game's own sentence (what to do, what it pays); a task done or a round's
// condition met now is not listed
function questLines() {
  const qs = T.view.quests || [];
  if (!qs.length) return null;
  const box = el('div', 'quests');
  qs.forEach((q) => {
    const seen = q.status !== 'unknown';
    const row = add(el('div', 'quest'), add(el('div', 'quest-head'), chip('任务', 'orange mini'), el('b', 'quest-name' + tierText(q.tier), q.name),
      el('span', seen ? 'orange-t' : 'muted', q.progress)), para(q.text, 'quest-text soft'));
    row.title = q.name + '：' + q.text + '\n' + q.progress;
    box.appendChild(row);
  });
  return box;
}

function callPanel(st, big) {
  const v = T.view;
  const c = v.call;
  let tone = 'none';
  if (c && c.kind && c.kind !== 'none') {
    const hasRed = (c.lines || []).some((l) => l.tone === 'red');
    const hasHot = (c.lines || []).some((l) => l.tone === 'hot');
    tone = (c.danger || hasRed) ? 'danger' : hasHot ? 'hot' : (VERB_TONE[c.verb] || c.kind || 'none');
  }
  const p = panel('call', big ? '本回合指令' : '现在', ref('实时教练'), 'call-panel tone-' + tone + (big ? '' : ' compact'));
  const quests = questLines();  // under whatever the call says: the tasks are the player's either way
  if (st.advice_enabled === false) {
    add(p.body, el('div', 'muted', '局内建议已关闭（config.yaml 的 advisor.show_live）'), quests);
    return p;
  }
  if (!c || !c.action) {
    add(p.body, el('div', 'muted call-wait', '等待读到金币和等级…'), quests);
    return p;
  }
  if (c.kind === 'none') {
    add(p.body, el('div', 'muted call-wait', c.action), quests);
    return p;
  }
  const main = add(el('div', 'call-main'), verbTag(c.verb, c.kind), el('span', 'call-action tone-' + (VERB_TONE[c.verb] || c.kind), c.action));
  main.title = [c.verb, c.action, c.situation, c.extra].filter(Boolean).join(' · ');
  p.body.appendChild(main);
  const sit = [c.situation, c.extra].filter(Boolean).join(' · ');
  if (sit) p.body.appendChild(para(sit, 'call-sit' + (c.danger ? ' red-t' : '')));
  const lines = el('div', 'call-lines');
  (c.lines || []).forEach((l) => {
    const alertCls = l.tone === 'hot' ? ' call-alert t-hot' : l.tone === 'red' ? ' call-alert t-red' : '';
    lines.appendChild(para(l.text, 'bullet' + (l.tone ? ' ' + l.tone + '-t' : '') + alertCls));
  });
  const f9 = v.fast9;  // fast 9: one line, the server's (the economy allows it; the comps it names are the target and its alternatives)
  if (f9 && f9.line) lines.appendChild(para(f9.line, 'bullet f9-line' + (f9.verdict === 'open' ? ' green-t call-alert t-good' : '')));
  if (lines.firstChild) p.body.appendChild(lines);
  if (quests) p.body.appendChild(quests);
  return p;
}

// ------------------------------------------------------------ left column pieces

function shopPanel() {
  const shop = T.view.shop || [];
  if (!shop.length) return null;
  const hits = shop.filter((s) => s.kind === 'target' || s.kind === 'completes');
  let right;
  if (hits.length) {
    const seen = [];
    hits.forEach((h) => { if (h.name && !seen.includes(h.name)) seen.push(h.name); });
    const hasStar = hits.some((h) => h.kind === 'completes');
    right = chip('买：' + seen.slice(0, 3).join(' · ') + (seen.length > 3 ? '…' : ''), hasStar ? 'gold' : 'blue');
  } else {
    right = ref('本轮无目标牌');
  }
  const p = panel('shop', '商店', right, 'shop-panel ' + (hits.length ? 'has-hits' : 'shop-quiet'));
  const box = el('div', 'shop-grid');
  shop.forEach((s) => {
    const slot = el('div', 'slot ' + (s.kind === 'target' || s.kind === 'completes' ? s.kind : 'other'));
    if (s.id) slot.appendChild(face(s.id, s.name, { size: 48 }));
    slot.appendChild(line((s.name || (s.kind === 'empty' ? '空' : '?')) + (s.ambiguous ? ' ?' : ''), 'nm'));
    slot.appendChild(para(s.tag || '', 'tag'));
    box.appendChild(slot);
  });
  p.body.appendChild(box);
  return p;
}

function stopPanel() {
  const s = T.view.stop;
  if (!s || s.idle) return null;  // not rolling now (the opening, saving): nothing to chase yet
  if (!s.stop && !s.go.length && !s.opt.length && !s.done.length) return null;  // the goals' units: not one copy yet
  const p = panel('stop', 'D 到哪停', s.stop ? chip('可以停', 'green') : chip('继续 D', 'orange'));
  if (s.twin) p.body.appendChild(para('按主C 相同的「' + spaced(s.twin) + '」的星级数据', 'muted'));
  s.go.forEach((r) => p.body.appendChild(para('继续 D：' + r.text, 'go')));
  if (s.stop) p.body.appendChild(para('可以停 D：' + (s.done.length ? s.done.map((r) => r.name + ' ' + r.star + '★').join('、') + ' 已到' : '这套没有多数棋盘都做到的星级目标'), 'ok'));
  s.opt.forEach((r) => p.body.appendChild(para('可选：' + r.text, 'opt')));
  return p;
}

function fieldPanel(st) {
  const f = (st.comps || {}).fielding;
  if (!f || !((f.down || []).length || (f.up || []).length)) return null;
  const p = panel('field', '上场', isNum(f.level) ? f.level + ' 级 ' + (f.slots ?? '?') + ' 个位置' : null, 'field-panel');
  const ln = el('div', 'chips field-row');
  if ((f.up || []).length) {
    ln.appendChild(el('span', 'field-k up green-t', '换上'));
    f.up.forEach((u) => {
      ln.appendChild(faceName(u.id, u.name + (u.star > 1 ? ' ' + u.star + '★' : ''), { size: 28 }));
      if (u.unsure) ln.appendChild(chip('可能已卖掉', 'mini orange', '金币涨的数对得上它的卖价：可能已经卖了，先看看备战席'));  // comps.fielding unsure
    });
  }
  if ((f.down || []).length) { ln.appendChild(el('span', 'field-k down red-t', '换下')); f.down.forEach((u) => ln.appendChild(faceName(u.id, u.name, { size: 28 }))); }
  p.body.appendChild(ln);
  return p;
}

function carouselPanel(st, hot) {
  const c = (st.items || {}).carousel;
  if (!c) return null;
  if (!(c.order || []).length) {
    // nothing to take: the first carousel (1-1) holds no items (a unit gives a fixed reward), or nothing read on it is
    // for the comp - its headline says which (cloudpeak/carousel.py _headline), its note why
    if (!c.headline) return null;
    const p = panel('carousel', '选秀', hot ? chip('选秀中', 'gold') : null, hot ? 'hot' : '');
    const t = p.body.appendChild(para(c.headline, 'carousel-kind'));
    if (c.note) t.title = c.note;
    return p;
  }
  const p = panel('carousel', '选秀先拿', hot ? chip('选秀中', 'gold') : null, hot ? 'hot' : '');
  const kind = carouselKind(c);
  if (kind) p.body.appendChild(para(kind, 'carousel-kind muted'));
  const row = el('div', 'carousel-pick');
  c.order.slice(0, 3).forEach((o, i) => {
    if (i) row.appendChild(el('span', 'arrow', '›'));
    const item = add(el('span', 'cp-item'), ico('items', o.id || o.component, o.name, { size: 36 }), el('b', '', o.name), carouselFor(o));
    if (o.text) item.title = o.name + '：' + o.text;
    row.appendChild(item);
  });
  p.body.appendChild(row);
  return p;
}

// who an order row is for: a completed item's row (it has ``why``) 「（给 U）」, a component's 「（U 的 X）」
function carouselFor(o) {
  if (o.why) return o.unit_name ? el('span', 'muted', '（给 ' + o.unit_name + '）') : null;
  const s = (o.starts || [])[0];
  return s ? el('span', 'muted', '（' + s.unit_name + ' ' + s.name + '）') : null;
}

function armoryPanel(st) {
  const a = (st.items || {}).armory;
  if (!a || !(a.options || []).length) return null;
  const p = panel('armory', '军械库', a.active ? chip('开着', 'gold') : null, a.active ? 'hot' : '');
  a.options.forEach((o) => {
    const top = a.pick && o.id === a.pick;
    const row = add(el('div', 'armory-row' + (top ? ' top' : '')), armoryIco(o.id, o.name, { size: 32 }), el('b', '', o.name || o.id));
    if (top) row.appendChild(chip('首选', 'gold'));
    if (o.best && o.best.name) row.appendChild(el('span', 'soft', '给 ' + o.best.name));
    p.body.appendChild(row);
  });
  return p;
}

function craftPanels() {
  const craft = T.view.craft;
  return ((craft || {}).bases || []).map((b, n) => {
    const p = panel('base-' + n, b.name, b.where ? el('span', 'sec-right', b.where) : null);
    if (b.advice) p.body.appendChild(para(b.advice, b.muted ? 'muted' : 'soft'));
    b.options.forEach((o) => {
      const row = add(el('div', 'craft-opt' + (o.ready ? '' : ' wait') + (o.in_target ? ' in-target' : '')),
        ico('items', o.item, o.name, { size: 26 }), el('b', '', o.name), o.tag ? chip(o.tag, 'mini gold') : null, el('span', 'soft', o.partner));
      if (o.effect) row.appendChild(el('span', 'green-t', o.effect));
      if (o.holder) row.appendChild(el('span', 'muted', '给 ' + o.holder));
      row.title = [o.name, o.partner, o.effect, o.holder ? '给 ' + o.holder : ''].filter(Boolean).join(' · ');
      p.body.appendChild(row);
    });
    if (b.alternative) p.body.appendChild(add(el('div', 'craft-alt'), el('span', 'para', b.alternative.text)));  // one of the alternatives: text only
    return p;
  });
}

// 装备: what to do with my items for the target, as actions (view.actions_gear, cloudpeak/view.py gear_actions): make
// (the component plan's build and use rows - the item and its two components drawn, the main carry's in gold - or,
// without the plan, two components on the bench), keep (a half kept for its other half; 或: it could make the item
// named in the tooltip instead), spare (no use planned, muted), note (what the plan misses, muted, no tag), move (an
// item to its holder), idle (nobody in the plan wears it), far (from 4-1 my items do not count for a target I share too
// few units with); at most GEAR_CAP lines, the rest in "+N 条"
const GEAR_CAP = 4;
const GEAR_KIND = { make: '做', move: '挪', idle: '闲', far: '远', keep: '留', spare: '余' };

function gearRow(l) {
  if (l.kind === 'note') return el('div', 'gear-act k-note para', l.text);
  const kind = GEAR_KIND[l.kind] ? l.kind : 'make';
  const row = el('div', 'gear-act k-' + kind);
  if (l.text) row.title = l.text;
  row.appendChild(el('span', 'gear-k', GEAR_KIND[l.kind] || '做'));
  if (l.kind === 'make' && l.item) {
    const body = el('div', 'gear-body para');
    const icons = el('span', 'gear-ico');
    add(icons, ico('items', l.item, l.name, { size: 22, cls: l.main ? 'core' : '' }), el('span', 'muted', '='),
      (l.parts || []).map((c) => ico('items', c, null, { size: 18 })));
    body.appendChild(icons);
    if (l.name && hasIcon('items', l.item)) {
      add(body, el('b', 'gear-name', l.name));
      if (l.unit_name) {
        add(body, el('span', 'arrow', '→'), l.unit && hasIcon('champions', l.unit) ? face(l.unit, l.unit_name, { size: 20 }) : null,
          el('span', 'gear-who', l.unit_name), l.main ? el('span', 'gear-main', '主C') : null);
      }
      if (l.drag) body.appendChild(el('span', 'gear-hint muted', ' · ' + l.drag));
    } else {
      body.appendChild(el('span', '', l.text.startsWith('做 ') ? l.text.slice(2) : l.text));
    }
    row.appendChild(body);
    return row;
  }
  if (l.kind === 'keep' && l.item && l.needs && l.target_item && hasIcon('items', l.item)) {
    const body = el('div', 'gear-body para');
    const icons = el('span', 'gear-ico');
    add(icons, ico('items', l.item, l.comp_name, { size: 20 }), el('span', 'muted', '+'),
      ico('items', l.needs, l.needs_name, { size: 18, cls: 'gear-need' }), el('span', 'arrow', '→'),
      ico('items', l.target_item, l.target_name, { size: 22, cls: l.main ? 'core' : '' }));
    add(body, icons, el('b', 'gear-name', l.target_name || ''));
    if (l.unit_name) {
      add(body, el('span', 'muted', '给'), l.unit && hasIcon('champions', l.unit) ? face(l.unit, l.unit_name, { size: 20 }) : null,
        el('span', 'gear-who', l.unit_name), l.main ? el('span', 'gear-main', '主C') : null);
    }
    if (l.instead) {
      const or = chip('或', 'mini blue');
      or.title = '也可以现在合「' + l.instead + '」，两个只能选一个';
      body.appendChild(or);
    }
    row.appendChild(body);
    return row;
  }
  if (l.kind === 'move' && l.item && l.name && l.to_name && hasIcon('items', l.item)) {
    const body = el('div', 'gear-body para');
    add(body, ico('items', l.item, l.name, { size: 22 }), el('b', 'gear-name', l.name),
      el('span', 'muted', l.from || ''), el('span', 'arrow', '→'),
      l.to_unit && hasIcon('champions', l.to_unit) ? face(l.to_unit, l.to_name, { size: 20 }) : null,
      el('span', 'gear-who', l.to_name), l.remover ? el('span', 'gear-hint muted', '（拆卸/卖）') : null);
    row.appendChild(body);
    return row;
  }
  if ((l.kind === 'spare' || l.kind === 'idle') && l.item && hasIcon('items', l.item)) {
    const body = el('div', 'gear-body para');
    add(body, ico('items', l.item, l.comp_name || l.name, { size: 20 }), el('span', '', l.short || l.text));
    row.appendChild(body);
    return row;
  }
  // fallback (no icon cached, or synthetic row without structured fields)
  row.appendChild(el('span', 'para', l.kind === 'make' && l.text.startsWith('做 ') ? l.text.slice(2) : (l.short || l.text)));
  if (l.kind === 'keep' && l.instead) {
    const or = chip('或', 'mini blue');
    or.title = '也可以现在合「' + l.instead + '」，两个只能选一个';
    row.appendChild(or);
  }
  return row;
}

// utility items (one per group, items.UTILITY_GROUPS): a make line's group; a leftover's reasons in a word (its line says
// them whole) - on every kind of line gearRow draws
function gearTags(l) {
  const out = [];
  // missing wound is made first, before the main carry's items (items.component_plan priority "wound", Ray 2026-12-05:
  // 阵容里没有自带重伤的弈子，就先做重伤装); the other utility groups' first right after the main carry's
  if (l.kind === 'make' && l.priority === 'wound') out.push(chip('先做', 'mini gold', '阵容里没有自带重伤的弈子：重伤装最先做，在主C 的装备之前'));
  if (l.kind === 'make' && l.utility) out.push(chip(l.utility, 'mini', l.priority === 'wound'
    ? '功能装（' + l.utility + '）：阵容里没有自带重伤的弈子，最先做这件；同一类只做一件'
    : l.first_of_kind
      ? '功能装（' + l.utility + '）：这一类手里还没有，主C 的装备之后先做这件；同一类只做一件'
      : '功能装（' + l.utility + '）：同一类只做一件'));
  if (l.kind === 'spare' && l.same_kind) out.push(chip('同类已有', 'mini', '能合' + l.same_kind.name + '，但同类已有：' + (l.same_kind.have || '一件') +
    (l.same_kind.where ? '（' + l.same_kind.where + '）' : '') + (l.same_kind.planned ? '（计划里要做）' : '') + '；' + (l.same_kind.group || '这一类') + '只要一件'));
  if (l.kind === 'spare' && l.on_filler) out.push(chip('挂件上', 'mini', '在挂件身上：挂件只是凑羁绊、迟早要卖，不给装备'));
  return out;
}

function gearLine(l) {
  const row = gearRow(l);
  return l.kind === 'note' ? row : add(row, gearTags(l));
}

function gearPanel() {
  const g = T.view.actions_gear;
  const lines = ((g || {}).lines || []).filter((l) => l && l.text);
  if (!lines.length) return null;
  const p = panel('gear', '装备', ref('按目标阵容'));
  const draw = (cap) => {
    clear(p.body);
    lines.slice(0, cap).forEach((l) => p.body.appendChild(gearLine(l)));
    if (lines.length > cap) {
      const more = el('div', 'gear-more more muted', '+' + (lines.length - cap) + ' 条');
      more.title = lines.slice(cap).map((l) => l.text).join('\n');
      p.body.appendChild(more);
    }
  };
  draw(GEAR_CAP);
  p.capSteps = lines.length > 2 ? [() => draw(2)] : [];  // the one-screen fold: two lines before the block folds
  return p;
}

// 要解锁 (view.unlocks, cloudpeak/view.py unlocks_view): the target's units the shop shows only once they are unlocked
// and that I have not had yet this game - the game's condition and the expert's own sentences (card.js unlockRows)
function unlockPanel() {
  const list = T.view.unlocks;
  if (!Array.isArray(list) || !list.length) return null;
  const p = panel('unlocks', '要解锁', ref('目标阵容里先解锁、商店才会出的弈子'));
  add(p.body, unlockRows(list));
  return p;
}

// ------------------------------------------------------------ 合奏 (cloudpeak/collab.py; Ray 2026-12-07)

// the 合奏 groups and the picker's units (GET /api/collab), fetched again when the block's list changes (its source / date)
let collabList = null;           // {stamp, data} | {stamp, loading}
let collabAll = false;           // every group in the list, not only the first COLLAB_ROWS candidates
const COLLAB_ROWS = 6;           // candidate groups listed before 展开全部 (decorative)

function loadCollab(cb) {
  const stamp = (cb.source || '') + '|' + (cb.updated || '') + '|' + (cb.count || 0);
  if (collabList && collabList.stamp === stamp) return collabList.data || null;
  collabList = { stamp, loading: true };
  fetch('/api/collab').then((r) => (r.ok ? r.json() : null)).then((data) => {
    if (collabList && collabList.stamp === stamp) { collabList = { stamp, data }; redraw(); }
  }).catch(() => { if (collabList && collabList.stamp === stamp) collabList = { stamp, data: null }; });
  return null;
}

// a pick (POST /api/collab): the block on the page takes it at once, the state's next publish confirms it
function postCollab(body) {
  const cb = (T.state || {}).collab;
  if (cb && Array.isArray(body.units)) cb.seen = body.units.slice();
  redraw();
  fetch('/api/collab', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    .then((r) => r.json().catch(() => ({}))).then((data) => {
      if (data && data.collab && T.state && T.state.collab) { Object.assign(T.state.collab, data.collab); redraw(); }
    }).catch(() => {});
}

function collabNums(v, label) {
  if (!v || !isNum(v.avg)) return label + ' 没有统计';
  return label + ' 均名 ' + v.avg.toFixed(2) + (isNum(v.top4) ? ' · 前四 ' + Math.round(v.top4 * 100) + '%' : '') + (isNum(v.boards) ? ' · ' + v.boards + ' 局' : '');
}

function collabFaces(g, size) {
  const row = el('span', 'collab-faces');
  (g.units || []).forEach((u) => row.appendChild(face(u.id, u.name, { size: size || 24, cost: u.cost })));
  (g.holders || []).forEach((u) => row.appendChild(face(u.id, u.name, { size: size || 24, cost: u.cost, cls: 'collab-holder', title: u.name + '（每组都算）' })));
  return row;
}

// one group in the picker's list: its number, its units, its 3 合奏 numbers; a click chooses it
function collabRow(g) {
  const r = el('button', 'collab-row');
  r.type = 'button';
  const t1 = (g.views || {}).tier1;
  add(r, el('span', 'collab-no', '#' + g.no), collabFaces(g, 20), el('span', 'collab-avg soft', t1 && isNum(t1.avg) ? t1.avg.toFixed(2) : '—'));
  r.title = '#' + g.no + ' ' + g.name + '\n' + collabNums(t1, '3 合奏') + '\n' + collabNums((g.views || {}).tier2, '5 合奏') + '\n点一下定为这局的合奏组';
  r.addEventListener('click', () => postCollab({ group: g.no }));
  return r;
}

// 合奏: this game's group. Not chosen: the 合奏 units to click as they show up in the shop (the groups narrow; one left is
// chosen), the groups left (a click chooses one), or every group. Chosen: its units, op.gg's numbers, its comp's card (看卡)
function collabPanel(st) {
  const cb = st.collab;
  if (!cb || !cb.available) return null;
  const g = cb.group;
  if (g) {
    const pick = g.pick || {};
    const v = (g.views || {})[pick.view] || (g.views || {}).tier1;
    const p = panel('collab', '合奏', ref('#' + g.no + ' · ' + (pick.label || '3 合奏') + (v && isNum(v.avg) ? ' · 均名 ' + v.avg.toFixed(2) : '')));
    add(p.body, add(el('div', 'collab-chosen'), collabFaces(g, 28)));
    const nums = para(collabNums(v, pick.label || '3 合奏'), 'collab-nums');
    if (pick.thin) nums.appendChild(chip('样本少', 'orange', '这组的局数少，均名误差大'));
    p.body.appendChild(nums);
    if (cb.auto) p.body.appendChild(para('按你点的弈子只剩这一组，已自动定下', 'soft collab-note'));
    const jz = cb.jazz;  // with 转职 emblems in hand: the 爵士乐 board (Ray 2026-12-07)
    if (jz) {
      p.body.appendChild(para('手上的纹章：' + (jz.emblems || []).map((s) => s.map((x) => x.name).join(' / ') + '纹章' + (s.length > 1 ? '（能合，选一个）' : '')).join('、'),
        'soft collab-note'));
    }
    const acts = add(el('div', 'collab-acts'),
      btn('看合奏阵容卡', 'solid', () => actions.show(cb.key, '合奏 #' + g.no), '娑娜和这组合奏弈子，按 op.gg 的数字补到 9 人口'));
    if (jz) acts.appendChild(btn('看爵士乐多羁绊卡', 'solid', () => actions.show(jz.key, '合奏 #' + g.no + ' · 爵士乐'),
      '带上爵士乐和手上的纹章，9 人口尽量多开羁绊；卡上写首推还是不是'));
    acts.appendChild(btn('换一组', '', () => { collabAll = false; postCollab({ clear: true }); }, '清掉这局选的合奏组，重新点'));
    p.body.appendChild(acts);
    return p;
  }
  const data = loadCollab(cb);
  const seen = new Set(cb.seen || []);
  const left = cb.candidates || [];
  const p = panel('collab', '合奏', ref(seen.size ? '剩 ' + left.length + ' 组' : '点这局商店里带合奏标记的弈子'));
  if (!data) {
    p.body.appendChild(para(collabList && collabList.loading ? '读取合奏名单…' : '没读到合奏名单', 'soft'));
    return p;
  }
  const units = el('div', 'collab-pick');
  (data.units || []).forEach((u) => {
    const b = el('button', 'collab-unit' + (seen.has(u.id) ? ' on' : ''));
    b.type = 'button';
    b.title = u.name + (seen.has(u.id) ? '（已点，再点取消）' : '：这局看到它带合奏就点');
    b.appendChild(face(u.id, u.name, { size: 24, cost: u.cost }));
    b.addEventListener('click', () => {
      const next = new Set(seen);
      if (next.has(u.id)) next.delete(u.id); else next.add(u.id);
      postCollab({ units: Array.from(next) });
    });
    units.appendChild(b);
  });
  p.body.appendChild(units);
  const groups = (data.groups || []).filter((x) => left.includes(x.no));
  const shown = collabAll ? groups : groups.slice(0, COLLAB_ROWS);
  const list = el('div', 'collab-list');
  shown.forEach((x) => list.appendChild(collabRow(x)));
  if (!groups.length) list.appendChild(para('没有一组同时有这些弈子：点错了的再点一下取消', 'warn-t'));
  p.body.appendChild(list);
  const foot = el('div', 'collab-acts');
  if (groups.length > shown.length) foot.appendChild(btn('展开全部 ' + groups.length + ' 组', 'ghost', () => { collabAll = true; redraw(); }));
  else if (collabAll && groups.length > COLLAB_ROWS) foot.appendChild(btn('收起', 'ghost', () => { collabAll = false; redraw(); }));
  if (seen.size) foot.appendChild(btn('清空', 'ghost', () => postCollab({ clear: true })));
  const src = data.source === 'op.gg' ? 'op.gg ' + String(data.updated || '').slice(0, 10) + (data.patch ? '（' + data.patch + '）' : '') : '程序自带的名单（没有 op.gg 的统计）';
  foot.appendChild(el('span', 'soft collab-src', src));
  p.body.appendChild(foot);
  return p;
}

// 纹章: my emblems (view.craft.emblems; card.js craftRows): where each is, what it opens in the target, or the
// alternative that plays it (text)
function emblemPanel() {
  const rows = craftRows({ view: T.view });
  if (!rows.length) return null;
  const p = panel('emblems', '纹章');
  add(p.body, rows);
  return p;
}

// 羁绊天梯 (view.situation.ladder, cloudpeak/situation.py): once 羁绊天梯 / 联合作战 is picked (or offered: the offer page
// draws it on that card), how many non-unique traits I field and the comps closest to my board that field the most
// (text only: the page's controls name the target and its alternatives)
function ladderLines(ld) {
  const mine = ld.mine_names || [];
  const out = [para('你现在开了 ' + (isNum(ld.mine) ? ld.mine : mine.length) + ' 个非唯一羁绊' + (mine.length ? '：' + mine.join('、') : ''), 'ladder-mine')];
  (ld.comps || []).slice(0, 3).forEach((c) => out.push(para(spaced(c.name) + ' · ' + c.count + ' 个羁绊' + ((c.names || []).length ? '：' + c.names.join('、') : ''),
    'ladder-comp')));
  return out;
}

function ladderPanel() {
  const ld = (T.view.situation || {}).ladder;
  if (!ld) return null;
  const p = panel('ladder', ld.augment || '羁绊天梯', ref(ld.picked ? '离你场面最近、开羁绊最多的几套' : '三选一里有它'));
  add(p.body, ladderLines(ld));
  return p;
}

// ------------------------------------------------------------ alternatives and opponents

// the alternative's units, most expensive first, with their names (a comp the server did not rank comes
// from its card); a unit you do not have is dimmed
function altFaces(st, a) {
  const onBoard = new Set((((st.match || {}).me || {}).board || []).map((u) => u.id));
  const ranked = ((st.comps || {}).ranked || []).find((c) => c.key === a.key);
  let units;
  if (ranked) units = ranked.units;
  else if (altCards[a.key]) units = altCards[a.key].units || [];
  else {  // while its card loads: the faces whose name is known (never an id as a name)
    units = (a.faces || []).filter((id) => T.names[id]).map((id) => ({ id, name: T.names[id] }));
    altCard(a.key);
  }
  const fs = el('div', 'faces alt-faces cap-row');
  units.slice().sort((x, y) => (y.cost || 0) - (x.cost || 0)).forEach((u) => fs.appendChild(face(u.id, u.name || null,
    { size: 36, cost: u.cost, cls: onBoard.size && !onBoard.has(u.id) ? 'dim' : '' })));
  return fs;
}

// the one list of other comps on a game page: as many rows as the server gives (target.alternatives), the first the
// comp the line about the target names (view.status.rival) and the one the strip's 换一套 locks first
function altsPanel(st, title, game) {
  const t = st.target || {};
  const alts = t.alternatives || [];
  if (!alts.length) return null;
  const p = panel('alts', title || '备选');
  const va = T.view.alternatives || {};
  alts.forEach((a) => {
    const info = va[a.key] || {};
    const row = el('div', 'alt' + (cardView && cardView.key === a.key ? ' viewing' : ''));
    const h = add(el('div', 'alt-head'), compTier(a.tier), line(spaced(a.name), 'alt-name'));
    const tags = el('div', 'chips alt-chips');
    if (a.levelling) tags.appendChild(chip(levelName(a.levelling), 'blue mini'));
    if (a.anchor) tags.appendChild(chip('招牌 ' + (a.anchor.name || uname(a.anchor.id)) + ' ' + a.anchor.star + '★', 'green mini'));
    if (a.same_carry) tags.appendChild(chip('同主C', 'blue mini', '主C 和目标一样' + (a.carry_name ? '（' + a.carry_name + '）' : '') + '：换过去装备不用动'));
    if (a.items_better) tags.appendChild(chip('装备更合', 'gold mini', '你的成装这套用得上的比目标多：看它的卡的「装备」一节'));
    (info.emblems || []).forEach((e) => tags.appendChild(chip('用得上 ' + e, 'green mini', '你手里的' + e + '目标不打，这套打')));
    if (info.fast9) tags.appendChild(chip('现在能走九五', 'green mini', '钱和血够走九五，这套是九五阵容'));
    if (info.board_like) tags.appendChild(chip('你的棋盘最像', 'acc mini'));
    if (isNum(a.avg_place)) tags.appendChild(el('span', 'muted avg', '均名 ' + a.avg_place.toFixed(2)));
    const acts = add(el('span', 'acts'), btn('看卡', 'small ghost', () => showCard(a.key, a.name)));
    acts.appendChild(game ? btn('锁定', 'small', () => actions.lock(a.key), '本局锁定它为目标（赛前置顶不变）')
      : btn(T.plan.includes(a.key) ? '已置顶' : '置顶', 'small', () => actions.pin(a.key), '加入赛前置顶'));
    h.appendChild(acts);
    row.appendChild(h);
    if (tags.firstChild) row.appendChild(tags);
    row.appendChild(altFaces(st, a));
    if ((info.tags || []).length) {
      const why = el('div', 'alt-why');
      info.tags.forEach((x) => {
        const m = /^装备合 (\d+)\/(\d+)$/.exec(x.text);
        const tg = el('span', 'why-tag' + (x.tone ? ' ' + x.tone + '-t' : '') + (m ? ' items' : ''), x.text);
        if (m) tg.title = '你的 ' + m[2] + ' 件成装，这套的出装棋子用得上 ' + m[1] + ' 件';
        why.appendChild(tg);
      });
      row.appendChild(why);
    }
    p.body.appendChild(row);
  });
  // the fold drops the last rows (two stay); a "+N 套" line names them
  const cut = [];
  p.cap = () => {
    const rows = p.body.querySelectorAll ? p.body.querySelectorAll('.alt') : [];
    if (rows.length <= 2) return false;
    rows[rows.length - 1].remove();
    cut.unshift(spaced(alts[rows.length - 1].name));
    let more = p.body.querySelector('.alt-more');
    if (!more) { more = el('div', 'alt-more more muted ell'); p.body.appendChild(more); }
    more.textContent = '+' + cut.length + ' 套：' + cut.join('、');
    more.title = cut.join('\n');
    return true;
  };
  return p;
}

function hpBar(hp) {
  const bar = add(el('span', 'hpbar'), el('i', hp < 30 ? 'low' : (hp < 50 ? 'mid' : '')));
  bar.firstChild.style.width = Math.max(2, Math.min(100, hp || 0)) + '%';
  return bar;
}

// the opponents as a table with sized columns: a long name is cut, never over the health bar
function oppPanel(st, compact) {
  const s = st.scout || {};
  const players = (s.players || []).filter((x) => x && x.alive !== false).sort((a, b) => (b.health || 0) - (a.health || 0));
  if (!players.length) return null;
  const p = panel(compact ? 'lobby' : 'scout', compact ? '局势' : '对手', (s.me || {}).text || null);
  // the next fight's opponent (view.nextfoe, cloudpeak/nextfoe.py): who (with their chance while it is not certain) and
  // the odds in three tiers only - no percentage for winning, on purpose (the calibration has 99 fights)
  const nf = T.view.nextfoe;
  const foes = new Map(((nf || {}).candidates || []).filter((c) => c && c.slot != null).map((c) => [c.slot, c]));
  if (nf && nf.text) {
    const one = nf.state === 'certain' && nf.win && nf.win.text;
    const ln = para(nf.text + (one ? ' · ' + nf.win.text : ''), 'nextfoe' + (one ? ' t-' + (nf.win.tier || 'even') : ''));
    ln.title = [nf.win && nf.win.detail, nf.note].filter(Boolean).join('\n');
    p.body.appendChild(ln);
  }
  const it = st.items || {};
  const strength = T.view.strength;
  if (compact && strength && strength.text) p.body.appendChild(para(strength.text, 'strength ' + (strength.state === 'danger' ? 'red-t' : strength.state === 'tight' ? 'orange-t' : 'soft')));
  const lobby = it.lobby;
  if (lobby && !compact) {
    const same = (it.opponents || []).filter((o) => o.alive && (o.same_carry || []).length);
    const intel = el('div', 'para lobby lobby-intel');
    intel.appendChild(el('span', 'intel-tag', '对手 ' + lobby.alive + ' 家'));
    if (isNum(lobby.antiheal) && lobby.antiheal > 0) {
      intel.appendChild(el('span', 'intel-tag' + (lobby.antiheal >= 2 ? ' warn' : ''), lobby.antiheal + ' 家有重伤'));
    }
    same.forEach((o) => intel.appendChild(el('span', 'intel-tag danger', o.name + ' 在' + o.same_carry.join('、') + '上做同样的装备')));
    p.body.appendChild(intel);
  }
  const mine = new Set(((st.compcard || {}).units || []).map((u) => u.id));
  const table = el('table', 'opp' + (compact ? ' compact' : ''));
  const cg = el('colgroup');
  (compact ? ['oc-name', 'oc-hp', 'oc-rank', 'oc-comp'] : ['oc-name', 'oc-hp', 'oc-rank', 'oc-board']).forEach((c) => cg.appendChild(el('col', c)));
  table.appendChild(cg);
  players.forEach((pl) => {
    const foe = foes.get(pl.slot);
    const next = foe || (!foes.size && pl.next_candidate);
    const tr = el('tr', (pl.me ? 'me' : '') + (next ? ' next' : ''));
    const nm = add(el('td', 'nm'), line(pl.me ? '我' : (pl.name || ('P' + pl.slot))));
    if (foe) {
      const tag = el('span', 'next-tag t-' + (foe.tier || 'even'), '下一场' + (nf.state !== 'certain' && foe.share ? ' ' + foe.share : '') +
        (foe.tier_text ? ' · ' + foe.tier_text : ''));
      tag.title = [foe.why, nf.win && nf.win.detail].filter(Boolean).join('\n');
      nm.appendChild(tag);
    } else if (next) nm.appendChild(el('span', 'next-tag', '下回合?'));
    tr.appendChild(nm);
    tr.appendChild(add(el('td', 'hp'), el('span', 'num', String(pl.health ?? '?')), hpBar(pl.health)));
    tr.appendChild(el('td', 'rk muted', pl.strength_rank ? '场面 #' + pl.strength_rank : ''));
    const comp = pl.comp ? spaced(pl.comp.name) : '';
    if (compact) {
      tr.appendChild(add(el('td', 'cp'), line(comp, 'soft')));
    } else {
      const cell = add(el('td', 'bd'), line(comp, 'comp'));
      const us = el('div', 'units cap-row');
      const ups = new Set(((pl.changes || {}).star_ups || []).map((x) => x.name));
      (pl.units || []).slice().sort((x, y) => ((y.cost || 0) - (x.cost || 0)) || ((y.star || 1) - (x.star || 1))).forEach((u) => {
        const c = el('span', 'su');
        c.appendChild(face(u.id, u.name, { cost: u.cost, size: 26, cls: !pl.me && mine.has(u.id) ? 'contest' : '' }));
        if (u.star > 1) c.appendChild(el('span', 'st', stars(u.star)));
        if (ups.has(u.name)) c.appendChild(el('span', 'up', '↑'));
        us.appendChild(c);
      });
      cell.appendChild(us);
      tr.appendChild(cell);
    }
    table.appendChild(tr);
  });
  p.body.appendChild(table);
  p.table = table;
  return p;
}

// ------------------------------------------------------------ the card in the middle

function closedOfferPrompt(st) {
  const lo = st.last_offer;
  if (!lo || !(lo.options || []).length || st.offer) return null;
  if (isNum(lo.closed_at) && Date.now() / 1000 - lo.closed_at > OFFER_RECENT_MS / 1000) return null;
  const ids = new Set(lo.options.map((o) => o.id));
  const picked = ((st.augments || {}).picks || []).find((p) => ids.has(p.id));
  if (picked) return null;
  const box = add(el('div', 'took'), el('span', 'muted', '这次选了？'));
  lo.options.forEach((o, i) => {
    if (!o.recognized) return;
    box.appendChild(btn(SLOT3[o.slot ?? i] + ' ' + o.name, 'small', () => recordPick(o, lo, null)));
  });
  return box;
}

async function recordPick(card, offer, status) {
  const key = (offer.offer_id || '') + ':' + card.slot;
  pickStatus[key] = '记录中…';
  if (status) status.textContent = pickStatus[key];
  const body = { augment_id: card.id, slot: card.slot };
  if (isNum(offer.offer_id)) body.offer_id = offer.offer_id;
  try {
    const r = await postJSON('/api/augment_pick', body);
    pickStatus[key] = r.ok ? '已记录' : (r.data.error || '记录失败（HTTP ' + r.status + '）');
  } catch (e) {
    pickStatus[key] = '请求失败：' + e;
  }
  if (status) status.textContent = pickStatus[key];
  redraw();
}

function cardArea(st, size, game) {
  const t = st.target && st.target.found ? st.target : null;
  const box = el('div', 'card-area');
  if (cardView) {
    if (cardView.loading || cardView.error) {
      const c = el('article', 'ccard size-' + size + ' view-alt');
      const head = add(el('div', 'cc-head'), line(spaced(cardView.name), 'cc-name'), add(el('span', 'acts'), btn(T.view.choice ? '回到三选一' : '回到目标', 'ghost', actions.back)));
      c.appendChild(head);
      const msg = String(cardView.error || '');
      c.appendChild(el('div', cardView.error ? 'block-error' : 'muted', cardView.error ? (msg.startsWith('阵容卡生成失败') ? msg : '阵容卡生成失败：' + msg) : '正在生成阵容卡…'));
      box.appendChild(c);
      return box;
    }
    const ctx = { state: st, view: T.view, size, live: game, key: cardView.key, alt: { key: cardView.key, name: cardView.name, lock: cardView.lock }, target: t,
      stats: !game, actions, inGame: game, backLabel: T.view.choice ? '回到三选一' : null, seeVariant: (v) => actions.show(v.key, v.name) };
    box.appendChild(renderCard(ctx, cardView.card));
    return box;
  }
  const card = st.compcard;
  if (!card || card.error || card.available === false) {
    const c = el('article', 'ccard size-' + size);
    if (card && card.error) c.appendChild(el('div', 'block-error', '这张卡生成失败：' + card.error));
    else c.appendChild(el('div', 'muted empty', t ? '目标阵容「' + spaced(t.name) + '」没有阵容卡' : '还没有目标阵容：备选里点「锁定」，或在阵容表里置顶一套'));
    if (t && t.note) c.appendChild(line(t.note, 'warn-t'));
    box.appendChild(c);
    return box;
  }
  const ctx = { state: st, view: T.view, size, live: game, key: t ? t.key : card.key, alt: null, target: t, stats: !game, actions, inGame: game,
    augExtra: game ? closedOfferPrompt(st) : null, seeVariant: (v) => actions.show(v.key, v.name) };
  const node = renderCard(ctx, card);
  if (game && phaseOf(st) === 'carousel') {
    const cs = node.querySelector ? node.querySelector('[data-name="card-carousel"]') : null;
    if (cs) cs.classList.add('hot');
  }
  box.appendChild(node);
  return box;
}

// ------------------------------------------------------------ no comp chosen yet: the pick of three

// In a game while no comp is locked or pinned (view.choice, cloudpeak/view.py choice_view): the suggestion and its two
// alternatives side by side, as the augment offer's three cards - each its levelling and average place, its units (mine
// on the board lit), the reasons its own score gave in words (＋ what it gets from this game, － what it costs; no score),
// 选这套 (locks it for this game: its card takes the middle) and 看卡 (its card in the middle, 回到三选一 back). Unlocking
// brings the three back.
function choicePanel(st, ch) {
  const p = el('div', 'pick-choice');
  p.appendChild(add(el('div', 'pc-head'), el('span', 'pc-title', '还没锁定阵容：选一套'),
    el('span', 'muted pc-sub', '点「选这套」就本局锁定，中间换成它的阵容卡；解锁后回到这里')));
  const grid = el('div', 'pc-grid');
  (ch.comps || []).forEach((c, i) => grid.appendChild(choiceCard(st, c, i)));
  p.appendChild(grid);
  // the one-screen fold: the head's small print, the cards' augment row, their builds, smaller portraits, three reasons a
  // card, then two, the boards last (Ray 2026-11-30: UI 留白这么多干啥 - the cards fill the column with what they would
  // show on 看卡)
  p.fitSteps = [() => p.classList.add('no-sub'), () => p.classList.add('pcd-no-tempo'), () => p.classList.add('pcd-no-traits'),
    () => p.classList.add('pcd-no-augs'), () => p.classList.add('pcd-no-builds'),
    () => p.classList.add('small-faces'), () => p.classList.add('why-3'), () => p.classList.add('why-2'), () => p.classList.add('pcd-no-board')];
  return p;
}

// the three comps' cards for the pick's detail: the suggestion's is the state's (compcard), the others fetched once each
// (altCard: /api/compcard, as 看卡; the page's memo key counts what arrived, so one arriving draws the page again)
function choiceCardData(st, key) {
  if (st.compcard && st.compcard.key === key && !st.compcard.error) return st.compcard;
  if (!(key in altCards)) altCard(key);
  return altCards[key] || null;
}

// a pick card's detail (the comp's card, laid open): its board with the units' names, the carries' builds, the
// recommended augments, and the card's own notes (a hero augment it needs, a build off its unit's role)
function choiceDetail(st, card) {
  const d = el('div', 'pc-detail');
  if (!card) { d.appendChild(el('div', 'muted pcd-wait', '正在取这套的阵容卡…')); return d; }
  const ctx = { state: st, view: T.view, size: 'l', live: true, key: card.key, alt: { key: card.key }, target: null, stats: false };
  const nh = needsHeroLine(card);
  if (nh) d.appendChild(nh);
  // no names on these small hexes (about 32 px: they ran into each other); the tooltip and the builds below name them
  const board = add(el('div', 'pcd-board'), boardBlock(card, ctx, { noLabels: true, noItems: true, names: false, live: true, faceSize: 26 }));
  d.appendChild(board);
  // its traits (count and name, by tier) and its tempo (card.js phaseLines: 前期 / 中期 / 后期)
  const traits = (card.traits || []).filter((t) => t && t.name && (t.tier || 0) > 0).slice(0, 6);
  if (traits.length) d.appendChild(add(el('div', 'pcd-traits'), traits.map((t) => chip((isNum(t.count) ? t.count + ' ' : '') + t.name, 'mini', t.desc || t.name))));
  const ph = phaseLines(card);
  const tempo = [['前期', ph.early], ['中期', ph.mid], ['后期', ph.late]].filter(([, n]) => n);
  if (tempo.length) d.appendChild(add(el('div', 'pcd-tempo'), tempo.map(([k, n]) => add(el('div', 'pcd-ph'), el('span', 'muted pcd-k', k), n))));
  const builds = el('div', 'pcd-builds');
  (card.carries || []).slice(0, 3).forEach((c) => {
    const row = add(el('div', 'pcd-build'), face(c.id, c.name, { cost: c.cost, size: 28 }), el('span', 'pcd-who', c.name),
      (c.items || []).slice(0, 3).map((i) => ico('items', i.id, i.name, { size: 24 })));
    if (c.off_role && c.off_role.text) { row.title = c.off_role.text; row.appendChild(el('span', 'pcd-off', '定位不同')); }
    builds.appendChild(row);
  });
  if (builds.firstChild) d.appendChild(builds);
  const augs = (card.augments || []).slice(0, 6);
  if (augs.length) {
    d.appendChild(add(el('div', 'pcd-augs'), el('span', 'muted pcd-lab', '推荐海克斯'),
      augs.map((a) => augTile(a.id, a.name, a.rarity || ((AUG_INFO.map || {})[a.id] || {}).rarity, 'pcd-aug'))));
  }
  return d;
}

function choiceCard(st, c, i) {
  const box = el('article', 'pcard' + (c.suggested ? ' top' : ''));
  const top = add(el('div', 'pc-top'), el('span', 'slotname', String(i + 1)), compTier(c.tier));
  if (c.suggested) top.appendChild(chip('推荐', 'gold', '这局排在最前：先看档次（S 级优先），除非特别胡或海克斯定死；没锁定时目标就是它'));
  if (c.levelling) top.appendChild(chip(levelName(c.levelling), 'blue mini'));
  if (isNum(c.avg_place)) top.appendChild(el('span', 'muted', '均名 ' + c.avg_place.toFixed(2)));
  box.appendChild(top);
  box.appendChild(para(spaced(c.name), 'pc-name'));  // the whole name, on a second line if long (never cut)
  // the suggestion above a comp of a better tier: which reason put it there (panel.over_tier)
  if (c.over_tier) box.appendChild(para('排在 ' + (c.over_tier.tier || '') + ' 级「' + spaced(c.over_tier.than) + '」前面：' + c.over_tier.text, 'pc-over'));
  if (c.anchor && c.anchor.id) box.appendChild(add(el('div', 'chips'), chip('招牌 ' + (c.anchor.name || uname(c.anchor.id)) + ' ' + c.anchor.star + '★', 'green mini')));
  box.appendChild(altFaces(st, { key: c.key, faces: [] }));
  const r = c.reasons || {};
  const why = el('div', 'pc-why fit');
  (r.good || []).forEach((x) => why.appendChild(el('div', 'good', '＋ ' + x.text)));
  (r.bad || []).forEach((x) => why.appendChild(el('div', 'bad', '－ ' + x.text)));
  if (!why.firstChild) why.appendChild(el('div', 'muted', '这局还没有特别合它的地方'));
  (r.info || []).forEach((x) => why.appendChild(el('div', 'muted', '· ' + x.text)));  // my units it has that do not count yet
  box.appendChild(why);
  box.appendChild(choiceDetail(st, choiceCardData(st, c.key)));
  // the other copies of this comp (comps.same_comps): not among the three, listed on its card
  const vs = (c.variants || []).filter((v) => v && v.key);
  const more = vs.length ? el('span', 'pc-copies muted', '另 ' + vs.length + ' 种配法') : null;
  if (more) more.title = '同一套阵容的其他配法（看卡里「其他配法」能点开）：' + vs.map((v) => spaced(v.name || v.key)).join('、');
  box.appendChild(add(el('div', 'pc-acts'), btn('选这套', 'pick-btn solid', () => actions.lock(c.key), '本局锁定这套为目标，中间换成它的阵容卡；赛前置顶不变'),
    btn('看卡', 'ghost', () => showCard(c.key, c.name), '先看看它的阵容卡'), more));
  return box;
}

// ------------------------------------------------------------ the augment offer

// the card's place in the comp card's augments (view.offer cards' card_rank): another round's version of a listed one
// says which (英勇福袋+ for a listed 英勇福袋++)
function cardRefText(vc) {
  if (!vc.card_rank) return '不在阵容卡推荐里';
  return '阵容卡推荐第 ' + vc.card_rank + (vc.card_rank_of ? '（推荐的是「' + vc.card_rank_of + '」，同一张的另一个版本）' : '');
}

function offerCard(o, st) {
  const off = st.offer || {};
  const vc = (((T.view.offer || {}).cards) || {})[String(o.slot)] || {};
  const box = el('article', 'acard' + (vc.pick ? ' top' : '') + (o.recognized === false ? ' unknown' : ''));
  const top = add(el('div', 'a-top'), el('span', 'slotname', SLOT3[o.slot] || String(o.slot + 1)));
  if (o.recognized === false) {
    box.appendChild(top);
    box.appendChild(add(el('div', 'a-unknown-wrap'), el('div', 'a-unknown', '未识别'), el('div', 'a-unknown-sub muted', '请直接对照游戏内海克斯效果判断')));
    return box;
  }
  if (vc.pick) top.appendChild(chip('首选', 'gold'));
  const L = vc.letter;
  if (L) top.appendChild(el('span', 'letter l-' + String(L).replace(/[^A-Za-z]/g, ''), L));
  const lt = o.letter || {};
  const bits = [L ? (lt.fallback || !lt.stage ? '总评' : lt.stage + ' 评级') : '未评级'];
  if (isNum(vc.rank)) bits.push('第 ' + vc.rank);
  top.appendChild(el('span', 'muted', bits.join(' · ')));
  // the card's rank on the comp card, in the top line too: shown there (its own line hidden) by the one-screen fit's
  // step before the description is cut (.ref-top)
  top.appendChild(el('span', 'ref-in-top' + (vc.card_rank ? ' in' : ''), cardRefText(vc)));
  box.appendChild(top);
  const rarity = vc.tier || o.tier;  // silver / gold / prismatic: the icon's frame and the name's colour (app.css)
  const nm = add(el('div', 'a-name'), augTile(o.id, o.name, rarity, 'ico s72'),
    el('div', 'nm' + (String(o.name || '').length > 8 ? ' long' : '') + tierText(rarity), o.name));
  if ((o.alternatives || []).length) {
    const q = el('span', 'maybe', '？');
    q.title = '也可能是：' + o.alternatives.map((a) => a.name).join('、');
    nm.appendChild(q);
  }
  box.appendChild(nm);
  const fit = el('div', 'fit');
  if (vc.cls && vc.cls.name) fit.appendChild(chip(vc.cls.name, CLASS_TONE[vc.cls.class] || 'blue'));
  (vc.tags || []).forEach((tg) => fit.appendChild(el('span', tg.good ? 'good' : 'bad', (tg.good ? '＋ ' : '－ ') + tg.text)));
  if (fit.firstChild) box.appendChild(fit);
  if (vc.cls && vc.cls.class === 'econ' && (vc.cls.resource || []).length) box.appendChild(para('资源：' + vc.cls.resource.join('；'), 'soft'));
  const r = vc.reroll;
  if (r) {
    const rr = add(el('div', 'reroll r-' + r.advice), el('b', '', r.verdict));
    const tail = [r.text, isNum(r.left) ? (isNum(r.left_min) && r.left_min < r.left ? '可能剩 ' + r.left + ' 次刷新（也可能 ' + r.left_min + ' 次）' : '剩 ' + r.left + ' 次刷新') : null].filter(Boolean);
    if (tail.length) add(rr, '：' + tail.join(' · '));
    box.appendChild(rr);
  }
  box.appendChild(el('div', 'cardref' + (vc.card_rank ? ' in' : ''), cardRefText(vc)));
  // which comp leads if this card is taken (view.situation.offer_turn: the comps scored again with it among the picks)
  const sit = T.view.situation || {};
  const turn = (sit.offer_turn || {})[o.id];
  // the exception this card gives the comp it turns to (海克斯定死「X」: the comp is built on its trait / unit) said with it
  const fix = turn && !turn.same ? (turn.fixed || []).find((f) => String(f).includes('「' + o.name + '」')) : null;
  if (turn && turn.name) box.appendChild(para('选它 → ' + (turn.same ? '还是「' : '推荐转向「') + spaced(turn.name) + '」' + (fix ? '（' + fix + '）' : ''), 'turn' + (turn.same ? '' : ' shift')));
  const ld = sit.ladder;
  if (ld && !ld.picked && ld.augment && ld.augment === o.name) box.appendChild(add(el('div', 'a-ladder'), ladderLines(ld)));  // 羁绊天梯 on its card
  if (vc.desc) {  // the server's: no English, no Worlds footnote; the whole text in the tooltip when the one-screen fit cuts it
    const d = el('div', 'desc', vc.desc);
    d.title = vc.desc;
    box.appendChild(d);
  }
  const h = o.hero;
  if (h && h.unit) {
    const tags = [h.on_board ? '在你场上' : '', h.in_target ? '在目标阵容里' : ''].filter(Boolean);
    const items = ((h.comps || [])[0] || {}).items || ((h.items || [])[0] || {}).items || [];
    // the unit keeps its size; the note and the items wrap to a line of their own
    const hl = add(el('div', 'hero'), el('span', 'muted', '英雄海克斯'), faceName(h.unit.id, h.unit.name, { size: 26 }),
      tags.length ? el('span', 'soft hero-tags', '（' + tags.join('，') + '）') : null);
    if (items.length) {
      hl.appendChild(add(el('span', 'hero-items'), el('span', 'muted', '出装'), items.slice(0, 3).map((i) => ico('items', i.id || i, i.name || i, { size: 24 }))));
    }
    box.appendChild(hl);
  }
  const note = o.note && typeof o.note === 'object' ? o.note : null;
  const nt = note ? [note.summary, note.note].filter((x) => x && hasCJK(x)).join(' ') : '';
  if (nt) box.appendChild(el('div', 'expert', nt));
  if ((o.comps || []).length) {
    const cs = add(el('div', 'chips pair cap-row'), el('span', 'muted keep', '搭配'));
    o.comps.slice(0, 3).forEach((c) => cs.appendChild(btn(spaced(c.name), 'small ghost', () => showCard('academy:' + c.id, c.name), '看这套的阵容卡')));
    box.appendChild(cs);
  }
  const key = (off.offer_id || '') + ':' + o.slot;
  const picks = ((st.augments || {}).picks || []);
  const picked = picks.find((p) => p.id === o.id);
  const pl = el('div', 'pick-line');
  if (picked) pl.appendChild(chip('已记录：选了这张', 'gold'));
  const status = el('span', 'muted', pickStatus[key] || '');
  pl.appendChild(btn(picked ? '改记为这张' : '我选了这张', 'pick-btn', () => recordPick(o, off, status)));
  pl.appendChild(status);
  box.appendChild(pl);
  return box;
}

function offerLeft(st) {
  const off = st.offer || {};
  const vo = T.view.offer || {};
  const col = el('div', 'col offer-left');
  const hd = vo.head;
  if (hd) {
    const h = add(el('div', 'pick-head'), chip('教练首选', 'gold'), el('span', 'pick-name', '选 ' + (SLOT3[hd.slot] || '') + ' · ' + hd.name));
    const why = [hd.reason, hd.close ? '（和「' + hd.close + '」很接近）' : ''].filter(Boolean).join('');
    if (why) h.appendChild(para(why, 'why'));
    col.appendChild(h);
  }
  const grid = el('div', 'offer-grid');
  (off.options || []).forEach((o) => grid.appendChild(offerCard(o, st)));
  col.appendChild(grid);
  const bottom = el('div', 'offer-bottom');
  add(bottom, callPanel(st, false), oppPanel(st, true) || el('div'), altsPanel(st, '备选（锁定别的，三张卡按它重新打分）', true) || el('div'));
  const ld = (T.view.situation || {}).ladder;
  if (ld && ld.picked) {  // picked before: its own panel under the cards (offered now: on its card)
    bottom.appendChild(ladderPanel());
    bottom.classList.add('with-ladder');
  }
  col.appendChild(bottom);
  col.fitSteps = () => {
    const cards = Array.from(grid.children);
    const each = (fn) => () => cards.forEach((c) => fn(c));
    return [each((c) => c.classList.add('no-pair')), each((c) => c.classList.add('small-name')), each((c) => c.classList.add('ref-top')),
      each((c) => c.classList.add('desc-2')), each((c) => c.classList.add('no-expert')),
      each((c) => c.classList.add('no-hero')), each((c) => c.classList.add('desc-1')), each((c) => c.classList.add('no-ladder'))];
  };
  col.grid = grid;
  col.bottom = bottom;
  return col;
}

// ------------------------------------------------------------ no game

function cnName(c) {
  const traits = (c.traits || []).slice(0, 2).map((t) => String(t).replace(/^\d+\s*/, ''));
  const parts = String(c.name || '').split(/\s*·\s*/).filter((x) => hasCJK(x));
  return traits.concat(parts.filter((x) => !traits.includes(x))).join(' · ') || c.name || c.id;
}

function compRow(c, opts) {
  const o = opts || {};
  const row = el('div', 'crow' + (o.sel ? ' sel' : ''));
  const h = add(el('div', 'h'), el('span', 'tier t-' + (c.tier === '?' ? 'q' : c.tier), c.tier === '?' ? '–' : c.tier), line(cnName(c), 'nm'));
  add(h, add(el('span', 'acts'), btn('看卡', 'small ghost', () => showCard('academy:' + c.id, cnName(c))),
    btn(o.pinned ? '取消置顶' : '置顶', 'small', () => togglePin(c.id))));
  row.appendChild(h);
  const sub = [];
  const style = levelName(String(c.style || '').replace(/(\d)-Cost/gi, '$1 费'));
  if (style && hasCJK(style)) sub.push(style);
  if (c.difficulty) sub.push('难度 ' + (DIFFICULTY[c.difficulty] || c.difficulty));
  if (sub.length) row.appendChild(line(sub.join(' · '), 'sub'));
  const fs = el('div', 'faces cap-row');
  (c.units || []).slice().sort((a, b) => (b.cost || 0) - (a.cost || 0)).forEach((u) => fs.appendChild(face(u.id, u.name, { cost: u.cost, size: o.faceSize || 28 })));
  row.appendChild(fs);
  return row;
}

function pinsPanel(st) {
  const pins = planPins();
  const byId = {};
  ((sheets || {}).comps || []).forEach((c) => { byId[c.id] = c; });
  const p = panel('pins', '赛前置顶', ref(pins.length ? '第一套 = 右边的阵容卡' : '阵容表里点「置顶」，每局按第一套算'));
  if (!pins.length) return p;
  const grid = el('div', 'pins');
  const t = st.target || {};
  pins.forEach((id, i) => {
    if (byId[id]) { grid.appendChild(compRow(byId[id], { sel: i === 0, pinned: true })); return; }
    const alt = (t.alternatives || []).find((a) => a.key === id);
    const name = [t.key, t.id, t.blitz_id, t.metatft_id].includes(id) ? t.name : alt ? alt.name : id;
    const row = el('div', 'crow' + (i === 0 ? ' sel' : ''));
    add(row, add(el('div', 'h'), line(spaced(name), 'nm'), add(el('span', 'acts'), btn('看卡', 'small ghost', () => showCard(id, name)),
      btn('取消置顶', 'small', () => togglePin(id)))));
    grid.appendChild(row);
  });
  p.body.appendChild(grid);
  return p;
}

// the comps table: built once (its search box keeps the focus), its list redrawn on a filter or a pin
const table = { box: null, list: null, search: null, tier: null, count: null, key: '' };

function tableBox() {
  if (table.box) return table.box;
  const p = panel('table', '阵容表', null, 'table-panel');
  table.count = el('span', 'sec-right');
  p.querySelector ? p.querySelector('.sec-head').insertBefore(table.count, p.querySelector('.fold-tag')) : p.firstChild.appendChild(table.count);
  const tools = el('div', 'table-tools');
  table.search = el('input');
  table.search.type = 'search';
  table.search.placeholder = '搜索阵容、棋子、羁绊';
  table.search.autocomplete = 'off';
  table.tier = el('select');
  [['', '全部评级'], ['S', 'S'], ['A', 'A'], ['B', 'B'], ['C', 'C'], ['D', 'D'], ['?', '未评级']].forEach(([v, t]) => {
    const o = el('option', '', t);
    o.value = v;
    table.tier.appendChild(o);
  });
  table.search.addEventListener('input', () => { table.key = ''; drawTable(); });
  table.tier.addEventListener('change', () => { table.key = ''; drawTable(); });
  add(tools, table.search, table.tier);
  p.body.appendChild(tools);
  table.list = el('div', 'ctable');
  p.body.appendChild(table.list);
  table.box = p;
  return p;
}

function compMatches(c, text, tier) {
  if (tier && c.tier !== tier) return false;
  if (!text) return true;
  return [c.name, cnName(c), c.id, c.style, (c.traits || []).join(' '), (c.units || []).map((u) => u.name).join(' ')].join(' ').toLowerCase().includes(text);
}

function drawTable() {
  if (!table.box) return;
  const comps = (sheets && sheets.comps) || [];
  const text = (table.search.value || '').trim().toLowerCase();
  const tier = table.tier.value;
  const pins = planPins();
  const key = JSON.stringify([comps.length, sheetsKey, text, tier, pins, T.iconsKey]);
  if (key === table.key) return;
  table.key = key;
  clear(table.list);
  const shown = comps.filter((c) => !pins.includes(c.id) && compMatches(c, text, tier))
    .sort((a, b) => (TIER_ORDER[a.tier] ?? 6) - (TIER_ORDER[b.tier] ?? 6));
  table.count.textContent = shown.length + ' / ' + comps.length + ' 套';
  // how to get them is the server's (sheets.refetch): the command from source, the tray's 重新取数据 in the packaged app
  if (!comps.length) table.list.appendChild(el('div', 'muted', '还没有阵容表' + (sheets && sheets.refetch ? '（' + sheets.refetch + '）' : '')));
  shown.forEach((c) => table.list.appendChild(compRow(c, { faceSize: 26 })));
  capRows(table.list);
}

async function loadSheets() {
  try {
    const r = await fetch('/api/sheets');
    if (!r.ok) return;
    sheets = await r.json();
    const set = sheets.set || {};
    sheetsKey = [set.key, set.sheets_updated, set.sheets_status].join('|');
    table.key = '';
    redraw();
  } catch (e) { /* retried on the next state */ }
}

// ------------------------------------------------------------ top bar

// ---- reading health (view.readings, from live's ReadingHealth): the screen readings this game has not given are
// named in the top bar ("读不到：等级"), what the panel loses without them in the tooltip; a reading got another
// way (the level from the odds bar), and one that keeps disagreeing with the rest of the screen (the level badge
// against the odds bar and the XP bar), is a quiet chip
function readingsChips(phase) {
  const r = T.view.readings;
  if (!r || !inGame(phase)) return [];
  const out = r.line ? [chip(r.line, 'orange unread', r.title)] : [];
  (r.derived || []).concat(r.conflicts || []).forEach((d) => out.push(chip(d.text, 'derived', r.title)));
  return out;
}
// ---- end of reading health

// the game page's bar: the app's (nav.js appBar: the brand, the nav), with where the game stands in its status - the phase
// and its stage, the offer's comp, what the strip and the screen readings lack, the demo
function topbar(st, phase) {
  const status = [];
  const adv = st.advice || {};
  const stage = (T.view.tempo || {}).stage || adv.stage || ((T.view.offer || {}).stage);
  let name = PHASE_NAME[phase] || phase;
  if (phase === 'out') {
    const standing = (T.view.out || {}).standing;
    name = '已出局' + (standing ? ' · 第 ' + standing + ' 名' : '');
  }
  status.push(el('span', 'phase p-' + phase, name + (inGame(phase) && stage ? ' ' + stage : '')));
  // Live HUD telemetry on the game bar so the player sees at a glance what the coach currently reads
  if (inGame(phase) && phase !== 'offer') {
    const lv = (T.view.tempo || {}).level ?? adv.level ?? (st.pool || {}).level ?? (st.hud || {}).level;
    const gold = (st.hud || {}).gold ?? adv.gold ?? ((st.econ || {}).income || {}).gold;
    const hp = ((st.match || {}).me || {}).health ?? (st.hud || {}).hp ?? adv.hp;
    const pills = el('span', 'hud-pills');
    if (isNum(lv)) pills.appendChild(el('span', 'hud-pill hud-lv', lv + ' 级'));
    if (isNum(gold)) pills.appendChild(el('span', 'hud-pill hud-gold', gold + ' 金'));
    if (isNum(hp) && hp > 0) pills.appendChild(el('span', 'hud-pill ' + (hp < 30 ? 'hud-hp-low' : hp < 50 ? 'hud-hp-mid' : 'hud-hp'), hp + ' 血'));
    if (pills.firstChild) {
      pills.title = '教练当前实时读到的局面（等级 / 金币 / 血量）';
      status.push(pills);
    }
  }
  if (phase === 'offer') {
    const tn = ((st.augments || {}).target || {}).name || (st.target || {}).name;
    const open = (T.view.status || {}).provisional;  // nothing of the board sunk in the target yet: the cards are scored for the closest comp
    if (tn) status.push(para((open ? '方向未定 · 暂按「' : '按「') + spaced(tn) + '」打分', 't-item'));  // the lobby panel says how the game stands
  } else if (phase === 'none') {
    const n = planPins().length;
    status.push(line(n ? '赛前置顶 ' + n + ' 套' : '没有赛前置顶：局内按分数建议', 't-item'));
  } else if (phase === 'out') {
    const note = (T.view.out || {}).note;
    if (note) status.push(para(note, 't-item'));
  }
  if (isNum((st.capture || {}).strip_small) && inGame(phase)) {  // a game window under 1080 lines: the strip shrinks with it
    status.push(chip('游戏窗口低于 1080p：游戏条最小字只有 ' + st.capture.strip_small + ' 像素', 'orange',
      '游戏条只放在读屏避让区里，跟着游戏窗口等比缩小，不设下限（放大就会挡住三选一、已选海克斯和顶栏，屏幕截图时读屏也读不到那里）；把游戏分辨率调到 1920×1080 或以上才看得清'));
  }
  if ((st.capture || {}).strip_over && inGame(phase)) {
    status.push(chip('游戏条盖住了读屏的地方：把 config.yaml 的 strip 调回默认', 'orange', '游戏条比避让区大或挪了位置：它盖住的画面当黑屏读，可能漏读'));
  }
  readingsChips(phase).forEach((c) => status.push(c));
  if (st.demo_phase) status.push(chip('演示：' + (DEMO_PHASE[st.demo_phase] || st.demo_phase), 'orange'));
  // the nav on the bar's line (fit_check: one line at 2194 x 1130 and 1920 x 1040); 实时教练 is active in a game
  return appBar({ cls: 'topbar', navCls: 'top-nav', status, current: '#', brandTitle: '实时教练',
    onCoach: () => leavePage(),
    onBrand: (ev) => { if (ev && ev.preventDefault) ev.preventDefault(); leavePage(); } });
}

// ------------------------------------------------------------ layout

// the fold runs on the one screen only (smaller, the page scrolls and every block stays open)
function foldFit(boxes, steps) { return oneScreen() ? fit(boxes, steps) : 0; }

function fitCol(col, steps) {
  if (!col || !col.isConnected) return;
  foldFit([col], steps);
}

// 现在做什么 (the left column): the carousel / armory pick and the call on top (never folded), then the blocks of the
// moment - the shop (planning and combat), D 到哪停, 装备, 要解锁, 羁绊天梯, 纹章, the spatula / frying pan, 上场, 合奏 - each
// drawn only when it has something to say; the one-screen fold takes them from the bottom up (合奏 first, the shop
// last; 要解锁 before 装备). 羁绊天梯 sits above 纹章: it is there only with its augment, and then it says which comps the
// augment wants
function leftColumn(st, phase) {
  const col = el('div', 'col left');
  const top = [];
  if (phase === 'carousel') top.push(carouselPanel(st, true));
  if (phase === 'armory') top.push(armoryPanel(st));
  top.push(callPanel(st, true));
  const rest = [];
  if (phase === 'planning' || phase === 'combat') rest.push(shopPanel());
  // Ordered by 30-second turn urgency: immediate rolls, item crafts/moves, board fielding, emblems/spatulas first;
  // multi-round unlock conditions and trait ladder reference below so urgent moves never fold away first.
  rest.push(stopPanel(), gearPanel(), fieldPanel(st), emblemPanel());
  craftPanels().forEach((p) => rest.push(p));
  rest.push(unlockPanel(), ladderPanel(), collabPanel(st));
  const list = rest.filter(Boolean);
  add(col, top.filter(Boolean), list);
  const fold = (p) => (p.capSteps || []).concat([() => foldSection(p)]);
  col.fitSteps = list.slice().reverse().flatMap(fold);
  return col;
}

// 局势和备选 (the right column): the alternatives on top - the one list of other comps, whole on the first screen - then
// the opponents, which shrink and fold first
function rightColumn(st, choice) {
  const col = el('div', 'col right');
  const alts = choice ? null : altsPanel(st, null, true);  // the pick of three in the middle has them
  const opp = oppPanel(st, false);
  add(col, alts, opp);
  const steps = [];
  // the opponents: smaller faces, then their comps' names without the boards (a row a player), then folded
  if (opp) steps.push(() => opp.classList.add('small-faces'), () => opp.classList.add('no-boards'), () => foldSection(opp));
  if (alts) steps.push(() => alts.cap(), () => foldSection(alts));
  col.fitSteps = steps;
  return col;
}

// a list of the home page opened from the nav during a game (#comps, #cards, #augments, #items; the content pages #/... are
// pages.js's): drawn in place of the game view
function listHash() {
  const h = navHash();
  return /^#(comps|cards|augments|items)$/.test(h) ? h : '';
}

// The game moved on - the augment offer, a carousel, the armory opened, or a new round began (a stage the page had not
// seen), or a game began: a page open from the nav goes and the game view comes back by itself. Planning and combat
// of one round are one moment (a page stays open through the fight). The first state counts as no move (a page
// reloaded during a game stays).
let gameKey;

function gameMoved(st, phase) {
  const stage = (T.view.tempo || {}).stage || (st.advice || {}).stage || (T.view.offer || {}).stage || '';
  const key = inGame(phase) ? (['offer', 'carousel', 'armory'].includes(phase) ? phase : 'round') + '|' + stage : 'none';
  const moved = gameKey !== undefined && key !== gameKey && key !== 'none';
  gameKey = key;
  return moved;
}

function render(st) {
  const phase = phaseOf(st);
  if (gameMoved(st, phase) && navHash()) leavePage();
  syncPnav();
  if (cardView && (cardView.phase !== phase || Date.now() - cardView.since > CARD_BACK_MS)) cardView = null;  // back to the target
  if (lastPhase !== phase) { opened.clear(); lastPhase = phase; }
  const stale = staleReason(st);
  const staleText = stale ? staleLine(stale, staleSince(st, stale)) : (staleSince(st, null), null);
  const game = inGame(phase) && phase !== 'offer';
  // a list of the home page opened during a game: drawn by home.js in place of the game view (its bar starts with 回到对局)
  const onList = inGame(phase) && !!listHash();
  const m = onList ? 'nogame' : phase === 'offer' && ((st.offer || {}).options || []).length ? 'offer' : (game ? 'game' : 'nogame');
  const root = $('app');
  const key = JSON.stringify([drawKey(st), cardView && { k: cardView.key, l: !!cardView.loading, e: cardView.error || null }, T.plan, T.iconsKey, [...opened],
    staleText, Object.keys(altCards).filter((k) => altCards[k]), sheetsKey, Object.values(pickStatus), navHash(), oldProgram()]);
  if (memo.page === key && mode === m) { drawTable(); return; }
  memo.page = key;
  mode = m;
  // one: the one-screen layout (ONE_SCREEN; the card keeps its builds beside its board there, panel.css)
  document.body.className = 'full mode-' + m + (onList ? ' game-page' : '') + (oneScreen() ? ' one' : '') + (stale ? ' stale' : '');
  // the home page, a game and the augment offer each start at the top (a page scrolled down for one would
  // otherwise open the next one in its middle, past the call)
  if (shownMode && shownMode !== m && typeof window !== 'undefined' && typeof window.scrollTo === 'function') window.scrollTo(0, 0);
  shownMode = m;
  if (m === 'nogame') {  // no game (and once you are out), or a list opened during one: the home page (home.js), which keeps its own DOM between draws
    renderHome(root, st, phase, stale, { game: onList });
    return;
  }
  clear(root);
  root.appendChild(topbar(st, phase));
  if (oldProgram()) root.appendChild(oldLine());  // the running program is older than these pages (core.js)
  // the data stopped: one line over the columns, which panel.css dims as the strip greys its advice; it goes when the
  // data flows again (the next state, or the 3 s redraw)
  if (staleText) root.appendChild(para(staleText, 'stale-banner'));
  if (m === 'game') {
    const cols = el('div', 'cols game');
    const left = leftColumn(st, phase);
    const mid = el('div', 'col mid');
    // no comp locked or pinned yet: the pick of three in the middle (a card opened from it shows in its place)
    const choice = !cardView && T.view.choice && (T.view.choice.comps || []).length ? choicePanel(st, T.view.choice) : null;
    mid.appendChild(choice || cardArea(st, 'l', true));
    // the alternatives' list is left out only while the pick of three is on show: a card opened in its place (看卡, the
    // 阵容表) left the page without them
    const right = rightColumn(st, !!choice);
    add(cols, left, mid, right);
    root.appendChild(cols);
    fitCol(left, left.fitSteps);
    const card = mid.querySelector ? mid.querySelector('.ccard') : null;
    if (card && card.fold) foldFit(card.boxes, card.fold);
    if (choice) foldFit([choice], choice.fitSteps);
    fitCol(right, right.fitSteps);
  } else {
    const cols = el('div', 'cols offer');
    const left = offerLeft(st);
    const right = el('div', 'col right');
    right.appendChild(cardArea(st, 'm', true));
    add(cols, left, right);
    root.appendChild(cols);
    const cards = Array.from(left.grid.children);
    foldFit(cards, left.fitSteps());
    // under the cards: the alternatives drop their last rows (two stay), the lobby's rows tighten; then, in a short
    // window, a panel that still does not fit folds to its title row (the call never: it is the page's first word)
    Array.from(left.bottom.children).forEach((p) => {
      if (p.cap) foldFit([p], [() => p.cap()]);
      if (p.table) foldFit([p], [() => p.classList.add('tight')]);
      // the alternatives are the page's one list of other comps (never folded on a one-screen size, fit_check): before
      // they would fold, the cards above give up their small print, one step at a time (the bottom row takes the room)
      if (p.dataset && p.dataset.name === 'alts') foldFit([p], left.fitSteps());
      if (p.dataset && p.dataset.name && p.dataset.name !== 'call') foldFit([p], [() => foldSection(p)]);
    });
    const card = right.querySelector ? right.querySelector('.ccard') : null;
    if (card && card.fold) foldFit(card.boxes, card.fold);
  }
  capRows(root);  // after the folds: the one-line lists that are still too wide end in +N
}

// another window size: the layout again (the one-screen fold, the +N lists)
if (typeof window !== 'undefined' && window.addEventListener) {
  let resizing = 0;
  window.addEventListener('resize', () => {
    clearTimeout(resizing);
    resizing = setTimeout(() => { memo.page = ''; mode = ''; redraw(); }, 150);
  });
  // a page of the nav opened or left (in a game: the game view or a list in its place); after the other listeners
  window.addEventListener('hashchange', () => { memo.page = ''; Promise.resolve().then(redraw); });
}

// a click anywhere counts as looking at the card on show (its 60 s start again)
document.addEventListener('click', () => { if (cardView) cardView.since = Date.now(); });
setInterval(() => { if (cardView && Date.now() - cardView.since > CARD_BACK_MS) { cardView = null; redraw(); } }, 5000);

start(render, { plan: true, before: loadSheets });
