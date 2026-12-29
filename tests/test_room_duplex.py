import argparse
from google_meet_plugin import meeting_room as r, process_manager as pm


def test_wake_split_only_generates_request():
    w=r.Wake()
    assert not w.parse('Alex Silva','é de',10)
    assert w.parse('Alex Silva','Pesquise no córtex. Qual é a data?',16)==('Pesquise no córtex. Qual é a data?',False)
    assert not w.parse('Alex Silva','Pesquise de novo',17)
    assert w.parse('Ana','É de pesquise sobre o Meet',18)==('pesquise sobre o Meet',False)
    assert w.parse('Ana','EDI, pesquise sobre o Meet',19)==('pesquise sobre o Meet',True)
    assert not w.parse('Ana','é de manhã',20)
    assert not w.parse('You','É de pesquise como ativar as legendas',21)
    assert not w.parse('Ana','EDI',22)
    assert not w.parse('Leo','Consulte o projeto',24)
    assert not w.parse('Ana','Consulte o projeto',25)
    assert not w.parse('Ana','EDI',26)
    assert not w.parse('Ana','Consulte o projeto',40)


def test_no_automatic_actions_on_uncertain_wake(tmp_path):
    from google_meet_plugin.meeting_jobs import Jobs,list_jobs
    q=Jobs(tmp_path);w=r.Wake();rules={'pesquise isso':('web','teste',True)};release=set()
    try:
        r.route([('Ana','é de')],q,tmp_path,rules,release,w)
        r.route([('Ana','Pesquise isso')],q,tmp_path,rules,release,w)
        assert list_jobs(tmp_path)[0]['status']=='pending' and rules and not release
    finally:q.close()


def test_duplex_is_explicit_and_private(monkeypatch):
    url='https://meet.google.com/abc-defg-hij'
    for count,voice,consent in [(3,True,True),(2,False,True),(2,True,False)]:
        assert not pm.start(url,mode='room',people=count,voice=voice,consent=consent,duplex=True)['ok']
    p=argparse.ArgumentParser();r.register(p)
    monkeypatch.setattr(pm,'start',lambda **kw:kw)
    a=r.command(p.parse_args(['join',url,'--people','2','--consent','--codex-live']))
    assert a['voice'] and not a['duplex']
    a=r.command(p.parse_args(['join',url,'--people','2','--consent','--duplex']))
    assert a['voice'] and a['duplex']
