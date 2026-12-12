'use strict';

// The app's one top bar (app.css .appbar): the brand, where the game stands, the theme switch, and the nav - five
// mutually exclusive sections straight on the bar, the active one gold: 阵容 · 弈子 · 装备 · 海克斯 · 复盘.
// Sections with multiple views (阵容: 阵容表 / 热门统计 / 一图流; 装备: 梯度评级 / 适用弈子; 海克斯: 梯度墙 / 效果详表)
// carry an in-page switcher (subNav) right in their header, keeping every hash route working without cluttering the bar.
// A bar too narrow for it wraps the nav onto lines of its own under the brand: never a menu, never a hidden item, never a
// bar that scrolls sideways.
// In a game, 阵容 opens the comps table over the game page (comptable.js); every other page opens in place of the game
// view (the home page's lists in #app, app.js; the content pages in #pages, pages.js), its bar starting with 回到对局, and
// the game view comes back by itself when the game moves on (app.js gameMoved: the augment offer, a carousel, the
// armory, a new round). This file needs nothing of core.js (the review page loads it alone); in the full view it reads
// the game's phase from core.js.

const NAV = [['实时教练', '#', 'coach'], ['阵容', '#comps', 'comps'], ['弈子', '#/units', 'units'], ['装备', '#/items', 'items'], ['海克斯', '#/augments', 'augments'], ['复盘', '/review', 'review']];
const NAV_GROUP = {
  '#': '#',
  '#comps': '#comps', '#/comps': '#comps', '#cards': '#comps',
  '#/units': '#/units',
  '#/items': '#/items', '#items': '#/items',
  '#/augments': '#/augments', '#augments': '#/augments',
  '/review': '/review',
};
const SUB_NAV = {
  comps: [['阵容表', '#comps', '按梯度排的头像墙，快速筛选看卡'], ['热门统计', '#/comps', '出场率、前四率、登顶率与变阵细分'], ['一图流', '#cards', '全部阵容的完整站位与出装卡']],
  items: [['梯度评级', '#/items', '按名次差 S–D 分档，点开看适用棋子'], ['适用弈子', '#items', '按装备类型直看每件装备最适合给谁']],
  augments: [['梯度墙', '#/augments', '按白银/黄金/棱彩与 2-1/3-2/4-2 阶段看分档'], ['效果详表', '#augments', '直接浏览每个海克斯的完整效果说明']],
};

function subNav(group, current) {
  const items = SUB_NAV[group];
  if (!items || !items.length) return null;
  const box = navEl('div', 'app-subnav');
  box.setAttribute('role', 'tablist');
  box.setAttribute('aria-label', '视图切换');
  items.forEach(([label, href, tip]) => {
    const a = navEl('a', 'app-subnav-item' + (href === current ? ' on' : ''), label);
    a.href = href;
    if (tip) a.title = tip;
    a.setAttribute('role', 'tab');
    a.setAttribute('aria-selected', href === current ? 'true' : 'false');
    box.appendChild(a);
  });
  return box;
}

function navEl(tag, cls, text) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (text !== undefined && text !== null && text !== '') n.textContent = String(text);
  return n;
}

// a game is on (the full view's state; never on the review page)
function navInGame() {
  return typeof T !== 'undefined' && typeof inGame === 'function' && typeof phaseOf === 'function' && inGame(phaseOf(T.state));
}

// where the game stands, as every bar says it (the home page's, the content pages'): [text, class]; null before a state
function navWhere() {
  if (typeof T === 'undefined' || typeof phaseOf !== 'function' || !T.state) return null;
  if (T.state.live_enabled === false) return null;
  const view = T.view || {};
  if (navInGame()) {
    const stage = (view.tempo || {}).stage || ((T.state.advice || {}).stage) || '';
    return ['对局中' + (stage ? ' · ' + stage : ''), 'game'];
  }
  if (phaseOf(T.state) === 'out') { const o = view.out || {}; return ['已出局' + (o.standing ? ' · 第 ' + o.standing + ' 名' : ''), 'out']; }
  return ['不在对局中', ''];
}

// the page the address names: a list of the home page (#comps, #cards, #augments, #items) or a content page (#/...)
function navHash() {
  const h = typeof window !== 'undefined' && window.location ? String(window.location.hash || '') : '';
  return /^#\/?(comps|cards|augments|items|units|planner|recipes|traits|odds|collab)$/.test(h) ? h : '';
}

