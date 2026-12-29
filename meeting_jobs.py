"""Private, approval-gated asynchronous jobs for non-meeting research tasks."""
from __future__ import annotations

from collections import deque
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable

_ID = re.compile(r"^[0-9a-f]{32}$")
_KINDS = {"web", "cortex", "draft", "ask", "screen", "hermes", "room"}
_lock = threading.RLock()
_instances: dict[str, "Jobs"] = {}
_executor: Callable[[str, str], Any] | None = None
_executor_timeout: float | None = 60.0


def configure_executor(executor: Callable[[str, str], Any] | None, *, timeout: float | None = 60.0) -> None:
    """Install the private Hermes-tool bridge used by approve(); never accepts shell commands."""
    global _executor, _executor_timeout
    if timeout is not None and timeout <= 0:
        raise ValueError("timeout must be positive")
    with _lock:
        _executor, _executor_timeout = executor, (float(timeout) if timeout is not None else None)


def _root(out_dir: Path) -> Path:
    root = Path(out_dir).expanduser().absolute()
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink() or not root.is_dir():
        raise ValueError("job directory must be a private directory")
    try:
        os.chmod(root, 0o700)
    except OSError as exc:
        raise ValueError("cannot secure job directory") from exc
    return root


def _db(root: Path) -> Path:
    return root / "jobs.json"


def _load(root: Path) -> list[dict[str, Any]]:
    path = _db(root)
    if not path.exists():
        return []
    if path.is_symlink() or not path.is_file():
        raise ValueError("unsafe job database")
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError("job database is unreadable") from exc
    if not isinstance(raw, list) or any(not isinstance(x, dict) for x in raw):
        raise ValueError("invalid job database")
    return raw


