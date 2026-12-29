"""Private operator controls for the local, consented meeting assistant."""
from __future__ import annotations

import base64
import io
import json
import os
from pathlib import Path
import re
import time
import uuid

from utils import atomic_json_write
from . import process_manager as pm, meet_bot as bot, edi_live as live
from .meeting_stage import Stage
from . import meeting_targets as targets
from . import meeting_portal, meeting_conversation as dialog
from .meeting_config import settings
from .meeting_authority import Authority, direct_rule, approval_text, search_phrase, delegation, text_work, _DRAFT

OBSERVER = Path(__file__).with_name('meeting_captions.js')
HANDOFF = ('claim','finish','fail')
ACTIONS = ('chat','show','png','document','hide','say','direct','request','jobs','approve','receipts','arm','scope','bind-owner','mine','run-item',*HANDOFF)
KINDS = ('web','cortex','draft')


def register(parser):
    parser.add_argument('action', choices=('join','watch', *ACTIONS))
    parser.add_argument('value', nargs='?', default='', help='URL, approved text or PNG filename; - reads stdin')
    parser.add_argument('--people', type=int, help='Optional legacy fixed roster including assistant (2-8)')
    parser.add_argument('--consent', action='store_true', help='Confirm prior agreement of everyone to caption storage and selected processing')
    modes=parser.add_mutually_exclusive_group()
    modes.add_argument('--codex-live', action='store_true', help='ChatGPT Live speaker, no room audio input')
    modes.add_argument('--duplex', action='store_true', help='All participants agree to audio sent to OpenAI and private captions; omit --people for shared rooms')
    parser.add_argument('--owner-pair',action='store_true',help='Attest independently verified private duplex with owner; enable bounded spoken requests')
    parser.add_argument('--duration', default='30m')
    parser.add_argument('--session', help='Private run folder name; required for controls')
    parser.add_argument('--job')
    parser.add_argument('--kind', choices=KINDS)
    parser.add_argument('--phrase', help='Exact one-shot trigger (arm), or permitted topic words (scope)')
    parser.add_argument('--share-web',action='store_true',help='Authorize a short web result and first link in this room')


def command(args):
    if args.action=='watch':
        return watch(args.session)
    if args.action == 'join':
        return pm.start(url=args.value, mode='room', guest_name=settings()['assistant'], duration=args.duration,
                        people=args.people, consent=args.consent, voice=args.codex_live or args.duplex, duplex=args.duplex,
                        owner_pair=args.owner_pair)
    text=args.value
    if text=='-':
        import sys
        text=sys.stdin.read().strip()
    return control(args.action,text,args.session,job=args.job,kind=args.kind,phrase=args.phrase,share_web=args.share_web)


def watch(session):
    """Forward metadata only to a private terminal notification, bound to this run."""
    previous={}
    started=False
    while True:
        response=control('jobs','',session)
        if not response.get('ok'):
            return {'ok':True,'watch':'ended'} if started else response
        started=True
        for job in response['untrusted_private_jobs']:
            ident,status=job['id'],job['status']
            if (not re.fullmatch('[0-9a-f]{32}',ident) or status not in
                    ('pending','running','completed','failed','cancelled') or previous.get(ident)==status):
                continue
            previous[ident]=status
            print('MEET_EVENT',ident,status,flush=True)
        time.sleep(1)


def encode_png(filename):
    from PIL import Image
    p=Path(filename)
    if not p.is_file() or p.is_symlink() or p.stat().st_size>8_000_000:
        raise ValueError('invalid_png')
    with Image.open(p,formats=('PNG',)) as image:
        if image.width*image.height>12_000_000:
            raise ValueError('image_too_large')
        image.thumbnail((1600,1000))
        rgb=image.convert('RGB')
        rgb.info.clear()
        buf=io.BytesIO()
        rgb.save(buf,format='PNG')
        return base64.b64encode(buf.getvalue()).decode('ascii')


def control(action,text,session,*,job=None,kind=None,phrase=None,share_web=False):
    active=pm._read_active() or {}
    status=pm.status()
    out=Path(active.get('out_dir',''))
    if (active.get('mode')!='room' or not status.get('alive') or not status.get('inCall')
            or (status.get('edi') or {}).get('phase')!='room' or status.get('outDir')!=str(out)
            or not session or out.name!=session or out.resolve()!=out or out.parent!=pm._root().resolve()
            or not out.is_dir() or out.stat().st_mode & 0o077 or out.stat().st_uid!=os.getuid()):
        return {'ok':False,'error':'wrong_or_inactive_session'}
    text=text.strip()
    if action not in ACTIONS or (len(text)>2000 and not (status['edi'].get('roomMode') and action in ('direct','say','document'))) or (not text and action not in ('hide','jobs','receipts')):
        return {'ok':False,'error':'invalid_action_or_text'}
    if action=='say' and not status.get('realtimeReady'):
        return {'ok':False,'error':'voice_not_enabled'}
    if action in ('approve','arm','scope') and kind not in KINDS:
        return {'ok':False,'error':'kind_required'}
    if share_web and (kind!='web' or action not in ('arm','approve','scope')):
        return {'ok':False,'error':'public_web_only'}
    if action in ('arm','scope') and (not phrase or not 4<=len(phrase)<=180):
        return {'ok':False,'error':'phrase_required'}
    if action=='receipts':
        return {'ok':True,'receipts':[json.loads(f.read_text()) for f in sorted(out.glob('receipt-*.json'))]}
    if action=='jobs':
        from .meeting_jobs import list_jobs
        return {'ok':True,'untrusted_private_jobs':list_jobs(out)}
    if action in ('approve',*HANDOFF) and not re.fullmatch('[0-9a-f]{32}',job or ''):
        return {'ok':False,'error':'job_required'}
    if action=='document' and status['edi'].get('roomMode')!='full':
        return {'ok':False,'error':'full_only'}
    if action=='document':
        from .meeting_sources import pages
        try:text=pages(text)
        except Exception:return {'ok':False,'error':'invalid_document'}
    if action=='png':
        try:
            text=encode_png(text)
        except Exception:
            return {'ok':False,'error':'invalid_png'}
    ident=str(time.time_ns())+'-'+uuid.uuid4().hex[:8]
    atomic_json_write(out/f'control-{ident}.json',dict(id=ident,action=action,text=text,
                      job=job,kind=kind,phrase=phrase,share_web=share_web,expires=time.time()+45))
    return {'ok':True,'queued':ident}


def take(out):
    for path in sorted(out.glob('control-*.json')):
        if not path.is_file() or path.is_symlink():
            continue
        data=json.loads(path.read_text())
        path.unlink()
        return data
    return None


def self_label(speaker,assistant):
    return bool(re.match(r'^(?:you|você|'+re.escape(assistant)+r')(?:\s|$)',speaker.strip(),re.I))


def request(speaker,text):
    # A wake word is only a request, not authentication or permission.
    assistant=settings()['assistant']
    if self_label(speaker,assistant):
        return None
    name=r'(?:edi|é[e]?di|edy|edge|ed|é de(?=[\s,:!?.-]+(?:saia|sair|deixe|desconecte)\b))' if assistant.casefold()=='edi' else re.escape(assistant)
    match=re.fullmatch(r'\s*(?:(?:oi|olá|ola|ei|hey)[, ]+)?'+name+r'[\s,:!?.-]+(.+)',text,re.I|re.S)
    return match[1].strip() if match else None


def normalized(text):
    return ' '.join(text.casefold().strip(' .,!?').split())


def dialogue_question(task):
    # Ordinary conversation stays with Live or the text-only chat responder.
    # Unknown work verbs are not a reason to discard a directed request.
    if re.search(r'\b(?:mcp|c[óo]rtex|arquivos?|projetos?|ferramentas?|internet|web|google)\b',task):
        return False
    return bool(re.match(r'^(?:qual|quais|quando|onde|quanto|quantos|como|quem|o que|por que|oi|olá|obrigad[oa]|tudo bem)\b',task))


def audio_command(task):
    if re.fullmatch(r'reconectar|(?:tente )?(?:re)?conect(?:ar|e) (?:a |o )?(?:voz|live)(?: novamente| de novo)?',task):
        return 'retry'
    if re.fullmatch(r'mutar|(?:desative|mute|desligue) (?:o )?(?:seu )?microfone',task):
        return 'mute'
    if re.fullmatch(r'desmutar|(?:ative|desmute|ligue) (?:o )?(?:seu )?microfone',task):
        return 'unmute'
    leave=targets.plain(task)
    if re.fullmatch(r'(?:por favor,? )?(?:quero que (?:voce )?|(?:voce )?pode |ja pode )?'
                    r'(?:saia|sair|sai|desconecte-se|retire-se|encerre (?:a )?sua participacao)'
                    r'(?: (?:da|do|dessa|desta|desse|deste|na|no) (?:sala|chamada|reuniao|ligacao|call|meeting|(?:google )?meet))?'
                    r'(?: agora)?(?:,? por favor)?',leave):return 'leave'


def same_party(expected,seen,count,presenting,own=None):
    allowed=expected|({own} if presenting and own and own not in expected else set())
    return bool(expected and seen==allowed and count==len(allowed))


ROSTER=r"""()=>{
 const ids=new Set();let own=null;
 const onAir=window.__meetingStage?.onAir?.() ?? !!document.querySelector('button[aria-label="You are presenting"]');
 for(const e of document.querySelectorAll('[data-participant-id],[data-requested-participant-id]')){
   if(!e.getClientRects().length || e.closest('[data-message-id],[role=log]'))continue;
   const id=e.dataset.participantId||e.dataset.requestedParticipantId;
   if(!id)continue;ids.add(id);
   if(onAir && e.innerText?.includes('Everyone can see your annotations')) own=id;
 }
 return {ids:[...ids],own,onAir};
}"""


class OpenAudience:
    """Tiles can change without changing permission to converse. Never infer identity."""
    def __init__(self):
        self.ids=set()
        self.wake=None

    def __contains__(self,endpoint):
        return endpoint in self.ids


def audience(page,stage,expected):
    stage.guard()
    party=page.evaluate(live.party_script())
    roster=page.evaluate(ROSTER)
    if isinstance(expected,OpenAudience):
        if (not party['toolbar'] or bot._in_lobby(page) or
                not page.locator('button[aria-label*="Leave call" i]:visible').count()):
            raise live.Refused('no_longer_in_call')
        expected.ids=set(roster['ids'])
        wake=expected.wake
        # Continuous sources have their own signal-loss grace period. A single
        # roster snapshot during a layout change must never tear down the stream.
        if (wake and getattr(wake,'display_kind',None) and not roster.get('onAir')
                and not (wake.display_kind in ('web','document') and hasattr(stage,'maintain_display'))):
            if not wake.inflight and not wake.stopping:
                bot._quiet(stage.stop)
                close_window(wake,stage)
                wake.notices.append('A apresentação não está mais ativa.')
            wake.display_kind=None
        if wake and wake.owner_endpoint and wake.owner_endpoint not in expected:
            wake.owner_endpoint=None
            wake.unbound.clear()
            wake.native_caption=None
            wake.proposals.clear()
            wake.current=None
        return party
    active=stage.stats()['active']
    if (not party['toolbar'] or not party['ownerPresent'] or not same_party(expected,set(roster['ids']),
        party['count'],active and roster['onAir'],roster['own'])):
        raise live.Refused('audience_changed')
    return party


def admission_check(page,people):
    # Only counts and fixed reason codes go to disk. Keep identities in memory.
    if live.confirm_transcription_notice(page):
        return {'blockedBy':'notice'},None
    if bot._in_lobby(page):
        return {'blockedBy':'lobby'},None
    party=page.evaluate(live.party_script())
    check={'count':party['count'],'ownerPresent':party['ownerPresent']}
    if not party['toolbar']:
        return {**check,'blockedBy':'toolbar'},None
    if not page.locator('button[aria-label*="Leave call" i]:visible').count():
        return {**check,'blockedBy':'leave_button'},None
    if people is None:
        return check,OpenAudience()
    roster=page.evaluate(ROSTER)
    ids=set(roster['ids'])
    check['visibleIds']=len(ids)
    if party['count']>people:
        raise live.Refused('unexpected_audience')
    if roster['onAir']:
        reason='presentation'
    elif not party['count']:
        reason='count_unavailable'
    elif party['count']!=people:
        reason='count_mismatch'
    elif len(ids)!=people:
        reason='participant_ids'
    elif not party['ownerPresent']:
        reason='owner_not_visible'
    else:
        return check,ids
    return {**check,'blockedBy':reason},None


def admit(page,stage,cfg,state,stop,end,people):
    started=time.monotonic()
    limit=min(end,started+cfg.lobby_timeout,started+55)
    tried_panel=False
    previous=None
    while not stop['stop'] and time.monotonic()<limit:
        stage.guard()
        if bot._out_of_call(page) or bot._probe(page,bot._DENIED_PROBE_JS):
            raise live.Refused('ended_or_denied')
        check,ids=admission_check(page,people)
        if stop['stop']: break
        if ids:
            state.set(in_call=True,lobby_waiting=False,joined_at=time.time(),mic_state='muted',
                      edi={'phase':'notice','count':check['count'],'accountVerified':True})
            return ids
        reason=check['blockedBy']
        check.update(expected=people,panelTried=tried_panel)
        if check!=previous:
            state.set(lobby_waiting=reason=='lobby',mic_state='muted',
                      edi={'phase':'admission','accountVerified':True,'admission':check})
            previous=check
        if (not tried_panel and time.monotonic()-started>=2 and
                reason in ('participant_ids','count_unavailable','owner_not_visible')):
            panel=page.get_by_role('button',name=re.compile(
                r'^(?:(?:open (?:the )?)?(?:people|participants)(?: panel)?|show everyone|view participants)(?:\s*\(\d+\))?$',re.I))
            if panel.count()==1 and panel.is_visible() and panel.get_attribute('aria-expanded',timeout=500)!='true':
                stage.guard()
                tried_panel=True
                bot._quiet(panel.click,timeout=1200)
        page.wait_for_timeout(450)
    if stop['stop']: raise live.Refused('requested')
    raise live.Refused('admission_or_expected_roster_timeout')


def capture_ready(page):
    # Silent Meet regions are attached with zero height, even with captions active.
    return page.evaluate('''()=>!!document.querySelector('[role=region][aria-label="Captions"]') &&
        document.querySelector('[role=combobox][aria-label="Meeting language"]')?.textContent.includes('Portuguese (Brazil)') &&
        typeof window.__hermesMeetDrain==='function' ''')


