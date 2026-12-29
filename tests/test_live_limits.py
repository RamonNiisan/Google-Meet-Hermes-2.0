from types import SimpleNamespace
from urllib.error import HTTPError
import json
import pytest
from agent import credential_pool
from hermes_cli import auth
from speech.voice import live as core
from google_meet_plugin import edi_live as live, meet_bot

BASE = 'https://chatgpt.com/backend-api/codex'


def setup_pool(monkeypatch):
    keys = {'one': ('a', 'person'), 'mirror': ('a', 'person'), 'second': ('b', 'person2')}
    monkeypatch.setattr(credential_pool, '_codex_principal_identity', keys.get)
    rows = [dict(access_token=k, auth_type='oauth', last_status='ok') for k in keys]
    rows[0].update(last_status='exhausted', last_error_code=429, last_error_reset_at=1900000000000)
    rows.extend([dict(rows[2], base_url='https://other.invalid'),dict(access_token='unknown',auth_type='oauth')])
    monkeypatch.setattr(auth, 'read_credential_pool', lambda provider: rows)
    monkeypatch.setattr(core, '_chatgpt_sign_in', lambda read_only: SimpleNamespace(base_url=BASE,bearer='one'))
    monkeypatch.setattr(live.time, 'time', lambda: 1899999990)


def test_limit_scans_pool_once_without_sending_offer_to_other_identity(tmp_path, monkeypatch):
    setup_pool(monkeypatch)
    state = meet_bot._BotState(tmp_path, 'm', 'url')
    calls = []
    def limited(cred,*args):
        calls.append(cred.bearer)
        raise HTTPError(BASE,429,'sensitive',{'Retry-After':'50'},None)
    monkeypatch.setattr(core,'_chatgpt_call',limited)
    with pytest.raises(live.Refused,match='^chatgpt_live_rate_limit_exceeded$') as caught:
        live.exchange('offer',state=state)
    assert calls == ['one']
    live.report_failure(state,caught.value,'in_call')
    data=json.loads(state.status_path.read_text())
    assert data['edi']['liveLimit']=={'source':'http','retryAt':1900000040,
        'codex':{'credentials':3,'principals':2,'selectedEntries':2,'selectedResetAt':1900000000}}
    assert not any(s in state.status_path.read_text() for s in ('sensitive','person','mirror','offer'))


@pytest.mark.parametrize('wait,expected', [('1',2),('0',1),('untrusted',1),(None,1),('9999999999999',1)])
def test_only_short_explicit_wait_allows_one_retry(monkeypatch,wait,expected):
    setup_pool(monkeypatch)
    calls=[]; slept=[]
    def limited(cred,*args):
        calls.append(cred.bearer)
        raise HTTPError(BASE,429,'sensitive',{'Retry-After':wait},None)
    monkeypatch.setattr(core,'_chatgpt_call',limited)
    monkeypatch.setattr(live.time,'sleep',slept.append)
    with pytest.raises(live.Refused,match='^chatgpt_live_rate_limit_exceeded$'):
        live.exchange('offer')
    assert calls==['one']*expected
    assert slept==([1] if expected==2 else [])


def test_short_wait_recovers_with_same_credential(monkeypatch):
    setup_pool(monkeypatch)
    calls=[]
    def send(cred,*args):
        calls.append(cred)
        if len(calls)==1:raise HTTPError(BASE,429,'',{'Retry-After':'2'},None)
        return {'protocol':'frameless_bidi','transport':{'sdp':'answer'}}
    monkeypatch.setattr(core,'_chatgpt_call',send)
    monkeypatch.setattr(live.time,'sleep',lambda delay:None)
    assert live.exchange('offer')=='answer'
    assert len(calls)==2 and calls[0] is calls[1]


def test_late_limit_never_uses_codex_reset_as_live_retry(tmp_path,monkeypatch):
    setup_pool(monkeypatch)
    state=meet_bot._BotState(tmp_path,'m','url')
    state.set(edi={'phase':'room','duplex':True})
    monkeypatch.setattr(core,'_chatgpt_call',lambda *a:dict(protocol='frameless_bidi',transport={'sdp':'ok'}))
    live.exchange('offer',state=state)
    monkeypatch.setattr(core,'_chatgpt_sign_in',lambda **k:pytest.fail('must not resolve again'))
    with pytest.raises(live.Refused) as caught:
        live.check_voice(SimpleNamespace(evaluate=lambda expr:dict(limited=True)),True)
    live.report_failure(state,caught.value,'in_call')
    assert state.edi['duplex'] and state.edi['liveLimit']['source']=='webrtc'
    assert state.edi['liveLimit']['retryAt'] is None
    assert state.edi['liveLimit']['codex']['selectedResetAt']==1900000000
    def broken(*args):raise OSError('sensitive')
    monkeypatch.setattr(auth,'read_credential_pool',broken)
    live.report_failure(state,caught.value,'in_call')
    assert state.edi['liveLimit']['codex'] is None
    assert state.error=='chatgpt_live_rate_limit_exceeded'
