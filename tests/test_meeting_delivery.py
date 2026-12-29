import time
from types import SimpleNamespace
import pytest
from google_meet_plugin import meeting_room as room, meeting_jobs as jobs, meeting_runner as runner


@pytest.fixture
def relay(tmp_path):
    w=room.Wake(True,owner_pair=True,local_search=True)
    w.pinned_ids=frozenset({'bot','peer'})
    w.live_dialogue=True
    q=jobs.Jobs(tmp_path)
    jobs.configure_executor(lambda k,p:dict(kind=k,answer=p))
    release=set()
    def caption(text):
        room.route([('Alex Silva',text,None,True)],q,tmp_path,{},release,w)
    def chat(text,name='',ep=None):
        stage=SimpleNamespace(incoming=lambda:[(name,text,ep)])
        room.chat_requests(stage,w,q,tmp_path,{},release,w.pinned_ids)
    try:yield w,q,release,caption,chat
    finally:q.close();jobs.configure_executor(None)


@pytest.mark.parametrize('personal',[False,True])
def test_chat_and_spoken_test_are_conversation(relay,personal,tmp_path):
    w,q,release,caption,chat=relay
    w.personal=w.owner_pair=personal
    chat('Edi diga teste')
    assert w.chat_only==['teste']
    w.chat_only.clear()
    caption('Envie uma mensagem de teste no chat.')
    assert w.chat_only==['teste']
    assert not w.notices and not jobs.list_jobs(tmp_path)


def test_cortex_question_and_ack_once(relay,tmp_path):
    w,q,release,caption,chat=relay
    caption('Qual é a minha data de nascimento?')
    caption('Qual é a minha data de nascimento?')
    row,=jobs.list_jobs(tmp_path)
    ident=row['id']
    assert not release and ident in w.issued
    running=dict(id=ident,status='running')
    assert not w.responses([running],0)
    assert w.starts==['Vou consultar o Cortex.']
    assert not w.responses([running],1) and len(w.starts)==1
    assert w.responses([dict(id=ident,status='completed')],2)
    assert len(w.starts)==1


def test_status_speaks_truth_and_not_an_action(relay,tmp_path):
    w,q,release,caption,chat=relay
    caption('A tarefa foi delegada.')
    assert 'Não há tarefa' in w.notices.pop()
    caption('Já recebeu a resposta da minha primeira pergunta.')
    assert 'Não há tarefa' in w.notices.pop()
    assert not jobs.list_jobs(tmp_path)


def test_browser_request_does_not_require_url(relay,tmp_path):
    w,q,release,caption,chat=relay
    caption('Abra o navegador e compartilha ele na')
    row,=jobs.list_jobs(tmp_path)
    assert row['id'] in w.screens
    assert not release


def test_public_chat_question_no_admin_access(relay,tmp_path):
    w,q,release,caption,chat=relay
    w.owner_pair=w.personal=False
    chat('EDI, por que o céu muda de cor?')
    row,=jobs.list_jobs(tmp_path)
    assert row['id'] in w.text_answers and row['id'] not in w.issued
    chat('EDI, saia da reunião')
    chat('EDI, busque no Cortex meus dados')
    assert len(jobs.list_jobs(tmp_path))==1 and not w.leave
    assert 'atalho' not in str(w.chat_only+w.notices)


def test_pinned_chat_routes_to_executor(relay,tmp_path):
    w,q,release,caption,chat=relay
    chat('EDI, pesquise na web sobre biomas brasileiros','Alex Silva')
    row,=jobs.list_jobs(tmp_path)
    assert row['id'] in w.issued and row['id'] in w.text_answers
    assert row['id'] in release


def test_native_recovery_only_on_verified_matching_caption(relay,tmp_path):
    w,q,release,caption,chat=relay
    now=time.monotonic()
    text='EDI, pesquise no córtex a minha data de nascimento'
    w.receive([dict(id='one',text=text)],q,now)
    w.receive([],q,now+2.5,tmp_path,release)
    assert not jobs.list_jobs(tmp_path)
    caption('nascimento')
    w.receive([dict(id='two',text=text)],q,now+3,tmp_path,release)
    w.receive([],q,now+6,tmp_path,release)
    row,=jobs.list_jobs(tmp_path)
    assert row['id'] in w.issued and not release
    assert w.bound[row['id']]=='two'


def test_unknown_mixed_audio_cannot_trigger_web(relay,tmp_path):
    w,q,release,caption,chat=relay
    caption('brasileiros')
    now=time.monotonic()
    w.receive([dict(id='native',text='pesquise dados brasileiros')],q,now,tmp_path,release)
    w.receive([],q,now+3,tmp_path,release)
    assert not jobs.list_jobs(tmp_path)


def test_group_chat_guest_and_verified_owner(relay,tmp_path):
    w,q,release,caption,chat=relay
    w.owner_pair=w.personal=False
    w.pinned_ids=frozenset({'p','g','bot'})
    w.bind_owner('p',w.pinned_ids)
    chat('EDI, pesquise sobre vulcões','Bia','g')
    row,=jobs.list_jobs(tmp_path)
    assert row['status']=='pending' and not w.issued and 'pedido 1' in w.chat_only.pop()
    chat('EDI, autorizo o pedido 1','Alex Silva','p')
    assert w.issued==release==w.text_answers=={row['id']}
    chat('EDI, o que você acha da energia solar?','Bia','g')
    assert len(w.text_answers)==2 and len(w.issued)==1
    chat('EDI, em que ano começou o projeto Aurora no Cortex?','Alex Silva','p')
    assert len(w.issued)==2 and len(release)==2