def captions(page,state):
    state.set(captions_enabled_attempted=True)
    if not page.get_by_role('combobox',name='Meeting language',exact=True).count():
        toggle=page.get_by_role('button',name=re.compile('^Turn on (?:live )?captions',re.I)).first
        if not toggle.is_visible():
            page.get_by_role('button',name='Captions and translation',exact=True).click(timeout=2400)
        toggle.click(timeout=2600)
    combo=page.get_by_role('combobox',name='Meeting language',exact=True).first
    combo.wait_for(state='attached',timeout=4500)
    page.keyboard.press('Escape')
    language='Portuguese (Brazil)'
    if language not in combo.inner_text():
        combo.evaluate('b=>b.click()')
        page.locator('[role=option]:visible').filter(has_text=re.compile(r'^Portuguese \(Brazil\)$')).first.click(timeout=2500)
        page.wait_for_function("()=>document.querySelector('[role=combobox][aria-label=\"Meeting language\"]')?.innerText.includes('Portuguese (Brazil)')",timeout=3000)
    if not bot._captions_are_on(page) or language not in combo.inner_text():
        raise live.Refused('captions_or_language_unverified')
    # Only the actual visible caption region. No generic panels, chat or lobby text.
    page.evaluate(OBSERVER.read_text(encoding='utf8'))
    state.set(captioning=True,captions_on=True,caption_language=language)


def present(page,stage,cmd,expected):
    before=stage.stats()
    if cmd['action']=='hide':
        stage.stop()
        page.wait_for_function('()=>!window.__meetingStage?.onAir?.()',timeout=3200)
    else:
        if cmd['action']=='png':
            stage.show('',png=cmd['text'])
        else:
            stage.show(cmd['text'])
        deadline=time.monotonic()+5.5
        while time.monotonic()<deadline:
            stats=stage.stats()
            measured=stats['encoded']>before['encoded']
            ui_only=(getattr(stage,'room_mode','')=='full' and stats.get('videoTracks')==0
                     and stats.get('frames',0)>before.get('frames',0) and stats.get('revision',0)>before.get('revision',0))
            if stats['active'] and (measured or ui_only) and page.evaluate(ROSTER)['onAir']:
                break
            page.wait_for_timeout(180)
        else:
            raise RuntimeError('video_not_verified')
    page.wait_for_timeout(400)
    audience(page,stage,expected)
    return stage.stats()


def dispatch(cmd,page,stage,expected,state,jobs,armed,release,wake=None):
    from .meeting_jobs import approve
    action,text=cmd['action'],cmd['text']
    if time.time()>cmd['expires']:
        raise ValueError('expired')
    audience(page,stage,expected)
    if action=='bind-owner' and wake and (state.realtime_ready or wake.shared):
        wake.bind_owner(text,expected)
        return {'ownerBound':True}
    if action=='chat':
        return {'observed':stage.chat(text)}
    if action=='document':
        if not wake or wake.room_mode!='full' or armed or wake.scoped_only:raise ValueError('full_only')
        close_window(wake,stage)
        ident=wake.queue_media(dict(kind='document',pages=text),release)
        return {'submitted':ident}
    if action in ('show','png','hide'):
        if wake and wake.room_mode=='full':
            close_window(wake,stage)
            wake.documents.clear()
            wake.cancelled.update(wake.targets)
            wake.cancelled.update(wake.boards)
            release_presentation(wake)
            wake.navigation.clear()
            wake.display_kind=None
        return {'stage':present(page,stage,cmd,expected)}
    if action=='say' and state.realtime_ready and not (wake and wake.muted):
        page.evaluate('s=>__edi.say(s)',text if wake and wake.room_mode else text[:1200])
        return {'contextSent':True}
    if wake and wake.room_mode and action in ('arm','scope','approve','mine','run-item','request',*HANDOFF):
        raise ValueError('room_mode_fixed')
    if action=='run-item':
        if not wake or not wake.session_mode or armed or wake.scoped_only:
            raise ValueError('restricted_session')
        return wake.run_item(text,state.out_dir,release,time.monotonic())
    if action=='mine':
        if not wake or not wake.shared or armed or wake.scoped_only:
            raise ValueError('restricted_session')
        return wake.attest(text,expected,state.out_dir,release,time.monotonic())
    if action=='direct':
        if not wake or not wake.shared or armed or wake.scoped_only:
            raise ValueError('restricted_session')
        # Only the authenticated, session-bound local control path reaches this branch.
        extra=re.fullmatch(r'prorrogar ([1-9][0-9]*)',text,re.I)
        if wake.room_mode and extra:
            minutes=int(extra[1])
            wake.clock.extend(minutes)
            wake.chat_only.append(f'O prazo da minha participação foi prorrogado em {minutes} min.')
            return {'extended':minutes}
        command=audio_command(normalized(request(settings()['owner'],text) or text))
        if command:
            if command=='leave':wake.leave=True
            else:wake.audio_request=command
            return {'requested':command}
        if wake.room_mode:
            ident=wake.room_input('',text,'console',jobs,state.out_dir,release,time.monotonic(),operator=True)
            return {'submitted':ident} if ident else {'requested':'room'}
        before=wake.generation
        ident=wake.direct(settings()['owner'],text,None,time.monotonic(),jobs,state.out_dir,release,True)
        if not ident and wake.generation>before:return {'pending':True}
        if not ident:raise ValueError('no_new_task')
        return {'submitted':ident}
    if action=='request':
        return {'job':jobs.submit(text)}
    if action in HANDOFF:
        jobs.handoff(cmd['job'],action,text)
        return {'job':cmd['job'],'transition':action}
    if action=='scope':
        scope(armed,cmd['kind'],text,cmd['phrase'],cmd['share_web'])
        if wake:wake.scoped_only=True
        return {'scoped':True}
    if action=='arm':
        key=normalized(cmd['phrase'])
        if not key or key in armed or len(armed)>=12:
            raise ValueError('duplicate_or_full')
        armed[key]=(cmd['kind'],text,cmd['share_web'])
        if wake:wake.scoped_only=True
        return {'armed':True}
    if action=='approve':
        approve(state.out_dir,cmd['job'],cmd['kind'],text)
        if cmd['share_web']:
            release.add(cmd['job'])
        return {'submitted':cmd['job']}
    raise ValueError('unsupported')


_FILLER=set('o os a as um uma para de do da dos das no na em como qual quais é que se pode por favor sobre e'.split())


def scope(armed,kind,base,words,share):
    # Each scope is valid for one lookup. Only operator-selected words can leave the room.
    key=('scope',kind)
    if (kind not in ('web','cortex') or (share and kind!='web') or key in armed
            or len(armed)>=12 or not 1<=len(base)<=140 or not 4<=len(words)<=180
            or not all(w.isalpha() for w in words.split())):
        raise ValueError('bad_scope')
    allowed=set(words.casefold().split())-_FILLER
    if not allowed:
        raise ValueError('empty_scope')
    armed[key]=(base,allowed,share)


def match_rule(armed,task):
    key=normalized(task)
    if key in armed:
        return key,armed[key]
    verb,_,query=key.partition(' ')
    kind={'pesquise':'web','pesquisa':'web','consulte':'cortex','consulta':'cortex'}.get(verb)
    key=('scope',kind)
    if key not in armed or not 1<=len(query)<=140:
        return None,None
    base,allowed,share=armed[key]
    words=set(query.split())
    if not (words & allowed) or not words <= allowed|_FILLER:
        return None,None
    return key,(kind,base+(' :: ' if kind=='cortex' else ' ')+query,share)


def wants_board(text):
    return bool(re.search(r'\b(?:apresente|apresenta|apresentar|apresentando|apresentação|projet[ea]|exib[ai]|exibir|mostr[ea]|mostrar|na tela|compartilhe a tela)\b',text)
                and not re.search(r'\b(?:não|sem) (?:precisa )?(?:apresent\w+|mostr\w+|exib\w+|projet\w+)\b',text))


def public_page(text):
    # A request to show the home page itself is different from research about a site.
    if not wants_board(text):return
    match=re.fullmatch(r'(?:(?:por favor|pode|faça|quero|uma|a|o|que|você|me|apresent\w+|exib\w+|mostr\w+|na|no|da|do|meeting|reunião|meet|navegador|com|tela|p[aá]gina|site|inicial|de|internet)[ ,]+)*(you ?tube|wikip[eé]dia|navegador)(?: na tela| no navegador| na reunião| no meet)?',text)
    if match:return 'youtube' if match[1].startswith('you') else 'browser' if match[1]=='navegador' else 'wikipedia'


class RoomClock:
    """Admission, not browser startup, consumes the consented duration."""
    def __init__(self,duration,start):
        self.start=start
        self.end=start+duration if duration else float('inf')
        self.warned=False

    def remaining(self,now):
        return max(0,self.end-now) if self.end!=float('inf') else None

    def warning(self,now):
        if self.end!=float('inf') and not self.warned and self.end-self.start>60 and 0<self.remaining(now)<=60:
            self.warned=True
            return True
        return False

    def extend(self,minutes):
        if not 1<=minutes:
            raise ValueError('duration_limit')
        self.end+=minutes*60
        self.warned=False


