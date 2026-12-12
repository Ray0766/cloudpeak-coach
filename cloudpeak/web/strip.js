'use strict';

// The game strip (strip.html): a window over the top-left of the game screen, designed at 560 x 250 CSS px and
// scaled to the strip window (layoutStrip). In its top right corner the rail (drawRail): lock / unlock the target
// and "the next comp"; 看卡 and the rest are on the full view.
// - planning / combat: the econ call, verb first; one line of why; the target's card small (its board,
//   two carries' items, D 到哪停, tempo); what to buy and whom to bench;
// - carousel / armory: the first line says what to take;
// - augment offer: 选 左 · <name>, the reason, the three slots in screen order (letter, reroll verdict).

function sRow(label, ...kids) { return add(el('div', 's-row'), el('span', 'k', label), ...kids); }

function callRow(st, phase) {
  const v = T.view;
  if (phase === 'carousel') {
    const cs = (st.items || {}).carousel || {};
    const order = (cs.order || []).slice(0, 3);
    if (order.length) {
      // a carousel of completed items says so in its verb (cloudpeak/carousel.py kind); a completed row is for a unit
      // (its ``why``): 「给 U」, a component row 「给 U X」 (the item it starts)
      const verb = cs.kind === 'completed' ? '成装选秀' : cs.kind === 'mixed' ? '混合选秀' : '选秀';
      const row = add(el('div', 's-call'), el('span', 'verb tone-level', verb));
      const read = Array.isArray(cs.offered);  // the carousel read: an item of the order not on it is dimmed
      order.forEach((o, i) => {
        const off = read && o.offered === 0;
        const nm = el('span', 'nm' + (off ? ' off' : ''), o.name);
        if (off) nm.title = o.name + '：台上没读到';
        const bits = [i ? el('span', 'arrow', '›') : null, ico('items', o.id || o.component, o.name, { size: 22 }), nm].filter(Boolean);
        bits.forEach((b) => { b.dataset.ci = String(i); });  // one item of the order: capCarousel takes it whole
        add(row, ...bits);
      });
      const first = order[0];
      const s = (first.starts || [])[0];
      if (first.why && first.unit_name) row.appendChild(give('给 ' + first.unit_name, first.name + '：给 ' + first.unit_name));
      else if (s) row.appendChild(give('给 ' + s.unit_name + ' ' + s.name, first.name + '：给 ' + s.unit_name + ' ' + s.name));
      return row;
    }
    // nothing to take (1-1 holds no items, or nothing on it is for the comp): its headline after the verb, the
    // headline's own 「X选秀」 cut to the stage - 「选秀 1-1 没有装备：场上一个弈子给固定奖励」
    if (cs.headline) {
      const text = String(cs.headline).replace(/^(\d+-\d+)选秀/, '$1 ');
      const row = add(el('div', 's-call'), el('span', 'verb tone-level', '选秀'), line(text, 't muted'));
      row.title = cs.headline + (cs.note ? '\n' + cs.note : '');
      return row;
    }
  }
  if (phase === 'armory') {
    const a = (st.items || {}).armory || {};
    const top = (a.options || []).find((o) => o.id === a.pick) || (a.options || [])[0];
    if (top) {
      return add(el('div', 's-call'), el('span', 'verb tone-level', '军械库'), armoryIco(top.id, top.name, { size: 22 }),
        el('span', 'nm gold-t', '首选 ' + (top.name || top.id)),
        top.best && top.best.name ? give('给 ' + top.best.name, (top.name || top.id) + '：给 ' + top.best.name) : null);
    }
  }
  const c = v.call;
  if (st.advice_enabled === false || !c || !c.action) return add(el('div', 's-call'), el('span', 'muted', '等待读到金币和等级…'));
  if (c.kind === 'none') return add(el('div', 's-call'), el('span', 'muted', c.action));
  return add(el('div', 's-call'), verbTag(c.verb, c.kind), line(c.action, 't tone-' + (VERB_TONE[c.verb] || c.kind)));
}

function verbTag(verb, kind) { return el('span', 'verb tone-' + (VERB_TONE[verb] || kind || 'none'), verb || '—'); }

// The carousel's and the armory's "给 <unit> <item>" at the end of the first row; ``own`` is how it reads on a line of
// its own (the item it is about named first)
function give(text, own) {
  const g = el('span', 'soft give', text);
  g.title = own;
  g.dataset.own = own;
  return g;
}

// The first row beside the rail has 371 of the strip's 560 px: when the carousel's three items (or the armory's pick)
// leave "给 …" no room there it was cut to 给…; it is then a line of its own right under the row, whole (it wraps)
function giveLine(row) {
  const g = row && row.querySelector ? row.querySelector('.give') : null;
  if (!g || !(overflowingX(g) || overflowingX(row)) || !row.parentNode) return;
  g.remove();
  row.parentNode.insertBefore(para(g.dataset.own, 's-give'), row.nextSibling || null);
}

