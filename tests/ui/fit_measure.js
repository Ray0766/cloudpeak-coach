// Loads the panel's pages in headless Edge (Chrome DevTools Protocol over the browser's own WebSocket, no
// packages) at each viewport size and state, measures what does not fit, and saves a screenshot of each.
// Usage: node fit_measure.js <job.json>; job = {edge, base, out, sizes: [[w, h, scale]], runs: [{page, state, name?, act?}]}.
// Before each run it asks the fit server (fit_check.py) to publish the state: POST <base>/__fit/show?name=.
// A page may carry a hash (the home page's lists: /#comps; the content pages: /#/comps); an act (ACTS) is done
// once the page is drawn (the home page's card over the page, from a pinned comp or from the 阵容表 page; the 阵容表's layer
// over a game page; a content page's comp opened on a tab, a unit opened) and the page is measured once that is drawn.
// Prints one JSON line: {results: [{size, page, state, png, report}]}.
// The report (see MEASURE): horizontal page overflow; boxes whose content is cut by their overflow
// (hidden / clip) - a one-line ellipsis on a name with its full text in a tooltip excepted, and so is an augment's
// description the one-screen fold clamps to 2 / 1 lines (the offer page's .desc-2 / .desc-1) when its tooltip holds
// the whole text (the lead session's rule, 2026-12-06: a fold counts as whole only if a hover shows all of it); elements
// left / right / above / below the page; text under 12px (an SVG's text at its drawn size); and what one voice needs
// (fit_check.py voice): the bottom of the first alternative's row on the page (altFirst; during the pick of three, which
// has the alternatives in its place, the bottom of the first alternative's card there), the lock buttons on show
// (locks), the game page's nav on the top bar's line and on one line (topNav), the strip's line about the target and
// whether its text is cut (stripStatus); what the one-screen fold
// folded to its title row (folded: name=title) and which of its other steps it took (foldSteps); a page that did not
// draw its state (stuck) or still says 连接中… (connecting), and what its scripts threw or logged as errors (jsErrors).
'use strict';

const fs = require('fs');
const path = require('path');
const { sleep, launch, shutdown, CDP } = require('./edge_cdp');

const job = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));

// the names / labels a one-line ellipsis may cut (their full text is in the tooltip; the pick's augment on the strip only
// beside the slot it names, see slotSaid)
const NAME_SEL = ['.cc-name', '.alt-name', '.crow .nm', '.slot .nm', 'table.opp td.nm > .ell', 'table.opp .comp', 'table.opp td.cp > .ell',
  '.f9-comp .ell', '.fn-name', '.face-name', '.s-name .ell', '.s-slot .nm', '.s-pick .nm', '.pick-name',
  '.alt-more', '.f9-more', '.ic-name', '.ic-more', '.s-row .cn', '.h-tile-name', '.h-hot-name', '.rev-u-name', '.cc-trait-name', '.pg-u-name', '.pg-uname b', '.pg-uname span',
  '.cc-rad-uname', '.cc-rad-iname', '.pg-sp-name'].join(',');
// the augment descriptions the offer page's fold clamps to 2 / 1 lines (app.js offerLeft): whole in their tooltip
const CLAMP_SEL = ['.acard.desc-2 > .desc', '.acard.desc-1 > .desc'].join(',');


// a content page's first comp opened on one of its tabs (the tabs come with the comp's data)
function compTab(tab) {
  return {
    run: `(async () => {
      const chev = document.querySelector('.pg-comp .pg-chev');
      if (!chev) return false;
      chev.click();
      for (let i = 0; i < 80 && !document.querySelector('.pg-cdetail .app-tabs'); i += 1) await new Promise((r) => setTimeout(r, 100));
      const b = document.querySelector('.pg-cdetail .app-tabs button[data-tab="${tab}"]');
      if (b) b.click();
      return !!b;
    })()`,
    ready: `!!document.querySelector('.pg-cdetail .pg-table, .pg-cdetail .pg-msg.error')`,
  };
}

// what a run does once the page is drawn, and when that is drawn
const typeIn = (sel, text) => `(() => { const i = document.querySelector(${JSON.stringify(sel)}); if (!i) return false; i.focus();
  i.value = ${JSON.stringify(text)}; i.dispatchEvent(new Event('input')); return true; })()`;