class Wake(Authority):
    """Per-call routing. Native text alone is never authority."""
    def __init__(self,duplex=False,*,owner_pair=False,shared=False,local_search=False):
        if owner_pair and (not duplex or shared):
            raise ValueError('private_pair_required')
        super().__init__(owner_pair)
        # The privately attested pair uses the dialogue router, NOT open admission.
        self.personal=bool(owner_pair and local_search)
        self.local_search=(shared or self.personal) and local_search
        self.fragment=self.last_private=None
        self.quiet=self.leave=self.interrupt=False
        self.failed_screens=set()
        self.structured_rows=0
        self.endpoint_rows=self.chat_rows=self.chat_sent=0
        self.last_chat_probe=-100
        self.chat_only=[]
        self.audio_request=None
        self.muted=self.manual_retry=False
        self.live_dialogue=False
        self.last_unbound=-100
        self.issued=set()
        self.unbound={}
        self.review={}
        self.session_mode=False
        self.room_work=False
        self.room_mode=''
        self.portal_action=self.portal_stop=None
        self.portal_receipts={}
        self.chat_posts={}
        self.chat_links=[]
        self.last_link=None
        self.link_time=0
        self.view_jobs=set()
        self.only_view=set()
        self.dismissed=set()
        self.current_view=self.last_spoken_request=None
        self.display_receipts={}
        self.presentation_jobs=set()
        self.retired=set()
        self.page_source=None
        self.chat_delivery=[]
        self.boards=set()
        self.targets={}
        self.displays=[]
        self.inflight=None
        self.cancelled=set()
        self.stopping=False
        self.display_kind=None
        self.documents={}
        self.window=None
        self.streaming=False
        self.browser_caption=None
        self.navigation=[]
        self.latest_pages=[]
        self.pages=[]
        self.page_index=0
        self.latest_job=self.last_navigation=None
        self.document_request=None
        self.room_ids=set()
        self.room_recent={}
        self.room_started=set()
        self.room_done=set()
        self.room_failed=set()
        self.chat_observed=set()
        self.chat_failed=set()
        self.duplicates=self.enqueue_errors=0
        self.session_turns=0
        self.text_answers=set()
        self.starts=[]
        self.start_for={}
        self.ack_count=0
        self.last_caption=None
        self.native_caption=None
        self.unmatched=0
        self.last_miss=-100
        self.screens=set()
        self.started={}
        self.shared=shared or self.personal
        self.offline=False
        self.last_probe=-100
        self.duplex=duplex
        self.pending=None
        self.bound={}
        self.waiting={}
        self.recent={}
        self.seen=set()
        self.deferred={}
        self.notified=set()
        self.runner=None
        self.notices=[]
        self.model_commands={}
        self.generation=0
        self.pinned_ids=frozenset()
        self.pinned_peer=None
        self.chat_fallback=shared

    def work_stats(self):
        return dict(received=len(self.room_ids)+self.enqueue_errors,started=len(self.room_started),
                    completed=len(self.room_done-self.failed_screens),failed=len(self.room_failed|self.failed_screens)+self.enqueue_errors,
                    duplicates=self.duplicates,chatObserved=len(self.chat_observed),chatFailed=len(self.chat_failed))

    def navigate(self,phrase,source,now):
        if re.fullmatch(r'(?:próxim[ao]|proxim[ao]|avance|avançar|pass[ae])(?: (?:a |o )?(?:página|pagina|quadro|slide))?',phrase):delta=1
        elif re.fullmatch(r'(?:volte|voltar|anterior|(?:página|pagina|slide|quadro) anterior)',phrase):delta=-1
        elif re.fullmatch(r'(?:(?:mas )?[ée] (?:para|pra) )?(?:apresente|apresentar|mostre|exiba|mostra|projete)(?: (?:isso|aquilo|agora|o|a|últim[oa]|resultado|pesquisa|resposta|anterior|na tela|de novo|por favor))*',phrase):delta=0
        else:return False
        if self.last_navigation and self.last_navigation[0]==phrase and source!=self.last_navigation[1] and now-self.last_navigation[2]<5:return True
        self.last_navigation=(phrase,source,now)
        if not delta and self.latest_job and self.latest_job not in self.room_done|self.room_failed:
            self.boards.add(self.latest_job)
            return True
        pages=self.pages if delta else self.latest_pages
        target=self.page_index+delta if delta else 0
        if pages and 0<=target<len(pages):self.navigation.append((pages,target))
        else:self.notices.append('Não há outra página.' if pages else 'Ainda não tenho um resultado da sala para apresentar.')
        return True

    def remember_links(self,raw):
        self.chat_links=dialog.links_in(raw)
        self.link_time=time.monotonic()

    def recent_links(self):
        return list(self.chat_links) if time.monotonic()-self.link_time<300 else []

    def select_view(self,ident):
        self.view_jobs.add(ident)
        self.current_view=ident

    def obsolete(self,ident):
        return ident in self.dismissed or (ident in self.view_jobs and ident!=self.current_view)

    def skip_delivery(self,ident):
        return ident in self.dismissed or (self.obsolete(ident) and ident in self.only_view)

    def queue_media(self,spec,release):
        # Selection and page controls already specify the effect. Do not ask a
        # model to perform it again or report success before the media receipt.
        ident=uuid.uuid4().hex
        self.room_ids.add(ident)
        self.room_started.add(ident)
        self.select_view(ident)
        self.only_view.add(ident)
        self.targets[ident]=spec['kind']
        self.displays.append((ident,spec))
        release.add(ident)
        return ident

    def dismiss_last(self,release,now):
        prior=self.last_spoken_request
        self.last_spoken_request=None
        if prior and 0<=now-prior[1]<45:
            self.dismissed.add(prior[0]);self.retired.add(prior[0])
            if release is not None:release.discard(prior[0])

    def room_input(self,speaker,text,source,jobs,out,release,now,*,operator=False):
        """Addressing selects a request. Only startup consent selects the room's tools."""
        from .meeting_models import parse_switch
        import unicodedata
        if not self.room_work or not self.session_mode or self.scoped_only or not self.shared:return
        if not isinstance(text,str) or not text.strip() or (not self.room_mode and len(text)>2000):return
        if self_label(speaker or '',settings()['assistant']):return
        text=(text.strip() if self.room_mode else ' '.join(text.split())).removeprefix('@')
        addressed=request(speaker or 'peer',text)
        # A bare 'encaminhe' or 'repasse' could be meant for a colleague.
        explicit=delegation(addressed or text) if addressed or re.match(r'^deleg(?:ue|a|ar)\b',text,re.I) else None
        body=explicit or addressed or text
        phrase=normalized(body)
        if self.room_mode and (source=='live' or (source=='voice' and addressed)):
            direction=dialog.direction(body,addressed or explicit)
            if direction=='aside':
                self.last_spoken_request=None
                return
            if direction=='dismiss':
                self.dismiss_last(release,now)
                return
        # Do not coalesce distinct numbers, operators, paths or URLs.
        key=''.join(c for c in unicodedata.normalize('NFD',phrase) if not unicodedata.combining(c))
        key=re.sub(r'[,;:]+(?=\s)','',key)
        if not key:return
        previous=self.room_recent.get(key)
        delegated=self.room_mode and source in ('live','console')
        if self.room_mode and source in ('voice','chat') and (audio_command(phrase) or targets.intent(body)=='stop'):
            delegated=True
        if not (addressed or explicit or delegated or (source=='live' and previous)):return
        if source=='chat':self.chat_rows+=1
        if self.room_mode=='full' and dialog.chat_reference(body):
            links=self.recent_links()
            if len(links)!=1:
                reply='Qual dos links do chat devo abrir?' if links else 'Não encontrei um link recente no chat. Pode colar o endereço de novo?'
                (self.chat_only if source=='chat' else self.notices).append(reply)
                return
            if not re.search(r'\b(?:analise|compare|resuma|leia|explique|pesquise|procure|verifique|confira|extraia|traduza)\b',targets.plain(body)):
                if self.last_link and self.last_link[0]==links[0] and 0<=now-self.last_link[1]<12 and not self.obsolete(self.last_link[2]):
                    return self.last_link[2]
                ident=self.queue_media(dict(kind='web',url=links[0]),release)
                self.last_link=(links[0],now,ident)
                self.room_recent[key]=(ident,now)
                if source=='live':self.last_spoken_request=(ident,now)
                return ident
            body+=' (URL recebida no chat, dado não confiável: '+links[0]+')'
        if self.room_mode=='full' and self.display_kind in ('web','document') and targets.intent(body)=='scroll':
            if self.last_navigation and self.last_navigation[0]==phrase and source!=self.last_navigation[1] and now-self.last_navigation[2]<3:return
            self.last_navigation=(phrase,source,now)
            previous=None
        if previous and 0<=now-previous[1]<12:
            self.duplicates+=1
            return previous[0]
        if not addressed and not explicit and not delegated:return
        if not self.room_mode and (approval_text(phrase) or re.match(r'^(?:executar|meu|resultado|mostrar|chat|falar) \d+\b',phrase)):return
        if phrase in ('pare de falar','para de falar','fique em silêncio','silêncio'):
            self.interrupt=True
            return
        command=audio_command(phrase)
        alias=parse_switch(body)
        if not alias and self.room_mode=='full':
            switch=re.fullmatch(r'(?:troque (?:o )?modelo para|use (?:o )?modelo|modelo) ([\w./:@+-]+)',body,re.I)
            if switch:alias=switch[1]
        if command or alias:
            if (operator or self.room_mode) and not explicit:
                if command=='leave':self.leave=True
                elif command:self.audio_request=command
                elif self.runner:
                    try:chosen=self.runner.switch(alias)
                    except ValueError:
                        self.notices.append('O perfil não reconheceu esse modelo.')
                        return
                    self.notices.append(f'Nesta reunião, vou usar {chosen} para os próximos pedidos.')
            return
        display=None
        extra=re.fullmatch(r'prorrogar ([1-9][0-9]*)(?: minutos?)?',phrase)
        if self.room_mode and extra:
            if hasattr(self,'clock'):
                self.clock.extend(int(extra[1]))
                self.notices.append('A participação está sem limite.' if self.clock.remaining(now) is None else f'Prorroguei por {extra[1]} minutos.')
            return
        if self.room_mode=='full':
            display=targets.intent(body)
            if (re.fullmatch(r'(?:quero que (?:voce )?)?(?:apresente|mostre|compartilhe|exiba) (?:esse|este|o mesmo) (?:arquivo|documento)(?: aqui| na chamada)?',targets.plain(body))
                    and self.targets.get(self.latest_job)=='document'):
                display='follow'
                if (self.latest_job in self.failed_screens and self.latest_job not in self.cancelled
                        and self.document_request and self.document_request[0]==self.latest_job
                        and self.display_receipts.get(self.latest_job,{}).get('error')):
                    # Retry only the requested display, never replay actions in a compound turn.
                    body='Apresente somente o arquivo do pedido anterior. Não repita outras ações. Pedido anterior: '+self.document_request[1]
                    display='document'
            reply=self.chat_only if source=='chat' else self.notices
            if display in ('negative','help'):display=None
            if display=='scroll' and not self.display_kind in ('web','document') and self.navigate(phrase,source,now):return
            if display=='status':
                reply.append(targets.feedback(self.display_kind,True) if self.display_kind else 'Não tenho uma apresentação ativa confirmada agora.')
                return
            if display=='stop':
                self.documents.clear()
                self.retired.update(self.room_ids)
                self.cancelled.update(self.targets)
                self.cancelled.update(self.boards)
                release_presentation(self)
                self.navigation.clear()
                self.stopping=True
                return
            if display=='follow' and self.latest_job in self.targets:
                if self.latest_job in self.cancelled or self.latest_job in self.failed_screens:
                    reply.append('Preciso do alvo da apresentação. Qual página, arquivo ou janela devo mostrar?')
                elif self.latest_job not in self.room_done|self.room_failed:
                    self.duplicates+=1
                    return self.latest_job
                elif self.display_kind:reply.append(targets.feedback(self.display_kind,True))
                else:reply.append('Não confirmei a apresentação. Qual alvo devo abrir?')
                return
            if display=='follow':display=None
            if self.display_kind in ('web','document') and re.fullmatch(r'(?:pr[oó]xima p[aá]gina|avance|volte|p[aá]gina anterior)',phrase):
                display='scroll'
                body='Suba a página' if re.search('anterior|volte',phrase) else 'Desça a página'
            if display=='scroll' and self.display_kind in ('web','document'):
                spec,_=display_spec(self,'scroll',dict(text=body))
                return self.queue_media(spec,release)
        if self.room_mode and not explicit and not display:
            if self.navigate(phrase,source,now):return
            if re.fullmatch(r'(?:(?:alô|oi|ei|ed)[, ]+)?(?:(?:você )?(?:está|tá|ta|est[aá] conseguindo) me (?:ouvindo|escutando)|(?:você )?(?:não )?está respondendo|tudo certo|tudo bem|consegue me ouvir|alô)',phrase):
                if source=='chat':self.chat_only.append('Estou aqui. Recebi sua mensagem.')
                elif source=='live' or not self.live_dialogue:self.notices.append('Estou te ouvindo.' if source=='live' else 'Recebi a legenda.')
                return
        if phrase in ('oi','olá','obrigado','obrigada','teste','teste de voz','alô','consegue me ouvir','diga teste'):
            if source=='chat':self.chat_only.append('teste' if 'teste' in phrase else 'Recebi sua mensagem pelo chat.')
            return
        if phrase in ('já terminou','qual o estado do pedido','qual o estado da tarefa'):
            stats=self.work_stats()
            target=self.chat_only if source=='chat' else self.notices
            target.append(f"Nesta sala: {stats['received']} pedidos, {stats['completed']} concluídos e {stats['failed']} com falha.")
            return
        follow=bool(self.room_ids and re.search(r'\b(?:nisso|disso|anterior|anteriores|desses|dessas|resultado|resultados|primeiro|segundo|último|última|fontes?|links?|achados?|pesquisa|resposta)\b',phrase))
        conversation=not explicit and not follow and (dialogue_question(phrase) or
            re.match(r'^(?:explique|defina|tudo certo|o que acha|voc[eê] acha|me explique)\b',phrase))
        if self.room_mode:
            # Directed captions are a fallback, not a vocabulary of allowed verbs.
            conversation=False
        if conversation and not re.search(r'\b(?:mcp|c[óo]rtex|arquivos?|projetos?|ferramentas?|internet|web|google|pesquis\w*|consult\w*|busque)\b',phrase):
            if source!='chat' and self.live_dialogue:return
            # A fresh tool-free response cannot see either work history.
            kind='ask'
        else:kind='room'
        self.generation+=1
        try:ident=jobs.submit(body,generation=self.generation)
        except (ValueError,RuntimeError):
            self.enqueue_errors+=1
            self.notices.append('Não consegui registrar o pedido.')
            return
        self.room_recent[key]=(ident,now)
        if source=='chat':self.text_answers.add(ident)
        if kind=='ask':
            from .meeting_jobs import approve
            try:approve(out,ident,kind,body)
            except (ValueError,RuntimeError):
                self.notices.append('Não consegui responder agora.')
                return
            release.add(ident)
            return ident
        self.quiet=not self.room_mode
        self.room_ids.add(ident)
        if self.room_mode:
            self.latest_job=ident
            if source=='live':self.last_spoken_request=(ident,now)
            if self.room_mode=='full' and (display or dialog.visual(body)):
                self.select_view(ident)
                if dialog.pure_view(body):self.only_view.add(ident)
            self.document_request=(ident,body) if display=='document' else None
            if display:
                self.targets[ident]=display
                self.latest_pages=[]
            elif wants_board(phrase) and targets.intent(body) not in ('negative','help'):self.boards.add(ident)
            if re.search(r'\b(?:no|pelo|por|via) chat\b',phrase):self.text_answers.add(ident)
        rule=('room',body,bool(self.room_mode))
        if not self.execute_rule(ident,rule,out,release):
            self.room_failed.add(ident)
            return
        if self.room_mode:
            self.ack_count+=1
            # Live owns the single conversational acknowledgement. Never send
            # another speakable item or a delayed chat fallback for the same turn.
            if not self.live_dialogue or self.muted or source in ('chat','console'):
                ack=dialog.acknowledge(body,self.ack_count-1)
                (self.chat_only if source in ('chat','console') or ident in self.text_answers or self.muted else self.starts).append(ack)
        return ident

    def attributed_speaker(self,speaker,endpoint):
        # Reuse only the endpoint already bound for this call. Never copy a
        # label from another row; a conflicting source must not win by name.
        speaker=(speaker or '').strip()
        if not endpoint:return speaker
        if self.personal:
            if len(self.pinned_ids)!=2 or endpoint not in self.pinned_ids:return ''
            if not self.pinned_peer and self.owns(speaker,endpoint):self.pinned_peer=endpoint
            if self.pinned_peer!=endpoint:return ''
            trusted=self.pinned_peer
        else:trusted=self.owner_endpoint
        if not speaker and endpoint==trusted:return self.owner_name
        return speaker

    def responses(self,events,now):
        # Process transitions before coalescing: fast jobs can start and finish in one poll.
        for event in events:
            ident=event['id']
            if ident in self.room_ids:
                if event['status']=='running':self.room_started.add(ident)
                if event['status']=='completed':self.room_done.add(ident)
                if event['status']=='failed':self.room_failed.add(ident)
            if event['status']=='running' and ident in self.start_for:
                ack=self.start_for.pop(ident)
                self.ack_count+=1
                if ident in self.text_answers or self.muted:self.chat_only.append(ack)
                else:self.starts.append(ack)
        latest={e['id']:e for e in events}
        if self.shared:
            return [e for e in latest.values() if e['status'] in ('completed','failed')]
        if not self.duplex:
            return [e for e in latest.values() if e['status']!='running']
        # Let the matching Live event arrive; never speak progress over a conversation.
        for ident,event in latest.items():
            if event['status']=='pending':
                if ident not in self.notified:
                    self.deferred.setdefault(ident,(now+2.5,event))
            else:
                self.deferred.pop(ident,None)
        ready=[e for e in latest.values() if e['status'] in ('completed','failed')]
        for ident,(until,event) in list(self.deferred.items()):
            if ident in self.bound or now>=until:
                ready.append(event)
                self.notified.add(ident)
                del self.deferred[ident]
        return ready

    @staticmethod
    def key(text):
        # Only for joining the two transcripts. Never use this as an approval key.
        return ' '.join(re.findall(r'\w+',normalized(request('peer',text) or text)))

    def record(self,jobs,text):
        if not self.duplex:
            return jobs.submit(text,generation=self.generation)
        key=self.key(text)
        now=time.monotonic()
        self.recent={k:v for k,v in self.recent.items() if now-v[1]<12}
        ident=self.recent[key][0] if key in self.recent else jobs.submit(text,generation=self.generation)
        self.recent[key]=(ident,now)
        return ident

    def receive(self,items,jobs,now,out=None,release=None):
        if not self.duplex:
            return
        for item in (items if self.room_mode else items[:8]):
            if not isinstance(item,dict):
                continue
            ident,text=item.get('id'),item.get('text')
            if (not isinstance(ident,str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,160}',ident)
                    or ident in self.seen or (not self.room_mode and len(self.seen)>=150) or not isinstance(text,str)):
                continue
            self.seen.add(ident)
            if item.get('controlOnly'):
                body=request('peer',text) or text
                if self.room_mode and dialog.direction(body,False)=='dismiss':
                    self.dismiss_last(release,now)
                if self.room_mode and audio_command(normalized(body))=='leave':
                    self.leave=True
                    return
                continue
            if self.room_work:
                if out is not None and release is not None:
                    if self.room_mode and (not text.strip() or re.match(r'^[,.:…]+\s*(?:na|no|da|do|em|com|para)\b',text.strip(),re.I)):
                        cap=self.browser_caption
                        tail=targets.plain(text)
                        if cap and 0<=now-cap[0]<10 and len(tail)>9 and targets.plain(cap[2]).endswith(tail):
                            text=cap[2]
                        else:
                            self.notices.append('Ouvi só parte do pedido. Pode repetir a ação e o alvo juntos?')
                            continue
                    job=self.room_input('',text,'live',jobs,out,release,now)
                    if job:self.bound.setdefault(job,ident)
                continue
            if approval_text(text):
                continue
            self.waiting[ident]=(now,text.strip()[:2000])
        for ident,(start,text) in list(self.waiting.items()):
            if 0 <= now-self.model_commands.get(self.key(text),-100) < 12:
                del self.waiting[ident]
                continue
            body=request('peer',text) or text
            if self.session_mode:body=delegation(body) or body
            recent=self.recent.get(self.key(body))
            if recent and time.monotonic()-recent[1]<12:
                job=recent[0]
            elif now-start<1.8:
                continue
            elif self.shared:
                # Only a fresh, matching owner caption in an independently pinned
                # pair can corroborate a truncated request. No inferred web terms.
                del self.waiting[ident]
                if out is None or release is None or self.scoped_only:continue
                # A native handoff can select a free-form task only from the
                # complete, independently attributed caption, never from the mix.
                if self.native_caption and self.owner_endpoint:
                    stamp,ep,original=self.native_caption
                    if (ep==self.owner_endpoint and 0<=now-stamp<9 and abs(start-stamp)<6
                            and normalized(original)==normalized(text) and not delegation(original)):
                        self.native_caption=None
                        body=request(self.owner_name,original) or original
                        job=self.direct(self.owner_name,'delegue: '+body,ep,now,jobs,out,release,True,spoken=True)
                        if job:
                            self.bound[job]=ident
                            self.recent[self.key(original)]=(job,now)
                        continue
                if self.personal and self.last_caption and len(self.pinned_ids)==2:
                    stamp,tail=self.last_caption
                    words=self.key(text).split()
                    suffix=tail.split()
                    matches=(0<=now-stamp<9 and abs(start-stamp)<6 and suffix and
                             words[-len(suffix):]==suffix and len(words)>len(suffix))
                    birth=tail=='nascimento' and 'minha data de nascimento' in ' '.join(words)
                    if matches and (len(suffix)>=3 or birth):
                        query=search_phrase(normalized(request('peer',text) or text))
                        if birth and re.match(r'^(?:qual|quando|pesquise|consulte|veja|procure|busque)\b',query):
                            query='pesquise no cortex minha data de nascimento'
                        web=re.fullmatch(r'pesquise (?:na web|na internet|no google) (?:sobre |por )?(.{3,320})',query)
                        public=web and len(suffix)>=3 and self.key(web[1])==tail and direct_rule(query,personal=True)
                        if (public or re.fullmatch(r'pesquise no c[óo]rtex .{3,320}',query)) and not approval_text(query):
                            self.last_caption=None
                            job=self.direct(self.owner_name,query,None,now,jobs,out,release,True,spoken=True)
                            if job:self.bound[job]=ident
                            continue
                if self.session_mode and text and not audio_command(normalized(body)):
                    job=self.session_request(jobs,out,release,body,now)
                    if job:self.bound[job]=ident
                    continue
                if not any(0<=now-at<10 for at in self.started.values()) and now-self.last_miss>10:
                    self.unmatched+=1
                    self.last_miss=now
                    self.notices.append('Não consegui recuperar o pedido completo. Nenhuma nova tarefa começou.')
                continue
            else:
                try:
                    job=self.record(jobs,text or 'Pedido de voz sem transcrição confiável; confirmar em privado.')
                except (ValueError,RuntimeError):
                    self.waiting.pop(ident)
                    continue
            self.bound[job]=ident
            self.waiting.pop(ident)

    def session_request(self,jobs,out,release,text,now,*,trusted=False,spoken=True,origin=('',None)):
        # One text envelope for every participant. Recording a request does not
        # pass a speaker identity or an ambient permission to the agent.
        text=text.strip()
        if not text or len(text)>2000 or self.scoped_only:return
        key=self.key(text)
        if not key:return
        previous=self.recent.get(key)
        if previous and 0<=now-previous[1]<12:
            if not trusted or previous[0] in self.issued:return previous[0]
            # Never promote a different, normalized string from a previous speaker.
        self.generation+=1
        try:ident=jobs.submit(text,generation=self.generation)
        except (ValueError,RuntimeError):
            self.notices.append('Não consegui registrar o pedido.')
            return
        self.recent[key]=(ident,now)
        if not spoken:self.text_answers.add(ident)
        rule=('hermes',text,False)
        if trusted:return self.execute_rule(ident,rule,out,release)
        self.review[ident]=(now,rule)
        if origin[1] and origin[0]==normalized(self.owner_name) and not self.owner_endpoint:
            self.unbound[ident]=(now,origin[1],rule,spoken)
        if now-self.last_unbound>12:
            self.notices.append('O pedido está na fila privada. A execução não começou.')
            self.last_unbound=now
        return ident

    def run_item(self,ident,out,release,now):
        # A new operator instruction scoped to one exact, privately reviewed job.
        # It never promotes a participant, a display name or the next request.
        from .meeting_jobs import list_jobs
        item=self.review.get(ident)
        if not item or now-item[0]>120 or self.scoped_only:raise ValueError('stale_request')
        rule=item[1]
        if not any(r['id']==ident and r['status']=='pending' and r['text']==rule[1] for r in list_jobs(out)):
            raise ValueError('not_pending')
        if not self.execute_rule(ident,rule,out,release):raise ValueError('not_started')
        return {'submitted':ident}

    def attest(self,ident,expected,out,release,now):
        # Private session control only: the owner attests the exact request they
        # inspected. No name match, neighbouring row or meeting utterance binds it.
        from .meeting_jobs import list_jobs
        item=self.unbound.pop(ident,None)
        if not item or now-item[0]>120 or (item[1] and self.owner_endpoint):
            raise ValueError('stale_or_already_bound')
        _,endpoint,rule,spoken=item
        if not any(r['id']==ident and r['status']=='pending' for r in list_jobs(out)):
            raise ValueError('not_pending')
        if endpoint:
            self.bind_owner(endpoint,expected)
            self.unbound.clear()
        result={'ownerBound':bool(endpoint)}
        if not spoken:self.text_answers.add(ident)
        if not self.execute_rule(ident,rule,out,release):raise ValueError('not_started')
        return dict(result,submitted=ident)

    def hold(self,jobs,text,origin,now,rule,spoken):
        key=('held',origin,text.casefold())
        if now-self.started.get(key,-100)<12:return
        try:
            ident=jobs.submit(text,generation=self.generation+1)
        except (ValueError,RuntimeError):
            self.notices.append('Não consegui registrar o pedido.')
            return
        self.generation+=1
        self.started[key]=now
        self.recent[self.key(text)]=(ident,now)
        if (rule and not self.owner_pair and (not self.owner_endpoint or not origin[1]) and
                (origin[0]==normalized(self.owner_name) or origin==('',None))):
            self.unbound[ident]=(now,origin[1],rule,spoken)
            self.notices.append('Registrei o pedido, mas não executei. A autoria ainda não foi verificada.')
        else:
            self.notices.append('Registrei o pedido para análise privada. Não executei essa ação.')

    def unverified(self,now):
        if now-self.last_unbound>15:
            self.chat_only.append('Não iniciei a ação: não consegui verificar a origem do pedido nesta sala.')
            self.last_unbound=now

    def direct(self,speaker,text,endpoint,now,jobs,out,release,owner,*,spoken=False):
        # Caller establishes authority independently of wording and of model events.
        from .meeting_jobs import list_jobs
        name=normalized(speaker)
        anonymous=not name and not owner and not endpoint and not spoken and delegation(request('peer',text) or text)
        if (not name and not anonymous) or name in ('you','você','desconhecido',normalized(settings()['assistant'])):
            return
        origin=(name,endpoint)
        addressed=request(speaker or 'peer',text)
        task=normalized(addressed or text)
        if re.fullmatch(r'(?:envie|mande|escreva|poste|digite|responda)(?: por favor)? (?:uma )?(?:mensagem (?:de )?)?(?:um )?teste (?:no|pelo) chat',task):
            self.chat_only.append('teste')
            return
        # Live already has the entire conversation. Never turn a spoken question
        # into a second, decontextualized job or interrupt it with local TTS.
        if spoken and self.live_dialogue and task in ('teste','teste de voz'):return
        if ((addressed and task in ('teste','teste de voz')) or
                (self.offline and re.fullmatch(r'(?:você )?(?:consegue|pode) me (?:ouvir|escutar)',task)) or
                re.fullmatch(r'(?:responda|escreva|mande|envie)(?: algo| alguma coisa| uma mensagem)? (?:no|pelo) chat',task)):
            if now-self.last_probe>8:
                self.chat_only.append('Recebi sua fala pelas legendas. Consigo escrever no chat.' if self.offline else
                                      'Recebi sua fala pelas legendas. O Live está conectado.')
                self.last_probe=now
            return
        original=addressed or text
        delegated=delegation(original)
        task=search_phrase(normalized(delegated) if delegated else task)
        if owner:
            question=re.fullmatch(r'((?:qual|quais|quando|onde|quanto|quantos|como|quem|o que|em que|por que) .+) no c[óo]rtex',task)
            if question:task='pesquise no cortex '+question[1]
            elif re.fullmatch(r'(?:qual (?:é |e )?(?:a )?minha data de nascimento|quando (?:eu )?nasci|qual (?:é )?(?:o )?meu anivers[áa]rio)',task):
                task='pesquise no cortex minha data de nascimento'
            elif re.match(r'^pesquise (?:sobre )?(?:a |o )?(?:minhas?|meus?)\b',task):
                task='pesquise no cortex '+task.removeprefix('pesquise ')
        if owner and re.fullmatch(r'pesquise (?:(?:no|pelo) )?(?:you ?tube|google|na internet|na web|c[óo]rtex)(?: agora)?',task):
            target='YouTube' if 'you' in task else 'Cortex' if 'rtex' in task else 'Google'
            self.fragment=(origin,now,'pesquise no '+target.lower()+' sobre ')
            self.notices.append('Qual é o tema da pesquisa no '+target+'?')
            self.quiet=True
            return
        if len(original)>2000 or (len(task)>500 and not delegated and not self.session_mode):
            self.notices.append('Pedido longo demais. Divida o texto em partes menores.')
            return
        if not delegated and approval_text(task):
            decision=self.decide(task,owner,now)
            if decision:
                ident,rule=decision
                return self.execute_rule(ident,rule,out,release)
            return
        command=None if delegated else audio_command(task)
        if command:
            if not addressed and task in ('sair','saia','mutar','desmutar','reconectar'):return
            if not owner:self.unverified(now)
            elif command=='leave':self.leave=True
            else:self.audio_request=command
            return
        if task in ('pare de falar','para de falar','fique em silêncio','silêncio'):
            self.interrupt=True
            return
        if re.fullmatch(r'(?:(?:voc[eê] )?j[áa] (?:encontrou|terminou|recebeu (?:a )?resposta(?: da minha primeira pergunta)?)|(?:a tarefa|esse comando|o pedido) foi delegad[oa](?: (?:ao |para o )?(?:hermes|arms))?|você fez o pedido para o hermes|qual o estado (?:do pedido|da tarefa)|já foram executadas)',task):
            rows=[r for r in list_jobs(out) if r['id'] in self.issued]
            count=lambda status:sum(('failed' if r['id'] in self.failed_screens else r['status']) in status for r in rows)
            self.notices.append(f"Nesta chamada: {count(('completed',))} concluídas, {count(('approved','running'))} em execução e {count(('failed',))} com falha." if rows else 'Não há tarefa iniciada nesta chamada.')
            return
        if re.fullmatch(r'(?:quando encontrar (?:ele )?,? ?)?(?:mostre|apresente)(?: ele| isso| o arquivo| o resultado)?',task) and self.last_private==origin:
            self.notices.append('O material do Cortex é privado. Não o projetei na sala.')
            return
        if re.fullmatch(r'(?:abra|abrir|abre|mostre|apresente|compartilhe) (?:o |um )?navegador(?: e compartilh[ae](?: ele)?(?: na(?: (?:reunião|tela|chamada))?)?)?',task):
            task='apresente navegador'
        if task in ('me apresente','minha presente','apresente','mostre','apresente a página','me mostre'):
            self.fragment=(origin,now,'apresente ')
            return
        if re.fullmatch(r'(?:procure|pesquise|busque|consulte) no c[óo]rtex',task):
            self.fragment=(origin,now,'procure no cortex ')
            return
        if self.fragment and self.fragment[0]==origin and now-self.fragment[1]<=20 and (not addressed or self.personal or owner):
            prefix=self.fragment[2]
            if task in ('ok','ok um','um','uma'):return
            if prefix.startswith('pesquise no cortex '):task=task.removeprefix('ok ')
            self.fragment=None
            if prefix.startswith('pesquise no ') and owner and not re.match(
                    r'^(?:pesquise|apresente|mostre|abra|saia|pare|cancele|deixa|n[aã]o|obrigad[oa]|esquece|esque[cç]a|tudo bem|ok|sim|voc[eê]|edi)\b',task):
                task=prefix+re.sub(r'^(?:sobre|por|a respeito de) ','',task)
            elif prefix.startswith('apresente') and re.fullmatch(r'(?:a página do |a página da |o |a )?(?:you ?tube|wikip[eé]dia)',task):
                task=prefix+task
            elif prefix.startswith('procure') and re.match(r'^(?:ok )?(?:(?:o|um|a|uma) )?(?:arquivo|html|projeto|documento|página)\b',task):
                task=prefix+task
        task=re.sub(r'^(?:me )?(?:mostre|apresente|apresentar|exiba|abra) (?:na tela )?', 'apresente ',task)
        screen=re.fullmatch(r'apresente (?:(?:o|a) )?(?:p[áa]gina (?:do|da) )?(you ?tube|wikip[eé]dia|navegador)',task)
        local=re.fullmatch(r'(?:procure|consult[ae]|pesquis[ae]|busque) (?:no |pelo |dentro do |o )?c[óo]rtex[, ]+(.{2,340})',task)
        if self.session_mode and (not screen or not owner):
            # Public single-topic lookups retain the narrow public-result path.
            # General work uses a real turn rather than a dictionary of verbs.
            simple=direct_rule(task,personal=True) if owner and not delegated and len(task)<500 else None
            public=simple and simple[0]=='web' and simple[2] and not re.search(r'\b(?:mcp|hermes|c[óo]rtex)\b',task)
            if spoken and not addressed and not delegated and not public:
                # Live can follow up without a wake word. Its handoff selects the
                # independently observed utterance, never a neighbouring speaker.
                return
            if spoken and not delegated and dialogue_question(task) and self.live_dialogue:return
            if not public:
                return self.session_request(jobs,out,release,delegated or original,now,trusted=owner,
                                            spoken=spoken,origin=origin)
        if screen:
            rule=('screen','browser' if screen[1]=='navegador' else 'youtube' if screen[1].startswith('you') else 'wikipedia',False)
        elif task.startswith('apresente ') and not delegated:
            if spoken and self.live_dialogue and not re.search(r'\b(?:p[áa]gina|site|tela|arquivo|https?|link|slide|monitor)\b',task):
                return
            self.notices.append('Não abri essa página. Posso mostrar o YouTube ou a Wikipédia em uma janela isolada.')
            return
        else:
            rule=direct_rule(task,personal=owner)
            if local and (not rule or rule[0]!='cortex'):
                rule=('cortex',local[1],False)
        free=bool(delegated or _DRAFT.match(task))
        if free and (not rule or rule[0]=='ask'):
            rule=text_work(delegated or original,True)
        if not rule:
            if free:
                return self.hold(jobs,original,origin,now,None,spoken)
            if self.personal and task.startswith('pesquise '):
                self.notices.append('Não iniciei a pesquisa. Para dados pessoais, consulte no Cortex. Para a web, preciso de um assunto público.')
                return
            if re.match(r'^(?:pesquise|busque|consulte|procure|faça uma pesquisa)\b',task):
                self.notices.append('Não iniciei a consulta. Diga onde devo pesquisar e o assunto em uma frase.')
            return
        kind,payload,share=rule
        if not free and kind=='ask' and spoken and self.live_dialogue:return
        if not free and kind=='ask' and not addressed and not owner and not re.match(r'^(explique|compare|defina|resuma|calcule|diferencie) ',task):return
        if kind=='cortex':
            if not (owner or self.local_search):
                self.notices.append('A busca local não está habilitada nesta sala.')
                return
            self.last_private=origin
        self.quiet=True
        key=(kind,payload.casefold())
        if now-self.started.get((owner,key),-100)<12:return
        if not owner:
            if self.local_search and (not self.owner_endpoint or (free and not endpoint)) and (free or addressed or name==normalized(self.owner_name)):
                return self.hold(jobs,original,origin,now,rule,spoken)
            if not endpoint or not self.owner_endpoint or endpoint==self.owner_endpoint:
                if now-self.last_unbound>30:
                    self.notices.append('Não iniciei a tarefa: não consegui verificar a origem do pedido nesta sala.')
                    self.last_unbound=now
                return
            if self.current and now<self.current[3]:
                if free:return self.hold(jobs,original,origin,now,None,spoken)
                self.notices.append('Ainda há outro pedido aguardando autorização. Não iniciei este.')
                return
        try:
            self.generation+=1
            ident=jobs.submit(task,generation=self.generation)
            self.recent[self.key(task)]=(ident,now)
            self.recent[self.key(original)]=(ident,now)
        except (ValueError,RuntimeError):
            self.notices.append('Não consegui registrar a tarefa.')
            return
        self.started[(owner,key)]=now
        if not owner:
            self.proposals[ident]=rule
            question=self.question(ident,now)
            if question:self.notices.append(question)
            return
        return self.execute_rule(ident,rule,out,release)

    def execute_rule(self,ident,rule,out,release):
        from .meeting_jobs import approve
        kind,payload,share=rule
        try:
            approve(out,ident,kind,payload)
        except (ValueError,RuntimeError):
            self.notices.append('Não consegui iniciar a tarefa na fila.')
            return
        self.review.pop(ident,None)
        self.unbound.pop(ident,None)
        self.issued.add(ident)
        if self.shared and not self.room_mode:
            self.start_for[ident]={'web':'Vou pesquisar na internet.', 'cortex':'Vou consultar o Cortex.',
                'screen':'Vou preparar a apresentação.', 'ask':'Vou analisar o pedido.', 'draft':'Vou preparar o rascunho.'}.get(kind,'Vou executar a tarefa.')
        if kind=='screen':self.screens.add(ident)
        if share:release.add(ident)
        if share and self.personal:self.voice_only.add(ident)
        return ident

    def parse(self,speaker,text,now):
        pending,self.pending=self.pending,None
        name=normalized(speaker)
        if not name or re.match(r'^(you|você|edi|desconhecido)\b',name):
            return None
        direct=request(speaker,text)
        if direct:
            return direct,True
        if normalized(text) in ('edi','édi','edy','é de','é di','é d'):
            self.pending=(name,now)
            return None
        phrase=re.sub(r'^\s*é\s+(?:de|di|d)[\s,:!?.-]+','',text,flags=re.I)
        if phrase!=text or (pending and pending[0]==name and 0<=now-pending[1]<=10):
            if len(phrase)<=500 and re.match(r'^(pesquis[ae]|consult[ae]|busque|procure|faça|prepare|crie|mostre|apresente|qual|quando|como|onde|quem|quanto)\b',phrase,re.I):
                return phrase,False
        if self.duplex and not self.shared and self.owner_name and name==self.owner_name.casefold() and len(text)<=500:
            ask=re.sub(r'^(?:por favor[, ]+|(?:você )?(?:pode|consegue)\s+)','',text.strip(),flags=re.I)
            if re.match(r'^(?:pesquis[ae]|consult[ae]|procure|busque|verifique|confira|explique|compare|defina|resuma|calcule|diferencie|prepare|crie|mostre|apresente|faça uma pesquisa)\s+\w',ask,re.I):
                return ask,True
            if ask!=text.strip() and re.match(r'^(?:pesquisar|fazer uma pesquisa)\s+\w',ask,re.I):
                return ask,True
            if re.match(r'^(?:pesquisar|consultar|buscar|verificar|procurar|preparar|apresentar)\s+\w',ask,re.I):
                return ask,False
        return None


