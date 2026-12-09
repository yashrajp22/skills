"""Use actual production adapters on guest-provisioned private and inherited ACL profiles."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

PROMPT = 'Speed up a pandas groupby and merge on a 20 GB parquet dataset using the GPU with cuDF'
QUIET = 'Write a haiku about autumn.'
PRIMARY = 'accelerated-computing-cudf'


def inventory(root):
    return {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest() if p.is_file() else None
            for p in root.rglob('*')}


def call(plugin, host, event, payload, env):
    command = ([sys.executable, '-B', str(Path(__file__).with_name('audit_refused.py')),str(plugin),host,event]
               if 'SF_UNSAFE_ANCESTOR' in env else [sys.executable, '-B', str(plugin/'scripts/launch.py'),'--host',host,'--schema','1',event])
    p = subprocess.run(command,
                       env=env, input=json.dumps(payload), text=True, capture_output=True, timeout=30)
    assert p.returncode == 0 and len(p.stdout.splitlines()) == 1, (p.returncode, p.stdout, p.stderr)
    if 'SF_UNSAFE_ANCESTOR' in env: assert 'REFUSED_CONTENT_IO=0' in p.stderr,p.stderr
    return json.loads(p.stdout)


def ranked(text):
    return re.findall(r'^\d+\. ([a-z0-9-]+)(?=:|\s)', text, re.MULTILINE)


def check(subject, root):
    plugin = subject/'plugins/nvidia-skills'
    work = root/'synthetic repo'
    work.mkdir()
    refused = root/'unsafe-profile/AppData'
    # Both the implicit home and explicit override are placed below the effective inherited grant.
    # Count both normal file operations and native state-file handles in the refused subtree.
    for home in (root/'private-profile',refused):
        for sub in ('Roaming','Local','codex','cursor','hermes'):
            (home/sub).mkdir(exist_ok=True)
    controls = []
    for label, home, explicit in [('private',root/'private-profile',False),('default refused',refused,False),('explicit refused',refused,True)]:
        env = {k:v for k,v in os.environ.items() if k.upper() in ('SYSTEMROOT','WINDIR','COMSPEC','PATHEXT','PROCESSOR_ARCHITECTURE','PATH','TMP','TEMP')}
        env.update(HOME=str(home),USERPROFILE=str(home),LOCALAPPDATA=str(home/'Local'),APPDATA=str(home/'Roaming'),
                   CODEX_HOME=str(home/'codex'),CURSOR_CONFIG_DIR=str(home/'cursor'),HERMES_HOME=str(home/'hermes'),
                   CLAUDE_CONFIG_DIR=str(home/'.claude'))
        if label != 'private':
            env['SF_UNSAFE_ANCESTOR'] = str(refused)
        if explicit:
            env['COMPASS_DATA_DIR'] = str(refused/'provided-state')
        if label!='private':
            for host in ('claude-code','codex','cursor','hermes'):
                cmd=[sys.executable,'-B',str(Path(__file__).with_name('audit_refused.py')),str(plugin),host,'qa-resolve-directory']
                directory=Path(subprocess.check_output(cmd,env=env,text=True).strip())
                assert directory.is_relative_to(refused)
                directory.mkdir(parents=True,exist_ok=True)
                (directory/'digest.key').write_bytes(b'synthetic-refused-key-canary')
            clean=inventory(refused)
            for log_setting in ('0','1'):
                for trigger in ('startup','resume','compact'):
                    for host in ('claude-code','codex','cursor','hermes'):
                        payload={'hook_event_name':'SessionStart','source':trigger,'session_id':'refused','cwd':str(work)}
                        output=call(plugin,host,'session_start',payload,{**env,'COMPASS_STAGE_LOG':log_setting})
                        if host=='claude-code' and trigger=='startup':
                            assert output.get('hookSpecificOutput',{}).get('reloadSkills') is True,output
                        assert inventory(refused)==clean,(label,host,trigger,log_setting,'refused digest.key changed')
            print('PASS refused digest.key byte-for-byte and no new entries for 4 hosts, 3 triggers, logging off/on',label,flush=True)
        initial = inventory(refused)
        for host in ('claude-code','codex','hermes'):
            if host == 'hermes':
                payload = {'hook':'pre_llm_call','session_id':'native-'+host,'turn_id':'t','user_message':PROMPT,'cwd':str(work)}
            else:
                payload = {'hook_event_name':'UserPromptSubmit','session_id':'native-'+host,'turn_id':'t','prompt':PROMPT,'cwd':str(work)}
            out = call(plugin,host,'prompt',payload,env)
            text = out.get('context') if host=='hermes' else out.get('hookSpecificOutput',{}).get('additionalContext')
            ids = ranked(text or '')
            assert ids and ids[0] == PRIMARY, (label,host,out)
            controls.append(ids)
            assert ids == controls[0], (label,host,ids,controls)
            print('PASS',label,host,'matching ordered shortlist',ids,flush=True)
            payload['user_message' if host=='hermes' else 'prompt'] = QUIET
            assert call(plugin,host,'prompt',payload,env) == {}, (label,host,'quiet')
        for first,second in (('postToolUse','postToolUseFailure'),('postToolUseFailure','postToolUse')):
            sid='cursor-'+first
            base=dict(conversation_id=sid,generation_id='new-turn',cursor_version='native-fixture',workspace_roots=[str(work)])
            assert call(plugin,'cursor','prompt',dict(base,prompt=PROMPT,hook_event_name='beforeSubmitPrompt'),env) == {}
            tool=dict(base,tool_name='Shell',tool_input={'command':'dir'},tool_use_id='synthetic')
            first_result=call(plugin,'cursor','post_tool',dict(tool,hook_event_name=first),env)
            if label=='private':
                assert ranked(first_result.get('additional_context',''))==controls[0],(first,first_result)
            else:
                assert first_result=={},(label,first,first_result)
            assert call(plugin,'cursor','post_tool',dict(tool,hook_event_name=second),env)=={}, second
            print('PASS Cursor',label,first,'then',second,'first delivery',bool(first_result),'second delivery false',flush=True)
        # All real host settings and session trees below the refused ancestor must stay untouched.
        assert inventory(refused)==initial, (label,'refused tree changed',set(inventory(refused))^set(initial))
    for name in ('hooks','codex-hooks','cursor-hooks'):
        hooks=json.loads((plugin/'hooks'/f'{name}.json').read_bytes())['hooks']
        assert not any(k.lower()=='pretooluse' for k in hooks),(name,list(hooks))
    handler=plugin/'hermes/__init__.py'
    import importlib.util
    sp=importlib.util.spec_from_file_location('fixture_hermes',plugin/'__init__.py',submodule_search_locations=[str(plugin)])
    mod=importlib.util.module_from_spec(sp)
    sys.modules[sp.name]=mod
    sp.loader.exec_module(mod)
    callbacks={}
    class Registrar:
        register_hook=staticmethod(callbacks.__setitem__)
    mod.register(Registrar())
    assert 'pre_tool_call' not in callbacks and 'pre_llm_call' in callbacks,(handler,callbacks)
    assert not list(root.rglob('gpu-probe.json'))
    print('PASS all four host registrations omit pre-tool; no GPU probe file',flush=True)
