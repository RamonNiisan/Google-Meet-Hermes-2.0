"""Two local WebRTC peers. No real Meet document or network request."""
from playwright.sync_api import sync_playwright
from google_meet_plugin import meet_bot, meeting_stage as stage, meeting_config as config


def test_received_board_and_portable_chat(tmp_path):
    config.save('demo@example.org','Alex Silva','Lia Azul')
    url='https://meet.google.com/abc-defg-hij'
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=meet_bot.chromium_executable())
        try:
            p=browser.new_page()
            p.route('**/*',lambda route:route.fulfill(content_type='text/html',body='''
                <button onclick="start()">Share screen</button><video autoplay muted></video>
                <section><div role="log" id="feed"></div><textarea aria-label="Send a message"></textarea></section>'''))
            p.add_init_script(path=stage.SCRIPT)
            p.goto(url)
            p.evaluate('''()=>{
              const a=new RTCPeerConnection(), b=new RTCPeerConnection();
              window.closeTest=()=>{a.close();b.close()};
              const v=document.querySelector('video');
              b.ontrack=e=>{v.srcObject=e.streams[0]};
              const desc=async(pc,d)=>{
                await pc.setLocalDescription(d);
                if(pc.iceGatheringState!=='complete')await new Promise(resolve=>{
                  pc.onicegatheringstatechange=()=>{if(pc.iceGatheringState==='complete')resolve()};
                });
                return pc.localDescription;
              };
              window.start=async()=>{
                const stream=await navigator.mediaDevices.getDisplayMedia({video:true});
                a.addTrack(stream.getVideoTracks()[0],stream);
                await b.setRemoteDescription(await desc(a,await a.createOffer()));
                await a.setRemoteDescription(await desc(b,await b.createAnswer()));
              };
              const c=document.createElement('canvas');c.width=1280;c.height=720;
              const ctx=c.getContext('2d',{willReadFrequently:true});
              window.white=()=>{
                if(v.readyState<2)return 0;
                ctx.drawImage(v,0,0,1280,720);
                let n=0;const data=ctx.getImageData(70,95,1100,490).data;
                for(let i=0;i<data.length;i+=4)if(data[i]>180&&data[i+1]>180&&data[i+2]>180)n++;
                return n;
              };
            }''')
            display=stage.Stage(p,url)
            assert not display.incoming()
            p.evaluate('''()=>{for(let i=0;i<15;i++){
              const msg=document.createElement('div');msg.dataset.messageId=String(i);
              msg.innerText='@Lia Azul, compare a fonte '+i;feed.append(msg);
            }}''')
            display.room_mode='full'
            batch=display.incoming()
            assert [row[1] for row in batch]==['@Lia Azul, compare a fonte '+str(i) for i in range(15)]
            p.evaluate('''()=>{let msg=document.createElement('div');msg.dataset.messageId='long';
              msg.innerText='@Lia Azul, leia '+('trecho '.repeat(350))+String.fromCharCode(10)+'final';feed.append(msg)}''')
            assert display.incoming()[0][1].endswith('final')
            display.show('DEMONSTRAÇÃO — PÁGINA UM\nÁgua, sol e vento. Conteúdo público de teste.')
            p.wait_for_function('white()>1400',timeout=8000)
            before=display.stats()
            display.show('OK')
            p.wait_for_function('white()>10 && white()<1200',timeout=5000)
            # Chrome may return a cached sender report even after the receiver
            # decoded the new pixels. Require both signals, in either order.
            p.wait_for_function("""async before=>{
                const s=await __meetingStage.stats();
                return s.encoded>before.encoded && s.sent>before.sent && s.revision===2;
            }""",arg=before,timeout=5000)
            after=display.stats()
            assert after['encoded']>before['encoded'] and after['sent']>before['sent'] and after['revision']==2
            display.stop()
            assert not display.stats()['active']
            p.evaluate('closeTest()')
        finally:browser.close()
