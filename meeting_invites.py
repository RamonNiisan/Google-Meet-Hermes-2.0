"""Consent-scoped Meet invite intake and local scheduling. No account access until scan is called."""
from __future__ import annotations

import argparse
import contextlib
import fcntl
import json
import os
import re
import uuid
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import Any
from email.utils import parseaddr
from .meeting_config import settings, checked, atomic_json_write

from hermes_constants import get_hermes_home

_MARKER = "EDI-MEET-CONSENT:"
_ROOM = re.compile(r"^[a-z]{3}-[a-z]{4}-[a-z]{3}$")


def _data_dir() -> Path:
    path = Path(get_hermes_home()) / "workspace" / "meetings" / "invites"
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.resolve()!=path or not path.is_dir() or path.stat().st_uid!=os.getuid():
        raise ValueError("unsafe invite directory")
    os.chmod(path, 0o700)
    return path


@contextlib.contextmanager
def _locked_db():
    root = _data_dir()
    lock = root / ".lock"
    if lock.is_symlink():
        raise ValueError("unsafe invite lock")
    fd = os.open(lock, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "r+") as stream:
        fcntl.flock(stream, fcntl.LOCK_EX)
        path = root / "invites.json"
        if path.is_symlink():
            raise ValueError("unsafe invite database")
        try:
            records = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
        except (OSError, ValueError) as exc:
            raise ValueError("invite database unreadable") from exc
        if not isinstance(records, list) or any(not isinstance(r, dict) for r in records):
            raise ValueError("invalid invite database")
        yield records
        temp = root / (".invites-" + uuid.uuid4().hex + ".tmp")
        out = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
        with os.fdopen(out, "w", encoding="utf-8") as target:
            json.dump(records, target, ensure_ascii=False)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temp, path)
        os.chmod(path, 0o600)


def _has_consent(text: str, room: str) -> bool:
    return isinstance(text, str) and _ROOM.fullmatch(room or "") is not None and _MARKER + room in text.split()


def _validate_invite(invite):
    if type(invite.get('people')) is not int or not 2 <= invite['people'] <= 8:
        return 'people must include assistant (2-8)'
    if invite.get('consent') is not True:
        return 'explicit consent required'
    if any(type(invite.get(k,False)) is not bool for k in ('duplex','voice','pair_authorized')):
        return 'invalid mode'
    if invite.get('duplex') and (invite['people']!=2 or not invite.get('pair_authorized') or not invite.get('voice',True)):
        return 'duplex requires an explicitly authorized pair'
    room=invite.get('room')
    if not isinstance(room,str) or not _ROOM.fullmatch(room) or invite.get('url')!='https://meet.google.com/'+room:
        return 'invalid room URL'
    try:
        _parse_time(invite['when'])
    except (TypeError,ValueError,KeyError,AttributeError,OverflowError):
        return 'timestamp with timezone required'
    return None


def _parse_time(value: str) -> str:
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("time must include a timezone")
    return dt.astimezone(timezone.utc).isoformat()


def _new_invite(when: str, url: str, room: str, people: int, consent: bool, voice: bool, duplex: bool,
                source: str = "manual", sender: str | None = None, pair_authorized: bool = False) -> dict[str, Any]:
    item = {"id": uuid.uuid4().hex, "when": _parse_time(when), "url": url, "room": room,
            "people": people, "consent": consent, "voice": voice, "duplex": duplex,
            "pair_authorized": pair_authorized, "source": source, "sender": sender, "status": "scheduled", "created_at": datetime.now(timezone.utc).isoformat(),
            "expires_at": (datetime.fromisoformat(_parse_time(when)) + timedelta(minutes=5)).isoformat()}
    error = _validate_invite(item)
    if error is not None:
        raise ValueError(error)
    return item


def _add(item: dict[str, Any], dry_run: bool) -> dict[str, Any]:
    if dry_run:
        return {"ok": True, "dry_run": True, "invite": item}
    with _locked_db() as records:
        key = (item["when"], item["url"])
        existing = next((x for x in records if (x.get("when"), x.get("url")) == key), None)
        if existing:
            return {"ok": True, "duplicate": True, "id": existing["id"], "status": existing["status"]}
        records.append(item)
    return {"ok": True, "id": item["id"], "status": item["status"]}


def _private():
    from .meeting_config import path
    root=path().parent
    root.mkdir(mode=0o700,parents=True,exist_ok=True)
    if root.resolve()!=root or root.stat().st_uid!=os.getuid() or root.stat().st_mode & 0o077:
        raise ValueError('insecure account directory')
    return root


def _trusted():
    p=_private()/'trusted.json'
    if not p.exists() or p.is_symlink():
        return set()
    data=json.loads(p.read_text())
    return set(data['senders']) if data['account']==settings()['email'] else set()


