"""Offline, native process checks for the Windows diagnostic CLIs and their supplied ACL fixture."""
import hashlib
import importlib.util
import json
import os
import platform
import re
import shutil
import subprocess
import struct
import sys
from pathlib import Path


BASELINE = 'c5f0d3390a6acd2bce9d50ad1b4dc214c9af1050'
PROMPT = 'Speed up a pandas groupby and merge on a 20 GB parquet dataset using the GPU with cuDF'
CUDF = 'accelerated-computing-cudf'
QUIET = 'Write a Python one-liner that reverses a string'


def snapshot(directory):
    return {p.relative_to(directory).as_posix(): hashlib.sha256(p.read_bytes()).digest() if p.is_file() else None
            for p in directory.rglob('*')}


def hermes_prompt(installed, diagnose=False):
    spec = importlib.util.spec_from_file_location('installed_hermes_fixture', installed / '__init__.py',
                                                  submodule_search_locations=[str(installed)])
    package = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = package
    spec.loader.exec_module(package)
    callbacks = {}
    class Context:
        register_hook = staticmethod(callbacks.__setitem__)
    package.register(Context())
    response = callbacks['pre_llm_call'](session_id='diagnostic-proof', turn_id='first', user_message=PROMPT)
    print(json.dumps(response))
    if diagnose and response is None:
        shim = sys.modules[spec.name+'.hermes']
        shipping_child_env = shim.child_env
        base = shipping_child_env(shim._hermes_home())
        print('Installed wrapper child environment names:',sorted(base),'interpreter:',sys.executable,'launch:',shim.LAUNCH, file=sys.stderr)
        probes = {'original':(), 'SystemRoot':('SystemRoot',), 'USERPROFILE':('USERPROFILE',),
                  'both':('SystemRoot','USERPROFILE')}
        for key,names in probes.items():
            chosen=dict(base,**{n:os.environ[n] for n in names if n in os.environ})
            shim.child_env = lambda home, child=chosen: child
            try:
                response = callbacks['pre_llm_call'](session_id='wrapped-'+key, turn_id='t', user_message=PROMPT)
            finally:
                shim.child_env = shipping_child_env
            print('QA-only registered callback +',key,'cuDF',CUDF in (response or {}).get('context',''),file=sys.stderr)
            payload=shim.build_payload('pre_llm_call',dict(session_id='raw-'+key,turn_id='t',user_message=PROMPT),shim._cwd(),None)
            raw = ('import json,sys;sys.path.insert(0,sys.argv[1]);import launch;'
                   'out=launch.run(["launch.py","--host","hermes","--schema","1","prompt"],sys.stdin);'
                   'print(json.dumps(out))')
            child=subprocess.run([sys.executable,'-B','-c',raw,str(shim.LAUNCH.parent)],input=json.dumps(payload),
                                 env=chosen,capture_output=True,text=True,timeout=25)
            print('uncaught launch.run +',key,'exit',child.returncode,'cuDF',CUDF in child.stdout,'stderr',child.stderr[-1150:],file=sys.stderr)


