import json
import threading
import time

from google_meet_plugin import meeting_jobs as jobs
from google_meet_plugin.meeting_runner import Runner


def test_room_job_runs_past_executor_timeout_and_persists(tmp_path):
    queue = jobs.Jobs(tmp_path)
    done = threading.Event()
    jobs.configure_executor(lambda kind, payload: (time.sleep(.15), done.set(), {'kind': kind, 'answer': payload})[-1], timeout=None)
    try:
        ident = queue.submit('pedido')
        jobs.approve(tmp_path, ident, 'room', 'um pedido longo')
        assert done.wait(2)
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            record = jobs.list_jobs(tmp_path)[0]
            if record['status'] in ('completed', 'failed'):
                break
            time.sleep(.01)
        assert record['status'] == 'completed'
        assert record['result']['answer'] == 'um pedido longo'
    finally:
        queue.close()
        jobs.configure_executor(None)


def test_room_finish_detaches_work_and_non_daemon_drain_persists(tmp_path):
    class RunnerStub:
        closed = False
        def close(self): self.closed = True

    runner = RunnerStub()
    queue = jobs.Jobs(tmp_path)
    started, release = threading.Event(), threading.Event()
    jobs.configure_executor(lambda kind, payload: (started.set(), release.wait(2), {'answer': payload})[-1])
    ident = queue.submit('pedido')
    try:
        jobs.approve(tmp_path, ident, 'room', 'concluir sem cancelar')
        assert started.wait(2)
        queue.finish_room(runner)
        assert jobs.list_jobs(tmp_path)[0]['status'] == 'running'
        assert not runner.closed
        release.set()
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and jobs.list_jobs(tmp_path)[0]['status'] != 'completed':
            time.sleep(.01)
        assert jobs.list_jobs(tmp_path)[0]['status'] == 'completed'
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and not runner.closed:
            time.sleep(.01)
        assert runner.closed
    finally:
        release.set()
        queue.close()
        jobs.configure_executor(None)


def test_room_job_binds_portal_even_with_plain_executor(monkeypatch, tmp_path):
    from contextlib import nullcontext
    from google_meet_plugin import meeting_portal as portal

    entered, release = [], threading.Event()
    monkeypatch.setattr(portal, 'bind', lambda job_id: (entered.append(job_id) or nullcontext()))
    queue = jobs.Jobs(tmp_path)
    jobs.configure_executor(lambda kind, payload: {'kind': kind, 'answer': payload}, timeout=None)
    ident = queue.submit('pedido')
    try:
        jobs.approve(tmp_path, ident, 'room', 'pedido livre')
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline and jobs.list_jobs(tmp_path)[0]['status'] != 'completed':
            time.sleep(.01)
        assert jobs.list_jobs(tmp_path)[0]['status'] == 'completed'
        assert entered == [ident]
    finally:
        queue.close()
        jobs.configure_executor(None)


def test_full_turn_is_unbounded_and_does_not_force_model_or_url_only(monkeypatch):
    runner = Runner(room_mode='full')
    captured = {}

    def process(argv, prompt, timeout, *, env=None):
        captured.update(argv=argv, prompt=prompt, timeout=timeout, env=env)
        return json.dumps({'type': 'result', 'exit_code': 0, 'session_id': 'room_lane', 'text': 'Resposta completa.'})

    monkeypatch.setattr(runner, 'process', process)
    payload = 'x' * 12000
    try:
        result = runner('room', payload)
        assert result['answer'] == 'Resposta completa.'
        assert '--provider' not in captured['argv']
        assert '--model' not in captured['argv']
        assert '--reasoning' not in captured['argv']
        assert captured['timeout'] is None
        assert 'apenas a URL pública HTTPS completa' not in captured['prompt']
        assert payload in captured['prompt']
    finally:
        runner.close()


