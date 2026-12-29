from types import SimpleNamespace
import pytest
from google_meet_plugin import meeting_continuity as c, meeting_runner as r, meeting_invites as mi


def test_relay_and_late_limit(monkeypatch):
    clock=[100.0]; calls=[]; events=[]
    class Page:
        active=False
        limited=False
        def wait_for_function(self,*a,**k): pass
        def evaluate(self,expr,*args):
            events.append(expr)
            if 'offer()' in expr: self.limited=False;return 'offer'
            if 'enable(false)' in expr: self.active=False
            if 'ready()' in expr: return dict(ready=True,active=self.active,limited=self.limited,delay=4)
    p=Page()
    monkeypatch.setattr(c.time,'time',lambda:clock[0]);monkeypatch.setattr(c.time,'monotonic',lambda:clock[0])
    monkeypatch.setattr(c.live,'exchange',lambda *a,**k:calls.append(1) or 'answer')
    link=c.VoiceLink(p,SimpleNamespace(),True)
    assert link.start() and '__edi.relay()' in events
    p.active=p.limited=True
    assert not link.tick() and not p.active
    clock[0]+=3
    assert not link.tick() and len(calls)==1
    clock[0]+=1
    assert link.tick() and len(calls)==2 and events.count('__edi.relay()')==2
    assert not p.active


def test_model_bound_on_approval(monkeypatch):
    runner=r.Runner()
    monkeypatch.setattr(runner,'process',lambda argv,text,timeout:text)
    task=runner.snapshot();runner.switch('Astra')
    assert task('ask','oi')['model']=='gpt-6-luna-900k'
    assert runner('ask','oi')['model']=='gpt-6.3-astra'


@pytest.mark.parametrize('change',[{'consent':False},{'people':9},{'url':'https://meet.google.com/abc-defg-hij?x'}, {'when':'2027-01-01'}, {'voice':'False'}])
def test_reject_bad(change):
    item=dict(room='abc-defg-hij',url='https://meet.google.com/abc-defg-hij',people=2,consent=True,when='2027-01-01T00:00:00Z',voice=False,duplex=False)
    assert mi._validate_invite({**item,**change})