def _google_services(connect=False):
    expected=settings()['email']
    if not expected:
        raise ValueError('configure dedicated account first')
    root=_private()
    token=root/'google-oauth-token.json'
    client=root/'google-oauth-client.json'
    if any(p.is_symlink() or (p.exists() and (p.stat().st_uid!=os.getuid() or p.stat().st_mode & 0o077)) for p in (token,client)):
        raise ValueError('OAuth files require private permissions (0600)')
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    scopes=['https://www.googleapis.com/auth/gmail.readonly','https://www.googleapis.com/auth/calendar.events.readonly']
    if connect:
        if not client.is_file():
            raise ValueError('install desktop OAuth client in meet2 first')
        flow=InstalledAppFlow.from_client_secrets_file(str(client),scopes)
        creds=flow.run_local_server(host='127.0.0.1',port=0,open_browser=True,timeout_seconds=180,
                                    authorization_prompt_message='Complete Google authorization in the browser.')
    else:
        if not token.is_file():
            raise ValueError('run invites connect first')
        creds=Credentials.from_authorized_user_file(str(token),scopes)
        if not creds.valid:
            creds.refresh(Request())
    gmail=build('gmail','v1',credentials=creds,cache_discovery=False)
    calendar=build('calendar','v3',credentials=creds,cache_discovery=False)
    actual=gmail.users().getProfile(userId='me').execute()['emailAddress'].casefold()
    if actual!=expected:
        raise ValueError('wrong dedicated account')
    if connect:
        atomic_json_write(token,json.loads(creds.to_json()))
        token.chmod(0o600)
    return gmail,calendar


def calendar_item(event,trusted,bot):
    try:
        sender=event['organizer']['email'].casefold()
        if (sender not in trusted or event['creator']['email'].casefold()!=sender or event['status']!='confirmed'
                or not any(a.get('self') and a.get('email','').casefold()==bot and a.get('responseStatus')=='accepted'
                           for a in event.get('attendees',[]))):
            return None
        marker,count=event['description'].strip().split()
        room=event['hangoutLink'].split('/')[-1]
        if not _has_consent(marker,room) or count not in '2345678' or len(count)!=1:
            return None
        item=_new_invite(event['start']['dateTime'],event['hangoutLink'],room,int(count),True,False,False,'calendar',sender)
        item['event_id']=event['id']
        return item
    except (AttributeError,KeyError,ValueError,TypeError,OverflowError):
        return None


def email_item(sender,subject,trusted):
    if sender not in trusted:
        return None
    try:
        tag,url,when,count=subject.strip().split()
        if tag!='MEET2' or not re.fullmatch('[2-8]',count):
            return None
        item=_new_invite(when,url,url.split('/')[-1],int(count),True,False,False,'email',sender)
        item.update(status='pending',consent=False)
        return item
    except (ValueError,TypeError,OverflowError):
        return None


def _scan(dry=False):
    trusted=_trusted()
    if not trusted:
        raise ValueError('no trusted senders')
    gmail,calendar=_google_services()
    bot=settings()['email']
    now=datetime.now(timezone.utc)
    items=[]
    events=calendar.events().list(calendarId='primary',timeMin=now.isoformat(),timeMax=(now+timedelta(days=14)).isoformat(),
        maxResults=250,singleEvents=True,orderBy='startTime').execute().get('items',[])
    for event in events:
        item=calendar_item(event,trusted,bot)
        if item:
            items.append(item)
    inbox=gmail.users().messages()
    for ref in inbox.list(userId='me',q='in:inbox newer_than:14d subject:MEET2',maxResults=25).execute().get('messages',[]):
        data=inbox.get(userId='me',id=ref['id'],format='metadata',metadataHeaders=['From','Subject']).execute()
        headers={h['name'].lower():h['value'] for h in data['payload']['headers']}
        sender=parseaddr(headers.get('from',''))[1].casefold()
        item=email_item(sender,headers.get('subject',''),trusted)
        if item:
            items.append(item)
    if not dry:
        for item in items:
            _add(item,False)
    return items


