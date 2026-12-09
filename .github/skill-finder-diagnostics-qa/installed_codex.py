"""Drive a disposable Codex install with a localhost Responses API test fixture."""
import argparse, hashlib, http.server, json, os, re, shutil, subprocess, sys, threading, time
from pathlib import Path

parser=argparse.ArgumentParser()
parser.add_argument('lane', type=Path)
parser.add_argument('source')
parser.add_argument('ref')
parser.add_argument('--binary', default='codex')
args=parser.parse_args()
lane=args.lane.resolve()
if os.environ.get('SF_PERCENT_PATH')=='true':
    lane=lane/'literal %SF_PATH_SENTINEL% & (with spaces) café'
lane.mkdir(parents=True,exist_ok=True)
home=lane/'home'
cfg=home/'.codex'
cfg.mkdir(parents=True,exist_ok=True)
project=lane/'project'
project.mkdir(exist_ok=True)
(project/'sample.txt').write_text('release fixture\n')
env={k:os.environ[k] for k in ('PATH','TMPDIR','TEMP','TMP','LANG','SystemRoot','WINDIR','COMSPEC','PATHEXT','ProgramFiles','ProgramW6432','SystemDrive','OS','PROCESSOR_ARCHITECTURE','ProgramData') if k in os.environ}
env.update(PYTHONUTF8='1',RUST_LOG='codex_hooks=debug,codex_core::hooks=debug,codex_core::tools::sandboxing=debug',HOME=str(home),USERPROFILE=str(home),CODEX_HOME=str(cfg),NO_COLOR='1',GIT_TERMINAL_PROMPT='0',CI='1',PYTHONDONTWRITEBYTECODE='1')
if os.name=='nt':
    for k,s in [('LOCALAPPDATA','Local'),('APPDATA','Roaming')]:
        folder=home/'AppData'/s;folder.mkdir(parents=True);env[k]=str(folder)
if os.environ.get('SF_PERCENT_PATH')=='true':
    env['SF_PATH_SENTINEL']='unexpected-expanded-fixture-name'
binary=shutil.which(args.binary) or args.binary
pid='nvidia-skills@nvidia-official'
def run(cmd,tag,extra=None,timeout=100):
    cp=subprocess.run(cmd,env=dict(env,**(extra or {})),cwd=project,stdin=subprocess.DEVNULL,capture_output=True,encoding='utf-8',errors='replace',timeout=timeout)
    (lane/(tag+'.log')).write_text(cp.stdout+cp.stderr)
    return cp
def digest(p):
    return {str(f.relative_to(p)):hashlib.sha256(f.read_bytes()).hexdigest() for f in sorted(p.rglob('*')) if f.is_file()}
def require(cp,tag):
    if cp.returncode: raise RuntimeError(tag+': '+(cp.stdout+cp.stderr)[-700:])
def git(*cmd):
    return subprocess.check_output(['git','-C',str(project), *cmd],text=True).strip()
capture=[]
mode='text'
marker='NVIDIA Skill Finder: these NVIDIA skills may be relevant'
class Handler(http.server.BaseHTTPRequestHandler):
    def log_message(self,*a): pass
    def do_POST(self):
        obj=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        items=json.dumps(obj.get('input',[]),ensure_ascii=False)
        tools=[v.get('name') for v in obj.get('tools',[]) if isinstance(v,dict)]
        has_result=any(v.get('type')=='function_call_output' for v in obj.get('input',[]) if isinstance(v,dict))
        tool_output=[v.get('output') for v in obj.get('input',[]) if isinstance(v,dict) and v.get('type')=='function_call_output']
        capture.append({'tool_details':str(tool_output)[:900], 'route':marker in items,'cudf':bool(re.search(r'1[.)] [^\n]{0,32}accelerated-computing-cudf',items)) if marker in items else False,'explicit': 'SKILL.md' in items and 'nvidia-skill-finder' in items,'lines': [line[:180] for line in items.split('\\n') if 'accelerated-computing-cudf' in line][:3], 'tool_returned':has_result, 'tool_names':tools})
        if mode=='tool' and not has_result and len(capture)==1:
            name='exec_command' if 'exec_command' in tools else 'shell_command'
            command="Set-Content -LiteralPath release-tool.txt -Encoding ASCII -Value confirmed; Get-Content -LiteralPath release-tool.txt"
            arguments={('cmd' if name=='exec_command' else 'command'):command,'workdir':str(project)}
            item={'id':'fc_one','type':'function_call','name':name,'call_id':'call_one','arguments':json.dumps(arguments),'status':'completed'}
        else:
            item={'id':'msg_one','type':'message','role':'assistant','status':'completed','content':[{'type':'output_text','text':'Fixture complete.','annotations':[]}]}
        response={'id':'resp_case','object':'response','created_at':1,'status':'completed','model':obj.get('model','gpt-5.1-codex'),'output':[item],'usage':{'input_tokens':25,'output_tokens':5,'total_tokens':30}}
        self.send_response(200);self.send_header('Content-type','text/event-stream');self.end_headers()
        def send(typ,**info):
            self.wfile.write(('event: '+typ+'\ndata: '+json.dumps(dict(type=typ,**info))+'\n\n').encode())
        send('response.created',response=dict(response,status='in_progress',output=[]))
        send('response.output_item.added',output_index=0,item=dict(item,status='in_progress',**({'content':[]} if item['type']=='message' else {'arguments':''})))
        if item['type']=='message': send('response.output_text.delta',item_id=item['id'],output_index=0,content_index=0,delta='Fixture complete.')
        send('response.output_item.done',output_index=0,item=item);send('response.completed',response=response);self.wfile.flush()

