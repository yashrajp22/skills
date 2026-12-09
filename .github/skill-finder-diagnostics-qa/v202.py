"""Native Windows released-code control and permanent regressions, with controlled profile ACLs."""
import json
import os
from pathlib import Path
import platform
import subprocess
import sys

BASE = "506c82413bc353c275d04dd4688d7f9ea2c242a4"
PROMPT = "Speed up a pandas groupby and merge on a 20 GB parquet dataset using the GPU with cuDF"


def main(subject, root, revision):
    plugin = subject / "plugins/nvidia-skills"
    selftest = plugin / "scripts/selftest.py"
    version = json.loads((plugin / ".claude-plugin/plugin.json").read_bytes())["version"]
    print("Commit", revision, "manifest", version, "platform", platform.platform(), "Python", sys.version, flush=True)
    assert os.name == "nt"
    private = root / "private-profile"
    private.mkdir()
    if revision == BASE:
        # Exercise the real Python engine with working Python, independently of the broken command lookup.
        for parent in (private, root / "unsafe-profile/AppData"):
            env = {**os.environ, "HOME":str(parent), "USERPROFILE":str(parent), "COMPASS_DATA_DIR":str(parent/"data")}
            p = subprocess.run([sys.executable, "-B", str(selftest), "--prompt", PROMPT], text=True,
                               capture_output=True, env=env, cwd=root, timeout=50)
            print("Released selftest", parent.name, "exit", p.returncode, (p.stdout+p.stderr)[-600:], flush=True)
            assert "accelerated-computing-cudf" not in p.stdout
            run = subprocess.run([sys.executable, "-B", "-c",
                                  "import sys;sys.path.insert(0,sys.argv[1]);import compass._vendor.storage",
                                  str(plugin/"scripts/lib")], cwd=root, env=env, text=True, capture_output=True)
            assert run.returncode != 0 and "fcntl" in run.stderr, run.stderr[-800:]
            print("Published 2.0.1 Windows import failure reproduced:",run.stderr.splitlines()[-1],flush=True)
        return
    tests = subject / ".github/scripts/tests"
    if os.environ.get('SF_PREVIEW') == 'true':
        import shutil
        src=Path(__file__).with_name('preview')
        for name in ('run-hook.cmd','launch.py'):
            shutil.copy2(src/name,plugin/'scripts'/name)
        (plugin/'scripts/run_hook.py').unlink(missing_ok=True)
        shutil.copy2(src/'test_skill_finder_windows_hooks.py',tests/'test_skill_finder_windows_hooks.py')
        import hashlib
        expected=json.loads((src/'hashes.json').read_bytes())
        for name,sha in expected.items():
            assert hashlib.sha256((src/name).read_bytes()).hexdigest()==sha,('checkout-transformed preview',name)
        print('PREVIEW: verified byte-for-byte pending dispatcher and launcher on base pin',flush=True)
        sys.path.insert(0,str(Path(__file__).resolve().parent))
        from shell_matrix import check
        check(subject,root,quick=True)
        return
    result = subprocess.run([sys.executable, "-B", "-m", "unittest", "-v", "test_skill_finder_windows_hooks",
                             "test_skill_finder_windows_diagnostics"], cwd=tests, timeout=300)
    # -I excludes our own fixture path; import the neighboring QA module explicitly.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from state_matrix import check as state
    from shell_matrix import check as shells
    import traceback
    failed=[]
    if result.returncode: failed.append('permanent regressions')
    for label,operation in (('state',state),('shells',shells)):
        try: operation(subject, root)
        except Exception:
            failed.append(label)
            traceback.print_exc()
    if failed:raise AssertionError(failed)


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3])