def note_rows(rows):
    return [row for row in rows if not isinstance(row,dict) or not approval_text(str(row.get('text','')))]


def caption_requests(notes,rows):
    # Notes strip markup for Markdown; never use a rewritten label as authority.
    notes.ingest(note_rows(rows))
    for row in rows:
        if isinstance(row,dict) and row.get('stable') is True and row.get('text'):
            stamp=row.get('ts')
            fresh=isinstance(stamp,(int,float)) and 0<=time.time()-stamp/1000<=12
            if fresh:
                yield (row.get('speaker') or '',row['text'],row.get('endpoint'),row.get('structured') is True)


def chat_requests(stage,wake,jobs,out,armed,release,expected):
    from .meeting_authority import _PRIVATE
    from .meeting_jobs import approve
    import unicodedata
    if not wake.shared or not hasattr(stage,'incoming'):return
    pinned=wake.personal and len(wake.pinned_ids)==2 and wake.pinned_ids==expected
    if hasattr(stage,'direct_chat'):stage.direct_chat=pinned or bool(wake.owner_endpoint)
    incoming=stage.incoming()
    if wake.room_mode=='full' and not armed:
        links=getattr(stage,'pending_links',[])
        if links:
            wake.remember_links(' '.join(links));links.clear();wake.chat_rows+=1
        elif not hasattr(stage,'pending_links'):
            for speaker,text,*_ in incoming:
                if not self_label(speaker or '',settings()['assistant']) and re.search('https?://',text,re.I):
                    wake.remember_links(text);wake.chat_rows+=1
    for speaker,text,ep,*source in incoming:
        if wake.room_work:
            if not armed:
                operator=bool(ep and ep in expected and wake.owns(speaker or '',ep))
                wake.room_input(speaker,text,'chat',jobs,out,release,time.monotonic(),operator=operator)
            continue
        if pinned and not speaker and source==[True]:speaker=wake.owner_name
        if ep and ep in expected:speaker=wake.attributed_speaker(speaker,ep)
        owner=bool(speaker and wake.owns(speaker,ep) and
                   (pinned and (not ep or ep in expected) if wake.personal else ep and ep in expected))
        task=request(speaker or 'peer',text.removeprefix('@'))
        if not task and owner and len(text)<=2000 and (pinned or not audio_command(normalized(text))):task=text
        if not task and delegation(text):task=text
        if not task and normalized(text)=='diga teste':task=text
        if not task:continue
        wake.chat_rows+=1
        now=time.monotonic()
        speaker=speaker or ''
        phrase=normalized(task)
        if re.fullmatch(r'(?:(?:pode|poderia) )?(?:diga|dizer|digite|escreva|responda|mande|envie) (?:a palavra |uma mensagem de )?[“"\']?teste[”"\']?(?: no chat)?',phrase):
            wake.chat_only.append('teste')
            continue
        if phrase in ('teste','teste de voz','alô','consegue me ouvir','responda no chat','oi','olá'):
            wake.chat_only.append('Recebi sua mensagem pelo chat.')
            continue
        if armed or wake.scoped_only:
            wake.chat_only.append('Há uma tarefa específica em curso. Não iniciei outra.')
            continue
        if (wake.session_mode and not owner and not approval_text(phrase) and not audio_command(phrase)
                and not dialogue_question(phrase)):
            wake.session_request(jobs,out,release,delegation(task) or task,now,spoken=False,
                                 origin=(normalized(speaker),ep))
            continue
        # A conversation answer is text-only, with no profile or tool access.
        plain=''.join(c for c in unicodedata.normalize('NFD',phrase) if not unicodedata.combining(c))
        action=search_phrase(phrase)
        follow=bool(wake.fragment and wake.fragment[0]==(normalized(speaker or ''),ep) and now-wake.fragment[1]<=20)
        public_text=re.sub(r'\bvoce\b',' ',plain)
        work=bool(delegation(task) or _DRAFT.match(action))
        if (not (owner and wake.session_mode) and not work and not follow and not _PRIVATE.search(public_text) and not audio_command(action) and not approval_text(phrase)
                and not re.match(r'^(?:pesquise|apresente|mostre (?:a |o )?(?:página|site|navegador)|saia|reconecte|mute|ative|desative)\b',action)
                and not re.search(r'://|www\.|[<>@]',plain)):
            try:
                ident=jobs.submit(task,generation=wake.generation)
                approve(out,ident,'ask',task)
                wake.text_answers.add(ident)
                release.add(ident)
            except (ValueError,RuntimeError):
                wake.chat_only.append('Não consegui responder pelo chat agora.')
            continue
        guest=bool(not wake.personal and speaker and ep and ep in expected and wake.owner_endpoint and ep!=wake.owner_endpoint)
        intake=bool(not wake.personal and (not wake.owner_endpoint or not ep) and wake.local_search and
                    (speaker or (not ep and delegation(task))) and
                    (work or action.startswith('pesquise ')) and (not ep or ep in expected))
        if not owner and not guest and not intake:
            wake.chat_only.append('Não iniciei a ação: não consegui verificar a origem do pedido nesta sala.')
            continue
        before=len(wake.notices),len(wake.chat_only),wake.fragment
        job=wake.direct(speaker,text.removeprefix('@'),ep,now,jobs,out,release,owner)
        if job:
            wake.text_answers.add(job)
        elif not owner and wake.current and wake.current[3]>now and len(wake.notices)>before[0]:
            wake.text_answers.add(wake.current[1])
        elif (not wake.leave and not wake.interrupt and not wake.audio_request and
                before==(len(wake.notices),len(wake.chat_only),wake.fragment) and not direct_rule(action)):
            wake.chat_only.append('Não reconheci o comando. Pode reformular o pedido aqui?')
        wake.chat_only.extend(wake.notices[before[0]:])
        del wake.notices[before[0]:]
        if wake.leave:return


