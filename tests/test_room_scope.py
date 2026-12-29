import pytest
from playwright.sync_api import sync_playwright
from google_meet_plugin import meet_bot as bot, meeting_room as room, meeting_jobs as jobs


def test_cumulative_after_pause_and_real_repeat():
    with sync_playwright() as pw:
        b=pw.chromium.launch(executable_path=bot.chromium_executable())
        try:
            page=b.new_page()
            page.set_content('<div role="region" aria-label="Captions"><div>Ana</div><div id="line">Decidimos usar azul</div></div>')
            page.evaluate(room.OBSERVER.read_text())
            assert page.evaluate('__hermesMeetDrain(true)')[0]['text']=='Decidimos usar azul'
            page.evaluate('line.textContent="Decidimos usar azul. Edi, consulte a cor."')
            assert page.evaluate('__hermesMeetDrain(true)')[0]['text']=='Edi, consulte a cor.'
            page.evaluate('line.textContent="Decidimos usar azul. Edi, consulte a cor. Edi, consulte a cor."')
            assert page.evaluate('__hermesMeetDrain(true)')[0]['text']=='Edi, consulte a cor.'
        finally:b.close()


def test_topic_scope_one_shot(tmp_path):
    rules={};share=set();q=jobs.Jobs(tmp_path)
    w=room.Wake();w.bind_owner('r',{'r','a','b'})
    jobs.configure_executor(lambda k,p:{'kind':k,'answer':p})
    try:
        room.scope(rules,'web','site:support.google.com/meet','ativar legendas apresentar tela',True)
        room.scope(rules,'cortex','Exemplo','status projeto orçamento',False)
        for invalid in ('pesquise meu endereço','pesquise ativar legendas 123','consulte o nome do cliente'):
            room.route([('Alex Silva','EDI, '+invalid,'r')],q,tmp_path,rules,share,w)
        assert len(rules)==2 and not share
        room.route([('Alex Silva','EDI, pesquise como ativar as legendas?','r'),('Alex Silva','EDI, consulte o status do projeto.','r'),('Ana','EDI, pesquise apresentar tela','a')],q,tmp_path,rules,share,w)
        assert not rules and len(share)==1
        import time
        for _ in range(60):
            records=jobs.list_jobs(tmp_path)
            if sum(r['status']=='completed' for r in records)==2:break
            time.sleep(.02)
        assert [r['result']['answer'] for r in records if 'result' in r]==['site:support.google.com/meet como ativar as legendas','Exemplo :: o status do projeto']
        assert records[-1]['status']=='pending'
        with pytest.raises(ValueError): room.scope(rules,'cortex','Exemplo','projeto',True)
        with pytest.raises(ValueError): room.scope(rules,'draft','Exemplo','escreva',False)
    finally:
        q.close();jobs.configure_executor(None)
