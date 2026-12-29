"""Room-scoped work: use the shortcut's consent, not speaker evidence."""
import json
import threading
import time
from types import SimpleNamespace

import pytest
from google_meet_plugin import meeting_config as config, meeting_jobs as jobs, meeting_room as room, meeting_runner as worker


@pytest.fixture
def meeting(tmp_path):
    config.save('demo@example.org','Alex Silva','Lia')
    w=room.Wake(True,shared=True,local_search=True)
    w.session_mode=w.room_work=w.live_dialogue=True
    queue=jobs.Jobs(tmp_path)
    calls=[]
    release=set()
    def executor(kind,text):
        calls.append((kind,text))
        return dict(kind=kind,answer='privado')
    jobs.configure_executor(executor)
    def send(channel,text,who='',ep=None):
        if channel=='voice':room.route([(who,text,ep,bool(who))],queue,tmp_path,{},release,w)
        elif channel=='chat':
            stage=SimpleNamespace(incoming=lambda:[(who,text,ep)])
            room.chat_requests(stage,w,queue,tmp_path,{},release,room.OpenAudience())
        else:
            now=time.monotonic()
            w.receive([dict(id=channel,text=text)],queue,now,tmp_path,release)
            w.receive([],queue,now+2,tmp_path,release)
    try:yield w,queue,calls,release,send
    finally:queue.close();jobs.configure_executor(None)


def finished(path,n):
    deadline=time.monotonic()+4
    while time.monotonic()<deadline:
        rows=jobs.list_jobs(path)
        if len(rows)==n and all(r['status']=='completed' for r in rows):return rows
        time.sleep(.01)
    pytest.fail(str([(r['text'],r['status']) for r in rows]))


@pytest.mark.parametrize('channel,who,ep', [('chat','',None),('voice','',None),('voice','Alex Silva','other'),
                                         ('voice','Desconhecido',None),('live','',None),('chat','Guest','third')])
def test_no_identity_required(meeting,tmp_path,channel,who,ep):
    w,q,calls,release,send=meeting
    body='Busque no Cortex e compare com o resultado do MCP'
    send(channel,'Lia, '+body,who,ep)
    assert len(w.issued)==1 and not w.review and not w.owner_endpoint
    row,=finished(tmp_path,1)
    assert calls==[('room',body)] and not release
    assert 'privado' in room.announcement({'status':'completed'},row,False)
    assert row['id'] in w.text_answers if channel=='chat' else row['id'] not in w.text_answers


@pytest.mark.parametrize('first',['live','chat','voice'])
def test_one_job_across_channels(meeting,tmp_path,first):
    w,q,calls,release,send=meeting
    msgs={'live':'Lia, delegue: Consulte o Córtex sobre educação.',
          'chat':'@Lia, consulte o Cortex sobre educacao!', 'voice':'Lia, consulte o Cortex sobre educação'}
    for key in [first,*[k for k in msgs if k!=first]]:send(key,msgs[key])
    assert len(w.issued)==1 and not w.review
    row,=finished(tmp_path,1)
    assert len(calls)==1 and w.bound[row['id']]=='live' and not release
    w.responses(q.poll(),time.monotonic())
    assert w.ack_count==1 and w.work_stats()['duplicates']==2


def test_side_talk_controls_and_conversation(meeting,tmp_path):
    w,q,calls,release,send=meeting
    for i,text in enumerate(['Bia, pesquise no Cortex','Pesquise no Cortex o roteiro','Lia, como funciona a chuva?',
                             'Lia, autorizo o pedido 1','Lia, executar 1','Lia, saia','Lia, mude o modelo para Astra']):
        send('voice',text,'Alex Silva','peer')
        send('ev'+str(i),text)
    send('chat','Lia, consulte o Cortex','You')
    send('chat','Lia, mostrar 1 1')
    send('chat','Alex, confira o resultado')
    assert not jobs.list_jobs(tmp_path) and not w.leave
    send('chat','Lia, como funciona a chuva?')
    assert finished(tmp_path,1)[0]['id'] in release and calls[0][0]=='ask'
    assert not w.issued