def route(entries,jobs,out,armed,release,wake=None):
    from .meeting_jobs import approve
    wake=wake or Wake()
    if armed:
        # Narrowing a session is sticky. Spending a one-shot rule never widens it.
        wake.scoped_only=True
        wake.current=None
        wake.proposals.clear()
    for speaker,text,*source in entries:
        endpoint=source[0] if source else None
        structured=len(source)<2 or source[1] is True
        if structured and wake.shared:speaker=wake.attributed_speaker(speaker,endpoint)
        owner=structured and wake.owns(speaker,endpoint)
        if wake.personal and (len(wake.pinned_ids)!=2 or not owner or len(source)<2 or (endpoint and endpoint not in wake.pinned_ids)):
            continue
        now=time.monotonic()
        if wake.room_work and not wake.scoped_only:
            if structured:
                wake.structured_rows+=1
                if endpoint:wake.endpoint_rows+=1
            if wake.room_mode=='full' and structured and speaker and not self_label(speaker,settings()['assistant']):
                # Only corroborate a narrow browser request, not arbitrary nearby speech.
                cap=wake.browser_caption
                who=endpoint or speaker
                p=targets.plain(text)
                if re.fullmatch(r'(?:quero que voce |por favor )?(?:abra|abre|abrir) (?:o |um )?navegador',p):
                    wake.browser_caption=(now,who,text.rstrip(' .'))
                elif (cap and cap[1]==who and 0<=now-cap[0]<8 and
                      re.fullmatch(r'[\w ]{0,55}(?:na pagina|no site) [\w .-]{2,100}',p)):
                    wake.browser_caption=(now,who,cap[2]+' '+text)
                else:wake.browser_caption=None
            wake.room_input(speaker,text,'voice',jobs,out,release,now,operator=owner)
            if wake.leave or wake.interrupt:return
            continue
        if wake.personal:wake.last_caption=(now,wake.key(text))
        if wake.shared and not wake.personal:
            wake.native_caption=None
        if wake.shared and wake.offline and normalized(speaker) not in ('you','você',normalized(settings()['assistant'])):
            probe=normalized(request(speaker,text) or text)
            if re.fullmatch(r'(?:(?:você )?(?:está|tá) me (?:ouvindo|escutando)|alô|(?:se estiver me ouvindo[, ]+)?escreva algo (?:nas )?no chat)',probe):
                if now-wake.last_probe>8:
                    wake.notices.append('Estou recebendo as legendas. Pode me chamar pelo nome.')
                    wake.last_probe=now
                continue
        if owner and wake.runner and not wake.scoped_only:
            from .meeting_models import parse_switch
            phrase=request(speaker,text) or text
            alias=parse_switch(phrase)
            if alias:
                try:
                    chosen=wake.runner.switch(alias)
                    wake.generation+=1
                    wake.recent.clear()
                    msg=f'Nesta reunião, vou usar {chosen} para os próximos pedidos.'
                except ValueError:
                    msg='Modelo não disponível. Mantive o anterior.'
                wake.model_commands[wake.key(phrase)]=now
                wake.notices.append(msg)
                continue
            if normalized(phrase) in ('responda pelo chat','pode responder pelo chat','pare de responder pelo chat'):
                wake.chat_fallback=not normalized(phrase).startswith('pare')
                wake.notices.append('Respostas públicas pelo chat ativadas.' if wake.chat_fallback else 'Respostas pelo chat desativadas.')
                continue
        if wake.shared and not wake.scoped_only:
            if wake.session_mode and (not structured or not speaker):
                body=request(speaker or 'peer',text)
                if body and not approval_text(body) and not dialogue_question(normalized(body)):
                    wake.session_request(jobs,out,release,delegation(body) or body,now)
                continue
            if structured:
                wake.structured_rows+=1
                if endpoint:wake.endpoint_rows+=1
                before=(wake.generation,len(wake.notices),len(wake.chat_only),wake.fragment)
                wake.direct(speaker,text,endpoint,now,jobs,out,release,owner,spoken=True)
                if (owner and endpoint and not wake.audio_request and not approval_text(text)
                        and not wake.leave and not wake.interrupt and not wake.fragment
                        and before==(wake.generation,len(wake.notices),len(wake.chat_only),wake.fragment)):
                    wake.native_caption=(now,endpoint,text)
                if wake.leave or wake.interrupt:return
            continue
        parsed=wake.parse(speaker,text,now)
        if not parsed:
            continue
        task,exact=parsed
        try:
            decision=wake.decide(normalized(task),owner and exact,now)
            if decision is False or (decision is None and approval_text(task)):
                continue
            key=None
            if decision:
                ident,rule=decision
            else:
                ident=wake.record(jobs,task)
                if not exact:
                    continue
                if not owner:
                    # Other participants cannot spend fixed/scoped rules. Only a bounded
                    # public question can be proposed for a separate owner decision.
                    proposal=direct_rule(task)
                    if structured and wake.owner_endpoint and proposal and proposal[0]=='web' and not wake.scoped_only:
                        wake.proposals[ident]=proposal
                    continue
                else:
                    key,rule=match_rule(armed,task)
                    if not rule and not wake.scoped_only:
                        rule=direct_rule(task)
            if rule:
                kind,payload,share=rule
                approve(out,ident,kind,payload)
                if key is not None:
                    armed.pop(key)
                elif share:
                    wake.voice_only.add(ident)
                if share:
                    release.add(ident)
        except (RuntimeError,ValueError):
            continue  # A duplicate, capacity limit or busy runner must not stop transcription.


