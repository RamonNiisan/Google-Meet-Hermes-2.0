"""Controlled display transport tests; no real meetings or live endpoints."""
import base64
import time
from google_meet_plugin import meeting_stage

URL = 'https://meet.google.com/abc-defg-hij'
PNG = base64.b64encode(b'\x89PNG\r\n\x1a\n'+b'\x00\x00\x00\x0dIHDR'+b'\x00\x00\x00\x01\x00\x00\x00\x01'+b'\x08\x02\x00\x00\x00'+b'CRC!').decode('ascii')
PNG2 = base64.b64encode(b'\x89PNG\r\n\x1a\n'+b'\x00\x00\x00\x0dIHDR'+b'\x00\x00\x00\x02\x00\x00\x00\x01'+b'\x08\x02\x00\x00\x00'+b'CRC!').decode('ascii')


class FakePage:
    url = URL
    def __init__(self): self.encoded = 4; self.frames = []
    def evaluate(self, expression, arg=None):
        if '!!window.__meetingStage' in expression: return True
        if 'stats()' in expression:
            if getattr(self,'window_pending',False): return {'active':False,'encoded':self.encoded,'onAir':False}
            self.encoded += 1
            return {'active': True, 'encoded': self.encoded, 'onAir': True}
        if 'renderFrame' in expression: self.frames.append(arg); return None
        if 'window.__meetingStage?.stop()' in expression: return None
        return False


def poll(stage, timeout=2):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = stage.poll_display()
        if result is not None: return result
        time.sleep(.01)
    return None


def test_work_tab_action_future_reads_and_clicks_exact_tab(monkeypatch):
    from playwright.sync_api import Route
    from google_meet_plugin import meeting_display as display
    monkeypatch.setattr(display.socket,'getaddrinfo',lambda *a,**k:[(0,0,0,'',('93.184.216.34',443))])
    def offline(route,**kwargs):
        route.fulfill(content_type='text/html',body='<button id="go" onclick="document.body.innerText=\'DONE\'">go</button><p>WORK TAB</p>')
    monkeypatch.setattr(Route,'continue_',offline)
    stage=meeting_stage.Stage(FakePage(),URL)
    stage.start_display({'kind':'web','url':'https://example.org/?q=meet#section'})
    source=stage._display
    future=stage.tab_action({'action':'read'})
    assert not future.done()
    result=future.result(timeout=10)
    assert 'WORK TAB' in result['text']
    assert any(x['selector']=='#go' for x in result['controls'])
    clicked=stage.tab_action({'action':'click','selector':'#go'})
    assert clicked.result(timeout=10)['text']=='DONE'
    stage.stop()


def test_stage_display_api_rejects_unsafe_web_and_returns_once():
    stage = meeting_stage.Stage(FakePage(), URL)
    stage.start_display({'kind': 'web', 'url': 'file:///etc/passwd'})
    assert poll(stage) == {'ok': False, 'kind': 'web', 'error': 'url_not_allowed'}
    assert stage.poll_display() is None


def test_document_frames_are_unadorned_and_confirmed_once():
    page=FakePage();stage=meeting_stage.Stage(page,URL)
    stage.start_display({'kind':'document','pages':[PNG]})
    assert poll(stage) == {'ok':True,'kind':'document','error':None}
    assert page.frames == [PNG]
    assert stage.poll_display() is None


def test_document_scroll_turns_page_and_stop_is_idempotent():
    page=FakePage();stage=meeting_stage.Stage(page,URL)
    stage.start_display({'kind':'document','pages':[PNG,PNG2]})
    assert poll(stage) == {'ok':True,'kind':'document','error':None}
    stage.start_display({'kind':'scroll','delta':600})
    assert poll(stage) == {'ok':True,'kind':'scroll','error':None}
    assert len(page.frames)==2
    assert stage.stop() is None
    assert stage.stop() is None


