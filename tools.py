"""Agent-facing tools for the google_meet plugin.

  meet_join        — join a Meet URL (locally, or on a remote node via node=<name>)
  meet_status      — bot liveness + transcript progress
  meet_transcript  — read the transcript (optional last-N)
  meet_leave       — signal the bot to leave cleanly
  meet_say         — speak text through the realtime bridge (mode='realtime' only)
"""

from __future__ import annotations

import json
from typing import Any, Dict, Optional

from . import process_manager as pm


def check_meet_requirements() -> bool:
    """True when the plugin can run LOCALLY: Linux/macOS + importable ``playwright``.
    Remote-node operation only needs ``websockets``; handlers relax this gate when a node is addressed."""
    import importlib.util
    import platform as _p
    return (_p.system().lower() in {"linux", "darwin"}
            and importlib.util.find_spec("playwright") is not None)


def resolve_node(node: str):
    """``(NodeClient, node_name)`` for *node* (``'auto'`` = the sole registered node), or ``(None, None)``."""
    from .node.registry import NodeRegistry
    from .node.client import NodeClient
    entry = NodeRegistry().resolve(node if node != "auto" else None)
    if entry is None:
        return None, None
    return NodeClient(url=entry["url"], token=entry["token"]), entry.get("name")


_NODE_PROP = {"type": "string"}


def _str(description: str) -> dict[str, Any]:
    return {"type": "string", "description": description}


def _schema(name: str, description: str, properties: dict[str, Any], required=None) -> dict[str, Any]:
    params: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        params["required"] = required
    params["additionalProperties"] = False
    return {"name": name, "description": description, "parameters": params}


MEET_JOIN_SCHEMA = _schema(
    "meet_join",
    "Use mode=room for a detached assistant with private minutes. Require explicit agreement to captions, "
    "processing and selected voice mode from everyone. Check meet_status before and after; never replace a call. "
    "Only use owner_pair if the owner confirmed privately they are the sole interlocutor. "
    "Legacy transcribe/realtime sessions follow the initiating chat and require separate disclosure.",
    {"url": _str("Full https://meet.google.com/... URL. Required."),
     "mode": {"type": "string", "enum": ["transcribe", "realtime", "edi", "codex-live", "room"],
              "description": ("transcribe (default): listen-only, scrape captions. "
                              "edi: dedicated local EDI Chrome with captions. codex-live: EDI Chrome, "
                              "two-way ChatGPT subscription audio, no caption file. Only for authorized "
                              "private tests with the owner; disclose audio processing first. Both local modes "
                              "require a plain meeting URL, no saved-auth, node or headed flags. "
                              "realtime: also enable agent speech via meet_say "
                              "(requires OpenAI Realtime key + platform audio bridge).")},
     "people": {"type":"integer","minimum":2,"maximum":8,"description":"Omit for shared meetings. Legacy fixed roster only."},
     "consent": {"type":"boolean","description":"Prior consent of everyone to storage and processing"},
     "voice": {"type":"boolean","description":"Live output only unless duplex"},
     "duplex": {"type":"boolean","description":"With consent of all participants: send room audio to OpenAI. Omit people for shared conversations."},
     "owner_pair": {"type":"boolean","description":"Independently verified sole owner in private duplex"},
     "guest_name": _str("Display name to use when joining as guest. Omit to use the configured default."),
     "duration": _str("Optional max duration before auto-leave (e.g. '30m', "
                      "'2h', '90s'). Omit to stay until meet_leave is called."),
     "headed": {"type": "boolean",
                "description": "Run Chromium headed instead of headless (debug only). Default false."},
     "use_saved_auth": {
         "type": "boolean",
         "description": (
             "Opt in to join locally using the Google session saved by `hermes meet auth` "
             "(default false: join as a guest with `guest_name`). When true, the bot appears "
             "as the user's Google account instead of `guest_name`; fails if no saved auth "
             "file exists or when `node` is set (remote nodes are not supported yet)."
         ),
     },
     "node": _str("Name of a registered remote node to run the bot on (useful when the gateway "
                  "runs on a headless Linux box but the user's Chrome with a signed-in Google "
                  "profile lives on their Mac). Pass 'auto' to use the single registered node. "
                  "Default: run locally. Nodes are approved via `hermes meet node approve`.")},
    required=["url"])

MEET_STATUS_SCHEMA = _schema(
    "meet_status",
    "Report the current Meet session state — whether the bot is alive, has joined, is sitting "
    "in the lobby, number of transcript lines captured, and last-caption timestamp.",
    {"node": _NODE_PROP})

MEET_TRANSCRIPT_SCHEMA = _schema(
    "meet_transcript",
    "Read the scraped transcript for the active Meet session. Returns "
    "full transcript unless 'last' is set, in which case returns the last N lines only.",
    {"last": {"type": "integer",
              "description": ("Optional: return only the last N caption lines. Useful "
                              "for polling during a meeting without re-reading the whole transcript."),
              "minimum": 1},
     "node": _NODE_PROP})

