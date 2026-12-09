import json,sys,urllib.request
from pathlib import Path
qa=Path(__file__).resolve().parent
profile=qa/"profiles"/sys.argv[1]/".hermes"
env=dict(l.split("=",1) for l in (profile/".env").read_text().splitlines() if "=" in l)
request=urllib.request.Request("http://127.0.0.1:"+env["API_SERVER_PORT"]+"/v1/chat/completions",data=json.dumps({"model":"hermes-agent","stream":False,"messages":[{"role":"user","content":sys.argv[2]}]}).encode(),headers={"Authorization":"Bearer "+env["API_SERVER_KEY"],"Content-Type":"application/json"})
try:
    with urllib.request.urlopen(request,timeout=65) as response:
        body=json.load(response)
        print(json.dumps({"status":response.status,"content":body["choices"][0]["message"]["content"]}))
except Exception as e:
    print(type(e).__name__,str(e))
    if hasattr(e,"read"): print(e.read().decode()[:480])
    raise
