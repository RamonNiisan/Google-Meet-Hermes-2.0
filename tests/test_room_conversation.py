from types import SimpleNamespace
import queue
import pytest
from google_meet_plugin import meeting_room as room, meeting_jobs as jobs, meeting_config as config, edi_live as live, meeting_portal as portal


@pytest.fixture
def call(tmp_path):
    config.save('demo@example.org','Alex Silva','EDI')
    w=room.Wake(True,shared=True,local_search=True);w.room_mode='full'
    w.room_work=w.session_mode=w.live_dialogue=True
    q=jobs.Jobs(tmp_path);release=set()
    jobs.configure_executor(lambda *a:dict(kind='hermes',origin='session',answer='ok'))
    def send(text,at=1):return w.room_input('',text,'live',q,tmp_path,release,at)
    try:yield w,q,release,send
    finally:q.close();jobs.configure_executor(None)


def test_one_voice_not_a_second_ack(call):
    w,q,r,send=call
    send('Pesquise o ciclo da água')
    w.responses(q.poll(),2)
    assert not w.starts and not w.chat_only
    assert 'encaminhei' not in live.room_instructions('full').lower()


def test_profile_tone_is_not_a_private_prompt(tmp_path,monkeypatch):
    monkeypatch.setenv('HERMES_HOME',str(tmp_path))
    soul=tmp_path/'SOUL.md'
    soul.write_text('**Tom de voz:** paciente, acolhedora. Chefe: PrivateName.\nConta: secret@example.org')
    a=live.room_instructions('full');assert 'paciente' in a and 'acolhedora' in a and 'PrivateName' not in a and '@' not in a
    soul.write_text('## Tone\nConcise, playful and curious\n## Access\npatient private')
    b=live.room_instructions('web');assert 'playful' in b and 'paciente' not in b and 'patient' not in b
    assert 'conversa paralela' in b.lower()


def test_non_recipient_and_correction_do_not_navigate(call,tmp_path):
    w,q,r,send=call
    first=send('Ed, abra o meu perfil do GitHub')
    assert first
    assert not send('abre. Você consegue me ajudar num teste aqui? Se puder, entrar numa reunião',5)
    assert not send('Não, ignora esse pedido, porque eu estava falando com outra pessoa',10)
    assert not send('Ana, abra o relatório para mim',12)
    assert [x['id'] for x in jobs.list_jobs(tmp_path)]==[first] and first not in w.dismissed
    assert send('Agora compare os dois resultados',14)
    assert send('EDI, você consegue me ajudar num teste aqui? Se puder, entrar numa reunião',25)


def test_dismiss_only_previous_and_suppress_late_effect(call):
    w,q,r,send=call
    a=send('Pesquise os preços de junho');b=send('Abra a página de testes',4)
    assert not send('Ignore esse pedido, eu estava falando com outra pessoa',6)
    assert w.dismissed=={b} and a in r
    gate=SimpleNamespace(pending=queue.Queue())
    for command in ('open','leave','chat'):
        req=portal.Request(b,dict(action=command));gate.pending.put(req);room.portal_step(w,gate,None)
        assert not req.result.result(timeout=.2)['ok'] and not w.leave


def test_name_and_context(call):
    w,q,r,send=call
    send('Ed, saia da reunião');assert w.leave and not w.room_ids


def test_newer_view_wins_not_independent_work(call):
    w,q,r,send=call
    a=send('Pesquise os índices do Brasil');b=send('Apresente o site da escola',4);c=send('Abra o YouTube',9)
    assert w.obsolete(b) and not w.obsolete(a) and not w.obsolete(c)
    gate=SimpleNamespace(pending=queue.Queue());req=portal.Request(b,dict(action='open',url='https://example.org/'));gate.pending.put(req)
    room.portal_step(w,gate,None);assert not req.result.result(timeout=.1)['ok']


@pytest.mark.parametrize('label',['Send a message','Enviar uma mensagem'])
def test_dom_link_is_context_not_an_order(call,tmp_path,label):
    from playwright.sync_api import sync_playwright
    w,q,r,send=call;url='https://meet.google.com/abc-defg-hij'
    with sync_playwright() as pw:
        b=pw.chromium.launch(executable_path=room.bot.chromium_executable())
        try:
            page=b.new_page();page.route('**/*',lambda route:route.fulfill(content_type='text/html',body='<section><div role="log" id="feed"><div>https://old.example.org/</div></div><textarea aria-label="Send a message"></textarea></section>'.replace("Send a message",label)));page.goto(url)
            stage=room.Stage(page,url);stage.room_mode='full';stage.incoming()
            page.evaluate("""()=>{feed.innerHTML+='<div data-is-self="true">https://self.example.org/</div><div><a href="https://class.example.org/">curso</a></div>'}""")
            room.chat_requests(stage,w,q,tmp_path,None,r,set())
            assert not w.room_ids
            assert w.chat_links==['https://class.example.org/']
            send('Apresente no navegador o link que eu enviei no chat',3)
            assert w.displays[0][1]==dict(kind='web',url='https://class.example.org/')
            assert not jobs.list_jobs(tmp_path)
            room.chat_requests(stage,w,q,tmp_path,None,r,set());assert len(w.chat_links)==1
        finally:b.close()


def test_ambiguous_or_sensitive_links_never_autostart(call,tmp_path):
    w,q,r,send=call
    stage=SimpleNamespace(incoming=lambda:[('Peer','https://one.example.org/ https://two.example.org/',None)])
    room.chat_requests(stage,w,q,tmp_path,None,r,set());send('Abra o link do chat')
    assert not w.displays and not w.room_ids and w.notices
    stage.incoming=lambda:[('Peer','https://example.org/?token=dummy',None)]
    room.chat_requests(stage,w,q,tmp_path,None,r,set());assert not w.chat_links


