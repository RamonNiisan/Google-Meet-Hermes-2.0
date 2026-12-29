from datetime import datetime, timezone, timedelta
import pytest
from google_meet_plugin import meeting_invites as i, process_manager as pm

ROOM='abc-defg-hij'
URL='https://meet.google.com/'+ROOM
OWNER='owner@example.org'
BOT='bot@example.org'
NOW=datetime.now(timezone.utc).replace(microsecond=0)
EVENT=dict(id='event',organizer=dict(email=OWNER),creator=dict(email=OWNER),status='confirmed',
           start=dict(dateTime=NOW.isoformat()),hangoutLink=URL,description='EDI-MEET-CONSENT:'+ROOM+' 2',
           attendees=[dict(email=BOT,self=True,responseStatus='accepted')])

@pytest.fixture
def calls(tmp_path,monkeypatch):
    monkeypatch.setattr(i,'_data_dir',lambda:tmp_path)
    monkeypatch.setattr(pm,'status',lambda:dict(ok=True,alive=False))
    seen=[]
    monkeypatch.setattr(pm,'start',lambda **kwargs:seen.append(kwargs) or dict(ok=True))
    return seen


def test_preapproved_calendar_needs_live_match(calls):
    x=i.calendar_item(EVENT,{OWNER},BOT)
    assert x and not x['voice']
    for bad in [dict(status='cancelled'),dict(attendees=[]),dict(description=''),dict(hangoutLink=URL+'?x')]:
        assert not i.calendar_item({**EVENT,**bad},{OWNER},BOT)
    assert not i.calendar_item(EVENT,set(),BOT)
    i._add(x,False)
    assert not i.tick(NOW)['launched']
    assert i.tick(NOW,current_calendar=[x])['launched']==1
    assert not i.tick(NOW,current_calendar=[x])['launched']
    assert len(calls)==1 and not calls[0]['duplex']


def test_email_is_pending_until_explicit_approval(calls):
    from argparse import Namespace
    x=i.email_item(OWNER,f'MEET2 {URL} {NOW.isoformat()} 2',{OWNER})
    assert x['status']=='pending'
    i._add(x,False)
    assert not i.tick(NOW)['launched']
    a=Namespace(invites_command='approve',invite_id=x['id'],consent=False)
    assert not i.command(a)['ok']
    a.consent=True
    assert i.command(a)['ok']
    assert i.tick(NOW)['launched']==1
    assert not calls[0]['voice']


def test_busy_invalid_expired_and_duplicate(calls,monkeypatch):
    valid=i._new_invite(NOW.isoformat(),URL,ROOM,2,True,False,False)
    i._add(valid,False)
    assert i._add(dict(valid,source='calendar'),False)['duplicate']
    monkeypatch.setattr(pm,'status',lambda:dict(alive=True))
    assert not i.tick(NOW)['launched']
    assert i.tick(NOW+timedelta(minutes=6))['expired']==1
    assert not calls