// The carousel's order beside the rail: too wide (6-4's mixed carousel, 虚空之杖 › 朔极之矛 › 无用大棒, was cut at every
// strip size), its last items go whole, 「+N」 in their place with their names in its tooltip; the first stays, and
// keeps its icon alone where even its name does not fit. Never a name cut. Run once 给 … and the readings' note have
// taken a line of their own if they had no room (giveLine, readingsNote).
function capCarousel(row) {
  const kids = () => Array.from((row && row.children) || []);
  const items = kids().filter((c) => c.dataset && c.dataset.ci !== undefined);
  if (!items.length) return;
  const cut = () => overflowingX(row) || kids().some(overflowingX);
  const n = 1 + Math.max(...items.map((c) => Number(c.dataset.ci)));
  const gone = [];
  let more = null;
  for (let k = n - 1; k >= 1 && cut(); k -= 1) {
    const mine = items.filter((c) => c.dataset.ci === String(k));
    const nm = mine.find((c) => c.classList.contains('nm'));
    gone.unshift(nm ? nm.textContent : '');
    mine.forEach((c) => c.remove());
    if (!more) {
      more = el('span', 'more-n', '');
      const last = items.filter((c) => Number(c.dataset.ci) < k).pop();
      row.insertBefore(more, (last && last.nextSibling) || null);
    }
    more.textContent = '+' + gone.length;
    more.title = '后面还有：' + gone.join('、');
  }
  if (cut()) {  // the first item's name is too long for the row on its own: its icon (the name in its tooltip)
    const nm = items.find((c) => c.dataset.ci === '0' && c.classList.contains('nm'));
    if (nm) nm.remove();
  }
}

function carryRows(st, card) {
  const live = T.view.carries || {};
  return (card.carries || []).slice(0, 2).map((c) => {
    const lv = live[c.id] || {};
    const held = new Set(lv.held || []);
    const r = sRow('主C', face(c.id, c.name, { cost: c.cost, size: 20 }), el('span', 'cn', c.name));
    // the build in the order it is made, a utility fill's item marked and its tag after it (card.js shownItems: the
    // hand's in a game; Ray 2026-12-05 副C、副T 的第一件就是功能装)
    const items = shownItems(card, { live: true, view: T.view }, c.id, c.items);
    items.forEach((i) => r.appendChild(ico('items', i.id, i.name, { size: 20, title: i.name + fillTip(i),
      cls: (lv.next && lv.next.item === i.id ? 'next' : (i.fill ? 'fill' : i.core ? 'core' : '')) + (held.has(i.id) ? ' held' : '') })));
    items.filter((i) => i.fill).forEach((i) => r.appendChild(chip(i.fill.tag, 'mini fill', i.fill.text)));
    if (lv.next && !items.some((i) => i.id === lv.next.item)) {
      add(r, el('span', 'green-t', '先做'), ico('items', lv.next.item, lv.next.name, { size: 20, cls: 'next' }));
    }
    return r;
  });
}

function tempoText(card) {
  const tp = card.tempo || {};
  const tv = T.view.tempo || {};
  const bits = [];
  if (smallScreen) {
    if (tp.roll_level) bits.push((tp.roll_stage ? tp.roll_stage + ' ' : '') + tp.roll_level + '级D');
    if (isNum(tv.level)) bits.push('现' + tv.level + '级' + (tv.pace ? ' ' + tv.pace : ''));
    return bits.join(' · ');
  }
  if (tp.roll_level) bits.push(tp.roll_level + ' 级 D' + (tp.roll_stage ? '（' + tp.roll_stage + '）' : ''));
  if (isNum(tv.level)) bits.push('现在 ' + tv.level + ' 级' + (tv.pace ? '，' + tv.pace : ''));
  return bits.join(' · ');
}

// the picked augments' tasks (view.quests): the first one - its name and how far it is (or that it cannot be seen) -
// and +N for the rest, every one in the tooltip with the game's own sentence; gone once done / met this round
function questRow() {
  const qs = T.view.quests || [];
  if (!qs.length) return null;
  const q = qs[0];
  const r = sRow('任务', line(q.name + '：' + q.progress + (qs.length > 1 ? '　+' + (qs.length - 1) : ''), 'cn ' + (q.status === 'unknown' ? 'soft' : 'orange-t')));
  r.classList.add('s-quest');
  r.title = qs.map((x) => x.name + '：' + x.text + '\n   ' + x.progress).join('\n');
  return r;
}

