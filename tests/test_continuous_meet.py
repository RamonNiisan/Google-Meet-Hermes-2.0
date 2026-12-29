"""Regression coverage for an active Meet share with opaque sender statistics."""
import queue
from types import SimpleNamespace
import pytest
from google_meet_plugin import meeting_room as room, meeting_portal as portal, meeting_config, meeting_jobs


def setup_wake():
    meeting_config.save('demo@example.org','Alex Silva','Lia')
    w=room.Wake(True,shared=True,local_search=True)
    w.room_mode='full';w.room_work=w.session_mode=True;w.room_ids.add('j')
    return w


def test_pending_media_does_not_block_chat_or_leave(monkeypatch):
    w=setup_wake();w.inflight=('j','web',0)
    gate=SimpleNamespace(pending=queue.Queue());messages=[]
    stage=SimpleNamespace(chat=lambda t:messages.append(t) or True)
    for action in ('chat','leave'):
        req=portal.Request('j',dict(action=action,text='https://www.youtube.com/shorts'))
        gate.pending.put(req);room.portal_step(w,gate,stage)
        assert req.result.done() and req.result.result()['ok']
    assert messages==['https://www.youtube.com/shorts'] and w.leave


@pytest.mark.parametrize('command',['Saia da meeting','Pode sair dessa reunião agora', 'Quero que você saia da chamada', 'Saia do Google Meet, por favor','Sair da call'])
def test_leave_without_operator(command):
    w=setup_wake();w.receive([dict(id='out',text=command)],None,1,'unused',set())
    assert w.leave


@pytest.mark.parametrize('text',['Não saia da meeting','Se eu pedir, saia da chamada','Ele disse saia da reunião','Como sair da call?', 'Pare de apresentar'])
def test_not_leave(text):
    assert room.audio_command(room.normalized(text))!='leave'


def test_follow_up_preserves_document(tmp_path):
    w=setup_wake();q=meeting_jobs.Jobs(tmp_path);release=set()
    meeting_jobs.configure_executor(lambda kind,text:dict(answer='OK'),timeout=None)
    try:
        first=w.room_input('','Compartilhe então o arquivo agents.md da base do Cortex','live',q,tmp_path,release,1)
        second=w.room_input('','Quero que apresente esse arquivo','live',q,tmp_path,release,10)
        assert first==second and len(meeting_jobs.list_jobs(tmp_path))==1
    finally:q.close();meeting_jobs.configure_executor(None)


def test_deadline_distinguishes_active_share_and_no_signal(monkeypatch):
    monkeypatch.setattr(room,'audience',lambda *a:None)
    for active in [True,False]:
        stopped=[];w=setup_wake();w.inflight=('j','web',0)
        req=portal.Request('j',dict(action='open'));w.portal_receipts['j']=req
        stage=SimpleNamespace(poll_display=lambda:None,stop=lambda:stopped.append(True),
            stats=lambda:dict(active=active,onAir=active,videoTracks=0,sent=0,encoded=0))
        room.advance_display(w,None,stage,None)
        result=req.result.result(timeout=.5)
        assert bool(stopped)!=active and result['ok']==active
        if active:assert w.display_kind=='web' and result['evidence']=='meet_ui'
        else:assert result['error']=='presentation_timeout'


def test_leave_click_is_single_and_observed():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as pw:
        b=pw.chromium.launch(executable_path=room.bot.chromium_executable(),headless=True)
        try:
            page=b.new_page()
            for label in ('Leave call (Ctrl+Alt+H)','Sair da chamada'):
                page.set_content(f'<button aria-label="End call for everyone" onclick="window.bad=true">all</button><button aria-label="{label}" onclick="window.clicked++;this.remove()">self</button>')
                page.evaluate('window.clicked=0')
                state=SimpleNamespace(edi={},in_call=True)
                state.set=lambda **kw:vars(state).update(kw)
                room.live.leave_room(page,state);room.live.leave_room(page,state)
                assert state.edi['leaveAction']=='button_removed'
                assert page.evaluate('clicked===1 && !window.bad')
        finally:b.close()


