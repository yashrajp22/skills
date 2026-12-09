"""Count user-data content operations during a real launch without weakening any access check."""
import json
import os
from pathlib import Path
import runpy
import sys

plugin=Path(sys.argv[1])
host,event=sys.argv[2:]
sys.path.insert(0,str(plugin/'scripts/lib'))
from compass import adapters, windows_fs
data=adapters.get(host).paths().data_path().absolute()
refused=Path(os.environ['SF_UNSAFE_ANCESTOR'])
assert data.is_relative_to(refused), (host,data,refused)
if event=='qa-resolve-directory':
    print(str(data))
    raise SystemExit(0)
seen=[]
def below(path):
    return isinstance(path,(str,bytes,os.PathLike)) and Path(os.fsdecode(path)).absolute().is_relative_to(data)
def audit(name,args):
    if name in ('open','os.listdir','os.scandir','os.remove','os.mkdir','os.rename','os.rmdir','os.chmod','os.truncate') and args and below(args[0]):
        seen.append((name,str(args[0])))
sys.addaudithook(audit)
original=windows_fs._open
def native_open(path,access,share,creation,*,folder,ancestor=False):
    # Directory handle checks deliberately inspect the owning ACL. The contract forbids reading or mutating data contents.
    if not folder and below(path): seen.append(('CreateFileW',str(path)))
    return original(path,access,share,creation,folder=folder,ancestor=ancestor)
windows_fs._open=native_open
script=str(plugin/'scripts/launch.py')
sys.argv=[script,'--host',host,'--schema','1',event]
try:runpy.run_path(script,run_name='__main__')
except SystemExit as e:
    if e.code not in (None,0):raise
print('REFUSED_CONTENT_IO='+str(len(seen)),file=sys.stderr)
if seen:raise RuntimeError(seen)
