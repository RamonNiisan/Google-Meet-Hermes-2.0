from types import SimpleNamespace
import time
from google_meet_plugin import meeting_room as r,meet_bot,meeting_runner


def test_room_survives_live_loss_and_observes_new_caption(tmp_path,monkeypatch):
    state=meet_bot._BotState(tmp_path,'test','test')
    stop={'stop':False}
    messages=[]
    class Offline:
        def start(self):return False
        def tick(self):return False
        def status(self):return {'state':'offline'}
    class Page:
        sent=False
        def evaluate(self,expr,*args):
            if expr=='window.__hermesMeetDrain()' and not self.sent:
                self.sent=True
                return [dict(stable=True,speaker='Alex Silva',structured=True,text='Decidimos usar azul.',ts=time.time()*1000)]
            return []
        def wait_for_timeout(self,t):stop['stop']=True
    monkeypatch.setenv('HERMES_MEET_ROOM_DUPLEX','1')
    monkeypatch.setenv('HERMES_MEET_OWNER_PAIR','1')
    monkeypatch.setattr(meeting_runner,'Runner',lambda:SimpleNamespace(model='Luna',close=lambda:None))
    monkeypatch.setattr(r,'make_voice',lambda *a:Offline(),raising=False)
    monkeypatch.setattr(r,'Stage',lambda *a:SimpleNamespace(chat=messages.append,stop=lambda:None,stats=lambda:{}))
    monkeypatch.setattr(r,'audience',lambda *a:{'count':2})
    monkeypatch.setattr(r,'admit',lambda *a:{'peer','bot'})
    monkeypatch.setattr(r,'captions',lambda *a:None)
    monkeypatch.setattr(r,'capture_ready',lambda *a:True)
    monkeypatch.setattr(r.live,'connect',lambda *a,**kw:(_ for _ in ()).throw(r.live.LiveLimit('webrtc')))
    from google_meet_plugin import meeting_config
    meeting_config.set_live_pool(True)
    r.run_room(Page(),SimpleNamespace(url='test',duration_s=30),state,stop,2,True)
    assert state._live_route.rotations==0 and 'outra conta' in messages[0]
    assert state.leave_reason=='requested' and not state.realtime_ready
    assert 'azul' in (tmp_path/'minutes.md').read_text()
    assert len(messages)==2 and state.edi['continuity']=={'state':'offline'}
