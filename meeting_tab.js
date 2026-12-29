// Executed only in the empty controller of the separate, ephemeral work Chrome.
async () => {
  const peer = new RTCPeerConnection({iceServers:[]});
  const capture = async () => {
    const selected = await navigator.mediaDevices.getDisplayMedia({
      video:{displaySurface:'browser',frameRate:{ideal:30}},
      audio:{suppressLocalAudioPlayback:true},selfBrowserSurface:'exclude',
      surfaceSwitching:'exclude',monitorTypeSurfaces:'exclude'
    });
    if (selected.getVideoTracks()[0]?.getSettings().displaySurface !== 'browser' ||
        !selected.getAudioTracks().length) {
      selected.getTracks().forEach(t=>t.stop()); throw Error('tab required');
    }
    return selected;
  };
  let current = await capture();
  for(const track of current.getTracks())peer.addTrack(track,current);
  window.changeTab = async () => {
    const next = await capture();
    for(const sender of peer.getSenders())await sender.replaceTrack(next.getTracks().find(t=>t.kind===sender.track.kind));
    current.getTracks().forEach(t=>t.stop()); current=next;
  };
  window.answer = d=>peer.setRemoteDescription(d);
  window.live = ()=>current.getTracks().every(t=>t.readyState==='live')&&!['failed','closed'].includes(peer.connectionState);
  await peer.setLocalDescription(await peer.createOffer());
  if(peer.iceGatheringState!=='complete')await new Promise(resolve=>peer.onicegatheringstatechange=()=>peer.iceGatheringState==='complete'&&resolve());
  return peer.localDescription.toJSON();
}