def test_verified_voice_fragment_and_chat_continuation(relay,tmp_path):
    w,q,release,caption,chat=relay
    chat('EDI, pesquise no YouTube','Alex Silva')
    assert 'tema' in w.chat_only.pop()
    chat('EDI, sobre aurora boreal','Alex Silva')
    first,=jobs.list_jobs(tmp_path)
    assert first['id'] in w.issued and first['id'] in release
    caption('Pode me dizer o que temos no Cortex sobre o atlas?')
    assert len(w.issued)==2 and len(release)==1


def test_web_corroboration_is_exact_public_subject_only(relay,tmp_path):
    w,q,release,caption,chat=relay
    caption('energia solar em Minas Gerais')
    now=time.monotonic()
    w.receive([dict(id='web',text='pesquise na web sobre energia solar em Minas Gerais')],q,now,tmp_path,release)
    w.receive([],q,now+3,tmp_path,release)
    row,=jobs.list_jobs(tmp_path)
    assert row['id'] in w.issued and row['id'] in release
    assert w.bound[row['id']]=='web'


def test_chat_room_delivery_before_result(tmp_path,monkeypatch):
    from google_meet_plugin import meet_bot
    state=meet_bot._BotState(tmp_path,'fake','fake')
    messages=[];ticks=[];stop={'stop':False}
    class Page:
        def evaluate(self,*args):return []
        def wait_for_timeout(self,t):
            ticks.append(1);time.sleep(.01)
            if len(messages)>=3:stop['stop']=True
            assert len(ticks)<100
    class Executor:
        model='offline fixture'
        def __call__(self,kind,text):
            assert kind=='web'
            return dict(kind=kind,answer='Síntese',sources=[dict(url='https://example.org/')])
        def close(self):pass
    def chat(text):messages.append(text);return True
    def incoming():return [('Alex Silva','Edi pesquise energia eólica',None)] if len(ticks)==1 else []
    monkeypatch.setenv('HERMES_MEET_OWNER_PAIR','1')
    monkeypatch.setenv('HERMES_MEET_ROOM_DUPLEX','1')
    monkeypatch.setattr(runner,'Runner',Executor)
    monkeypatch.setattr(room,'make_voice',lambda *a:SimpleNamespace(start=lambda:True,tick=lambda:True,status=lambda:{}))
    monkeypatch.setattr(room,'Stage',lambda *a:SimpleNamespace(chat=chat,incoming=incoming,stop=lambda:None,stats=lambda:{}))
    monkeypatch.setattr(room,'activate_voice',lambda *a:None)
    monkeypatch.setattr(room,'audience',lambda *a:{'count':2})
    monkeypatch.setattr(room,'admit',lambda *a:{'p','bot'})
    monkeypatch.setattr(room,'captions',lambda *a:None)
    monkeypatch.setattr(room,'capture_ready',lambda *a:True)
    room.run_room(Page(),SimpleNamespace(url='test',duration_s=30),state,stop,2,True,local_search=True)
    assert messages[1:]==['Vou pesquisar na internet.','Síntese https://example.org/']
    assert state.edi['startConfirmations']==state.edi['issuedJobs']==1


def test_verified_pair_no_wake_word_no_repeated_label(relay,tmp_path):
    w,q,release,caption,chat=relay
    chat('Pesquise na internet sobre estrelas','Alex Silva','peer')
    assert len(w.issued)==1 and w.issued==release
    room.route([('','Consulte no Cortex o projeto Aurora','peer',True)],q,tmp_path,{},release,w)
    assert len(w.issued)==2 and len(release)==1
    chat('Pesquise cometas','','peer')
    assert len(w.issued)==3 and len(release)==2
    assert not w.current and not w.proposals


def test_group_endpoint_without_extra_label(relay,tmp_path):
    w,q,release,caption,chat=relay
    w.personal=w.owner_pair=False
    w.pinned_ids=frozenset({'bot','peer','other'})
    w.bind_owner('peer',w.pinned_ids)
    chat('EDI, pesquise na internet sobre marés','','peer')
    assert len(w.issued)==1 and w.issued==release
    room.route([('','EDI, procure no Cortex a nota Aurora','peer',True)],q,tmp_path,{},release,w)
    assert len(w.issued)==2 and len(release)==1
    chat('EDI, pesquise sobre astronomia','Bia','peer')
    chat('EDI, pesquise sobre astronomia','','other')
    assert len(w.issued)==2 and not w.current


def test_no_inference_from_unbound_or_self_rows(relay,tmp_path):
    w,q,release,caption,chat=relay
    chat('Pesquise notícias','','peer')
    chat('Pesquise notícias','You','bot')
    room.route([('','EDI, pesquise notícias','peer',True)],q,tmp_path,{},release,w)
    assert not w.issued
    room.route([('Alex Silva','Olá','peer',True)],q,tmp_path,{},release,w)
    chat('EDI, pesquise notícias','','bot')
    room.route([('','EDI, pesquise notícias','peer',False)],q,tmp_path,{},release,w)
    chat('EDI, pesquise notícias','Outro','peer')
    assert not w.issued
    chat('Procure no Cortex o calendário','','peer')
    assert len(w.issued)==1 and not release
