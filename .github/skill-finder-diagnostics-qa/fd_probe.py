"""Probe the Windows CRT's inheritance of nonstandard descriptors through an installed launcher."""
import os
import sys
import tempfile
from pathlib import Path
import subprocess
from pathlib import Path

with tempfile.TemporaryDirectory() as tmp:
    root=Path(tmp)
    py=root/'probe.py'
    py.write_text("""import os, sys
print('suppressed-stdout',flush=True)
print('suppressed-stderr',file=sys.stderr,flush=True)
try:
    import msvcrt
    h=msvcrt.get_osfhandle(3)
    n=os.write(3,'large-unicode:'.encode()+('é'*5000).encode('utf-8')+b'\\n')
    info='handle '+str(h)+' bytes '+str(n)
except Exception as exc:
    info=type(exc).__name__+' '+str(exc)
open(os.environ['PROBE_OUT'],'w').write(info)
raise SystemExit(71)
""",encoding='utf-8')
    for name,exe,flags in [('native',sys.executable,''),('launcher',os.environ['SF_REAL_LAUNCHER'],' -3')]:
        for out in ['plain','pipe']:
            side=root/'side.txt';side.unlink(missing_ok=True)
            expected='large-unicode:'+'é'*5000
            cmd=root/'probe.cmd'
            cmd.write_text('@echo off\n"'+exe+'"'+flags+' -I -S -B -X utf8 "'+str(py)+'" 3>&1 1>nul 2>nul\nexit /b %errorlevel%\n',encoding='ascii')
            run=subprocess.run([os.environ['COMSPEC'],'/d','/c',cmd],env=dict(os.environ,PROBE_OUT=str(side)),cwd=root,capture_output=True)
            text=run.stdout.decode('utf-8',errors='replace').rstrip()
            print('DESCRIPTOR',name,out,'returncode',run.returncode,'data preserved',text==expected,
                  'stdout bytes',len(run.stdout),'stderr bytes',len(run.stderr),'in child',side.read_text() if side.exists() else 'no evidence',flush=True)
            assert run.returncode==71
