import base64
from io import BytesIO
import wave
from playwright.sync_api import sync_playwright
from google_meet_plugin import edi_live, meet_bot


def test_synthetic_audio_reaches_virtual_mic_only():
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=meet_bot.chromium_executable(),args=['--autoplay-policy=no-user-gesture-required'])
        try:
            p=browser.new_page()
            p.route('**/*',lambda r:r.fulfill(content_type='text/html',body='<html></html>'))
            p.add_init_script('''window.RTCPeerConnection=class {
              constructor(){window.testPeer=this} getStats(){return new Map()}
              connectionState='connected';addEventListener(){} addTrack(){} close(){} createDataChannel(){return window.testChannel={readyState:'open',sent:[],send(text){this.sent.push(text)},close(){}}}
              createOffer(){return {}} setLocalDescription(){this.localDescription={sdp:'offer'};this.iceGatheringState='complete'}
            };''')
            p.add_init_script(path=edi_live.BRIDGE)
            p.goto('https://meet.google.com/abc-defg-hij')
            p.evaluate('''async()=>{const stream=await navigator.mediaDevices.getUserMedia({audio:true});
                const c=new AudioContext(); await c.resume();window.meter=c.createAnalyser();
                c.createMediaStreamSource(stream).connect(meter);
                window.peak=()=>{const a=new Float32Array(2048);meter.getFloatTimeDomainData(a);return Math.max(...a)};
            }''')
            buf=BytesIO()
            with wave.open(buf,'wb') as f:
                f.setparams((1,2,16000,0,'NONE',''))
                f.writeframes((b'\x00\x40'*20+b'\x00\xc0'*20)*800)
            assert p.evaluate('s=>__edi.local(s)',base64.b64encode(buf.getvalue()).decode())
            p.wait_for_function('peak()>0.1',timeout=2000)
            assert p.evaluate('__edi.localPlaying() && !__edi.active() && !__edi.playingAllowed()')
            p.evaluate('__edi.enable(false)')
            assert not p.evaluate('__edi.localPlaying()')
            p.wait_for_function('peak()<0.001',timeout=1500)
            p.evaluate('__edi.offer()')
            p.evaluate("__edi.turns('EDI');__edi.enable(true)")
            assert p.evaluate('s=>__edi.local(s,true)',base64.b64encode(buf.getvalue()).decode())
            p.wait_for_function('peak()>0.1',timeout=2000)
            assert p.evaluate('__edi.active() && __edi.localPlaying() && !__edi.playingAllowed()')
            p.evaluate('__edi.mute(true)')
            assert not p.evaluate('s=>__edi.local(s,true)',base64.b64encode(buf.getvalue()).decode())
            assert p.evaluate('__edi.active() && !__edi.localPlaying()')
            p.evaluate('__edi.mute(false)')
            assert p.evaluate('s=>__edi.local(s,true)',base64.b64encode(buf.getvalue()).decode())
            p.evaluate('__edi.interrupt()')
            p.wait_for_function('peak()<0.001',timeout=1500)
            assert p.evaluate('__edi.active() && !__edi.localPlaying() && !__edi.playingAllowed()')
            # Pass actual remote WebAudio through the virtual microphone, not only the gate flag.
            p.evaluate("""async()=>{
              __edi.turns('EDI',2);__edi.relay();__edi.enable(true);
              const c=new AudioContext();await c.resume();const out=c.createMediaStreamDestination();
              const osc=c.createOscillator();window.g=c.createGain();g.gain.value=0;
              osc.connect(g);g.connect(out);osc.start();testPeer.ontrack({track:out.stream.getAudioTracks()[0]});
              window.hear=text=>testChannel.onmessage({data:JSON.stringify({type:'input_transcript.added',item:{text}})});
              hear('Qual é a capital do Japão?');g.gain.value=.4;
              g.gain.setValueAtTime(0,c.currentTime+.55);
            }""")
            p.wait_for_function('peak()>0.1',timeout=4000)
            p.wait_for_function('async () => (await __edi.stats()).turnsWithAudio>0', timeout=2000)
            p.wait_for_function('!__edi.playingAllowed() && peak()<0.001',timeout=4000)
            p.evaluate('g.gain.setValueAtTime(.4,g.context.currentTime)')
            p.wait_for_timeout(250)
            assert p.evaluate('peak()<0.001 && __edi.active()')
            p.evaluate("hear('E qual é a da França?')")
            p.wait_for_function('peak()>0.1',timeout=2000)
            p.evaluate("testChannel.onmessage({data:JSON.stringify({type:'delegation.created',item:{type:'delegation',target:'client',id:'t1'}})})")
            p.wait_for_function('peak()<0.001 && __edi.active()',timeout=2000)
            # Short audio beginning BEFORE the transcript should survive a late turn signal.
            p.evaluate('g.gain.value=0')
            p.wait_for_timeout(350)
            p.evaluate('g.gain.setValueAtTime(.4,g.context.currentTime);g.gain.setValueAtTime(0,g.context.currentTime+.08)')
            p.wait_for_timeout(120)
            p.evaluate("hear('Olá, consegue me ouvir?')")
            p.wait_for_function('peak()>0.1',timeout=1000)
            p.wait_for_timeout(1200)
            assert p.evaluate('__edi.drain()')[0]['id']=='t1'
            # Natural mode: a delegation must not cut speech, even across a pause.
            p.evaluate("""()=>{
              __edi.turns('Lia','natural');__edi.enable(true);hear('Quero que abra o navegador ');
              g.gain.setValueAtTime(.4,g.context.currentTime);
              window.delegate=()=>testChannel.onmessage({data:JSON.stringify({type:'delegation.created',item:{type:'delegation',target:'client',id:'t2'}})});
            }""")
            p.wait_for_timeout(2450)
            p.evaluate("hear(', na página da linguagem Blood'); delegate()")
            assert p.evaluate('__edi.playingAllowed()')
            p.wait_for_timeout(1050)
            assert 'abra o navegador' in p.evaluate('__edi.drain()')[0]['text']
            # Preserve a full delegated request far beyond the historical 2,000-char cap.
            long_request='Abra no navegador a página de teste. '+('conteúdo completo ' * 180)+'fim.'
            p.evaluate('s=>hear(s)',long_request)
            p.evaluate("testChannel.onmessage({data:JSON.stringify({type:'delegation.created',item:{type:'delegation',target:'client',id:'t3'}})})")
            p.wait_for_timeout(1000)
            delegated=p.evaluate('__edi.drain()')[0]
            assert delegated['id']=='t3'
            assert delegated['text']==long_request
            long_output='Leia o texto completo. '+('resultado extenso ' * 180)+'fim.'
            p.evaluate('s=>__edi.say(s)',long_output)
            sent=p.evaluate("testChannel.sent.splice(0).map(x=>JSON.parse(x).content[0].text).join('')")
            assert sent==long_output
            p.evaluate("""()=>{for(let i=0;i<160;i++)testChannel.onmessage({data:JSON.stringify({type:'delegation.created',item:{type:'delegation',target:'client',id:'burst'+i}})});}""")
            assert p.evaluate('async()=> (await __edi.stats()).handoffs') == 163
            p.evaluate('g.gain.setValueAtTime(0,g.context.currentTime)')
            p.wait_for_timeout(2000)
            p.evaluate('g.gain.setValueAtTime(.4,g.context.currentTime)')
            p.wait_for_function('peak()>0.1',timeout=1000)
            p.evaluate("""()=>{__edi.working(true);
              testChannel.onmessage({data:JSON.stringify({type:'output_transcript.added',item:{text:'Ainda estou trabalhando nisso: encontrei a resposta e vou explicar.'}})})}""")
            p.wait_for_timeout(250)
            assert p.evaluate('peak()>0.1')
            p.evaluate("hear('Qual é seu nome?')")
            p.wait_for_function('peak()>0.1',timeout=1200)
            p.evaluate('__edi.mute(true)')
            p.wait_for_function('peak()<.001',timeout=1200)
            p.evaluate("__edi.mute(false);__edi.turns('Lia','natural');")
            p.wait_for_timeout(2300)
            p.evaluate("hear('Qual é seu nome?')")
            p.wait_for_function('peak()>0.1',timeout=1200)
            p.wait_for_timeout(2200)
            p.evaluate("hear('Ana, abra o relatório para mim')")
            p.wait_for_function('peak()<.001',timeout=1200)
            p.evaluate("hear('Lia, e o outro resultado?')")
            p.wait_for_function('peak()>0.1',timeout=1200)
            p.wait_for_timeout(2250)
            p.evaluate("hear('Não era com você')")
            p.wait_for_timeout(1100)
            correction=p.evaluate('__edi.drain()')[0]
            assert correction['controlOnly'] and correction['text']=='Não era com você'
            p.wait_for_timeout(1200)
            p.evaluate("hear('Lia, saia da meeting')")
            p.wait_for_timeout(1100)
            control=p.evaluate('__edi.drain()')[0]
            assert control['controlOnly'] and control['text']=='Lia, saia da meeting'
            p.evaluate("testChannel.onmessage({data:JSON.stringify({type:'delegation.created',item:{type:'delegation',target:'client',id:'exit-queued'}})})")
            p.wait_for_timeout(1050)
            urgent=p.evaluate('__edi.drain()')[0]
            assert urgent.get('controlOnly') and urgent['text']=='Lia, saia da meeting'
            p.evaluate("hear('Não saia da reunião')")
            p.wait_for_timeout(1100)
            assert not any(r.get('controlOnly') and 'Não' not in r['text'] for r in p.evaluate('__edi.drain()'))
            p.evaluate('__edi.close()')
        finally:
            browser.close()
