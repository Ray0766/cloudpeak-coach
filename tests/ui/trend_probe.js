// Exercise the saved public ranking from the dashboard in the isolated Edge fixture.
(async () => {
  const q = s => document.querySelector(s);
  const all = s => Array.from(document.querySelectorAll(s));
  const assert = (ok, message) => { if (!ok) throw Error(message); };
  const wait = async fn => {
    for (let i = 0; i < 120; i++) { if (fn()) return; await new Promise(r => setTimeout(r,40)); }
    throw Error('timeout ' + fn + ' ' + document.body.innerText.slice(-120));
  };
  const data = await (await fetch('/api/home')).json();
  const rank = data.trends;
  assert(rank.length && data.rank.patch, 'no live-set ranking data');
  assert(q('.db-rank-label').textContent.includes(data.rank.patch), 'wrong home patch');
  assert(q('.db-rank-summary small').textContent.includes(data.rank.updated.slice(0,10)), 'missing update time');
  const grades = [...new Set(rank.map(c => c.tier))];
  const counts = grades.map(t => rank.filter(c => c.tier === t).length);
  assert(all('.db-tier span').map(x => x.textContent).join() === counts.join(), 'summary counts');
  const keys = [];
  do {
    keys.push(...all('.db-open').map(x => x.dataset.card));
    if (q('.db-pager button:last-child').disabled) break;
    q('.db-pager button:last-child').click();
  } while (keys.length < rank.length);
  assert(keys.join() === rank.map(c => c.card).join(), 'home is not in upstream order');
  q('.db-tier').click();
  assert(all('.db-grade').every(x => x.dataset.tier === grades[0]), 'wrong grade');
  q('.db-tier').click();
  q('.db-open').click();
  await wait(() => q('.h-modal.open .db-source-note'));
  assert(q('.h-modal.open .db-source-note').textContent.includes(data.rank.patch), 'no card provenance');
  document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}));
  q('.db-rank-summary .db-heading button').click();
  await wait(() => q('.h-rank-detail .ccard .db-source-note'));
  const tiles = all('.h-rtile');
  assert(tiles.length === rank.length && tiles.every((v,i) =>
    v.dataset.name === rank[i].name && v.dataset.key === rank[i].card && v.dataset.tier === rank[i].tier &&
    (!v.querySelector('img') || v.querySelector('img').alt === rank[i].carry.name)), 'wall mismatch');
  assert(all('.h-rank-row').map(n => n.children.length).join() === counts.join(), 'wall bands');
  for (const i of [1,2,rank.length - 1,0]) {
    const tile = tiles[i];
    if (!tile || tile.classList.contains('sel')) continue;
    tile.click();
    await wait(() => q('.h-rank-detail .cc-name')?.innerText.replace(/\s/g,'') === rank[i].name.replace(/\s/g,''));
    assert(q('.h-rank-detail .db-source-note'), 'wrong card');
  }
  window.scrollTo({ top: 0, behavior: 'instant' });
  return {patch:data.rank.patch, total:keys.length, counts, first:rank.slice(0,3).map(c => c.name),
    inferred:rank.filter(c => c.auto_position).length};
})()