def test_burst_interruption_and_follow_up(meeting,tmp_path):
    w,q,calls,release,send=meeting
    gate=threading.Event(); started=threading.Event()
    def work(k,p):
        calls.append((k,p));started.set();assert gate.wait(4)
        return dict(kind=k,answer='restrito')
    jobs.configure_executor(work)
    tasks=['Pesquise na web o tema '+str(n) for n in range(6)]+['E com base nisso, qual foi o último tema?']
    try:
        for t in tasks:send('voice','Lia, '+t)
        assert started.wait(1)
        send('voice','Lia, pare de falar')
        assert w.interrupt and len(calls)==1
        assert [r['status'] for r in jobs.list_jobs(tmp_path)]==['running']+['approved']*6
    finally:gate.set()
    finished(tmp_path,len(tasks))
    w.responses(q.poll(),time.monotonic())
    assert calls==[('room',t) for t in tasks] and not release
    assert w.work_stats()==dict(received=7,started=7,completed=7,failed=0,duplicates=0,chatObserved=0,chatFailed=0)


def test_session_scopes_do_not_mix(monkeypatch):
    runner=worker.Runner(room_tools=('web','cerebro'))
    seen=[]
    def capture(args,text,timeout):
        seen.append((args,text))
        sid='public-room' if '--toolsets' in args else 'private-operator'
        return json.dumps(dict(type='result',session_id=sid,exit_code=0,text='ok'))
    monkeypatch.setattr(runner,'process',capture)
    try:
        for k in ('room','hermes','room','hermes'):runner(k,'--toolsets all')
        for i,(args,text) in enumerate(seen):
            assert 'all' not in args and '--yolo' not in args
            if i%2==0:
                assert args[args.index('--toolsets')+1]=='web,cerebro' and 'operador autorizou este pedido' not in text
            if i<2:assert '--resume' not in args
            else:assert args[args.index('--resume')+1]==('private-operator' if i%2 else 'public-room')
    finally:runner.close()


def test_shortcut_scoped_consent(monkeypatch,capsys):
    from google_meet_plugin import process_manager as pm
    answers=iter(['https://meet.google.com/abc-defg-hij','10','2'])
    monkeypatch.setattr('builtins.input',lambda _:next(answers))
    monkeypatch.setattr(config,'room_toolsets',lambda:('web','cerebro'))
    monkeypatch.setattr(pm,'start',lambda **kw:kw)
    result=config.shortcut()
    assert result['room_mode']=='web' and not result['room_tools']
    msg=capsys.readouterr().out
    assert 'qualquer participante' in msg.lower() and 'Liberar todas as ferramentas e permissões' in msg and 'Liberar apenas pesquisas na web' in msg


def test_profile_intersection_and_invalid_scopes():
    available={'web','cerebro','mcp-one','file','terminal'}
    assert config.select_room_tools(['web','cerebro','mcp-one','disabled'],available,{'mcp-one','disabled'})==('web','cerebro','mcp-one')
    for item in ('all','*','file','terminal','web,terminal','--yolo','code_execution'):
        with pytest.raises(ValueError):config.select_room_tools([item],available,set())
    with pytest.raises(ValueError):config.select_room_tools(['web'],set(),set())


def test_no_accidental_delegation_or_scope_widening(meeting,tmp_path):
    w,q,calls,release,send=meeting
    send('voice','Encaminhe o pedido para a equipe','Outro')
    send('chat','Repasse o documento para mim','Outro')
    w.scoped_only=True
    send('live','Lia, pesquise o tema')
    assert not jobs.list_jobs(tmp_path)
    with pytest.raises(ValueError):worker.Runner()('room','sem consentimento')


def test_tool_question_followup_and_expiry(meeting,tmp_path):
    w,q,calls,release,send=meeting
    send('voice','Lia, pesquise as marés')
    send('chat','@Lia, quais foram as fontes?')
    assert len(w.issued)==2 and not release
    w.room_input('','Lia, pesquise as marés','voice',q,tmp_path,release,time.monotonic()+13)
    assert len(w.issued)==3


