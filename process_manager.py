"""Subprocess lifecycle manager for the google_meet bot.

One active meeting at a time, recorded in ``$HERMES_HOME/workspace/meetings/.active.json``
(``pid, meeting_id, out_dir, url, started_at, session_id, log_path, mode``) so tool calls
across turns can find the bot. The bot is a detached subprocess reached via files only
(``<meeting-id>/status.json``, ``<meeting-id>/transcript.txt``), so the agent loop can't block.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import signal
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any, Dict, Optional

from hermes_constants import get_hermes_home
from ._jsonfile import say_queue_lock

from utils import atomic_json_write


def _root() -> Path:
    return Path(get_hermes_home()) / "workspace" / "meetings"


def auth_state_path() -> Path:
    return _root() / "auth.json"


def _active_file() -> Path:
    return _root() / ".active.json"


def _read_active() -> Optional[dict[str, Any]]:
    p = _active_file()
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8-sig"))
    except Exception:
        return None


def _write_active(data: dict[str, Any]) -> None:
    atomic_json_write(_active_file(), data)


def _pid_alive(pid: int) -> bool:
    # Not ``os.kill(pid, 0)``: on Windows that can kill the target (bpo-14484).
    from gateway.status import _pid_exists
    return bool(pid) and _pid_exists(pid)


def _kill(pid: int, sig) -> None:
    with contextlib.suppress(ProcessLookupError):
        os.kill(pid, sig)


_NO_ACTIVE = {"ok": False, "reason": "no active meeting"}

# The bot runs as its own interpreter. An installed plugin is not an importable top-level package there, so
# the child mounts this directory as the package ``google_meet_plugin`` (its ``__init__`` is not run: the bot
# needs none of the tool or CLI registration) and runs ``meet_bot`` as ``__main__``.
_BOT_BOOTSTRAP = (
    "import runpy, sys, types; pkg = types.ModuleType('google_meet_plugin'); pkg.__path__ = [sys.argv[1]]; "
    "sys.modules['google_meet_plugin'] = pkg; runpy.run_module('google_meet_plugin.meet_bot', run_name='__main__')"
)
_PYTHON_RE = re.compile(r"python(?:\d+(?:\.\d+)*)?w?(?:\.exe)?")


def _bot_argv() -> list[str]:
    return [sys.executable, "-P", "-c", _BOT_BOOTSTRAP, str(Path(__file__).resolve().parent)]


def _pid_is_recorded_bot(pid: int, record: dict[str, Any]) -> bool:
    """Whether *pid* is still the bot *record* started, so a pid the OS reused is never signalled.
    Start fingerprints are opaque host-native values, not wall-clock seconds; a record with one fails
    closed when the live value differs or cannot be read."""
    if not _pid_alive(pid):
        return False
    from gateway.status import get_process_start_time

    recorded_start = record.get("pid_start_time")
    if recorded_start is not None:
        return type(recorded_start) is int and get_process_start_time(pid) == recorded_start
    # A record from before the fingerprint: match the exact bot argv, this plugin's bootstrap or core's
    # bundled ``-m plugins.google_meet.meet_bot``. Another process merely mentioning meet_bot is left alone.
    import psutil

    try:
        argv = psutil.Process(pid).cmdline()
    except psutil.Error:
        return False
    if not argv or _PYTHON_RE.fullmatch(Path(argv[0]).name.lower()) is None:
        return False
    return argv[1:] in (_bot_argv()[1:], ["-m", "plugins.google_meet.meet_bot"])


def plugin_setting(key: str) -> str:
    """A string setting from the active profile's ``plugins.entries.google-meet.settings`` ("" when unset)."""
    from hermes_cli.config import load_config_readonly

    value = load_config_readonly()
    entries=((value or {}).get('plugins') or {}).get('entries') or {}
    slug='google-meet-2' if isinstance(entries,dict) and 'google-meet-2' in entries else 'google-meet'
    for part in ("plugins", "entries", slug, "settings", key):
        if not isinstance(value, dict):
            return ""
        value = value.get(part)
    return value.strip() if isinstance(value, str) else ""


def start(url: str, **kwargs) -> dict[str, Any]:
    # Calendar, shortcut and agent may all fire for the same event.
    from ._jsonfile import say_queue_lock
    _root().mkdir(parents=True,exist_ok=True,mode=0o700)
    with say_queue_lock(_root()/'.launch'):
        return _start(url, **kwargs)


