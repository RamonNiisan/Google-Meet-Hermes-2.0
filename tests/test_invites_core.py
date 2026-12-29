from argparse import ArgumentParser, Namespace
from datetime import datetime, timezone, timedelta
import json

from google_meet_plugin import meeting_invites as mi


def test_register_adds_invites_parser():
    parser = ArgumentParser()
    subs = parser.add_subparsers()
    mi.register(subs)
    args = parser.parse_args(["invites", "list"])
    assert args.invites_command == "list"


def test_manual_schedule_dry_run_and_persistent_dedup(tmp_path, monkeypatch):
    monkeypatch.setattr(mi, "_data_dir", lambda: tmp_path)
    when = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    args = Namespace(invites_command="add", when=when, url="https://meet.google.com/abc-defg-hij",
                     room="abc-defg-hij", people=3, consent=True, voice=False, duplex=False, dry_run=True)
    result = mi.command(args)
    assert result["ok"] and result["dry_run"]
    assert not (tmp_path / "invites.json").exists()
    args.dry_run = False
    first = mi.command(args)
    second = mi.command(args)
    assert first["ok"] and second["duplicate"]


def test_consent_marker_is_exact_and_room_scoped():
    assert mi._has_consent("EDI-MEET-CONSENT:abc-defg-hij", "abc-defg-hij")
    assert not mi._has_consent("EDI-MEET-CONSENT:other-room", "abc-defg-hij")
    assert not mi._has_consent("please join https://meet.google.com/abc-defg-hij", "abc-defg-hij")


def test_cancel_persisted_invite(tmp_path, monkeypatch):
    monkeypatch.setattr(mi, "_data_dir", lambda: tmp_path)
    when = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    created = mi.command(Namespace(invites_command="add", when=when, url="https://meet.google.com/abc-defg-hij",
                                   room="abc-defg-hij", people=2, consent=True, voice=False, duplex=False, dry_run=False))
    cancelled = mi.command(Namespace(invites_command="cancel", invite_id=created["id"], dry_run=False))
    assert cancelled["ok"] and cancelled["status"] == "cancelled"


def test_duplex_requires_explicit_authorized_pair():
    base = {"people": 2, "consent": True, "duplex": True, "url": "https://meet.google.com/abc-defg-hij",
            "room": "abc-defg-hij", "when": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()}
    assert mi._validate_invite(base) == "duplex requires an explicitly authorized pair"
    base["pair_authorized"] = True
    assert mi._validate_invite(base) is None
    base["people"] = 3
    assert mi._validate_invite(base) == "duplex requires an explicitly authorized pair"