def test_full_mode_accepts_explicit_native_model(monkeypatch):
    runner = Runner(room_mode='full')
    captured = {}

    def process(argv, prompt, timeout, *, env=None):
        captured['argv'] = argv
        return json.dumps({'type': 'result', 'exit_code': 0, 'session_id': 'native_lane', 'text': 'ok'})

    monkeypatch.setattr(runner, 'process', process)
    try:
        assert runner.switch('vendor/custom-native-model') == 'vendor/custom-native-model'
        runner('room', 'consultar')
        assert captured['argv'][-2:] == ['--model', 'vendor/custom-native-model']
        runner.switch('Luna')
        runner('room','mudar de volta')
        assert captured['argv'][-2:]==['--model', 'gpt-6-luna-900k']
        assert '--provider' not in captured['argv']
        assert '--reasoning' not in captured['argv']
    finally:
        runner.close()
def test_concurrent_full_turn_gets_isolated_session_lane(monkeypatch):
    runner = Runner(room_mode='full')
    first_started, release_first = threading.Event(), threading.Event()
    calls = []

    def process(argv, prompt, timeout, *, env=None):
        calls.append(list(argv))
        if len(calls) == 1:
            first_started.set()
            assert release_first.wait(2)
            sid = 'primary_lane'
        else:
            sid = 'independent_lane'
        return json.dumps({'type': 'result', 'exit_code': 0, 'session_id': sid, 'text': 'done'})

    monkeypatch.setattr(runner, 'process', process)
    first_result = []
    first = threading.Thread(target=lambda: first_result.append(runner('room', 'first')))
    try:
        first.start()
        assert first_started.wait(2)
        second = runner('room', 'second')
        assert second['answer'] == 'done'
        release_first.set()
        first.join(2)
        assert not first.is_alive()
        assert len(calls) == 2
        assert not any('--resume' in argv for argv in calls)
        assert runner.sessions[('room', runner.model)] == 'primary_lane'
        assert runner.sessions[('room', runner.model, 1)] == 'independent_lane'
    finally:
        release_first.set()
        first.join(2)
        runner.close()


def test_process_attaches_gateway_session_from_stderr_and_detaches(monkeypatch):
    import sys
    from google_meet_plugin import meeting_portal as portal

    attached, detached = [], []
    monkeypatch.setattr(portal, 'attach', lambda sid, env: attached.append((sid, dict(env))))
    monkeypatch.setattr(portal, 'detach', lambda sid, env: detached.append((sid, dict(env))))
    runner = Runner(room_mode='full')
    try:
        output = runner.process(
            [sys.executable, '-c', "import os,sys; sys.stderr.write('Session: abc_123\\n'); print('ok:'+str('HERMES_MEET_PRESENT_ENDPOINT' not in os.environ)+':'+os.environ['HERMES_TURN_AUTHOR'])", '--resume', 'abc_123'],
            '', None, env={'HERMES_MEET_PRESENT_ENDPOINT': '[\"local-socket\",\"secret-ticket\"]'})
        assert output.startswith('ok:True:')
        assert attached == [('abc_123', {'HERMES_MEET_PRESENT_ENDPOINT': '[\"local-socket\",\"secret-ticket\"]'})]
        assert detached == attached
    finally:
        runner.close()
def test_full_room_uses_optional_portal_bind_environment_and_instructions(monkeypatch):
    from contextlib import nullcontext
    from google_meet_plugin import meeting_portal as portal

    bound = []
    monkeypatch.setattr(portal, 'bind', lambda job_id: (bound.append(job_id) or nullcontext()))
    monkeypatch.setattr(portal, 'environment', lambda: {'MEET_ROOM_PORTAL': 'yes'})
    monkeypatch.setattr(portal, 'instructions', lambda: 'Portal approval context.')
    runner = Runner(room_mode='full')
    captured = {}

    def process(argv, prompt, timeout, *, env=None):
        captured.update(prompt=prompt, env=env)
        return json.dumps({'type': 'result', 'exit_code': 0, 'session_id': 'room_lane', 'text': 'ok'})

    monkeypatch.setattr(runner, 'process', process)
    try:
        runner('room', 'analisar')
        assert 'Portal approval context.' in captured['prompt']
        assert captured['env']['MEET_ROOM_PORTAL'] == 'yes'
    finally:
        runner.close()
