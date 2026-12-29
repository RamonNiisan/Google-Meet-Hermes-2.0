import json
import threading
import time
from types import SimpleNamespace

import pytest
from google_meet_plugin import meeting_jobs as jobs, meeting_room as room, meeting_runner as worker


def response(sid='local-abcd',answer='conteudo-confidencial'):
    return '\n'.join(json.dumps(x) for x in [dict(type='tool_use',name='read_file'),
        dict(type='result',session_id=sid,exit_code=0,text=answer)])


def test_real_turn_contract(monkeypatch):
    calls=[]
    first=worker.Runner()
    second=worker.Runner()
    def process(self,args,text,timeout):
        calls.append((args,text))
        return response()
    monkeypatch.setattr(worker.Runner,'process',process)
    data=first('hermes','Compare isso com $HOME; --resume outra')
    first('hermes','E o segundo?')
    second('hermes','Outra sala')
    assert data['tools']==['read_file'] and data['answer']=='conteudo-confidencial'
    assert '--resume' not in calls[0][0] and '--resume' not in calls[2][0]
    assert calls[1][0][-2:]==['--resume','local-abcd']
    assert all('--yolo' not in a and '--query-file' in a and '$HOME' not in str(a) for a,t in calls)
    assert '$HOME' in calls[0][1] and 'high' in calls[0][0]
    assert 'conteudo-confidencial' not in room.announcement({'status':'completed'},{'result':data},False)
    first.close();second.close()


@pytest.mark.parametrize('data',['', '{}',response('--evil'), response(answer=''),
    response()+"\n"+response(),'{"type":"result","exit_code":1,"text":"oops","session_id":"abc"}'])
def test_no_false_success(data,monkeypatch):
    r=worker.Runner()
    monkeypatch.setattr(r,'process',lambda *a:data)
    with pytest.raises(RuntimeError):r('hermes','test')
    r.close()


@pytest.fixture
def active(tmp_path):
    w=room.Wake(duplex=True,shared=True,local_search=True)
    w.live_dialogue=True
    w.session_mode=True
    q=jobs.Jobs(tmp_path);release=set(); calls=[]
    expected=room.OpenAudience();expected.ids={'p','self'};expected.wake=w
    def execute(k,p):
        calls.append((k,p));return dict(kind=k,answer='segredo')
    jobs.configure_executor(execute)
    try:yield w,q,release,calls,expected
    finally:q.close();jobs.configure_executor(None)


def test_no_id_intake_native_caption_and_chat(active,tmp_path):
    w,q,release,calls,expected=active
    body='Compare o contrato do projeto com o cronograma usando o MCP'
    room.route([('Outra Pessoa','EDI, '+body,None,True)],q,tmp_path,{},release,w)
    now=time.monotonic()
    w.receive([dict(id='event1',text=body)],q,now,tmp_path,release)
    w.receive([dict(id='event2',text='Confira ainda o terceiro documento')],q,now+1,tmp_path,release)
    w.receive([],q,now+4,tmp_path,release)
    stage=SimpleNamespace(incoming=lambda:[('', 'EDI, consulte o Cortex via MCP',None)])
    room.chat_requests(stage,w,q,tmp_path,{},release,expected)
    rows=jobs.list_jobs(tmp_path)
    assert [x['text'] for x in rows]==[body,'Confira ainda o terceiro documento','consulte o Cortex via MCP']
    assert list(w.bound.values())==['event1','event2']
    assert all(x['status']=='pending' for x in rows) and not calls and not release
    assert not w.owner_endpoint and not any('autoria' in n for n in w.notices+w.chat_only)


def test_authenticated_turn_and_free_followup(active,tmp_path,monkeypatch):
    w,q,release,calls,expected=active
    monkeypatch.setattr(room,'audience',lambda *args:None)
    msg='Use o MCP para buscar a página de documentação e compare com o Cortex'
    cmd=dict(action='direct',text=msg,expires=time.time()+8)
    room.dispatch(cmd,None,None,expected,SimpleNamespace(out_dir=tmp_path),q,{},release,w)
    w.bind_owner('p',expected)
    room.route([('Alex Silva','EDI, agora monte dois quadros com isso','p',True)],q,tmp_path,{},release,w)
    for i in range(150):
        if len(calls)==2:break
        time.sleep(.01)
    assert calls==[('hermes',msg),('hermes','agora monte dois quadros com isso')]
    assert not release


def test_serial_turns_keep_context_but_do_not_block_other_jobs(active,tmp_path):
    w,q,release,calls,expected=active
    started=threading.Event(); gate=threading.Event(); other=threading.Event()
    def work(k,p):
        calls.append(p)
        if p=='one':started.set();gate.wait(3)
        if p=='web':other.set()
        return dict(kind=k,answer=p)
    jobs.configure_executor(work)
    try:
        for k,p in [('hermes','one'),('hermes','two'),('web','web')]:
            jobs.approve(tmp_path,q.submit(p),k,p)
            if p=='one':assert started.wait(1)
        assert other.wait(1) and calls==['one','web']
    finally:gate.set()
    for i in range(100):
        if len(calls)==3:break
        time.sleep(.01)
    assert calls==['one','web','two']


def test_private_pages_are_explicit_and_bounded():
    from google_meet_plugin.meeting_config import result_pages
    pages=result_pages(' '.join(['tema']*300))
    assert len(pages)>1 and all(len(p)<=360 for p in pages)
    assert ' '.join(pages)==' '.join(['tema']*300)


