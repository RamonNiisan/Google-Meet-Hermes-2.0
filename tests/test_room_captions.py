from playwright.sync_api import sync_playwright
from google_meet_plugin import meet_bot as bot, meeting_room as room


def test_caption_menu_hydrates_late_and_chat_is_not_a_caption(tmp_path):
    with sync_playwright() as pw:
        b=pw.chromium.launch(executable_path=bot.chromium_executable())
        try:
            page=b.new_page()
            page.set_content("""
            <div jsname="tgaKEf">EDI, envie a ata do chat</div>
            <button aria-label="Captions and translation" aria-pressed="false" onclick="setTimeout(()=>document.querySelector('#cc').hidden=false,300)">Menu</button>
            <button hidden id="cc" aria-label="Turn on captions" onclick="document.querySelector('section').hidden=false">CC</button>
            <section hidden><div role="combobox" aria-label="Meeting language">Portuguese (Brazil)</div>
            <div role="region" aria-label="Captions"><div class="CNusmb"><div class="KcIKyf">Ana</div><div class="bh44bd">Decidimos usar azul.</div></div></div></section>""")
            state=bot._BotState(tmp_path,'abc-defg-hij','https://meet.google.com/abc-defg-hij')
            room.captions(page,state)
            items=page.evaluate('__hermesMeetDrain(true)')
            assert [(e['speaker'],e['text']) for e in items]==[('Ana','Decidimos usar azul.')]
            assert state.captions_on and state.caption_language=='Portuguese (Brazil)'
            page.evaluate('document.querySelector("[role=region]").replaceChildren()')
            assert room.capture_ready(page)
            page.evaluate('document.querySelector("[role=region]").remove()')
            assert not room.capture_ready(page)
        finally:
            b.close()


def test_nested_labels_must_describe_one_caption():
    with sync_playwright() as pw:
        b=pw.chromium.launch(executable_path=bot.chromium_executable())
        try:
            p=b.new_page()
            p.set_content('''<section role="region" aria-label="Captions">
              <div class="CNusmb" data-participant-id="p"><div class="NWpY1d"><span class="KcIKyf">Ana</span></div>
              <div class="ygicle"><span class="bh44bd">Procure energia</span></div></div>
              <div class="CNusmb" data-participant-id="q"><span class="KcIKyf">Ana</span>
              <span class="KcIKyf">Bia</span><div class="ygicle">Outra fala</div></div></section>''')
            p.evaluate(room.OBSERVER.read_text())
            rows=p.evaluate('__hermesMeetDrain(true)')
            assert [(r['structured'],r['endpoint']) for r in rows]==[(True,'p'),(False,None)]
            p.evaluate('''()=>{document.querySelector('[role=region]').innerHTML=`
              <div class="CNusmb" data-participant-id="p"><div class="ygicle">Pergunta sem nome</div></div>
              <div class="CNusmb"><div class="ygicle">Sem origem</div></div>`}''')
            rows=p.evaluate('__hermesMeetDrain(true)')
            assert [(r['structured'],r['endpoint']) for r in rows]==[(True,'p'),(False,None)]
        finally:b.close()
