"""Shortcut incidents: no real provider, account, browser history or room."""
from types import SimpleNamespace
import json
import time
import pytest
from google_meet_plugin import meeting_config as config, meeting_jobs as jobs, meeting_room as room, meeting_runner as worker, edi_live


@pytest.fixture
def session(tmp_path):
    config.save('demo@example.org','Alex Silva','Lia')
    w=room.Wake(True,shared=True,local_search=True)
    w.session_mode=w.room_work=w.live_dialogue=True
    w.room_mode='full'
    queue=jobs.Jobs(tmp_path)
    release=set()
    jobs.configure_executor(lambda k,t: dict(kind=k,answer='resposta'))
    def send(text,at=10):
        w.receive([dict(id='native'+str(at),text=text)],queue,at,tmp_path,release)
    try:yield w,send,queue
    finally:queue.close();jobs.configure_executor(None)


def test_natural_ack_once_at_acceptance_no_silencing(session):
    w,send,q=session
    send('Busque informações sobre a linguagem')
    send('Busque informações sobre a linguagem',11)
    # Live already owns the spoken confirmation; no second imperative.
    assert not w.quiet and w.ack_count==1 and not w.starts
    w.responses(q.poll(),12)
    assert not w.starts and not w.chat_only


def test_no_partial_delegation(session):
    w,send,q=session
    send(', na página da linguagem BLOOD')
    assert not w.issued and w.notices


def test_capture_specific_object(session,tmp_path):
    w,send,q=session
    send('Encontre a página da linguagem e compartilha no seu navegador')
    assert w.latest_job not in w.boards
    assert jobs.list_jobs(tmp_path)[0]['text'].startswith('Encontre')
    send(', apresenta na chamada aqui',12)
    assert len(w.issued)==1 and not w.boards
    send('Você está apresentando um arquivo?',14)
    assert len(w.issued)==1 and w.notices


def test_executor_prompt_owns_presentation(monkeypatch):
    prompts=[]
    def capture(args,text,timeout):
        prompts.append(text)
        return json.dumps(dict(type='result',session_id='test-room',exit_code=0,text='https://example.org/'))
    runner=worker.Runner(room_mode='full')
    try:
        monkeypatch.setattr(runner,'process',capture)
        runner('room','Apresente no navegador o site oficial da linguagem')
        assert 'Não controle o Meet' not in prompts[0] and 'URL' in prompts[0] and 'aba' in prompts[0]
        assert 'aba' in edi_live.room_instructions('full')
    finally:runner.close()


def test_extend_from_live_and_console(session,tmp_path,monkeypatch):
    w,send,q=session
    monkeypatch.setattr(room,'audience',lambda *args:None)
    w.clock=room.RoomClock(600,20)
    assert w.clock.remaining(20)==600 and not w.clock.warning(25)
    assert w.clock.warning(561) and not w.clock.warning(562)
    send('prorrogar 10')
    assert w.clock.end==1220
    result=room.dispatch(dict(action='direct',text='prorrogar 10',expires=time.time()+10),None,None,None,SimpleNamespace(out_dir=tmp_path),q,{},set(),w)
    assert result['extended']==10 and w.clock.end==1820
    w.clock.extend(120)
    assert w.clock.end==9020


def test_recover_only_matching_browser_tail(session,tmp_path):
    w,send,q=session
    release=set()
    room.route([('Alex','Quero que você abra o navegador.', 'a',True),('Alex','Blood na página da linguagem Blood.', 'a',True)],q,tmp_path,{},release,w)
    send(', na página da linguagem BLOOD',time.monotonic())
    assert len(w.issued)==1 and 'abra o navegador' in jobs.list_jobs(tmp_path)[0]['text']
    room.route([('Alex','Quero que você abra o navegador.', 'a',True),('Ana','Java na página da linguagem Java.', 'b',True)],q,tmp_path,{},release,w)
    send(', na página da linguagem Java',time.monotonic())
    assert len(w.issued)==1 and w.notices


def test_direct_link_preserves_analysis(monkeypatch):
    runner=worker.Runner(room_mode='full')
    try:
        sent=[]
        def capture(args,text,timeout):
            sent.append((text,timeout))
            return json.dumps(dict(type='result',session_id='test-room',exit_code=0,text='analysis'))
        monkeypatch.setattr(runner,'process',capture)
        task='Mostre a página https://example.org/?q=1#docs e faça a análise'
        assert runner('room',task)['origin']=='session'
        assert task in sent[0][0] and sent[0][1] is None
        assert room.targets.address(task)=='https://example.org/?q=1#docs'
        assert room.targets.address('Mostre o site','Não posso abrir. https://example.org/') is None
        assert room.targets.address('Mostre https://example.org/?token=foo') is None
    finally:runner.close()


def test_hide_invalidates_pending_capture(session,tmp_path,monkeypatch):
    w,send,q=session
    send('Mostre a página https://example.org/')
    ident=w.latest_job
    send('Pare de apresentar',11)
    assert w.stopping and ident in w.cancelled and not w.leave
    send('Não apresente o arquivo, leia e analise',12)
    assert len(w.issued)==2 and w.latest_job not in w.targets and w.latest_job not in w.boards


def test_document_bound_at_selection(session,tmp_path,monkeypatch):
    w,send,q=session
    monkeypatch.setattr(room,'audience',lambda *args:None)
    receipts=[]
    for data in (['png1'],['png2']):
        receipts.append(room.dispatch(dict(action='document',text=data,expires=time.time()+10),None,None,None,SimpleNamespace(out_dir=tmp_path),q,{},set(),w)['submitted'])
    assert receipts[0]!=receipts[1]
    assert not jobs.list_jobs(tmp_path)  # a private selection is not a second model request
    assert [ident for ident,_ in w.displays]==receipts
    assert [spec['pages'] for _,spec in w.displays]==[['png1'],['png2']]
    assert room.display_spec(w,'document',dict(id='other',text='Mostre arquivo de outro projeto'))[0] is None


def test_navigation_and_live_exit(session):
    w,send,q=session
    send('Ative seu microfone',11)
    assert w.audio_request=='unmute'
    send('Não saia da reunião',12)
    assert not w.leave
    send('Saia da chamada',13)
    assert w.leave
    for text in ('Role a página para baixo','Próxima página','Volte'):
        assert room.targets.intent(text)=='scroll'
    assert room.targets.intent('Como apresentar uma aba no navegador?')=='help'
    assert room.targets.intent('Apresente o site https://example.org/app/arquivo')=='web'