// the carousel's kind and where it was told from, and what the screen read on it (cloudpeak/carousel.py; card.js
// carouselKind): 「2-4 选秀是散件（读屏） · 台上：暴风大剑×2 锁子甲 …」
function carouselSub(st) {
  const c = (st.items || {}).carousel || {};
  const kind = carouselKind(c);
  const on = Array.isArray(c.offered) ? c.offered : null;
  if (!kind && !(on && on.length)) return null;
  const parts = [kind || ((c.stage ? c.stage + ' ' : '') + '选秀')];
  if (on && on.length) parts.push('台上：' + on.slice(0, 4).map((o) => o.name + (o.count > 1 ? '×' + o.count : '')).join(' ') + (on.length > 4 ? ' …' : ''));
  const sub = el('div', 's-sub ell s-car', parts.join(' · '));
  sub.title = parts[0] + (on && on.length ? '\n台上读到：' + on.map((o) => o.name + '×' + o.count).join('、') : '');
  return sub;
}

// 对手 (view.nextfoe): the next fight in one line - who (with their chance while it is not certain) and the odds' tier
// in words, coloured (no percentage for winning)
function foeRow() {
  const nf = T.view.nextfoe;
  const cs = ((nf || {}).candidates || []).filter((c) => c && c.name);
  if (!nf || !cs.length || nf.state === 'out' || nf.state === 'unknown') return null;
  const one = nf.state === 'certain';
  const text = one ? (nf.short || '对 ' + cs[0].name)
    : '下一场 ' + cs.slice(0, 2).map((c) => c.name + (c.share ? ' ' + c.share : '')).join(' · ') + (cs.length > 2 ? '…' : '') +
      (nf.win && nf.win.text ? ' ' + nf.win.text : '');
  const tier = (one ? cs[0].tier : (nf.win || {}).tier) || 'even';
  const r = sRow('对手', line(text, 'cn foe t-' + tier));
  r.classList.add('s-foe');
  r.title = [nf.text, ...cs.map((c) => c.name + (c.share ? ' ' + c.share : '') + (c.tier_text ? '：' + c.tier_text : '') + (c.why ? '（' + c.why + '）' : ''))]
    .filter(Boolean).join('\n');
  return r;
}

function planningStrip(st, root, phase, boxes) {
  giveLine(root.appendChild(callRow(st, phase)));
  const car = phase === 'carousel' ? carouselSub(st) : null;
  if (car) root.appendChild(car);
  const quest = questRow();  // under the call and its small print, over the card
  const short = ((T.view.call || {}).short || []).filter((x) => x && x.text);
  let sub = null;
  if (short.length) {  // the losses left in red (the server's tone): it decides whether to roll now
    sub = el('div', 's-sub ell');
    sub.title = short.map((x) => x.text).join(' · ');
    short.forEach((x, i) => add(sub, i ? ' · ' : '', el('span', x.tone ? x.tone + '-t' : '', x.text)));
  }
  if (sub) root.appendChild(sub);
  if (quest) root.appendChild(quest);
  const card = st.compcard && !st.compcard.error ? st.compcard : null;
  const steps = [];
  let status = null;  // the line about the target: retained on a small screen
  let dRow = null;
  if (card) {
    const rows = carryRows(st, card);
    const stop = T.view.stop;
    // the strip's short form (张 left out: 差 8 is copies), the full view says it in words
    if (stop && stop.go.length) {
      const orders = stop.go.map((r) => r.name + ' ' + r.star + (smallScreen ? '★' : '★ ') +
        (r.maybe ? '可能够了' : (smallScreen ? '差' : '差 ') + span(r.missing[0], r.missing[1])));
      // Wrap between units, never between a name and how many more copies it needs.
      dRow = sRow('D', smallScreen ? add(el('div', 's-orders orange-t'), orders.map((s) => el('span', '', s))) : line(orders.join(' · '), 'orange-t'));
    } else if (stop && stop.stop && !stop.idle) dRow = sRow('D', el('span', 'green-t', '可以停 D'));
    const tt = tempoText(card);
    const tRow = tt ? sRow('节奏', line(tt, 's-tempo')) : null;
    const gRow = gearRow();
    const fRow = foeRow();
    status = statusRow();
    const t = st.target && st.target.found ? st.target : null;
    const node = renderCard({ state: st, view: T.view, size: 's', live: true, key: t ? t.key : card.key, target: t,
      rows: rows.concat([dRow, gRow, tRow, fRow, status]).filter(Boolean) }, card);
    root.appendChild(node);
    boxes.push(...node.boxes);
    if (gRow) steps.push(() => gRow.remove());  // the first to go: the full view's 装备 block has every line
    steps.push(() => node.classList.add('no-unplaced'));
    if (rows[1]) steps.push(() => rows[1].remove());
    if (tRow) steps.push(() => tRow.remove());
    if (fRow) steps.push(() => fRow.remove());
  }
  if (phase !== 'carousel') {  // no shop at the carousel
    const buy = el('div', 's-buy');
    root.appendChild(buy);
    drawBuy(buy, {});
    // too wide: the hits lose their notes, then the hits beyond two / one become "+N" (the names in its
    // tooltip), then the swaps keep their portraits only - 换下 / 换上 always stay in view
    buy.fitSteps = [{ notes: false }, { notes: false, max: 2 }, { notes: false, max: 1 }, { notes: false, max: 1, swapNames: false }]
      .map((o) => () => drawBuy(buy, o));
    boxes.buy = buy;
  }
  if (sub) steps.push(() => sub.remove());
  if (car) steps.push(() => car.remove());
  if (status && !smallScreen) steps.push(() => status.remove());  // after the small print
  if (quest) steps.push(() => quest.remove());  // the task last: it is what the player forgets
  // A long full-width note (or a carousel with an item and a holder) may leave no room for a whole
  // board on a small screen. Keep the comp's name, the line about the target and the first carry.
  if (smallScreen && card) steps.push(() => root.classList.add('no-board'));
  if (smallScreen && dRow) steps.push(() => dRow.remove());
  return steps;
}

