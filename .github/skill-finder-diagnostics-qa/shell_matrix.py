"""Replay the checked-in hook command in the actual selected Windows shell and effective policies."""
import base64
from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import winreg

PROMPT = 'Speed up a pandas groupby and merge on a 20 GB parquet dataset using the GPU with cuDF'
HIT = 'accelerated-computing-cudf'


def run(argv, payload=None, **kwargs):
    return subprocess.run(argv, input=json.dumps(payload) if payload is not None else None,
                          encoding='utf-8', errors='replace', capture_output=True, timeout=65, **kwargs)


def ps(shell, command):
    return [str(shell), '-NoLogo','-NoProfile','-NonInteractive','-EncodedCommand',
            base64.b64encode(command.encode('utf-16-le')).decode()]


# Restricted can prevent the built-in PowerShell.Security *module script* from importing.
# Read the current engine's own SecuritySupport.GetExecutionPolicy overloads in that case.
POLICY_QUERY = r"""
$ErrorActionPreference='Stop'
try {
  $m=Get-ExecutionPolicy -Scope MachinePolicy
  $e=Get-ExecutionPolicy
} catch {
  $t=[System.Management.Automation.PSObject].Assembly.GetType('System.Management.Automation.Internal.SecuritySupport',$true)
  $b=[Reflection.BindingFlags]'NonPublic, Public, Static'
  $scope=[Microsoft.PowerShell.ExecutionPolicyScope]
  $m=$t.GetMethod('GetExecutionPolicy',$b,$null,[Type[]]@([string],$scope),$null).Invoke($null,@('Microsoft.PowerShell',[Microsoft.PowerShell.ExecutionPolicyScope]::MachinePolicy))
  $e=$t.GetMethod('GetExecutionPolicy',$b,$null,[Type[]]@([string]),$null).Invoke($null,@('Microsoft.PowerShell'))
}
[Console]::WriteLine([string]$m+'|'+[string]$e)
"""

@contextmanager
def group_policy(mode):
    # Only the fresh Actions guest may temporarily change machine-policy data.
    assert os.environ['RUNNER_ENVIRONMENT']=='github-hosted' and os.environ['GITHUB_ACTIONS']=='true'
    areas = ('Software\\Policies\\Microsoft\\Windows\\PowerShell','Software\\Policies\\Microsoft\\PowerShellCore')
    old=[]
    try:
        for area in areas:
            key=winreg.CreateKeyEx(winreg.HKEY_LOCAL_MACHINE, area, 0, winreg.KEY_ALL_ACCESS|winreg.KEY_WOW64_64KEY)
            old.append((key,{}))
            for name,kind,value in [('EnableScripts',winreg.REG_DWORD,0 if mode=='Restricted' else 1),
                                    ('ExecutionPolicy',winreg.REG_SZ,mode)]:
                try: old[-1][1][name]=winreg.QueryValueEx(key,name)
                except FileNotFoundError: old[-1][1][name]=None
                winreg.SetValueEx(key,name,0,kind,value)
        yield
    finally:
        for key,values in old:
            for name,value in values.items():
                if value is None: winreg.DeleteValue(key,name)
                else: winreg.SetValueEx(key,name,0,value[1],value[0])
            winreg.CloseKey(key)