// 阵容表 (comptable.js) over a game page: the top bar's nav item; drawn once its portraits are (the count comes with
// them) or its error
const tableAct = {
  run: `(() => { const b = document.querySelector('.topbar .nav-table'); if (!b) return false; b.click(); return true; })()`,
  ready: `!!document.querySelector('.ct-ov.open .h-count, .ct-ov.open .block-error')`,
};
// then a portrait that is not the target (备选 first): the layer closes, its card shows in the middle column with the
// line of how it stands in this game (这局：...)
const tablePick = {
  run: `(async () => {
    const b = document.querySelector('.topbar .nav-table'); if (!b) return false; b.click();
    for (let i = 0; i < 80 && !document.querySelector('.ct-ov.open .h-rtile'); i += 1) await new Promise((r) => setTimeout(r, 100));
    const tiles = Array.from(document.querySelectorAll('.ct-ov.open .h-rtile'));
    const t = tiles.find((x) => (x.querySelector('.h-rtile-mine') || {}).textContent === '备选') || tiles.find((x) => !x.querySelector('.h-rtile-mine'));
    if (!t) return false; t.click(); return true; })()`,
  ready: `!document.querySelector('.ct-ov.open') && !!document.querySelector('.ccard .cc-head .acts button, .col .block-error')`,
};
// 合奏 (app.js collabPanel): the chosen group's 看合奏阵容卡: its comp's card in the card's place, with the group's op.gg line
const collabCard = {
  run: `(() => { const b = document.querySelector('section[data-name="collab"] .collab-acts .btn.solid'); if (!b) return false; b.click(); return true; })()`,
  ready: `!!document.querySelector('.ccard.view-alt .collab-sub, .col .block-error')`,
};
// and its 看爵士乐多羁绊卡 (with emblems to make on the bench): the 爵士乐 board's card, with its 爵士乐 lines
const collabJazz = {
  run: `(() => { const b = document.querySelectorAll('section[data-name="collab"] .collab-acts .btn.solid')[1]; if (!b) return false; b.click(); return true; })()`,
  ready: `!!document.querySelector('.ccard.view-alt .collab-sub, .col .block-error')`,
};
// a unit on 一图流's cards (card.js unitLink): its item tables in the layer over the page (home.js drawUnit, pages.js
// T.unitTables), on one of their tabs (装备 / 三神装 / 信息差)
function unitTab(tab) {
  return {
    run: `(async () => {
      const u = document.querySelector('.h-gallery .unit-link, .unit-link');
      if (!u) return false;
      u.click();
      for (let i = 0; i < 80 && !document.querySelector('.h-unit-layer.open .app-tabs'); i += 1) await new Promise((r) => setTimeout(r, 100));
      const b = document.querySelector('.h-unit-layer.open .app-tabs button[data-tab="${tab}"]');
      if (b) b.click();
      return !!b;
    })()`,
    ready: `!!document.querySelector('.h-unit-layer.open .pg-table, .h-unit-layer.open .pg-msg')`,
  };
}

// a unit on 一图流's first card with a board dragged with the mouse (real input, CDP Input.dispatchMouseEvent: the page's
// own pointer events) onto an empty hex of its second row (card.js dragBoard, home.js saveLayout): ``drag`` scrolls the
// board into view and answers the points to press and release at (window.__drag says what it moved where); drawn
// once the card says 我的站位 with the unit on that hex
const dragAct = {
  drag: `(async () => {
    let box = null;
    for (let i = 0; i < 80 && !(box = document.querySelector('.h-gallery .can-drag')); i += 1) await new Promise((r) => setTimeout(r, 100));
    if (!box) return null;
    box.scrollIntoView({ block: 'center' });
    await new Promise((r) => setTimeout(r, 300));
    const from = box.querySelector('.hex-cell[data-id]');
    const to = Array.from(box.querySelectorAll('.hex-cell')).filter((c) => !c.dataset.id && c.dataset.r === '1').pop();
    if (!from || !to) return null;
    window.__ev = { down: 0, move: 0, up: 0, click: 0 };  // what reached the page (the report's probe can say)
    ['pointerdown', 'pointermove', 'pointerup', 'click'].forEach((t) => document.addEventListener(t, () => { window.__ev[t.replace('pointer', '')] += 1; }, true));
    const mid = (c) => { const r = c.getBoundingClientRect(); return [r.left + r.width / 2, r.top + r.height / 2]; };
    window.__drag = { id: from.dataset.id, to: [Number(to.dataset.r), Number(to.dataset.c)], from: [Number(from.dataset.r), Number(from.dataset.c)] };
    return { from: mid(from), to: mid(to) };
  })()`,
  ready: `(() => { const d = window.__drag; const b = document.querySelector('.h-gallery .can-drag'); if (!d || !b) return true;
    const c = b.querySelector('.hex-cell[data-r="' + d.to[0] + '"][data-c="' + d.to[1] + '"]');
    return !!c && c.dataset.id === d.id && !!b.parentNode.querySelector('.mine-tag'); })()`,
};

