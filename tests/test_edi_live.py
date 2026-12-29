import json
import pytest
from google_meet_plugin import tools, process_manager as pm, meet_bot as bot

URL = 'https://meet.google.com/abc-defg-hij'

@pytest.mark.parametrize('mode', ['edi', 'codex-live'])
def test_local_modes(monkeypatch, mode):
    monkeypatch.setattr(pm, 'start', lambda **kw: dict(ok=True, **kw))
    out = json.loads(tools.handle_meet_join({'mode': mode, 'url': URL}))
    assert out.get('mode') == mode and not out.get('auth_state')
    for bad in ({'node':'auto'}, {'use_saved_auth':True}):
        assert not json.loads(tools.handle_meet_join({'mode':mode, 'url':URL, **bad})).get('ok')

@pytest.mark.parametrize('url', [URL+'?authuser=1', URL+'#x', URL+'/other','https://meet.google.com/new'])
def test_fixed_identity(url):
    from google_meet_plugin import edi_live as live
    assert not live.valid_room(url)
    assert live.valid_room(URL)


def test_no_api_fallback(monkeypatch):
    from google_meet_plugin import edi_live as live
    from speech.voice import live as core
    monkeypatch.setattr(core,'_chatgpt_sign_in',lambda read_only: None)
    with pytest.raises(live.Refused,match='codex_login'):
        live.exchange('offer')


def test_lease_and_profile(tmp_path, monkeypatch):
    from google_meet_plugin import edi_live as live
    monkeypatch.setattr(live,'get_hermes_home',lambda: tmp_path)
    with pytest.raises(live.Refused): live.profile()
    d=tmp_path/'bot-desktop'/'edi-google'
    d.mkdir(parents=True,mode=0o700)
    (d/'Default').mkdir()
    assert live.profile()==d
    d.chmod(0o755)
    with pytest.raises(live.Refused): live.profile()


def test_bridge_no_room_audio_before_activation():
    from google_meet_plugin import edi_live as live
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b=pw.chromium.launch(executable_path=bot.chromium_executable(),args=['--autoplay-policy=no-user-gesture-required'])
        try:
            t=b.new_page();t.route('https://meet.google.com/**',lambda r:r.fulfill(content_type='text/html',body='<html></html>'))
            t.add_init_script(path=live.BRIDGE);t.goto(URL)
            assert t.evaluate('async()=>{const m=await navigator.mediaDevices.getUserMedia({audio:true});return m.getAudioTracks().length===1 && !m.getVideoTracks().length}')
            assert t.evaluate('async()=>{let s=await window.__edi.offer();return s.includes("m=audio") && s.includes("m=application") && !s.includes("m=video")}')
            assert not t.evaluate('window.__edi.active()')
            assert t.evaluate('async()=> (await __edi.stats()).roomPackets')==0
            assert t.evaluate('async()=> (await __edi.stats()).roomPlaying')==0
            assert t.evaluate('async()=> (await __edi.stats()).mixes')==0
            assert t.evaluate('''async()=>{const c=new AudioContext();const g=c.createGain();g.connect(c.destination);g.connect(c.destination);return (await __edi.stats()).mixes}''')==1
            assert not t.evaluate('__edi.active()')
        finally: b.close()


def test_check_party_no_chat_spoof():
    from google_meet_plugin import edi_live as live
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b=pw.chromium.launch(executable_path=bot.chromium_executable())
        try:
            t=b.new_page()
            t.set_content('<button aria-label="Show everyone - 2 participants"></button><div>Alex</div>')
            assert not t.evaluate(live.party_script())['ownerPresent']
            t.set_content('<button aria-label="Show everyone - 2 participants"></button><div data-participant-id="1">Alex Silva</div>')
            assert t.evaluate(live.party_script())['ownerPresent'] and t.evaluate(live.party_script())['count']==2
            two='<div data-participant-id="1">Alex Silva</div><div data-participant-id="2">You</div>'
            t.set_content('<button aria-label="Open the People panel (2)"></button>'+two)
            assert t.evaluate(live.party_script())['count']==2
            t.set_content(two)
            assert t.evaluate(live.party_script())['count']==0
            t.set_content('<button data-tooltip="View participants">3</button>'+two)
            assert t.evaluate(live.party_script())['count']==3
            t.set_content('<button aria-label="Meeting details"></button><button>2</button><button aria-label="Audio settings"></button>'+two)
            assert t.evaluate(live.party_script())['count']==2
            t.set_content('<button>2</button>'+two)
            assert t.evaluate(live.party_script())['count']==0
        finally: b.close()


def test_transcription_interstitial_only():
    from google_meet_plugin import edi_live as live
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b=pw.chromium.launch(executable_path=bot.chromium_executable())
        try:
            t=b.new_page()
            for msg,ok in [('This video call is being transcribed',True),('This video call is being recorded',False),('Join now',False)]:
                t.set_content(f'<div role="dialog">{msg}<button onclick="this.remove()">Join now</button></div>')
                assert live.confirm_transcription_notice(t)==ok
                assert t.locator('button').count()==int(not ok)
        finally: b.close()


def test_no_remote_say():
    from google_meet_plugin.node import server
    from types import SimpleNamespace
    active=SimpleNamespace(_read_active=lambda:dict(mode='codex-live'))
    with pytest.raises(server._RpcError): server._rpc_say({'text':'test'},active)
