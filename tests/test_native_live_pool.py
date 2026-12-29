"""Run the native selection and cooldown algorithm on isolated synthetic rows."""
from types import SimpleNamespace
from urllib.error import HTTPError
import pytest
from agent import credential_pool as cp
from speech.voice import live as core
from google_meet_plugin import meeting_config as config, meeting_continuity as link, edi_live as live


class Page:
    limited = active = False
    def __init__(self):
        self.events = []

    def wait_for_function(self, *args, **kwargs): pass

    def evaluate(self, expr, *args):
        self.events.append(expr)
        if 'enable(false)' in expr: self.active = False
        if 'offer()' in expr:
            self.limited = False
            return 'offer'
        if 'ready()' in expr:
            return dict(ready=True, active=self.active, limited=self.limited, delay=60)


def setup_link(monkeypatch, code=None, count=2, url=live.CODEX_BASE, duplicate=False):
    from google_meet_plugin.meeting_live_pool import LiveRoute
    rows = [cp.PooledCredential('openai-codex', f'id-{i}', 'test', 'oauth', i,
            'manual:device_code', f'synthetic-{i}', base_url=url) for i in range(count)]
    monkeypatch.setattr(cp, 'get_pool_strategy', lambda *a, **kw: 'round_robin')
    pool = cp.CredentialPool('openai-codex', rows)
    monkeypatch.setattr(pool,'_strategy',cp.STRATEGY_ROUND_ROBIN)
    monkeypatch.setattr(pool, '_persist', lambda *a, **kw: None)
    monkeypatch.setattr(pool, '_entry_needs_refresh', lambda *a: False)
    monkeypatch.setattr(cp, 'load_pool', lambda name: pool if name=='openai-codex' else None)
    monkeypatch.setattr(live, '_principal', lambda s: ('demo', 'same' if duplicate else s))
    monkeypatch.setattr(core, '_chatgpt_sign_in', lambda **kw: None if kw.get('read_only') else pytest.fail('singleton fallback'))
    calls = []
    def send(cred, offer, *args):
        calls.append(cred.bearer)
        if code and len(calls)==1:
            raise HTTPError(url, code, 'test', {'Retry-After':'60'}, None)
        return {'protocol':'frameless_bidi', 'transport':{'sdp':'answer'}}
    monkeypatch.setattr(core, '_chatgpt_call', send)
    state = SimpleNamespace(_live_route=LiveRoute())
    page = Page()
    return link.VoiceLink(page, state, True), page, calls, pool


@pytest.mark.parametrize('late',[True, False])
def test_native_rotation(monkeypatch, late):
    voice, page, calls, pool = setup_link(monkeypatch, None if late else 429)
    assert voice.start() is late
    if late:
        page.limited = page.active = True
        assert not voice.tick()
    assert not page.active and not voice.tick()
    assert voice.status()['poolRotations']==1
    assert 'synthetic' not in repr(voice.status())
    first = calls[0].replace('synthetic-', 'id-')
    assert pool.reclaim(first, model=core.CHATGPT_LIVE_MODEL) is None
    assert pool.reclaim(first, model='gpt-6-luna-900k') is not None
    voice._retry_at = 0
    assert voice.tick() and len(set(calls))==2 and not page.active
    assert page.events.count('__edi.relay()') == (2 if late else 1)


@pytest.mark.parametrize('count,code,url,dup,expected',[
    (0,None,live.CODEX_BASE,False,0), (2,None,'https://example.org',False,0),
    (1,429,live.CODEX_BASE,False,1), (2,403,live.CODEX_BASE,False,1),
    (2,429,live.CODEX_BASE,True,1)])
def test_no_blind_rotation(monkeypatch,count,code,url,dup,expected):
    voice, page, calls, _ = setup_link(monkeypatch,code,count,url,dup)
    assert not voice.start() and not voice.tick() and not page.active
    assert len(calls)==expected and voice.status()['poolRotations']==0
    if code==403: assert not voice.status()['retry_waiting']


def test_network_reconnect_stays_pinned(monkeypatch):
    voice, page, calls, _ = setup_link(monkeypatch,503)
    assert not voice.start()
    voice._retry_at = 0
    assert voice.tick() and len(calls)==2 and calls[0]==calls[1]


def test_profile_opt_in(monkeypatch):
    monkeypatch.setattr(config,'chrome',lambda:True)
    def cmd(operation):
        return config.command(SimpleNamespace(meet_command='account',operation=operation))['livePool']
    assert not cmd('status') and cmd('pool-on') and cmd('status')
    config.save('other@example.org','Alex Silva','EDI')
    assert not cmd('status') and cmd('pool-on') and not cmd('pool-off')


def test_404_retry_and_safe_status(monkeypatch):
    voice,page,calls,pool=setup_link(monkeypatch,404)
    assert not voice.start() and voice.status()['retry_waiting']
    assert voice.status()['detail']=='codex_exchange_404'
    assert not page.active and 'synthetic' not in repr(voice.status())
    voice._retry_at=0
    assert voice.tick() and len(calls)==2 and calls[0]==calls[1]
    assert voice.status()['lastFailure']=='codex_exchange_404'


def test_prefer_native_voice_login_if_eligible(monkeypatch):
    voice,page,calls,pool=setup_link(monkeypatch)
    monkeypatch.setattr(core,'_chatgpt_sign_in',lambda **kw:SimpleNamespace(bearer='synthetic-1',base_url=live.CODEX_BASE))
    assert voice.start() and calls==['synthetic-1']


def test_repeated_not_found_reselects_only_via_pool(monkeypatch):
    voice,page,calls,pool=setup_link(monkeypatch)
    original=core._chatgpt_call
    def unavailable(cred,*args):
        if len(calls)<2:
            calls.append(cred.bearer)
            raise HTTPError(live.CODEX_BASE,404,'not found',{},None)
        return original(cred,*args)
    monkeypatch.setattr(core,'_chatgpt_call',unavailable)
    assert not voice.start()
    voice._retry_at=0
    assert not voice.tick()
    voice._retry_at=0
    assert voice.tick() and calls[0]==calls[1]!=calls[2]
    assert voice.status()['poolRotations']==1 and not page.active