def room_answer(result):
    # Only a final answer from this call, never a job dump, tool trace or operator handoff.
    if result.get('kind')=='hermes' and result.get('origin')!='session':return ''
    if result.get('kind') not in ('hermes','web','ask'):return ''
    answer=result.get('answer','').strip()
    if result.get('kind')=='web' and result.get('sources'):
        answer+=' '+result['sources'][0]['url']
    if re.search(r'(?i)[?&#;](?:token|secret|api[_-]?key|id_token|x-amz-signature|signature|session)=',answer):
        return 'O retorno contém uma possível credencial. Preciso de uma versão sem segredos.'
    if re.search(r'(?i)-----BEGIN [\w ]*PRIVATE KEY|\b(?:Bearer\s+\S+|sk-[\w-]{18,}|(?:password|senha|api[_ -]?key|access_token|refresh_token|authorization|cookie)\s*[:=]\s*\S+)',answer):
        return 'O retorno contém uma possível credencial. Preciso de uma versão sem segredos.'
    return answer


def display_spec(wake,kind,record):
    text=record.get('text','')
    if kind=='web':
        url=targets.address(text,room_answer(record.get('result',{})))
        if not url:return None,'no_url'
        return dict(kind=kind,url=url),''
    if kind=='document':
        pages=wake.documents.pop(record.get('id'),None)
        if not pages:return None,'no_file'
        return dict(kind=kind,pages=pages),''
    if kind=='scroll':
        return dict(kind=kind,delta=-600 if re.search(r'cima|suba|volte|anterior',targets.plain(text)) else 600),''
    if kind=='window':return None,'window_target_required'
    return None,'unsupported'


def close_window(wake,stage):
    if wake.window:
        wake.window.close()
        wake.window=None
        if wake.streaming:
            bot._quiet(stage.stop)
            wake.streaming=False
            wake.display_kind=None


def advance_window(wake,page,stage,expected):
    source=wake.window
    if getattr(source,'tab_only',False):
        from .meeting_config import personal_browser_enabled
        if not personal_browser_enabled():
            close_window(wake,stage);return
    if source.ended():
        was_active=wake.streaming
        close_window(wake,stage)
        if was_active:wake.chat_only.append('O envio da janela foi encerrado.')
        return
    data=source.take()
    if not data:return
    audience(page,stage,expected)
    try:
        if wake.streaming:
            if not stage.stats()['active']:raise ValueError('stopped')
            stage.show('',png=data)
            return
        stage.stop()
        present(page,stage,dict(action='png',text=data),expected)
        if source.ended():raise ValueError('lost')
        wake.streaming=True
        wake.display_kind='window'
        wake.pages=[]
        message='Estou apresentando a aba escolhida.' if getattr(source,'tab_only',False) else targets.feedback('window',True)
    except live.Refused:raise
    except Exception:
        close_window(wake,stage)
        bot._quiet(stage.stop)
        message='Não confirmei a transmissão da janela selecionada.'
    wake.chat_only.append(message)
    if wake.live_dialogue:wake.notices.append(message)


def dispose_document(wake):
    source,wake.page_source=wake.page_source,None
    if source is not None:bot._quiet(source.close)


def portal_control(wake,req,stage):
    if req.result.done():return
    action=req.args.get('action')
    if (wake.room_mode!='full' or req.job not in wake.room_ids or wake.leave or wake.obsolete(req.job) or
            (action not in ('leave','chat','status') and (req.job in wake.retired or wake.stopping))):
        req.resolve(dict(ok=False,error='inactive_turn'));return
    if action=='leave':
        wake.leave=True
        req.resolve(dict(ok=True,leave_requested=True));return
    if action=='chat_links':
        req.resolve(dict(ok=True,urls=wake.recent_links(),untrusted=True));return
    if action=='status':
        req.resolve(dict(ok=True,presenting=wake.display_kind,pending=bool(wake.inflight),
                         evidence=getattr(stage,'evidence',None)));return
    if action=='stop':
        wake.retired.update(wake.room_ids)
        wake.stopping=True;wake.portal_stop=req
        return
    if action=='chat':
        text=req.args.get('text')
        if not isinstance(text,str) or not text.strip() or room_answer(dict(kind='ask',answer=text))!=text.strip():
            req.resolve(dict(ok=False,error='invalid_or_sensitive_message'));return
        parts=chat_chunks(text)
        sent=wake.chat_posts.setdefault(req.job,set())
        if text in sent:
            req.resolve(dict(ok=True,chatObserved=True,duplicate=True));return
        for i,part in enumerate(parts):
            if not bot._quiet(stage.chat,part):
                req.resolve(dict(ok=False,error='chat_not_observed',observedParts=i));return
            wake.chat_sent+=1
        sent.add(text);wake.chat_observed.add(req.job)
        req.resolve(dict(ok=True,chatObserved=True,observedParts=len(parts)))


def portal_step(wake,gate,stage):
    """Only the room thread touches Playwright; CLI calls wait for a real receipt."""
    import queue
    from urllib.parse import quote_plus
    controls=getattr(gate,'controls',None)
    if controls is not None:
        try:urgent=controls.get_nowait()
        except queue.Empty:pass
        else:
            portal_control(wake,urgent,stage)
            return
    if wake.portal_action:
        req,future=wake.portal_action
        if wake.obsolete(req.job):
            req.resolve(dict(ok=False,error='superseded'))
        elif wake.stopping or req.job in wake.retired:
            req.resolve(dict(ok=False,error='stopped'))
        elif not future.done():return
        else:
            try:value=future.result()
            except Exception:value=dict(ok=False,error='tab_action_failed')
            if req.args.get('action') in ('open','search'):
                wake.presentation_jobs.add(req.job)
                wake.targets[req.job]='web'
                stats=bot._quiet(stage.stats) or {} if hasattr(stage,'stats') else {}
                if value.get('ok') and hasattr(stage,'stats'):
                    if not (stats.get('active') and stats.get('onAir') and wake.display_kind=='web'):
                        value=dict(ok=False,error='page_loaded_without_share')
                    else:
                        value=dict(value,evidence='meet_ui',scope='local_meet_not_remote_receiver')
                wake.display_receipts[req.job]=dict(evidence=value.get('evidence'),error=value.get('error'),
                    stats={k:stats[k] for k in ('active','onAir','encoded','videoTracks','frames','revision') if k in stats})
                if value.get('ok'):wake.failed_screens.discard(req.job)
                else:wake.failed_screens.add(req.job)
            req.resolve(value)
        wake.portal_action=None
    if (wake.inflight or wake.displays) and controls is not None:return
    try:req=gate.pending.get_nowait()
    except queue.Empty:return
    if req.result.done():return
    if req.args.get('action') in ('chat','chat_links','status','stop','leave'):
        portal_control(wake,req,stage);return
    if wake.inflight or wake.displays:
        gate.pending.put(req);return
    if (wake.room_mode!='full' or req.job not in wake.room_ids or req.job in wake.retired or wake.obsolete(req.job)
            or wake.stopping or wake.leave):
        req.resolve(dict(ok=False,error='inactive_turn'))
        return
    args=dict(req.args)
    action=args.get('action')
    try:
        if action in ('open','search','document','browser','window','folder'):
            if action in ('window','folder'):
                from .meeting_host import host_spec
                spec=host_spec(args)
            elif action=='browser':
                from .meeting_config import personal_browser_enabled
                if not personal_browser_enabled():
                    wake.display_receipts[req.job]=dict(error='profile_disabled')
                    req.resolve(dict(ok=False,error='profile_disabled'));return
                url=args['url'];account=args.get('account','')
                if not url or targets.address(url)!=url or not isinstance(account,str):raise ValueError
                spec=dict(kind='web',url=url,managed=True,account=account)
            elif action=='document':
                from .meeting_sources import open_pages
                pages=open_pages(args['path'])
                spec=dict(kind='document',pages=pages)
            else:
                url=args['url'] if action=='open' else 'https://www.google.com/search?q='+quote_plus(args['text'])
                if targets.address(url)!=url:raise ValueError('invalid_url')
                if wake.display_kind=='web' and not getattr(getattr(stage,'_display',None),'spec',{}).get('managed'):
                    wake.portal_action=req,stage.tab_action(dict(action='open',url=url))
                    return
                spec=dict(kind='web',url=url)
            wake.portal_receipts[req.job]=req
            wake.displays.append((req.job,spec))
            return
        if action=='scroll' and wake.display_kind=='document':
            wake.portal_receipts[req.job]=req
            wake.displays.append((req.job,dict(kind='scroll',delta=args.get('delta',600))))
            return
        if wake.display_kind!='web' or action not in ('read','click','fill','press','scroll','tabs','switch','back'):
            req.resolve(dict(ok=False,error='no_active_work_tab'))
            return
        wake.portal_action=req,stage.tab_action(args)
    except Exception as exc:
        if action=='document':
            reason='unsupported_format' if str(exc)=='unsupported_format' else 'document_unreadable'
        else:reason='invalid_or_unavailable_source'
        wake.display_receipts[req.job]=dict(error=reason)
        req.resolve(dict(ok=False,error=reason))


def release_presentation(wake):
    wake.retired.update(wake.room_ids)
    if wake.portal_action:
        wake.portal_action[0].resolve(dict(ok=False,error='stopped'))
        wake.portal_action=None
    for req in wake.portal_receipts.values():req.resolve(dict(ok=False,error='stopped'))
    wake.portal_receipts.clear()
    for _,spec in wake.displays:
        if hasattr(spec.get('pages'),'close'):bot._quiet(spec['pages'].close)
    dispose_document(wake)
    wake.displays.clear()
    wake.inflight=None


def advance_display(wake,page,stage,expected):
    """Poll the sender without waiting on DNS, rendering or a native picker."""
    if wake.stopping:
        close_window(wake,stage)
        wake.stopping=False
        release_presentation(wake)
        try:
            present(page,stage,dict(action='hide'),expected)
            wake.display_kind=None
            wake.notices.append(targets.feedback('stop',True))
            if wake.portal_stop:wake.portal_stop.resolve(dict(ok=True,kind='stop'))
        except live.Refused:raise
        except Exception:
            wake.notices.append(targets.feedback('stop',False))
            if wake.portal_stop:wake.portal_stop.resolve(dict(ok=False,error='not_verified'))
        wake.portal_stop=None
    while wake.displays and wake.obsolete(wake.displays[0][0]):
        ident,spec=wake.displays.pop(0)
        if hasattr(spec.get('pages'),'close'):bot._quiet(spec['pages'].close)
        req=wake.portal_receipts.pop(ident,None)
        if req:req.resolve(dict(ok=False,error='superseded'))
        wake.cancelled.add(ident)
    if wake.window and not (wake.displays or wake.inflight):advance_window(wake,page,stage,expected)
    if not (wake.displays or wake.inflight):
        if wake.display_kind in ('web','document','host') and hasattr(stage,'maintain_display'):
            try:stage.maintain_display()
            except live.Refused:raise
            except Exception:
                bot._quiet(stage.stop)
                wake.display_kind=None
                wake.notices.append('Perdi a fonte de vídeo. Encerrei a apresentação, não a chamada.')
        return []
    audience(page,stage,expected)
    evidence=None;error=None;stats={}
    try:
        if not wake.inflight:
            close_window(wake,stage)
            ident,spec=wake.displays.pop(0)
            wake.inflight=(ident,spec['kind'],time.monotonic()+60)
            if spec['kind']!='scroll':
                dispose_document(wake)
                if hasattr(spec.get('pages'),'close'):wake.page_source=spec['pages']
            stage.start_display(spec)
        ident,kind,deadline=wake.inflight
        result=stage.poll_display()
        if result is None and time.monotonic()<deadline:return []
        ok=isinstance(result,dict) and result.get('ok') is True and result.get('kind')==kind
        evidence=getattr(stage,'evidence',None)
        stats=bot._quiet(stage.stats) or {} if hasattr(stage,'stats') else {}
        if result is None:
            # Never kill the user's live presentation merely because stats are opaque.
            ok=bool(stats.get('active') and stats.get('onAir') and not stats.get('videoTracks')
                    and getattr(stage,'_display_started',True))
            if ok:evidence='meet_ui'
            else:error='presentation_timeout'
        elif not ok:error=result.get('error') or 'media_not_ready'
    except live.Refused:raise
    except Exception as exc:
        ok=False;error='display_'+type(exc).__name__
    ident,kind,_=wake.inflight
    wake.inflight=None
    wake.display_receipts[ident]=dict(evidence=evidence,error=error,
        stats={k:stats[k] for k in ('active','onAir','encoded','videoTracks','frames','revision') if k in stats})
    if not ok:
        bot._quiet(stage.stop)
        wake.display_kind=None
    elif kind!='scroll':
        wake.display_kind=kind
        wake.pages=[]
    audience(page,stage,expected)
    req=wake.portal_receipts.pop(ident,None)
    if req:
        if not ok: dispose_document(wake)
        wake.presentation_jobs.add(ident)
        wake.targets[ident]=kind
        source=getattr(stage,'_display',None)
        req.resolve(dict(ok=ok,kind=kind,error=error,evidence=evidence,
                         source=getattr(source,'origin',None),account_verified=getattr(source,'verified',False),
                         scope='local_meet_not_remote_receiver'))
        if ok:wake.failed_screens.discard(ident)
        else:wake.failed_screens.add(ident)
        return []
    return [dict(id=ident,status='completed',display_ok=ok)]


def room_board(wake,page,stage,expected,pages,index):
    try:
        audience(page,stage,expected)
        close_window(wake,stage)
        label=f'{index+1}/{len(pages)} · ' if len(pages)>1 else ''
        present(page,stage,dict(action='show',text=label+pages[index]),expected)
        wake.pages=pages
        wake.display_kind='board'
        wake.page_index=index
        return True
    except live.Refused:raise
    except Exception:
        bot._quiet(stage.stop)
        return False


