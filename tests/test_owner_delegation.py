import pytest
from google_meet_plugin import meeting_room as room, meeting_runner as runner, meeting_jobs as jobs, meeting_config as cfg


def test_retired_pair_option_never_starts_a_private_session(monkeypatch):
    from google_meet_plugin import process_manager as pm
    answers=iter(['https://meet.google.com/abc-defg-hij','','Dupla'])
    monkeypatch.setattr('builtins.input',lambda _:next(answers))
    monkeypatch.setattr(pm,'start',lambda **kw:kw)
    request=cfg.shortcut()
    assert request=={'ok':False,'error':'cancelled'}


@pytest.fixture
def pair(tmp_path):
    w=room.Wake(True,owner_pair=True,local_search=True)
    w.pinned_ids=frozenset({'owner','self'})
    w.live_dialogue=True
    q=jobs.Jobs(tmp_path)
    release=set()
    jobs.configure_executor(lambda k,p:dict(kind=k,payload=p))
    def send(text,name='Alex Silva',structured=True):
        room.route([(name,text,None,structured)],q,tmp_path,{},release,w)
        return [dict(r,approval=r.get('approval',r.get('result'))) for r in jobs.list_jobs(tmp_path)]
    try:yield w,send,release
    finally:q.close();jobs.configure_executor(None)


def test_youtube_continuation(pair):
    w,send,release=pair
    assert not send('Você consegue fazer uma pesquisa no YouTube agora?')
    assert 'tema' in w.notices.pop()
    row,=send('Sobre energia solar.')
    assert row['approval']==dict(kind='web',payload='site:youtube.com/watch energia solar')
    assert release==w.voice_only=={row['id']}
    assert len(send('EDI, pesquise no YouTube sobre energia solar.'))==1


def test_search_cortex_is_private(pair):
    w,send,release=pair
    assert not send('Faça uma pesquisa no YouTube agora.')
    row,=send('Faça uma pesquisa no córtex da minha data de nascimento.')
    assert row['approval']['kind']=='cortex' and not release and row['id'] in w.issued
    assert not w.current and not w.proposals
    assert 'Não encontrei' in room.announcement(dict(status='completed'),dict(result=dict(kind='cortex',sources=[])),False)


def test_private_context_only(pair):
    w,send,release=pair
    assert not send('Pesquise energia solar','Outro')
    assert not send('Pesquise energia solar',structured=False)
    assert not send('Ela disse para pesquisar energia solar')
    assert not send('Pesquise no YouTube minha senha')
    row,=send('EDI, você poderia consultar a internet sobre células fotovoltaicas?')
    assert row['approval']==dict(kind='web',payload='células fotovoltaicas')


def test_notes(tmp_path,monkeypatch):
    monkeypatch.setenv('CORTEX_ROOT',str(tmp_path))
    for folder in ['Projetos/Demo/Estado','Projetos/Demo/Logs','Pessoas/Privado','Pessoas']:
        p=tmp_path/folder;p.mkdir(exist_ok=True,parents=True)
        (p/'Outro.md').write_text('Data de nascimento: 01/02/2003\nCélulas fotovoltaicas em 2020')
    (tmp_path/'Pessoas/Alex Silva.md').write_text('Veja a ficha de nascimento.')
    assert not runner.execute('cortex','da minha data de nascimento',owner='Alex Silva')['sources']
    (tmp_path/'Pessoas/Alex Silva.md').write_text('**Data de nascimento:** 02/03/2004')
    result=runner.execute('cortex','minha data de nascimento',owner='Alex Silva')
    assert '02/03/2004' in result['answer']
    assert '2004' not in room.announcement(dict(status='completed'),dict(result=result),False)
    result=runner.execute('cortex','sobre celulas fotovoltaicas')
    assert {s['file'] for s in result['sources']}=={'Projetos/Demo/Estado/Outro.md','Pessoas/Outro.md'}


