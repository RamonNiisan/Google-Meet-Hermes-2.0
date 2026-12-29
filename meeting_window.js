(() => {
  const key=location.hash.slice(1);
  history.replaceState(null,'','/');
  const start=document.querySelector('#start'), end=document.querySelector('#end'), status=document.querySelector('#status');
  const send=body=>fetch('/frame',{method:'POST',headers:{'X-Pair':key},body,keepalive:!body});
  const onlyTab=start.dataset.tabOnly==='true';
  let stream, closed=false;
  function stop(){
    if(closed)return;
    closed=true;end.disabled=true;
    stream?.getTracks().forEach(t=>t.stop());
    send(null).catch(()=>{});
    status.textContent='Transmissão local encerrada. Para escolher outra janela, solicite um novo link no atalho.';
  }
  if(!/^[a-zA-Z0-9_-]{43}$/.test(key)){start.disabled=true;status.textContent='Use o link completo do atalho.';return;}
  end.onclick=stop;
  window.addEventListener('pagehide',stop);
  start.onclick=async()=>{
    start.disabled=true;
    try{
      stream=await navigator.mediaDevices.getDisplayMedia({video:onlyTab?{displaySurface:'browser'}:true,audio:false,monitorTypeSurfaces:'exclude',selfBrowserSurface:'exclude',surfaceSwitching:'exclude'});
      const track=stream.getVideoTracks()[0];
      const allowed=()=>(onlyTab?['browser']:['window','browser']).includes(track.getSettings().displaySurface);
      if(!allowed())throw Error('window_required');
      track.onended=stop;end.disabled=false;
      const v=document.createElement('video'), c=document.createElement('canvas');
      v.muted=true;v.srcObject=stream;await v.play();
      while(!closed&&allowed()&&track.readyState==='live'&&!track.muted){
        const scale=Math.min(1,1440/v.videoWidth,900/v.videoHeight);
        c.width=Math.floor(v.videoWidth*scale);c.height=Math.floor(v.videoHeight*scale);
        c.getContext('2d').drawImage(v,0,0,c.width,c.height);
        const blob=await new Promise(done=>c.toBlob(done,'image/jpeg',.88));
        if(closed||!blob||!allowed()||track.readyState!=='live'||track.muted||!(await send(blob)).ok)break;
        status.textContent='Enviando a imagem. Confira a confirmação no chat da reunião.';
        await new Promise(resolve=>setTimeout(resolve,340));
      }
    }catch{}finally{stop();}
  };
})();
