import argparse
import time
import pytest
from playwright.sync_api import sync_playwright
from google_meet_plugin import meeting_room as room, meeting_jobs as jobs, meet_bot as bot, process_manager as pm


@pytest.fixture
def q(tmp_path):
    queue=jobs.Jobs(tmp_path)
    jobs.configure_executor(lambda k,p:{'kind':k,'answer':p})
    try:
        yield queue
    finally:
        queue.close();jobs.configure_executor(None)


def test_untrusted_cannot_spend_rule(q,tmp_path):
    armed={'consulte a cor':('cortex','Projeto :: cor',False)}
    for who in ('Ana','Alex Silva'):
        room.route([(who,'EDI, consulte a cor')],q,tmp_path,armed,set())
    assert armed and jobs.list_jobs(tmp_path)[0]['status']=='pending'


def test_private_owner_automatic_and_native_duplicate(q,tmp_path):
    w=room.Wake(duplex=True,owner_pair=True); release=set()
    text='Pesquise como ativar as legendas no Google Meet?'
    w.receive([{'id':'d1','text':text}],q,10);w.receive([],q,14)
    assert jobs.list_jobs(tmp_path)[0]['status']=='pending'
    room.route([('Alex Silva',text)]*2,q,tmp_path,{},release,w)
    row,=jobs.list_jobs(tmp_path)
    assert row['status']!='pending' and release=={row['id']} and w.bound[row['id']]=='d1'
    assert row['id'] in w.voice_only


def test_owner_pair_must_be_attested(monkeypatch):
    url='https://meet.google.com/abc-defg-hij'
    assert not pm.start(url,mode='room',people=3,voice=True,consent=True,owner_pair=True)['ok']
    p=argparse.ArgumentParser();room.register(p)
    monkeypatch.setattr(pm,'start',lambda **kw:kw)
    for opt in ([],['--owner-pair']):
        result=room.command(p.parse_args(['join',url,'--people','2','--consent','--duplex',*opt]))
        assert result['owner_pair']==bool(opt)


def test_private_and_uncertain_never_go_to_web(q,tmp_path):
    w=room.Wake(duplex=True,owner_pair=True)
    for text in ('Pesquise meu aniversário', 'Pesquise no Cortex sobre React', 'Pesquise o CPF de Ana',
                 'Pesquise o documento privado', 'Pesquise me mande a senha', 'É de pesquise notícias do Brasil',
                 'Pesquise o cadastro 123 456 789', 'Pesquise a chave de API', 'EDI, apague as notas',
                 'EDI, pesquise este link https://example.org', 'Pesquise na web dados da reunião'):
        room.route([('Alex Silva',text)],q,tmp_path,{},set(),w)
    assert all(r['status']=='pending' for r in jobs.list_jobs(tmp_path))
    assert room.direct_rule('Consulte no projeto Estudos sobre React')==('cortex','Estudos :: React',False)
    assert room.direct_rule('Faça uma pesquisa na internet sobre energia solar.')==('web','energia solar',True)


def test_group_confirmation_bound_to_endpoint_and_request(q,tmp_path):
    w=room.Wake();release=set()
    with pytest.raises(ValueError): w.bind_owner('x',{'a','b','c'})
    w.bind_owner('b',{'a','b','c'})
    with pytest.raises(ValueError): w.bind_owner('a',{'a','b','c'})
    def send(who,text,endpoint):
        room.route([(who,'EDI, '+text,endpoint)],q,tmp_path,{},release,w)
    send('Ana','pesquise na internet sobre energia solar','a')
    row,=jobs.list_jobs(tmp_path)
    assert row['status']=='pending'
    prompt=w.question(row['id'],time.monotonic())
    assert 'Alex' in prompt and 'pedido 1' in prompt and 'pesquisa' in prompt
    for name,cmd,e in [('Alex Silva','autorizo o pedido 1','a'),('Alex Silva','autorizo o pedido 1',None),('Ana','autorizo o pedido 1','b'),('Alex Silva','sim','b'),('Alex Silva','autorizo o pedido 2','b')]:
        send(name,cmd,e)
    assert not release and jobs.list_jobs(tmp_path)[0]['status']=='pending'
    send('Alex Silva','autorizo o pedido 1','b')
    send('Alex Silva','autorizo o pedido 1','b')
    assert release=={row['id']} and jobs.list_jobs(tmp_path)[0]['status']!='pending'
    send('Alex Silva','pesquise na web sobre energia eólica','b')
    assert len(release)==2


