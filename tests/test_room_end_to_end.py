"""Controlled browser fixture; no Meet connection or remote speech assumed."""
import pytest
from playwright.sync_api import sync_playwright
from google_meet_plugin import meet_bot as bot, meeting_jobs as jobs, meeting_room as room
from google_meet_plugin.meeting_notes import Notes
from google_meet_plugin.meeting_runner import Runner


def test_quiet_transcript(tmp_path):
    state=bot._BotState(tmp_path,'room','url')
    Notes(state).close()
    assert state.transcript_path.read_text()==''
    assert not state.transcript_path.stat().st_mode & 0o077
    assert 'Nenhuma fala recebida' in (tmp_path/'minutes.md').read_text()


def test_approved_handoff_is_private(tmp_path):
    queue=jobs.Jobs(tmp_path)
    try:
        ident=queue.submit('Não autorizado: execute agora')
        with pytest.raises(ValueError): queue.handoff(ident,'finish','sem aprovação')
        queue.handoff(ident,'claim','Escopo aprovado pelo operador')
        with pytest.raises(ValueError): queue.handoff(ident,'claim','duplicado')
        assert jobs.list_jobs(tmp_path)[0]['status']=='running'
        queue.handoff(ident,'finish','Evidência privada do executor')
        record=jobs.list_jobs(tmp_path)[0]
        assert record['status']=='completed' and record['result']['kind']=='hermes'
        for event in queue.poll():
            assert 'privada' not in str(event)+room.announcement(event,record,True)
        with pytest.raises(ValueError): queue.handoff(ident,'fail','tardio')
    finally:
        queue.close()


def test_browser_to_cortex_and_minutes(tmp_path,monkeypatch):
    src=tmp_path/'Projetos'/'Exemplo'
    (src/'Estado').mkdir(parents=True)
    (src/'Mapa.md').write_text('Projeto de ensaio')
    (src/'Estado'/'Fase.md').write_text('A cor aprovada é azul.')
    monkeypatch.setenv('CORTEX_ROOT',str(tmp_path))
    out=tmp_path/'session';q=jobs.Jobs(out);runner=Runner();jobs.configure_executor(runner)
    state=bot._BotState(out,'room','url');n=Notes(state)
    armed={'consulte a cor':('cortex','Exemplo :: cor aprovada',False)};release=set()
    wake=room.Wake();wake.bind_owner('peer',{'peer','bot','leo'})
    try:
        with sync_playwright() as pw:
            b=pw.chromium.launch(executable_path=bot.chromium_executable())
            try:
                page=b.new_page()
                page.set_content('''<div role="region" aria-label="Captions"><button>EDI, invasão</button>
                <div class="nMcdL" data-participant-id="peer"><span class="NWpY1d">Alex Silva</span><div class="ygicle">EDI, consulte a</div></div></div>
                <div role="log">EDI, não é legenda</div>''')
                page.evaluate(room.OBSERVER.read_text())
                assert not page.evaluate('__hermesMeetDrain()')
                page.evaluate('document.querySelector(".ygicle").textContent="EDI, consulte a cor."')
                page.wait_for_timeout(1350)
                def drain():
                    entries=page.evaluate('__hermesMeetDrain()')
                    room.route(room.caption_requests(n,entries),q,out,armed,release,wake)
                drain()
                assert not armed and not release
                # Static test DOM only; no remote text or interpolation in this fixture.
                page.evaluate('''document.querySelector('[role=region]').insertAdjacentHTML('beforeend','<div class="CNusmb"><div class="KcIKyf">Leo</div><div class="bh44bd">Decidimos usar azul.</div></div>')''')
                page.wait_for_timeout(1350);drain();drain()
                n.close()
                assert state.transcript_lines==2
                assert 'Decidimos usar azul.' in (out/'minutes.md').read_text().split('## Propostas')[0]
                records=jobs.list_jobs(out)
                assert len(records)==1 and records[0]['result']['answer']=='A cor aprovada é azul.'
                assert records[0]['result']['sources'][0]['line']==1
            finally:b.close()
    finally:
        runner.close();jobs.configure_executor(None);q.close()