def test_routed_synthetic_work_tab_scroll_changes_real_meet_canvas_frames():
    from playwright.sync_api import sync_playwright
    from google_meet_plugin import meet_bot
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=meet_bot.chromium_executable(),headless=True)
        try:
            meet=browser.new_page()
            meet.route('**/*',lambda route:route.fulfill(content_type='text/html',body='''
              <button aria-label="Share screen" onclick="start()">Share screen</button>
              <button aria-label="You are presenting">presenting</button><video autoplay muted></video>'''))
            meet.add_init_script(path=meeting_stage.SCRIPT);meet.goto(URL)
            meet.evaluate('''()=>{const a=new RTCPeerConnection(),b=new RTCPeerConnection();
              b.ontrack=e=>document.querySelector('video').srcObject=e.streams[0];
              const desc=async(pc,d)=>{await pc.setLocalDescription(d);
                if(pc.iceGatheringState!=='complete')await new Promise(r=>pc.onicegatheringstatechange=()=>pc.iceGatheringState==='complete'&&r());
                return pc.localDescription};
              window.start=async()=>{const s=await navigator.mediaDevices.getDisplayMedia({video:true});
                a.addTrack(s.getVideoTracks()[0],s);await b.setRemoteDescription(await desc(a,await a.createOffer()));
                await a.setRemoteDescription(await desc(b,await b.createAnswer()))};
              window.frame=()=>{const v=document.querySelector('video');if(v.readyState<2)return '';
                const c=document.createElement('canvas');c.width=1280;c.height=720;c.getContext('2d').drawImage(v,0,0);return c.toDataURL()};}''')
            work=browser.new_page(viewport={'width':1280,'height':720})
            work.route('**/*',lambda route:route.fulfill(content_type='text/html',body='''
              <main style="height:2200px;background:linear-gradient(#ff0000,#0000ff)">
              <h1>FIRST SCREEN</h1><div style="margin-top:1500px;font-size:40px">AFTER SCROLL</div></main>''')
                if route.request.url=='http://display.test/' else route.abort())
            work.goto('http://display.test/')
            cdp=work.context.new_cdp_session(work)
            first=base64.b64decode(cdp.send('Page.captureScreenshot',{'format':'png'})['data'])
            work.evaluate('window.scrollTo(0,600)')
            second=base64.b64decode(cdp.send('Page.captureScreenshot',{'format':'png'})['data'])
            assert first != second
            stage=meeting_stage.Stage(meet,URL)
            stage.start_display({'kind':'document','pages':[base64.b64encode(first).decode(),base64.b64encode(second).decode()]})
            result=poll(stage,8)
            assert result=={'ok':True,'kind':'document','error':None}
            meet.wait_for_function('frame()!==""',timeout=5000)
            before=meet.evaluate('frame()')
            stage.start_display({'kind':'scroll','delta':600})
            assert poll(stage,5)=={'ok':True,'kind':'scroll','error':None}
            meet.wait_for_function('frame()!==""',timeout=5000)
            after=meet.evaluate('frame()')
            assert before!=after
            stage.stop()
            assert stage.stats()['active'] is False
        finally:browser.close()


