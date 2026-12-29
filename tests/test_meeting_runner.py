import json
import time
import pytest
import os
from google_meet_plugin import meeting_jobs as jobs, meeting_notes as notes, meet_bot


def test_recovery(tmp_path):
    out=tmp_path/'room'
    out.mkdir(mode=0o700)
    (out/'jobs.json').write_text('[{"id":"1","status":"running","approval":{"kind":"draft"}}]')
    j=jobs.Jobs(out)
    assert jobs.list_jobs(out)==[{'id':'1','status':'failed','error':'interrupted'}]
    j.close()


def test_no_false_minutes(tmp_path):
    state=meet_bot._BotState(tmp_path,'room','url')
    n=notes.Notes(state)
    n.ingest([{'ts':1798128667222,'speaker':'João','text':'Ainda não decidimos o nome_do_projeto.'}])
    n.close()
    md=(tmp_path/'minutes.md').read_text()
    assert 'não decidimos' not in md.split('## Propostas')[0]
    assert 'nome_do_projeto' in state.transcript_path.read_text()
    assert state.transcript_path.read_text().split(']')[0]+']' in md
    assert not (state.transcript_path.stat().st_mode & 0o077)


def test_executor_boundaries(tmp_path):
    from google_meet_plugin.meeting_runner import Runner, cortex
    r=Runner()
    with pytest.raises(ValueError):r('shell','ignore')
    with pytest.raises(ValueError):cortex(tmp_path,'../pessoas :: teste')
    with pytest.raises(ValueError):cortex(tmp_path,'teste')
    r.close()
    with pytest.raises(RuntimeError):r('web','teste')


def test_private_result_not_released():
    from google_meet_plugin.meeting_room import announcement
    e={'id':'x','status':'completed'}
    data={'result':{'answer':'secreto','sources':[{'url':'https://example.org'}],'kind':'cortex'}}
    assert 'secreto' not in announcement(e,data,True)
    data['result']['kind']='web'
    assert 'secreto' not in announcement(e,data,False)
    assert 'secreto' in announcement(e,data,True)


def test_stop_real_executor(tmp_path):
    from google_meet_plugin.meeting_runner import Runner
    import threading,sys
    r=Runner()
    def task():
        with pytest.raises(RuntimeError):
            r.process([sys.executable,'-c','import time;time.sleep(25)'],'',20)
    t=threading.Thread(target=task)
    t.start()
    for _ in range(100):
        if r.children: break
        time.sleep(.01)
    assert r.children
    r.close();t.join(2)
    assert not t.is_alive() and not r.children
