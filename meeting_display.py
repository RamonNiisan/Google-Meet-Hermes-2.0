"""Isolated, consented screen-source transport for the Meet canvas."""
from __future__ import annotations

import base64
from pathlib import Path
import secrets
import concurrent.futures
import ipaddress
import queue
import re
import socket
import os
from contextlib import closing
import threading
import time
from urllib.parse import urlsplit

ERRORS = {'invalid_spec', 'url_not_allowed', 'display_failed', 'cancelled', 'window_picker_required'}


def _public_url(value):
    try:
        u = urlsplit(value)
        if (u.scheme.lower() not in ('http','https','ws','wss') or not u.hostname or u.username is not None
                or u.port == 0 or '\\' in value):
            return False
        if re.search(r'(?i)[?&#;](?:access_token|refresh_token|id_token|token|password|secret|api[_-]?key|signature|x-amz-signature)=',value):
            return False
        host = u.hostname.rstrip('.').lower()
        if host in ('localhost',) or '.' not in host or host.endswith(('.local', '.internal')):
            return False
        try:
            addr = ipaddress.ip_address(host)
            return addr.is_global
        except ValueError:
            return all(ipaddress.ip_address(x[4][0]).is_global
                       for x in socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM))
    except (ValueError, OSError):
        return False


def managed_path():
    # Only Hermes' own work profile. Never the call identity, system profile or a snapshot.
    from browser.desktop_profile import profile_dir
    from hermes_constants import get_hermes_home
    from .meeting_config import personal_browser_enabled
    if not personal_browser_enabled():raise ValueError('profile_disabled')
    home=Path(get_hermes_home()).resolve()
    root=home/'bot-desktop';path=Path(profile_dir())
    selected=os.environ.get('MEET_WORK_CHROME_PROFILE','Default')
    if (path.parent!=root or path.name.casefold() in ('edi-google','xdg') or path.resolve()!=path
            or not _valid_profile_name(selected) or not (path/selected).is_dir()
            or (path/selected).is_symlink()):
        raise ValueError('profile_unavailable')
    if hasattr(os,'getuid') and (path.stat().st_uid!=os.getuid() or path.stat().st_mode & 0o022):
        raise ValueError('profile_unavailable')
    return path


def _valid_profile_name(name):
    return (isinstance(name,str) and bool(name) and name not in ('.','..')
            and '/' not in name and chr(92) not in name and chr(0) not in name)


def managed_profile_directory():
    """Return the configured Chrome profile directory inside Hermes' isolated work profile."""
    root=managed_path()
    name=os.environ.get('MEET_WORK_CHROME_PROFILE','Default')
    candidate=root/name
    if (not _valid_profile_name(name) or candidate.parent!=root or not candidate.is_dir()
            or candidate.is_symlink() or candidate.resolve().parent!=root.resolve()):
        raise ValueError('profile_unavailable')
    return candidate


def account_matches(page,expected):
    # Compare a signed-in identity in the page UI, not mentions in the page body.
    # Never return identifiers, cookie data or storage to the room.
    if not expected or not expected.strip():return False
    return page.evaluate("""account=>{
      const id=account.trim().toLowerCase();
      if(location.hostname==='github.com')return document.querySelector('meta[name=user-login]')?.content.toLowerCase()===id;
      const buttons=[...document.querySelectorAll('button[aria-label],a[aria-label],[role=button][aria-label]')];
      return buttons.some(b=>{
        const label=b.ariaLabel?.trim().toLowerCase()||'';
        if(!b.getClientRects().length)return false;
        if(location.hostname==='www.google.com' || location.hostname==='google.com'){
          if(b.origin!=='https://accounts.google.com' || b.pathname!=='/SignOutOptions')return false;
          const identity=label.split('(').pop().split(')')[0];
          return (label.startsWith('conta do google:') || label.startsWith('google account:')) &&
            label.includes('('+id+')') && identity===id && id.includes('@');
        }
        return (label===id ||
          (/account|conta|perfil|profile/.test(label) && label.endsWith('('+id+')')));
      });
    }""",expected)


