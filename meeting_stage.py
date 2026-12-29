"""Operator-approved Meet messages and virtual screen. No desktop capture."""
import re
import time
from pathlib import Path
from urllib.parse import urlsplit

SCRIPT = Path(__file__).with_suffix('.js')
CHAT = re.compile('chat with everyone|in-call messages|open chat|chat messages|mensagens na chamada|chat com todos|abrir (?:o )?chat|conversar com todos', re.I)
BOX = ','.join(f'{tag}[aria-label="{label}" i]' for tag in ('textarea','[contenteditable=true]')
               for label in ('Send a message','Enviar uma mensagem','Enviar mensagem','Envie uma mensagem'))


class Stage:
    def __init__(self, page, url):
        self.page, self.url = page, url
        self.chat_ready=False
        self._sent=[]
        self.pending_links=[]
        self.direct_chat=False
        self.room_mode=''
        self._display=None
        self._display_result=None
        self._display_started=False
        self._display_before=None
        self._display_frame=None
        self._display_kind=None
        self._display_reported=False
        self._ui_since=self._lost_since=None
        self._initial_frames=None
        self.evidence=None

    def guard(self):
        if urlsplit(self.page.url)._replace(query='', fragment='').geturl() != self.url:
            self.stop()
            raise RuntimeError('room_changed')

    def incoming(self):
        """Only new messages after mounting the chat. Never use caption/roster ancestors."""
        from .meeting_config import settings
        self.guard()
        self.chat_ready=False
        try:
            rows=self.page.evaluate(r"""([selector,assistant,direct,room])=>{
              const box=[...document.querySelectorAll(selector)].find(x=>x.getClientRects().length);
              let panel=box?.closest('section,aside,[role=complementary],[role=dialog],[aria-label="In-call messages" i],[aria-label="Mensagens na chamada" i]');
              // Some builds use only divs. Stop before the Meet toolbar or the page root.
              for(let n=box?.parentElement;!panel&&n&&n!==document.body;n=n.parentElement){
                if(n.querySelector('button[aria-label*="Leave call" i],video'))break;
                if(n.querySelector('[role=log],[data-message-id],.oIy2qc,.GDwe'))panel=n;
              }
              const feed=panel?.querySelector('[role=log],[role=list]')||panel;
              if(!feed){delete window.__meetInbox;return null;}
              const prior=window.__meetInbox, fresh=prior?.feed!==feed;
              // Collect references only. A link (including an anchor whose label
              // hides the URL) is never a command. Ignore pre-admission history.
              const refs=[], counts=new Map();
              if(room){
                const previous=window.__roomLinks;
                const walker=document.createTreeWalker(feed,NodeFilter.SHOW_TEXT);
                for(let node;node=walker.nextNode();){
                  const el=node.parentElement;
                  if(!el || !el.getClientRects().length || el.closest('textarea,[contenteditable=true],script,style,button,[data-is-self=true]'))continue;
                  const row=el.closest('[data-message-id],[data-sender-name],[role=listitem]');
                  const name=row?.dataset.senderName?.trim().toLowerCase()||'';
                  if(name==='you'||name==='você'||name===assistant.toLowerCase()||name.startsWith(assistant.toLowerCase()+' '))continue;
                  const anchor=el.closest('a[href]');
                  const urls=node.data.match(/https?:\/\/[^\s<>"']+/ig)||[];
                  if(!urls.length && anchor && /^https?:\/\//i.test(anchor.href))urls.push(anchor.href);
                  for(const url of urls){
                    const k=(row?.dataset.messageId||'')+'\n'+url;
                    const n=(counts.get(k)||0)+1; counts.set(k,n);
                    if(previous && n>(previous.get(k)||0))refs.push(url);
                  }
                }
                window.__roomLinks=counts;
              }
              const seen=prior?.seen||new Set(), nodes=prior?.nodes||new WeakSet();
              const items=[...feed.querySelectorAll('[data-message-id],[role=listitem],.oIy2qc,.GDwe')]
                .filter(e=>!e.closest('[contenteditable=true],textarea') && e.getClientRects().length &&
                  (e.hasAttribute('data-message-id')||(!e.closest('[data-message-id]')&&!e.querySelector('[data-message-id]')&&
                    !e.parentElement.closest('[role=listitem],.oIy2qc,.GDwe'))));
              const known=e=>nodes.has(e)||(e.dataset.messageId&&seen.has(e.dataset.messageId));
              const tail=items.findLastIndex(known), rows=[];
              const names=assistant.toLowerCase()==='edi'?['edi','ed','edy','edge','édi']:[assistant.toLowerCase()];
              const addressed=s=>{
                const body=s.toLowerCase().replace(/^@/,'').replace(/^(?:oi|olá|ola|ei|hey)[, ]+/,'');
                return names.some(n=>body.startsWith(n)&&/[\s,:!?.-]/.test(body.charAt(n.length)));
              };
              for(const [i,e] of items.entries()){
                if(!room && rows.length>=12)break;
                const {messageId:id,senderName:name='',participantId:ep='',isSelf}=e.dataset;
                if(known(e))continue;
                const body=e.querySelector('[data-message-text],.oIy2qc,.GDwe')||e;
                const text=body.innerText?.trim()||'';
                if(!text)continue;
                nodes.add(e);if(id)seen.add(id);
                if(fresh || i<=tail || (prior.count && tail<0) || isSelf==='true' ||
                   /^(you|você)$/i.test(name.trim()) || name.toLowerCase()===assistant.toLowerCase() ||
                   (!room && (text.length>2000 || /[\r\n]/.test(text))) ||
                   (!direct && !/^(?:delegue|delega|delegar|encaminhe|repasse)\b/i.test(text) && !/^diga teste[.!?]?$/i.test(text) && !addressed(text)))continue;
                const item=[name,text,id&&body!==e&&ep?ep:null];
                if(!name && id && body!==e && isSelf==='false')item.push(true);
                rows.push(item);
              }
              window.__meetInbox={feed,seen,nodes,count:items.length};
              return room ? {rows,refs} : rows;
            }""",[BOX,settings()['assistant'],self.direct_chat,bool(self.room_mode)])
            if isinstance(rows,dict):
                self.pending_links.extend(x for x in rows['refs'] if not any(x in msg for msg in self._sent))
                rows=rows['rows']
        except Exception:
            return []
        self.chat_ready=isinstance(rows,list)
        return [row for row in rows or [] if row[1] not in self._sent] if self.chat_ready else []

    def chat(self, text):
        self.guard()
        if not text.strip() or len(text)>900 or any(ord(c)<32 for c in text):
            raise ValueError('one_short_message_required')
        p=self.page
        box=p.locator(BOX).first
        if not box.is_visible():
            p.get_by_role('button',name=CHAT).first.click(timeout=2200)
        box.wait_for(state='visible',timeout=3200)
        if box.evaluate("e=>!!(e.value||e.innerText||'').trim()"):
            raise RuntimeError('unsent_draft')
        # Confirm a new message node, not the input or another participant's prior link.
        count=r"""s=>[...document.querySelectorAll('div,span,p,[role=log]')].filter(e=>
          e.getClientRects().length&&!e.closest('[contenteditable=true]')&&e.innerText?.trim()===s&&
          ![...e.children].some(x=>x.tagName!=='A'&&x.innerText?.trim()===s)).length"""
        before=p.evaluate(count,text)
        box.fill(text,timeout=1800)
        self.guard()
        self._sent=self._sent[-49:]+[text.strip()]
        box.press('Enter',timeout=1800)
        p.wait_for_function('([s,n])=>('+count+')(s)>n',arg=[text,before],timeout=4000)
        return True

    def start_display(self, spec):
        """Start a controlled source without waiting for navigation or encoding."""
        self.guard()
        from .meeting_display import DisplayTransport
        kind=spec.get('kind') if isinstance(spec,dict) else None
        self._ui_since=self._lost_since=None
        self._initial_frames=None
        self.evidence=None
        if kind=='scroll' and self._display and self._display.kind in ('web','scroll','document'):
            self._display.scroll(spec.get('delta'))
            self._display_kind='scroll'
            self._display_before=None
            self._display_reported=False
            self._display_started=False
            return
        if (kind=='host' or spec.get('managed')) and self.room_mode!='full':raise ValueError('full_only')
        if kind in ('web','document','host'):
            if self.room_mode=='full':self.page.evaluate('window.__meetingStage.enableFull()')
            # Keep the outgoing Meet stream. Swap inputs without a new chooser.
            if (self._display and self._display.kind=='web' and kind=='web'
                    and not spec.get('managed') and not self._display.spec.get('managed')):
                self._display.motion=self.tab_action(dict(action='open',url=spec.get('url')))
                self._display_kind='web';self._display_before=None
                self._display_reported=self._display_started=False
                return
            if self._display:
                self.page.evaluate('window.__meetingStage.clearSource()')
                self._display.stop()
            self._display=None
        else:self.stop()
        if kind=='window':
            import os
            self._display_kind='window'
            if not (os.environ.get('DISPLAY') or os.environ.get('WAYLAND_DISPLAY') or os.name=='nt'):
                self._display_result=dict(ok=False,kind=kind,error='window_picker_required')
                return
            self._display_before=None
            self._display_reported=False
            self.page.evaluate('window.__meetingStage.armWindow()')
            self._display_started=True
            try:self.page.get_by_role('button',name=re.compile('^(Share screen|Present now)$',re.I)).click(timeout=1200)
            except Exception:pass
            return
        self._display=DisplayTransport(spec)
        self._display_kind=kind if kind in ('web','document','host') else 'web'
        self._display_started=False
        self._display_result=None
        self._display_reported=False
        self._display_before=None
        self._display.start()

    def tab_action(self, spec):
        """Enqueue a browser action and return its Future without blocking the room loop."""
        source=self._display
        if not source:
            from concurrent.futures import Future
            future=Future();future.set_result({'ok':False,'error':'work_tab_unavailable'});return future
        return source.tab_action(spec)

    def _confirmed(self,stats):
        # Meet may transform or clone a track, making sender.getStats opaque.
        # Distinguish the UI + advancing local frames from measured outbound RTP.
        if not stats.get('active') or not stats.get('onAir'):
            self._ui_since=None
            return False
        if stats.get('encoded',0)>(self._display_before or 0):
            self.evidence='outbound_rtp'
            return True
        if stats.get('videoTracks'):return False
        if self._ui_since is None:
            self._ui_since=time.monotonic();self._initial_frames=stats.get('frames',0)
        if time.monotonic()-self._ui_since>=.45 and stats.get('frames',0)>self._initial_frames:
            self.evidence='meet_ui'
            return True
        return False

    def poll_display(self):
        """Return None while pending; emit each final result exactly once."""
        self.guard()
        if self._display_result is not None:
            result,self._display_result=self._display_result,None
            return result
        source=self._display
        if not source and self._display_kind=='window' and not self._display_reported:
            if self.page.evaluate('window.__meetingStage?.windowFailure===true'):
                return self._finish_display(False,'cancelled')
            stats=self.stats()
            if self._display_before is None:
                self._display_before=stats.get('encoded',0)
                return None
            if stats.get('active') and stats.get('encoded',0)>self._display_before and stats.get('onAir'):
                return self._finish_display(True,None)
            return None
        if not source or self._display_reported:
            raw=None
            if source and self._display_reported:
                try: raw=source.frames.get_nowait()
                except Exception: raw=None
            if raw:
                try:self._render_frame(raw)
                except Exception:return self._finish_display(False,'display_failed')
            return None
        if source.error:
            return self._finish_display(False,source.error)
        if source.kind=='web':
            if source.done.is_set():return self._finish_display(False,'source_lost')
            if not source.offer:return None
            if not source.answer:
                source.answer=self.page.evaluate('offer=>window.__meetingStage.acceptTab(offer)',source.offer)
                return None
            if source.motion:
                if not source.motion.done():return None
                if not source.motion.result().get('ok'):return self._finish_display(False,'scroll_failed')
                source.motion=None
            if not self._display_started:
                if not source.linked:return None
                stats=self.stats()
                if not self.page.evaluate('window.__meetingStage.readyTab()'):return None
                if not stats.get('active'):
                    self.page.get_by_role('button',name=re.compile('^(Share screen|Present now)$',re.I)).click(timeout=2300)
                self._display_before=stats.get('encoded',0)
                self._display_started=True
            stats=self.stats()
            if self._confirmed(stats):return self._finish_display(True,None)
            return None
        if self._display_before is None:
            self._display_before=self.stats().get('encoded',0)
        if not self._display_started:
            try: raw=source.frames.get_nowait()
            except Exception:
                if source.done.is_set():return self._finish_display(False,source.error or 'display_failed')
                return None
            try:self._render_frame(raw)
            except Exception:return self._finish_display(False,'display_failed')
            self._display_before=self.stats().get('encoded',0)
            if not self.stats().get('active'):
                self.page.get_by_role('button',name=re.compile('^(Share screen|Present now)$',re.I)).click(timeout=1200)
            self._display_started=True
        else:
            try: raw=source.frames.get_nowait()
            except Exception: raw=None
            if raw:
                try:self._render_frame(raw)
                except Exception:return self._finish_display(False,'display_failed')
        if self._display_kind=='window':
            failed=self.page.evaluate('window.__meetingStage?.windowFailure===true')
            if failed:return self._finish_display(False,'cancelled')
        stats=self.stats()
        if self._confirmed(stats):return self._finish_display(True,None)
        if source.done.is_set() and source.error:
            return self._finish_display(False,source.error)
        return None

    def maintain_display(self):
        # A successful receipt must not turn the stream into a still image.
        import time
        source=self._display
        if not source:return
        if source.error or (source.kind in ('web','host') and source.done.is_set()):
            raise RuntimeError('source_lost')
        if self.poll_display() is not None:raise RuntimeError('frame_failed')
        stats=self.stats()
        if stats.get('active') and stats.get('onAir'):
            self._lost_since=None
        elif self._lost_since is None:self._lost_since=time.monotonic()
        elif time.monotonic()-self._lost_since>=3:raise RuntimeError('sender_lost')

    def _render_frame(self, raw):
        import base64
        self.page.evaluate('p=>window.__meetingStage.renderFrame(p)',base64.b64encode(raw).decode('ascii'))

    def _finish_display(self, ok, error):
        result={'ok':bool(ok),'kind':self._display_kind or 'web','error':error}
        self._display_reported=True
        if not ok and self._display: self._display.stop()
        return result

    def stats(self):
        return self.page.evaluate('window.__meetingStage.stats()')

    def show(self, text, png=None):
        self.guard()
        if not png and (not text.strip() or len(text)>700):
            raise ValueError('short_slide_required')
        if not self.page.evaluate('!!window.__meetingStage'):
            raise RuntimeError('virtual_display_missing')
        if self._display:
            self._display.stop()
            self._display=None
        active=self.stats()['active']
        try:
            self.page.evaluate('x=>window.__meetingStage.render(x)',{'text':text,'png':png})
            if not active:
                self.guard()
                self.page.get_by_role('button',name=re.compile('^(Share screen|Present now)$',re.I)).click(timeout=2300)
                self.page.wait_for_function('async()=> (await __meetingStage.stats()).active',timeout=4500)
            return self.stats()
        except Exception:
            self.stop()
            raise

    def stop(self):
        self._display_result=None
        source,self._display=self._display,None
        if source: source.stop()
        self._display_reported=True
        try:
            if self.page.evaluate('!!window.__meetingStage'): self.page.evaluate('window.__meetingStage?.stop()')
        except Exception: pass
