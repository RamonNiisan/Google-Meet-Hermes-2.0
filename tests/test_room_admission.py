"""Offline admission and microphone gates. No Google profile or network."""
from types import SimpleNamespace
import json
import time

import pytest
from playwright.sync_api import sync_playwright
from google_meet_plugin import meeting_room as room, meet_bot as bot


@pytest.fixture(scope='module')
def browser():
    with sync_playwright() as pw:
        b=pw.chromium.launch(executable_path=bot.chromium_executable())
        try:
            yield b
        finally:
            b.close()


@pytest.fixture
def tab(browser):
    page=browser.new_page()
    try:
        yield page
    finally:
        page.close()


BAR='''<button aria-label="Meeting details"></button><button>2</button>
<button aria-label="Turn on microphone" onclick="this.ariaLabel='Turn off microphone'"></button>
<button aria-label="Leave call"></button><div data-participant-id="self">You</div>'''
PEER='<div data-participant-id="private-peer">Alex Silva</div>'


def attempt(page,tmp_path,markup,people=2,wait=0.35):
    page.set_content(markup)
    state=bot._BotState(tmp_path,'test','about:blank')
    stage=room.Stage(page,'about:blank')
    return room.admit(page,stage,SimpleNamespace(lobby_timeout=wait),state,{'stop':False},time.monotonic()+10,people)


@pytest.mark.parametrize('markup,people,blocked',[
    ('<p>Asking to join</p>'+BAR+PEER,2,'lobby'),
    (BAR.replace('Meeting details','Other'),2,'toolbar'),
    (BAR.replace('Leave call','Other')+PEER,2,'leave_button'),
    (BAR+PEER,3,'count_mismatch'),
    (BAR+PEER.replace('Silva','Silva Junior'),2,'owner_not_visible'),
    (BAR+PEER.replace('private-peer','self'),2,'participant_ids'),
    (BAR.replace('<button>2</button>','')+PEER,2,'count_unavailable'),
    (BAR+PEER+'<button aria-label="You are presenting"></button>',2,'presentation'),
])
def test_blocked_admission_reports_only_safe_signals(tab,tmp_path,markup,people,blocked):
    with pytest.raises(room.live.Refused,match='admission_or_expected_roster_timeout'):
        attempt(tab,tmp_path,markup,people)
    saved=json.loads((tmp_path/'status.json').read_text())
    assert not saved['joinedAt'] and not saved['captionsEnabledAttempted']
    assert tab.locator('[aria-label="Turn on microphone"]').count()==1
    assert 'private-peer' not in str(saved) and 'Alex' not in str(saved)
    assert saved['edi']['admission']['blockedBy']==blocked
    assert saved['edi']['admission']['expected']==people


def test_panel_recovery_and_mic_only_after_recheck(tab,tmp_path,monkeypatch):
    markup=BAR+'''<button aria-label="Open the People panel" onclick="document.querySelector('#peer').hidden=false"></button>
    <section id="peer" hidden>'''+PEER+'</section>'
    ids=attempt(tab,tmp_path,markup,wait=5)
    assert ids=={'self','private-peer'}
    assert tab.locator('[aria-label="Turn on microphone"]').count()==1
    stage=room.Stage(tab,'about:blank')
    monkeypatch.setattr(stage,'stats',lambda:{'active':False})
    tab.evaluate('window.__edi={enable:on=>window.opened=on}')
    room.activate_voice(tab,stage,ids,True)
    assert tab.evaluate('window.opened') and tab.locator('[aria-label="Turn off microphone"]').count()==1
    tab.evaluate("document.querySelector('#peer div').dataset.participantId='substitute'")
    with pytest.raises(room.live.Refused,match='audience_changed'):
        room.audience(tab,stage,ids)


def test_extra_person_never_opens_audio(tab,tmp_path):
    with pytest.raises(room.live.Refused,match='unexpected_audience'):
        attempt(tab,tmp_path,BAR.replace('>2<','>3<')+PEER)
    assert tab.locator('[aria-label="Turn on microphone"]').count()==1


def test_display_spacing_is_not_a_different_name(tab,tmp_path):
    assert attempt(tab,tmp_path,BAR+PEER.replace('Alex Silva','Alex&nbsp;&nbsp;Silva'))=={'self','private-peer'}


def test_dynamic_meeting_does_not_depend_on_tiles_or_headcount(tab,tmp_path):
    markup=BAR.replace('<button>2</button>','').replace('data-participant-id','data-x')
    audience=attempt(tab,tmp_path,markup,people=None)
    stage=room.Stage(tab,'about:blank')
    tab.evaluate('window.__edi={enable:on=>window.opened=on}')
    room.activate_voice(tab,stage,audience,True)
    assert tab.evaluate('window.opened')
    tab.set_content(BAR.replace('>2<','>12<')+PEER)
    assert room.audience(tab,stage,audience)['count']==12
    tab.set_content(BAR)
    room.audience(tab,stage,audience)
    tab.set_content('<p>Asking to join</p>'+BAR)
    with pytest.raises(room.live.Refused):room.audience(tab,stage,audience)


def test_dynamic_still_requires_admission(tab,tmp_path):
    with pytest.raises(room.live.Refused):attempt(tab,tmp_path,'<p>Asking to join</p>'+BAR,people=None)


@pytest.mark.parametrize('room_work',[False,True])
def test_arrival_during_delegation_keeps_session_and_work(tab,tmp_path,room_work):
    import threading
    from google_meet_plugin import meeting_jobs as jobs
    roster=attempt(tab,tmp_path,BAR+PEER,people=None)
    stage=room.Stage(tab,'about:blank')
    wake=room.Wake(True,shared=True,local_search=True)
    wake.room_work=wake.session_mode=room_work
    roster.wake=wake
    room.audience(tab,stage,roster)
    if not room_work:wake.bind_owner('private-peer',roster)
    q=jobs.Jobs(tmp_path)
    running=threading.Event()
    finish=threading.Event()
    def execute(kind,text):
        if room_work:assert kind=='room'
        running.set()
        assert finish.wait(5)
        return {'kind':kind,'answer':text}
    jobs.configure_executor(execute)
    try:
        who,ep=('Visitante',None) if room_work else ('Alex Silva','private-peer')
        room.route([(who,'EDI, delegue: liste capitais',ep,True)],q,tmp_path,{},set(),wake)
        assert running.wait(2)
        tab.set_content(BAR.replace('>2<','>3<')+PEER+'<div data-participant-id="guest">Bia</div>')
        assert room.audience(tab,stage,roster)['count']==3 and not wake.leave
        assert wake.owner_endpoint==(None if room_work else 'private-peer') and jobs.list_jobs(tmp_path)[0]['status']=='running'
        tab.set_content(BAR+PEER)
        assert room.audience(tab,stage,roster)['count']==2 and wake.owner_endpoint==(None if room_work else 'private-peer')
        finish.set()
        end=time.monotonic()+3
        while time.monotonic()<end and jobs.list_jobs(tmp_path)[0]['status']!='completed':time.sleep(.01)
        row,=jobs.list_jobs(tmp_path)
        assert row['status']=='completed' and row['id'] in wake.issued
        tab.set_content(BAR+'<div data-participant-id="guest">Alex Silva</div>')
        room.audience(tab,stage,roster)
        assert not wake.owner_endpoint
    finally:
        finish.set()
        q.close()
        jobs.configure_executor(None)