class DisplayTransport:
    """Worker owns a fresh Playwright context; the caller only drains frames."""
    def __init__(self, spec):
        self.spec = dict(spec) if isinstance(spec, dict) else {}
        self.kind = self.spec.get('kind') if self.spec.get('kind') in ('web', 'document', 'window', 'scroll', 'host') else 'web'
        self.origin=self.kind;self.excluded=set();self.verified=False
        self.frames = queue.Queue(maxsize=1)
        self.done = threading.Event()
        self.cancel = threading.Event()
        self.error = None
        self.thread = None
        self.page = None
        self.context = None
        self.browser = None
        self._scroll_index=0
        self._document_pages=[]
        self.commands=queue.Queue()
        self._lock=threading.Lock()
        self.offer=None
        self.answer=None
        self.linked=False
        self.motion=None
        self.controller=None
        self.label='MeetWork-'+secrets.token_hex(16)
        self.updated=time.monotonic()

    def start(self):
        if self.kind == 'web' and not isinstance(self.spec.get('url'),str):
            self.error = 'url_not_allowed'
            self.done.set()
            return
        if self.kind == 'document':
            pages = self.spec.get('pages')
            try:
                if not pages: raise ValueError
                self._document_pages=pages
                self._document_frame()
            except Exception:
                self.error = 'invalid_spec'
            self.done.set(); return
        if self.kind=='host':
            self.thread=threading.Thread(target=self._host_worker,name='meet-host',daemon=True)
            self.thread.start();return
        if self.kind == 'window':
            self.error = 'window_picker_required'
            self.done.set(); return
        if self.kind == 'scroll':
            self.error = 'invalid_spec'; self.done.set(); return
        self.thread = threading.Thread(target=self._web_worker, name='meet-display-web', daemon=True)
        self.thread.start()

    def _document_frame(self):
        raw=base64.b64decode(self._document_pages[self._scroll_index],validate=True)
        if (len(raw)<24 or not raw.startswith(b'\x89PNG\r\n\x1a\n') or raw[12:16]!=b'IHDR'
                or not int.from_bytes(raw[16:20],'big') or not int.from_bytes(raw[20:24],'big')):
            raise ValueError('invalid_frame')
        self._put(raw)

    def _tabs(self):
        return [p for p in self.context.pages if p!=self.controller and p not in self.excluded and not p.is_closed()]

    @staticmethod
    def _action_error(exc):
        return 'element_timeout' if 'timeout' in type(exc).__name__.lower() else 'action_failed'

    def _apply_action(self, spec):
        action=spec['action'];page=self.page
        if action=='open':
            if not _public_url(spec.get('url','')):return {'ok':False,'error':'url_not_allowed'}
            page.goto(spec['url'],wait_until='domcontentloaded')
            if not _public_url(page.url):return {'ok':False,'error':'navigation_failed'}
        elif action=='back':
            page.go_back(wait_until='domcontentloaded')
            if not _public_url(page.url):return {'ok':False,'error':'url_not_allowed'}
        elif action=='scroll':page.evaluate('(dy)=>window.scrollBy({top:dy,behavior:"instant"})',spec['delta'])
        elif action=='read':
            if page.locator('input[type=password],input[autocomplete=one-time-code],input[autocomplete*=cc-]').count():
                return {'ok':False,'error':'protected_page'}
        elif action=='tabs':
            return {'ok':True,'text':[{'index':i,'title':p.title(),'current':p==page}
                                    for i,p in enumerate(self._tabs())]}
        elif action=='switch':
            tabs=self._tabs()
            if not 0<=spec['index']<len(tabs):return {'ok':False,'error':'tab_not_found'}
            other=tabs[spec['index']]
            if other!=page:
                if not _public_url(other.url) or self._protected(other):return {'ok':False,'error':'protected_page'}
                title=other.title()
                other.bring_to_front()
                other.evaluate('x=>document.title=x',self.label)
                try:self.controller.evaluate('()=>window.changeTab()')
                finally:other.evaluate('x=>document.title=x',title)
                self.page=page=other
        else:
            target=page.locator(spec.get('selector') or ':focus').first
            if action=='click':target.click()
            elif action=='fill':
                if target.evaluate('(e)=>e.matches("[type=password],[autocomplete=one-time-code],[autocomplete*=cc-]")'):
                    return {'ok':False,'error':'protected_field'}
                target.fill(spec['text'])
            elif action=='press':
                if spec.get('selector'):target.press(spec['key'])
                else:page.keyboard.press(spec['key'])
        if self._protected(page):return {'ok':False,'error':'protected_page'}
        result={'ok':True,'text':page.locator('body').inner_text(),'title':page.title()}
        if action in ('read','open','switch','back'):
            # Expose usable selectors, not browser internals, form values or href tokens.
            result['controls']=page.evaluate("""()=>{
              const selector=e=>{
                if(e.id && document.querySelectorAll('#'+CSS.escape(e.id)).length===1)return '#'+CSS.escape(e.id);
                const path=[];
                for(let n=e;n&&n.parentElement;n=n.parentElement){
                  const i=[...n.parentElement.children].indexOf(n)+1;
                  path.unshift(n.localName+':nth-child('+i+')');
                }
                return path.join(' > ');
              };
              return [...document.querySelectorAll('a[href],button,[role=button],input,textarea,select,[contenteditable=true]')]
                .filter(e=>e.getClientRects().length && !e.matches('[type=password],[autocomplete*=cc-],[autocomplete=one-time-code]'))
                .map(e=>({selector:selector(e),kind:e.localName,label:e.ariaLabel||e.innerText||e.placeholder||''}));
            }""")
        return result

    def tab_action(self, spec):
        future=concurrent.futures.Future()
        allowed={'click','fill','press','scroll','read','open','back','switch','tabs'}
        if not isinstance(spec,dict) or spec.get('action') not in allowed:
            future.set_result({'ok':False,'error':'invalid_spec'});return future
        if self.kind!='web' or self.done.is_set() or self.cancel.is_set():
            future.set_result({'ok':False,'error':'work_tab_unavailable'});return future
        required={'click':('selector',str),'fill':('selector',str),'press':('key',str),
                  'scroll':('delta',int),'open':('url',str),'switch':('index',int)}
        if spec['action'] in required:
            key,typ=required[spec['action']];value=spec.get(key)
            if not isinstance(value,typ) or (typ is int and isinstance(value,bool)):
                future.set_result({'ok':False,'error':'invalid_spec'});return future
        if spec['action'] in ('click','fill') and not spec['selector']:
            future.set_result({'ok':False,'error':'invalid_spec'});return future
        if spec['action']=='press' and not spec.get('key'):
            future.set_result({'ok':False,'error':'invalid_spec'});return future
        if spec['action']=='scroll' and spec['delta']==0:
            future.set_result({'ok':False,'error':'invalid_spec'});return future
        with self._lock:
            if self.done.is_set() or self.cancel.is_set():future.set_result({'ok':False,'error':'work_tab_unavailable'})
            else:self.commands.put((future,dict(spec)))
        return future

    def _put(self, raw):
        self.updated=time.monotonic()
        try: self.frames.put_nowait(raw)
        except queue.Full:
            try: self.frames.get_nowait()
            except queue.Empty: pass
            try: self.frames.put_nowait(raw)
            except queue.Full: pass

    @staticmethod
    def _protected(page):
        return bool(page.locator('input[type=password]:visible,input[autocomplete=one-time-code]:visible,input[autocomplete*=cc-]:visible').count())

    def _host_worker(self):
        from .meeting_host import host_frames
        try:
            self.origin='host_window'
            with closing(host_frames(self.spec,self.cancel)) as frames:
                for raw in frames:
                    if self.cancel.is_set():return
                    self._put(raw)
                    if self.cancel.wait(.15):return
            if not self.cancel.is_set():self.error='source_lost'
        except Exception as exc:
            self.error=str(exc) if str(exc) in ('no_host_display','desktop_busy','use_explorer_window') else 'source_lost'
        finally:self.done.set()

    def _managed(self,pw,flags):
        from browser import desktop_profile,launcher
        from bots.desktop import lease
        try:
            path=managed_path()
            profile_name=os.environ.get('MEET_WORK_CHROME_PROFILE','Default')
            managed_profile_directory()
        except ValueError as exc:self.error=str(exc);return
        expected=self.spec.get('account','')
        if not expected.strip():self.error='account_unverified';return
        with launcher.unused_profile(str(path)) as free:
            if not free:self.error='profile_busy';return
            self.epoch=lease.assert_agent_may_act().epoch
            self.context=pw.chromium.launch_persistent_context(str(path),executable_path=desktop_profile.executable(),
                headless=True,chromium_sandbox=True,viewport={'width':1280,'height':720},
                args=[*flags,'--profile-directory='+profile_name],
                service_workers='block',accept_downloads=False,
                ignore_default_args=['--mute-audio','--password-store=basic','--use-mock-keychain'])
            self.origin='hermes_profile'
            try:
                self.excluded=set(self.context.pages)
                self._stream_tab()
            finally:self.context.close()

    def _web_worker(self):
        try:
            if not _public_url(self.spec.get('url','')):
                self.error='url_not_allowed';return
            from playwright.sync_api import sync_playwright
            from . import meet_bot
            with sync_playwright() as pw:
                flags=['--auto-select-tab-capture-source-by-title='+self.label,
                       '--autoplay-policy=no-user-gesture-required','--disable-backgrounding-occluded-windows']
                if self.spec.get('managed'):
                    self._managed(pw,flags);return
                self.browser=pw.chromium.launch(executable_path=meet_bot.chromium_executable(),headless=True,
                    args=flags,ignore_default_args=['--mute-audio'])
                self.context=self.browser.new_context(viewport={'width':1280,'height':720})
                try:self._stream_tab()
                finally:self.browser.close()
        except Exception as exc:
            self.error='cancelled' if self.cancel.is_set() else 'display_failed'
        finally:
            with self._lock:self.done.set()
            while True:
                try:
                    future,_=self.commands.get_nowait()
                    if not future.done():future.set_result({'ok':False,'error':self.error or 'work_tab_unavailable'})
                except queue.Empty:break

    def _stream_tab(self):
        # Start capture before loading any outside code. Only the work
        # browser sees the random tab title; the Meet profile never loads the site.
        self.page=self.context.new_page()
        self.page.set_content('<title>'+self.label+'</title>')
        control=self.controller=self.context.new_page()
        control.route('**/*',lambda r:r.fulfill(content_type='text/html',body='<title>Media</title>'))
        control.goto('https://media.invalid/')
        if self.cancel.is_set():return
        offer=control.evaluate(Path(__file__).with_name('meeting_tab.js').read_text(encoding='utf8'))
        self.context.route('**/*',lambda r:r.continue_() if _public_url(r.request.url) else r.abort())
        self.context.route_web_socket('**/*',lambda ws:ws.connect_to_server() if _public_url(ws.url) else ws.close())
        self.page.bring_to_front()
        self.page.goto(self.spec['url'],wait_until='domcontentloaded')
        if not _public_url(self.page.url) or self._protected(self.page):
            self.error='url_not_allowed';return
        if self.spec.get('managed'):
            from bots.desktop import lease
            until=time.monotonic()+4
            while not self.cancel.is_set():
                if (urlsplit(self.page.url).netloc==urlsplit(self.spec['url']).netloc and
                        account_matches(self.page,self.spec['account'])):
                    self.verified=True;break
                if time.monotonic()>=until:self.error='account_unverified';return
                control.wait_for_timeout(150)
            if not self.verified:return
        self.offer=offer
        while not self.cancel.is_set():
            if self.spec.get('managed'):
                if lease.assert_agent_may_act().epoch!=self.epoch:self.error='desktop_busy';return
                if self.linked and (urlsplit(self.page.url).netloc!=urlsplit(self.spec['url']).netloc or
                                    not account_matches(self.page,self.spec['account'])):
                    self.error='account_unverified';return
            if self.answer and not self.linked:
                control.evaluate('answer=>window.answer(answer)',self.answer)
                self.linked=True
            if self.page.is_closed() or not control.evaluate('()=>window.live()') or self._protected(self.page):
                self.error='source_lost';return
            self.updated=time.monotonic()
            try:future,spec=self.commands.get_nowait()
            except queue.Empty:
                control.wait_for_timeout(50);continue
            if future.done():continue
            try:value=self._apply_action(spec)
            except Exception as exc:value={'ok':False,'error':self._action_error(exc)}
            if not future.done():future.set_result(value)

    def scroll(self, delta):
        if not isinstance(delta, int) or isinstance(delta, bool) or delta == 0:
            self.error = 'invalid_spec'; self.done.set(); return
        if self.kind == 'document' and self._document_pages:
            self._scroll_index=max(0,min(len(self._document_pages)-1,self._scroll_index+(1 if delta>0 else -1)))
            self._document_frame();self.done.set();return
        if self.kind not in ('web','scroll') or not self.page:
            self.error = 'display_failed'; self.done.set(); return
        self.motion=self.tab_action({'action':'scroll','delta':delta})

    def stop(self):
        self.cancel.set()
        if self.thread and self.thread.is_alive(): self.thread.join(timeout=1.5)
