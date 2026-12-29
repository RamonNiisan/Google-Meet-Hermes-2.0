import threading
import json
import time
from concurrent.futures import Future
from types import SimpleNamespace
import pytest
from google_meet_plugin import meeting_room as room, meeting_config, meeting_jobs


def test_portal_lifetime(monkeypatch,tmp_path):
    from google_meet_plugin import meeting_portal as p
    assert not p.environment()
    with p.Portal() as gate:
        with p.bind('job'):
            env=p.environment()
            assert env
            monkeypatch.setenv('HERMES_HOME',str(tmp_path))
            p.attach('room-123',env)
            assert not json.loads(p.tool({'action':'read'},session_id='wrong'))['ok']
            result=[]
            worker=threading.Thread(target=lambda:result.append(json.loads(p.tool({'action':'read'},session_id='room-123'))))
            worker.start()
            request=gate.pending.get(timeout=3)
            assert request.job=='job' and request.args=={'action':'read'}
            request.resolve(dict(ok=True,text='verified'))
            worker.join(2)
            assert result==[dict(ok=True,text='verified')]
        assert not json.loads(p.tool({'action':'read'},session_id='room-123'))['ok']
        p.detach('room-123',env)
    assert not p.environment() and not json.loads(p.tool({'action':'read'}))['ok']


def test_active_tab(monkeypatch):
    from google_meet_plugin import meeting_portal as p
    w=room.Wake(True,shared=True,local_search=True);w.room_mode='full'
    w.room_ids.add('job');w.display_kind='web'
    future=Future(); actions=[]
    stage=SimpleNamespace(tab_action=lambda arg: actions.append(arg) or future)
    req=p.Request('job',dict(action='click',selector='a.test'))
    with p.Portal() as gate:
        gate.pending.put(req)
        room.portal_step(w,gate,stage)
        assert not req.result.done() and actions==[req.args]
        future.set_result(dict(ok=True,title='After'))
        room.portal_step(w,gate,stage)
        assert req.result.result(timeout=1)['title']=='After'
        req=p.Request('job',dict(action='search',text='two words'))
        gate.pending.put(req)
        room.portal_step(w,gate,stage)
        assert actions[-1]==dict(action='open',url='https://www.google.com/search?q=two+words')
        room.portal_step(w,gate,stage)
        assert req.result.result(timeout=1)['ok']
        w.stopping=True
        req=p.Request('job',dict(action='open',url='https://example.org/'))
        gate.pending.put(req)
        room.portal_step(w,gate,stage)
        assert not req.result.result(timeout=1)['ok']


def test_room_long_and_controls(tmp_path):
    meeting_config.save('demo@example.org','Alex','Lia')
    w=room.Wake(True,shared=True,local_search=True);w.room_mode='full'
    w.room_work=w.session_mode=w.live_dialogue=True
    q=meeting_jobs.Jobs(tmp_path);release=set()
    meeting_jobs.configure_executor(lambda *a:dict(kind='hermes',origin='session',answer='ok'))
    def send(text,i):w.receive([dict(id=str(i),text=text)],q,10+i,tmp_path,release)
    try:
        for i,text in enumerate(['No Cortex, procure o artigo','Explique o termo “autorizo”','Abra o Word e escreva uma carta','Abra o arquivo e resuma o texto','Não apresente o site, só analise','Apresente no navegador https://example.org/?q=uma#x e analise']):
            send(text,i)
            row=meeting_jobs.list_jobs(tmp_path)[-1]
            assert row['text']==text
            assert (row['id'] in w.targets)==(i==5)
        send('Não saia da sala',11);assert not w.leave
        send('Desligue seu microfone',12);assert w.audio_request=='mute'
        send('Saia da sala',13);assert w.leave
    finally:q.close();meeting_jobs.configure_executor(None)


def test_long_chat_keeps_text():
    reply='explicação completa '*200+'fim https://example.org/abc?q=1'
    chunks=room.chat_chunks(reply)
    assert all(len(c)<=900 for c in chunks) and ' '.join(chunks)==reply
    assert room.spoken_summary(reply)==reply


def test_clock_unlimited():
    clock=room.RoomClock(0,1)
    assert clock.end>10**12 and clock.remaining(90) is None and not clock.warning(20)
    clock=room.RoomClock(200,1);clock.extend(300);assert clock.end==18201


def test_turn_display_and_answer_survive_caption_loss(tmp_path,monkeypatch):
    from google_meet_plugin import meet_bot, meeting_portal as portal, meeting_runner
    import os
    meeting_config.save('demo@example.org','Alex Silva','Lia')
    state=meet_bot._BotState(tmp_path,'test','test')
    messages=[]; calls=[]; seen=[]; stop={'stop':False}
    class Executor:
        model='offline'
        def __init__(self,*,room_mode):assert room_mode=='full'
        def __call__(self,kind,text):
            calls.append(text)
            env=portal.environment()
            assert env
            portal.attach('session-test',env)
            try:
                result=json.loads(portal.tool({'action':'open','url':'https://example.org/?q=wiki#test'},session_id='session-test'))
                assert result['ok'] and result['kind']=='web'
            finally:portal.detach('session-test',env)
            return dict(kind='hermes',origin='session',answer='Análise: '+'detalhe '*280+'conclusão final')
        def close(self):pass
    class Page:
        def evaluate(self,*args):return []
        def wait_for_timeout(self,t):
            time.sleep(.01)
            if any('conclusão final' in msg for msg in messages):stop['stop']=True
    incoming=iter([[],[('Alex','Lia, pesquise e apresente no navegador a página e faça a análise',None)]])
    stage=SimpleNamespace(chat=lambda x:messages.append(x) or True,stop=lambda:None,
         incoming=lambda:next(incoming,[]),stats=lambda:{},start_display=seen.append,
         poll_display=lambda:dict(kind='web',ok=True))
    monkeypatch.setenv('HERMES_MEET_ROOM_DUPLEX','1');monkeypatch.setenv('HERMES_MEET_ROOM_MODE','full')
    monkeypatch.setenv('HERMES_MEET_ROOM_TOOLS','')
    monkeypatch.setattr(meeting_runner,'Runner',Executor)
    monkeypatch.setattr(room,'Stage',lambda *a:stage)
    monkeypatch.setattr(room,'audience',lambda *a:{'count':2})
    monkeypatch.setattr(room,'admit',lambda *a:room.OpenAudience())
    monkeypatch.setattr(room,'captions',lambda *a:None)
    monkeypatch.setattr(room,'capture_ready',lambda *a:False)
    monkeypatch.setattr(room,'activate_voice',lambda *a:None)
    monkeypatch.setattr(room,'make_voice',lambda *a:SimpleNamespace(start=lambda:True,tick=lambda:True,status=lambda:{}))
    room.run_room(Page(),SimpleNamespace(url='test',duration_s=3),state,stop,None,True,local_search=True)
    assert len(calls)==1 and len(seen)==1 and '?q=wiki#test' in seen[0]['url']
    assert 'conclusão final' in messages[-1] and sum(x.count('detalhe') for x in messages)==280
    assert all(len(x)<=900 for x in messages)