def check(subject, root, quick=False):
    plugin=root/"Finder's plugin é with spaces"
    shutil.copytree(subject/'plugins/nvidia-skills',plugin)
    private=root/'private-profile'
    shim=root/'runtime'
    shim.mkdir()
    system=Path(os.environ['SystemRoot'])/'System32'
    csc=next(Path(os.environ['SystemRoot']).glob('Microsoft.NET/Framework*/v4.0.30319/csc.exe'))
    real=Path(sys.executable)
    trace=root/'attempts.txt'
    source=Path(__file__).with_name('TracePython.cs')
    r=run([str(csc),'/nologo','/target:exe','/out:'+str(shim/'py.exe'),str(source)])
    assert r.returncode==0, r.stderr+r.stdout
    shutil.copy2(shim/'py.exe',shim/'nvidia-smi.exe')
    alias=root/'store/WindowsApps'
    alias.mkdir(parents=True)
    for name in ('py.exe','python.exe','python3.exe'):
        shutil.copy2(shim/'py.exe',alias/name)
    fallback=root/'cpython'
    fallback.mkdir();shutil.copy2(shim/'py.exe',fallback/'python.exe')
    ps5=system/'WindowsPowerShell/v1.0/powershell.exe'
    ps7=shutil.which('pwsh.exe'); assert ps7
    bash=next((p for p in (Path(os.environ['ProgramFiles'])/'Git/bin/bash.exe',Path(r'C:\Program Files\Git\bin\bash.exe')) if p.is_file()),None)
    assert bash
    gitusr=bash.parent.parent/'usr/bin'
    headers={key:os.environ[key] for key in ('SystemRoot','WINDIR','COMSPEC','PATHEXT','OS') if key in os.environ}
    env={**headers,'SF_REAL_PYTHON':str(real),'SF_PY_TRACE':str(trace),
         'CLAUDE_PLUGIN_ROOT':str(plugin),'PLUGIN_ROOT':str(plugin),'CURSOR_PLUGIN_ROOT':str(plugin),
         'HOME':str(private),'USERPROFILE':str(private),'LOCALAPPDATA':str(private/'Local'),'APPDATA':str(private/'Roaming'),
         'TEMP':str(root),'TMP':str(root),'COMPASS_DATA_DIR':str(root/'hook state'),'MSYS_NO_PATHCONV':'1','OS':'Windows_NT','LANG':'C.UTF-8','LC_ALL':'C.UTF-8'}
    files={n:json.loads((plugin/'hooks'/f'{n}.json').read_bytes())['hooks'] for n in ('hooks','codex-hooks','cursor-hooks')}
    def shell_call(shell, command, payload, entries, extra=None, cwd=None):
        childenv={**env,'PATH':os.pathsep.join(map(str,[*entries,system,ps5.parent])),**(extra or {})}
        if shell=='bash':
            pathspec=subprocess.check_output([str(gitusr/'cygpath.exe'),'-u',str(plugin)],text=True,encoding='utf-8',env={**os.environ,'LANG':'C.UTF-8','LC_ALL':'C.UTF-8'}).strip()
            childenv['CLAUDE_PLUGIN_ROOT']=pathspec
            childenv['PATH']+=os.pathsep+str(gitusr)
            argv=[str(bash),'--noprofile','--norc','-c',command]
        elif shell=='cmd':
            argv='"'+str(system/'cmd.exe')+'" /d /s /c "'+command+'"'
        else:
            command=command.replace('${CLAUDE_PLUGIN_ROOT}',str(plugin))
            argv=ps(ps5 if shell=='ps5' else ps7,command)
        trace.unlink(missing_ok=True)
        out=run(argv,payload,cwd=cwd or plugin,env=childenv)
        lines=trace.read_text(encoding='utf-8-sig').splitlines() if trace.exists() else []
        assert out.returncode==0 and len(out.stdout.splitlines())==1,(shell,command,out.returncode,out.stdout[-400:],out.stderr[-400:],lines)
        return json.loads(out.stdout),lines
    def row(shell,event,host,entries,expected,expected_calls,extra=None):
        if host=='claude':
            cmd=files['hooks'][event][0]['hooks'][0]['command']
        elif host=='codex':
            cmd=files['codex-hooks'][event][0]['hooks'][0]['commandWindows']
        else:
            cmd=files['cursor-hooks'][event][0]['command']
        payload={'hook_event_name':event,'session_id':'permissions','turn_id':'t','cwd':str(root),'prompt':PROMPT,'source':'startup'}
        if shell=='cmd' and host=='cursor':
            # Cursor on Windows resolves relative script files and executes them through PowerShell.
            raise ValueError('Use the Windows Cursor PowerShell route')
        obj,started=shell_call(shell,cmd,payload,entries,extra)
        assert len(started)==expected_calls,(shell,event,started,obj)
        if expected=='hit': assert HIT in json.dumps(obj),(shell,event,obj,started)
        if expected=='neutral': assert obj=={},(shell,event,obj,started)
        if expected=='reload': assert obj.get('hookSpecificOutput',{}).get('reloadSkills') is True,(shell,event,obj,started)
        print('PASS registered',host,event,shell,'expected',expected,'interpreter attempts',len(started),flush=True)
    if quick:
        for h in ('ps5','ps7'):
            row(h,'UserPromptSubmit','claude',[shim],'hit',1)
            row(h,'UserPromptSubmit','claude',[],'neutral',0)
        row('bash','UserPromptSubmit','claude',[shim],'hit',1)
        row('cmd','UserPromptSubmit','codex',[shim],'hit',1)
        launcher=plugin/'scripts/launch.py';original=launcher.read_bytes()
        tracemsg={'utf8':'café 中🙂','padding':'x'*12288}
        try:
            launcher.write_text("import sys; sys.stdout.write("+repr(json.dumps(tracemsg,ensure_ascii=True)+'\n')+")",encoding='utf-8')
            real_command=files['hooks']['UserPromptSubmit'][0]['hooks'][0]['command']
            result,started=shell_call('ps5',real_command,{'prompt':'café中'},[shim])
            assert result==tracemsg and len(started)==1,(list(result),len(started))
            print('PASS >12kiB single JSON reply and Unicode round-trip',flush=True)
            launcher.write_text("print('noise-before-failure'); raise SystemExit(2)",encoding='utf-8')
            row('ps5','UserPromptSubmit','claude',[shim],'neutral',1)
            launcher.write_text("pass",encoding='utf-8')
            row('ps5','UserPromptSubmit','claude',[shim],'neutral',1)
        finally:
            launcher.write_bytes(original)
    else:
        for fallback_entries in ([alias,shim,fallback],[alias,fallback]):
            for shell in ('ps5','ps7','bash'):
                row(shell,'UserPromptSubmit','claude',fallback_entries,'hit',1)
        for shell in ('ps5','ps7','bash'):
            row(shell,'SessionStart','claude',[shim],'reload',1)
            row(shell,'UserPromptSubmit','claude',[alias],'neutral',0)
            row(shell,'UserPromptSubmit','claude',[],'neutral',0)
            row(shell,'UserPromptSubmit','claude',[shim],'neutral',1,{'SF_FAKE_UNSUPPORTED':'1'})
        for shell in ('cmd','ps5','ps7'):
            row(shell,'UserPromptSubmit','codex',[shim],'hit',1)
    # Enforced, independently measured in each fresh PS host. An unsigned script must actually be rejected.
    unsigned=root/'policy-probe.ps1';unsigned.write_text('Write-Output "UNSIGNED_RAN"')
    for mode in ('Restricted','AllSigned'):
        with group_policy(mode):
            for shell,exe in [('ps5',ps5),('ps7',ps7)]:
                q=run(ps(exe,POLICY_QUERY))
                assert q.stdout.strip()==mode+'|'+mode,(exe,mode,q.stdout,q.stderr)
                q=run([str(exe),'-NoProfile','-NonInteractive','-File',str(unsigned)])
                assert q.returncode!=0 and 'UNSIGNED_RAN' not in q.stdout,(mode,q.stdout,q.stderr)
                row(shell,'UserPromptSubmit','claude',[shim],'hit',1)
                row(shell,'UserPromptSubmit','codex',[shim],'hit',1)
                print('PASS machine policy',mode,shell,'unsigned .ps1 blocked and registered .cmd ran',flush=True)
    if not quick:
        # The unsupported floor must be exercised by a real 3.8 interpreter, independently of the failing launcher stub.
        import io, hashlib, urllib.request, zipfile
        uri='https://www.python.org/ftp/python/3.8.10/python-3.8.10-embed-amd64.zip'
        with urllib.request.urlopen(uri,timeout=45) as body:blob=body.read()
        assert hashlib.sha256(blob).hexdigest()=='abbe314e9b41603dde0a823b76f5bbbe17b3de3e5ac4ef06b759da5466711271'
        legacy=root/'official-38';legacy.mkdir()
        with zipfile.ZipFile(io.BytesIO(blob)) as z:z.extractall(legacy)
        old=legacy/'python.exe';v=run([str(old),'--version'])
        assert v.returncode==0 and '3.8.10' in v.stdout,v
        print('Verified official CPython 3.8.10, expected neutral response',flush=True)
        row('ps5','UserPromptSubmit','claude',[shim],'neutral',1,{'SF_REAL_PYTHON':str(old)})
        for trigger in ('startup','clear','resume','compact'):
            cmd=files['hooks']['SessionStart'][0]['hooks'][0]['command']
            o,attempts=shell_call('ps5',cmd,{'hook_event_name':'SessionStart','source':trigger,'session_id':'no-probe','cwd':str(root)},[shim])
            assert len(attempts)==1 and 'nvidia-smi' not in attempts[0],(trigger,attempts)
            assert bool(o.get('hookSpecificOutput',{}).get('reloadSkills'))==(trigger in ('startup','clear')),(trigger,o)
        print('PASS four SessionStart triggers: no nvidia-smi invocation, expected reload on startup/clear',flush=True)
    for script in (plugin/'scripts').glob('*.cmd'):
        assert b'\r' not in script.read_bytes(), script