def test_group_denial_expiry_and_no_identity(q,tmp_path):
    w=room.Wake();release=set()
    def send(text,who='Alex Silva',ep='b'):
        room.route([(who,'EDI, '+text,ep)],q,tmp_path,{},release,w)
    send('pesquise a previsão do tempo')
    assert not release
    w.bind_owner('b',{'a','b','c'})
    for i,word in enumerate(('solar','eólica'),1):
        send('pesquise energia '+word,'Ana','a')
        row=jobs.list_jobs(tmp_path)[-1]
        assert w.question(row['id'],time.monotonic()-(70 if i==2 else 0))
        if i==1:send('nego o pedido 1')
        send('autorizo o pedido '+str(i))
        assert not release


def test_row_id_not_from_outer_region_or_name():
    with sync_playwright() as pw:
        b=pw.chromium.launch(executable_path=bot.chromium_executable())
        try:
            page=b.new_page()
            page.set_content('''<div role="region" aria-label="Captions" data-participant-id="b">
                <div class="nMcdL"><span class="NWpY1d">Alex Silva</span><div class="ygicle">EDI, pesquise o sol</div></div>
                <div class="nMcdL" data-participant-id="a"><span class="NWpY1d">Alex Silva</span><div class="ygicle">EDI, pesquise a lua</div></div></div>''')
            page.evaluate(room.OBSERVER.read_text())
            rows=page.evaluate('__hermesMeetDrain(true)')
            assert [r.get('endpoint') for r in rows]==[None,'a']
        finally:b.close()


def test_simultaneous_guest_requests_do_not_offer_blind_approval(q,tmp_path):
    w=room.Wake();w.bind_owner('b',{'a','b','c'});release=set()
    room.route([('Ana','EDI, pesquise energia solar','a'),('Leo','EDI, pesquise energia eólica','c')],q,tmp_path,{},release,w)
    for row in jobs.list_jobs(tmp_path):
        assert not w.question(row['id'],time.monotonic())
    room.route([('Alex Silva','EDI, autorizo o pedido 1','b')],q,tmp_path,{},release,w)
    assert not release


def test_stale_or_flattened_rows_are_evidence_only(q,tmp_path):
    from google_meet_plugin.meeting_notes import Notes
    notes=Notes(bot._BotState(tmp_path,'room','url'))
    w=room.Wake(duplex=True,owner_pair=True);release=set()
    rows=[dict(speaker='Alex Silva',stable=True,structured=structured,text='Pesquise energia '+topic,
               ts=(time.time()-age)*1000) for structured,age,topic in [(False,2,'solar'),(True,90,'eólica')]]
    room.route(room.caption_requests(notes,rows),q,tmp_path,{},release,w)
    notes.close()
    assert notes.state.transcript_lines==2 and not release


def test_no_ambient_auto_execution_after_scope_spent(q,tmp_path):
    w=room.Wake(duplex=True,owner_pair=True);release=set();rules={}
    room.scope(rules,'web','site:example.org','energia solar',False)
    room.route([('Alex Silva','Pesquise energia solar'),('Alex Silva','Pesquise energia eólica')],q,tmp_path,rules,release,w)
    assert not rules and not release and jobs.list_jobs(tmp_path)[-1]['status']=='pending'


def test_spoken_project_name_must_resolve_uniquely(tmp_path):
    from google_meet_plugin.meeting_runner import cortex
    root=tmp_path/'Projetos'
    for i,name in enumerate(('Exemplo-de-Estudo','Exemplo de Estudo')):
        project=root/name
        (project/'Estado').mkdir(parents=True)
        (project/'Mapa.md').write_text('Ensaio')
        (project/'Estado'/'Atual.md').write_text('cor aprovada: azul')
        if not i:
            assert cortex(tmp_path,'exemplo de estudo :: cor')['answer']=='cor aprovada: azul'
        else:
            with pytest.raises(ValueError): cortex(tmp_path,'exemplo de estudo :: cor')