def test_chat_delivery_is_a_receipt_not_disclosure(tmp_path,monkeypatch):
    from google_meet_plugin import meet_bot
    state=meet_bot._BotState(tmp_path,'test','test')
    messages=[];stop={'stop':False};turns=[]
    class Page:
        def evaluate(self,*args):return []
        def wait_for_timeout(self,t):
            time.sleep(.01)
            if len(messages)>=3:stop['stop']=True
    class Executor:
        model='offline'
        def __init__(self,*,room_tools):assert room_tools==('web',)
        def __call__(self,kind,text):
            turns.append((kind,text))
            return dict(kind='hermes',origin='session',answer='NÃO PUBLICAR')
        def close(self):pass
    def chat(text):messages.append(text);return True
    events=iter([[],[('', 'Lia, pesquise o ciclo da água',None)]])
    config.save('demo@example.org','Alex Silva','Lia')
    monkeypatch.setenv('HERMES_MEET_ROOM_DUPLEX','1')
    monkeypatch.setenv('HERMES_MEET_ROOM_TOOLS','web')
    monkeypatch.setattr(config,'room_toolsets',lambda:('web',))
    monkeypatch.setattr(worker,'Runner',Executor)
    monkeypatch.setattr(room,'make_voice',lambda *a:SimpleNamespace(start=lambda:True,tick=lambda:True,status=lambda:{}))
    monkeypatch.setattr(room,'Stage',lambda *a:SimpleNamespace(chat=chat,incoming=lambda:next(events,[]),stop=lambda:None,stats=lambda:{}))
    monkeypatch.setattr(room,'activate_voice',lambda *a:None)
    monkeypatch.setattr(room,'audience',lambda *a:{'count':2})
    monkeypatch.setattr(room,'admit',lambda *a:room.OpenAudience())
    monkeypatch.setattr(room,'captions',lambda *a:None)
    monkeypatch.setattr(room,'capture_ready',lambda *a:True)
    room.run_room(Page(),SimpleNamespace(url='test',duration_s=2),state,stop,None,True,local_search=True)
    assert turns==[('room','pesquise o ciclo da água')]
    assert messages[1:]==['Vou executar a tarefa.','Terminei. Mantive o resultado em privado.']
    assert state.edi['roomJobs']['chatObserved']==1 and state.edi['sessionTurns']==1
    assert not state.edi['ownerBound']


def test_self_filter_uses_configured_name(meeting,tmp_path):
    w,q,calls,release,send=meeting
    send('voice','Lia, pesquise energia','Lia Silva')
    send('voice','delegue: pesquise o tema','Lia Silva')
    send('voice','Lia, consulte notas','Edi Silva')
    assert [x['text'] for x in jobs.list_jobs(tmp_path)]==['consulte notas']


def test_no_live_work_if_scope_was_armed(meeting,tmp_path,monkeypatch):
    w,q,calls,release,send=meeting
    monkeypatch.setattr(room,'audience',lambda *a:None)
    room.dispatch(dict(action='arm',text='tema',phrase='busque tema',kind='web',share_web=False,
                       expires=time.time()+5),None,None,None,SimpleNamespace(out_dir=tmp_path),q,{},release,w)
    send('live','Lia, pesquise outro tema')
    assert not w.issued and not calls


@pytest.mark.parametrize('mode', ['full','web'])
def test_shared_turn_without_second_wake_word(meeting,tmp_path,mode):
    w,q,calls,release,send=meeting
    w.room_mode=mode
    send('voice','Lia, está me ouvindo?')
    send('voice','Ana, abra o arquivo por favor.')
    send('voice','Lia, tudo certo?')
    assert not w.issued
    send('native1','Pesquise o ciclo da água e apresente na tela')
    send('chat','Lia, pesquise o ciclo da água e apresente na tela.')
    row,=finished(tmp_path,1)
    w.responses(q.poll(),time.monotonic())
    assert row['id'] in release and row['id'] in w.boards and w.ack_count==1
    assert not w.starts and not w.chat_only
    assert w.bound[row['id']]=='native1' and len(calls)==1


