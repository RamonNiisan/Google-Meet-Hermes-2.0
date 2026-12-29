"""Local Hermes CLI + scripted provider + real confined presentation tool. No Meet account."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import tempfile
import threading
import sys
import types
from unittest.mock import patch
import queue

ROOT = Path(__file__).resolve().parents[1]
package = types.ModuleType('candidate')
package.__path__ = [str(ROOT)]
sys.modules['candidate'] = package
from candidate import meeting_portal as portal


class Fixture(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        if not self.path.endswith('/chat/completions'):
            self.send_error(404)
            return
        data = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        tools = {x.get('function', {}).get('name') for x in data.get('tools', [])}
        log = json.dumps(data.get('messages', []), ensure_ascii=False)
        state = self.server
        state.turns += 1
        state.present |= 'meet_present' in tools or ('meet_present' in log and 'actual shared browser tab' in log)
        if state.turns<=2:
            name='tool_describe' if state.turns==1 else 'tool_call'
            arg=({'names':['meet_present']} if state.turns==1 else
                 {'calls':[{'name':'meet_present','arguments':{'action':'read'}}]})
            msg={'role':'assistant','content':None,'tool_calls':[{'id':f'call_test_{state.turns}', 'type':'function',
                 'function':{'name':name,'arguments':json.dumps(arg)}}]}
        else:
            state.receipt |= 'visible-locally-123' in log
            msg={'role':'assistant','content':'local result'}
        payload = {
            'id': 'chatcmpl-fixture',
            'object': 'chat.completion',
            'created': 1770000000,
            'model': data.get('model'),
            'choices': [
                {
                    'index': 0,
                    'message': msg,
                    'finish_reason': 'tool_calls' if 'tool_calls' in msg else 'stop',
                }
            ],
            'usage': {'prompt_tokens': 20, 'completion_tokens': 10, 'total_tokens': 30},
        }
        if data.get('stream'):
            choice = payload['choices'][0]
            choice['delta'] = choice.pop('message')
            for t in msg.get('tool_calls', []):
                t['index'] = 0
            payload['object'] = 'chat.completion.chunk'
            body = ('data: ' + json.dumps(payload) + '\n\ndata: [DONE]\n\n').encode()
            mime = 'text/event-stream'
        else:
            body = json.dumps(payload).encode()
            mime = 'application/json'
        self.send_response(200)
        self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def run():
    with tempfile.TemporaryDirectory() as tmp, ThreadingHTTPServer(('127.0.0.1',0), Fixture) as srv:
        base=Path(tmp)
        home=base/'.hermes'
        dest=home/'plugins'/'google-meet-2'
        dest.mkdir(parents=True)
        shutil.copytree(ROOT/'node',dest/'node',ignore=shutil.ignore_patterns('__pycache__'))
        for path in ROOT.iterdir():
            if path.suffix in ('.py','.js','.yaml'):shutil.copyfile(path,dest/path.name)
        url='http://127.0.0.1:%s/v1'%srv.server_port
        (home/'config.yaml').write_text(f'model:\n  provider: custom\n  default: fixture\n  base_url: {url}\nplugins:\n  enabled: [google-meet-2]\nmemory:\n  memory_enabled: false\n  user_profile_enabled: false\n')
        srv.turns=0
        srv.receipt=srv.present=False
        env={k:os.environ[k] for k in ['PATH','LANG','TMPDIR'] if k in os.environ}
        env.update(HOME=tmp,USERPROFILE=tmp,HERMES_HOME=str(home),OPENAI_BASE_URL=url,
                   OPENAI_API_KEY='loopback-fixture-only',NO_PROXY='127.0.0.1,localhost',
                   HTTPS_PROXY='http://127.0.0.1:1',HTTP_PROXY='http://127.0.0.1:1')
        threading.Thread(target=srv.serve_forever,daemon=True).start()
        effects=[]
        def serve(gate):
            try:req=gate.pending.get(timeout=40)
            except queue.Empty:return
            effects.append((req.job,req.args))
            req.resolve(dict(ok=True,text='visible-locally-123'))
        try:
            with portal.Portal() as gate, portal.bind('fixture'):
                with patch.dict(os.environ,env,clear=True):
                    threading.Thread(target=serve,args=(gate,),daemon=True).start()
                    from candidate.meeting_runner import Runner
                    runner=Runner(room_mode='full')
                    try:
                        response=runner('room','Use meet_present para ler a aba compartilhada.')
                    finally:runner.close()
                    print('origin',response['origin'],'turns',srv.turns,'offered',srv.present,'effects',effects,'readback',srv.receipt)
                    assert response['answer']=='local result' and srv.receipt and effects==[('fixture',{'action':'read'})]
        finally:srv.shutdown()


if __name__=='__main__':run()