// what to do with my items first (view.actions_gear.first: 做 X（A+B）给 Y / X：在甲身上 → 乙 / X：计划里没人用), every line
// in its tooltip; only while there is one
function gearRow() {
  const g = T.view.actions_gear;
  if (!g || !g.first) return null;
  // the first line whole, in two lines at most (its short form when it has one); a utility item's group, a leftover's
  // reason in a word, as on the full view's 装备 block
  const f = g.first_line || {};
  const r = sRow('装备', para(f.short || g.first, 'cn s-gear-t'));
  if (f.priority === 'wound') r.appendChild(chip('先做', 'mini gold', '阵容里没有自带重伤的弈子：重伤装最先做，在主C 的装备之前'));
  if (f.utility) r.appendChild(chip(f.utility, 'mini'));
  if (f.same_kind) r.appendChild(chip('同类已有', 'mini'));
  if (f.on_filler) r.appendChild(chip('挂件上', 'mini'));
  r.classList.add('s-gear');
  r.title = (g.lines || []).map((x) => x.text).join('；') || g.first;
  return r;
}

// the line about the target in a few words (view.status.short: 方向未定 / 刚换目标 / X 那套更合 · 再 n 回合换 / 和 X 那套
// 差不多, 同主C 另一配法 for X's when it has the target's main carry), the whole line in its tooltip; the comp it points
// at is the one 换一套 locks first
// No comp locked or pinned yet (view.choice) and nothing said about the target (statusRow): the strip has no room for the
// full view's three cards, so it keeps the suggestion's board and this row (阵容) names the three by their tier letter
// and main carry - 未锁定：A 阿狸｜S 玛尔扎哈｜D 拉露恩 (with each comp's name, 1 A·心之钢·阿狸｜…, it was cut at 980 x 438
// and 490 x 219 on the live server's data) - each one's reasons in the tooltip; too wide, its last entries go, whole
// (fitSteps, run by renderStrip: the first stays). The rail's 锁定 locks the first (the board on show), 换一套 the
// second, again the third.
function choiceRow() {
  const ch = T.view.choice;
  if (!ch || !(ch.comps || []).length) return null;
  // a comp without a main carry: its name past the trait (its carries)
  const short = (n) => { const parts = String(n || '').split(/\s*·\s*/).filter(Boolean); return parts.length > 1 ? parts.slice(1).join('·') : parts[0] || ''; };
  const entry = (c) => [(c.tier || {}).tier, c.carry_name || short(c.name)].filter(Boolean).join(' ');  // S 级优先
  const text = (n) => '未锁定：' + ch.comps.slice(0, n).map(entry).join('｜');
  const t = line(text(ch.comps.length), 'cn gold-t');
  const r = sRow('阵容', t);  // a label of two, as the rows'
  r.fitBox = t;
  r.fitSteps = ch.comps.slice(1).map((_, i) => () => { t.textContent = text(ch.comps.length - 1 - i); });
  r.classList.add('s-status', 's-choice');
  r.title = ch.comps.map((c, i) => (i + 1) + '. ' + spaced(c.name) + (c.suggested ? '（推荐：棋盘画的是它）' : '') + '\n   ' +
    ((c.reasons || {}).good || []).concat((c.reasons || {}).bad || []).map((x) => x.text).join('；')).join('\n') +
    '\n「锁定」锁第 1 套；「换一套」锁第 2 套，再按一下锁第 3 套';
  return r;
}