def test_useful_feedback_only():
    from google_meet_plugin.meeting_conversation import feedback
    answer='Abri o YouTube. Não confirmei a recepção da apresentação pelos outros participantes.'
    assert feedback('web',True,'',answer)=='Abri o YouTube.'
    assert 'indisponível' in feedback('web',True,'','O vídeo está indisponível.')
    assert 'não encontrei' in feedback('web',True,'','Não encontrei o botão de acesso.').lower()
    assert 'Abri' not in feedback('web',False,'presentation_timeout','Abri o site.')


def test_private_browser_is_opt_in_and_tab_only(monkeypatch):
    from google_meet_plugin import meeting_sources as src
    import secrets
    from playwright.sync_api import sync_playwright
    with src.Window(secrets.token_urlsafe(32),port=0,tab_only=True) as window, sync_playwright() as pw:
        browser=pw.chromium.launch(executable_path=room.bot.chromium_executable())
        try:
            for surface in ('monitor','window','browser'):
                page=browser.new_page();page.goto(window.origin+'/#'+'a'*43)
                assert page.locator('#start').inner_text()=='Escolher aba autenticada'
                page.evaluate("""surface=>{window.sent=0;window.closedTrack=false;
                    window.fetch=async(_,opts)=>{if(opts.body)sent++;return {ok:false}};
                    navigator.mediaDevices.getDisplayMedia=async options=>{
                        const c=document.createElement('canvas');c.width=300;c.height=200;
                        const stream=c.captureStream(10),t=stream.getVideoTracks()[0];
                        t.getSettings=()=>({displaySurface:surface});const stop=t.stop.bind(t);
                        t.stop=()=>{window.closedTrack=true;stop()};
                        setTimeout(()=>c.getContext('2d').fillRect(0,0,200,100),50);return stream;
                    }}""",surface)
                page.click('#start')
                from playwright.sync_api import expect
                expect(page.locator('#status')).to_contain_text('Transmissão local encerrada',timeout=4000)
                assert page.evaluate('closedTrack')
                assert page.evaluate('sent')==int(surface=='browser');page.close()
        finally:browser.close()


def test_personal_browser_mode_is_checked_at_use(call,monkeypatch):
    w,_,_,send=call
    monkeypatch.setattr(config,'personal_browser_enabled',lambda:True)
    assert send('Veja se consegue apresentar esse navegador com a página do meu GitHub logado') in w.room_ids
    monkeypatch.setattr(config,'personal_browser_enabled',lambda:False)
    assert send('Apresente o navegador logado na minha conta',12) in w.room_ids
    assert not w.notices and 'atalho privado' not in portal.instructions()


def test_chat_links_tool_lives_only_in_room(call):
    w,_,_,send=call
    w.remember_links('https://example.org/course');ident=send('Leia a documentação')
    req=portal.Request(ident,dict(action='chat_links'));room.portal_control(w,req,None)
    assert req.result.result(timeout=.1)['urls']==['https://example.org/course']
    w.link_time-=305
    assert not w.recent_links()
    w.room_mode='web';req=portal.Request(ident,dict(action='chat_links'));room.portal_control(w,req,None)
    assert not req.result.result(timeout=.1)['ok']


def test_instructions_have_name_not_soul_dump(monkeypatch,tmp_path):
    monkeypatch.setenv('HERMES_HOME',str(tmp_path))
    (tmp_path/'SOUL.md').write_text('- **Name:** Mira\n- **Tone:** friendly, practical\n- Secret: hidden_name')
    assert config.profile_name()=='Mira'
    assert 'friendly' in live.room_instructions('full') and 'hidden_name' not in live.room_instructions('full')
    assert 'Edge' not in live.room_instructions('full')


def test_superseded_before_start_releases_pending_sender(call):
    w,_,r,send=call
    closed=[]
    a=w.queue_media(dict(kind='document',pages=SimpleNamespace(close=lambda:closed.append(True))),r)
    req=portal.Request(a,dict(action='document'));w.portal_receipts[a]=req
    assert send('Ed, abra outra página do YouTube',4)
    assert room.advance_display(w,None,None,None)==[]
    assert closed and req.result.result(.2)['error']=='superseded' and not w.displays


def test_context_invite_and_exit(call):
    w,_,r,send=call
    assert not send('Você pode me ajudar com um teste? Se puder entrar em uma chamada',1)
    send('É de saia da reunião',5)
    assert w.leave and not w.room_ids


def test_console_selects_personal_tab_privately(monkeypatch,capsys):
    commands=[];lines=iter(['navegador','janela',''])
    def private(action,value,run):
        commands.append(action);return {}
    monkeypatch.setattr(room,'control',private)
    monkeypatch.setattr('builtins.input',lambda _:next(lines))
    config.private_console('test',shared=True)
    assert commands==['direct','direct'] and 'link privado' not in capsys.readouterr().out
    assert not {'pair','pair-tab'}.intersection(room.ACTIONS)


def test_correction_without_a_second_delegation(call,tmp_path):
    w,q,r,send=call
    old=send('Abra o site do evento',1)
    w.receive([dict(id='hint-1',text='Não era com você',controlOnly=True)],q,5,tmp_path,r)
    assert old in w.dismissed and old not in r
    assert not w.room_input('Alex Silva','Ed, ignore esse pedido, eu falava com outra pessoa','voice',q,tmp_path,r,6)
    assert len(jobs.list_jobs(tmp_path))==1
    assert send('E agora, compare as duas propostas',8)
