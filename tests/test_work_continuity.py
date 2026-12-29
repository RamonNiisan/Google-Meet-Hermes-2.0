import time
from types import SimpleNamespace
import pytest
from google_meet_plugin import meeting_room as room, meeting_jobs as jobs, meeting_runner as worker, edi_live


def test_owner_repeats_query_after_switch_during_outage(tmp_path,monkeypatch):
    import json
    runner=worker.Runner()
    seen=[]
    def result(argv,text,timeout):
        seen.append(json.loads(text)['model'])
        return json.dumps(dict(kind='ask',answer='ok'))
    monkeypatch.setattr(runner,'process',result)
    jobs.configure_executor(runner)
    q=jobs.Jobs(tmp_path); w=room.Wake(duplex=True,owner_pair=True);w.runner=runner
    released=set()
    def say(text):
        room.route([('Alex Silva',text,'owner',True)],q,tmp_path,{},released,w)
    try:
        say('Responda pelo chat.')
        assert w.chat_fallback
        for n in (1,2):
            if n==2:say('Mude o modelo para o GPT-6 Astra.')
            say('EDI, como funciona a energia solar?')
            for _ in range(100):
                if len([j for j in jobs.list_jobs(tmp_path) if j['status']=='completed'])==n:break
                time.sleep(.01)
            assert len(released)==n
        assert seen==['gpt-6-luna-900k','gpt-6.3-astra']
    finally:
        q.close();runner.close();jobs.configure_executor(None)


def test_no_cross_account_live_reconnect(monkeypatch):
    from speech.voice import live
    cred=SimpleNamespace(base_url=edi_live.CODEX_BASE,bearer='first')
    monkeypatch.setattr(live,'_chatgpt_sign_in',lambda **kw:cred)
    monkeypatch.setattr(edi_live,'_principal',lambda b:b)
    monkeypatch.setattr(live,'_chatgpt_call',lambda *a:dict(protocol='frameless_bidi',transport={'sdp':'ok'}))
    state=SimpleNamespace()
    edi_live.exchange('offer',state=state)
    cred.bearer='different'
    with pytest.raises(edi_live.Refused,match='identity_changed'):
        edi_live.exchange('offer',state=state)