// The line about the target wins over the pick of three's row when it says something of the target - 刚换目标 / X 那套更合
// / 和 X 那套差不多 (view.status.short, the target not provisional); 方向未定 is what the pick's row says, naming the three
function statusRow() {
  const s = T.view.status;
  const says = !!(s && s.short && s.standing !== 'open');
  const pick = says ? null : choiceRow();
  if (pick) return pick;
  if (!s || !s.short) return null;
  const r = sRow('目标', line(s.short, 'cn ' + (s.standing === 'behind' ? 'orange-t' : 'soft')));
  // what fixes the target (海克斯定死 / 城邦定死: comps.fixed_reasons), after its line
  const fx = (((T.state || {}).target || {}).fixed || []).find((f) => f && (f.kind === 'augment' || f.kind === 'encounter'));
  if (fx) r.appendChild(el('span', 'gold-t s-fix', fx.text));
  r.classList.add('s-status');
  r.title = (s.text || s.short) + (fx ? '\n' + fx.text : '');
  return r;
}

// the buy / swap row: what to buy in the shop (the card's units there), whom to bench and to field;
// o = {notes (the hit's star note, default on), max (hits shown, the rest as +N), swapNames (default on)}
function drawBuy(buy, o) {
  clear(buy);
  const b = T.view.buy || {};
  const hits = b.hits || [];
  buy.appendChild(el('span', 'k', '买'));
  if (hits.length) {
    const n = isNum(o.max) ? Math.min(o.max, hits.length) : hits.length;
    hits.slice(0, n).forEach((x) => add(buy, face(x.id, x.name, { size: 24, cls: 'hit' }), el('b', x.kind === 'completes' ? 'gold-t' : 'blue-t', x.name),
      x.text && o.notes !== false ? el('span', 'soft', x.text) : null));
    if (n < hits.length) {
      const more = el('span', 'more-n', '+' + (hits.length - n));
      more.title = hits.slice(n).map((x) => x.name).join('、');
      buy.appendChild(more);
    }
  } else {
    buy.appendChild(el('span', 'muted', (T.view.shop || []).length ? '商店里没有阵容卡上的棋子' : '没读到商店'));
  }
  // a unit maybe sold already (view.buy up[].unsure: the gold's rise matches its sale) gets a "?" and says so in its tooltip
  const who = (u) => {
    const f = o.swapNames === false ? add(el('span', 'fn'), face(u.id, u.name, { size: 22 }), u.unsure ? el('span', 'orange-t', '?') : null)
      : faceName(u.id, u.name + (u.unsure ? '?' : ''), { size: 22 });
    if (u.unsure) f.title = u.name + '：可能已经卖了（金币涨的数对得上它的卖价）';
    return f;
  };
  if ((b.down || []).length) add(buy, el('span', 'k sep', '换下'), b.down.slice(0, 2).map(who));
  if ((b.up || []).length) add(buy, el('span', 'k sep', '换上'), b.up.slice(0, 2).map(who));
}

