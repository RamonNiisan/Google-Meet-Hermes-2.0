from google_meet_plugin import meeting_room as room, meeting_jobs as jobs
import google_meet_plugin as plugin


def test_bound_watch_reports_only_events(tmp_path,monkeypatch,capsys):
    pm=room.pm
    monkeypatch.setattr(pm,'_root',lambda:tmp_path)
    path=tmp_path/'abc-defg-hij-123456ffffff'
    q=jobs.Jobs(path)
    ident=q.submit('NÃO EXIBIR')
    monkeypatch.setattr(pm,'_read_active',lambda:dict(mode='room',out_dir=str(path)))
    st=dict(alive=True,inCall=True,outDir=str(path),edi={'phase':'room'})
    monkeypatch.setattr(pm,'status',lambda:st)
    assert not room.watch('outra')['ok']
    def step(delay):
        if jobs.list_jobs(path)[0]['status']=='pending': q.handoff(ident,'claim','Escopo privado')
        else: st['alive']=False
    monkeypatch.setattr(room.time,'sleep',step)
    assert room.watch(path.name)['ok']
    lines=capsys.readouterr().out.splitlines()
    assert lines==[f'MEET_EVENT {ident} pending',f'MEET_EVENT {ident} running']
    q.close()


def test_unrelated_session_does_not_close_room(monkeypatch):
    pm=room.pm
    monkeypatch.setattr(pm,'_read_active',lambda:{'mode':'room'})
    monkeypatch.setattr(pm,'status',lambda:{'ok':True,'alive':True})
    stops=[]
    monkeypatch.setattr(pm,'stop',lambda **kwargs:stops.append(kwargs))
    plugin._on_session_finalize('other-session')
    assert not stops