def _start(url: str, *, out_dir: Optional[Path] = None, headed: bool = False,
          auth_state: Optional[str] = None, guest_name: str = "Hermes Agent", duration: Optional[str] = None,
          session_id: Optional[str] = None, mode: str = "transcribe", realtime_model: Optional[str] = None,
          realtime_voice: Optional[str] = None, realtime_instructions: Optional[str] = None,
          realtime_api_key: Optional[str] = None, people=None, consent=False, voice=False, duplex=False,
          owner_pair=False, local_search=False, room_tools=(), room_mode='') -> dict[str, Any]:
    """Spawn the meet_bot subprocess for *url*, stopping any running bot first (one active meeting)."""
    from .meet_bot import _is_safe_meet_url, _meeting_id_from_url
    if mode not in ('edi', 'codex-live', 'transcribe', 'realtime', 'room'):
        return {'ok': False, 'error': 'invalid meeting mode'}
    dedicated = mode in ('edi', 'codex-live', 'room')
    if type(owner_pair) is not bool or (owner_pair and (duplex is not True or people!=2)):
        return {'ok':False,'error':'Owner pair requires verified private duplex'}
    if type(duplex) is not bool or (duplex and (mode!='room' or people not in (None,2) or voice is not True or consent is not True)):
        return {'ok':False,'error':'Duplex requires consent and Live voice; omit the fixed roster for groups'}
    if type(local_search) is not bool or (local_search and (mode!='room' or (people is not None and not owner_pair) or not duplex)):
        return {'ok':False,'error':'invalid_local_scope'}
    if room_mode not in ('','full','web') or (room_mode and (not local_search or people is not None or room_tools)):
        return {'ok':False,'error':'invalid_room_mode'}
    if room_tools:
        from .meeting_config import room_toolsets
        if not local_search or people is not None or room_tools!=room_toolsets():
            return {'ok':False,'error':'invalid_room_tools'}
    if mode == 'room' and ((people is not None and (type(people) is not int or not 2 <= people <= 8)) or consent is not True
                           or type(voice) is not bool or out_dir is not None):
        return {'ok': False, 'error': 'Room requires consent; optional fixed roster must be 2-8'}
    if dedicated:
        from .edi_live import valid_room, profile, Refused
        from .meet_bot import _parse_duration
        if auth_state or headed or not valid_room(url):
            return {'ok': False, 'error': 'Expected dedicated Chrome and plain Meet room URL'}
        duration = duration or ('5m' if mode == 'codex-live' else '1h')
        parsed_duration = _parse_duration(duration) or 0
        shortcut_room = mode == 'room' and room_mode in ('full', 'web')
        valid_duration = isinstance(duration, str) and bool(re.fullmatch(r'(?:0m|[1-9][0-9]*[smh])', duration))
        if not valid_duration or parsed_duration < 0 or (parsed_duration == 0 and not shortcut_room) or (parsed_duration > 7200 and not shortcut_room):
            return {'ok': False, 'error': 'Provide a positive duration; only the interactive room shortcut may be unlimited or exceed 2h'}
        try:
            profile()
        except Refused as exc:
            return {'ok': False, 'error': str(exc)}
    if not _is_safe_meet_url(url):
        return {"ok": False, "error": "refusing: only https://meet.google.com/ URLs are allowed. got: " + repr(url)}
    previous=_read_active() or {}
    if _pid_alive(int(previous.get("pid", 0))) and not _room_released(previous):
        if dedicated or (_read_active() or {}).get('mode') in ('edi', 'codex-live', 'room'):
            return {'ok': False, 'error': 'A meeting is active. Stop it explicitly first.'}
        stopped = stop(reason="replaced by new meet_join")
        if stopped.get("stillAlive"):
            return {
                "ok": False,
                "error": stopped.get("reason") or "previous meeting worker is still shutting down",
                "stillAlive": bool(stopped.get("stillAlive")),
                "pid": stopped.get("pid"),
            }
    meeting_id = _meeting_id_from_url(url)
    out = out_dir or (_root() / (meeting_id + '-' + uuid.uuid4().hex[:12] if dedicated else meeting_id))
    out.mkdir(mode=0o700 if dedicated else 0o777, parents=True, exist_ok=True)
    # Wipe stale files from a previous run of this meeting id.
    for name in ("transcript.txt", "status.json"):
        with contextlib.suppress(OSError):
            (out / name).unlink()
    # The bot acts for the served profile: its home, none of the launch profile's .env residue, no
    # inherited provider credentials (only the key resolved below). It runs this same interpreter,
    # so it keeps the launcher-composed PYTHONPATH (Hermes tree + deps) the sanitizer strips.
    from tools.environments.local import served_profile_child_env
    env = {**served_profile_child_env(), "HERMES_MEET_URL": url, "HERMES_MEET_OUT_DIR": str(out),
           "HERMES_MEET_GUEST_NAME": guest_name}
    env["_HERMES_MEET_CAPTION_LANGUAGE"] = plugin_setting("caption_language")
    if mode == 'room':
        env['HERMES_MEET_PEOPLE'] = 'auto' if people is None else str(people)
        env['HERMES_MEET_ROOM_MODE'] = room_mode
        env['HERMES_MEET_ROOM_TOOLS'] = ','.join(room_tools)
        env['HERMES_MEET_LOCAL_SEARCH'] = '1' if local_search else '0'
        env['HERMES_MEET_ROOM_VOICE'] = '1' if voice else '0'
        env['HERMES_MEET_ROOM_DUPLEX'] = '1' if duplex else '0'
        env['HERMES_MEET_OWNER_PAIR'] = '1' if owner_pair else '0'
    if os.environ.get("PYTHONPATH"):
        env["PYTHONPATH"] = os.environ["PYTHONPATH"]
    for value, var in (
        (headed and "1", "HERMES_MEET_HEADED"),
        (auth_state, "HERMES_MEET_AUTH_STATE"),
        (duration, "HERMES_MEET_DURATION"),
        (mode, "HERMES_MEET_MODE"),  # bot defaults to transcribe when unset (v1 behavior)
        (realtime_model, "HERMES_MEET_REALTIME_MODEL"),
        (realtime_voice, "HERMES_MEET_REALTIME_VOICE"),
        (realtime_instructions, "HERMES_MEET_REALTIME_INSTRUCTIONS")):
        if value:
            env[var] = value
    # Resolve the realtime key at SPAWN time in the parent, where the profile secret scope
    # (a contextvar) is installed; the detached child inherits env, not scope.
    if dedicated:
        realtime_api_key = None
        for key in ('OPENAI_API_KEY', 'HERMES_MEET_REALTIME_KEY', 'HERMES_MEET_AUTH_STATE'):
            env.pop(key, None)
    elif not realtime_api_key:
        from agent.secret_scope import get_secret
        realtime_api_key = get_secret("HERMES_MEET_REALTIME_KEY") or get_secret("OPENAI_API_KEY")
    if realtime_api_key:
        env["HERMES_MEET_REALTIME_KEY"] = realtime_api_key
    log_path = out / "bot.log"
    # Detach: stdout/stderr → log file, new session so parent signals don't propagate.
    with open(log_path, "ab", buffering=0) as log_fh:
        proc = subprocess.Popen(_bot_argv(),
                                stdin=subprocess.DEVNULL,
                                # detached-spawn: ok — reached via files across turns, stopped by meet_leave (pid in .active.json)
                                stdout=log_fh, stderr=subprocess.STDOUT, env=env, start_new_session=True,
                                close_fds=True)
    from gateway.status import get_process_start_time
    record = {"pid": proc.pid, "pid_start_time": get_process_start_time(proc.pid),
              "meeting_id": meeting_id, "out_dir": str(out), "url": url,
              "started_at": time.time(), "session_id": session_id, "log_path": str(log_path), "mode": mode, "room_mode":room_mode}
    _write_active(record)
    return {"ok": True, **record}


