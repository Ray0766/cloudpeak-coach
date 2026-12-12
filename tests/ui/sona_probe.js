(async()=>{
  const q=s=>document.querySelector(s);
  const all=s=>[...document.querySelectorAll(s)];
  const set=(s,v,type='input')=>{const el=q(s); el.value=v; el.dispatchEvent(new Event(type,{bubbles:true}));};
  const wait=async fn=>{for(let i=0;i<120;i++){if(fn())return;await new Promise(ok=>setTimeout(ok,40));}
    throw Error('timeout '+fn+' '+document.body.innerText.slice(-125));};
  const terms=['合奏十七','合奏琴女十七','琴女','娑娜','Sona','合奏17','琴女 蒙多','合奏 琴女'];
  const input='.db-explore .app-search';
  for(const term of terms) {
    set(input,term);
    if(!q('.db-comp-name b')?.textContent.replace(/[·\s]/g,'').includes('合奏十七娑娜'))throw Error(term+' missed '+q('.db-table')?.innerText.slice(0,100));
  }
  set(input,'合奏十七');
  const matches=all('.db-comp-name b').map(x=>x.innerText);
  if(matches.length<2 || !q('.db-grade[data-tier="X"]'))throw Error('missing Sona variant');
  set('.db-tools select','featured','change');
  q('.db-open').click();
  await wait(()=>q('.h-modal.open .db-source-note')?.innerText.includes('44.8%'));
  const source=q('.h-modal.open .db-source-note').innerText;
  if(!source.includes('3.02')||!source.includes('71.7%')||!source.includes('时间'))throw Error('missing snapshot provenance');
  document.dispatchEvent(new KeyboardEvent('keydown',{key:'Escape'}));
  q('.db-row-actions button:nth-child(2)').click();
  await wait(()=>q('.db-side .db-pin'));
  q('.db-row-actions button:last-child').click();
  await wait(()=>all('.tp-hex.occupied').length===10);
  const slots=all('.tp-hex').flatMap((n,i)=>n.classList.contains('occupied')?[i]:[]);
  if(slots.join()!= '0,1,2,3,4,5,13,21,25,27')throw Error(slots.join());
  q('.db-tabs a[href="#collab"]').click();
  await wait(()=>all('.db-roster').length===40);
  set('.db-view-collab .app-search','15');
  if(all('.db-roster').length!==1)throw Error('group number filter');
  q('.db-tabs a[href="#"]').click();
  await wait(()=>q('.db-side .db-pin'));
  q('.db-row-actions button:nth-child(2)').click();
  await wait(()=>!q('.db-side .db-pin'));
  set(input,'');
  set('.db-tools select','variants','change');
  const variantCount=q('.db-pager span').innerText;
  set('.db-tools select','','change');
  set(input,'合奏十七');
  set('.db-tools select','featured','change');
  q('.db-open').click();
  await wait(()=>q('.h-modal.open .db-source-note'));
  return {matches,slots,variantCount,terms:terms.length};
})()
