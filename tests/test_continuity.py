import pytest

from google_meet_plugin import meeting_continuity as continuity


class Page:
    def __init__(self):
        self.calls = []
        self.connected = False
        self.active = False
        self.limited = False
        self.delay = None

    def wait_for_function(self,*a,**k): pass

    def evaluate(self, expression, arg=None):
        self.calls.append((expression, arg))
        if expression == "__edi.enable(false)":
            self.active = False
        elif expression == "window.__edi.offer()":
            self.limited=False
            return "offer"
        elif expression.startswith("s=>window.__edi.answer"):
            self.connected = True
        elif "__edi.ready()" in expression:
            return {"ready": self.connected, "limited": self.limited,
                    "active": self.active, "delay": self.delay}
        elif expression.startswith("__edi.enable("):
            self.active = "true" in expression
        return None


def test_start_keeps_gate_closed_and_returns_online(monkeypatch):
    page = Page()
    monkeypatch.setattr(continuity.live, "exchange", lambda offer, state=None: "answer")
    link = continuity.VoiceLink(page, object(), True)

    assert link.start() is True
    assert page.active is False
    assert link.status()["online"] is True
    assert "account" not in link.status()


def test_tick_waits_after_transport_loss_without_reopening_gate(monkeypatch):
    page = Page()
    now = [10.0]
    attempts = []
    monkeypatch.setattr(continuity.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(continuity.live, "exchange", lambda offer, state=None: attempts.append(offer) or "answer")
    link = continuity.VoiceLink(page, object(), True)
    assert link.start()
    page.connected = False
    assert link.tick() is False
    assert link.tick() is False
    assert len(attempts) == 1
    now[0] += 2
    assert link.tick() is True
    assert page.active is False


def test_tick_respects_retry_after_rate_limit(monkeypatch):
    page = Page()
    now = [100.0]
    attempts = []
    monkeypatch.setattr(continuity.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(continuity.time, "time", lambda: 100.0)
    def exchange(offer, state=None):
        attempts.append(offer)
        if len(attempts) == 1:
            raise continuity.live.LiveLimit("http", 4)
        return "answer"
    monkeypatch.setattr(continuity.live, "exchange", exchange)
    link = continuity.VoiceLink(page, object(), True)

    assert link.start() is False
    assert link.status()["failure"] == "rate_limit"
    now[0] += 3
    assert link.tick() is False
    assert len(attempts) == 1
    now[0] += 1
    assert link.tick() is True
    assert page.active is False


def test_status_never_exposes_provider_error(monkeypatch):
    page = Page()
    monkeypatch.setattr(continuity.live, "exchange", lambda *a, **k: (_ for _ in ()).throw(OSError("secret")))
    link = continuity.VoiceLink(page, object(), False)
    assert link.start() is False
    assert link.status()["failure"] == "transport"
    assert "secret" not in repr(link.status())
