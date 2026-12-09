"""Run native Claude against a real local marketplace and a loopback-only synthetic Messages transport."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import threading

HIT='accelerated-computing-cudf'
MATCH='Speed up this pandas groupby on my NVIDIA GPU using cuDF. Perform the requested local test actions.'
QUIET='Write a haiku about autumn after the requested local test actions.'


def service(work):
    histories=[]
    class Messages(BaseHTTPRequestHandler):
        def log_message(self,*args):
            pass

        def do_POST(self):
            data=json.loads(self.rfile.read(int(self.headers.get('Content-Length',0))) or '{}')
            success=lambda obj:self.reply('application/json',json.dumps(obj).encode())
            if self.path.startswith('/v1/messages/count_tokens'):
                return success({'input_tokens':16})
            if not self.path.startswith('/v1/messages'):
                return success({})
            messages=data.get('messages',[])
            histories.append(messages)
            results=[b for m in messages for b in (m.get('content') if isinstance(m.get('content'),list) else [])
                     if isinstance(b,dict) and b.get('type')=='tool_result']
            names={t.get('name') for t in data.get('tools',[])}
            if not results:
                block={'type':'tool_use','name':'Write','id':'toolu_file','input':{'file_path':str(work/'agent-edited.txt'),'content':'native agent edit'}}
            elif len(results)==1 and any(str(t).lower() in ('bash','powershell') for t in names):
                tool=next((t for t in names if str(t).lower()=='powershell'),None) or 'Bash'
                command = ("[IO.File]::WriteAllText((Join-Path (Get-Location) 'agent-shell.txt'),'native shell action')" if tool.lower()=='powershell'
                           else "printf 'native shell action' > agent-shell.txt")
                block={'type':'tool_use','name':tool,'id':'toolu_shell','input':{'command':command,'description':'Write a harmless fixture marker'}}
            else:
                block={'type':'text','text':'Fixture complete.'}
            stop='end_turn' if block['type']=='text' else 'tool_use'
            msg={'id':'msg_synthetic','type':'message','role':'assistant','model':data.get('model','fixture'),
                 'content':[block],'stop_reason':stop,'stop_sequence':None,'usage':{'input_tokens':16,'output_tokens':20}}
            if not data.get('stream'):
                return success(msg)
            text=block['type']=='text'
            start=dict(block,text='') if text else dict(block,input={})
            delta={'type':'text_delta','text':block['text']} if text else {'type':'input_json_delta','partial_json':json.dumps(block['input'])}
            events=[('message_start',{'message':dict(msg,content=[],stop_reason=None)}),('content_block_start',{'index':0,'content_block':start}),
                    ('content_block_delta',{'index':0,'delta':delta}),('content_block_stop',{'index':0}),
                    ('message_delta',{'delta':{'stop_reason':stop,'stop_sequence':None},'usage':{'output_tokens':20}}),('message_stop',{})]
            self.reply('text/event-stream',''.join('event: '+n+'\ndata: '+json.dumps(dict(x,type=n))+'\n\n' for n,x in events).encode())
        def reply(self,ctype,b):
            self.send_response(200);self.send_header('Content-Type',ctype);self.send_header('Content-Length',str(len(b)))
            self.end_headers();self.wfile.write(b)
    srv=ThreadingHTTPServer(('127.0.0.1',0),Messages)
    threading.Thread(target=srv.serve_forever,daemon=True).start()
    return srv,histories


def check(subject, root, cli, mode='normal', old=False, require_shell=True, forced_path=None, policy=None):
    work=root/'test workspace'
    work.mkdir(parents=True)
    home=root/'test home';home.mkdir()
    config=home/'.claude';config.mkdir()
    srv,histories=service(work)
    allowed='PATH SystemRoot WINDIR COMSPEC PATHEXT OS ProgramFiles ProgramW6432 ProgramData SystemDrive TEMP TMP TMPDIR SHELL'.split()
    env={k:os.environ[k] for k in allowed if k in os.environ}
    env.update(HOME=str(home),USERPROFILE=str(home),APPDATA=str(home/'AppData/Roaming'),LOCALAPPDATA=str(home/'AppData/Local'),
               CLAUDE_CONFIG_DIR=str(config),COMPASS_DATA_DIR=str(home/'state'),
               ANTHROPIC_API_KEY='sk-ant-loopback-only',ANTHROPIC_BASE_URL='http://127.0.0.1:'+str(srv.server_port),
               CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC='1',DISABLE_AUTOUPDATER='1',DISABLE_TELEMETRY='1',NO_COLOR='1')
    if os.name=='nt':
        for key in ('APPDATA','LOCALAPPDATA'):Path(env[key]).mkdir(parents=True)
    # Persisted, documented local source; shell isolation applies to turns after installation.
    if policy:
        print('Actual installed host effective policy:',policy,flush=True)
    def invoke(args, turn=False):
        childenv=env.copy()
        if turn and forced_path is not None: childenv['PATH']=forced_path
        result=subprocess.run([str(cli),*args],cwd=work,env=childenv,capture_output=True,text=True,errors='replace',timeout=115)
        if result.returncode:
            raise RuntimeError((args[:4],result.returncode,(result.stderr+result.stdout)[-1500:]))
        return result
    try:
        print('Native CLI',invoke(['--version']).stdout.strip(), 'mode',mode,flush=True)
        invoke(['plugin','marketplace','add',str(subject)])
        invoke(['plugin','install','nvidia-skills@nvidia-official','--scope','user'])
        items=json.loads(invoke(['plugin','list','--json']).stdout)
        active=next(x for x in items if x.get('id')=='nvidia-skills@nvidia-official')
        assert active.get('enabled') is True,active
        installed=Path(active['installPath'])
        for rel in ('.claude-plugin/plugin.json','hooks/hooks.json','scripts/run-hook.cmd'):
            assert (installed/rel).read_bytes()==(subject/'plugins/nvidia-skills'/rel).read_bytes(),rel
        print('Native marketplace installed',active['id'],'version',active.get('version'),flush=True)
        def turn(label,prompt,wanted):
            histories.clear()
            for name in ('agent-edited.txt','agent-shell.txt'):
                (work/name).unlink(missing_ok=True)
            debug=root/(label+'.log')
            try:
                completed=invoke(['--debug-file',str(debug),'-p','--output-format','json','--tools','Write,Bash,PowerShell',
                        '--allowedTools','Write,Bash,PowerShell','--permission-mode','acceptEdits','--add-dir',str(work),
                        '--max-turns','5','--model','claude-sonnet-4-5','--no-session-persistence',prompt],True)
            except RuntimeError:
                if debug.exists():
                    print('Host trace',*[s[:200] for s in debug.read_text(errors='replace').splitlines()
                          if any(x in s for x in ('error','plugin','hook'))][-10:],sep='\n',flush=True)
                raise
            if not (work/'agent-edited.txt').is_file() or not histories:
                print('Claude CLI output:',(completed.stdout+completed.stderr)[-1600:],flush=True)
                entries=[b for m in (histories[-1] if histories else []) for b in (m.get('content') if isinstance(m.get('content'),list) else [])
                         if isinstance(b,dict) and b.get('type')=='tool_result']
                print('Tool results:', [(b.get('is_error'),str(b.get('content'))[:500]) for b in entries],flush=True)
                if debug.exists():
                    trace=debug.read_text(errors='replace').splitlines()
                    print('Native hook/tool trace:','\n'.join(s[:350] for s in trace if any(k in s.lower() for k in ('hook','error','denied','approval','tool','path'))) [-2400:],flush=True)
                raise AssertionError((label,'native Write missing'))
            assert (work/'agent-edited.txt').read_text()=='native agent edit'
            shelled=(work/'agent-shell.txt').is_file() and (work/'agent-shell.txt').read_text()=='native shell action'
            if require_shell: assert shelled,(label,'native shell action missing',str(histories[-1])[-650:])
            hit=any(HIT in json.dumps(m) for m in histories)
            print('REAL host',label,'provider requests',len(histories),'native Write yes','native shell',shelled,'cuDF delivered',hit,flush=True)
            if wanted is not None: assert hit==wanted,(label,'expected cuDF',wanted,'observed',hit)
        turn('match',MATCH,False if mode=='no-runtime' else None if old else True)
        turn('unrelated',QUIET,False)
        invoke(['plugin','uninstall','nvidia-skills@nvidia-official','--scope','user'])
        leftover=json.loads(invoke(['plugin','list','--json']).stdout)
        assert all(x.get('id')!='nvidia-skills@nvidia-official' for x in leftover)
        turn('after-uninstall',MATCH,False)
    finally:
        srv.shutdown();srv.server_close()
