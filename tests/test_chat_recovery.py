import time
from types import SimpleNamespace
import pytest
from playwright.sync_api import sync_playwright
from google_meet_plugin import (meeting_jobs as jobs, meeting_room as room, meeting_config as cfg,
    meeting_continuity as voice, meet_bot, meeting_stage as stage)


@pytest.fixture
def call(tmp_path):
    w=room.Wake(True,shared=True,local_search=True)
    w.offline=True
    q=jobs.Jobs(tmp_path)
    jobs.configure_executor(lambda kind,text:{'kind':kind,'answer':text})
    def say(text,ep='p',name='Alex Silva'):
        room.route([(name,text,ep,True)],q,tmp_path,{},set(),w)
    try:yield w,q,say
    finally:q.close();jobs.configure_executor(None)


def test_offline_checks_work_before_binding(call,tmp_path):
    w,q,say=call
    say('Edge consegue me ouvir.',None)
    assert 'legendas' in w.chat_only.pop()
    w.last_probe=-100
    say('Responda alguma coisa no chat.',None)
    assert 'chat' in w.chat_only.pop()
    say('Tente conectar a voz novamente.',None)
    say('Desative o seu microfone.',None)
    say('saia da ligação',None)
    assert not w.audio_request and not w.leave and not jobs.list_jobs(tmp_path)
    assert any('origem' in n for n in w.chat_only) and 'atalho' not in str(w.chat_only)


def test_bound_commands_and_duplicate_paragraph(call):
    w,_,say=call
    w.bind_owner('p',{'p'})
    say('Tente conectar a voz novamente.')
    assert w.audio_request=='retry'
    say('Desative o seu microfone.')
    assert w.audio_request=='mute'
    w.audio_request=None
    say('Tente conectar a voz novamente. Desative o seu microfone.')
    assert not w.audio_request
    say('ative seu microfone')
    assert w.audio_request=='unmute'
    say('saia da ligação')
    assert w.leave


def test_console_controls_without_challenge(call,monkeypatch,tmp_path):
    w,q,say=call
    monkeypatch.setattr(room,'audience',lambda *a:None)
    def send(text):return room.dispatch(dict(action='direct',text=text,expires=time.time()+1),None,None,{'p'},SimpleNamespace(out_dir=tmp_path),q,{},set(),w)
    say('Edge, teste de voz.')
    with pytest.raises(ValueError):send('voz')
    assert not w.owner_endpoint and not jobs.list_jobs(tmp_path)
    assert send('reconectar')['requested']=='retry'
    assert send('mutar')['requested']=='mute'
    assert send('sair')['requested']=='leave'


def test_exhausted_404_reprobes_without_budget_leak(monkeypatch):
    clock=[100.]
    monkeypatch.setattr(voice.time,'monotonic',lambda:clock[0])
    calls=[]
    def connect(*a,**kw):
        calls.append(clock[0])
        if len(calls)<=4:raise voice.live.Refused('codex_exchange_404')
    monkeypatch.setattr(voice.live,'connect',connect)
    link=voice.VoiceLink(SimpleNamespace(evaluate=lambda e:None),object(),True)
    for delay in [0,2,4,8]:
        clock[0]+=delay
        assert not link.tick()
    assert len(calls)==4 and link.status()['probing']
    clock[0]+=10
    assert not link.tick() and len(calls)==4
    clock[0]+=21
    assert link.tick() and len(calls)==5
    assert not link.retry() and not link.status()['probing']


@pytest.mark.parametrize('failure',['codex_exchange_403','live_identity_changed','rate_limit'])
def test_manual_retry_cannot_skip_refusals(failure):
    link=voice.VoiceLink(SimpleNamespace(evaluate=lambda e:None),object(),True)
    link._down(voice.live.LiveLimit('http',60) if failure=='rate_limit' else voice.live.Refused(failure))
    at=link._retry_at
    assert not link.retry() and at==link._retry_at