const ACTS = {
  // the home page's card over the page: the first pinned comp's
  card: { run: `(() => { const t = document.querySelector('.h-pin-list .h-tile'); if (t) t.click(); return !!t; })()`,
    ready: `!!document.querySelector('.h-modal .ccard, .h-modal .block-error')` },
  // the comps table: the first portrait, then the card's 前期 switch once the card is there (a comp without earlier
  // lineups has none: its 后期 board is measured)
  rank: { run: `(async () => { const t = document.querySelector('.h-rtile'); if (!t) return false; t.click();
    for (let i = 0; i < 80; i += 1) { const sw = document.querySelector('.h-rank-detail .cc-switch');
      if (sw) { sw.click(); return true; } if (document.querySelector('.h-rank-detail .ccard, .h-rank-detail .block-error')) return true;
      await new Promise((r) => setTimeout(r, 100)); } return false; })()`,
    ready: `!!document.querySelector('.h-rank-detail .cc-board.early, .h-rank-detail .block-error') || (!!document.querySelector('.h-rank-detail .ccard') && !document.querySelector('.h-rank-detail .cc-switch'))` },
  table: tableAct,  // every comp's portrait, by tier; the layer's body scrolls
  'table-pick': tablePick,
  'collab-card': collabCard,  // the chosen 合奏 group's comp card in the card's place
  'collab-jazz': collabJazz,  // its 爵士乐 board's card (emblems in hand)
  'comp-units': compTab('units'), 'comp-items': compTab('items'), 'comp-trios': compTab('trios'), 'comp-variants': compTab('variants'),
  'drag-unit': dragAct,
  'unit-items': unitTab('items'), 'unit-builds': unitTab('builds'), 'unit-gaps': unitTab('gaps'),
  'unit-open': { run: `(() => { const r = document.querySelector('.pg-urow.body'); if (r) r.click(); return !!r; })()`,
    ready: `!!document.querySelector('.pg-udetail .pg-table, .pg-udetail .pg-msg.error')` },
};

