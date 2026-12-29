import json
import os
import pytest
from google_meet_plugin import tools, process_manager as pm, meeting_room as room


def test_room_link_detached(monkeypatch):
    calls=[]
    monkeypatch.setattr(pm,'start',lambda **kw: calls.append(kw) or {'ok':True})
    args=dict(mode='room',people=2,url='https://meet.google.com/abc-defg-hij',duplex=True,consent=True,owner_pair=True)
    for invalid in ({'people':3},{'consent':False},{'consent':'false'},{'node':'not-local'},{'url':'https://example.org'},{'duplex':False}):
        assert not json.loads(tools.handle_meet_join(dict(args,**invalid)))['success']
    assert not calls
    assert json.loads(tools.handle_meet_join(args,session_id='desktop'))['success']
    launch,=calls
    assert launch['mode']=='room' and not launch.get('session_id') and launch['voice'] and launch['owner_pair']


def test_portable_profile(tmp_path):
    from google_meet_plugin import meeting_config as cfg
    cfg.path().unlink()
    assert not cfg.settings()['email']
    for owner in ('','.*','Bad\nActor','You','Ana; echo'):
        with pytest.raises(ValueError):cfg.save('demo@example.org',owner,'Lia')
    cfg.save('demo@example.org','Alex Silva','Lia')
    assert cfg.settings()['email']=='demo@example.org' and cfg.path().stat().st_mode & 0o777==0o600
    assert room.request('Alex Silva','Lia, explique energia')=='explique energia'
    assert room.request('Lia','Lia, explique energia') is None
    assert room.Wake(duplex=True,owner_pair=True).owns('Alex Silva',None)
    assert not room.Wake(duplex=True,owner_pair=True).owns('Alguém',None)
    cfg.path().chmod(0o644)
    with pytest.raises(ValueError):cfg.settings()


def test_shortcut_dry_run():
    from google_meet_plugin import meeting_config as cfg
    assert not cfg.launch('https://meet.google.com/abc-defg-hij',2,False,True,True,False,dry=True)['ok']
    assert not cfg.launch('https://meet.google.com/abc-defg-hij?x',2,True,True,True,True,dry=True)['ok']
    assert cfg.launch('https://meet.google.com/abc-defg-hij',2,True,True,True,True,dry=True)['dryRun']