function offerStrip(st, root, boxes) {
  const vo = T.view.offer || {};
  const hd = vo.head || {};
  const cards = vo.cards || {};
  const top = cards[String(hd.slot)] || {};
  root.appendChild(add(el('div', 's-pick'), el('span', 'verb tone-level', '选 ' + (SLOT3[hd.slot] || '?')),
    top.id ? augTile(top.id, top.name, top.tier, 'ico s26') : null, line(hd.name || '还没打分', 'nm' + tierText(top.tier)),
    top.letter ? el('span', 'letter l-' + String(top.letter).replace(/[^A-Za-z]/g, ''), top.letter) : null,
    top.cls && top.cls.name ? chip(top.cls.name, 'mini ' + ({ tempo: 'orange', greed: 'green', econ: 'gold' }[top.cls.class] || 'blue')) : null));
  const why = [hd.reason, hd.close ? '（和「' + hd.close + '」很接近）' : ''].filter(Boolean).join('');
  const sub = why ? line(why, 's-sub') : null;
  if (sub) root.appendChild(sub);
  const slots = el('div', 's-slots');
  ((st.offer || {}).options || []).forEach((o) => {
    const c = cards[String(o.slot)] || {};
    const s = el('div', 's-slot' + (c.pick ? ' top' : ''));
    // the augment's tier (silver / gold / prismatic, view.offer.cards[].tier): its icon's ring and its name's colour, as on the full view
    s.appendChild(add(el('div', 'h'), el('span', 'muted', SLOT3[o.slot] || ''), o.recognized === false ? null : augTile(o.id, o.name, c.tier, 'ico s20'),
      line(o.recognized === false ? '未识别' : o.name, 'nm' + tierText(c.tier)), c.letter ? el('span', 'lt l-' + String(c.letter).replace(/[^A-Za-z]/g, ''), c.letter) : null));
    const r = c.reroll || {};
    const bits = [c.pick ? '首选' : null, r.verdict || null, r.advice === 'free' && isNum(r.p) ? r.p + '% 刷出更好' : null].filter(Boolean);
    s.appendChild(line(bits.join(' · ') || ' ', 'r rr-' + (r.advice || 'none')));
    slots.appendChild(s);
  });
  root.appendChild(slots);
  const steps = [];
  const card = st.compcard && !st.compcard.error ? st.compcard : null;
  if (card) {
    const offered = new Set(((st.offer || {}).options || []).map((x) => x.id));
    const ar = sRow('推荐');
    (card.augments || []).slice(0, 4).forEach((a) => {
      const t = augTile(a.id, a.name, a.rarity, 'ico s20');
      if (offered.has(a.id)) t.classList.add('core');  // in this offer
      ar.appendChild(t);
    });
    const hit = (card.augments || []).some((a) => offered.has(a.id));
    ar.appendChild(el('span', hit ? 'gold-t' : 'muted', hit ? '这次出了' : '这次都没出'));
    // the main carries' portraits, and the tempo on a row of its own (beside the portraits it was cut: 6 级 D（3-2） · 现在
    // 8 级，比计… at 980 x 438 and 490 x 219); it wraps, and the fold takes it before the card
    const cr = sRow('主C', (card.carries || []).slice(0, 3).map((c) => face(c.id, c.name, { cost: c.cost, size: 20 })));
    const tt = tempoText(card);
    const tr = tt ? sRow('节奏', para(tt, 'muted')) : null;
    const t = st.target && st.target.found ? st.target : null;
    const node = renderCard({ state: st, view: T.view, size: 's', live: true, key: t ? t.key : card.key, target: t, rows: [ar, cr, tr].filter(Boolean) }, card);
    node.classList.add('compact');
    root.appendChild(node);
    boxes.push(...node.boxes);
    steps.push(() => node.classList.add('no-unplaced'));
    if (tr) steps.push(() => tr.remove());
    if (smallScreen) {
      steps.push(() => root.classList.add('no-board'));
      steps.push(() => cr.remove(), () => ar.remove());
    } else steps.push(() => node.remove());
  }
  const s = T.view.strength;
  const per = vo.per_slot;
  const foot = el('div', 's-foot');
  if (s && s.text) foot.appendChild(line(s.text, s.state === 'danger' ? 'red-t' : 'soft'));
  if (isNum(per)) foot.appendChild(el('span', 'muted nowrap', '· 每格 ' + per + ' 次刷新'));
  if (foot.firstChild) root.appendChild(foot);
  if (sub) steps.push(() => sub.remove());
  return steps;
}

// ---- reading health: a screen reading this game has not given (view.readings, from live's ReadingHealth) is
// named ("读不到：等级") at the right end of the strip's first row, in the round it shows, instead of leaving an
// empty call unexplained. The note is never cut. Beside the rail that row is 371 px of the strip's 560, so the
// note takes the longest of its forms (view.readings.lines: a name fewer each time with the count, then the count
// alone) under which nothing in the row is cut; when no form does that it keeps the shortest and the row's own
// text gives way (the note does not shrink, strip.css); and in a row with no room even for that (the carousel's
// order beside the rail) it is a line of its own under the row, at full length - the fold makes the room.
function readingsNote(root) {
  const r = T.view.readings;
  if (!r || !r.line) return;
  const n = line(r.line, 's-read');
  n.title = r.title || r.line;
  const row = root.querySelector('.s-call') || root.querySelector('.s-pick') || root;
  row.appendChild(n);
  row.classList.add('has-read');
  const cut = () => overflowingX(row) || Array.from(row.children).some(overflowingX);
  const shorter = (r.lines || []).slice(1);
  for (let i = 0; i < shorter.length && cut(); i += 1) n.textContent = shorter[i];
  if (row !== root && row.parentNode && (overflowingX(n) || overflowingX(row) || (smallScreen && cut()))) {
    row.classList.remove('has-read');
    n.textContent = r.line;
    n.classList.add('own');
    row.parentNode.insertBefore(n, row.nextSibling || null);
  }
}
// ---- end of reading health

// ------------------------------------------------------------ the strip window: the design scaled to it

// The strip window (cloudpeak/stripwin.py) opens /strip?fit=1 and sizes itself to the keep-out zone of the game
// window, in physical px: 980 x 438 on a 4K game, 490 x 219 on a 1080p one, at any display scaling. The page lays
// the strip out at its design size and scales the frame to the window (a transform: the layout, the 12px minimum
// text and the fold all stay in design px). Below 1080p the same frame carries fewer, larger lines. A window of another
// shape keeps the scale that fits both ways and gets the extra room. Without fit=1 (a browser tab, a strip
// placed by hand in config.yaml) nothing is scaled.
const DESIGN_W = 560;
const DESIGN_H = 250;
const QUERY = (() => { try { return new URLSearchParams(location.search); } catch (e) { return { get: () => null }; } })();
const FIT = QUERY.get('fit') === '1';
let smallScreen = false;