@pytest.mark.parametrize('text,kind,topic',[
    ('O que temos no Cortex sobre o projeto Aurora?', 'cortex', 'aurora'),
    ('Qual é a minha data de nascimento no Cortex?', 'cortex', 'nascimento'),
    ('Pesquise minha data de nascimento', 'cortex', 'nascimento'),
    ('Dá uma olhada pra mim na internet sobre memória de computadores.', 'web', 'memória de computadores'),
    ('Busca pra mim vídeos sobre café no YouTube.', 'web', 'site:youtube.com/watch'),
    ('Pesquise na web por IA.', 'web', 'ia'),
    ('Quero que você verifique no Cortex as decisões sobre educação.', 'cortex', 'educação'),
    ('EDI, faça uma pesquisa na internet sobre projetos de energia em 2025 e 2026.', 'web','2025 e 2026'),
])
def test_open_topics(pair,text,kind,topic):
    _,send,_=pair
    row,=send(text)
    assert row['approval']['kind']==kind and topic in row['approval']['payload']


def test_rejects_conflicting_source_and_unpinned_pair(pair,tmp_path):
    w,send,release=pair
    w.pinned_ids=frozenset()
    assert not send('Pesquise energia solar')
    assert not release


def test_console_results_are_inert(monkeypatch,capsys):
    answers=iter(['resultados',''])
    monkeypatch.setattr('builtins.input',lambda _:next(answers))
    from google_meet_plugin import meeting_room
    monkeypatch.setattr(meeting_room,'control',lambda *a:dict(untrusted_private_jobs=[dict(result=dict(kind='cortex',answer='dado privado'+chr(27)+'[0m'))]))
    cfg.private_console('run')
    output=capsys.readouterr().out
    assert 'dado privado' in output and chr(27) not in output


@pytest.mark.parametrize('audible',[True,False])
def test_voice_job_loop_without_caption_id(tmp_path,monkeypatch,audible):
    from types import SimpleNamespace
    import time
    from google_meet_plugin import meet_bot
    state=meet_bot._BotState(tmp_path,'test','test');stop={'stop':False}
    chat=[];said=[];ticks=[]
    root=tmp_path/'vault';p=root/'Projetos/Demo/Estado/Atual.md'
    p.parent.mkdir(parents=True);p.write_text('protocolo aurora: testeprivado')
    monkeypatch.setenv('CORTEX_ROOT',str(root))
    monkeypatch.setenv('HERMES_MEET_ROOM_DUPLEX','1')
    monkeypatch.setenv('HERMES_MEET_OWNER_PAIR','1')
    class Page:
        def evaluate(self,expr,*args):
            if expr=='window.__hermesMeetDrain()' and not ticks:
                return [dict(stable=True,speaker='Alex Silva',structured=True,text='Faça uma pesquisa no Cortex sobre protocolo aurora.',ts=time.time()*1000)]
            if expr=='s=>__edi.acknowledge(s)':said.append(args[0]);return 0
            if expr=='__edi.voiceCount()':return int(audible)
            if expr=='s=>__edi.say(s)':said.append(args[0])
            return []
        def wait_for_timeout(self,t):
            ticks.append(1);time.sleep(.02)
            if len(said)>=2:stop['stop']=True
            assert len(ticks)<240
    monkeypatch.setattr(room,'make_voice',lambda *a:SimpleNamespace(start=lambda:True,tick=lambda:True,status=lambda:{}))
    monkeypatch.setattr(room,'Stage',lambda *a:SimpleNamespace(chat=chat.append,incoming=lambda:[],stop=lambda:None,stats=lambda:{}))
    monkeypatch.setattr(room,'activate_voice',lambda *a:None)
    monkeypatch.setattr(room,'audience',lambda *a:{'count':2})
    monkeypatch.setattr(room,'admit',lambda *a:{'p','bot'})
    monkeypatch.setattr(room,'captions',lambda *a:None)
    monkeypatch.setattr(room,'capture_ready',lambda *a:True)
    room.run_room(Page(),SimpleNamespace(url='test',duration_s=30),state,stop,2,True,local_search=True)
    assert state.edi['issuedJobs']==1 and not state.edi['dynamic'] and state.edi['personalVoice']
    assert 'testeprivado' in jobs.list_jobs(tmp_path)[0]['result']['answer']
    assert 'testeprivado' not in str(chat+said) and len(chat)==(1 if audible else 2)
    if not audible:assert chat[-1]=='Vou consultar o Cortex.'
    assert len(said)==2 and said[0]=='Vou consultar o Cortex.' and 'privado' in said[1]
    assert state.edi['startConfirmations']==1
