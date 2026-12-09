"""Isolate cold and warm child startup in the exact public test's restricted Windows environment."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

repo = Path.cwd() / 'subject'
sys.path.insert(0, str(repo / '.github/scripts/tests'))
from test_skill_finder_windows_hooks import ClaudeHooksTest, CUDF, EVENTS
case=ClaudeHooksTest('test_codex_windows_commands_use_the_native_dispatcher')
case.setUp()
try:
    case.install_interpreter()
    exe=case.bin/'py.exe'
    sys32=Path(os.environ['SystemRoot'])/'System32'
    env=dict(case.env,PATH=os.pathsep.join((str(case.bin),str(sys32))),
             PLUGIN_ROOT=str(case.plugin),PLUGIN_DATA=str(case.data))
    print('Setup Python',sys.executable,'source of py',shutil.which('py.exe'),'copied py',exe,
          'fixture env keys',sorted(env),flush=True)
    cmd=json.loads((case.plugin/'hooks/codex-hooks.json').read_bytes())['hooks']['UserPromptSubmit'][0]['hooks'][0]['commandWindows']
    payload=json.dumps(dict(EVENTS['UserPromptSubmit'],hook_event_name='UserPromptSubmit',
                            session_id='codex-hook',cwd=str(case.work))).encode()
    python=[str(exe),'-3','-I','-S','-B','-c','import sys;print(sys.version,sys.executable)']
    powershell=[str(sys32/'WindowsPowerShell/v1.0/powershell.exe'),'-NoProfile','-NonInteractive','-Command',"[Console]::WriteLine('ok')"]
    operations={'direct':(cmd,False,payload),'registered':(cmd,True,payload),'python':(python,False,None),'powershell':(powershell,False,None)}
    for name in [sys.argv[1],*operations, *operations]:
        command,shell,data = operations[name]
        start=time.monotonic()
        p=subprocess.run(command,shell=shell,input=data,cwd=case.work,env=env,capture_output=True,timeout=50,executable=str(sys32/'cmd.exe') if name=='direct' else None)
        elapsed=time.monotonic()-start
        stdout=p.stdout.decode(errors='replace')
        if name in ('registered','direct'):
            print('TIMED',name,round(elapsed,3),'s, status',p.returncode,'cuDF',CUDF in stdout,'neutral',stdout.strip()=='{}','stderr bytes',len(p.stderr),flush=True)
            assert CUDF in stdout and p.returncode==0
        else:
            print('TIMED',name,round(elapsed,3),'s, status',p.returncode,'result',stdout.strip(),'stderr bytes',len(p.stderr),flush=True)
finally:
    case.doCleanups()
