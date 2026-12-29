import threading
import time
from types import SimpleNamespace

import pytest
from google_meet_plugin import meeting_jobs as jobs, meeting_room as room


@pytest.fixture
def call(tmp_path):
    wake = room.Wake(duplex=True, shared=True, local_search=True)
    wake.live_dialogue = True
    expected = room.OpenAudience()
    expected.ids = {'bot', 'p'}
    expected.wake = wake
    q = jobs.Jobs(tmp_path)
    release = set()
    jobs.configure_executor(lambda k,p: dict(kind=k, answer=p))
    def send(text, chat=False, ep='p', name='Alex Silva'):
        if chat:
            stage = SimpleNamespace(incoming=lambda: [(name,text,ep)], direct_chat=False)
            room.chat_requests(stage,wake,q,tmp_path,{},release,expected)
        else:
            room.route([(name,text,ep,True)],q,tmp_path,{},release,wake)
        return jobs.list_jobs(tmp_path)
    try:
        yield wake,expected,q,release,send
    finally:
        q.close()
        jobs.configure_executor(None)


@pytest.mark.parametrize('chat',[True,False])
def test_any_task_and_private_binding(call, tmp_path, monkeypatch, chat):
    w,expected,q,release,send = call
    row, = send('EDI, delegue: invente três nomes para um café',chat)
    assert row['status']=='pending' and not w.issued
    monkeypatch.setattr(room,'audience',lambda *args:None)
    cmd = dict(action='mine',text=row['id'],expires=time.time()+5)
    def attest():
        return room.dispatch(cmd,None,None,expected,SimpleNamespace(out_dir=tmp_path),q,{},release,w)
    assert attest()['submitted']==row['id'] and w.owner_endpoint=='p'
    with pytest.raises(ValueError): attest()
    expected.ids.add('g')
    rows=send('Delegue: pesquise no YouTube sobre astronomia',chat)
    assert len(w.issued)==2 and rows[-1]['id'] in release
    expected.ids.remove('g')
    rows=send('Redija um convite para a feira de ciências',chat)
    assert len(w.issued)==3 and rows[-1]['id'] not in release
    assert [r.get('approval',r.get('result'))['kind'] for r in rows]==['ask','web','draft']
    assert not w.leave


def test_delegation_does_not_turn_into_a_public_query(call):
    w,expected,q,release,send=call
    w.bind_owner('p',expected)
    row,=send('EDI, delegue: prepare um relatório com meus arquivos confidenciais')
    assert row['status']=='pending' and not release and not w.issued
    assert 'não executei' in w.notices[-1].lower()
    row2=send('EDI, delegue: pesquise no Cortex sobre história')[-1]
    assert row2['id'] in w.issued and not release


def test_guest_cannot_self_approve_free_text(call):
    w,expected,q,release,send=call
    expected.ids.add('g')
    w.bind_owner('p',expected)
    row,=send('EDI, delegue: invente uma charada',True,'g','Ana')
    assert w.current and not w.issued
    send('EDI, autorizo o pedido 1',True,'g','Ana')
    assert not w.issued
    send('EDI, autorizo o pedido 1',True)
    assert w.issued=={row['id']}


def test_burst_keeps_order_and_acknowledges_only_started_jobs(call,tmp_path):
    w,expected,q,release,send=call
    w.bind_owner('p',expected)
    gate=threading.Event()
    def slow(kind,text):
        gate.wait(5)
        return dict(kind=kind,answer=text)
    jobs.configure_executor(slow)
    try:
        for i in range(20):
            send(f'EDI, delegue: liste exemplos de flores do tipo {i}')
            if i==1: expected.ids.add('g')
            if i==10: expected.ids.remove('g')
        assert len(w.issued)==20
        w.responses(q.poll(),time.monotonic())
        assert 0<w.ack_count<=3
    finally:
        gate.set()
    end=time.monotonic()+6
    while time.monotonic()<end and any(r['status']!='completed' for r in jobs.list_jobs(tmp_path)):
        time.sleep(.01)
    w.responses(q.poll(),time.monotonic())
    assert w.ack_count==20
    assert [r['status'] for r in jobs.list_jobs(tmp_path)]==['completed']*20


def test_native_free_text_needs_exact_recent_owner_words(call,tmp_path):
    w,expected,q,release,send=call
    w.bind_owner('p',expected)
    text='Invente quatro opções de nome para um jornal'
    assert not send(text)
    now=time.monotonic()
    w.receive([dict(id='other',text='Pesquise '+text)],q,now,tmp_path,release)
    w.receive([],q,now+2,tmp_path,release)
    assert not jobs.list_jobs(tmp_path)
    w.receive([dict(id='exact',text=text)],q,now+2.1,tmp_path,release)
    w.receive([],q,now+4.2,tmp_path,release)
    row,=jobs.list_jobs(tmp_path)
    assert row['id'] in w.issued and w.bound[row['id']]=='exact'
    assert not release


def test_private_console_lists_then_attests_only_selected_request(monkeypatch,capsys):
    from google_meet_plugin import meeting_config as config
    answers=iter(['meu 1','pedidos','meu 2','meu 1','resultados',''])
    monkeypatch.setattr('builtins.input',lambda _:next(answers))
    calls=[]
    def control(action,text,run):
        calls.append((action,text,run))
        if action=='mine':return dict(queued='q')
        if action=='receipts':return dict(receipts=[dict(id='q',submitted='a',ownerBound=True)])
        return dict(untrusted_private_jobs=[dict(id='a',text='delegue: escreva um resumo',status='pending'),
            dict(id='b',text='dado'+chr(27),status='pending'),dict(id='c',text='tema',status='completed',result=dict(kind='draft',answer='rascunho pronto'))])
    monkeypatch.setattr(room,'control',control)
    config.private_console('run')
    assert [x for x in calls if x[0]=='mine']==[('mine','a','run')]
    output=capsys.readouterr().out
    assert 'rascunho pronto' in output and chr(27) not in output


def test_no_id_means_no_persistent_binding(call,monkeypatch,tmp_path):
    w,expected,q,release,send=call
    row,=send('EDI, delegue: liste três cores',True,None,'')
    assert not w.issued and row['status']=='pending'
    assert w.attest(row['id'],expected,tmp_path,release,time.monotonic())['submitted']==row['id']
    assert not w.owner_endpoint
    assert send('EDI, delegue: liste quatro cores',True,None,'')[-1]['status']=='pending'


def test_unverified_endpoint_cannot_survive_departure(call,tmp_path):
    w,expected,q,release,send=call
    row,=send('EDI, delegue: pesquise sobre astronomia')
    expected.ids.remove('p')
    with pytest.raises(ValueError):w.attest(row['id'],expected,tmp_path,release,time.monotonic())
    assert not w.owner_endpoint and not w.issued
