// Dedicated work tab (native audio/video), document canvas or user-selected window.
(() => {
  if (self!==top || location.origin!=='https://meet.google.com' || !/^\/[a-z]{3}-[a-z]{4}-[a-z]{3}$/.test(location.pathname) || window.__meetingStage) return;
  const path=location.pathname, canvas=document.createElement('canvas');
  canvas.width=1280;canvas.height=720;
  const g=canvas.getContext('2d',{alpha:false}), pcs=new Set();
  let stream,windowStream,revision=0,until=0,body='',bitmap=null,timer,frames=0,rawFrame=false,windowMode=false,windowFailure=false,windowGeneration=0;
  let relay=null,tab=null;
  const Peer=window.RTCPeerConnection;
  const RelayPeer=window[Symbol.for('meet.work.peer')] || Peer;
  const approvedTrackIds=new Set(), clones=new Set();
  let player=null,audio=null,mix=null,input=null,tabFrames=0,full=false;
  // Associate only descendants of the granted display track (never camera or mic).
  function watch(t){
    approvedTrackIds.add(t.id);
    const clone=t.clone.bind(t);
    Object.defineProperty(t,'clone',{configurable:true,value(){const copy=clone();clones.add(copy);watch(copy);return copy;}});
    t.addEventListener('ended',()=>approvedTrackIds.delete(t.id),{once:true});
  }
  function detachTab(){
    if(player){player.pause();player.srcObject=null;player=null;}
    input?.disconnect();input=null;
    tab?.getTracks().forEach(t=>t.stop());relay?.close();relay=tab=null;
  }
  function startAudio(){
    if(!audio){audio=new AudioContext();mix=audio.createMediaStreamDestination();}
    audio.resume().catch(()=>{});
  }
  function displayTab(){
    if(player)return;
    player=document.createElement('video');player.muted=true;player.playsInline=true;
    player.srcObject=tab;player.play().catch(()=>{});
    startAudio();input=audio.createMediaStreamSource(tab);input.connect(mix);
    bitmap?.close();bitmap=null;rawFrame=false;body=[];tabFrames=0;
  }
  const nativeDisplay=navigator.mediaDevices.getDisplayMedia.bind(navigator.mediaDevices);
  window.RTCPeerConnection=class extends Peer {
    constructor(...args){super(...args);pcs.add(this);this.addEventListener('connectionstatechange',()=>{if(this.connectionState==='closed')pcs.delete(this);});}
  };
  function paint(){
    if(player){
      if(player.readyState>=2 && player.videoWidth){
        g.drawImage(player,0,0,1280,720);tabFrames++;frames++;
      }
      return;
    }
    if(rawFrame){
      g.fillStyle='#000';g.fillRect(0,0,1280,720);
      if(bitmap){
        const k=Math.min(1280/bitmap.width,720/bitmap.height);
        g.drawImage(bitmap,(1280-bitmap.width*k)/2,(720-bitmap.height*k)/2,bitmap.width*k,bitmap.height*k);
      }
      frames++;return;
    }
    g.fillStyle='#071529';g.fillRect(0,0,1280,720);
    g.fillStyle='#73e6ff';g.font='bold 23px sans-serif';g.fillText('REUNIÃO    /    APRESENTAÇÃO',72,70);
    if(bitmap){
      const scale=Math.min(1200/bitmap.width,590/bitmap.height);
      g.drawImage(bitmap,(1280-bitmap.width*scale)/2,90,bitmap.width*scale,bitmap.height*scale);
    }else{
      g.fillStyle='#f3f7ff';g.font='36px sans-serif';let y=150;
      for(const line of body){g.fillText(line,72,y,1136);y+=50;}
    }
    g.fillStyle='#bfaaff';g.fillRect(72,680,1136,3);
    g.fillStyle='#73e6ff';g.fillText(String(revision),1150,70);
    frames++;
  }
  function stop(){
    detachTab();audio?.close().catch(()=>{});audio=mix=null;
    for(const track of clones)track.stop();clones.clear();
    until=0;windowMode=false;windowGeneration++;approvedTrackIds.clear();clearInterval(timer);body=[];rawFrame=false;bitmap?.close();bitmap=null;paint();
    for(const t of [...(stream?.getTracks()||[]),...(windowStream?.getTracks()||[])]){t.stop();t.dispatchEvent(new Event('ended'));}
    stream=windowStream=null;
  }
  navigator.mediaDevices.getDisplayMedia=async(options={})=>{
    if(windowMode){
      const generation=windowGeneration;
      try{
        const selected=await nativeDisplay({video:{displaySurface:'window'},audio:false});
        const track=selected.getVideoTracks()[0];
        if(generation!==windowGeneration||!windowMode){
          for(const t of selected.getTracks())t.stop();windowFailure=true;
          throw new DOMException('Selection revoked','NotAllowedError');
        }
        if(!track || track.getSettings().displaySurface!=='window'){
          for(const t of selected.getTracks())t.stop();windowMode=false;windowFailure=true;
          throw new DOMException('Window only','NotAllowedError');
        }
        windowMode=false;windowStream=selected;approvedTrackIds.add(track.id);
        track.addEventListener('ended',()=>{windowStream=null;approvedTrackIds.delete(track.id);});
        return selected;
      }catch(e){windowMode=false;windowFailure=true;throw e;}
    }
    if(location.pathname!==path || performance.now()>until || !until || stream)throw new DOMException('No approved board','NotAllowedError');
    // The video sender survives transitions; only its input changes. Never
    // send microphone audio on this stream. A document disconnects tab audio.
    until=0;stream=canvas.captureStream(30);const t=stream.getVideoTracks()[0];
    watch(t);t.contentHint='detail';
    if(full || tab){startAudio();stream.addTrack(mix.stream.getAudioTracks()[0]);}
    timer=setInterval(paint,1000/30);paint();return stream;
  };
  const onAir=()=>[...document.querySelectorAll('button[aria-label]')].some(b=>
          /^(you are presenting|stop presenting|você está apresentando|parar de apresentar)\b/i.test(b.ariaLabel||b.getAttribute('aria-label')));
  window.__meetingStage={
    onAir,
    enableFull(){full=true;},
    clearSource(){
      if(location.pathname!==path)throw Error('room changed');
      detachTab();bitmap?.close();bitmap=null;body=[];rawFrame=true;paint();
    },
    async acceptTab(offer){
      if(location.pathname!==path || relay)throw Error('not available');
      const peer=relay=new RelayPeer({iceServers:[]});
      const tracks=tab=new MediaStream();peer.ontrack=e=>tracks.addTrack(e.track);
      await peer.setRemoteDescription(offer);
      await peer.setLocalDescription(await peer.createAnswer());
      if(peer.iceGatheringState!=='complete')await new Promise(resolve=>peer.onicegatheringstatechange=()=>peer.iceGatheringState==='complete'&&resolve());
      if(peer!==relay)throw Error('revoked');
      return peer.localDescription.toJSON();
    },
    readyTab(){
      if(!tab||relay.connectionState!=='connected'||tab.getTracks().length!==2||tab.getVideoTracks()[0].muted)return false;
      displayTab();paint();
      if(!tabFrames)return false;
      if(!stream)until=performance.now()+5000;
      return true;
    },
    async renderFrame(png){
      if(location.pathname!==path)throw Error('room changed');
      const data=Uint8Array.from(atob(png),c=>c.charCodeAt(0));
      const next=await createImageBitmap(new Blob([data],{type:'image/png'}));
      detachTab();bitmap?.close();bitmap=next;rawFrame=true;revision++;paint();
      if(!stream)until=performance.now()+5000;
    },
    get windowFailure(){return windowFailure;},
    armWindow(){windowGeneration++;windowFailure=false;windowMode=true;},
    async render({text,png}){
      if(location.pathname!==path)throw Error('room changed');
      const lines=[];let next=null;
      if(png){
        const data=Uint8Array.from(atob(png),c=>c.charCodeAt(0));
        next=await createImageBitmap(new Blob([data],{type:'image/png'}));
      }else{
        g.font='36px sans-serif';
        for(const par of text.split('\n')){
          let line='';for(const word of par.split(/\s+/)){
            const candidate=line?line+' '+word:word;
            if(line && g.measureText(candidate).width>1136){lines.push(line);line=word;}else line=candidate;
          }lines.push(line);
        }
        if(lines.length>10)throw Error('Split into shorter slides');
      }
      detachTab();rawFrame=false;bitmap?.close();bitmap=next;body=lines;revision++;paint();
      if(!stream)until=performance.now()+5000;
    },stop,
    async stats(){
      let sent=0,encoded=0,videoTracks=0,liveVideo=false;
      for(const pc of pcs){
        for(const s of pc.getSenders()){
          if(!s.track||!approvedTrackIds.has(s.track.id)||s.track.kind!=='video'||s.track.readyState!=='live')continue;
          videoTracks++;liveVideo=true;
          const reports=await s.getStats().catch(()=>new Map());
          for(const r of reports.values())if(r.type==='outbound-rtp'&&(r.kind||r.mediaType)==='video'){
            sent+=r.bytesSent||0;encoded+=r.framesEncoded||0;
          }
        }
      }
      return {revision,frames,tabFrames,active:stream?.getVideoTracks()[0]?.readyState==='live'||liveVideo,sent,encoded,videoTracks,
        onAir:onAir()};
    }
  };
})();