// back to the game view (or the home page out of a game): the address loses its page; the pages follow the hashchange
function leavePage() {
  if (typeof window === 'undefined' || !window.location || !window.history || !window.location.hash) return;
  window.history.replaceState(null, '', window.location.pathname + window.location.search);
  if (typeof HashChangeEvent === 'function') window.dispatchEvent(new HashChangeEvent('hashchange'));
}

function navItem(label, href, onClick, cls) {
  let n;
  if (href) {
    n = navEl('a', 'nav-item' + (cls ? ' ' + cls : ''), label);
    n.href = href;
  } else {  // an action (回到对局): a button styled as the links
    n = navEl('button', 'nav-item' + (cls ? ' ' + cls : ''), label);
    n.type = 'button';
  }
  if (onClick) n.addEventListener('click', onClick);
  return n;
}

// the nav's items: opts.current = the address on show (gold), opts.back = 回到对局 first (a page open during a game),
// opts.base = what goes before a "#..." address (the review page's "/"), opts.itemCls = an extra class on every item
function navBar(opts) {
  const o = opts || {};
  const bar = navEl('nav', 'navbar' + (o.cls ? ' ' + o.cls : ''));
  bar.setAttribute('aria-label', '页面');
  const extra = o.itemCls ? ' ' + o.itemCls : '';
  if (o.back) bar.appendChild(navItem('回到对局', null, () => leavePage(), 'nav-back' + extra));
  const cur = NAV_GROUP[o.current] || o.current || null;
  NAV.forEach(([label, href, route]) => {
    const on = href === cur ? ' on' : '';
    if (href === '#') {  // 实时教练: the primary coach view (replaced by 回到对局 when a sub-page opens during a game)
      if (o.back && !o.keepCoach) return;
      const addr = o.base || '#';
      const item = navItem(label, addr, o.base ? null : (ev) => {
        if (ev && ev.preventDefault) ev.preventDefault();
        if (typeof o.onCoach === 'function') o.onCoach();
        else leavePage();
      }, ('nav-coach' + on + extra).trim());
      if (route) item.dataset.route = route;
      bar.appendChild(item);
      return;
    }
    const addr = href.startsWith('#') ? (o.base || '') + href : href;
    if (href === '#comps') {  // 阵容: in a game opens the fast comps table layer over the game view, else its page
      const item = navItem(label, addr, (ev) => {
        if (!navInGame() || typeof openCompTable !== 'function') return;
        if (ev && ev.preventDefault) ev.preventDefault();
        openCompTable();
      }, 'nav-table' + on + extra);
      if (route) item.dataset.route = route;
      bar.appendChild(item);
      return;
    }
    const item = navItem(label, addr, null, (on + extra).trim());
    if (route) item.dataset.route = route;  // pages.js marks its own page
    bar.appendChild(item);
  });
  return bar;
}

// ------------------------------------------------------------ the theme: 跟随系统 / 浅色 / 深色

// one choice for every window of the program (the server's state.ui_theme; POST /api/theme sets it): html[data-theme]
// auto / light / dark (app.css: light and dark force color-scheme, auto follows the system). The full view and the strip
// apply it from each state (core.js onState), the review page from /api/state; the last one seen is kept in
// localStorage so a page opens in it before its first state
const THEMES = [['auto', '跟随系统', '浅色 / 深色跟着 Windows 的设置'], ['light', '浅色', '一直用浅色'], ['dark', '深色', '一直用深色']];
const THEME_KEY = 'cloudpeak.theme';

function themeOf(t) { return t === 'light' || t === 'dark' ? t : 'auto'; }

function currentTheme() {
  const root = typeof document !== 'undefined' ? document.documentElement : null;
  return themeOf(root && root.dataset ? root.dataset.theme : null);
}

function applyTheme(t) {
  const root = typeof document !== 'undefined' ? document.documentElement : null;
  if (!root || !root.dataset) return;
  const v = themeOf(t);
  if (root.dataset.theme !== v) root.dataset.theme = v;
  try { window.localStorage.setItem(THEME_KEY, v); } catch (e) { /* no storage: the next state says it again */ }
  syncThemeSwitches();
}

// the switch's buttons on show follow the theme (another window, or the server, may change it)
function syncThemeSwitches() {
  const host = typeof document !== 'undefined' ? document.body : null;
  if (!host || !host.querySelectorAll) return;
  const now = currentTheme();
  host.querySelectorAll('.theme-opt').forEach((b) => {
    b.classList.toggle('on', b.dataset.theme === now);
    b.setAttribute('aria-pressed', b.dataset.theme === now ? 'true' : 'false');
  });
}

async function setTheme(t) {
  applyTheme(t);
  try {
    await fetch('/api/theme', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ theme: themeOf(t) }) });
  } catch (e) { /* the page keeps it; the next state brings the server's */ }
}