const MEASURE = `(() => {
  const NAME_SEL = ${JSON.stringify(NAME_SEL)};
  const CLAMP_SEL = ${JSON.stringify(CLAMP_SEL)};
  const de = document.documentElement;
  const vw = de.clientWidth, vh = de.clientHeight;
  const docW = Math.max(de.scrollWidth, vw), docH = Math.max(de.scrollHeight, vh);
  const out = { vw, vh, docW, docH, mode: document.body.className, hOverflow: Math.max(0, de.scrollWidth - vw), clipped: [], outside: [], small: [],
    pg: de.classList.contains('pg-on') };  // a content page on show (during a game too: the game view hidden under it)
  // the home page's card over the page (fixed, it scrolls itself): the screenshot is taken in a window as tall as it
  const modal = document.querySelector('.h-modal.open');
  if (modal) out.modalH = Math.ceil(modal.scrollHeight);
  // the layers that scroll up and down only (the card over the page, the 阵容表's layer and its list): wider content would
  // scroll them sideways, which counts as cut
  for (const e of document.querySelectorAll('.h-modal.open, .ct-ov.open .ct-box, .ct-ov.open .ct-body')) {
    if (e.scrollWidth > e.clientWidth + 1) out.clipped.push({ el: e.className, text: 'scrolls sideways', x: [e.scrollWidth, e.clientWidth] });
  }
  const hid = (v) => v === 'hidden' || v === 'clip';
  const scrolls = (v) => v === 'auto' || v === 'scroll';
  const desc = (e) => {
    const bits = [];
    let n = e;
    for (let i = 0; n && n !== document.body && i < 4; i += 1, n = n.parentElement) {
      bits.unshift(n.tagName.toLowerCase() + (n.className && typeof n.className === 'string' ? '.' + n.className.trim().split(/\\s+/).join('.') : ''));
    }
    return bits.join(' > ');
  };
  const text = (e) => (e.textContent || '').replace(/\\s+/g, ' ').trim().slice(0, 60);
  const titled = (e) => {
    const t = (e.textContent || '').trim();
    // the title names it whole: its text, or each part of a short name (国风·加里奥 in 国风 · 霞 · 加里奥)
    const parts = t.replace(/…$/, '').split('·').map((x) => x.trim()).filter(Boolean);
    for (let n = e; n && n !== document.body; n = n.parentElement) if (n.title && (n.title.includes(t.replace(/…$/, '')) || (parts.length && parts.every((x) => n.title.includes(x))))) return true;
    return false;
  };
  // the pick's augment on the strip's first row (.s-pick .nm): the strip window has no hover, so its tooltip is never seen
  // there; it passes cut only beside the slot it names (选 左 / 中 / 右: the card the game shows in full under the strip)
  const slotSaid = (e) => !e.matches('.s-pick .nm') || /^选 [左中右]$/.test(((e.parentElement && e.parentElement.querySelector('.verb')) || {}).textContent || '');
  const skip = new Set(['SCRIPT', 'STYLE', 'OPTION', 'BR', 'HEAD', 'TITLE', 'META', 'LINK', 'svg', 'SVG']);
  const all = Array.from(document.body.querySelectorAll('*'));
  for (const e of all) {
    if (skip.has(e.tagName) || e.closest('svg') && e.tagName !== 'text') continue;
    const r = e.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) continue;
    const s = getComputedStyle(e);
    if (s.visibility === 'hidden') continue;
    let inScroll = false, clipAnc = null;
    for (let a = e.parentElement; a && a !== de; a = a.parentElement) {
      const as = getComputedStyle(a);
      if (scrolls(as.overflowX) || scrolls(as.overflowY)) { inScroll = true; break; }
      if (!clipAnc && (hid(as.overflowX) || hid(as.overflowY)) && a !== document.body) clipAnc = a;
    }
    // the box's own content cut by its overflow
    if (e.tagName !== 'text' && !(e.tagName === 'IMG')) {
      const cutX = hid(s.overflowX) && e.scrollWidth > e.clientWidth + 1;
      const cutY = hid(s.overflowY) && e.scrollHeight > e.clientHeight + 1;
      if (cutX || cutY) {
        const nameCut = cutX && !cutY && s.textOverflow === 'ellipsis' && s.whiteSpace === 'nowrap' && e.matches(NAME_SEL) && titled(e) && slotSaid(e);
        const flat = (x) => String(x || '').replace(/\\s+/g, ' ').trim();
        const clampCut = cutY && !cutX && e.matches(CLAMP_SEL) && !!e.title && flat(e.title) === flat(e.textContent);
        if (!nameCut && !clampCut) out.clipped.push({ el: desc(e), text: text(e), x: cutX ? [e.scrollWidth, e.clientWidth] : null, y: cutY ? [e.scrollHeight, e.clientHeight] : null });
      }
    }
    // an element sticking out before (left / top) of a clipping ancestor
    if (clipAnc && !inScroll && e.children.length === 0) {
      const ar = clipAnc.getBoundingClientRect();
      const acs = getComputedStyle(clipAnc);
      const left = ar.left + parseFloat(acs.borderLeftWidth), top = ar.top + parseFloat(acs.borderTopWidth);
      if ((hid(acs.overflowX) && r.left < left - 1) || (hid(acs.overflowY) && r.top < top - 1)) {
        out.clipped.push({ el: desc(e), text: text(e), before: desc(clipAnc) });
      }
    }
    // outside the page (a fixed layer: outside the window's width)
    if (!inScroll && s.position !== 'fixed' && (r.right > vw + 1 || r.left < -1 || r.top + scrollY < -1 || r.bottom + scrollY > docH + 1)) {
      out.outside.push({ el: desc(e), text: text(e), rect: [Math.round(r.left), Math.round(r.top + scrollY), Math.round(r.right), Math.round(r.bottom + scrollY)] });
    } else if (s.position === 'fixed' && (r.right > vw + 1 || r.left < -1)) {
      out.outside.push({ el: desc(e), text: text(e), rect: [Math.round(r.left), Math.round(r.top), Math.round(r.right), Math.round(r.bottom)], fixed: true });
    }
    // text under 12px (an SVG's text at the size it is drawn)
    const own = Array.from(e.childNodes).some((c) => c.nodeType === 3 && c.textContent.trim());
    if (own) {
      let fs = parseFloat(s.fontSize);
      if (e.tagName === 'text') {
        const svg = e.ownerSVGElement;
        const vb = svg && svg.viewBox && svg.viewBox.baseVal;
        if (vb && vb.width) fs *= svg.getBoundingClientRect().width / vb.width;
      }
      if (fs < 11.95) out.small.push({ el: desc(e), text: text(e), size: Math.round(fs * 10) / 10 });
    }
  }
  const shown = (e) => { const r = e.getBoundingClientRect(); return r.width >= 1 && r.height >= 1 && getComputedStyle(e).visibility !== 'hidden'; };
  // the alternatives' list, or, while no comp is locked or pinned, the pick of three in the middle (app.js choicePanel: the
  // suggestion's card, then its alternatives'; the list is not drawn then)
  const alt = Array.from(document.querySelectorAll('section[data-name="alts"] .alt, .pick-choice .pcard:not(.top)')).find(shown);
  out.altFirst = alt ? Math.round(alt.getBoundingClientRect().bottom + scrollY) : null;
  out.locks = Array.from(document.querySelectorAll('button')).filter((b) => shown(b) && ['锁定', '锁定这套'].includes((b.textContent || '').trim())).length;
  // the game page's nav (nav.js on the top bar): on the phase's line, its items on one line
  const tnav = document.querySelector('.topbar .top-nav');
  const tph = document.querySelector('.topbar .phase');
  if (tnav && tph && shown(tnav)) {
    const nr = tnav.getBoundingClientRect();
    const pr = tph.getBoundingClientRect();
    const items = Array.from(tnav.children).filter((c) => !c.classList.contains('nav-sep'));
    const tops = new Set(items.map((c) => Math.round(c.getBoundingClientRect().top)));
    out.topNav = { sameLine: nr.top < pr.bottom && nr.bottom > pr.top, oneLine: tops.size <= 1, items: items.length };
  }
  // what the one-screen fold folded to its title row (name and title), and the card's / the columns' fold steps taken
  out.folded = Array.from(document.querySelectorAll('section.folded')).map((s) => {
    const t = s.querySelector('.sec-title');
    return s.dataset.name + (t ? '=' + (t.textContent || '').trim() : '');
  });
  out.foldSteps = ['no-alts', 'no-special', 'tf-folded', 'aug-bare', 'small-faces', 'no-boards', 'small-board', 'tight', 'no-pair', 'small-name', 'ref-top', 'desc-2', 'no-expert',
    'no-hero', 'desc-1', 'no-ladder'].filter((c) => document.querySelector('.' + c));
  const st = document.querySelector('#strip .s-status');
  if (st && shown(st)) {
    const c = st.querySelector('.cn');
    out.stripStatus = { text: text(st), cut: !!c && c.scrollWidth > c.clientWidth + 1 };
  }
  return out;
})()`;

