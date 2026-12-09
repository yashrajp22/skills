"""Run the real native installer. Stop on caution unless this exact report has been approved."""
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import shutil
import subprocess
import sys
import threading
import time

ROOT = Path(os.environ["RUNNER_TEMP"])/"finder-hermes-qa"
EVIDENCE = ROOT / "evidence"
EVIDENCE.mkdir(parents=True,exist_ok=True)
RELEASE = "cf0331a6a9bcd7f074892a1c2e4319169a7712a3"
# When an operator approves this host, revision and findings, replace only that tuple.
APPROVED = {("win32", "cf0331a6a9bcd7f074892a1c2e4319169a7712a3",
             "a1f6ef0cc20763088bae9e1afffd90ec0d84ac8e640ed6985195b15478c98eed")}
repo = "yashrajp22/skills/plugins/nvidia-skills"
profile = ROOT/"profiles"/"release"/".hermes"
profile.mkdir(parents=True,exist_ok=True,mode=0o700)
env={k:os.environ[k] for k in ("SystemRoot","TEMP","TMP","COMSPEC","PATHEXT","LANG","TERM") if k in os.environ}
if os.name=="nt":
    system=Path(os.environ["SystemRoot"])
    selected=Path(shutil.which("git.exe"))
    git=selected.parent.parent/"cmd"/"git.exe"
    if not git.is_file(): raise RuntimeError("Git cmd-only entry is missing")
    paths=[str(system/"System32"),str(system),str(system/"System32/WindowsPowerShell/v1.0"),str(git.parent)]
    env.update(USERPROFILE=str(profile.parent),LOCALAPPDATA=str(ROOT/"scan-local"),APPDATA=str(ROOT/"scan-roaming"))
else:
    paths=["/usr/local/bin","/usr/bin","/bin"]
env.update(PATH=os.pathsep.join(paths),HOME=str(profile.parent),HERMES_HOME=str(profile),GIT_TERMINAL_PROMPT="0",
           NO_COLOR="1",TERM="dumb",COLUMNS="200",HERMES_DISABLE_LAZY_INSTALLS="1",PYTHONDONTWRITEBYTECODE="1")
binary=Path(sys.executable).with_name("hermes.exe" if os.name=="nt" else "hermes")
command=[str(binary),"plugins","install",repo,"--enable","--ref",RELEASE]

if os.name=="nt":
    from winpty import PtyProcess
    child=PtyProcess.spawn(subprocess.list2cmdline(command),cwd=str(profile.parent),env=env,dimensions=(60,200))
    events=queue.Queue()
    def receive():
        try:
            while child.isalive():
                chunk=child.read(8192)
                if chunk: events.put(chunk)
        except (EOFError,OSError): pass
        finally: events.put(None)
    threading.Thread(target=receive,daemon=True).start()
    def reply(text): child.write(text+"\r")
else:
    import pexpect
    child=pexpect.spawn(command[0],command[1:],cwd=str(profile.parent),env=env,encoding="utf-8",timeout=1,dimensions=(60,200))
    def reply(text): child.sendline(text)
transcript=""
sent=False
verdict=""
findings=[]
digest=""
decision="no caution observed"
end=time.monotonic()+200
try:
    while time.monotonic()<end:
        if os.name=="nt":
            try: chunk=events.get(timeout=.5)
            except queue.Empty: continue
            if chunk is None: break
        else:
            try: chunk=child.read_nonblocking(8192,timeout=.5)
            except pexpect.TIMEOUT: continue
            except pexpect.EOF: break
        transcript+=chunk
        clean=re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]","",transcript).replace("\r","")
        if not sent and "Install anyway?" in clean and "[y/N]" in clean:
            findings=re.findall(r"^\s*(HIGH|MEDIUM|LOW|CRITICAL)\s+([a-z_]+)\s+([^:\s]+):\d+",clean,re.M)
            digest=hashlib.sha256(json.dumps(sorted(findings),separators=(",",":")).encode()).hexdigest()
            authorize=(sys.platform,RELEASE,digest) in APPROVED
            decision="accepted explicit host-and-finding approval" if authorize else "declined pending host-and-finding approval"
            reply("y" if authorize else "n")
            sent=True
            verdict="caution"
    else:
        decision="native installer timeout"
finally:
    if os.name=="nt":
        if child.isalive(): child.terminate(force=True)
    else:
        child.close(force=True)
clean=re.sub(r"\x1b\[[0-?]*[ -/]*[@-~]","",transcript).replace("\r","")
installed=(profile/"plugins/nvidia-skills/plugin.yaml").is_file()
report={"os":sys.platform,"release":RELEASE,"native_command":"hermes plugins install "+repo+" --enable --ref "+RELEASE,"verdict":verdict or ("installed without caution" if installed else "see installer result"),"decision":decision,"finding_sha256":digest,"findings":findings,"installed":installed}
(EVIDENCE/"native-scan.json").write_text(json.dumps(report,indent=2)+"\n",encoding="utf-8")
(EVIDENCE/"native-scan.txt").write_text(clean,encoding="utf-8")
print(json.dumps(report),flush=True)
if not sent and not installed:
    print(clean[-2000:],flush=True)
    raise SystemExit(1)