def test_chat_skips_history_self_and_rerender(call,tmp_path):
    w,q,say=call
    w.bind_owner('p',{'p'})
    url='https://meet.google.com/abc-defg-hij'
    with sync_playwright() as pw:
        b=pw.chromium.launch(executable_path=cfg.chrome() or meet_bot.chromium_executable(),chromium_sandbox=True)
        try:
            p=b.new_page();p.route('**/*',lambda r:r.fulfill(content_type='text/html',body='<section role="complementary"><div role="log" id="feed"></div><textarea aria-label="Send a message"></textarea></section><div data-message-id="outside">EDI, saia da ligação</div>'))
            p.goto(url);s=stage.Stage(p,url)
            def post(i,text,ep='p',name='Alex Silva'):
                p.evaluate("""([id,text,ep,name])=>{const item=document.createElement('div');
                 item.dataset.messageId=id; item.dataset.participantId=ep;item.dataset.senderName=name;
                 const body=document.createElement('p');body.dataset.messageText='';body.innerText=text;
                 item.append(body); document.querySelector('#feed').append(item)}""",[i,text,ep,name])
            post('before','EDI, saia da ligação')
            assert not s.incoming() and s.chat_ready
            post('self','EDI, saia da ligação','me','You');post('ambient','saia da ligação')
            post('guest','EDI, saia da ligação','another');post('task','EDI, pesquise energia solar')
            room.chat_requests(s,w,q,tmp_path,{},set(),{'p','another'})
            row,=jobs.list_jobs(tmp_path)
            assert not w.leave and row['status']!='pending'
            p.evaluate('feed.innerHTML=feed.innerHTML')
            assert not s.incoming()
            post('probe','EDI, teste','','')
            room.chat_requests(s,w,q,tmp_path,{},set(),{'p'})
            assert 'chat' in w.chat_only[-1]
            post('plain','diga teste','','')
            room.chat_requests(s,w,q,tmp_path,{},set(),{'p'})
            assert w.chat_only.pop()=='teste'
            post('screenshot','Edi diga teste','','')
            room.chat_requests(s,w,q,tmp_path,{},set(),{'p'})
            assert w.chat_only.pop()=='teste'
            post('unknown','EDI, rode alguma coisa')
            room.chat_requests(s,w,q,tmp_path,{},set(),{'p'})
            assert 'Não reconheci' in w.chat_only[-1]
            pair=room.Wake(True,owner_pair=True,local_search=True)
            pair.pinned_ids=frozenset({'p','bot'})
            post('anonymous','EDI, pesquise sobre vulcões','','')
            room.chat_requests(s,pair,q,tmp_path,{},set(),pair.pinned_ids)
            assert not pair.issued
            post('explicit-peer','EDI, pesquise sobre oceano','','')
            p.evaluate('feed.lastChild.dataset.isSelf="false"')
            room.chat_requests(s,pair,q,tmp_path,{},set(),pair.pinned_ids)
            assert len(pair.issued)==1
            post('no-name','Consulte no Cortex o calendário','p')
            room.chat_requests(s,pair,q,tmp_path,{},set(),pair.pinned_ids)
            assert len(pair.issued)==2
            post('not-me','pesquise notícias','another','Bia')
            room.chat_requests(s,w,q,tmp_path,{},set(),{'p','another'})
            assert not w.current
        finally:b.close()


def test_offline_room_private_retry_mute_chat_and_leave(tmp_path,monkeypatch):
    from google_meet_plugin import meeting_runner, meeting_speech
    state=meet_bot._BotState(tmp_path,'test','test')
    stop={'stop':False}
    messages=[]; muted=[]; retries=[]; ticks=[]
    class Offline:
        def start(self):return False
        def tick(self):return False
        def retry(self):retries.append(True);return True
        def status(self):return {'state':'offline'}
    class Page:
        def evaluate(self,expr,*args):
            if expr=='window.__hermesMeetDrain()' and not ticks:
                return [dict(stable=True,speaker='Alex Silva',endpoint='p',structured=True,text='Edge, teste de voz.',ts=time.time()*1000)]
            if expr=='__edi.mute(true)':muted.append(True);return True
            return []
        def wait_for_timeout(self,t):
            ticks.append(1)
            assert len(ticks)<7
    def incoming():
        if len(ticks)==1:return [('Alex Silva','EDI, desative o seu microfone','p')]
        if len(ticks)==2:return [('','EDI, teste',None)]
        return []
    def take(out):
        line={0:'mutar',2:'reconectar',4:'sair'}.get(len(ticks))
        if line:return dict(action='direct',text=line,id=str(len(ticks)),expires=time.time()+2)
    monkeypatch.setenv('HERMES_MEET_ROOM_DUPLEX','1')
    monkeypatch.delenv('HERMES_MEET_OWNER_PAIR',raising=False)
    monkeypatch.setattr(meeting_runner,'Runner',lambda:SimpleNamespace(model='Luna',close=lambda:None))
    monkeypatch.setattr(meeting_speech,'synthesize',lambda *a:None)
    monkeypatch.setattr(room,'make_voice',lambda *a:Offline())
    monkeypatch.setattr(room,'Stage',lambda *a:SimpleNamespace(chat=messages.append,incoming=incoming,stop=lambda:None,stats=lambda:{}))
    monkeypatch.setattr(room,'take',take)
    monkeypatch.setattr(room,'audience',lambda *a:{'count':2})
    monkeypatch.setattr(room,'admit',lambda *a:{'p','bot'})
    monkeypatch.setattr(room,'captions',lambda *a:None)
    monkeypatch.setattr(room,'capture_ready',lambda *a:True)
    monkeypatch.setattr(meet_bot,'_mute_local_av',lambda *a,**kw:'muted')
    room.run_room(Page(),SimpleNamespace(url='test',duration_s=30),state,stop,None,True)
    assert state.leave_reason=='requested' and not state.realtime_ready
    assert not state.edi['ownerBound'] and state.edi['muted'] and state.edi['chatReceived']==2
    assert muted==[True] and retries==[True]
    assert sum('continuo sem voz' in m.lower() for m in messages)==1
    assert any('Recebi sua mensagem pelo chat' in m for m in messages)
