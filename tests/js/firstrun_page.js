// The first-run page's script (cloudpeak/web/firstrun.html) in Node with a small fake DOM: argv[2] is the page,
// argv[3] a JSON list of views; for each view, what the page then shows (its message, which buttons, their text)
// and which POSTs a click on each shown button sends. Prints that list as JSON. Nothing is fetched.
'use strict';
const fs = require('fs');

const html = fs.readFileSync(process.argv[2], 'utf8');
const src = html.match(/<script>([\s\S]*?)<\/script>/)[1];
const els = {};
function el(id) {
  if (!els[id]) {
    els[id] = {
      id, hidden: false, textContent: '', className: '', scrollTop: 0, clientHeight: 0, scrollHeight: 0, children: [],
      replaceChildren(...c) { this.children = c; },
      appendChild(c) { this.children.push(c); },
      addEventListener(type, fn) { this['on' + type] = fn; },
    };
  }
  return els[id];
}
let made = 0;
const posts = [];
const replaced = [];
const env = {
  document: { getElementById: el, createElement: () => el(`made${made++}`) },
  fetch: async (url, opt) => { if (opt && opt.method === 'POST') posts.push(url); return { ok: false }; },
  setTimeout: () => 0,
  location: { replace: (to) => replaced.push(to) },
};
const show = new Function(...Object.keys(env), `${src}\nreturn show;`)(...Object.values(env));

(async () => {
  const out = [];
  for (const view of JSON.parse(process.argv[3])) {
    show(view);
    const shown = { phase: view.phase, say: el('say').textContent, bad: el('say').className === 'bad', buttons: {} };
    for (const id of ['retry', 'go']) {
      if (el(id).hidden) continue;
      posts.length = 0;
      el(id).onclick();
      await new Promise((r) => setImmediate(r));
      shown.buttons[id] = { text: el(id).textContent, posts: [...posts] };
    }
    shown.pack = { shown: !el('pack').hidden, say: el('packsay').hidden ? '' : el('packsay').textContent, bad: el('packsay').className === 'bad' };
    shown.replaced = [...replaced];
    out.push(shown);
  }
  process.stdout.write(JSON.stringify(out));
})();
