"""Validate an accepted native installation, then disable and verify it in another native session."""
import hashlib
import json
import os
from pathlib import Path
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import time
import urllib.request


source=Path(__file__).resolve().parent
qa=Path(os.environ["RUNNER_TEMP"])/"finder-hermes-qa"
ev=qa/"evidence"
scan=json.loads((ev/"native-scan.json").read_text())
if not scan["installed"]:
    print("Native install is awaiting operator consent. No plugin is enabled.")
    raise SystemExit(0)
for f in ("host_run.py","provider.py","cases.py","faults.py","gateway_case.py"):
    shutil.copyfile(source/f,qa/f)
sys.path.insert(0,str(qa))
from host_run import HOST,env_for
from hermes_cli.config import yaml
name="release"
profile=qa/"profiles"/name/".hermes"
root=profile/"plugins/nvidia-skills"
env=env_for(name)
git=shutil.which("git")
pin=scan["release"]
checkout=qa/"expected"
subprocess.run([git,"init","-q",str(checkout)],check=True)
subprocess.run([git,"-C",str(checkout),"fetch","-q","--depth","1","https://github.com/yashrajp22/skills.git",pin],check=True)

def compare(label):
    wanted={}
    tree=subprocess.check_output([git,"-C",str(checkout),"ls-tree","-r","-z",pin+":plugins/nvidia-skills"])
    for row in tree.split(b"\0"):
        if not row: continue
        fields,n=row.split(b"\t",1)
        mode,_,oid=fields.decode().split()
        wanted[n.decode()]=(mode,oid)
    found=set(); changed=[]; eol=[]; mode_errors=[]
    for p in root.rglob("*"):
        if p.is_dir() and not p.is_symlink():continue
        rel=p.relative_to(root).as_posix()
        if ".git" in Path(rel).parts:continue
        found.add(rel)
        if rel not in wanted:continue
        data=os.fsencode(os.readlink(p)) if p.is_symlink() else p.read_bytes()
        digest=lambda b:hashlib.sha1(b"blob "+str(len(b)).encode()+b"\0"+b).hexdigest()
        mode,oid=wanted[rel]
        if digest(data)!=oid:
            changed.append(rel)
            if digest(data.replace(b"\r\n",b"\n"))==oid:eol.append(rel)
        if os.name!="nt" and bool(p.stat().st_mode & 0o111)!=(mode=="100755"):mode_errors.append(rel)
    missing=sorted(set(wanted)-found)
    out={"pin":pin,"expected":len(wanted),"matched":len(wanted)-len(changed)-len(missing),"missing":missing,"changed":changed,"line_ending_only":eol,"mode_mismatches":mode_errors,"mode_check":"NTFS does not expose a POSIX executable bit; upstream modes come from Git." if os.name=="nt" else "Git and local modes compared.","host_extras":sorted(found-set(wanted))}
    (ev/("installed-"+label+".json")).write_text(json.dumps(out,indent=2))
    return not changed and not missing and not mode_errors


def stop_gateway(proc):
    if os.name=="nt":
        # The Windows console script can start a separate Python gateway process.
        # Terminate only the process tree from this fixture and its own recorded gateway.
        pidfile=profile/"gateway.pid"
        pids=[proc.pid]
        if pidfile.is_file():
            record=json.loads(pidfile.read_text())
            if Path(record.get("hermes_home",""))==profile and record.get("kind")=="hermes-gateway":
                pids.append(record["pid"])
        for pid in dict.fromkeys(pids):
            subprocess.run(["taskkill.exe","/PID",str(pid),"/T","/F"],capture_output=True,timeout=20)
    else:
        proc.terminate()
    try:proc.wait(timeout=15)
    except subprocess.TimeoutExpired:proc.kill();proc.wait()

