// Private Meet room. Listen only to the exact captions region, never the chat.
(() => {
  const seen=new WeakMap(), pending=new Map(), published=new WeakMap();
  let last;
  let region;
  function update(node,speaker,text,endpoint=null,structured=false){
    text=(text||'').trim();speaker=(speaker||'').trim();
    if(!text || node.closest('button,[role=button],[role=menu]'))return;
    const prev=seen.get(node);
    if(prev && prev.speaker===speaker && prev.text===text && prev.endpoint===endpoint)return;
    const rec={speaker,text,endpoint,structured,ts:Date.now(),changed:performance.now()};
    seen.set(node,rec);pending.set(node,rec);
  }
  function one(nodes){
    // Meet can decorate a single label twice. Never collapse separate siblings.
    return nodes.length>0 && [...nodes].every((n,i)=>!i ||
      (nodes[i-1].contains(n) && n.innerText.trim()===nodes[0].innerText.trim()));
  }
  function scan(){
    if(!region)return;
    const rows=region.querySelectorAll('.nMcdL,.CNusmb,.TBMuR,div[jsname="dsyhDe"]');
    let found=false;
    for(const row of rows){
      const txt=row.querySelector('.ygicle,.bh44bd,span[jsname="tgaKEf"],.iTTPOb');
      if(!txt)continue;
      const who=row.querySelector('.NWpY1d,.KcIKyf,.zs7s8d,span[jsname="YSxPC"]');
      // Never infer an endpoint from a label, outer container or a neighbouring tile.
      const endpoint=row.getAttribute('data-participant-id')||null;
      // Meet may omit the repeated speaker label. Keep only an ID from this row;
      // the controller still has to match an independently established session.
      const single=(!who ? !!endpoint : one(row.querySelectorAll('.NWpY1d,.KcIKyf,.zs7s8d,span[jsname="YSxPC"]'))) &&
        one(row.querySelectorAll('.ygicle,.bh44bd,span[jsname="tgaKEf"],.iTTPOb'));
      update(txt,who?.innerText,txt.innerText,single?endpoint:null,single);found=true;
    }
    if(found)return;
    const copy=region.cloneNode(true);
    copy.querySelectorAll('button,svg,style,script,[role=button],[role=menu],[aria-hidden=true]').forEach(n=>n.remove());
    if(!copy.textContent.trim())return;
    const lines=(region.innerText||'').split('\n').map(l=>l.trim()).filter(l=>l && copy.textContent.includes(l));
    if(lines.length)update(region,lines.length===2?lines[0]:'',lines.length===2?lines[1]:lines.join(' '));
  }
  const observer=new MutationObserver(scan);
  function attach(){
    const el=document.querySelector('[role=region][aria-label="Captions"]');
    if(region===el)return;
    observer.disconnect();region=el;
    if(region){observer.observe(region,{childList:true,subtree:true,characterData:true});scan();}
  }
  attach();
  window.__hermesMeetDrain=(force=false)=>{
    attach();const out=[];
    for(const [node,rec] of pending){
      if(!force && node.isConnected && performance.now()-rec.changed<1200)continue;
      pending.delete(node);
      // Meet continues the same speaker's paragraph across pauses, sometimes in a new node.
      const prev=published.get(node)||last;
      let text=rec.text;
      if(prev && prev.speaker===rec.speaker && prev.endpoint===rec.endpoint){
        const prefix=prev.text.replace(/[.!?,;: ]+$/u,'');
        if(prefix && rec.text.length>prev.text.length && rec.text.startsWith(prefix) &&
           /[.!?,;:\s]/u.test(rec.text[prefix.length])){
          text=rec.text.slice(prefix.length).replace(/^[.!?,;:\s]+/u,'');
        }
      }
      last=rec;published.set(node,rec);
      if(text)out.push({speaker:rec.speaker,text,ts:rec.ts,stable:true,endpoint:rec.endpoint,structured:rec.structured});
    }
    return out;
  };
})();