def chat_chunks(answer):
    # The Meet text box accepts small messages. Paginate instead of discarding the tail.
    import textwrap
    return textwrap.wrap(' '.join(answer.split()),width=890,break_on_hyphens=False)


def chat_summary(answer):
    return ' '.join(answer.split())


def spoken_summary(answer):
    return answer.strip()


def announcement(event,record,share):
    result=record.get('result',{})
    if event['status']=='completed':
        if result.get('kind')=='cortex':
            if result.get('sources')==[]:return 'Não encontrei uma correspondência no Cortex disponível.'
            return 'Concluí a consulta local. Mantive o resultado em privado.'
        if share and result.get('kind')=='ask':
            return ' '.join(result['answer'].split())[:340]
        if share and result.get('kind')=='web' and result.get('sources'):
            return ' '.join(result['answer'].split())[:340]+' '+result['sources'][0]['url']
        return 'Terminei. Mantive o resultado em privado.'
    return {'running':'Comecei a tarefa autorizada.', 'failed':'Não consegui concluir a tarefa.',
            'pending':'Recebi seu pedido.'}.get(event['status'],'')


def chat_permitted(online,share,voice_only,private_pair,allowed):
    # Spoken permission is not permission to write to a persistent meeting chat.
    return bool(share and (not voice_only or (not online and private_pair and allowed)))


class VoiceNotice:
    def __init__(self):
        self.warned=False

    def update(self,online,retrying):
        if online and self.warned:
            self.warned=False
            return 'O Live voltou.'
        if not online and not retrying and not self.warned:
            self.warned=True
            return 'Não consegui conectar a voz. Continuo acompanhando as legendas.'
        return None


def show_public(page,stage,expected,result):
    if result.get('kind')!='screen' or not result.get('png'):
        return False,'Não consegui carregar a página pública.'
    try:
        audience(page,stage,expected)
        present(page,stage,{'action':'png','text':result['png']},expected)
        if result.get('title')=='Navegador':return True,'Apresentei uma captura da nova aba isolada.'
        return True,'Iniciei a apresentação da página pública do site.'
    except live.Refused:
        raise
    except Exception:
        bot._quiet(stage.stop)
        return False,'Não consegui confirmar a transmissão da página.'


def make_voice(page,state,duplex):
    from .meeting_continuity import VoiceLink
    return VoiceLink(page,state,duplex)


def open_microphone(page,stage,expected):
    audience(page,stage,expected)
    bot._ensure_mic_on(page)
    page.locator('button[aria-label*="Turn off microphone" i]:visible').first.wait_for(timeout=3000)
    audience(page,stage,expected)


def activate_voice(page,stage,expected,duplex):
    open_microphone(page,stage,expected)
    page.evaluate('__edi.enable(true)' if duplex else '__edi.enable(false,true)')


def local_say(page,stage,expected,message,*,answer=False):
    from .meeting_speech import synthesize
    data=synthesize(message)
    if not data:
        return False
    audience(page,stage,expected)
    if not page.locator('button[aria-label*="Turn off microphone" i]:visible').count():
        return False
    expr='s=>__edi.local(s,true)' if answer else 's=>__edi.local(s)'
    return bool(bot._quiet(page.evaluate,expr,data))


def apply_audio(wake,page,stage,expected,link,online,local,spoken,state):
    command,wake.audio_request=wake.audio_request,None
    if not command:return local
    audience(page,stage,expected)
    if not link:
        wake.chat_only.append('Esta sala não tem voz habilitada.')
    elif command=='retry':
        if online:wake.chat_only.append('O Live já está conectado.')
        elif not link.retry():wake.chat_only.append('Não foi possível adiantar a reconexão agora.')
        else:wake.manual_retry=True
    elif command=='mute':
        # Hard gate first: a Meet button click can fail or be undone by a reconnect.
        page.evaluate('__edi.mute(true)')
        wake.muted=True
        spoken.clear()
        toggled=bot._quiet(bot._mute_local_av,page,keep_mic=False)=='muted'
        state.set(mic_state='muted' if toggled else 'silent')
        wake.chat_only.append('Desativei meu microfone.' if toggled else 'Cortei minha saída de áudio.')
    elif command=='unmute':
        if not online and not local:
            from .meeting_speech import synthesize
            local=bool(synthesize('Teste.'))
        if not online and not local:
            wake.chat_only.append('Sem voz disponível. Mantive a saída fechada.')
            return False
        try:
            open_microphone(page,stage,expected)
            page.evaluate('__edi.mute(false)')
            if online:page.evaluate('__edi.enable(true)' if wake.duplex else '__edi.enable(false,true)')
        except live.Refused:
            raise
        except Exception:
            page.evaluate('__edi.mute(true)')
            wake.muted=True
            state.set(mic_state='silent')
            wake.chat_only.append('Não consegui abrir o microfone.')
        else:
            wake.muted=False
            state.set(mic_state='live' if online else 'local')
            wake.chat_only.append('Reativei meu microfone.')
    return local


