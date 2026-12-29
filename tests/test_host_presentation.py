from types import SimpleNamespace
import queue
import pytest
from google_meet_plugin import meeting_room as room, meeting_portal as portal, meeting_display as display, meeting_config as cfg


def request(args,mode='full'):
    w=room.Wake(True,shared=True,local_search=True);w.room_mode=mode;w.room_ids.add('job')
    gate=SimpleNamespace(pending=queue.Queue());req=portal.Request('job',args)
    gate.pending.put(req);room.portal_step(w,gate,None)
    return w,req


def test_targets():
    for text in ['Apresente o explorador de arquivos','Mostre a pasta do Cortex','Exiba a janela do editor']:
        assert room.targets.intent(text)=='window'
    assert 'link privado' not in room.targets.feedback('window',False)
    assert {'window','folder','browser'}<=set(portal.SCHEMA['parameters']['properties']['action']['enum'])


@pytest.mark.parametrize('args',[dict(action='window',pid=123,window_id=323),dict(action='folder',path='/tmp')])
def test_host_only_in_full(args,tmp_path):
    if 'path' in args:args=dict(args,path=str(tmp_path))
    w,req=request(args,'web');assert req.result.result(.1)['error']=='inactive_turn' and not w.displays
    w,req=request(args);assert w.displays and w.displays[0][1]['kind']=='host' and not req.result.done()


@pytest.mark.parametrize('args',[dict(action='window',pid=True,window_id=1),dict(action='window',window_id=321),dict(action='window',pid=333,window_id=0),dict(action='folder',path='relative')])
def test_bad_target(args):
    w,req=request(args);assert not w.displays and not req.result.result(.1)['ok']


def test_profile_is_separate(monkeypatch):
    monkeypatch.setattr(cfg,'personal_browser_enabled',lambda:True)
    w,req=request(dict(action='browser',url='https://github.com/',account='demo'))
    assert w.displays==[('job',dict(kind='web',url='https://github.com/',managed=True,account='demo'))]
    monkeypatch.setattr(cfg,'personal_browser_enabled',lambda:False)
    w,req=request(dict(action='browser',url='https://github.com/',account='demo'))
    assert not w.displays and req.result.result(.1)['error']=='profile_disabled'
    w,req=request(dict(action='open',url='https://github.com/'))
    assert not w.displays[0][1].get('managed')


def test_exclusive_profile(monkeypatch,tmp_path):
    from browser import desktop_profile
    monkeypatch.setenv('HERMES_HOME',str(tmp_path));monkeypatch.setattr(cfg,'personal_browser_enabled',lambda:True)
    monkeypatch.setattr(desktop_profile,'profile_dir',lambda:tmp_path/'bot-desktop'/'edi-google')
    assert hasattr(display,'managed_path')
    with pytest.raises(ValueError):display.managed_path()
    profile=tmp_path/'bot-desktop'/'browser-profile';(profile/'Default').mkdir(parents=True);profile.chmod(0o700)
    monkeypatch.setattr(desktop_profile,'profile_dir',lambda:profile)
    assert display.managed_path()==profile
    monkeypatch.setattr(cfg,'personal_browser_enabled',lambda:False)
    with pytest.raises(ValueError):display.managed_path()


def test_no_untargeted_picker():
    spec,error=room.display_spec(None,'window',dict(text='Mostre a janela'))
    assert spec is None and error=='window_target_required'


def test_wrong_account_never_offers_video(monkeypatch,tmp_path):
    from browser import desktop_profile
    from playwright.sync_api import Route
    import shutil
    executable=shutil.which('google-chrome-stable')
    if not executable:pytest.skip('sandboxed Chrome needed')
    monkeypatch.setattr(desktop_profile,'executable',lambda:executable)
    monkeypatch.setattr(cfg,'personal_browser_enabled',lambda:True)
    home=cfg.path().parent.parent
    profile=home/'bot-desktop'/'test-profile';(profile/'Default').mkdir(parents=True);profile.chmod(0o700)
    monkeypatch.setattr(desktop_profile,'profile_dir',lambda:profile)
    monkeypatch.setattr(display.socket,'getaddrinfo',lambda *a,**kw:[(0,0,0,'',('93.184.216.34',443))])
    def offline(route,**kw):
        route.fulfill(content_type='text/html',body='<meta name="user-login" content="someone"><p>expected</p>')
    monkeypatch.setattr(Route,'continue_',offline)
    src=display.DisplayTransport(dict(kind='web',managed=True,url='https://github.com/',account='expected'))
    src.start()
    try:
        assert src.done.wait(12) and not src.offer and not src.verified and src.error=='account_unverified'
    finally:src.stop()


