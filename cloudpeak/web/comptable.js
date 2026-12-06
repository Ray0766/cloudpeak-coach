'use strict';

// 阵容表 over a game page: the nav's 阵容表 (or the / key) during a game opens the comps table of the 阵容表 page (home.js:
// the comps by tier as square carry portraits, the 1-5 cost tabs, 按统计 / 专家梯度, the search box) as a layer over the game
// page, which stays one screen under it; Esc, 关闭 or a click beside it closes it. The portraits of the target and its
// alternatives carry 目标 / 备选. A portrait closes the layer and shows that comp's card in the middle column (app.js showCard:
// blue frame, 锁定这套 / 回到目标 on its head, and the line 这局：... of state.fit under it); no portrait locks or pins, so the
// page keeps at most three lock buttons. Out of a game the / key opens the 阵容表 page (#comps).

const CT = { ov: null, body: null, open: false };

// the key a comp is locked by: a candidate's key (blitz:<id>, metatft:<id>), a TFT Academy comp's academy:<id> (its card's)
function ctLockKey(c) { return c.source === 'blitz' || c.source === 'metatft' ? c.key : (c.card || c.key); }

// a portrait: its card in the middle column (a page open in place of the game view goes first)
function ctPick(c) {
  closeCompTable();
  if (navHash()) leavePage();
  if (typeof showCard === 'function') showCard(c.card || c.key, c.name, ctLockKey(c));
}

function openCompTable() {
  if (!CT.ov) {
    const ov = el('div', 'ct-ov');
    ov.hidden = true;
    ov.setAttribute('role', 'dialog');
    ov.setAttribute('aria-label', '阵容表');
    ov.addEventListener('click', (ev) => { if (ev && ev.target === ov) closeCompTable(); });
    const box = el('div', 'ct-box home');  // the home page's styles (home.css is scoped to .home)
    const head = add(el('div', 'ct-head'), el('span', 'ct-title', '阵容表'),
      el('span', 'ct-sub', '按评级排；点头像在中间看阵容卡，卡头可以锁定这套'), el('span', 'grow'), btn('关闭', 'app-btn ghost ct-close', closeCompTable, '关闭（Esc）'));
    CT.body = el('div', 'ct-body');
    add(box, head, CT.body);
    ov.appendChild(box);
    document.body.appendChild(ov);
    CT.ov = ov;
  }
  CT.open = true;
  CT.ov.hidden = false;
  CT.ov.classList.add('open');
  clear(CT.body);
  if (typeof renderHome === 'function' && typeof renderHome.compsTable === 'function') renderHome.compsTable(CT.body, ctPick);
}

function closeCompTable() {
  if (!CT.ov) return;
  CT.open = false;
  CT.ov.hidden = true;
  CT.ov.classList.remove('open');
}

function ctTyping(t) {
  if (!t || !t.tagName) return false;
  const tag = String(t.tagName).toUpperCase();
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT' || !!t.isContentEditable;
}

if (typeof document !== 'undefined' && document.addEventListener) {
  document.addEventListener('keydown', (ev) => {
    if (!ev) return;
    if (ev.key === 'Escape' && CT.open) { closeCompTable(); return; }
    // the / key, not in a field nor with a modifier: in a game the layer, out of one the page
    if (ev.key !== '/' || CT.open || ev.ctrlKey || ev.metaKey || ev.altKey || ctTyping(ev.target)) return;
    if (typeof ev.preventDefault === 'function') ev.preventDefault();
    if (navInGame()) openCompTable();
    else if (typeof window !== 'undefined' && window.location) window.location.hash = '#comps';
  });
}