def test_shortcut_runner_modes(monkeypatch):
    seen=[]
    def capture(args,text,timeout):
        seen.append((args,text))
        return json.dumps(dict(type='result',session_id='test-room',exit_code=0,text='ok'))
    full=worker.Runner(room_mode='full')
    web=worker.Runner(room_mode='web')
    try:
        monkeypatch.setattr(full,'process',capture)
        for _ in range(2):full('room','Mostre o resultado')
        assert '--resume' in seen[-1][0]
        for args,text in seen:
            assert '--toolsets' not in args and '--yolo' not in args and 'Não publique nada' not in text
        monkeypatch.setattr(web,'process',capture)
        web('room','Pesquise nuvens')
        assert json.loads(seen[-1][1])['kind']=='web' and 'hermes_cli.main' not in seen[-1][0]
        for kind in ('hermes','cortex','screen','draft'):
            with pytest.raises(ValueError):web(kind,'exemplo')
        with pytest.raises(ValueError):worker.Runner(room_mode='unexpected')
    finally:full.close();web.close()


def test_page_requested_by_voice(meeting,tmp_path):
    w,q,calls,release,send=meeting
    w.room_mode='full'
    send('native1','uma apresentação na meeting do navegador com a página do YouTube')
    row,=finished(tmp_path,1)
    assert calls==[('room',row['text'])] and w.targets[row['id']]=='web' and not w.screens
    send('native2','Mande o link do YouTube no chat.')
    rows=finished(tmp_path,2)
    assert rows[-1]['id'] in release and rows[-1]['id'] in w.text_answers


@pytest.mark.parametrize('case',['board','web','refusal','no_frames','document','window'])
def test_shared_board_and_chat(tmp_path,monkeypatch,case):
    from google_meet_plugin import meet_bot
    state=meet_bot._BotState(tmp_path,'test','test')
    messages=[];stop={'stop':False};boards=[];speech=[];displays=[];checks=[]
    def poll():
        checks.append(1)
        if len(checks)<2:return None
        return dict(ok=case!='no_frames',kind=displays[-1]['kind'])
    class Page:
        def evaluate(self,code,*args):
            if '=>__edi.acknowledge' in code:return 0
            if code=='__edi.voiceCount()':return 1
            if '=>__edi.reply' in code:speech.append(args[0])
            if code=='__edi.drain()':return next(handoffs,[])
            return []
        def wait_for_timeout(self,t):
            time.sleep(.01)
            if speech and (case!='board' or len(boards)==2):stop['stop']=True
    class Executor:
        model='offline'
        def __init__(self,*,room_mode):assert room_mode=='full'
        def __call__(self,kind,text):
            assert kind=='room'
            if case!='board':
                return dict(kind='hermes',origin='session',answer='Não vou delegar a apresentação. Fora do escopo.' if case=='refusal' else 'https://example.org/')
            return dict(kind='hermes',origin='session',answer='Evaporação e chuva.\n\nSegundo quadro')
        def close(self):pass
    def chat(text):messages.append(text);return True
    request={'board':'Pesquise o ciclo da água e apresente','document':'Apresente o arquivo do relatório','window':'Compartilhe a janela do programa'}.get(case,'Encontre a página da linguagem e compartilha no seu navegador')
    handoffs=iter([[dict(id='live1',text=request)]])
    def incoming():
        if len(boards)==1 and not getattr(incoming,'sent',False):
            incoming.sent=True
            return [('', 'Lia, próxima página',None)]
        return []
    config.save('demo@example.org','Alex Silva','Lia')
    monkeypatch.setenv('HERMES_MEET_ROOM_DUPLEX','1')
    monkeypatch.setenv('HERMES_MEET_ROOM_MODE','full')
    monkeypatch.setenv('HERMES_MEET_ROOM_TOOLS','')
    monkeypatch.setattr(worker,'Runner',Executor)
    monkeypatch.setattr(room,'present',lambda p,s,cmd,e:boards.append(cmd['text']))
    monkeypatch.setattr(room,'make_voice',lambda *a:SimpleNamespace(start=lambda:True,tick=lambda:True,status=lambda:{}))
    monkeypatch.setattr(room,'Stage',lambda *a:SimpleNamespace(chat=chat,incoming=incoming,stop=lambda:None,stats=lambda:{},start_display=displays.append,poll_display=poll))
    monkeypatch.setattr(room,'activate_voice',lambda *a:None)
    monkeypatch.setattr(room,'audience',lambda *a:{'count':2})
    monkeypatch.setattr(room,'admit',lambda *a:room.OpenAudience())
    monkeypatch.setattr(room,'captions',lambda *a:None)
    monkeypatch.setattr(room,'capture_ready',lambda *a:True)
    room.run_room(Page(),SimpleNamespace(url='test',duration_s=2),state,stop,None,True,local_search=True)
    if case!='board':
        assert not boards and speech==[['live1',messages[-1]]]
        assert state.edi['sessionTurns']==1 and state.edi['startConfirmations']==1
        if case=='window':
            assert not displays and 'janela' in messages[-1] and 'atalho' not in messages[-1]
        elif case in ('refusal','document'):
            assert not displays and ('Fora do escopo' if case=='refusal' else 'arquivo') in messages[-1]
        else:
            assert len(checks)==2 and displays==[dict(kind='web',url='https://example.org/')]
            assert ('Não consegui' if case=='no_frames' else 'Estou apresentando') in messages[-1]
        return
    assert len(boards)==2 and 'Evaporação' in boards[0] and 'Segundo quadro' in boards[1]
    assert speech[0][0]=='live1' and 'Evaporação' in speech[0][1]
    assert any('Evaporação' in m for m in messages[1:]) and not any('privado' in m for m in messages[1:])
    assert state.edi['roomJobs']['chatObserved']==1 and state.edi['sessionTurns']==1