function stripScale(w, h) { return Math.min(w / DESIGN_W, h / DESIGN_H); }

function layoutStrip() {
  if (!FIT || typeof window === 'undefined' || !isNum(window.innerWidth) || !(window.innerWidth > 0 && window.innerHeight > 0)) return 1;
  const frame = $('strip-frame');
  const k = stripScale(window.innerWidth, window.innerHeight);
  // CSS px alone mistake a 1080p game at 200% for a tiny screen. Allow for a DIP of rounding on each
  // edge of the 490 x 219 physical px window. Re-measure the rail too: its buttons change size.
  smallScreen = k * (window.devicePixelRatio || 1) < 0.86;
  frame.classList.toggle('small-screen', smallScreen);
  frame.style.width = (window.innerWidth / k) + 'px';
  frame.style.height = (window.innerHeight / k) + 'px';
  frame.style.transform = 'scale(' + k + ')';
  return k;
}

if (FIT) {
  document.documentElement.classList.add('fit');
  window.addEventListener('resize', () => { layoutStrip(); stripMemo = ''; railMemo = ''; redraw(); });  // the fold is per size
}

let stripMemo = '';

function renderStrip(st) {
  const phase = phaseOf(st);
  const stale = staleReason(st);
  const key = JSON.stringify([drawKey(st), stale, T.iconsKey]);
  if (key === stripMemo) return;
  stripMemo = key;
  const root = $('strip');
  clear(root);
  root.className = 'strip p-' + phase + (stale ? ' stale' : '');
  if (!inGame(phase)) {
    const idle = root.appendChild(el('div', 's-idle muted', phase === 'out' ? '已出局：这局不再给建议' : '不在对局中'));
    if (phase === 'none') readingsNote(idle);  // a game on screen that the client log does not name: 读不到：客户端日志
    return;
  }
  if (stale) root.appendChild(line(stale, 's-stale'));
  const boxes = [root];
  const steps = phase === 'offer' && ((st.offer || {}).options || []).length ? offerStrip(st, root, boxes) : planningStrip(st, root, phase, boxes);
  markLock(st);  // a long name may wrap beside the chip on a small screen: include it in the fold
  if (!stale) readingsNote(root);  // (a stale screen is the bigger news, and its line hides the first row)
  giveLine(root.querySelector('.s-call'));  // the note took the room 给 … had in the row: 给 … goes under it
  capCarousel(root.querySelector('.s-call'));  // what is left of the row: the carousel's items that fit, whole, then +N
  fit(boxes, steps);
  const pick = root.querySelector('.s-choice');
  if (pick && pick.fitSteps) fitX(pick.fitBox, pick.fitSteps);  // the pick of three's row: its last entries go, whole
  if (boxes.buy) fitX(boxes.buy, boxes.buy.fitSteps);  // the buy row's width: notes, then +N
}

// ------------------------------------------------------------ the rail: the strip's controls

// Lock / unlock the target and "the next comp" in the strip's top right corner, for a player with one screen (the
// full view has the same and more). The server does the action (POST /api/strip/act, cloudpeak/stripctl.py) and the
// strip redraws from the state stream.
// - In a browser tab the buttons are clicked like any button.
// - In the strip window (win=1) the page gets no input at all: a click never takes the focus from the game,
//   it lands on our own host window (cloudpeak/stripwin.py), which hands the point to the server. For that
//   the page tells the server where its controls are (reportControls), as fractions of its window. There the
//   rail also has 收起 / 展开 (the window collapsed to that control: state.strip_ui.collapsed).
// rail=0 (the window's clicks go through to the game, or the controls are switched off): no rail.
const RAIL = QUERY.get('rail') !== '0';
const HOSTED = QUERY.get('win') === '1';
// The controls are reported again this often, changed or not: a panel restarted since has forgotten them, and a
// click on the strip does nothing until it knows them again. As often as the state stream's own ping (server.py
// PING_S, 15 s), by which this page notices a restarted panel anyway.
const REPORT_EVERY_MS = 15000;
let railMemo = '';
let reportMemo = '';
let reportAt = 0;

function stripAct(action, key) {
  return postJSON('/api/strip/act', key ? { action, key } : { action }).catch(() => null);  // the stale bar shows a lost connection
}

// one control: id = the action (the server does what the control under a click says), key = the comp it locks
function railBtn(id, label, cls, title, key) {
  const b = el('button', 's-ctl' + (cls ? ' ' + cls : ''), label);
  b.type = 'button';
  b.title = title;
  b.dataset.ctl = id;
  if (key) b.dataset.key = key;
  b.addEventListener('click', () => stripAct(id, key));
  return b;
}

