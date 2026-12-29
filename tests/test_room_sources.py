import io
import base64
import secrets
import urllib.request
import urllib.error
import pytest
from PIL import Image
from google_meet_plugin import meeting_sources as src


def test_pair_only_private_frames():
    key=secrets.token_urlsafe(32)
    with src.Window(key,port=0) as w:
        def post(key,data,origin=w.origin):
            req=urllib.request.Request(w.origin+'/frame',data=data,headers={'Origin':origin,'X-Pair':key})
            with urllib.request.urlopen(req,timeout=2) as r:return r.status
        buf=io.BytesIO()
        Image.new('RGB',(40,24),'blue').save(buf,'PNG')
        png=buf.getvalue()
        for secret,frame,origin in [('wrong',png,w.origin),(key,png,'https://example.org'),(key,b'garbage',w.origin)]:
            with pytest.raises(urllib.error.HTTPError):post(secret,frame,origin)
            assert w.take() is None
        assert post(key,png)==204
        assert Image.open(io.BytesIO(base64.b64decode(w.take()))).getpixel((1,1))==(0,0,255)
        assert w.take() is None
        assert post(key,b'')==204 and w.ended()
        with pytest.raises(urllib.error.HTTPError):post(key,png)


def test_open_pages_is_lazy_and_unbounded_for_text(tmp_path):
    p=tmp_path/'large.txt';p.write_text(('A long line ' * 12000) + '\\n' + ('row\\n' * 700))
    pages=src.open_pages(p)
    try:
        assert len(pages)>20
        assert pages[0].startswith('iVBOR')
        assert pages[-1].startswith('iVBOR')
    finally:
        pages.close()


def test_office_document_is_presentable_without_optional_packages(tmp_path):
    import zipfile
    p=tmp_path/'notes.docx'
    with zipfile.ZipFile(p,'w') as archive:
        archive.writestr('word/document.xml','''<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Agenda item</w:t></w:r></w:p></w:body></w:document>''')
    pages=src.open_pages(p)
    try:
        assert len(pages)==1
        assert pages[0].startswith('iVBOR')
    finally:
        pages.close()


def test_unknown_file_types_are_rejected(tmp_path):
    p=tmp_path/'payload.bin';p.write_bytes(b'not a document')
    with pytest.raises(ValueError):src.open_pages(p)


def test_local_document_pages(tmp_path):
    p=tmp_path/'file.txt';p.write_text('Primeira linha\n'*40)
    assert len(src.pages(p))>=2
    other=tmp_path/'other.txt';other.symlink_to(p)
    with pytest.raises(ValueError):src.pages(other)
    pdf=tmp_path/'simple.pdf'
    Image.new('RGB',(160,90),'green').save(pdf,'PDF')
    data=src.pages(pdf)
    assert len(data)==1 and base64.b64decode(data[0]).startswith(b'\x89PNG')


def test_stop_window_on_stale_source(monkeypatch):
    with src.Window(secrets.token_urlsafe(32),port=0) as w:
        assert not w.ended()
        monkeypatch.setattr(src.time,'monotonic',lambda:w.deadline+1)
        assert w.ended()


@pytest.mark.parametrize('surface',['window','browser','monitor'])
def test_window_picker_browser(surface):
    from playwright.sync_api import sync_playwright
    from google_meet_plugin import meet_bot
    import time
    key=secrets.token_urlsafe(32)
    with src.Window(key,port=0) as w, sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=meet_bot.chromium_executable())
        try:
            p=browser.new_page()
            p.goto(w.origin+'/#'+key)
            assert key not in p.url
            p.evaluate("""surface=>{
              navigator.mediaDevices.getDisplayMedia=async()=>{
                const c=document.createElement('canvas');c.width=320;c.height=180;
                const ctx=c.getContext('2d');window.paint=color=>{ctx.fillStyle=color;ctx.fillRect(0,0,320,180);};
                const stream=c.captureStream(8), t=stream.getVideoTracks()[0];
                t.getSettings=()=>({displaySurface:surface});window.sourceTrack=t;
                paint('blue');return stream;
              };
            }""",surface)
            p.click('#start')
            if surface in ('window','browser'):
                for color,index in [('blue',2),('red',0)]:
                    p.evaluate('color=>{sourceTrack.requestFrame();paint(color)}',color)
                    deadline=time.monotonic()+4
                    while time.monotonic()<deadline:
                        data=w.take()
                        if data and Image.open(io.BytesIO(base64.b64decode(data))).getpixel((10,10))[index]>200:break
                        p.wait_for_timeout(80)
                    else:pytest.fail(str((color,w.ended(),p.locator('#status').inner_text(),p.evaluate('sourceTrack.readyState'))))
                p.click('#end')
            p.wait_for_function("sourceTrack.readyState==='ended'",timeout=2500)
            p.wait_for_timeout(200)
            assert w.ended() and not w.take()
        finally:browser.close()
