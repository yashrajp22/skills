"""Native test host process and disposable host-specific environment."""
import os
from pathlib import Path
import shutil
import subprocess
import sys

QA=Path(__file__).resolve().parent
HOST=Path(sys.executable).with_name("hermes.exe" if os.name=="nt" else "hermes")

def env_for(name):
    profile=QA/"profiles"/name/".hermes"
    env={k:os.environ[k] for k in ("SystemRoot","COMSPEC","PATHEXT","TEMP","TMP","LANG") if k in os.environ}
    if os.name=="nt":
        system=Path(os.environ["SystemRoot"])
        selected=Path(shutil.which("git.exe"))
        git=selected.parent.parent/"cmd"/"git.exe"
        if not git.is_file(): raise RuntimeError("Git cmd-only entry is missing")
        paths=[system/"System32",system,system/"System32/WindowsPowerShell/v1.0",git.parent]
        env.update(USERPROFILE=str(profile.parent),LOCALAPPDATA=str(QA/"scan-local"),APPDATA=str(QA/"scan-roaming"))
    else:
        paths=["/usr/local/bin","/usr/bin","/bin"]
    env.update(PATH=os.pathsep.join(str(p) for p in paths),HOME=str(profile.parent),HERMES_HOME=str(profile),
               GIT_TERMINAL_PROMPT="0",PYTHONDONTWRITEBYTECODE="1",NO_COLOR="1",COMPASS_STAGE_LOG="1",HERMES_DISABLE_LAZY_INSTALLS="1",TERM="dumb")
    return env

if __name__=="__main__":
    name=sys.argv[1]
    proc=subprocess.run([str(HOST),*sys.argv[2:]],env=env_for(name),cwd=QA/"profiles"/name)
    raise SystemExit(proc.returncode)
