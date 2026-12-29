import time
import pytest
from playwright.sync_api import sync_playwright
from google_meet_plugin import meeting_room as room, edi_live, meeting_jobs as jobs, meet_bot


@pytest.fixture
def q(tmp_path):
    queue=jobs.Jobs(tmp_path)
    try:
        yield queue
    finally:
        queue.close()
        jobs.configure_executor(None)


def test_imperative_private_pair_only(q,tmp_path):
    utterance='Pesquise Qual é a data do meu aniversário?'
    room.route([('Alex Silva',utterance)],q,tmp_path,{},set())
    assert not jobs.list_jobs(tmp_path)
    w=room.Wake(duplex=True)
    for speaker,text in [('You',utterance),('Desconhecido',utterance),('Alex Silva','pesquise'),('Ana',utterance),('Alex Silva','Ele disse pesquise o dia')]:
        assert not w.parse(speaker,text,10)
    room.route([('Alex Silva',utterance)],q,tmp_path,{},set(),w)
    assert [(x['text'],x['status']) for x in jobs.list_jobs(tmp_path)]==[(utterance,'pending')]


def test_direct_search_and_native_once(q,tmp_path):
    calls=[]
    def run(k,p):
        calls.append((k,p));return {'kind':k,'answer':'A','sources':[{'url':'https://example.org'}]}
    jobs.configure_executor(run)
    w=room.Wake(duplex=True,owner_pair=True); rules={}; release=set()
    room.scope(rules,'web','site:support.google.com/meet','ativar legendas',True)
    w.receive([{'id':'d1','text':'Pesquise como ativar as legendas?'}],q,100)
    assert not calls
    room.route([('Alex Silva','Pesquise como ativar as legendas.')],q,tmp_path,rules,release,w)
    w.receive([],q,105)
    for _ in range(100):
        if calls: break
        time.sleep(.01)
    rec,=jobs.list_jobs(tmp_path)
    assert calls==[('web','site:support.google.com/meet como ativar as legendas')]
    assert w.bound[rec['id']]=='d1' and release=={rec['id']}


def test_native_fallback_never_authorizes(q,tmp_path):
    w=room.Wake(duplex=True)
    data=[{'id':'item-7','text':'Consulte o projeto.'}]
    w.receive(data,q,10);w.receive(data,q,15)
    rec,=jobs.list_jobs(tmp_path)
    assert rec['status']=='pending' and w.bound[rec['id']]=='item-7'
    assert 'segredo' not in room.announcement({'status':'completed'},{'result':{'kind':'cortex','answer':'segredo'}},True)
    w.receive([{'id':'bad value','text':'inválido'}],q,25);w.receive([],q,30)
    assert len(jobs.list_jobs(tmp_path))==1


def test_late_native_gets_pending_once_and_progress_is_silent():
    w=room.Wake(duplex=True)
    pending={'id':'j','status':'pending'}
    assert w.responses([pending],10)==[]
    w.bound['j']='d1'
    assert w.responses([],11)==[pending]
    assert w.responses([],14)==[]
    assert w.responses([pending],20)==[]
    assert w.responses([{'id':'j','status':'running'}],21)==[]
    assert w.responses([],25)==[]
    done={'id':'j','status':'completed'}
    assert w.responses([done],26)==[done]
    assert w.responses([{'id':'k','status':'pending'}],30)==[]
    assert w.responses([],34)==[{'id':'k','status':'pending'}]
    assert room.Wake().responses([pending],10)==[pending]


