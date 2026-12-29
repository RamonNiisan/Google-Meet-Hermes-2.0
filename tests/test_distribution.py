from pathlib import Path
import tomllib


def test_release_contract():
    root=Path(__file__).resolve().parents[1]
    manifest=dict(line.split(': ',1) for line in (root/'plugin.yaml').read_text().splitlines() if line and line[0].isalpha() and ': ' in line)
    project=tomllib.loads((root/'pyproject.toml').read_text())['project']
    assert manifest['name']=='google-meet-2' and manifest['label']=='Google-Meet-Hermes 2.0'
    assert manifest['version']==project['version']=='2.0.1'
    assert 'Nous Research' in (root/'LICENSE').read_text()
    assert 'hermes meet account login' in (root/'README.md').read_text()
    guide=(root/'README.md').read_text()
    for phrase in ('hermes meet shortcut','hermes meet account runtime','hermes meet account pool-on',
                   'hermes meet account pool-off','hermes meet invites connect','hermes meet invites trust',
                   'MEET_SSH_HOST','--dry-run','--owner-pair','hermes meet stop','hermes plugins validate'):
        assert phrase in guide


def test_runtime_identifies_python_without_google_login(monkeypatch):
    import argparse, sys
    from google_meet_plugin import meeting_config as cfg
    parser=argparse.ArgumentParser()
    cfg.register(parser.add_subparsers(dest='meet_command'))
    monkeypatch.setattr(cfg,'chrome',lambda:None)
    data=cfg.command(parser.parse_args(['account','runtime']))
    assert data == {'ok':True,'python':sys.executable,'home':str(cfg.path().parent.parent)}
