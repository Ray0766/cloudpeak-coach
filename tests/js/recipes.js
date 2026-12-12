// Exercise the real DOM helpers and callbacks with the server payload supplied by test_recipes.py.
'use strict';
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

class Node {
  constructor() {
    this.className = this.value = this.text = '';
    this.children = [];
    this.handlers = {};
    this.classList = {
      toggle: (name, on) => {
        const set = new Set(this.className.split(' '));
        if (on) set.add(name); else set.delete(name);
        this.className = [...set].join(' ');
      },
    };
  }
  get firstChild() { return this.children[0]; }
  get textContent() { return this.text + this.children.map((n) => n.textContent).join(''); }
  set textContent(t) { this.text = String(t); this.children = []; }
  setAttribute(k, value) { this[k] = value; }
  removeChild(n) { this.children = this.children.filter((child) => child !== n); }
  appendChild(n) { this.insertBefore(n, null); }
  insertBefore(n, ref) {
    this.removeChild(n);
    this.children.splice(ref ? this.children.indexOf(ref) : this.children.length, 0, n);
  }
  addEventListener(event, fn) { this.handlers[event] = fn; }
  click() { assert.ok(!this.disabled && !this.hidden); this.handlers.click(); }
}

const document = { createElement: () => new Node(), createTextNode: (text) => Object.assign(new Node(), { text }) };
const script = ['core.js', 'recipes.js'].map((name) => fs.readFileSync(path.join(process.argv[2], name), 'utf8')).join('\n');
const createRecipes = vm.runInNewContext(script + '\ncreateRecipes', { document });
const data = JSON.parse(fs.readFileSync(0, 'utf8'));
const host = new Node();
const unit = { id: 'hero', name: '英雄', gain: 0.4, games: 700 };
const comp = { name: '主力', carry: unit, units: [unit], traits: [] };
const traitComp = { name: '群星', traits: [{ id: 'Star' }], units: [] };
const calls = [];
createRecipes(host, data, {
  home: { fits: { completed: [{ id: 'ab', holders: [unit] }] } },
  comps: [comp, traitComp], openUnit: (u) => calls.push(u), openCard: (c) => calls.push(c), notify() {},
});
function all(cls, root = host) {
  if (root.hidden) return [];
  const here = root.className.split(' ').includes('rc-' + cls) ? [root] : [];
  return here.concat(root.children.flatMap((n) => all(cls, n)));
}
const first = (cls) => all(cls)[0];
const search = (text) => {
  first('search').value = text;
  first('search').handlers.input();
};
const [sword, bow] = all('add');
const [allTab, ready, short] = first('tabs').children;
assert.equal(all('row').length, 3);
first('unit').click();
all('comp').forEach((b) => b.click());
assert.deepEqual(calls, [unit, comp, traitComp]);
assert.equal(first('minus').disabled, true);
sword.click();
assert.equal(short.textContent, '差一件 3');
assert.equal(first('status').textContent, '缺大剑');
assert.equal(all('craft').length, 0);
bow.click();
assert.equal(first('status').textContent, '缺大剑');
assert.match(first('row').textContent, /利刃/);
assert.equal(ready.textContent, '可合成 1');
sword.click();
ready.click();
assert.equal(all('row').length, 2); // Either sword + bow or two swords, never both.
const craft = first('craft');
craft.click();
assert.equal(first('made').textContent, '双剑');
assert.equal(first('total').textContent, '1 件');
assert.equal(all('craft').length, 0);
craft.handlers.click(); // A stale event cannot spend the same copies again.
assert.equal(first('total').textContent, '1 件');
first('undo').click();
assert.equal(all('row').length, 2);
assert.equal(all('made').length, 0);
all('craft')[1].click();
assert.equal(first('made').textContent, '利刃');
assert.equal(sword.textContent, '大剑×1');
assert.equal(bow.textContent, '弓+');
first('clear').click();
assert.equal(first('total').textContent, '0 件');
assert.equal(all('made').length, 0);
first('undo').click();
assert.equal(first('made').textContent, '利刃');
first('minus').click();
assert.equal(first('total').textContent, '0 件');
allTab.click();
search('弓 + 大剑');
assert.equal(all('row').length, 1);
assert.match(first('row').textContent, /利刃/);
search('大剑＋大剑');
assert.equal(all('row').length, 1);
assert.match(first('row').textContent, /双剑/);
search('纹章');
assert.match(first('row').textContent, /群星/);
search('无匹配');
assert.ok(first('empty'));
search('');
assert.equal(all('row').length, 3);

// The hub remounts a tool when returning from another tab. Keep this page's bag
// and undo stack without affecting a new payload (set change or page reload).
const other = new Node();
createRecipes(other, data, { home: {}, notify() {} });
assert.equal(all('made', other)[0].textContent, '利刃');
all('undo', other)[0].click();
assert.equal(all('total', other)[0].textContent, '1 件');
const fresh = new Node();
createRecipes(fresh, JSON.parse(JSON.stringify(data)), { home: {} });
assert.equal(all('total', fresh)[0].textContent, '0 件');
assert.equal(all('made', fresh).length, 0);
assert.equal(all('unit', fresh).length, 0);