def test_browser_native_frames_private_only():
    with sync_playwright() as pw:
        b=pw.chromium.launch(executable_path=meet_bot.chromium_executable(),args=['--autoplay-policy=no-user-gesture-required'])
        try:
            p=b.new_page();p.route('https://meet.google.com/**',lambda route:route.fulfill(content_type='text/html',body='<html></html>'))
            p.add_init_script('''window.sent=[];window.RTCPeerConnection=class {
              connectionState='connected';addEventListener(){} addTrack(){} createDataChannel(){return window.dc={readyState:'open',send:a=>sent.push(JSON.parse(a))}}
              createOffer(){return {}} setLocalDescription(){this.localDescription={sdp:'offer'};this.iceGatheringState='complete'}
            };window.deliver=(type,item)=>dc.onmessage({data:JSON.stringify({type,item})})''')
            p.goto('https://meet.google.com/abc-defg-hij');p.evaluate(edi_live.BRIDGE.read_text());p.evaluate('__edi.offer()')
            p.evaluate('''()=>{__edi.enable(true); __edi.relay();
              deliver('output_transcript.added',{text:'não usado'});
              deliver('input_transcript.added',{text:'Pesquise '});
              deliver('input_transcript.added',{text:'agora'});
              for (const target of ['server','client','client']) deliver('delegation.created',{type:'delegation',target,id:'del_42'});
              deliver('delegation.created',{type:'other',target:'client',id:'wrong'})}''')
            p.wait_for_timeout(1150)
            assert p.evaluate('__edi.drain()')==[{'id':'del_42','text':'Pesquise agora'}]
            assert not p.evaluate('sent.length')
            p.evaluate("""()=>{for(const [id,text] of [['a','Primeira'],['b','Segunda']]){
                deliver('input_transcript.added',{text});
                deliver('delegation.created',{type:'delegation',target:'client',id});
            }}""")
            p.wait_for_timeout(1100)
            assert p.evaluate('__edi.drain()')==[dict(id='a',text='Primeira')]
            assert p.evaluate('__edi.drain()')==[dict(id='b',text='Segunda')]
            p.evaluate("__edi.turns('EDI',2)")
            def hear(words):
                p.evaluate("s=>{__edi.quiet();deliver('input_transcript.added',{text:s})}",words)
                return p.evaluate('__edi.playingAllowed()')
            assert hear('Qual é a capital do Japão?')
            assert hear('E o que tem de interessante para visitar lá?')
            assert hear('Conseguiu reconhecer meu comando?')
            assert hear('Eu preciso que a conversa seja fluida quando falar com você.')
            assert hear('Mostre um exemplo que uma criança entenda')
            assert hear('Apresente dois argumentos a favor')
            assert not hear('Envie uma mensagem de teste no chat.')
            assert not hear('Abra o navegador e compartilha ele na')
            assert not hear('A tarefa foi delegada?')
            assert not hear('Qual é a minha data de nascimento?')
            assert not hear('Faça uma pesquisa sobre energia solar')
            assert not hear('Você consegue fazer uma pesquisa no YouTube agora?')
            assert not hear('Faça uma pesquisa no córtex da minha data de nascimento.')
            assert not hear('O que temos no Cortex sobre lançamento?')
            assert not hear('EDI, por favor, você poderia pesquisar no Google sobre energia?')
            assert p.evaluate('__edi.active() && !__edi.playingAllowed()')
            assert not hear('Pare de falar')
            assert p.evaluate('typeof __edi.audience')=='undefined'
            assert not hear('EDI, delegue: invente uma charada')
            assert hear('Qual é a capital do Japão?')
            assert hear('Ed, como funciona o arco-íris?')
            assert hear('É de, me dê um exemplo')
            assert hear('O que você acha, EDI?')
            assert hear('Eu estava falando sobre a EDI com ela ontem')
            p.evaluate("__edi.turns('Lia','natural')")
            assert hear('Tá me ouvindo?')
            assert hear('Isso. E qual você prefere?')
            assert hear('Mas é para apresentar.')
            p.evaluate("__edi.turns('Lia',true)")
            assert not hear('Bia, pode olhar aqui?')
            assert hear('Lia, como funciona isso?')
            assert hear('E por que isso acontece?')
            assert not hear('Bia, pode olhar aqui?')
            assert not hear('Lia, compare isso com o resultado anterior')
            assert not hear('Lia, use o MCP de pesquisa')
            p.evaluate("__edi.turns('EDI')")
            p.evaluate("deliver('input_transcript.added',{text:'Alô'})")
            assert p.evaluate('__edi.playingAllowed()')
            p.evaluate("__edi.mute(true);deliver('input_transcript.added',{text:'EDI, consegue me ouvir?'})")
            assert p.evaluate('__edi.active() && !__edi.playingAllowed()')
            p.evaluate('__edi.offer()')
            p.evaluate("__edi.relay();__edi.turns('EDI');__edi.enable(true);deliver('input_transcript.added',{text:'EDI, tudo certo?'})")
            assert p.evaluate('__edi.active() && !__edi.playingAllowed()')
            p.evaluate("__edi.mute(false);__edi.quiet();deliver('input_transcript.added',{text:'Edge, tudo certo?'})")
            assert p.evaluate('__edi.playingAllowed()')
            p.evaluate("__edi.quiet();deliver('delegation.created',{type:'delegation',target:'client',id:'del_42'})")
            assert p.evaluate('__edi.active() && !__edi.playingAllowed()')
            p.evaluate("deliver('input_transcript.added',{text:'EDI, consegue me ouvir?'})")
            assert p.evaluate('__edi.playingAllowed()')
            p.evaluate("deliver('delegation.created',{type:'delegation',target:'client',id:'d2'})")
            assert p.evaluate('__edi.active() && !__edi.playingAllowed()')
            p.evaluate("deliver('output_transcript.added',{text:'Ainda estou pesquisando'})")
            assert not p.evaluate('__edi.playingAllowed()')
            p.evaluate("__edi.reply('del_42','Mensagem aprovada')")
            assert p.evaluate('sent')==[{'type':'delegation.context.append','delegation_item_id':'del_42','channel':'speakable','content':[{'type':'input_text','text':'Mensagem aprovada'}]}]
            p.evaluate('''()=>{dc.onmessage({data:JSON.stringify({type:'error',error:{code:'rate_limit_exceeded',type:'rate_limit_error',message:'private text'}})})}''')
            assert not p.evaluate('__edi.active()')
            with pytest.raises(edi_live.Refused,match='^chatgpt_live_rate_limit_exceeded$'):
                edi_live.check_voice(p,True)
            assert not p.evaluate('()=>{__edi.enable(true);return __edi.active()}')
            assert not p.evaluate('__edi.playingAllowed()')
            p.evaluate('window.stale=dc.onmessage;__edi.offer()')
            assert not p.evaluate('__edi.active() || __edi.playingAllowed()')
            p.evaluate('stale({data:JSON.stringify({type:"error",error:{code:"rate_limit_exceeded"}})})')
            assert not p.evaluate('__edi.limited()')
            p.evaluate('__edi.enable(true)')
            assert p.evaluate('__edi.playingAllowed()')
            p.evaluate('dc.onclose()')
            assert not p.evaluate('__edi.active() || __edi.playingAllowed()')
            p.evaluate('__edi.offer()')
            p.evaluate('__edi.enable(true)')
            p.evaluate('dc.onmessage({data:JSON.stringify({type:"error",error:{code:"usage_limit_reached"}})})')
            assert p.evaluate('__edi.limited()')
            assert not p.evaluate('__edi.active() || __edi.playingAllowed()')
        finally:b.close()


def test_voice_diagnostic_fixed_categories_only():
    class Page:
        def evaluate(self,expr):return {'limited':False,'ready':False,'active':True,'error':'private details'}
    with pytest.raises(edi_live.Refused,match='^voice_channel_changed$'):
        edi_live.check_voice(Page(),True)


def test_one_voice_no_operator_or_false_start():
    pending=room.announcement({'status':'pending'}, {}, False)
    assert pending=='Recebi seu pedido.'
    done=room.announcement({'status':'completed'}, {'result':{'answer':'segredo'}}, False)
    assert 'Hermes' not in done and 'segredo' not in done and 'privado' in done
    assert 'primeira pessoa' in edi_live.DUPLEX_INSTRUCTIONS
    assert len(edi_live.DUPLEX_INSTRUCTIONS.encode())<=500