def tick(now=None,*,current_calendar=()):
    from . import process_manager as pm
    current=now or datetime.now(timezone.utc)
    launched=expired=skipped=0
    with _locked_db() as records:
        for item in records:
            if item.get('status') not in ('scheduled','pending'):
                continue
            try:
                start=datetime.fromisoformat(item['when'])
                age=(current-start).total_seconds()
            except (KeyError,TypeError,ValueError):
                item['status']='invalid'
                continue
            if age>=300:
                item['status']='expired'; expired+=1
                continue
            if age<0 or item['status']=='pending':
                continue
            if (any(k not in item for k in ('voice','duplex')) or _validate_invite(item) or item.get('source') not in ('email','manual','calendar')
                    or item.get('source')!='manual' and (item.get('voice') or item.get('duplex'))):
                item['status']='invalid'; skipped+=1
                continue
            if item['source']=='calendar' and not any(all(x.get(k)==item.get(k) for k in
                ('event_id','sender','when','url','people','source')) for x in current_calendar):
                skipped+=1
                continue
            if pm.status().get('alive'):
                skipped+=1
                continue
            try:
                result=pm.start(url=item['url'],mode='room',people=item['people'],consent=item['consent'],duration='30m',
                    guest_name=settings()['assistant'],voice=item['voice'],duplex=item['duplex'],owner_pair=False)
                ok=bool(result.get('ok'))
            except Exception:
                ok=False
            item['status']='started' if ok else 'failed'
            launched+=int(ok);skipped+=int(not ok)
            break
    return dict(ok=True,launched=launched,expired=expired,skipped=skipped)


def register(subparsers: Any) -> None:
    parser = subparsers.add_parser("invites", help="Manage consent-scoped Meet invites")
    subs = parser.add_subparsers(dest="invites_command", required=True)
    add = subs.add_parser("add", help="Schedule a local Meet room")
    add.add_argument("--when", required=True)
    add.add_argument("--url", required=True)
    add.add_argument("--room", required=True)
    add.add_argument("--people", type=int, required=True)
    add.add_argument("--consent", action="store_true")
    add.add_argument("--voice", action="store_true")
    add.add_argument("--duplex", action="store_true")
    add.add_argument("--pair-authorized", action="store_true", help="explicitly confirm the authorized two-person duplex pair")
    add.add_argument("--dry-run", action="store_true")
    subs.add_parser("list")
    cancel = subs.add_parser("cancel")
    cancel.add_argument("invite_id")
    cancel.add_argument("--dry-run", action="store_true")
    subs.add_parser('scan').add_argument('--dry-run',action='store_true')
    subs.add_parser('connect')
    subs.add_parser('sync')
    for name in ('trust','untrust'):
        subs.add_parser(name).add_argument('address')
    approve=subs.add_parser('approve')
    approve.add_argument('invite_id')
    approve.add_argument('--consent',action='store_true')
    subs.add_parser("tick")


def command(args):
    try:
        return _command(args)
    except Exception as exc:
        # Do not log Google response bodies, addresses, or OAuth details.
        return dict(ok=False,error='invite_operation_failed',category=type(exc).__name__)


def _command(args):
    action = getattr(args, "invites_command", None)
    if action == "add":
        item = _new_invite(args.when, args.url, args.room, args.people, args.consent, args.voice or args.duplex, args.duplex,
                           pair_authorized=getattr(args, "pair_authorized", False))
        return _add(item, args.dry_run)
    if action == "list":
        with _locked_db() as records:
            return {"ok": True, "invites": [dict(r) for r in records]}
    if action == "cancel":
        if args.dry_run:
            return {"ok": True, "dry_run": True, "id": args.invite_id}
        with _locked_db() as records:
            item = next((x for x in records if x.get("id") == args.invite_id), None)
            if not item or item.get("status") not in ("scheduled","pending"):
                return {"ok": False, "error": "invite not cancellable"}
            item["status"] = "cancelled"
            return {"ok": True, "id": args.invite_id, "status": "cancelled"}
    if action=='connect':
        if not (_private()/'google-oauth-client.json').is_file():
            return dict(ok=False,error='missing_desktop_client_in_meet2')
        _google_services(True)
        return dict(ok=True,verified=True)
    if action in ('trust','untrust'):
        bot=settings()['email']
        address=checked(args.address,'Owner','Bot')['email']
        if not bot or bot==address:
            return dict(ok=False,error='configure_distinct_sender')
        with _locked_db():
            trusted=_trusted()
            (trusted.add if action=='trust' else trusted.discard)(address)
            atomic_json_write(_private()/'trusted.json',dict(account=bot,senders=sorted(trusted)))
        return dict(ok=True,senders=len(trusted))
    if action=='approve':
        with _locked_db() as records:
            for item in records:
                if (item.get('id')==args.invite_id and item.get('source')=='email'
                        and item.get('status')=='pending' and args.consent is True):
                    item.update(status='scheduled',consent=True)
                    return dict(ok=True,status='scheduled')
        return dict(ok=False,error='pending_invite_and_consent_required')
    if action=='scan':
        rows=_scan(args.dry_run)
        return dict(ok=True,matched=len(rows),dry_run=args.dry_run)
    if action=='sync':
        rows=[]; failure=False
        if _trusted() and (_private()/'google-oauth-token.json').is_file():
            try:
                rows=_scan()
            except Exception:
                failure=True
        result=tick(current_calendar=rows)
        if failure:
            result.update(ok=False,error='google_refresh_failed')
        return result
    if action == "tick":
        return tick()
    return {"ok": False, "error": "unknown invites command"}
