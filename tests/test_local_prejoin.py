"""Local regressions for early Meet refusal and pre-join state."""
import json

import pytest
from playwright.sync_api import sync_playwright
from google_meet_plugin import meet_bot as bot


def test_use_browser_version():
    assert 'user_agent' not in bot._CONTEXT_ARGS


@pytest.mark.parametrize('html, reason, clicked, waiting', [
    ("You can't join this video call", 'denied', False, False),
    ('<p>Loading</p>', 'prejoin_timeout', False, False),
    ('<button>Ask to join</button>', None, True, True),
    ('<button>Join now</button>', None, True, False),
])
def test_join_status(tmp_path, html, reason, clicked, waiting):
    state = bot._BotState(tmp_path, 'abc-defg-hij', 'https://meet.google.com/abc-defg-hij')
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=bot.chromium_executable())
        try:
            page = browser.new_page()
            page.set_content(html)
            page.evaluate("document.addEventListener('click',()=>{window.didClick=true})")
            bot._join(page, bot._BotConfig(guest_name='EDI'), state, timeout=0)
            assert bool(page.evaluate('window.didClick')) is clicked
            info = json.loads(state.status_path.read_text())
            assert info['leaveReason'] == reason
            assert bool(info['joinAttemptedAt']) is clicked
            assert info['lobbyWaiting'] is waiting
            assert not info['inCall'] and not info['captioning']
        finally:
            browser.close()
