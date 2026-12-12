// Run the real planner and core DOM helpers in a browser-free sandbox. No user data or browser profile.
'use strict';
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
const assert = require('node:assert/strict');
const { data, expected } = JSON.parse(fs.readFileSync(0, 'utf8'));
class Element {
  constructor(tag) {
    this.tagName = tag.toUpperCase();
    this.children = [];
    this.style = {};
    this.text = this.className = this.value = '';
    this.handlers = {};
    this.classList = {
      add: (c) => this.classList.toggle(c, true),
      toggle: (c, yes) => {
        const names = new Set(this.className.split(' ').filter(Boolean));
        if (yes) names.add(c); else names.delete(c);
        this.className = [...names].join(' ');
      },
    };
  }
  appendChild(c) { this.children.push(c); return c; }
  removeChild(c) { this.children.splice(this.children.indexOf(c), 1); }
  get firstChild() { return this.children[0]; }
  get textContent() { return this.text + this.children.map((c) => c.textContent).join(''); }
  set textContent(s) { this.text = String(s); this.children = []; }
  setAttribute(k, v) { this[k] = String(v); }
  addEventListener(name, fn) { this.handlers[name] = fn; }
  fire(name) { return this.handlers[name]({ target: this }); }
  click() { assert(!this.disabled); return this.fire('click'); }
  focus() {}
  select() {}
  all() { return [this, ...this.children.flatMap((c) => c.all())]; }
}
let copied, opened, lastMessage;
const storage = new Map();
const context = vm.createContext({
  document: { createElement: (tag) => new Element(tag) },
  navigator: { clipboard: { writeText: async (s) => { copied = s; } } },
  localStorage: { getItem: (k) => storage.get(k), setItem: (k, v) => storage.set(k, v) },
});
const script = ['core.js', 'planner.js'].map((name) => fs.readFileSync(path.join(process.argv[2], name), 'utf8')).join('\n');
const create = vm.runInContext(script + '\n;createPlanner', context);
const host = new Element('section');
const preset = { key: 'team', name: '挑战阵容', units: [{ id: 'A', star: 3, pos: 0 }, { id: 'B', row: 3, col: 6 }] };
const mount = (p = null, payload = data) => create(host, payload, {
  comps: [preset], preset: p, openCard: (c) => { opened = c; }, notify: (msg) => { lastMessage = msg; },
});
const all = (cls) => host.all().filter((n) => n.className.split(' ').includes(cls));
const one = (cls) => all(cls)[0];
const button = (name) => host.all().find((n) => n.tagName === 'BUTTON' && n.textContent === name);
const tile = (name) => all('tp-unit').find((n) => n.title.startsWith(name + ' · '));
const at = (i) => all('tp-hex')[i];
const send = (code) => {
  if (one('tp-import').hidden) button('导入代码').click();
  one('tp-import').firstChild.value = code;
  button('导入到棋盘').click();
};

(async () => {
  mount();
  assert.equal(all('tp-hex').length, 28);
  assert.equal(all('occupied').length, 0);
  const search = one('tp-search').firstChild;
  search.value = 'KDA 1费';
  search.fire('input');
  assert.deepEqual(all('tp-unit').filter((t) => !t.hidden), [tile('甲')]);
  button('重置').click();
  button('4费').click();
  assert.deepEqual(all('tp-unit').filter((t) => !t.hidden), [tile('乙 · 乐队')]);
  button('重置').click();
  at(4).click(); tile('甲').click();
  assert.match(at(4).title, /甲/);
  assert.equal(all('active').length, 0);
  button('3 星').click();
  assert.match(one('tp-score').textContent, /9 金/);
  assert.equal(one('active').textContent, 'K/DA3 / 5 星');
  at(0).click();
  assert.match(at(0).title, /甲/);
  tile('乙 · 护卫').click();
  assert.equal(all('active').length, 2);
  assert.match(one('tp-score').textContent, /11 金/);
  tile('甲').click();
  assert.equal(all('occupied').length, 2); // choose the existing unit
  button('移除').click();
  assert.equal(all('occupied').length, 1);
  button('撤销').click();
  mount(); // reload from the draft
  assert.match(at(0).title, /甲.*3 星/);
  await button('复制阵容代码').click();
  assert.equal(copied, expected);
  button('清空').click();
  send(expected.toUpperCase());
  assert.match(one('tp-score').textContent, /3 金/); // no stars in a team code
  for (const bad of [expected.replace('Set19', 'Set18'), expected.replace('3fa', 'fee'),
    expected.replace('3fa', 'fff'), expected.replace('3fa', '41b'), '02TFTSet19']) {
    send(bad);
    assert(one('tp-message').className.includes('error'));
    assert.equal(all('occupied').length, 2);
  }
  tile('D').click();
  await button('复制阵容代码').click();
  assert.match(lastMessage, /缺少唯一规划代码/);
  assert.match(one('tp-traits').textContent, /待核对/);
  mount(preset);
  assert.match(at(0).title, /甲/);
  assert.match(at(27).title, /乙 · 护卫/);
  button('查看原阵容').click();
  assert.equal(opened, preset);
  button('撤销').click();
  assert.equal(all('occupied').length, 3);
  const select = one('tp-choices');
  select.value = '0'; select.fire('change'); button('载入阵容').click();
  assert.equal(all('occupied').length, 2);
  at(0).click(); at(27).click();
  assert.match(at(27).title, /甲/);
  assert.match(at(0).title, /乙/);
  context.navigator.clipboard = null;
  await button('复制阵容代码').click();
  assert.equal(one('tp-import').hidden, false);
  assert.equal(one('tp-import').firstChild.value, expected.replace('3fa41b', '41b3fa'));
  const extra = Array.from({ length: 11 }, (_, i) => ({
    ...data.units[0], id: 'extra' + i, code: (0x500 + i).toString(16),
  }));
  mount({ units: extra }, { ...data, units: extra, set_key: 'sample' });
  assert.equal(all('occupied').length, 11);
  await button('复制阵容代码').click();
  assert.match(lastMessage, /最多支持 10/);
  mount(null, { ...data, set_key: '20' });
  assert.equal(all('occupied').length, 0);
  context.localStorage = null;
  mount();
  tile('甲').click();
  assert.match(one('tp-palette').textContent, /浏览器无法保存/);
  console.log('planner ok');
})().catch((error) => { console.error(error); process.exitCode = 1; });