MEET_LEAVE_SCHEMA = _schema(
    "meet_leave",
    "Leave the active Meet call cleanly, stop caption scraping, and finalize the transcript "
    "file. Safe to call when no meeting is active — returns ok=false with a reason.",
    {"node": _NODE_PROP})

MEET_SAY_SCHEMA = _schema(
    "meet_say",
    "Speak text into the active Meet call. Requires the active meeting to have been joined "
    "with mode='realtime' or 'codex-live' (ChatGPT Live speakable context, not verbatim TTS). In realtime "
    "the text is queued to the bot's OpenAI Realtime session; the "
    "generated audio is streamed into Chrome's fake microphone via a virtual audio device "
    "(PulseAudio null-sink on Linux, BlackHole on macOS). Returns immediately — the actual "
    "speech lags by a couple of seconds.",
    {"text": _str("Text to speak."), "node": _NODE_PROP},
    required=["text"])


def _json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False)


def _err(msg: str, **extra) -> str:
    return _json({"success": False, "error": msg, **extra})


def _dispatch(node: Optional[str], op: str, remote, local) -> str:
    """Run *remote(client)* on the addressed node, else *local()*; wrap as a tool result."""
    if not node:
        res = local()
        return _json({"success": bool(res.get("ok")), **res})
    client, node_name = resolve_node(node)
    if client is None:
        return _err(f"no registered meet node matches {node!r} — "
                    "run `hermes meet node approve <name> <url> <token>` first")
    try:
        res = remote(client)
    except Exception as e:
        return _err(f"remote node {op} failed: {e}", node=node_name)
    return _json({"success": bool(res.get("ok")), "node": node_name, **res})


def handle_meet_join(args: dict[str, Any], **_kw) -> str:
    url = (args.get("url") or "").strip()
    if not url:
        return _err("url is required")
    mode = (args.get("mode") or "transcribe").strip().lower()
    if mode=='room':
        from .meeting_config import launch
        if any(args.get(k) for k in ('node','headed','guest_name','use_saved_auth')):
            return _err('Room requires dedicated local profile')
        result=launch(url,args.get('people'),args.get('consent'),args.get('voice',args.get('duplex',False)),
                      args.get('duplex',False),args.get('owner_pair',False),args.get('duration','30m'))
        return _json({'success':bool(result.get('ok')),**result})
    if mode not in {"transcribe", "realtime", "edi", "codex-live"}:
        return _err(f"invalid mode: {mode!r}")
    if mode in {'edi', 'codex-live'} and any(args.get(k) for k in ('use_saved_auth', 'node', 'headed', 'guest_name')):
        return _err('Dedicated Meet requires the local EDI profile only')
    use_saved_auth = args.get("use_saved_auth", False)
    if not isinstance(use_saved_auth, bool):
        return _err("use_saved_auth must be a boolean")
    node = args.get("node")
    if use_saved_auth and node:
        return _err("use_saved_auth is not supported with remote nodes yet — omit `node` to join locally")
    guest_name = str(args.get("guest_name") or "").strip() or pm.plugin_setting("guest_name") or "Hermes Agent"
    common: dict[str, Any] = dict(
        url=url, guest_name=guest_name,
        duration=str(args.get("duration")) if args.get("duration") else None,
        headed=bool(args.get("headed", False)), mode=mode)

    def _local():
        auth_state = None
        if use_saved_auth:
            auth_path = pm.auth_state_path()
            if not auth_path.is_file():
                return {"ok": False, "error": (
                    "use_saved_auth is true, but no saved Google auth state exists — "
                    "run `hermes meet auth` first, or omit use_saved_auth to join as a guest.")}
            auth_state = str(auth_path)
        if not check_meet_requirements():
            return {"ok": False, "error": (
                "google_meet plugin prerequisites missing — install with "
                "`hermes meet install`. Plugin is supported on Linux and macOS only.")}
        return pm.start(**common, auth_state=auth_state, session_id=_kw.get("session_id") or None)

    return _dispatch(node, "start_bot", lambda c: c.start_bot(**common), _local)


def handle_meet_status(args: dict[str, Any], **_kw) -> str:
    return _dispatch(args.get("node"), "status", lambda c: c.status(), pm.status)


def handle_meet_transcript(args: dict[str, Any], **_kw) -> str:
    try:
        last = int(args["last"]) if args.get("last") is not None else None
    except (TypeError, ValueError):
        last = None
    if last is not None and last < 1:
        last = None
    return _dispatch(args.get("node"), "transcript", lambda c: c.transcript(last=last),
                     lambda: pm.transcript(last=last))


def handle_meet_leave(args: dict[str, Any], **_kw) -> str:
    return _dispatch(args.get("node"), "stop", lambda c: c.stop(),
                     lambda: pm.stop(reason="agent called meet_leave"))


def handle_meet_say(args: dict[str, Any], **_kw) -> str:
    text = (args.get("text") or "").strip()
    if not text:
        return _err("text is required")
    return _dispatch(args.get("node"), "say", lambda c: c.say(text), lambda: pm.enqueue_say(text))
