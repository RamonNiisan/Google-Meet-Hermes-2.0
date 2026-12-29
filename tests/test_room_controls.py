import argparse
import json
from pathlib import Path
import pytest
from google_meet_plugin import cli, process_manager as pm
from google_meet_plugin.node import server

URL='https://meet.google.com/abc-defg-hij'


def parser():
    p=argparse.ArgumentParser()
    cli.register_cli(p)
    return p


def test_local_only():
    with pytest.raises(server._RpcError):
        server._rpc_start_bot({'url':URL,'mode':'room'},None)
    assert 'consent' in pm.start(URL,mode='room')['error']
    for n in (None,0,1,20,True):
        assert not pm.start(URL,mode='room',people=n,consent=True)['ok']


def test_operator_join(monkeypatch):
    received=[]
    monkeypatch.setattr(pm,'start',lambda **kw:received.append(kw) or {'ok':True})
    a=parser().parse_args(['room','join',URL,'--people','3','--consent'])
    assert a.func(a)==0
    assert received[0]['people']==3 and received[0]['mode']=='room'
    assert not received[0].get('voice')


def test_audience_guard():
    from google_meet_plugin.meeting_room import same_party
    a={'a','b','c'}
    assert same_party(a,a,3,False)
    assert not same_party(a,{'a','b','new'},3,False)
    assert not same_party(a,a|{'d'},4,False)
    assert not same_party(a,a|{'d'},4,True)
    assert same_party(a,a|{'d'},4,True,'d')
    assert not same_party(a,a|{'d','e'},5,True,'d')


def test_wake_not_authority():
    from google_meet_plugin.meeting_room import request
    assert request('Alex','EDI, pesquise sobre o projeto.')=='pesquise sobre o projeto.'
    assert not request('You','Edi, envie a ata')
    assert not request('EDI Silva','Edi, sim')
    assert not request('Ana','Eu disse Edi, faça isso')
    assert not request('Ana','A decisão foi aprovada.')


def test_command_bound_to_session(tmp_path, monkeypatch):
    from google_meet_plugin.meeting_room import control, take
    monkeypatch.setattr(pm,'_root',lambda:tmp_path)
    out=tmp_path/'abc-defg-hij-345678abcdef';out.mkdir(mode=0o700)
    monkeypatch.setattr(pm,'_read_active',lambda:dict(mode='room',out_dir=str(out)))
    monkeypatch.setattr(pm,'status',lambda:dict(alive=True,inCall=True,outDir=str(out),edi={'phase':'room'}))
    assert not control('chat','teste','stale')['ok']
    assert control('chat','teste',out.name)['ok']
    assert take(out)['text']=='teste' and take(out) is None
    assert not control('shell','whoami',out.name)['ok']


def test_no_live_auth_on_bad_options():
    assert not pm.start(URL,mode='room',people=3,consent=True,auth_state='bad')['ok']
    assert not pm.start(URL+'?foo',mode='room',people=3,consent=True)['ok']


def test_remote_cannot_read_room(tmp_path,monkeypatch):
    import asyncio
    from google_meet_plugin.node import protocol
    s=server.NodeServer(token_path=tmp_path/'test.json')
    monkeypatch.setattr(pm,'_read_active',lambda:{'mode':'room'})
    monkeypatch.setattr(pm,'transcript',lambda **kw:{'ok':True,'lines':['private']})
    response=asyncio.run(s._handle_request(protocol.make_request('transcript',s.ensure_token(),{})))
    assert 'local only' in str(response) and 'private' not in str(response)
