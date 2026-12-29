import time
import pytest
from google_meet_plugin import meeting_config as cfg, meeting_room as room, meeting_jobs as jobs


@pytest.fixture
def shared(tmp_path):
    cfg.save('demo@example.org','Alex Silva','Lia')
    queue=jobs.Jobs(tmp_path)
    jobs.configure_executor(lambda k,p:{'kind':k,'answer':p})
    wake=room.Wake(duplex=True,shared=True,local_search=True)
    wake.bind_owner('verified',{'verified','guest'})
    release=set()
    def speak(text,who='Alex Silva',endpoint='verified',structured=True):
        room.route([(who,'Lia, '+text,endpoint,structured)],queue,tmp_path,{},release,wake)
        return jobs.list_jobs(tmp_path)
    try:
        yield wake,release,speak
    finally:
        queue.close();jobs.configure_executor(None)


@pytest.mark.parametrize('text',['pesquise energia solar','explique energia solar','qual é a capital da França?'])
def test_open_questions(shared,text):
    w,release,speak=shared
    row,=speak(text)
    assert row['status']!='pending' and row['id'] in release and not w.proposals


def test_private_request(shared):
    w,release,speak=shared
    row,=speak('consulte no Cortex o projeto Estudos sobre energia')
    assert row['status']!='pending' and not release and not w.proposals
    assert not w.question(row['id'],time.monotonic())


def test_no_scope_by_display_name(tmp_path):
    w=room.Wake(duplex=True,shared=True)
    q=jobs.Jobs(tmp_path)
    try:
        room.route([('Alex Silva','EDI, consulte no projeto Estudos sobre energia',None,True)],q,tmp_path,{},set(),w)
        assert not jobs.list_jobs(tmp_path) and w.notices
    finally:
        q.close()


def test_verified_owner(shared):
    w,release,speak=shared
    row,=speak('consulte no projeto Estudos sobre energia','Alex Silva','verified')
    assert row['status']!='pending' and not release


def test_other_endpoint_is_not_the_owner(shared):
    w,release,speak=shared
    assert not speak('procure no Cortex o arquivo HTML', 'Alex Silva', None)
    assert not speak('saia da chamada','Ana','guest') and not w.leave
    row,=speak('consulte no projeto Estudos sobre energia','Ana','guest')
    assert row['status']=='pending' and w.current and not release
    assert speak('autorizo o pedido 1','Ana','guest')[0]['status']=='pending'
    assert speak('autorizo o pedido 1')[0]['status']!='pending' and not release


def test_sound_check_without_live(shared):
    w,_,speak=shared
    w.offline=True
    assert not speak('está me ouvindo?') and 'legendas' in w.notices[0]


def test_approval_not_in_notes_or_native_queue(shared):
    w,_,_=shared
    text='Lia, autorizo o pedido 1 flor barco pedra janela'
    rows=[dict(text=text,speaker='Alex Silva',structured=True,stable=True,ts=time.time()*1000)]
    class Notes:
        def ingest(self,items): assert 'flor' not in str(items)
    assert list(room.caption_requests(Notes(),rows))[0][1]==text
    w.receive([dict(text=text,id='d1')],None,1)
    assert not w.waiting
