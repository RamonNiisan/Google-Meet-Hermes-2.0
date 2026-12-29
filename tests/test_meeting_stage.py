import pytest
from playwright.sync_api import sync_playwright
from google_meet_plugin import meet_bot

URL='https://meet.google.com/abc-defg-hij'

@pytest.fixture
def tab():
    with sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=meet_bot.chromium_executable())
        try:
            page=browser.new_page()
            page.route('https://meet.google.com/**',lambda r:r.fulfill(content_type='text/html',body='<button aria-label="Present now" onclick="navigator.mediaDevices.getDisplayMedia({video:true,audio:true}).then(x=>window.stream=x)">Present</button><button aria-label="Chat with everyone" onclick="document.querySelector(\'textarea\').hidden=false">Chat</button><textarea hidden aria-label="Send a message" onkeydown="if(event.key===\'Enter\'){document.querySelector(\'[role=log]\').textContent=this.value;this.value=\'\'}"></textarea><div role="log"></div>'))
            from google_meet_plugin.meeting_stage import SCRIPT
            page.add_init_script(path=SCRIPT)
            page.goto(URL)
            yield page
        finally:
            browser.close()


def test_stage_closed_default_and_no_audio(tab):
    from google_meet_plugin.meeting_stage import Stage
    assert tab.evaluate("navigator.mediaDevices.getDisplayMedia().then(()=>false,e=>e.name==='NotAllowedError')")
    stage=Stage(tab,URL)
    stage.show('Teste <script>')
    assert tab.evaluate('stream.getAudioTracks().length===0 && stream.getVideoTracks().length===1')
    assert tab.evaluate('stream.getVideoTracks()[0].getSettings().width')==1280
    stage.show('Outro quadro')
    assert stage.stats()['revision']==2
    stage.stop()
    assert tab.evaluate('stream.getVideoTracks()[0].readyState')=='ended'


def test_chat_and_room_guard(tab):
    from google_meet_plugin.meeting_stage import Stage
    stage=Stage(tab,URL)
    assert stage.chat('Teste https://support.google.com/meet/')
    with pytest.raises(ValueError): stage.chat('')
    with pytest.raises(ValueError): stage.chat('A'*3000)
    tab.evaluate("history.pushState({},'', '/qwe-rtyu-iop')")
    with pytest.raises(RuntimeError): stage.show('Não enviar')
