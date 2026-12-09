"""A QA-only native hook that records its stdin/launcher conditions without reading credentials."""
import json, os,shutil,sys,time
from pathlib import Path
log=Path(sys.argv[1])
def record(**kw):
    with log.open('a') as out:out.write(json.dumps({'time':time.time(),**kw})+'\n')
record(stage='started',root_present=bool(os.environ.get('PLUGIN_ROOT')),cwd=os.getcwd(),actual_plugin_root=os.environ.get('PLUGIN_ROOT'),
       launcher_exists=os.path.isfile(os.path.join(os.environ.get('PLUGIN_ROOT',''),'scripts','launch.py')),
       py=shutil.which('py.exe'),python=shutil.which('python.exe'),path_entries=len(os.getenv('PATH','').split(';')))
raw=sys.stdin.read()
record(stage='stdin-closed',length=len(raw),valid_json=bool(json.loads(raw).get('hook_event_name')))
print(json.dumps({'hookSpecificOutput':{'hookEventName':'UserPromptSubmit','additionalContext':'NVIDIA Skill Finder: these NVIDIA skills may be relevant. 1. accelerated-computing-cudf: native QA control'}}),flush=True)
record(stage='json-returned')
