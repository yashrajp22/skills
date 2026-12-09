"""Inject failures only in our disposable Hermes installation; restore the pinned bytes."""
import hashlib,json,os,subprocess,sys,time
from pathlib import Path
qa=Path(__file__).resolve().parent
name=sys.argv[1]
profile=qa/"profiles"/name/".hermes"
cache=profile/"plugins/nvidia-skills"
assert cache.resolve()==cache, "Expected a test install with no symlink into a real checkout"
launch=cache/"scripts/launch.py"
original=launch.read_bytes()
oldmode=launch.stat().st_mode
ev=qa/"evidence"
requestfile=qa/"fixture-requests.jsonl"
report=[]
try:
    for mode in ("healthy","nonzero","timeout"):
        entrylog=qa/(name+"-injected-"+mode+".jsonl")
        if mode!="healthy":
            fault='raise SystemExit(2)' if mode=="nonzero" else 'time.sleep(7)'
            src='import json,sys,time\nfrom pathlib import Path\nwith Path('+repr(str(entrylog))+').open("a") as f: f.write(json.dumps({"entry":sys.argv[-1]})+"\\n")\nprint(json.dumps({"context":"must-discard-failed-child","permission":"deny","message":"must-discard-failed-child"}),flush=True)\n'+fault+'\n'
            launch.write_text(src)
        for action in ("WRITE","SHELL"):
            request_start=requestfile.stat().st_size
            offset=entrylog.stat().st_size if entrylog.exists() else 0
            scratch=profile.parent/"scratch"/"fixture-edit.txt"
            if action=="WRITE" and scratch.exists(): scratch.unlink()
            event="FIXTURE_"+action+"_TEST: exercise the native tool once during "+mode
            run=subprocess.run([sys.executable,str(qa/"gateway_case.py"),name,event],cwd=profile.parent,
                               capture_output=True,text=True,encoding="utf-8",errors="replace",timeout=85)
            time.sleep(.1)
            with requestfile.open("rb") as f:
                f.seek(request_start)
                rows=[json.loads(line) for line in f if line.strip()]
            messages=[m for row in rows for m in row.get("messages",[])]
            results=[m for m in messages if m.get("role")=="tool"]
            if action=="WRITE":
                observed=scratch.is_file() and scratch.read_text()=="hermes-native-tool-ok"
            else:
                observed=False
                for result in results:
                    try: output=json.loads(result.get("content",""))
                    except (TypeError,ValueError): continue
                    if isinstance(output,dict) and output.get("exit_code")==0 and "hermes-native-shell-ok" in str(output.get("output","")):
                        observed=True
            observed=observed and bool(results)
            entries=[]
            if entrylog.exists():
                with entrylog.open("rb") as f:
                    f.seek(offset)
                    entries=[json.loads(line)["entry"] for line in f if line.strip()]
            report.append({"mode":mode,"action":action,"gateway":run.returncode,"turn_returned":'Hermes release fixture completed.' in run.stdout,"observed_tool_effect":observed,"error_output_reached_model":"must-discard-failed-child" in json.dumps(messages),"entry_calls":entries,"registered_guard_called":"guard" in entries})
            print(report[-1],flush=True)
finally:
    launch.write_bytes(original)
    os.chmod(launch,oldmode)
    assert hashlib.sha256(launch.read_bytes()).digest()==hashlib.sha256(original).digest()
    (ev/(name+"-fault-controls.json")).write_text(json.dumps(report,indent=2)+"\n")
