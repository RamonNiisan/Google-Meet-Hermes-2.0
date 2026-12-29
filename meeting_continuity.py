"""Safe reconnect loop for the existing Meet/Live bridge.

The caller owns microphone activation, audience verification, and duplex enablement.
"""
from __future__ import annotations

import re
import time

from . import edi_live as live


class VoiceLink:
    """Reconnect Live transport without opening the Meet audio gate."""

    def __init__(self, page, state, duplex):
        self.page = page
        self.state = state
        self.duplex = bool(duplex)
        self._online = False
        self._retry_at = 0.0
        self._failure = None
        self._started = False
        self._detail = self._last_failure = None

        self._retries = 0
        self._probes = 0
        self._probing = False
        self._manual_after = 0.0
        self._not_found = 0

    def _down(self, exc):
        self._online = False
        # Never keep a possibly live media path if the controller lost contact.
        self.page.evaluate('__edi.enable(false)')
        self._failure = 'transport'
        delay = 2 ** (self._retries + 1)
        if isinstance(exc, live.LiveLimit):
            self._failure = 'rate_limit'
            retry_at = exc.retry_at
            route = getattr(self.state, '_live_route', None)
            if route and self._retries < 3:
                try:
                    retry_at = route.limited(retry_at)
                except Exception:
                    retry_at = None  # No independent fallback or raw provider error.
            delay = max(delay, retry_at - time.time()) if retry_at is not None else float('inf')
        elif isinstance(exc, live.Refused):
            self._failure = 'webrtc'
            if not re.fullmatch(r'voice_channel_changed|codex_exchange_(?:failed|404|408|5\d\d)',str(exc)):
                delay = float('inf')
        self._detail = self._failure
        if isinstance(exc,live.Refused) and re.fullmatch(
                r'codex_exchange_(?:failed|[1-5]\d\d)|voice_channel_changed|no_eligible_live_login|'
                r'unknown_live_identity|live_identity_changed|codex_login_required|unexpected_wire_protocol',str(exc)):
            self._detail = str(exc)
        self._last_failure = self._detail
        self._not_found = self._not_found+1 if self._detail=='codex_exchange_404' else 0
        route = getattr(self.state,'_live_route',None)
        self._probing = self._detail=='codex_exchange_404' and self._retries>=3 and self._probes<2
        if self._not_found>=2 and route and (self._retries<3 or self._probing):
            route.reselect=True
        self._retry_at = time.monotonic() + delay if self._retries < 3 else float('inf')
        if self._probing:
            self._retry_at = time.monotonic() + (30,90)[self._probes]
        return False

    def retry(self):
        # Operator may advance a transient retry, never an access or rate limit.
        now = time.monotonic()
        if not self._started or self._online or now < self._manual_after:
            return False
        if not re.fullmatch(r'transport|voice_channel_changed|codex_exchange_(?:failed|404|408|5\d\d)',self._detail or ''):
            return False
        self._manual_after = now + 15
        self._probing = False
        self._retry_at = now
        return True

    def _connect(self):
        try:
            self.page.evaluate('__edi.enable(false)')
            live.connect(self.page, relay=self.duplex, state=self.state)
        except Exception as exc:
            return self._down(exc)
        self._failure = None
        self._detail = None
        self._online = True
        self._not_found = 0
        self._retry_at = 0.0
        return True

    def start(self):
        if self._started:
            return self.tick()
        self._started = True
        return self._connect()

    def tick(self):
        if not self._started:
            return self.start()
        if self._online:
            try:
                live.check_voice(self.page,self.duplex)
                return True
            except Exception as exc:
                return self._down(exc)
        if time.monotonic() < self._retry_at:
            return False
        if self._probing:
            self._probes += 1
            self._probing = False
        elif self._retries < 3:
            self._retries += 1
        return self._connect()

    def status(self):
        return {'online':self._online, 'failure':self._failure, 'retries':self._retries,
                'probing':self._probing, 'probes':self._probes,
                'detail':self._detail, 'lastFailure':self._last_failure,
                'poolRotations':getattr(getattr(self.state, '_live_route', None), 'rotations', 0),
                'retry_waiting':not self._online and self._retry_at != float('inf')}
