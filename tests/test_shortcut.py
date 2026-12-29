import argparse
from google_meet_plugin import meeting_config as cfg


def test_shortcut_consent(monkeypatch):
    parser=argparse.ArgumentParser()
    cfg.register(parser.add_subparsers(dest='meet_command'))
    args=parser.parse_args(['shortcut','--dry-run'])
    accepted=('1','2')
    for consent in ('nao','não','',' ','sim não','simples','talvez','sim','s','SIM','3','1 2',*accepted):
        answers=iter(['https://meet.google.com/abc-defg-hij','30',consent])
        monkeypatch.setattr('builtins.input',lambda _:next(answers))
        res=cfg.command(args)
        assert res['ok']==(consent in accepted)
        if res['ok']: assert res['roomMode']=={'1':'full','2':'web'}[consent] and res['dryRun'] and res['people'] is None and not res['ownerPair'] and res['duplex']


def test_normal_shortcut_uses_detached_room(monkeypatch):
    from google_meet_plugin import process_manager as pm
    answers=iter(['https://meet.google.com/abc-defg-hij','','1'])
    monkeypatch.setattr('builtins.input',lambda _:next(answers))
    monkeypatch.setattr(pm,'start',lambda **kw:kw)
    request=cfg.shortcut()
    assert request.get('mode')=='room' and request['session_id'] is None
    assert request['voice'] and request['duplex'] and not request['owner_pair'] and request['people'] is None
    assert request['duration']=='0m' and 'owner_proofs' not in request and request['local_search']


def test_private_console_is_optional_and_pinned(monkeypatch,capsys):
    from google_meet_plugin import meeting_room as room
    seen=[]
    monkeypatch.setattr(room,'control',lambda *a:seen.append(a) or {'ok':False})
    answers=iter(['pesquise energia solar',''])
    monkeypatch.setattr('builtins.input',lambda _:next(answers))
    cfg.private_console('run')
    assert seen==[('direct','pesquise energia solar','run')]
    message=capsys.readouterr().out
    assert 'teste de voz' not in message and 'digite voz' not in message.lower()
