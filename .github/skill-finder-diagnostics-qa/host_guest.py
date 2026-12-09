"""Test public pinned native Claude binaries in isolated Windows runner processes."""
import base64
from contextlib import contextmanager, nullcontext
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request

from installed_claude import check
from shell_matrix import group_policy, ps, POLICY_QUERY


def binary(root, arch, version):
    name='claude-code-win32-'+arch
    expected=json.loads(Path(__file__).with_name('claude-integrity.json').read_bytes())[arch][version]
    url='https://registry.npmjs.org/@anthropic-ai/'+name+'/-/'+name+'-'+version+'.tgz'
    archive=root/'official.tgz'
    with urllib.request.urlopen(url,timeout=150) as body,archive.open('wb') as f: shutil.copyfileobj(body,f)
    with archive.open('rb') as f: actual='sha512-'+base64.b64encode(hashlib.file_digest(f,'sha512').digest()).decode()
    if actual!=expected: raise ValueError('npm distribution hash mismatch')
    with tarfile.open(archive) as tar:
        member=next(m for m in tar.getmembers() if m.isfile() and Path(m.name).name.lower()=='claude.exe')
        with tar.extractfile(member) as f,(root/'claude.exe').open('wb') as out: shutil.copyfileobj(f,out)
    return root/'claude.exe'


@contextmanager
def stock(no_ps7):
    assert os.environ['RUNNER_ENVIRONMENT']=='github-hosted' and os.environ['GITHUB_ACTIONS']=='true'
    git=Path(shutil.which('git.exe')).parent.parent
    candidates=[]
    for root in [git,Path(os.environ['ProgramFiles'])/'Git',Path(r'C:\msys64'),Path(r'C:\cygwin64')]:
        for rel in ('bin/bash.exe','bin/sh.exe','usr/bin/bash.exe','usr/bin/sh.exe','git-bash.exe'):
            candidates.append(root/rel)
    if no_ps7:
        p=shutil.which('pwsh.exe')
        if p:candidates.append(Path(p))
    moved=[]
    try:
        for p in dict.fromkeys(candidates):
            if p.is_file():
                dest=p.with_name(p.name+'.skill-finder-release-disabled')
                p.rename(dest);moved.append((p,dest))
        print('Native Windows no-Git-Bash control; masked disposable runner binaries', [p.name for p,d in moved],flush=True)
        yield
    finally:
        for p,d in reversed(moved): d.rename(p)


@contextmanager
def disposable_host_root():
    root=Path(tempfile.mkdtemp(prefix='SF-native-host-',dir=os.environ['RUNNER_TEMP']))
    try:
        yield root
    finally:
        # A background child of this native distribution can briefly keep its executable mapped.
        for attempt in range(31):
            try:
                shutil.rmtree(root)
                print('Native host disposable files removed',flush=True)
                break
            except PermissionError as exc:
                if exc.winerror not in (5,32) or attempt==30:raise
                if attempt==2:
                    shell=Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
                    script="Get-CimInstance Win32_Process -Filter \"Name = 'claude.exe'\" | Where-Object { $_.ExecutablePath -eq $env:SF_RELEASE_OWNED_EXE } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
                    subprocess.run([str(shell),'-NoLogo','-NoProfile','-NonInteractive','-Command',script],
                                   env=dict(os.environ,SF_RELEASE_OWNED_EXE=str(root/'claude.exe')),
                                   capture_output=True,timeout=20)
                time.sleep(.5)


def root_and_version():
    subject=Path(os.environ['GITHUB_WORKSPACE'])/'subject'
    revision=subprocess.check_output(['git','-C',str(subject),'rev-parse','HEAD'],text=True).strip()
    expected=(Path(__file__).with_name('subject.sha')).read_text().strip()
    assert expected==revision
    return subject,revision


if __name__=='__main__':
    subject,revision=root_and_version()
    version,mode=sys.argv[1:3];arch=os.environ['RUNNER_ARCH'].lower()
    with disposable_host_root() as d:
        root=Path(d).resolve();cli=binary(root,arch,version)
        shell=Path(os.environ['SystemRoot'])/'System32/WindowsPowerShell/v1.0/powershell.exe'
        paths=[shell.parent,shell.parent.parent.parent,Path(sys.executable).parent]
        # Native cmd/where and stock shell, deliberately exclude all Git Bash and PS7 PATH entries.
        sys32=Path(os.environ['SystemRoot'])/'System32'
        paths=[shell.parent,sys32]
        py=os.environ.get('SF_REAL_LAUNCHER')
        if mode!='no-runtime':
            if not py or not Path(py).is_file():raise RuntimeError('Missing signed PSF py.exe')
            only=root/'launcher only';only.mkdir();shutil.copy2(py,only/'py.exe');paths.insert(0,only)
        forced=os.pathsep.join(map(str,paths)) if mode!='git-bash' else None
        policy=mode if mode in ('AllSigned','Restricted') else None
        with (stock(no_ps7=True) if mode!='git-bash' else nullcontext()), (group_policy(policy) if policy else nullcontext()):
            actual=subprocess.check_output(ps(shell,POLICY_QUERY),text=True).strip()
            if policy: assert actual==policy+'|'+policy,(policy,actual)
            print('Pinned plugin',revision,'Claude',version,'effective MachinePolicy|policy',actual,'scenario',mode,flush=True)
            check(subject,root/'case',cli,mode,old=version in ('2.1.295','2.1.309'),require_shell=(mode=='git-bash' or version in ('2.1.310','2.1.337')),
                  forced_path=forced,policy=actual)
