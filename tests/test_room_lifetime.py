from types import SimpleNamespace
import signal
import json
import pytest
from google_meet_plugin import edi_live, process_manager as pm, meet_bot


@pytest.mark.parametrize('mode,duration', [('full','0m'),('web','180m'),('full','12000m')])
def test_worker_accepts_shortcut_duration(monkeypatch,tmp_path,mode,duration):
    calls=[]
    def attempt(pw):
        calls.append(True)
        raise edi_live.Refused('fixture_end')
    monkeypatch.setattr(edi_live,'open_profile',attempt)
    monkeypatch.setenv('HERMES_MEET_ROOM_MODE',mode)
    state=meet_bot._BotState(tmp_path,'test','test')
    cfg=SimpleNamespace(auth_state=None,headed=False,duration_s=meet_bot._parse_duration(duration))
    assert cfg.duration_s==int(duration[:-1])*60
    edi_live.run(cfg,state,{'stop':False},'room')
    assert calls==[True]


@pytest.mark.parametrize('exited',[True,False])
def test_leave_never_kills_shortcut_jobs(tmp_path,monkeypatch,exited):
    record={'mode':'room','room_mode':'full','out_dir':str(tmp_path),'pid':12345}
    path=tmp_path/'active.json';path.write_text(json.dumps(record))
    (tmp_path/'status.json').write_text(json.dumps(dict(exited=exited,inCall=False,pid=12345)))
    signals=[]
    monkeypatch.setattr(pm,'_active_file',lambda:path)
    monkeypatch.setattr(pm,'_pid_is_recorded_bot',lambda *a:True)
    monkeypatch.setattr(pm,'_kill',lambda pid,sig:signals.append(sig))
    monkeypatch.setattr(pm.time,'sleep',lambda s:None)
    result=pm.stop()
    assert result['ok'] is exited
    assert signal.SIGKILL not in signals
    assert path.exists() is not exited