def test_roster_does_not_terminate_an_active_tab_on_ui_transition(monkeypatch):
    w=setup_wake();w.display_kind='web';seen=room.OpenAudience();seen.wake=w
    page=SimpleNamespace(evaluate=lambda expression:dict(toolbar=True,ids=[],onAir=False),
                         locator=lambda *args:SimpleNamespace(count=lambda:1))
    monkeypatch.setattr(room.bot,'_in_lobby',lambda page:False)
    stage=SimpleNamespace(guard=lambda:None,stop=lambda:pytest.fail('transient indicator'),maintain_display=lambda:None)
    room.audience(page,stage,seen)
    assert w.display_kind=='web'


def test_chat_through_private_session_during_pending_video(tmp_path,monkeypatch):
    import json, threading, time
    monkeypatch.setenv('HERMES_HOME',str(tmp_path))
    w=setup_wake();w.inflight=('j','web',0);messages=[];results=[]
    stage=SimpleNamespace(chat=lambda text:messages.append(text) or True)
    with portal.Portal() as gate, portal.bind('j'):
        env=portal.environment();portal.attach('room-chat',env)
        try:
            def send():
                for _ in range(2):
                    results.append(json.loads(portal.tool(dict(action='chat',text='https://www.youtube.com/shorts'),session_id='room-chat')))
            t=threading.Thread(target=send,daemon=True);t.start();deadline=time.monotonic()+4
            while t.is_alive() and time.monotonic()<deadline:
                room.portal_step(w,gate,stage);t.join(.01)
            assert messages==['https://www.youtube.com/shorts'] and w.chat_observed=={'j'}
            assert len(results)==2 and results[0]['chatObserved'] and results[1]['duplicate']
        finally:portal.detach('room-chat',env)


def test_open_without_active_media_does_not_claim_presentation(monkeypatch):
    from concurrent.futures import Future
    w=setup_wake();w.display_kind='web';f=Future();f.set_result(dict(ok=True,title='Loaded'))
    gate=SimpleNamespace(pending=queue.Queue());stage=SimpleNamespace(tab_action=lambda spec:f,stats=lambda:dict(active=False,onAir=False))
    req=portal.Request('j',dict(action='open',url='https://www.youtube.com/shorts'));gate.pending.put(req)
    room.portal_step(w,gate,stage);room.portal_step(w,gate,stage)
    assert req.result.result()['error']=='page_loaded_without_share' and 'j' in w.failed_screens


def test_chat_link_is_not_a_request_to_project():
    assert not room.targets.intent('Compartilhe o link do YouTube no chat')
    assert not room.targets.intent('Compartilhe no chat https://www.youtube.com/shorts')
    assert room.targets.intent('Apresente o site do YouTube e envie o link no chat')=='web'


def test_document_retry_after_media_failure(tmp_path):
    w=setup_wake();q=meeting_jobs.Jobs(tmp_path);release=set()
    meeting_jobs.configure_executor(lambda kind,text:dict(answer='OK'),timeout=None)
    try:
        original='Compartilhe o arquivo AGENTS.md da base do Cortex'
        first=w.room_input('',original,'live',q,tmp_path,release,1)
        w.failed_screens.add(first);w.display_receipts[first]=dict(error='presentation_timeout')
        again=w.room_input('','Quero que apresente esse arquivo','live',q,tmp_path,release,10)
        assert again and again!=first and w.targets[again]=='document'
        assert original in meeting_jobs.list_jobs(tmp_path)[-1]['text']
    finally:q.close();meeting_jobs.configure_executor(None)


def test_authorized_text_and_large_image(tmp_path):
    from google_meet_plugin.meeting_sources import open_pages
    from PIL import Image
    csv=tmp_path/'overview.csv';csv.write_text('subject,count\ndemo,45')
    image=tmp_path/'report.png';Image.new('RGB',(4001,3000),'blue').save(image)
    for f in (csv,image):
        pages=open_pages(f)
        try:assert pages[0].startswith('iVBOR')
        finally:pages.close()