def status() -> dict[str, Any]:
    """Return the current meeting state, or ``{"ok": False, "reason": ...}``."""
    active = _read_active()
    if not active:
        return dict(_NO_ACTIVE)
    pid = int(active.get("pid", 0))
    alive = _pid_is_recorded_bot(pid, active) if pid else False

    status_path = Path(active.get("out_dir", "")) / "status.json"
    bot_status: dict[str, Any] = {}
    if status_path.is_file():
        try:
            bot_status = json.loads(status_path.read_text(encoding="utf-8-sig"))
        except Exception:
            pass

    return {
        "ok": True,
        "alive": alive,
        "pid": pid,
        "meetingId": active.get("meeting_id"),
        "url": active.get("url"),
        "startedAt": active.get("started_at"),
        "outDir": active.get("out_dir"),
        "sessionId": active.get("session_id"),
        **bot_status,
    }


def transcript(last: Optional[int] = None) -> dict[str, Any]:
    """Read the current transcript file (empty result if the bot hasn't written one yet)."""
    active = _read_active()
    if not active:
        return dict(_NO_ACTIVE)
    tp = Path(active.get("out_dir", "")) / "transcript.txt"
    if not tp.is_file():
        return {
            "ok": True,
            "meetingId": active.get("meeting_id"),
            "lines": [],
            "total": 0,
            "path": str(tp),
        }
    text = tp.read_text(encoding="utf-8-sig", errors="replace")
    all_lines = [ln for ln in text.splitlines() if ln.strip()]
    return {"ok": True, "meetingId": active.get("meeting_id"),
            "lines": all_lines[-last:] if last else all_lines, "total": len(all_lines), "path": str(tp)}