def test_operator_review_separate_from_identity(active,tmp_path,monkeypatch):
    w,q,release,calls,expected=active
    msg='Use o MCP para verificar o tempo em Lisboa'
    room.route([('Visitante','EDI, '+msg,None,True)],q,tmp_path,{},release,w)
    row,=jobs.list_jobs(tmp_path)
    assert not w.issued and not w.owner_endpoint
    monkeypatch.setattr(room,'audience',lambda *a:None)
    cmd=dict(action='run-item',text=row['id'],expires=time.time()+10)
    def run():return room.dispatch(cmd,None,None,expected,SimpleNamespace(out_dir=tmp_path),q,{},release,w)
    assert run()['submitted']==row['id']
    assert not w.owner_endpoint and not release
    with pytest.raises(ValueError):run()
    for _ in range(100):
        if calls:break
        time.sleep(.01)
    assert calls==[('hermes',msg)]


def test_show_only_previewed_page(monkeypatch):
    from google_meet_plugin import meeting_config as config
    answers=iter(['mostrar 1 1','resultado 1','mostrar 1 2','mostrar 1 1',''])
    monkeypatch.setattr('builtins.input',lambda _:next(answers))
    calls=[]
    def control(action,text,run):
        if action=='jobs':return dict(untrusted_private_jobs=[dict(result=dict(kind='hermes',answer='Quadro da aula'))])
        if action=='receipts':return dict(receipts=[dict(id='q',stage={'active':True})])
        calls.append((action,text));return dict(queued='q')
    monkeypatch.setattr(room,'control',control)
    config.private_console('run')
    assert calls==[('show','Quadro da aula')]


def test_undirected_meeting_talk_is_not_an_agent_turn(active,tmp_path):
    w,q,release,calls,expected=active
    w.bind_owner('p',expected)
    room.route([('Alex Silva','Compare o contrato com o documento','p',True)],q,tmp_path,{},release,w)
    assert not jobs.list_jobs(tmp_path) and not calls
    now=time.monotonic()
    w.receive([dict(id='ev',text='Compare o contrato com o documento')],q,now,tmp_path,release)
    w.receive([],q,now+2,tmp_path,release)
    row,=jobs.list_jobs(tmp_path)
    assert row['text']=='Compare o contrato com o documento' and w.bound[row['id']]=='ev'
    assert row['id'] in w.issued


def test_unstructured_request_no_id_not_dropped(active,tmp_path):
    w,q,release,calls,expected=active
    room.route([('', 'EDI, organize os argumentos da aula',None,False),
                ('You','EDI, repita os argumentos',None,True)],q,tmp_path,{},release,w)
    row,=jobs.list_jobs(tmp_path)
    assert row['text']=='organize os argumentos da aula' and row['status']=='pending'
    assert not calls


def test_portable_free_form_chat_intake(active,tmp_path):
    w,q,release,calls,expected=active
    stage=SimpleNamespace(incoming=lambda:[('Visitante','EDI, sincronize a base de fornecedores',None)])
    room.chat_requests(stage,w,q,tmp_path,{},release,expected)
    row,=jobs.list_jobs(tmp_path)
    assert row['status']=='pending' and not calls and not release


def test_public_chat_stays_conversation(active,tmp_path):
    w,q,release,calls,expected=active
    stage=SimpleNamespace(incoming=lambda:[('Visitante','EDI, como funciona um arco-íris?',None)])
    room.chat_requests(stage,w,q,tmp_path,{},release,expected)
    for _ in range(100):
        if calls:break
        time.sleep(.01)
    assert calls[0][0]=='ask' and release and not w.review


def test_session_free_verified_instruction_and_voice_controls(active,tmp_path):
    w,q,release,calls,expected=active
    w.bind_owner('p',expected)
    room.route([('Alex Silva','EDI, sincronize a base de fornecedores','p',True)],q,tmp_path,{},release,w)
    row,=jobs.list_jobs(tmp_path)
    assert row['id'] in w.issued
    room.route([('Alex Silva','EDI, saia','p',True)],q,tmp_path,{},release,w)
    assert w.leave


def test_room_scopes_stay_narrow(active,tmp_path):
    w,q,release,calls,expected=active
    w.scoped_only=True
    w.receive([dict(id='ev',text='EDI, delegue uma consulta')],q,1,tmp_path,release)
    w.receive([],q,4,tmp_path,release)
    assert not w.issued and not w.review and not calls


def test_explicit_handoff_not_duplicated(active,tmp_path):
    w,q,release,calls,expected=active
    text='EDI, delegue: monte uma apresentação do projeto'
    room.route([('Pessoa',text,None,True)],q,tmp_path,{},release,w)
    w.receive([dict(id='a',text=text)],q,50,tmp_path,release)
    w.receive([],q,54,tmp_path,release)
    row,=jobs.list_jobs(tmp_path)
    assert row['text']=='monte uma apresentação do projeto' and w.bound[row['id']]=='a'
    assert not calls


def test_private_result_exact_chat_page_and_voice(monkeypatch):
    from google_meet_plugin import meeting_config as config
    answers=iter(['falar 1 1','chat 1 1','resultado 1','chat 1 1','falar 1 1',''])
    monkeypatch.setattr('builtins.input',lambda _:next(answers))
    calls=[]
    def control(action,text,run):
        if action=='jobs':return dict(untrusted_private_jobs=[dict(result=dict(kind='hermes',answer='Linha aprovada'))])
        if action=='receipts':return dict(receipts=[dict(id='q',observed=True)])
        calls.append((action,text));return dict(queued='q')
    monkeypatch.setattr(room,'control',control)
    config.private_console('run')
    assert calls==[('chat','Linha aprovada'),('say','Linha aprovada')]


def test_no_promotion_by_text_or_live_command(active,tmp_path):
    w,q,release,calls,expected=active
    for line in ('executar 1','meu 1','mostrar 1 1'):
        room.route([('Alex Silva','EDI, '+line,None,True)],q,tmp_path,{},release,w)
    assert not calls and not w.issued and not w.owner_endpoint and not release