before=compare("before")
pconfig=profile/"config.yaml"
config=yaml.safe_load(pconfig.read_text(encoding="utf-8")) or {}
provider=subprocess.Popen([sys.executable,"-B",str(qa/"provider.py")],cwd=qa)
gateway=None
log=None
try:
    for _ in range(100):
        if (qa/"fixture-port").exists():break
        time.sleep(.05)
    provider_port=int((qa/"fixture-port").read_text())
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0)); port=sock.getsockname()[1]
    config["model"]={"default":"finder-qa","provider":"custom","base_url":f"http://127.0.0.1:{provider_port}/v1","api_key":"local-fixture","api_mode":"chat_completions"}
    config["_config_version"]=57
    config["terminal"]={"backend":"local","cwd":str(profile.parent)}
    pconfig.write_text(yaml.safe_dump(config,sort_keys=False),encoding="utf-8")
    (profile/".env").write_text(f"API_SERVER_ENABLED=true\nAPI_SERVER_HOST=127.0.0.1\nAPI_SERVER_PORT={port}\nAPI_SERVER_KEY={secrets.token_urlsafe(32)}\n",encoding="utf-8")
    data=profile/"plugin-data/nvidia-skills"
    data.mkdir(exist_ok=True,parents=True,mode=0o700)
    if os.name=="nt":
        import csv
        identity=subprocess.check_output(["whoami.exe","/user","/fo","csv","/nh"],text=True).strip()
        sid=next(csv.reader([identity]))[1]
        subprocess.run(["icacls.exe",str(data),"/inheritance:r","/grant:r","*"+sid+":(OI)(CI)F",
                        "*S-1-5-18:(OI)(CI)F","*S-1-5-32-544:(OI)(CI)F"],check=True,capture_output=True)
    (data/"config.json").write_text('{"stage_log":true}',encoding="utf-8")
    doctor=subprocess.run([sys.executable,"-B",str(root/"scripts/doctor.py"),"--host","hermes","--json"],env=env,cwd=profile.parent,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=45)
    (ev/"installed-doctor.json").write_text(doctor.stdout,encoding="utf-8")
    after=False
    for phase in ("enabled","disabled","uninstalled"):
        if phase=="uninstalled":
            after=compare("restored")
            subprocess.run([str(HOST),"plugins","remove","nvidia-skills"],env=env,cwd=profile.parent,check=True)
            if root.exists(): raise RuntimeError("The package directory survived native removal.")
        if phase=="disabled":
            subprocess.run([str(HOST),"plugins","disable","nvidia-skills"],env=env,cwd=profile.parent,check=True)
        listed=subprocess.run([str(HOST),"plugins","list"],env=env,cwd=profile.parent,capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=80)
        (ev/("native-list-"+phase+".txt")).write_text("\n".join(s for s in listed.stdout.splitlines() if "nvidia-skills" in s),encoding="utf-8")
        log=(qa/("gateway-"+phase+".log")).open("wb")
        gateway=subprocess.Popen([str(HOST),"gateway","run"],env=env,cwd=profile.parent,stdout=log,stderr=subprocess.STDOUT)
        for _ in range(75):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health",timeout=.5) as r:
                    if r.status==200:break
            except OSError:
                if gateway.poll() is not None:raise RuntimeError("Native gateway exited during startup")
                time.sleep(.5)
        subprocess.run([sys.executable,str(qa/"cases.py"),name,phase],check=True,cwd=qa,timeout=700)
        if phase=="enabled":
            subprocess.run([sys.executable,str(qa/"faults.py"),name],check=True,cwd=qa,timeout=540)
        stop_gateway(gateway)
        gateway=None;log.close();log=None
    checks={}
    for phase in ("enabled","disabled","uninstalled"):
        rows=json.loads((ev/(name+"-"+phase+"-native.json")).read_text())
        for r in rows:
            receipts=r["provider_requests"]
            wanted=phase=="enabled" and r["case"] in ("matching","specific")
            ok=r["turn_ok"] and bool(receipts) and all(x["injected"]==wanted for x in receipts)
            if wanted: ok=ok and all(x["approval_guidance"] and x["cudf" if r["case"]=="matching" else "neural"] for x in receipts)
            if phase!="enabled":ok=ok and not r["stage_events"]
            checks[phase+" "+r["path"]+" "+r["case"]]=ok
    for r in json.loads((ev/(name+"-fault-controls.json")).read_text()):
        ok=r["turn_returned"] and r["observed_tool_effect"] and not r["error_output_reached_model"] and not r["registered_guard_called"]
        if r["mode"]!="healthy":ok=ok and "prompt" in r["entry_calls"]
        checks[r["mode"]+" "+r["action"]]=ok
    checks["installed bytes"]=before
    checks["restored bytes"]=after
    (ev/"checks.json").write_text(json.dumps(checks,indent=2))
    for key in checks:print(key,checks[key])
    if not all(checks.values()): raise SystemExit("A native case failed; see evidence.")
finally:
    if gateway is not None:stop_gateway(gateway)
    if log is not None:log.close()
    provider.terminate();provider.wait(timeout=8)