function themeSwitch() {
  const box = navEl('span', 'theme-switch');
  box.setAttribute('role', 'group');
  box.setAttribute('aria-label', '主题');
  const now = currentTheme();
  THEMES.forEach(([v, label, tip]) => {
    const b = navEl('button', 'theme-opt' + (v === now ? ' on' : ''), label);
    b.type = 'button';
    b.dataset.theme = v;
    b.title = tip;
    b.setAttribute('aria-pressed', v === now ? 'true' : 'false');
    b.addEventListener('click', () => setTheme(v));
    box.appendChild(b);
  });
  return box;
}

// the whole bar: on the left the brand (back to 开局准备; opts.brandHref, opts.onBrand) and opts.status (nodes: where the
// game stands), the nav (navBar's opts; opts.navCls its class) centred on the bar (app.css); opts.tag / opts.cls for the
// element itself
function appBar(opts) {
  const o = opts || {};
  const bar = navEl(o.tag || 'header', 'appbar' + (o.cls ? ' ' + o.cls : ''));
  const mark = navEl('img', 'app-mark');
  mark.src = '/static/logo.svg';
  mark.alt = '';
  const brand = navEl('a', 'app-brand');
  brand.href = o.brandHref || '#';
  brand.title = o.brandTitle || '回到开局准备';
  brand.appendChild(mark);
  brand.appendChild(navEl('span', 'app-name', '云巅教练'));
  if (o.onBrand) brand.addEventListener('click', o.onBrand);
  const status = navEl('span', 'app-status');
  (o.status || []).forEach((n) => { if (n) status.appendChild(n); });
  const left = navEl('div', 'app-left');
  left.appendChild(brand);
  left.appendChild(status);
  bar.appendChild(left);
  bar.appendChild(navBar(Object.assign({}, o, { cls: o.navCls || '' })));
  const right = navEl('span', 'app-right');  // as wide as the left: the nav stays in the middle; the theme switch at its end
  right.appendChild(themeSwitch());
  bar.appendChild(right);
  if (typeof T !== 'undefined') syncMode(T.state, bar);
  bar.status = status;
  return bar;
}

// ------------------------------------------------------------ the running program is older than the page

// core.js says when (oldProgram: the server's api number, or a route it lacks); the line sits under the bar
const OLD_PROGRAM = '程序是旧版本：页面已经更新，正在运行的程序还是旧的。请从托盘「退出」后重新打开（从源代码运行的：关掉 live 再启动）';

function oldLine() {
  const n = navEl('div', 'old-program', OLD_PROGRAM);
  n.setAttribute('role', 'alert');
  return n;
}

// ------------------------------------------------------------ #pnav: the content pages' bar (pages.js)

// filled once: the brand, 回到对局 while a game is on, the items; synced on every state (syncPnav, app.js / pages.js)
function fillPnav() {
  const nav = typeof document !== 'undefined' && document.getElementById ? document.getElementById('pnav') : null;
  if (!nav || nav.dataset.filled) return;
  nav.dataset.filled = '1';
  while (nav.firstChild) nav.removeChild(nav.firstChild);
  const bar = appBar({ tag: 'div', cls: 'pn-bar', back: true, keepCoach: true, itemCls: 'pn-link', brandTitle: '回到实时教练（对局中：回到对局）' });
  const brand = bar.querySelector('.app-brand');
  brand.classList.add('pn-brand');
  brand.dataset.route = 'home';
  nav.appendChild(bar);
  const old = oldLine();
  old.classList.add('pn-old');
  old.hidden = true;
  nav.appendChild(old);
  syncPnav();
}

function syncPnav() {
  const nav = typeof document !== 'undefined' && document.getElementById ? document.getElementById('pnav') : null;
  if (!nav || !nav.querySelector) return;
  if (typeof T !== 'undefined') syncMode(T.state, nav);
  const inG = navInGame();
  const back = nav.querySelector('.nav-back');
  if (back) back.hidden = !inG;
  const coach = nav.querySelector('.nav-coach');
  if (coach) coach.hidden = inG;
  const status = nav.querySelector('.app-status');
  if (status) {  // where the game stands, as on the home page's bar
    const w = navWhere();
    let where = status.querySelector('.app-where');
    if (!where) { where = navEl('span'); status.appendChild(where); }
    where.className = 'app-where' + (w && w[1] ? ' ' + w[1] : '');
    where.textContent = w ? w[0] : '';
    where.hidden = !w;
  }
  const old = nav.querySelector('.pn-old');
  if (old) old.hidden = !(typeof oldProgram === 'function' && oldProgram());
}

