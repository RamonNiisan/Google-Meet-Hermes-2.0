import time
import pytest
from google_meet_plugin import meeting_room as room, meeting_jobs as jobs, meeting_runner as runner


@pytest.fixture
def call(tmp_path):
    w=room.Wake(True,shared=True,local_search=True)
    q=jobs.Jobs(tmp_path)
    release=set()
    jobs.configure_executor(lambda k,p: {'kind':k,'answer':p})
    w.bind_owner('ep',{'ep'})
    def send(text,who='Alex Silva',structured=True):
        room.route([(who,text,'ep' if who=='Alex Silva' else 'other',structured)],q,tmp_path,{},release,w)
        return jobs.list_jobs(tmp_path)
    try:
        yield w,q,send,release
    finally:
        q.close();jobs.configure_executor(None)


def test_fragments_and_private_followup(call,tmp_path,monkeypatch):
    w,q,send,release=call
    root=tmp_path/'vault'; file=root/'Infraestrutura/Visões/Painel das Crons/site/index.html'
    file.parent.mkdir(parents=True);file.write_text('<p>private text</p>')
    (root/'Infraestrutura/Visões/Outras Crons.html').symlink_to('/dev/null')
    monkeypatch.setenv('CORTEX_ROOT',str(root))
    work=runner.Runner(); jobs.configure_executor(work)
    try:
        assert not send('Procure no córtex.')
        assert not send('ok um')
        assert not send('um HTML das crons','Outro')
        send('ok Arquivo que você gerou para mim no HTML com todas as Cronos que tinham nos rodando.')
        send('Quando encontrar ele apresente ele.')
        for _ in range(200):
            if any(e['status']=='completed' for e in q.poll()):break
            time.sleep(.01)
        row,=jobs.list_jobs(tmp_path)
        assert row['result']['sources']==[{'file':str(file.relative_to(root))}]
        assert not release and not w.proposals and 'private text' not in str(row)
        assert any('privad' in n for n in w.notices)
    finally:work.close()


def test_handoffs_alone_cannot_fill_queue_or_trigger_speech(call):
    w,q,send,release=call
    for i,text in enumerate(['','ok','Já encontrou?','Pesquise energia solar','apresente a página do YouTube']):
        w.receive([dict(id=str(i),text=text)],q,1)
    w.receive([],q,5)
    assert not send('ela disse pesquise energia solar') and not w.notices
    assert not w.responses([dict(id='1',status='pending')],7) and not w.responses([],15)
    assert not send('Pesquise energia solar','You')
    assert not send('Pesquise energia solar',structured=False)
    assert not send('EDI, o que você está fazendo?')


def test_direct_lookup_once_and_exit(call):
    w,q,send,release=call
    send('Pesquise na internet sobre energia solar.')
    send('EDI, pesquise na internet sobre energia solar')
    row,=send('saia da chamada')
    assert row['status']!='pending' and release=={row['id']} and w.leave


def test_spoken_screen(call):
    w,q,send,release=call
    assert not send('Apresente a página https://example.org')
    assert not send('me apresente')
    row,=send('a página do YouTube.')
    assert row['status']!='pending' and row['id'] in w.screens and not release
    assert not w.leave
    send('saia da chamada','You')
    assert not w.leave


def test_status_is_not_sent_during_retry():
    alert=room.VoiceNotice()
    assert not alert.update(False,True)
    assert not alert.update(True,False)
    assert alert.update(False,False)
    assert not alert.update(False,False)
    assert 'voltou' in alert.update(True,False)
    assert not alert.update(True,False)


def test_no_false_presentation(monkeypatch):
    log=[]
    class Stage:
        def stop(self):log.append('stop')
    def present(*a): raise RuntimeError('video_not_verified')
    monkeypatch.setattr(room,'present',present)
    shown,msg=room.show_public(None,Stage(),None,{'kind':'screen','png':'abc'})
    assert not shown and log==['stop'] and 'Não consegui' in msg


def test_only_catalogued_screens():
    with pytest.raises(ValueError):runner.execute('screen','https://example.org')


def test_no_challenge_or_queue_for_conversation(tmp_path):
    w=room.Wake(True,shared=True,local_search=True)
    assert 'identify' not in room.ACTIONS and not hasattr(w,'attribution')
    w.live_dialogue=True
    q=jobs.Jobs(tmp_path)
    try:
        for phrase in ('Ed, qual é a capital do Japão?', 'É de teste de voz.', 'EDI, como funciona uma nuvem?',
                       'Conseguiu reconhecer meu comando?', 'Me responda por voz.', 'Me mostre um exemplo.', 'E por que isso acontece?'):
            room.route([('Alex Silva',phrase,None,True)],q,tmp_path,{},set(),w)
        assert not w.quiet and not w.chat_only and not w.notices and not jobs.list_jobs(tmp_path)
        room.route([('Alex Silva','EDI, procure no Cortex contratos',None,True)],q,tmp_path,{},set(),w)
        held,=jobs.list_jobs(tmp_path)
        assert held['status']=='pending' and not w.issued and not w.owner_endpoint
    finally:q.close()


def test_silence_and_actual_status(call):
    w,q,send,release=call
    send('Explique energia solar.')
    send('Pare de falar.')
    assert w.interrupt
    send('Já terminou?')
    assert 'Nesta chamada:' in w.notices[-1]


def test_terminal_direct_without_guest_grant(call,tmp_path,monkeypatch):
    from types import SimpleNamespace
    w,q,send,release=call
    w.owner_endpoint=None
    monkeypatch.setattr(room,'audience',lambda *a:None)
    cmd={'action':'direct','text':'procure no cortex o HTML das crons','expires':time.time()+20}
    receipt=room.dispatch(cmd,None,None,None,SimpleNamespace(out_dir=tmp_path),q,{},release,w)
    row,=jobs.list_jobs(tmp_path)
    assert receipt['submitted']==row['id'] and row['status']!='pending' and not release
    assert w.owner_endpoint is None
    with pytest.raises(ValueError):room.dispatch(cmd,None,None,None,SimpleNamespace(out_dir=tmp_path),q,{'rule':1},release,w)
