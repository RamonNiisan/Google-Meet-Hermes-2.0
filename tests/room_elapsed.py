"""Slow acceptance test: real process, queue, meeting ends during work; no API or live call."""
from pathlib import Path
import json
import sys
import tempfile
import threading
import time
import types
from unittest.mock import patch

pkg=types.ModuleType('candidate')
pkg.__path__=[str(Path(__file__).resolve().parents[1])]
sys.modules['candidate']=pkg
from candidate import meeting_jobs as jobs, meeting_runner as executor, meeting_portal


def run():
    start=time.monotonic()
    with tempfile.TemporaryDirectory() as tmp:
        root=Path(tmp)
        expected='result after room left'
        runner=executor.Runner(room_mode='full')
        process=runner.process
        ready=threading.Event()
        def timed(args,text,timeout,*,env=None):
            assert timeout is None and 'hermes_cli.main' in args and '--yolo' not in args
            ready.set()
            event=json.dumps(dict(type='result',session_id='isolated-test-session',text=expected,exit_code=0))
            return process([sys.executable,'-I','-c',
                'import sys,time;sys.stdin.read();time.sleep(125);print(sys.argv[1])',event],text,timeout)
        with patch.object(runner,'process',timed):
            jobs.configure_executor(runner,timeout=None)
            q=jobs.Jobs(root)
            with meeting_portal.Portal():
                ident=q.submit('Long local fixture',generation=1)
                jobs.approve(root,ident,'room','Long local fixture')
                assert ready.wait(4)
                print('started',jobs.list_jobs(root)[0]['status'],flush=True)
            jobs.configure_executor(None)
            left=time.monotonic()
            q.finish_room(runner)
            assert time.monotonic()-left<2, 'leaving waited for job'
            print('left; active',jobs.list_jobs(root)[0]['status'],flush=True)
            while time.monotonic()-start<145:
                row=jobs.list_jobs(root)[0]
                if row['status'] not in ('approved','running'):break
                time.sleep(.35)
            elapsed=time.monotonic()-start
            print('elapsed',round(elapsed,2),'status',row['status'],'after_exit',row.get('result',{}).get('answer')==expected)
            assert elapsed>=125 and row['status']=='completed' and row['result']['answer']==expected


if __name__=='__main__':run()
