"""Exercise the isolated native Hermes chat and gateway against the loopback fixture."""
import json,subprocess,sys,time
from pathlib import Path
qa=Path(__file__).resolve().parent
name,mode=sys.argv[1:3]
profile=qa/"profiles"/name/".hermes"
ev=qa/"evidence"
cases=[("matching","speed up this pandas groupby on my GPU"),("unrelated","write a haiku about autumn"),
       ("generic","Help me deploy a secure web application."),("general","Which NVIDIA skills can help with simulation and robotics?"),
       ("specific","How can I turn real-world driving footage into a 3D neural scene for simulation?"),("adjacent","Help me deploy a secure OpenClaw agent.")]
if mode in ("disabled","uninstalled"): cases=cases[:1]
out=[]
for path,case,prompt in [("cli",key,p) for key,p in cases]+[("gateway",key,p) for key,p in cases[:2]]:
    stage=profile/"plugin-data/nvidia-skills/stage-log.jsonl"
    mark=stage.stat().st_size if stage.exists() else 0
    requestlog=qa/"fixture-requests.jsonl"
    offset=requestlog.stat().st_size if requestlog.exists() else 0
    if path=="cli":
        cmd=[sys.executable,str(qa/"host_run.py"),name,"chat","--oneshot","-q",prompt]
    else:
        cmd=[sys.executable,str(qa/"gateway_case.py"),name,prompt]
    p=subprocess.run(cmd,capture_output=True,text=True,encoding="utf-8",errors="replace",cwd=profile.parent,timeout=95)
    with requestlog.open("rb") as f:
        f.seek(offset)
        records=[json.loads(line) for line in f if line.strip()]
    userturn=[]
    for row in records:
        if row["path"]!="/v1/chat/completions":continue
        if row["tools"] and prompt in json.dumps(row["messages"]):
            userturn.append(row)
    summaries=[]
    for row in userturn:
        sections=[m for m in row["messages"] if "NVIDIA Skill Finder" in str(m) or "accelerated-computing-cudf" in str(m) or "neural-reconstruction" in str(m)]
        marked=[m for m in sections if "--skill" in str(m) or "https://github.com/NVIDIA/skills/tree/" in str(m)]
        summaries.append({"injected":bool(marked),"cudf":any("accelerated-computing-cudf" in str(m) for m in marked),"neural":any("neural-reconstruction" in str(m) for m in marked),"approval_guidance":any("approv" in str(m).lower() or "permission" in str(m).lower() for m in marked),"roles":[m["role"] for m in marked]})
    stage_rows=[]
    if stage.exists():
        with stage.open("rb") as f:
            f.seek(mark)
            stage_rows=[json.loads(line) for line in f if line.strip()]
    out.append({"stage_events":[{"stage":r.get("stage"),"selected":r.get("selected_ids")} for r in stage_rows],"path":path,"case":case,"prompt":prompt,"exit":p.returncode,"turn_ok":"Hermes release fixture completed." in p.stdout,"provider_requests":summaries,"error":p.stderr.strip()[-250:] if p.returncode else ""})
    (ev/(name+"-"+mode+"-native.json")).write_text(json.dumps(out,indent=2)+"\n")
    print(path,case,out[-1]["turn_ok"],summaries,flush=True)
