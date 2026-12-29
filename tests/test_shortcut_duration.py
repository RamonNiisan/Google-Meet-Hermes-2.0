from google_meet_plugin import meeting_config as cfg


def _run_shortcut(monkeypatch, duration):
    answers = iter(['https://meet.google.com/abc-defg-hij', duration, '1'])
    monkeypatch.setattr('builtins.input', lambda _: next(answers))
    monkeypatch.setattr(cfg, 'launch', lambda *a, **kw: {'ok': True, 'dryRun': True, 'args': a, 'kwargs': kw})
    return cfg.shortcut(dry=True)


def test_empty_duration_selects_unlimited(monkeypatch):
    result = _run_shortcut(monkeypatch, '')
    assert result['ok']
    assert result['args'][6] == '0m'


def test_zero_selects_unlimited(monkeypatch):
    result = _run_shortcut(monkeypatch, '0')
    assert result['ok']
    assert result['args'][6] == '0m'


def test_sem_limite_selects_unlimited(monkeypatch):
    result = _run_shortcut(monkeypatch, 'sem limite')
    assert result['ok']
    assert result['args'][6] == '0m'


def test_shortcut_accepts_positive_duration_above_two_hours(monkeypatch):
    result = _run_shortcut(monkeypatch, '180')
    assert result['ok']
    assert result['args'][6] == '180m'


def test_launch_dry_run_accepts_unlimited_and_long_shortcut_durations():
    for duration in ('0m', '180m','12000m'):
        result = cfg.launch(
            'https://meet.google.com/abc-defg-hij', None, True, True, True, False,
            duration, dry=True, local_search=True, room_mode='full',
        )
        assert result['ok'] and result['duration'] == duration


def test_launch_keeps_legacy_duration_limit():
    result = cfg.launch(
        'https://meet.google.com/abc-defg-hij', None, True, False, False, False,
        '180m', dry=True,
    )
    assert not result['ok']