def test_room_keeps_work_tab_live_after_receipt(monkeypatch):
    from playwright.sync_api import sync_playwright, Route
    from google_meet_plugin import meet_bot, meeting_display as display, meeting_room as room
    site='https://example.org:8443/search?q=aba#teste'
    monkeypatch.setattr(display.socket,'getaddrinfo',lambda *a,**k:[(0,0,0,'',('93.184.216.34',443))])
    def offline(route,**kwargs):
        if route.request.url.endswith('/second'):
            route.fulfill(content_type='text/html',body="<title>Second</title><body style='background:blue'>Other tab</body>")
            return
        assert route.request.url==site.split('#')[0]
        route.fulfill(content_type='text/html',body="""<body style='margin:0;background:blue'>
          <div style='height:600px;background:red'><button id='go' onclick="this.parentElement.style.background='yellow';this.innerText='OK';const a=new AudioContext(),o=a.createOscillator();o.connect(a.destination);o.start();window.open('/second')">Teste</button></div><div style='height:1500px'></div>
          <script>onscroll=()=>{if(scrollY>0)setTimeout(()=>document.body.style.background='lime',1600)}</script>""")
    monkeypatch.setattr(Route,'continue_',offline)
    monkeypatch.setattr(room,'audience',lambda *a:None)
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=meet_bot.chromium_executable(),headless=True)
        try:
            meet=browser.new_page()
            meet.route('**/*',lambda route:route.fulfill(content_type='text/html',body='''
              <button aria-label="Share screen" onclick="start()">Share screen</button>
              <button aria-label="You are presenting">presenting</button><video autoplay muted></video>'''))
            from google_meet_plugin import edi_live
            meet.add_init_script(script='window.ReceiverPeer=window.RTCPeerConnection;'+edi_live.BRIDGE.read_text()+'\n'+meeting_stage.SCRIPT.read_text())
            meet.goto(URL)
            meet.evaluate('''()=>{const a=new RTCPeerConnection(),b=new ReceiverPeer();
              b.ontrack=e=>{document.querySelector('video').srcObject=e.streams[0];
                if(e.track.kind==='audio'){
                  const ctx=new AudioContext();ctx.resume();const meter=ctx.createAnalyser();
                  ctx.createMediaStreamSource(new MediaStream([e.track])).connect(meter);
                  window.audible=()=>{const samples=new Float32Array(1024);meter.getFloatTimeDomainData(samples);return samples.some(x=>Math.abs(x)>.02)};
                }};
              const desc=async(pc,d)=>{await pc.setLocalDescription(d);
                if(pc.iceGatheringState!=='complete')await new Promise(r=>pc.onicegatheringstatechange=()=>pc.iceGatheringState==='complete'&&r());
                return pc.localDescription};
              window.start=async()=>{const s=await navigator.mediaDevices.getDisplayMedia({video:true});
                window.shareCount=(window.shareCount||0)+1;
                s.getTracks().forEach(t=>a.addTrack(t.clone(),s));await b.setRemoteDescription(await desc(a,await a.createOffer()));
                await a.setRemoteDescription(await desc(b,await b.createAnswer()))};
              window.frame=()=>{const v=document.querySelector('video');if(v.readyState<2)return '';
                const c=document.createElement('canvas');c.width=1280;c.height=720;c.getContext('2d').drawImage(v,0,0);return c.toDataURL()};}''')
            stage=meeting_stage.Stage(meet,URL)
            wake=room.Wake(True,shared=True,local_search=True)
            def pump(channel,spec=None):
                if spec:wake.displays.append(('j',spec))
                results=[]
                end=time.monotonic()+8
                while time.monotonic()<end:
                    results+=room.advance_display(wake,meet,stage,None)
                    rgb=meet.evaluate("""()=>{const v=document.querySelector('video');if(v.readyState<2)return [0,0,0];
                        const c=document.createElement('canvas').getContext('2d');c.drawImage(v,0,0,100,100);
                        return [...c.getImageData(50,50,1,1).data]}""")
                    if rgb[channel]>185 and (not spec or results):break
                    meet.wait_for_timeout(80)
                assert rgb[channel]>185,(rgb,results,stage.stats())
                assert results==([dict(id='j',status='completed',display_ok=True)] if spec else [])
            try:
                pump(0,dict(kind='web',url=site))
                assert stage.tab_action(dict(action='click',selector='#go')).result(8)['text']=='OK'
                pump(1)
                meet.wait_for_function('window.audible?.()',timeout=6000)
                assert meet.evaluate('async()=> (await __edi.stats()).receivers')==0
                tabs=stage.tab_action(dict(action='tabs')).result(8)['text']
                assert len(tabs)==2 and tabs[0]['current']
                assert stage.tab_action(dict(action='switch',index=1)).result(8)['title']=='Second'
                pump(2)
                assert stage.tab_action(dict(action='switch',index=0)).result(8)['ok']
                pump(0)
                pump(2,dict(kind='scroll',delta=600))
                pump(1)  # asynchronous change, no new request or screenshot from the test
                pump(0,dict(kind='scroll',delta=-600))
                assert stage.tab_action(dict(action='scroll',delta=1000)).result(8)['ok']
                assert stage.tab_action(dict(action='open',url='https://example.org:8443/second')).result(8)['ok']
                pump(2)
                import io
                from PIL import Image
                def frame(color):
                    buf=io.BytesIO();Image.new('RGB',(320,180),color).save(buf,format='PNG')
                    return base64.b64encode(buf.getvalue()).decode()
                pump(0,dict(kind='document',pages=[frame('red'),frame('lime')]))
                meet.wait_for_function('!window.audible()',timeout=4000)
                pump(1,dict(kind='scroll',delta=600))
                pump(2,dict(kind='document',pages=[frame('blue')]))
                pump(0,dict(kind='web',url=site))
                assert meet.evaluate('shareCount')==1
                assert stage.stats()['encoded']>0
            finally:stage.stop()
            assert not stage.stats()['active']
        finally:browser.close()


def test_lazy_document_not_preloaded_or_capped():
    indexes=[]
    class Pages:
        def __len__(self):return 1000
        def __getitem__(self,index):indexes.append(index);return PNG
    page=FakePage();stage=meeting_stage.Stage(page,URL)
    stage.start_display(dict(kind='document',pages=Pages()))
    assert poll(stage)['ok'] and indexes==[0]
    stage.start_display(dict(kind='scroll',delta=900))
    assert poll(stage)['ok'] and indexes==[0,1]
    stage.stop()


def test_document_reverse_after_advance():
    page=FakePage();stage=meeting_stage.Stage(page,URL)
    for spec in [dict(kind='document',pages=[PNG,PNG2]),dict(kind='scroll',delta=600),dict(kind='scroll',delta=-600)]:
        stage.start_display(spec)
        assert poll(stage)['ok']
    assert page.frames==[PNG,PNG2,PNG]
