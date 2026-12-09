"""Native Hermes readiness using an isolated, credential-free, loopback-only model."""
import json
import os
from pathlib import Path
import platform
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

qa = Path(os.environ["RUNNER_TEMP"]) / "finder-hermes-qa"
qa.mkdir(mode=0o700, exist_ok=True)
evidence = qa / "evidence"
evidence.mkdir(exist_ok=True)
profile = qa / "home" / ".hermes"
profile.mkdir(parents=True, mode=0o700, exist_ok=True)
project = qa / "project"
project.mkdir(exist_ok=True)
receipts = []
answer = "Local Hermes fixture completed."


class LocalProvider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send(self, payload, mime="application/json"):
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_GET(self):
        self.send(json.dumps({"object":"list","data":[{"id":"hermes-qa","object":"model","owned_by":"fixture"}]}).encode())

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or "{}")
        receipts.append({"path": self.path, "roles": [m.get("role") for m in body.get("messages", [])],
                         "cudf": "accelerated-computing-cudf" in json.dumps(body.get("messages", [])),
                         "real_prompt": "local native preflight" in json.dumps(body.get("messages", []))})
        common = {"id": "chatcmpl-local", "model": "hermes-qa", "created": int(time.time())}
        if body.get("stream"):
            deltas = [({"role":"assistant", "content":answer},None),({},"stop")]
            lines = ["data: "+json.dumps(dict(common, object="chat.completion.chunk",choices=[dict(index=0,delta=d,finish_reason=f)]))+"\n\n" for d,f in deltas]
            self.send(("".join(lines)+"data: [DONE]\n\n").encode(),"text/event-stream")
        else:
            self.send(json.dumps(dict(common,object="chat.completion",choices=[{"index":0,"message":{"role":"assistant","content":answer},"finish_reason":"stop"}],usage={"prompt_tokens":5,"completion_tokens":5,"total_tokens":10})).encode())


def write_result(name, value):
    (evidence / name).write_text(json.dumps(value,indent=2)+"\n",encoding="utf-8")


server = ThreadingHTTPServer(("127.0.0.1",0),LocalProvider)
threading.Thread(target=server.serve_forever,daemon=True).start()
with socket.socket() as sock:
    sock.bind(("127.0.0.1",0))
    port = sock.getsockname()[1]
token = secrets.token_urlsafe(32)
(profile / "config.yaml").write_text(f"_config_version: 57\nmodel:\n  provider: custom\n  default: hermes-qa\n  api_key: fixture\n  base_url: http://127.0.0.1:{server.server_port}/v1\n  api_mode: chat_completions\n",encoding="utf-8")
(profile / ".env").write_text(f"API_SERVER_ENABLED=true\nAPI_SERVER_HOST=127.0.0.1\nAPI_SERVER_PORT={port}\nAPI_SERVER_KEY={token}\n",encoding="utf-8")
binary = Path(sys.executable).with_name("hermes.exe" if os.name=="nt" else "hermes")
env = {key:os.environ[key] for key in ("SystemRoot","COMSPEC","PATHEXT","TEMP","TMP","LANG") if key in os.environ}
if os.name=="nt":
    sysroot = Path(os.environ["SystemRoot"])
    selected=Path(shutil.which("git.exe"))
    git=selected.parent.parent/"cmd"/"git.exe"
    if not git.is_file(): raise RuntimeError("Git cmd-only entry is missing")
    paths = [str(sysroot/"System32"), str(sysroot), str(sysroot/"System32/WindowsPowerShell/v1.0"), str(git.parent)]
    env.update(USERPROFILE=str(profile.parent),APPDATA=str(qa/"roaming"),LOCALAPPDATA=str(qa/"local"))
else:
    paths=["/usr/local/bin","/usr/bin","/bin"]
env.update(PATH=os.pathsep.join(paths),HOME=str(profile.parent),HERMES_HOME=str(profile),NO_COLOR="1",PYTHONDONTWRITEBYTECODE="1",HERMES_DISABLE_LAZY_INSTALLS="1",GIT_TERMINAL_PROMPT="0")
wslenv = shutil.which("wsl.exe",path=env["PATH"]) if os.name=="nt" else None
wsl = subprocess.run([wslenv,"--list","--quiet"],capture_output=True,timeout=20) if wslenv else None
wsltext = (wsl.stdout+wsl.stderr).decode("utf-16-le","replace").replace("\0","").strip()[:320] if wsl else None
meta = {"system":platform.platform(),"architecture":platform.machine(),"python":sys.version.split()[0],"host_source":"2e0157dd930767521e3f9ed1a7f61a7b59a0576d","host_binary":binary.name,"bash_path":shutil.which("bash",path=env["PATH"]), "git_executable":shutil.which("git",path=env["PATH"]), "path_exposes_bash":bool(shutil.which("bash",path=env["PATH"])),"wsl_status":wsl.returncode if wsl else None,"wsl_inventory":wsltext}
meta["sh_path"] = shutil.which("sh",path=env["PATH"])
meta["python3_path"] = shutil.which("python3",path=env["PATH"])
meta["py_launcher_path"] = shutil.which("py",path=env["PATH"])
write_result("host.json",meta)
print(json.dumps(meta),flush=True)
with (qa/"gateway.log").open("wb") as log:
    host=subprocess.Popen([str(binary),"gateway","run"],cwd=project,env=env,stdout=log,stderr=subprocess.STDOUT)
    try:
        for _ in range(90):
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/health",timeout=1) as r:
                    if r.status==200: break
            except OSError:
                if host.poll() is not None: break
                time.sleep(1)
        smoke=subprocess.run([str(binary),"chat","--oneshot","-q","local native preflight chat"],env=env,cwd=project,timeout=100,capture_output=True)
        start=len(receipts)
        req=urllib.request.Request(f"http://127.0.0.1:{port}/v1/chat/completions",headers={"Authorization":"Bearer "+token,"Content-Type":"application/json"},data=json.dumps({"model":"hermes-agent","messages":[{"role":"user","content":"local native preflight gateway"}]}).encode())
        with urllib.request.urlopen(req,timeout=90) as response:
            data=json.load(response)
        findings={"cli_exit":smoke.returncode,"cli_answer":answer.encode() in smoke.stdout,"api_answer":answer==data["choices"][0]["message"]["content"],"requests":receipts, "api_request_observed":any(x["real_prompt"] for x in receipts[start:])}
        write_result("preflight.json",findings)
        print(json.dumps(findings),flush=True)
        assert findings["cli_exit"]==0 and findings["cli_answer"] and findings["api_answer"] and findings["api_request_observed"]
    finally:
        host.terminate()
        try: host.wait(timeout=15)
        except subprocess.TimeoutExpired: host.kill(); host.wait()
        server.shutdown()