// State belongs to the desktop process. No browser setting, URL, or reconnect can opt in.
let modeBusy = false;
function syncMode(state, root = document) {
  if (typeof state?.live_enabled !== 'boolean' || !root.querySelectorAll) return;
  const on = state.live_enabled;
  for (const coach of root.querySelectorAll('.nav-coach')) {
    const label = on ? '实时教练' : '数据大厅';
    if (coach.textContent !== label) coach.textContent = label;
  }
  for (const slot of root.querySelectorAll('.app-right')) {
    let button = slot.querySelector('.mode-toggle');
    if (!button) {
      button = navEl('button', 'mode-toggle');
      button.type = 'button';
      button.setAttribute('role', 'switch');
      button.setAttribute('aria-label', '云巅辅助');
      button.addEventListener('click', () => {
        if (button.getAttribute('aria-checked') === 'true') changeMode(false);
        else showModeChoice(button);
      });
      slot.insertBefore(button, slot.firstChild);
    }
    button.setAttribute('aria-checked', String(on));
    button.dataset.blocked = String(!on && state.live_available === false);
    button.disabled = modeBusy;
    button.title = on ? '停止实时采集和游戏条，回到数据大厅' : '当前仅查数据，点击查看辅助说明';
    const text = modeBusy ? '正在切换…' : on ? '关闭辅助' : '云巅辅助';
    if (button.textContent !== text) button.textContent = text;
  }
}

function showModeChoice(button, error) {
  if (modeBusy || document.querySelector('.mode-dialog')) return;
  const dialog = navEl('dialog', 'mode-dialog');
  const blocked = button?.dataset.blocked === 'true';
  const heading = navEl('h2', '', error ? '切换未确认' : blocked ? '云巅辅助已禁用' : '本次运行开启云巅辅助？');
  heading.id = 'mode-question';
  dialog.setAttribute('aria-labelledby', heading.id);
  dialog.appendChild(heading);
  if (error || blocked) {
    dialog.appendChild(navEl('p', '', error || '当前配置或连接不允许开启。请在本机检查 advisor.show_live 设置。'));
  } else {
    dialog.appendChild(navEl('p', '', '开启后，程序会查找游戏窗口、截图识别、读取本地对局日志并显示实时建议。对局记录会保存在本机。'));
    dialog.appendChild(navEl('p', 'mode-risk', 'Riot 限制根据当前对局动态给出建议的工具，开启存在账号风险。可随时关闭，退出程序后自动恢复数据模式。'));
  }
  const actions = navEl('div', 'mode-actions');
  const cancel = navEl('button', 'app-btn', error || blocked ? '知道了' : '保持数据模式');
  cancel.autofocus = true;
  cancel.addEventListener('click', () => dialog.close());
  actions.appendChild(cancel);
  if (!blocked && !error) {
    const consent = navEl('button', 'app-btn solid mode-accept', '了解风险，本次开启');
    consent.addEventListener('click', () => {
      dialog.close();
      changeMode(true);
    });
    actions.appendChild(consent);
  }
  dialog.appendChild(actions);
  dialog.addEventListener('close', () => dialog.remove(), { once: true });
  document.body.appendChild(dialog);
  dialog.showModal();
}

async function changeMode(enabled) {
  if (modeBusy) return;
  modeBusy = true;
  const pending = Array.from(document.querySelectorAll('.mode-toggle'));
  pending.forEach(b => { b.disabled = true; b.textContent = '正在切换…'; });
  let failure;
  try {
    const res = await fetch('/api/mode', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled }) });
    const result = await res.json();
    if (!res.ok || result.live_enabled !== enabled) failure = result.error || '程序未确认模式，重新连接后请核对开关。';
  } catch (_) { failure = '连接中断，请核对开关。需要立即停止辅助时，请从托盘退出程序。'; }
  let state;
  try { state = (await (await fetch('/api/state')).json()).state; } catch (_) { /* the stream also carries it */ }
  modeBusy = false;
  if (typeof state?.live_enabled === 'boolean') {
    if (typeof onState === 'function') onState(state);
    syncMode(state);
  } else {
    document.querySelectorAll('.mode-toggle').forEach(b => {
      b.disabled = false;
      b.textContent = '状态待确认';
    });
    failure ||= '未收到最新状态，请从托盘退出程序以确保辅助已停止。';
  }
  if (failure) showModeChoice(null, failure);
}

if (typeof document !== 'undefined') {
  try { const t = window.localStorage.getItem(THEME_KEY); if (t) applyTheme(t); } catch (e) { /* none kept */ }
  fillPnav();
}