@pytest.mark.parametrize('mode', ['full','web'])
def test_live_instructions_for_shortcut(mode):
    from google_meet_plugin import edi_live
    prompt=edi_live.room_instructions(mode)
    assert 'sem repetir' in prompt and 'confirmação de início' not in prompt
    assert ('só pesquisa' in prompt)==(mode=='web')
    assert 'pedido completo' in prompt and 'leitura completa' in prompt


def test_second_request_to_present_does_not_repeat_work(meeting,tmp_path):
    w,q,calls,release,send=meeting
    w.room_mode='full'
    send('native1','Consulte as fontes')
    row,=finished(tmp_path,1)
    send('native2','Mas é para apresentar.')
    assert row['id'] in w.boards
    w.responses(q.poll(),time.monotonic())
    w.latest_pages=['resumo']
    send('native3','Apresente o resultado anterior')
    assert w.navigation==[(['resumo'],0)] and len(calls)==1
    send('voice','Lia, próxima página')
    assert len(calls)==1


def test_web_scope_no_local_query_or_ingested_result(monkeypatch):
    config.save('demo@example.org','Alex Silva','Lia')
    web=worker.Runner(room_mode='web')
    monkeypatch.setattr(web,'process',lambda *a:pytest.fail('unexpected process'))
    try:
        assert 'públicos' in web('room','Consulte no Cortex o meu projeto')['answer']
        assert not room.room_answer(dict(kind='hermes',origin='operator',answer='não compartilhar'))
        assert 'demo-value' not in room.room_answer(dict(kind='hermes',origin='session',answer='senha: demo-value'))
    finally:web.close()


def test_presentation_failure_is_not_success(monkeypatch):
    monkeypatch.setattr(room,'audience',lambda *a:None)
    def fail(*a):raise RuntimeError('video_not_verified')
    monkeypatch.setattr(room,'present',fail)
    w=room.Wake(True,shared=True,local_search=True)
    assert not room.room_board(w,None,SimpleNamespace(stop=lambda:None),None,['texto'],0)
    assert not w.pages