function railOff(label, title) {
  const s = el('span', 's-ctl off', label);
  s.title = title;
  return s;
}

// In the strip window the rail ends with 收起: the window is cut down to that one control (the page keeps its size
// and goes on drawing behind it), which then reads 展开 - red while the data is stale, orange with a dot while a screen
// reading is missing (the note 读不到：X the strip would show, in its tooltip): the only signs left of them.
function drawRail(st, phase, stale) {
  const t = st.target && st.target.found ? st.target : null;
  const game = RAIL && inGame(phase);
  const win = RAIL && HOSTED;
  const collapsed = win && !!(st.strip_ui && st.strip_ui.collapsed);
  const r = T.view.readings || {};
  const unread = (inGame(phase) || phase === 'none') && r.line ? r : null;  // where the strip shows the note (readingsNote)
  const key = JSON.stringify([game, win, collapsed, collapsed && stale, collapsed && unread && [unread.line, unread.title],
    t && t.key, t && t.lock, t ? (t.alternatives || []).map((a) => a.key) : null]);
  if (key === railMemo) return;
  railMemo = key;
  const rail = $('strip-rail');
  clear(rail);
  $('strip-frame').classList.toggle('no-rail', !(game || win));
  if (game) {
    if (!t) rail.appendChild(railOff('锁定', '还没有目标阵容'));
    else if (t.lock === 'game') rail.appendChild(railBtn('unlock', '解锁', 'on', '本局已锁定这套：点一下解锁，回到自动建议（赛前置顶不变）'));
    else rail.appendChild(railBtn('lock', '锁定', '', '本局锁定这套为目标，不再自动换；下一局自动解除，赛前置顶不变', t.key));
    if (t && (t.alternatives || []).length) rail.appendChild(railBtn('next', '换一套', '', '锁定下一套备选：目标 → 备选 1 → 备选 2 → 回到目标'));
    else rail.appendChild(railOff('换一套', '没有备选阵容'));
  }
  if (win) {
    const shut = stale ? ['warn', stale] : unread ? ['read', (unread.title || unread.line) + '\n游戏条已收起：点一下展开'] : ['on', '游戏条已收起：点一下展开'];
    rail.appendChild(collapsed ? railBtn('show', '展开', shut[0], shut[1]) : railBtn('hide', '收起', '', '收起游戏条，只留下这个按钮；再点一下展开'));
  }
  if (!rail.firstChild) return;
  // the strip's first line ends 6px before the rail (strip.css; the strip's own border and padding are 11px of the
  // rail's width); offsetWidth is in design px, whatever the frame's scale
  if (isNum(rail.offsetWidth) && rail.offsetWidth > 0) $('strip-frame').style.setProperty('--rail-w', (rail.offsetWidth - 5) + 'px');
}

// the target's state on its card (the lock is made here now): 本局锁定 / 赛前置顶; a suggestion has no chip
function markLock(st) {
  const t = st.target && st.target.found ? st.target : null;
  const name = $('strip').querySelector('.s-name');
  if (!name || !t || !t.pinned || name.querySelector('.chip')) return;
  name.appendChild(lockChip(t));
}

// where the controls are, as fractions of the window: only the strip window's page says so (a tab's layout is its own)
function reportControls() {
  if (!HOSTED || typeof window === 'undefined' || !(window.innerWidth > 0 && window.innerHeight > 0)) return;
  const w = window.innerWidth;
  const h = window.innerHeight;
  const frac = (v) => Math.round(v * 10000) / 10000;
  const controls = Array.from($('strip-rail').querySelectorAll('button')).map((b) => {
    const r = b.getBoundingClientRect();  // on screen: after the frame's scale
    const c = { id: b.dataset.ctl, rect: [frac(r.left / w), frac(r.top / h), frac(r.right / w), frac(r.bottom / h)] };
    if (b.dataset.key) c.key = b.dataset.key;
    return c;
  }).filter((c) => c.rect[2] > c.rect[0] && c.rect[3] > c.rect[1]);  // a rail that is not shown has no size
  const body = { controls };
  const memo = JSON.stringify(body);
  if (memo === reportMemo && Date.now() - reportAt < REPORT_EVERY_MS) return;
  reportMemo = memo;
  reportAt = Date.now();
  postJSON('/api/strip/controls', body).catch(() => { reportMemo = ''; });
}

function renderAll(st) {
  drawRail(st, phaseOf(st), staleReason(st));  // before the strip: its first line ends where the rail starts
  renderStrip(st);
  reportControls();
}

layoutStrip();
start(renderAll);