def exercise(subject, root, revision, sids):
    assert os.name == 'nt' and sys.implementation.name == 'cpython' and sys.version_info[:2] == (3, 11)
    baseline = revision == BASELINE
    with open(sys.executable,'rb') as exe:
        exe.seek(0x3c); exe.seek(struct.unpack('<I',exe.read(4))[0]+4)
        machine=struct.unpack('<H',exe.read(2))[0]
    expected_machine = {'X64':0x8664,'ARM64':0xaa64}[os.environ['RUNNER_ARCH'].upper()]
    assert machine == expected_machine, (hex(machine),hex(expected_machine))
    print('Windows:', platform.platform(), 'native CPython:', sys.version, 'PE machine:',hex(machine),'revision:', revision, flush=True)
    plugin = subject / 'plugins/nvidia-skills'
    scripts = plugin / 'scripts'
    parents = {}
    for label in ('safe', 'unsafe'):
        profile = root / (label + '-profile')
        appdata = profile / 'AppData'
        local = appdata / 'Local'
        tmp = local / 'Temp'
        tmp.mkdir(parents=True)
        hermes = local / 'hermes'
        installed = hermes / 'plugins/nvidia-skills'
        shutil.copytree(plugin, installed)
        (hermes / 'config.yaml').write_text('plugins:\n  enabled:\n    - nvidia-skills\n', encoding='utf-8')
        # Every possible data leaf and its immediate parent start absent.
        assert not (hermes / 'plugin-data').exists()
        parents[label] = (profile, appdata, local, tmp, hermes)
    work = root / 'private work with spaces'
    work.mkdir()
    (work / 'keep.txt').write_text('pre-existing test control', encoding='utf-8')
    keys = ('SystemRoot', 'WINDIR', 'COMSPEC', 'PATHEXT', 'PATH', 'PROCESSOR_ARCHITECTURE')
    env = {name: os.environ[name] for name in keys if name in os.environ}
    original = snapshot(root)
    errors = []

    def environment(label):
        profile, _appdata, local, tmp, hermes = parents[label]
        return dict(env, USERPROFILE=str(profile), HOME=str(profile), LOCALAPPDATA=str(local),
                    APPDATA=str(profile / 'AppData/Roaming'), HERMES_HOME=str(hermes),
                    TMPDIR=str(tmp), TEMP=str(tmp), TMP=str(tmp), PYTHONDONTWRITEBYTECODE='1')

    def invoke(command, label, args):
        return subprocess.run([sys.executable, '-B', str(scripts / command), *args], cwd=root, env=environment(label),
                              stdin=subprocess.DEVNULL, capture_output=True, encoding='utf-8', errors='replace', timeout=90)

    def expect(name, condition, detail):
        print(('PASS ' if condition else 'FAIL ') + name + ' | ' + str(detail).replace('\n',' ')[:1450], flush=True)
        if not condition:
            errors.append(name)

    def reports_all(text):
        refused = str(parents['unsafe'][1])
        exact_path = re.search(re.escape(refused) + r'(?=[\s\'"),:;]|$)', text, re.IGNORECASE)
        return bool(exact_path) and all(sid in text for sid in sids)

    for label, explicit in [('safe',False), ('unsafe',False), ('unsafe',True)]:
        options = ['--work-dir', str(work)] if explicit else []
        suffix = f'{label} explicit={explicit}'
        result = invoke('doctor.py', label, ['--json','--host','hermes',*options])
        if baseline and explicit:
            expect('doctor unsupported baseline option', result.returncode==2 and '--work-dir' in result.stderr, result.stderr)
        else:
            try:
                report = json.loads(result.stdout)
                checks = {r['check']: r for r in report['hosts']['hermes']['checks']}
                data, routing = checks['data folder'], checks['routing dry run']
                expect('doctor actual installed Hermes '+suffix, all(checks[k]['status']=='ok' for k in ('installed','enabled','hooks registered')), sorted(checks))
                unsafe = label == 'unsafe'
                state_detail = f"{data['status']} {data['detail']} {data['fix']}"
                if not unsafe or baseline:
                    expect('doctor missing data '+suffix, data['status']=='info', state_detail)
                else:
                    expect('doctor missing data '+suffix, data['status']=='fail' and reports_all(state_detail), state_detail)
                route_detail = f"{routing['status']} {routing['detail']} {routing['fix']}"
                if not unsafe or explicit:
                    expect('doctor dry run '+suffix, routing['status']=='ok' and CUDF in route_detail, route_detail)
                elif baseline:
                    expect('doctor misleading dry run '+suffix, routing['status']=='fail' and not reports_all(route_detail), route_detail)
                else:
                    expect('doctor actionable dry run '+suffix, routing['status']=='fail' and reports_all(route_detail) and '--work-dir' in route_detail, route_detail)
                expect('doctor status '+suffix, result.returncode==(1 if unsafe else 0) and report['healthy']==(not unsafe), result.returncode)
            except (ValueError,KeyError) as error:
                expect('doctor JSON '+suffix, False, (error, result.returncode, result.stdout[-400:], result.stderr[-400:]))
        for args, mode in (([], 'all hosts'), (['--prompt', PROMPT], 'matching prompt')):
            result = invoke('selftest.py', label, [*args,*options])
            output = (result.stdout+'\n'+result.stderr).strip()
            if baseline and explicit:
                ok = result.returncode==2 and 'usage:' in output
            elif label=='unsafe' and not explicit:
                if baseline:
                    ok = ((result.returncode==1 and 'selftest: FAIL (8 failed)' in output) if mode=='all hosts' else
                          (result.returncode==0 and 'No note' in output and CUDF not in output))
                else:
                    ok = result.returncode!=0 and reports_all(output) and '--work-dir' in output and 'No note' not in output
            else:
                ok = result.returncode==0 and CUDF in output
                if mode=='all hosts':
                    ok = ok and 'selftest: PASS (0 failed)' in output and all(re.search(r'^PASS\s+'+host+r'\s+note\b',output,re.M) for host in ('claude-code','codex','cursor','hermes'))
            expect('selftest '+mode+' '+suffix, ok, f'exit={result.returncode} '+output)
        after = snapshot(root)
        expect('no persistent state '+suffix, after == original, sorted(set(after).symmetric_difference(original))[:20])
    quiet = invoke('selftest.py','safe',['--prompt', QUIET])
    expect('genuine unmatched prompt', quiet.returncode==0 and 'No note' in quiet.stdout, quiet.stdout)
    expect('final clean tree', snapshot(root)==original, 'all old files and directories retained')
    if not baseline:
        permanent = subject / '.github/scripts/tests/test_skill_finder_windows_diagnostics.py'
        result = invoke(permanent,'safe',['-v'])
        expect('packaged Windows CLI regressions', result.returncode==0 and 'Ran 3 tests' in result.stderr and 'skipped' not in result.stderr,
               result.stdout+' '+result.stderr)
        expect('packaged tests cleaned their state', snapshot(root)==original, sorted(set(snapshot(root)) ^ set(original)))

    # Only the live callback may intentionally persist state. Re-snapshot afterward to check the subsequent doctor.
    for label in ('safe', 'unsafe'):
        hermes = parents[label][-1]
        data = hermes / 'plugin-data/nvidia-skills'
        result = invoke(Path(__file__).resolve(),label,['--hermes-prompt',str(hermes/'plugins/nvidia-skills'),label])
        if result.stderr: print(result.stderr,flush=True)
        context = json.loads(result.stdout) if result.returncode==0 else None
        if label=='safe':
            suggestions = data/'sessions/diagnostic-proof/suggested.json'
            top_skill = json.loads(suggestions.read_text(encoding='utf-8'))['notes'][0][0] if suggestions.is_file() else None
            expect('real installed Hermes callback on private state', result.returncode==0 and CUDF in (context or {}).get('context','')
                   and top_skill==CUDF, (result.returncode,'persisted first suggestion',top_skill,str(context)[:240],result.stderr))
        else:
            expect('real installed Hermes callback refusing unsafe state', result.returncode==0 and context is None and not data.exists(),
                   (result.returncode,'context',context,'data exists',data.exists(),result.stderr))
        post = snapshot(root)
        check = invoke('doctor.py',label,['--host','hermes','--json'])
        report = json.loads(check.stdout)
        entry = next(r for r in report['hosts']['hermes']['checks'] if r['check']=='data folder')
        expected_status = 'ok' if label=='safe' else 'info' if baseline else 'fail'
        expect('doctor after real Hermes callback '+label, entry['status']==expected_status, entry)
        expect('doctor preserved real hook data '+label, snapshot(root)==post, 'exact files after real callback')
    if errors:
        raise AssertionError(errors)


if __name__ == '__main__':
    if sys.argv[1]=='--hermes-prompt':
        hermes_prompt(Path(sys.argv[2]),sys.argv[3]=='safe')
    else:
        exercise(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], sys.argv[4:])