def test_google_account_label_with_subscription():
    from playwright.sync_api import sync_playwright
    from google_meet_plugin.meet_bot import chromium_executable
    with sync_playwright() as pw:
        b=pw.chromium.launch(executable_path=chromium_executable())
        try:
            pg=b.new_page()
            pg.route('**/*',lambda r:r.fulfill(content_type='text/html',body='<a href="https://accounts.google.com/SignOutOptions" aria-label="Conta do Google: Example \n(example@test.invalid), assinatura do Google">Profile</a>'))
            pg.goto('https://www.google.com/')
            assert display.account_matches(pg,'Example@test.invalid')
            assert not display.account_matches(pg,'ample@test.invalid')
            assert not display.account_matches(pg,'other@test.invalid')
            pg.locator('a').evaluate("el=>el.href='https://example.org/SignOutOptions'")
            assert not display.account_matches(pg,'example@test.invalid')
        finally:b.close()


def test_managed_launch_defaults_to_default_profile(tmp_path,monkeypatch):
    from browser import desktop_profile
    from bots.desktop import lease
    monkeypatch.setattr(display,'managed_path',lambda:tmp_path)
    (tmp_path/'Default').mkdir()
    monkeypatch.delenv('MEET_WORK_CHROME_PROFILE',raising=False)
    monkeypatch.setattr(desktop_profile,'executable',lambda:'chrome')
    monkeypatch.setattr(lease,'assert_agent_may_act',lambda:SimpleNamespace(epoch=1))
    launch={}
    def start(path,**kwargs):
        launch.update(kwargs)
        return SimpleNamespace(pages=[],close=lambda:None)
    src=display.DisplayTransport(dict(kind='web',managed=True,account='demo'))
    monkeypatch.setattr(src,'_stream_tab',lambda:None)
    src._managed(SimpleNamespace(chromium=SimpleNamespace(launch_persistent_context=start)),['--test-flag'])
    assert '--profile-directory=Default' in launch['args'] and '--test-flag' in launch['args']


def test_managed_launch_accepts_configured_existing_profile(tmp_path,monkeypatch):
    from browser import desktop_profile
    from bots.desktop import lease
    monkeypatch.setattr(display,'managed_path',lambda:tmp_path)
    (tmp_path/'Profile 2').mkdir()
    monkeypatch.setenv('MEET_WORK_CHROME_PROFILE','Profile 2')
    monkeypatch.setattr(desktop_profile,'executable',lambda:'chrome')
    monkeypatch.setattr(lease,'assert_agent_may_act',lambda:SimpleNamespace(epoch=1))
    launch={}
    def start(path,**kwargs):
        launch.update(kwargs)
        return SimpleNamespace(pages=[],close=lambda:None)
    src=display.DisplayTransport(dict(kind='web',managed=True,account='demo'))
    monkeypatch.setattr(src,'_stream_tab',lambda:None)
    src._managed(SimpleNamespace(chromium=SimpleNamespace(launch_persistent_context=start)),['--test-flag'])
    assert '--profile-directory=Profile 2' in launch['args']


@pytest.mark.parametrize('name',['../Default','/tmp/profile','Profile/2',r'Profile\\2','..',''])
def test_configured_profile_rejects_path_traversal_and_missing(name,tmp_path,monkeypatch):
    monkeypatch.setattr(display,'managed_path',lambda:tmp_path)
    monkeypatch.setenv('MEET_WORK_CHROME_PROFILE',name)
    with pytest.raises(ValueError,match='profile_unavailable'):
        display.managed_profile_directory()


def test_managed_path_allows_configured_existing_profile_not_default(monkeypatch,tmp_path):
    from browser import desktop_profile
    monkeypatch.setenv('HERMES_HOME',str(tmp_path));monkeypatch.setattr(cfg,'personal_browser_enabled',lambda:True)
    profile=tmp_path/'bot-desktop'/'browser-profile';(profile/'Profile 2').mkdir(parents=True);profile.chmod(0o700)
    monkeypatch.setenv('MEET_WORK_CHROME_PROFILE','Profile 2')
    monkeypatch.setattr(desktop_profile,'profile_dir',lambda:profile)
    assert display.managed_path()==profile


def test_worker_stream_and_loss(monkeypatch):
    from google_meet_plugin import meeting_host
    def source(spec,cancel):
        yield b'first';yield b'second'
        raise ValueError('source_lost')
    monkeypatch.setattr(meeting_host,'host_frames',source)
    src=display.DisplayTransport(dict(kind='host',pid=32,window_id=1));src.start()
    assert src.frames.get(timeout=2)==b'first' and src.frames.get(timeout=2)==b'second'
    assert src.done.wait(2) and src.error=='source_lost'