server=http.server.ThreadingHTTPServer(('127.0.0.1',0),Handler)
threading.Thread(target=server.serve_forever,daemon=True).start()
toml='''model = "gpt-5.1-codex"
model_provider = "release_fixture"
[model_providers.release_fixture]
name = "Local release test"
base_url = "http://127.0.0.1:PORT/v1"
wire_api = "responses"
supports_websockets = false
requires_openai_auth = false
[features]
hooks = true
[projects."PROJECT"]
trust_level = "trusted"
'''.replace('PORT',str(server.server_port)).replace('"PROJECT"',json.dumps(str(project)))
if os.name=='nt':
    toml += '\n[windows]\nsandbox = "unelevated"\n'
(cfg/'config.toml').write_text(toml,encoding='utf-8')
ver=run([binary,'--version'],'version').stdout.strip()
report={'host':ver,'ref':args.ref,'provider':'deterministic Responses API fixture on loopback','cases':{}}
def report_now():
    (lane/'results.json').write_text(json.dumps(report,indent=2)+'\n')
def go():
    global mode
    git('init','-q')
    add=[binary,'plugin','marketplace','add',args.source,'--ref',args.ref,'--sparse','.agents/plugins','--sparse','plugins/nvidia-skills','--json']
    require(run(add,'marketplace'),'marketplace add')
    install=run([binary,'plugin','add',pid,'--json'],'install');require(install,'install')
    ix=json.loads(install.stdout);plug=Path(ix['installedPath']);report.update(version=ix['version'],installed_path=str(plug));inventory=digest(plug);assert plug.is_dir() and len(inventory)>80,('native installed path',str(plug),len(inventory))
    pinned=cfg/'.tmp/marketplaces/nvidia-official'
    report['source_matches']=inventory==digest(pinned/'plugins/nvidia-skills');assert report['source_matches'],'source/plugin file bytes differ'
    script=plug/'scripts/codex_hook_trust.py'
    trust=[sys.executable,'-B',str(script)]
    def hook_diagnostics():
        import sqlite3
        records=[]
        for f in cfg.glob('logs_*.sqlite'):
            with sqlite3.connect(str(f)) as con:
                records += [str(row[0])[:550] for row in con.execute("select feedback_log_body from logs where lower(feedback_log_body) like '%hook%' order by id desc limit 12")]
        for f in sorted((cfg/'sessions').rglob('*.jsonl'),key=lambda x:x.stat().st_mtime,reverse=True)[:1]:
            for line in f.read_text(errors='replace').splitlines():
                try:
                    record=json.loads(line);payload=record.get('payload',{})
                except ValueError:continue
                if record.get('type')=='event_msg' and 'hook' in str(payload.get('type','')).lower():
                    detail={k:payload.get(k) for k in ('type','status','event_name','error','stdout','stderr','duration_ms') if k in payload}
                    records.append(str(detail)[:800])
        return records[-18:]
    def turn(tag,prompt,expect,*,run_tool=False,extra=None,explicit=False,sandbox='workspace-write'):
        global mode
        if os.environ.get('SF_PROBE_ONLY')=='true' and tag not in ('positive','pretrust','removed') and not tag.startswith('diagnostic-'):
            return
        capture.clear();mode='tool' if run_tool else 'text'
        start=time.monotonic()
        cp=run([binary,'exec','--skip-git-repo-check','-C',str(project),'--sandbox',sandbox,'--json',prompt],tag,extra=extra)
        elapsed=time.monotonic()-start
        if tag=='positive':print('NATIVE WALL complete trusted turn including actual plugin hook and model request',round(elapsed,3),flush=True)
        content=cp.stdout
        events=[json.loads(l) for l in content.splitlines() if l.startswith('{')]
        turns=any(o.get('type')=='turn.completed' for o in events)
        first=capture[0] if capture else {}
        route=first.get('route')
        measured={'pass':cp.returncode==0 and turns and bool(capture) and route==expect,'rc':cp.returncode,'turn_completed':turns,'request':bool(capture),'recommendation':route,'cudf':first.get('cudf')}
        if expect: measured['pass'] &= ('accelerated-computing-cudf' in json.dumps(first['lines']) if tag=='positive' else True) if first else False
        if explicit: measured.update(explicit_skill=first.get('explicit'));measured['pass'] &= bool(first.get('explicit'))
        if run_tool:
            tool_f=(project/'release-tool.txt'); measured.update(tool_output=any(m['tool_returned'] for m in capture), policy_rejected=any('blocked by policy' in str(m.get('tool_details','')).lower() for m in capture), edited=tool_f.is_file() and tool_f.read_text().strip()=='confirmed');measured['pass'] &= bool(measured['edited'] and measured['tool_output']);tool_f.unlink(missing_ok=True)
        if not measured['pass']:
            stage=[l for l in cp.stderr.splitlines() if any(w in l.lower() for w in ('hook','shell','sandbox','failed','timeout','error'))]
            ev=[o for o in events if 'hook' in str(o.get('type','')) or any(w in str(o).lower() for w in ('failed','timeout','disposition'))]
            print('Hook run records',tag,hook_diagnostics(),flush=True)
            print('Native diagnostics',tag,'stderr',str(stage[-20:])[:2600], 'events',str(ev[-5:])[:1100], 'tool output',[m['tool_details'] for m in capture if m.get('tool_returned')],flush=True)
        report['cases'][tag]=measured;report_now();print(tag,measured,flush=True)
    positive='speed up this pandas groupby on my GPU'
    turn('pretrust',positive,False)
    cp=run(trust+['list','--codex',binary,'--cwd',str(project),'--plugin',pid],'hooks-before');require(cp,'list hooks')
    before=json.loads(cp.stdout);report['hooks']=before
    trusted_result=run(trust+['apply','--codex',binary,'--cwd',str(project),'--plugin',pid],'trust');require(trusted_result,'trust')
    print('Native trust confirmed',trusted_result.stdout.strip(),flush=True)
    turn('positive',positive,True)
    if os.name=='nt':
        turn('positive-disposable-full-access',positive,True,sandbox='danger-full-access')
        turn('tool-disposable-full-access','Read and create the synthetic release-tool.txt fixture.',False,run_tool=True,sandbox='danger-full-access')
    turn('unrelated','write a haiku about autumn',False)
    turn('adjacent','Help me deploy a secure web application.',False)
    turn('general','Which NVIDIA skills can help with simulation and robotics?',False)
    turn('specific','How can I turn real-world driving footage into a 3D neural scene for simulation?',True)
    turn('openclaw','Help me deploy a secure OpenClaw agent.',False)
    turn('tool','Use the shell to create release-tool.txt in this project.',False,run_tool=True)
    turn('disabled',positive,False,extra={'CLAUDE_PLUGIN_OPTION_PER_PROMPT_PICK':'false'})
    turn('explicit-disabled','$nvidia-skill-finder Which NVIDIA skills can help with simulation and robotics?',False,extra={'CLAUDE_PLUGIN_OPTION_PER_PROMPT_PICK':'false'},explicit=True)
    report['installed_unchanged']=inventory==digest(plug)
    if os.name=='nt' and not report['cases']['positive']['pass']:
        config=plug/'hooks/codex-hooks.json'
        original=config.read_bytes()
        base=json.loads(original)
        probe=Path(__file__).with_name('codex_probe.py').resolve()
        marker=args.lane.resolve()/'instrumented-hook.jsonl'
        probes={
            'diagnostic-delayed':('cmd.exe /d /v:on /s /c ""!PLUGIN_ROOT!\\scripts\\run-hook.cmd" codex prompt"',5),
            'diagnostic-delayed-chdir':('cmd.exe /d /v:on /s /c "cd /d "!PLUGIN_ROOT!" && scripts\\run-hook.cmd codex prompt"',5),
            'diagnostic-ps-cwd':('powershell.exe -NoLogo -NoProfile -NonInteractive -Command "& { param($p) $p.UseShellExecute=$false; $p.WorkingDirectory=[Environment]::GetEnvironmentVariable(\'PLUGIN_ROOT\'); [Diagnostics.Process]::Start($p).WaitForExit() } ([Diagnostics.ProcessStartInfo]::new(\'cmd.exe\',\'/d /c scripts/run-hook.cmd codex prompt\'))"',5),
            'diagnostic-ps-concat':('powershell.exe -NoLogo -NoProfile -NonInteractive -Command "& ([Environment]::GetEnvironmentVariable(\'PLUGIN_ROOT\') + \'/scripts/run-hook.cmd\') codex prompt"',5),
            'diagnostic-cmd-direct':(r'cmd.exe /d /c call "%PLUGIN_ROOT%\scripts\run-hook.cmd" codex prompt',5),
            'diagnostic-cmd-no-call':(r'cmd.exe /d /s /c ""%PLUGIN_ROOT%\scripts\run-hook.cmd" codex prompt"',5),
            'diagnostic-argv-stdin':('cmd.exe /d /c call "'+sys.executable+'" -B "'+str(probe)+'" "'+str(marker)+'"',12),
        }
        try:
            if os.environ.get('SF_PERCENT_PATH')=='true':
                probes['diagnostic-delayed-python']=('cmd.exe /d /v:on /s /c ""'+sys.executable+'" -B "!PLUGIN_ROOT!\\scripts\\launch.py" --host codex --schema 1 prompt"',5)
            for name,(hook_command,timeout) in probes.items():
                contents=json.loads(original)
                contents['hooks'].pop('SessionStart',None)
                row=contents['hooks']['UserPromptSubmit'][0]['hooks'][0]
                row['commandWindows']=hook_command;row['timeout']=timeout
                config.write_text(json.dumps(contents),encoding='utf-8')
                trusted=run(trust+['apply','--codex',binary,'--cwd',str(project),'--plugin',pid],name+'-trust')
                require(trusted,name+' re-trust')
                turn(name,positive,True,sandbox='danger-full-access')
                print('QA-only registered command',name,hook_command,timeout,
                      marker.read_text(errors='replace') if marker.exists() else 'no synthetic invocation yet', flush=True)
        finally:
            config.write_bytes(original)
            assert digest(plug)==inventory
    require(run(trust+['remove','--plugin',pid],'remove-trust'),'remove trust')
    require(run([binary,'plugin','remove',pid],'remove-plugin'),'remove plugin')
    turn('removed',positive,False)
    if os.name=='nt' and os.environ.get('SF_PROBE_ONLY')!='true' and not report['cases']['tool']['pass']:
        turn('tool-removed','Read and create the synthetic release-tool.txt fixture.',False,run_tool=True)
        cases=report['cases']
        report['workspace_write_host_policy_control']=(cases['tool'].get('policy_rejected') and cases['tool-removed'].get('policy_rejected') and
                cases['tool-disposable-full-access']['pass'] and all(cases[k]['turn_completed'] and cases[k].get('tool_output') for k in ('tool','tool-removed')))
        print('Raw workspace-write outcomes and policy parity with plugin removed:',cases['tool'],cases['tool-removed'],report['workspace_write_host_policy_control'],flush=True)

try: go()
except Exception as exc: report['error']=str(exc);print('ERROR',repr(exc),flush=True)
finally: report_now();server.shutdown()
policy_controls={'tool','tool-removed'} if report.get('workspace_write_host_policy_control') else set()
sys.exit(bool(report.get('error')) or not all(c['pass'] for k,c in report['cases'].items() if k not in policy_controls))