def _save(root: Path, records: list[dict[str, Any]]) -> None:
    path = _db(root)
    temp = root / (".jobs-" + uuid.uuid4().hex + ".tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(records, stream, ensure_ascii=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
        os.chmod(path, 0o600)
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass


def _find(root: Path, job_id: str, records: list[dict[str, Any]]) -> dict[str, Any] | None:
    return next((r for r in records if r.get("id") == job_id), None)


def list_jobs(out_dir: Path) -> list[dict[str, Any]]:
    """Read private job records; only this API returns request/result content."""
    root = _root(out_dir)
    with _lock:
        return [dict(r) for r in _load(root)]


class Jobs:
    """Accept and privately record untrusted requests; execution requires explicit approval."""
    def __init__(self, out_dir: Path):
        self.out_dir = _root(out_dir)
        self._key = str(self.out_dir)
        self._events: list[dict[str, str]] = []
        self._frames = {}
        self._threads: set[threading.Thread] = set()
        self._backlog = deque()
        self._session_busy = set()
        self._closed = False
        self._room_finished = False
        self._room_drainer = None
        self._cv = threading.Condition(_lock)
        with _lock:
            _instances[self._key] = self
            records = _load(self.out_dir)
            for r in records:
                if r.get("status") in {"pending", "approved", "running"}:
                    r["status"] = "cancelled" if r.get("status") == "pending" else "failed"
                    r.pop("approval", None)
                    r["error"] = "interrupted"
            _save(self.out_dir, records)

    def submit(self, text: str, *, generation: int = 0) -> str:
        if not isinstance(text, str) or not text.strip():
            raise ValueError("text is required")
        with self._cv:
            if self._closed:
                raise RuntimeError("jobs is closed")
            records = _load(self.out_dir)
            for r in records:
                if r.get("text") == text and r.get("generation",0)==generation:
                    return str(r["id"])
            job_id = uuid.uuid4().hex
            records.append({"id": job_id, "text": text, "status": "pending"})
            if generation:
                records[-1]["generation"]=generation
            _save(self.out_dir, records)
            self._events.append({"id": job_id, "status": "pending"})
            return job_id

    def handoff(self, job_id: str, action: str, text: str) -> None:
        """Private Hermes operator records an independently executed task, not a voice grant."""
        with self._cv:
            records = _load(self.out_dir)
            rec = _find(self.out_dir, job_id, records)
            if self._closed or not rec or not text.strip() or len(text)>2000:
                raise ValueError('invalid_handoff')
            if action=='claim' and rec['status']=='pending':
                rec.update(status='running',operator_scope=text)
            elif action in ('finish','fail') and rec['status']=='running' and rec.get('operator_scope'):
                rec.update(status='completed' if action=='finish' else 'failed',
                           result={'kind':'hermes','answer':text,'origin':'operator'})
            else:
                raise ValueError('invalid_transition')
            _save(self.out_dir, records)
            self._events.append({'id':job_id, 'status':rec['status']})

    def frame(self, ident):
        with self._cv:
            return self._frames.pop(ident,None)

    def poll(self) -> list[dict[str, str]]:
        with self._cv:
            events, self._events = self._events, []
            return [dict(e) for e in events]

    def finish_room(self, runner) -> threading.Thread | None:
        """Detach accepted room work; drain it in the background before closing its runner."""
        with self._cv:
            if self._room_finished:
                return
            self._room_finished = True
            self._cv.notify_all()
            def drain():
                while True:
                    with self._cv:
                        self._pump()
                        active = [t for t in self._threads if getattr(t, '_room_job', False)]
                        queued = any(item[1] == 'room' for item in self._backlog)
                        if not active and not queued:
                            break
                    for thread in active:
                        thread.join()
                if runner is not None:
                    runner.close()
            self._room_drainer = threading.Thread(target=drain, name='meet-room-drain', daemon=False)
            self._room_drainer.start()
            return self._room_drainer

    def close(self) -> None:
        with self._cv:
            if self._closed:
                return
            self._closed = True
            self._backlog.clear()
            records = _load(self.out_dir)
            for r in records:
                if r.get("status") in ("pending", "approved", "running"):
                    r.pop('approval', None)
                    r["status"] = "cancelled"
                    self._events.append({"id": r["id"], "status": "cancelled"})
            _save(self.out_dir, records)
            self._cv.notify_all()
            workers = list(self._threads)
        for thread in workers:
            thread.join(timeout=0.2)
        with _lock:
            _instances.pop(self._key, None)

    def _pump(self):
        # Caller holds the queue lock. Queued jobs have approval, not a start receipt.
        while not self._closed and self._backlog and len(self._threads) < 3:
            # Keep a single ordered writer per meeting history. Independent jobs can pass it.
            item = next((x for x in self._backlog if x[1] not in self._session_busy), None)
            if item is None:
                break
            self._backlog.remove(item)
            if item[1] == 'hermes' or (item[1]=='room' and item[4] is not None):
                self._session_busy.add(item[1])
            thread = threading.Thread(target=self._run, args=item, daemon=item[1] != 'room')
            thread._room_job = item[1] == 'room'
            self._threads.add(thread)
            thread.start()

    def _run(self, job_id: str, kind: str, payload: str, executor: Callable[[str, str], Any], timeout: float | None) -> None:
        with self._cv:
            records = _load(self.out_dir)
            rec = _find(self.out_dir, job_id, records)
            if not rec or self._closed:
                return
            rec["status"] = "running"
            _save(self.out_dir, records)
            self._events.append({"id": job_id, "status": "running"})
        result: list[Any] = []
        error: list[BaseException] = []
        done = threading.Event()
        def invoke() -> None:
            try:
                if kind == 'room':
                    try:
                        from . import meeting_portal
                    except ImportError:
                        result.append(executor(kind, payload))
                    else:
                        with meeting_portal.bind(job_id):
                            result.append(executor(kind, payload))
                else:
                    result.append(executor(kind, payload))
            except BaseException as exc:
                error.append(exc)
            finally:
                done.set()
        worker = threading.Thread(target=invoke, daemon=kind != 'room')
        worker.start()
        if kind == 'room':
            done.wait()
        else:
            done.wait(timeout)
        with self._cv:
            records = _load(self.out_dir)
            rec = _find(self.out_dir, job_id, records)
            if rec and rec['status'] != 'cancelled':
                if self._closed:
                    rec["status"] = "cancelled"
                elif not done.is_set():
                    rec["status"] = "failed"
                    rec["error"] = "executor timed out"
                elif error:
                    rec["status"] = "failed"
                    rec["error"] = type(error[0]).__name__
                else:
                    rec["status"] = "completed"
                    if kind=='screen' and isinstance(result[0],dict):
                        self._frames[job_id]=result[0].pop('png',None)
                    rec["result"] = result[0]
                rec.pop("approval", None)
                _save(self.out_dir, records)
                self._events.append({"id": job_id, "status": rec["status"]})
            self._session_busy.discard(kind)
            self._threads.discard(threading.current_thread())
            self._pump()


def approve(out_dir: Path, job_id: str, kind: str, payload: str) -> dict[str, str]:
    """Approve a fresh operator-written instruction and run it asynchronously via configured bridge."""
    if not isinstance(job_id, str) or not _ID.fullmatch(job_id):
        raise ValueError("invalid job id")
    if kind not in _KINDS or not isinstance(payload, str) or not payload.strip():
        raise ValueError("kind and new operator payload are required")
    root = _root(out_dir)
    with _lock:
        executor, timeout = _executor, _executor_timeout
        instance = _instances.get(str(root))
        records = _load(root)
        rec = _find(root, job_id, records)
        if rec is None or rec.get("status") != "pending":
            raise ValueError("job is not pending")
        if instance is None or instance._closed:
            raise RuntimeError("no active job runner")
        if kind == 'room' and instance._room_finished:
            raise RuntimeError("room runner is finished")
        if executor is None:
            raise RuntimeError("private Hermes executor is not configured")
        if hasattr(executor, "snapshot"):
            executor = executor.snapshot()
        rec["status"] = "approved"
        rec["approval"] = {"kind": kind, "payload": payload}
        _save(root, records)
        instance._events.append({"id": job_id, "status": "approved"})
        instance._backlog.append((job_id, kind, payload, executor, timeout))
        instance._pump()
    return {"id": job_id, "status": "approved"}