def enqueue_say(text: str) -> dict[str, Any]:
    """Append a ``say`` request to ``<out_dir>/say_queue.jsonl``.
    Refused when no meeting is active or the active bot is transcribe-only."""
    text = (text or "").strip()
    if not text:
        return {"ok": False, "reason": "text is required"}
    active = _read_active()
    if not active:
        return dict(_NO_ACTIVE)
    if active.get('mode')=='room':
        return {'ok':False,'reason':'This is a room, not a transcription session. Use meet_present action=chat for chat; voice replies are delivered by the room.'}
    if active.get('mode') == 'codex-live':
        current = status()
        if not current.get('alive') or not current.get('realtimeReady'):
            return {'ok': False, 'reason': 'Live voice is not connected'}
    elif active.get("mode") != "realtime":
        return {"ok": False, "reason": ("active meeting is in transcribe mode — pass mode='realtime' "
                                        "to meet_join to enable agent speech")}
    out_dir = Path(active.get("out_dir", ""))
    if not out_dir.is_dir():
        return {"ok": False, "reason": f"out_dir missing: {out_dir}"}
    queue_path = out_dir / "say_queue.jsonl"
    entry = {"id": uuid.uuid4().hex[:12], "text": text}
    with say_queue_lock(queue_path), queue_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
    return {"ok": True, "meetingId": active.get("meeting_id"), "enqueued_id": entry["id"],
            "queue_path": str(queue_path)}


def _room_released(active):
    # Only after the dedicated context closed; a draining job owns no Meet profile.
    if active.get('mode')!='room' or not active.get('room_mode'):return False
    try:
        data=json.loads((Path(active['out_dir'])/'status.json').read_text(encoding='utf8'))
        return data.get('pid')==active.get('pid') and data.get('exited') is True and data.get('inCall') is False
    except (KeyError,OSError,ValueError,TypeError):return False


def stop(*, reason: str = "requested") -> dict[str, Any]:
    """Close media. Numeric room workers may outlive a call to finish accepted jobs."""
    active = _read_active()
    if not active:
        return dict(_NO_ACTIVE)
    pid = int(active.get("pid", 0))
    out_dir = active.get("out_dir")
    numeric=active.get('mode')=='room' and active.get('room_mode') in ('full','web')
    if _pid_is_recorded_bot(pid, active) and not (numeric and _room_released(active)):
        _kill(pid, signal.SIGTERM)
        for _ in range(20):
            if not _pid_is_recorded_bot(pid, active) or (numeric and _room_released(active)):
                break
            time.sleep(0.5)
        else:
            if _pid_is_recorded_bot(pid, active):
                if numeric:
                    return dict(ok=False,stillAlive=True,pid=pid,reason='room shutdown pending; work retained')
                _kill(pid, signal.SIGKILL)  # windows-footgun: ok — POSIX-only plugin (google_meet registers no-op on Windows; see __init__.py)
                for _ in range(10):
                    if not _pid_is_recorded_bot(pid, active):
                        break
                    time.sleep(0.2)
                else:
                    # Retain active.json while the worker is still alive so later start/stop calls keep tracking it (#720).
                    return {
                        "ok": False,
                        "stillAlive": True,
                        "pid": pid,
                        "reason": "active meeting worker did not exit before stop deadline",
                        "meetingId": active.get("meeting_id"),
                        "transcriptPath": str(Path(out_dir) / "transcript.txt") if out_dir else None,
                    }
    if _read_active()==active:_active_file().unlink(missing_ok=True)
    return {"ok": True, "reason": reason, "meetingId": active.get("meeting_id"),
            "transcriptPath": str(Path(out_dir) / "transcript.txt") if out_dir else None}