// the launched Edge (edge_cdp.launch), kept here so that the run can end it and remove its profile folder
// (job.profile when fit_check.py made one, else a new one in the temp folder) however it ends
let RUN = null;

async function measure(sizes, runs) {
  RUN = await launch(job.edge, job.profile);
  const cdp = new CDP(RUN.url);
  RUN.cdp = cdp;
  await cdp.open();
  const { targetId } = await cdp.send('Target.createTarget', { url: 'about:blank' });
  const { sessionId } = await cdp.send('Target.attachToTarget', { targetId, flatten: true });
  const S = (m, p) => cdp.send(m, p, sessionId);
  await S('Page.enable');
  await S('Runtime.enable');
  await S('Log.enable').catch(() => {});
  // what the page's scripts threw or logged as an error during a run (a script that does not parse leaves the page on
  // 连接中…, which measured as 0 problems before): an uncaught exception, console.error (the fold's own catch logs
  // there), a browser log entry of level error other than a failed request (an API answering an error is drawn by
  // the page as such)
  let runErrors = [];
  const firstLine = (s) => String(s || '').split(/\r?\n/)[0].slice(0, 200);
  cdp.listeners.push((msg) => {
    if (msg.sessionId !== sessionId) return;
    const p = msg.params || {};
    if (msg.method === 'Runtime.exceptionThrown') {
      const d = p.exceptionDetails || {};
      runErrors.push('exception: ' + firstLine((d.exception && (d.exception.description || d.exception.value)) || d.text || '?')
        + (d.url ? ' @ ' + d.url.split('/').pop() + ':' + d.lineNumber : ''));
    } else if (msg.method === 'Runtime.consoleAPICalled' && (p.type === 'error' || p.type === 'assert')) {
      runErrors.push('console.' + p.type + ': ' + firstLine((p.args || []).map((a) => (a.value !== undefined ? String(a.value) : (a.description || a.type))).join(' ')));
    } else if (msg.method === 'Log.entryAdded' && p.entry && p.entry.level === 'error' && p.entry.source !== 'network') {
      runErrors.push('log ' + p.entry.source + ': ' + firstLine(p.entry.text));
    }
  });
  // a headless page left alone turns hidden after a few seconds (no frames: no requestAnimationFrame, no
  // IntersectionObserver, which the home page's card gallery loads by); focused, it stays visible
  await S('Emulation.setFocusEmulationEnabled', { enabled: true }).catch(() => {});
  const evaluate = async (expr) => {
    const r = await S('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true });
    if (r.exceptionDetails) throw new Error(JSON.stringify(r.exceptionDetails).slice(0, 400));
    return r.result.value;
  };
  const results = [];
  // drawn: the page's own condition, then no DOM change for 600 ms and every image loaded (8 s at most); with a
  // content page open only its own box counts (the home page under it is hidden but still mounted and typing)
  const settle = (ready) => evaluate(`new Promise((resolve) => {
    const t0 = Date.now();
    let last = Date.now();
    const root = (document.documentElement.classList.contains('pg-on') && document.getElementById('pages')) || document.body;
    new MutationObserver(() => { last = Date.now(); }).observe(root, { subtree: true, childList: true, attributes: true, characterData: true });
    const ready = () => ${ready};
    (function wait() {
      const imgs = Array.from(root.querySelectorAll('img')).every((i) => i.complete);
      if ((ready() && imgs && Date.now() - last > 600) || Date.now() - t0 > 8000) resolve(); else setTimeout(wait, 100);
    })();
  })`);
  // the home page: its data drawn (or its error)
  const homeReady = `(!document.querySelector('#app .home') || !!document.querySelector('.h-main .h-front, .h-main .h-list, .h-main .h-gallery, .h-main .block-error, .h-main .db-content > *'))`
    // the 阵容表 page: its portraits (the count comes with them) or its error
    + ` && (!document.querySelector('#app .home.v-comps') || !!document.querySelector('.h-main .h-count, .h-main .block-error'))`
    // a content page (pages.js): its data drawn (or its error)
    + ` && (!document.documentElement.classList.contains('pg-on') || !!document.querySelector('#pages .pg-ready, #pages .pg-msg.error'))`;
  let n = 0;
  for (const [w, h, scale] of sizes) {
    const sizeName = w + 'x' + h + (scale !== 1 ? '@' + scale : '');
    await S('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: scale, mobile: w < 600 });
    // the colour scheme the pages follow (light / dark: the system's setting, prefers-color-scheme)
    if (job.scheme) await S('Emulation.setEmulatedMedia', { features: [{ name: 'prefers-color-scheme', value: job.scheme }] });
    for (const run of runs) {
      const shown = await (await fetch(job.base + '/__fit/show?name=' + encodeURIComponent(run.state), { method: 'POST' })).json();
      runErrors = [];
      const loaded = new Promise((resolve) => {
        const fn = (msg) => { if (msg.method === 'Page.loadEventFired' && msg.sessionId === sessionId) { cdp.listeners = cdp.listeners.filter((x) => x !== fn); resolve(); } };
        cdp.listeners.push(fn);
      });
      // a query of its own per run: a page that differs from the last one only in its hash would not load again
      const [pth, hash] = run.page.split('#');
      n += 1;
      await S('Page.navigate', { url: job.base + pth + (pth.includes('?') ? '&' : '?') + 'fitrun=' + n + (hash ? '#' + hash : '') });
      await loaded;
      // the full view and the strip: the state published
      const shownReady = pth === '/review' ? 'true' : `typeof T !== 'undefined' && T.state && T.state.ts === ${JSON.stringify(shown.ts)}`;
      await settle(`(${shownReady}) && ${homeReady}`);
      const act = run.act && ACTS[run.act];
      if (act && act.drag) {  // pressed, moved in steps and released with the mouse, as a player does
        const pts = await evaluate(act.drag);
        if (pts) {
          const mouse = (type, [x, y], buttons) => S('Input.dispatchMouseEvent', { type, x, y, button: 'left', buttons, clickCount: type === 'mouseMoved' ? 0 : 1 });
          await mouse('mouseMoved', pts.from, 0);
          await mouse('mousePressed', pts.from, 1);
          for (let i = 1; i <= 12; i += 1) {
            await mouse('mouseMoved', [pts.from[0] + (pts.to[0] - pts.from[0]) * i / 12, pts.from[1] + (pts.to[1] - pts.from[1]) * i / 12], 1);
            await sleep(16);
          }
          await mouse('mouseReleased', pts.to, 0);
        }
        await settle(act.ready);
      } else if (act) {
        await evaluate(act.run);
        await settle(act.ready);
      }
      const report = await evaluate(MEASURE);
      // the state never drawn (the page's script did not run: it still says 连接中…), and what its scripts threw
      if (pth !== '/review' && !(await evaluate(shownReady))) report.stuck = '页面没有画出状态';
      report.connecting = await evaluate(`/连接中…/.test(document.body.innerText || '')`);
      report.jsErrors = runErrors.slice(0, 20);
      if (job.probe) report.probe = await evaluate(job.probe);  // a debugging expression (fit_check.py --probe)
      let shot;
      if (report.modalH) {  // the card over the page is fixed to the window: a window as tall as the card, for the picture only
        const mh = Math.min(Math.max(h, report.modalH), 12000);
        await S('Emulation.setDeviceMetricsOverride', { width: w, height: mh, deviceScaleFactor: scale, mobile: w < 600 });
        await sleep(400);
        shot = await S('Page.captureScreenshot', { format: 'png', clip: { x: 0, y: 0, width: report.docW, height: mh, scale: 1 } });
        await S('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: scale, mobile: w < 600 });
      } else {
        shot = await S('Page.captureScreenshot', { format: 'png', captureBeyondViewport: true,
          clip: { x: 0, y: 0, width: report.docW, height: Math.min(report.docH, 12000), scale: 1 } });
      }
      const png = path.join(job.out, sizeName, (run.name || (run.page === '/' ? 'full' : run.page.slice(1))) + '-' + run.state + '.png');
      fs.mkdirSync(path.dirname(png), { recursive: true });
      fs.writeFileSync(png, Buffer.from(shot.data, 'base64'));
      results.push({ size: sizeName, w, h, scale, page: run.page, name: run.name || null, state: run.state, png, report });
    }
  }
  await shutdown(RUN);
  RUN = null;
  return results;
}

(async () => {
  // On this machine a single browser session ended without a report after 48-50 large screenshots.
  // Run every page in order, with a fresh browser per batch. Split sizes first, then a large list
  // of pages at a single size.
  const results = [];
  const limit = 32;
  const step = Math.max(1, Math.floor(limit / Math.max(1, job.runs.length)));
  for (let i = 0; i < job.sizes.length; i += step) {
    for (let j = 0; j < job.runs.length; j += limit) {
      results.push(...await measure(job.sizes.slice(i, i + step), job.runs.slice(j, j + limit)));
    }
  }
  process.stdout.write(JSON.stringify({ results }) + '\n', () => process.exit(0));
})().catch(async (e) => {
  process.stderr.write(String(e && e.stack || e) + '\n');
  await shutdown(RUN).catch(() => {});
  process.exit(1);
});
