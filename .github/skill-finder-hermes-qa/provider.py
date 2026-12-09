"""Disposable loopback OpenAI-compatible test model. Never calls a provider."""
import json,os,time,sys
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from pathlib import Path
base=Path(__file__).resolve().parent
marker="Hermes release fixture completed."
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args): pass
    def raw(self,data,mime,status=200):
        self.send_response(status)
        self.send_header("Content-Type",mime)
        self.send_header("Content-Length",str(len(data)))
        self.end_headers()
        self.wfile.write(data)
    def json(self,data):self.raw(json.dumps(data).encode(),"application/json")
    def do_GET(self):
        self.json({"object":"list","data":[{"id":"finder-qa","object":"model","owned_by":"fixture","created":1}]})
    def do_POST(self):
        try:
            body=json.loads(self.rfile.read(int(self.headers.get("Content-Length",0))) or "{}")
            messages=body.get("messages",[])
            with (base/"fixture-requests.jsonl").open("a") as f:
                f.write(json.dumps({"path":self.path,"messages":messages,"tools":[t.get("function",{}).get("name") for t in body.get("tools",[])]})+"\n")
            stamp=int(time.time()); common={"id":"chatcmpl-local","created":stamp,"model":"finder-qa"}
            tool=None
            if body.get("tools") and messages and not any(m.get("role")=="tool" for m in messages):
                users=[str(m.get("content","")) for m in messages if m.get("role")=="user"]
                target=base/"profiles"/"release"/"scratch"/"fixture-edit.txt"
                if any("FIXTURE_WRITE_TEST" in message for message in users):
                    target.parent.mkdir(exist_ok=True)
                    tool=("write_file",{"path":str(target),"content":"hermes-native-tool-ok"})
                elif any("FIXTURE_SHELL_TEST" in message for message in users):
                    tool=("terminal",{"command":"cmd.exe /d /c echo hermes-native-shell-ok" if os.name=="nt" else "printf hermes-native-shell-ok"})
            finish="tool_calls" if tool else "stop"
            msg={"role":"assistant","content":None if tool else marker}
            if tool:
                msg["tool_calls"]=[{"id":"call-fixture","type":"function","function":{"name":tool[0],"arguments":json.dumps(tool[1])}}]
            if body.get("stream"):
                delta=dict(msg)
                if tool: delta["tool_calls"]=[dict(msg["tool_calls"][0],index=0)]
                parts=[]
                for fragment,reason in ((delta,None),({},finish)):
                    packet={**common,"object":"chat.completion.chunk","choices":[{"index":0,"delta":fragment,"finish_reason":reason}]}
                    parts.append("data: "+json.dumps(packet)+"\n\n")
                self.raw(("".join(parts)+"data: [DONE]\n\n").encode(),"text/event-stream")
            else:
                self.json({**common,"object":"chat.completion","choices":[{"index":0,"message":msg,"finish_reason":finish}],"usage":{"prompt_tokens":8,"completion_tokens":4,"total_tokens":12}})
        except (BrokenPipeError,ConnectionResetError):
            pass
server=ThreadingHTTPServer(("127.0.0.1",int(sys.argv[1]) if len(sys.argv)>1 else 0),Handler)
(base/"fixture-port").write_text(str(server.server_port))
server.serve_forever()