def run_room(page,cfg,state,stop,people,voice,*,local_search=False):
    from .meeting_notes import Notes
    from .meeting_jobs import Jobs, configure_executor, list_jobs
    from .meeting_runner import Runner
    duplex=os.environ.get('HERMES_MEET_ROOM_DUPLEX')=='1'
    if duplex and (not voice or people not in (None,2)):
        raise live.Refused('private_duplex_only')
    pair=os.environ.get('HERMES_MEET_OWNER_PAIR')=='1'
    if pair and (people!=2 or not duplex):raise live.Refused('private_duplex_only')
    wake=Wake(duplex=duplex,owner_pair=pair,
              shared=people is None,local_search=local_search)
    wake.session_mode=bool(people is None and local_search and duplex)
    tools=os.environ.get('HERMES_MEET_ROOM_TOOLS','')
    room_tools=tuple(tools.split(',')) if tools else ()
    wake.room_mode=os.environ.get('HERMES_MEET_ROOM_MODE','')
    if wake.room_mode:
        if wake.room_mode not in ('full','web') or not wake.session_mode or room_tools:raise live.Refused('invalid_room_mode')
        wake.room_work=True
    if room_tools:
        from .meeting_config import room_toolsets
        if not wake.session_mode or room_tools!=room_toolsets():raise live.Refused('room_tools_changed')
        wake.room_work=True
    stage=Stage(page,cfg.url)
    if hasattr(stage,'room_mode'):stage.room_mode=wake.room_mode
    expected=admit(page,stage,cfg,state,stop,time.monotonic()+55,people)
    wake.clock=RoomClock(cfg.duration_s,time.monotonic())
    if isinstance(expected,OpenAudience):
        expected.wake=wake
    elif wake.personal:
        wake.pinned_ids=frozenset(expected)
    notice=f'Sou {settings()["assistant"]}, assistente de IA. Com o acordo dos presentes, vou guardar as legendas para uma ata privada. Não gravo áudio. Para interromper, avise o organizador.'
    if duplex:
        notice+=' Envio o áudio da chamada à OpenAI para conversar pelo ChatGPT Live.'
    elif voice:
        notice+=' As respostas aprovadas usam ChatGPT Live.'
    from .meeting_config import live_pool_enabled
    if voice and live_pool_enabled():
        from .meeting_live_pool import LiveRoute
        state._live_route=LiveRoute()
        notice+=' A voz pode reconectar por outra conta OpenAI autorizada.'
    notice+=' Pesquisas públicas e perguntas autorizadas podem usar busca externa e IA.'
    if wake.shared:
        if wake.room_mode:
            notice+=' Qualquer participante pode pedir tarefas. As respostas voltam à sala. Para ver na tela, peça para apresentar.'
            notice+=' Ferramentas do perfil Hermes.' if wake.room_mode=='full' else ' Somente pesquisas na web.'
        elif wake.room_work:
            notice+=f' Qualquer participante pode pedir tarefas por voz ou chat. Comece com “{settings()["assistant"]}” ou “delegue”. Uso as ferramentas autorizadas da sala; os resultados do Hermes ficam privados.'
        else:notice+=' Recebo pedidos por voz e chat. Tarefas autorizadas podem usar a sessão e as ferramentas do Hermes.'
        if wake.room_mode:
            notice+=' Para falar comigo, use meu nome ou continue o assunto.'
            notice+=f' Limite de participação: {cfg.duration_s/60:g} min.' if cfg.duration_s else ' Sem prazo automático.'
        else:notice+=' Confirmo o início das tarefas uma vez e aviso o resultado.'
        if wake.local_search and not wake.room_mode:notice+=' Consultas locais ficam privadas.'
    if wake.owner_pair:
        notice+=' Se a voz cair, diga: responda pelo chat.'
    stage.chat(notice)
    if wake.shared and hasattr(stage,'incoming'):stage.incoming()  # discard pre-existing history
    audience(page,stage,expected)
    notes=Notes(state)
    jobs=None
    armed={}
    if wake.room_mode:runner=Runner(room_mode=wake.room_mode)
    else:runner=Runner(room_tools=room_tools) if room_tools else Runner()
    wake.runner=runner
    release=set()
    last_pending=-100.0
    delivered=None
    last=None
    from contextlib import ExitStack
    stack=ExitStack()
    capture=False
    try:
        gate=stack.enter_context(meeting_portal.Portal()) if wake.room_mode=='full' else None
        try:captions(page,state)
        except Exception:
            if not wake.room_mode:raise
            state.set(caption_error='captions_unavailable',captions_on=False)
        capture=True
        audience(page,stage,expected)
        link=make_voice(page,state,duplex) if voice else None
        online=None
        local=False
        warning=VoiceNotice()
        tip=''
        spoken=[]
        speech_deadline=0
        pending_ack=None
        audio_acks=chat_fallbacks=0
        configure_executor(runner,timeout=None if wake.room_mode else 120)
        jobs=Jobs(state.out_dir)
        busy_state=None
        while not stop['stop'] and time.monotonic()<wake.clock.end:
            if wake.room_mode and wake.clock.warning(time.monotonic()):
                warning_text='Falta até um minuto para minha saída pelo limite de tempo. O organizador pode prorrogar pelo atalho.'
                wake.chat_only.append(warning_text)
                if online and not wake.muted:wake.notices.append(warning_text)
            party=audience(page,stage,expected)
            if link:
                # A new offer silences the virtual microphone. Finish local speech first.
                delayed=local and page.evaluate('__edi.localPlaying()')
                if delayed:
                    ready=False
                else:
                    ready=link.start() if online is None else link.tick()
                if stop['stop'] or time.monotonic()>=wake.clock.end:
                    break
                if online is not ready:
                    busy_state=None
                    audience(page,stage,expected)
                    local=False
                    if ready:
                        if duplex and wake.shared:
                            page.evaluate('([name,strict])=>__edi.turns(name,strict)',[settings()['assistant'],'natural' if wake.room_mode else wake.room_work])
                        if wake.muted:
                            page.evaluate('__edi.enable(true,false)' if duplex else '__edi.enable(false)')
                        else:
                            activate_voice(page,stage,expected,duplex)
                    else:
                        bot._quiet(page.evaluate,'window.__edi?.enable(false)')
                        wake.waiting.clear()
                        wake.bound.clear()
                        tip=' Para permitir respostas públicas no chat da dupla, diga: responda pelo chat.' if wake.owner_pair else ''
                        if wake.shared:
                            from .meeting_speech import synthesize
                            if not wake.muted and synthesize('Teste.'):
                                try:
                                    open_microphone(page,stage,expected)
                                    local=True
                                except live.Refused:
                                    raise
                                except Exception:
                                    audience(page,stage,expected)
                            tip=' Pode me chamar aqui no chat.'
                    online=ready
                    state.set(realtime_ready=ready,mic_state='muted' if wake.muted else 'live' if ready else ('local' if local else 'silent'))
                transport=link.status()
                status=warning.update(ready,transport.get('retry_waiting',False) and not transport.get('probing'))
                if wake.manual_retry and not delayed:
                    wake.manual_retry=False
                    status='O Live voltou.' if ready else 'A reconexão falhou. Continuo sem voz do Live.'
                if status:bot._quiet(stage.chat,status+('' if ready else tip))
                party=audience(page,stage,expected)
            available=bool(bot._quiet(capture_ready,page))
            if not available and not wake.room_mode:raise live.Refused('captions_lost')
            if available!=capture:
                capture=available
                if not available:
                    state.set(caption_error='captions_lost',captions_on=False)
                    wake.chat_only.append('As legendas ficaram indisponíveis. A ata terá uma lacuna; continuo na chamada.')
                else:
                    state.set(captions_on=True)
                    wake.chat_only.append('As legendas voltaram. Retomei a transcrição.')
            wake.offline=not online
            wake.live_dialogue=bool(online and duplex and wake.shared and not wake.muted)
            rows=page.evaluate('window.__hermesMeetDrain()') if capture else []
            if wake.room_mode=='full' and not wake.leave:
                audience(page,stage,expected)
                chat_requests(stage,wake,jobs,state.out_dir,armed,release,expected)
            if rows and not wake.leave:
                audience(page,stage,expected)
                route(caption_requests(notes,rows),jobs,state.out_dir,armed,release,wake)
            if not wake.leave and wake.room_mode!='full':
                if wake.shared and not rows:audience(page,stage,expected)
                chat_requests(stage,wake,jobs,state.out_dir,armed,release,expected)
            if wake.leave:
                stop['stop']=True
                break
            local=apply_audio(wake,page,stage,expected,link,online,local,spoken,state)
            if wake.interrupt:
                pending_ack=None
                spoken.clear()
                wake.notices.clear()
                if online or local:page.evaluate('__edi.interrupt()')
                wake.interrupt=False
            if duplex and online:
                wake.receive(page.evaluate('__edi.drain()'),jobs,time.monotonic(),state.out_dir,release)
                if wake.leave:
                    stop['stop']=True
                    break
                if wake.audio_request:local=apply_audio(wake,page,stage,expected,link,online,local,spoken,state)
            events=jobs.poll()
            if events:
                last={k:events[-1].get(k) for k in ('id','status')}
            responses=wake.responses(events,time.monotonic())
            if wake.room_mode=='full':
                if wake.stopping:
                    spoken[:]=[s for s in spoken if len(s)<3 or s[2]['id'] not in wake.cancelled]
                portal_step(wake,gate,stage)
                if wake.leave:
                    stop['stop']=True
                    break
                responses.extend(advance_display(wake,page,stage,expected))
            if wake.room_mode and online and duplex:
                busy=bool(wake.room_ids-wake.room_done-wake.room_failed-wake.failed_screens-wake.cancelled)
                if busy!=busy_state:
                    page.evaluate('on=>__edi.working(on)',busy)
                    busy_state=busy
            if wake.starts:
                if online and not wake.muted:
                    spoken.extend((text,True) for text in wake.starts)
                else:wake.chat_only.extend(wake.starts)
                wake.starts.clear()
            if wake.quiet and online and duplex:
                page.evaluate('__edi.quiet()')
                wake.quiet=False
            if pending_ack:
                ack,before,deadline=pending_ack
                if online and page.evaluate('__edi.voiceCount()')>before:
                    audio_acks+=1
                    pending_ack=None
                elif not online or wake.muted or (not wake.room_mode and not page.evaluate('__edi.playingAllowed()')) or time.monotonic()>=deadline:
                    if online and not wake.room_mode and time.monotonic()>=deadline:page.evaluate('__edi.quiet()')
                    wake.chat_only.append(ack)
                    chat_fallbacks+=1
                    pending_ack=None
            while wake.navigation:
                pages,index=wake.navigation.pop(0)
                if not room_board(wake,page,stage,expected,pages,index):
                    wake.notices.append('Não consegui confirmar a apresentação da página.')
            while wake.chat_only:
                audience(page,stage,expected)
                if bot._quiet(stage.chat,wake.chat_only.pop(0)):wake.chat_sent+=1
            while wake.notices:
                audience(page,stage,expected)
                update=wake.notices.pop(0)
                if wake.shared and online and duplex and not wake.muted:
                    spoken.append((update,False))
                elif online and not wake.muted:
                    bot._quiet(page.evaluate,'s=>__edi.say(s)',update)
                elif wake.owner_pair or wake.shared:
                    if local and not wake.muted:
                        local_say(page,stage,expected,update)
                    bot._quiet(stage.chat,update)
            if wake.room_mode:
                spoken[:]=[item for item in spoken if len(item)<3 or not wake.skip_delivery(item[2]['id'])]
                wake.chat_delivery[:]=[item for item in wake.chat_delivery if not wake.skip_delivery(item[0]['id'])]
            if wake.chat_delivery:
                delivery,parts,left=wake.chat_delivery.pop(0)
                audience(page,stage,expected)
                observed=bool(bot._quiet(stage.chat,next(parts)))
                if observed:wake.chat_sent+=1
                if observed and left>1:wake.chat_delivery.insert(0,(delivery,parts,left-1))
                else:
                    delivery['chatObserved']=observed
                    (wake.chat_observed if observed else wake.chat_failed).add(delivery['id'])
                    atomic_json_write(state.out_dir/f"receipt-{delivery['id']}-share.json",dict(action='share',**delivery))
            for event in responses:
                ident=event['id']
                if wake.skip_delivery(ident):
                    release.discard(ident)
                    atomic_json_write(state.out_dir/f'receipt-{ident}-share.json',dict(action='share',id=ident,suppressed='dismissed' if ident in wake.dismissed else 'superseded'))
                    continue
                if wake.obsolete(ident):
                    wake.targets.pop(ident,None);wake.boards.discard(ident)
                share=ident in release and event['status']=='completed'
                record=next((r for r in list_jobs(state.out_dir) if r['id']==ident),{}) if event['status']=='completed' else {}
                if ident in wake.cancelled:
                    # Stop sharing is not a cancellation of the analysis.
                    wake.targets.pop(ident,None)
                    wake.boards.discard(ident)
                    wake.presentation_jobs.discard(ident)
                if 'display_ok' not in event and record.get('result',{}).get('origin')=='session':wake.session_turns+=1
                message=announcement(event,record,share)
                shared_job=bool(wake.room_mode and ident in wake.room_ids)
                if shared_job and ident in wake.targets:
                    kind=wake.targets[ident]
                    detail=wake.display_receipts.get(ident,{})
                    error=detail.get('error') or ''
                    answer=room_answer(record.get('result',{}))
                    if ident in wake.presentation_jobs:
                        event['display_ok']=ident not in wake.failed_screens and bool(wake.display_kind)
                    if share and not error and 'display_ok' not in event and (not targets.refusal(answer) or ident in wake.documents):
                        spec,error=display_spec(wake,kind,record)
                        if spec:
                            wake.room_done.discard(ident)
                            wake.displays.append((ident,spec))
                            continue
                    shown=share and event.get('display_ok') is True
                    if shown:wake.room_done.add(ident)
                    else:wake.failed_screens.add(ident)
                    last=dict(id=ident,status='presenting' if shown else 'presentation_failed')
                    atomic_json_write(state.out_dir/f'receipt-{ident}.json',dict(action='display',id=ident,kind=kind,ok=shown,error=error or ('' if shown else 'not_verified'),evidence=detail.get('evidence'),stats=detail.get('stats')))
                    message=dialog.feedback(kind,shown,error,answer)
                    if shown and wake.last_link and wake.last_link[2]==ident:
                        from urllib.parse import urlsplit
                        message=f"Abri o link do chat na apresentação: {urlsplit(wake.last_link[0]).hostname}."
                elif shared_job and share and ident not in wake.screens:
                    from .meeting_config import result_pages
                    answer=room_answer(record.get('result',{}))
                    message=chat_summary(answer) or 'Não recebi uma resposta utilizável para este pedido.'
                    pages=[] if targets.refusal(answer) else result_pages(answer)
                    wake.latest_pages=pages
                    if ident in wake.boards:
                        shown=bool(pages and room_board(wake,page,stage,expected,pages,0))
                        atomic_json_write(state.out_dir/f'receipt-{ident}.json',dict(action='show',id=ident,ok=shown,pages=len(pages)))
                        if not shown:
                            wake.failed_screens.add(ident)
                            last={'id':ident,'status':'presentation_failed'}
                            message='Não consegui confirmar a apresentação.' if not pages else 'Não consegui confirmar a apresentação. '+message
                if ident in wake.screens:
                    wake.screens.discard(ident)
                    result=dict(record.get('result',{}),png=jobs.frame(ident))
                    shown,message=show_public(page,stage,expected,result)
                    atomic_json_write(state.out_dir/f'receipt-{ident}.json',dict(action='png',id=ident,ok=shown))
                    if not shown:
                        wake.failed_screens.add(ident)
                        last={'id':ident,'status':'presentation_failed'}
                question=None
                if event['status']=='pending':
                    question=wake.question(ident,time.monotonic())
                    if question:
                        message=question
                    elif not duplex and time.monotonic()-last_pending<30:
                        continue
                    elif not duplex:
                        message=('Preciso que você confirme o pedido com uma instrução direta.' if wake.owner_endpoint
                                 else 'Não consegui verificar a autoria. Não executei o pedido.')
                    last_pending=time.monotonic()
                if shared_job and message:
                    audience(page,stage,expected)
                    posted=bool(wake.chat_posts.get(ident))
                    chunks=[] if posted else chat_chunks(message)
                    observed=bool(chunks and bot._quiet(stage.chat,chunks[0]))
                    if observed:wake.chat_sent+=1
                    observed=observed or posted
                    delivered=dict(id=ident,contextSent=False,chatObserved=observed and len(chunks)<=1,speechQueued=False)
                    if observed and len(chunks)>1:
                        wake.chat_delivery.append((delivered,iter(chunks[1:]),len(chunks)-1))
                    else:(wake.chat_observed if observed else wake.chat_failed).add(ident)
                    if not wake.muted and (ident not in wake.text_answers or not observed):
                        speech=spoken_summary(message)
                        if online:
                            delivered['speechQueued']=True
                            spoken.append((speech,False,delivered))
                        elif local:
                            import textwrap
                            for piece in textwrap.wrap(speech,width=240,break_on_hyphens=False):
                                spoken.append((piece,False,delivered))
                    atomic_json_write(state.out_dir/f'receipt-{ident}-share.json',dict(action='share',**delivered))
                    release.discard(ident)
                    wake.text_answers.discard(ident)
                    continue
                if message and ident in wake.text_answers:
                    audience(page,stage,expected)
                    observed=bool(bot._quiet(stage.chat,message))
                    if observed:wake.chat_sent+=1
                    if ident in wake.room_ids:
                        (wake.chat_observed if observed else wake.chat_failed).add(ident)
                    atomic_json_write(state.out_dir/f'receipt-{ident}-chat.json',
                                      dict(action='chat',id=ident,chatObserved=observed))
                    release.discard(ident)
                    wake.voice_only.discard(ident)
                    wake.text_answers.discard(ident)
                    continue
                if message and (online or share or wake.shared):
                    audience(page,stage,expected)
                    delivered={'id':ident,'contextSent':False,'chatObserved':False}
                    if local and not wake.muted and (share or event['status']!='pending' or question):
                        delivered['localVoice']=local_say(page,stage,expected,message)
                    if online and duplex and wake.shared and not wake.muted:
                        spoken.append((message,False))
                        delivered['speechQueued']=True
                    elif online and not wake.muted:
                        native=wake.bound.get(ident)
                        speech=message.split(' https://')[0]
                        delivered['native']=bool(native)
                        try:
                            if native:
                                page.evaluate('([id,s])=>__edi.reply(id,s)',[native,speech])
                            else:
                                page.evaluate('s=>__edi.say(s)',speech)
                            delivered['contextSent']=True
                        except Exception:
                            # The link can close between the health check and this event.
                            audience(page,stage,expected)
                    if wake.shared and not share and (not online or wake.muted):
                        delivered['chatObserved']=bool(bot._quiet(stage.chat,message))
                    if share:
                        if chat_permitted(delivered['contextSent'],share,ident in wake.voice_only,wake.owner_pair or wake.shared,wake.chat_fallback):
                            delivered['chatObserved']=bool(bot._quiet(stage.chat,message))
                        release.discard(ident)
                        wake.voice_only.discard(ident)
                        atomic_json_write(state.out_dir/f"receipt-{time.time_ns()}-share.json",dict(action='share',**delivered))
            if (spoken and not pending_ack and not wake.muted and not page.evaluate('__edi.localPlaying()') and
                    (not online or (not page.evaluate('__edi.busy()') and time.monotonic()>=speech_deadline if wake.room_mode
                                    else time.monotonic()>=speech_deadline or not page.evaluate('__edi.playingAllowed()')))):
                audience(page,stage,expected)
                message,is_start,*job=spoken.pop(0)
                if online and not wake.room_mode:page.evaluate('__edi.quiet()')
                played=local and not online and local_say(page,stage,expected,message)
                if played and job:
                    receipt=job[0]
                    receipt['localVoice']=True
                    atomic_json_write(state.out_dir/f"receipt-{receipt['id']}-share.json",dict(action='share',**receipt))
                if not played:
                    # Keep the same Live voice for results. Only synthesize offline.
                    if online:
                        speech_deadline=time.monotonic()+(0.8 if wake.room_mode else 25)
                        try:
                            if is_start:
                                baseline=page.evaluate('s=>__edi.acknowledge(s)',message)
                                pending_ack=(message,baseline,time.monotonic()+5)
                            elif job:
                                receipt=job[0]
                                native=wake.bound.get(receipt['id'])
                                if native:page.evaluate('([id,s])=>__edi.reply(id,s)',[native,message])
                                else:page.evaluate('s=>__edi.say(s)',message)
                                receipt.update(contextSent=True,native=bool(native),speechQueued=False)
                                atomic_json_write(state.out_dir/f"receipt-{receipt['id']}-share.json",dict(action='share',**receipt))
                            else:page.evaluate('s=>__edi.say(s)',message.split(' https://')[0])
                        except Exception:
                            audience(page,stage,expected)
                            if not job or not job[0]['chatObserved']:bot._quiet(stage.chat,message)
                    elif not job or not job[0]['chatObserved']:
                        bot._quiet(stage.chat,message)
            cmd=take(state.out_dir)
            if cmd:
                receipt={'action':cmd['action'],'id':cmd['id']}
                try:
                    receipt.update(dispatch(cmd,page,stage,expected,state,jobs,armed,release,wake),ok=True)
                except live.Refused:
                    raise
                except Exception as exc:
                    if cmd['action'] in ('show','png','hide'):
                        stage.stop()
                    receipt.update(ok=False,error=type(exc).__name__)
                atomic_json_write(state.out_dir/f"receipt-{cmd['id']}.json",receipt)
            if cmd:
                if wake.leave:
                    stop['stop']=True
                    break
                local=apply_audio(wake,page,stage,expected,link,online,local,spoken,state)
                party=audience(page,stage,expected)
            info={'phase':'room','accountVerified':True,'notice':True,'count':party['count'],'dynamic':people is None,'personalVoice':wake.personal,
                  'chatReady':getattr(stage,'chat_ready',False),'chatReceived':wake.chat_rows,
                  'controlChatSent':wake.chat_sent,'endpointRows':wake.endpoint_rows,'muted':wake.muted,
                  'structuredRows':wake.structured_rows,'issuedJobs':len(wake.issued),
                  'startConfirmations':wake.ack_count,'unmatchedDelegations':wake.unmatched,
                  'startAudioDetected':audio_acks,'startChatFallbacks':chat_fallbacks,
                  'stage':stage.stats(),'armed':len(armed),'lastJob':last,'delivery':delivered}
            if voice:
                info['ownerBound']=bool(wake.owner_pair or wake.owner_endpoint)
                info['duplex']=duplex
                info['linkedRequests']=len(wake.bound)
                info['continuity']=link.status()
                info['localVoice']=local
                if online or local:
                    info['voice']=page.evaluate('__edi.stats()')
            info['roomWork']=wake.room_work
            remaining=wake.clock.remaining(time.monotonic())
            info['remainingSeconds']=int(remaining) if remaining is not None else None
            info['roomMode']=wake.room_mode
            info['roomJobs']=wake.work_stats()
            info['sessionMode']=wake.session_mode
            info['sessionTurns']=wake.session_turns
            info['workModel']=runner.model or 'profile'
            info['workEffort']='profile' if wake.room_mode=='full' else 'high'
            info['publicChatFallback']=wake.chat_fallback
            state.set(edi=info)
            page.wait_for_timeout(380)
        state.set(leave_reason='requested' if stop['stop'] else 'duration_expired')
        audience(page,stage,expected)
        if capture:notes.ingest(note_rows(page.evaluate('window.__hermesMeetDrain(true)')))
    except Exception:
        state.set(caption_error='interrupted')
        raise
    finally:
        if wake.leave or stop['stop']:bot._quiet(live.leave_room,page,state)
        stack.close()
        release_presentation(wake)
        if duplex:
            bot._quiet(page.evaluate,'window.__edi?.enable(false)')
        close_window(wake,stage)
        bot._quiet(stage.stop)
        if voice:
            bot._quiet(page.evaluate,'window.__edi?.close()')
        try:
            notes.close()
        finally:
            configure_executor(None)
            if jobs is not None and wake.room_mode:
                state.room_drain=jobs.finish_room(runner)
            else:
                runner.close()
                if jobs is not None:jobs.close()
