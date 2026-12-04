"""Private NTFS containment and stage-log rotation regressions. Run py -3 -B native_state.py <plugin>."""

import argparse
import concurrent.futures
import hashlib
import hmac
import json
import os
import stat
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path


def require(value, message):
    if not value:
        raise AssertionError(message)


def passed(message):
    print("PASS", message, flush=True)


def powershell(expression, **params):
    shell = Path(os.environ["WINDIR"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    env = {**os.environ, **{k: str(v) for k, v in params.items()}}
    result = subprocess.run([str(shell), "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                             "$ErrorActionPreference='Stop'; " + expression],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20)
    require(result.returncode == 0, f"PowerShell fixture setup failed: {result.stderr.decode(errors='replace')[:700]}")


@contextmanager
def junction(link, target):
    powershell("New-Item -ItemType Junction -Path $env:CASE_LINK -Target $env:CASE_TARGET | Out-Null",
               CASE_LINK=link, CASE_TARGET=target)
    tag = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)
    require(link.lstat().st_reparse_tag == tag and os.path.samefile(link, target),
            "fixture must be a directory junction to the exact external directory")
    try:
        yield
    finally:
        if os.path.lexists(link):
            require(link.lstat().st_reparse_tag == tag, "test junction changed type")
            link.rmdir()


@contextmanager
def everyone_grant(path, rights):
    icacls = str(Path(os.environ["WINDIR"]) / "System32/icacls.exe")

    def set_acl(*args):
        done = subprocess.run([icacls, str(path), *args], capture_output=True, timeout=20)
        require(done.returncode == 0, f"icacls fixture failed: {done.stderr.decode(errors='replace')[:600]}")

    set_acl("/grant:r", "*S-1-1-0:" + rights)
    try:
        powershell("$acl=if ([IO.Directory]::Exists($env:ACL_CASE)) { [IO.Directory]::GetAccessControl($env:ACL_CASE) } else { [IO.File]::GetAccessControl($env:ACL_CASE) }; "
                   "$allow=@($acl.GetAccessRules($true,$false,[System.Security.Principal.SecurityIdentifier]) | "
                   "Where-Object { $_.IdentityReference.Value -eq 'S-1-1-0' -and "
                   "$_.AccessControlType -eq [System.Security.AccessControl.AccessControlType]::Allow }); "
                   "if ($allow.Count -lt 1) {throw 'Everyone allow ACE missing'}", ACL_CASE=path)
        yield
    finally:
        set_acl("/remove:g", "*S-1-1-0")


def snapshot(path):
    inventory = {}
    for child in [path, *path.rglob("*")]:
        st = child.lstat()
        require(not st.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT,
                f"unexpected reparse point in external sentinel tree: {child.name}")
        inventory[str(child.relative_to(path))] = (
            st.st_mtime_ns, hashlib.sha256(child.read_bytes()).digest() if child.is_file() else None)
    return inventory


def rejected(operation):
    try:
        operation()
    except OSError:
        return
    raise AssertionError("private storage accepted an unsafe path")


def check_existing_state(tmp, session):
    from compass._vendor.storage import atomic_json

    existing = session.Session("existing", root=tmp / "existing destination")
    require([existing.next_turn(), existing.next_turn()] == [0, 1], "existing state control failed")
    state = existing.state_path
    with everyone_grant(state, "R"):
        original, modified = state.read_bytes(), state.stat().st_mtime_ns
        rejected(existing.next_turn)
        require(state.read_bytes() == original and state.stat().st_mtime_ns == modified,
                "a refused state.json was replaced with default state")
    require(existing.next_turn() == 2, "broad file refusal lost the saved turn counter")
    passed("existing state.json with Everyone Read preserves its bytes, timestamp, and turn count")

    probe = existing.dir / "gpu-probe.json"
    atomic_json(probe, {"fixture": "original"})
    with everyone_grant(probe, "R"):
        original, modified = probe.read_bytes(), probe.stat().st_mtime_ns
        rejected(lambda: atomic_json(probe, {"fixture": "replacement"}))
        require(probe.read_bytes() == original and probe.stat().st_mtime_ns == modified,
                "direct atomic JSON publication overwrote a broad existing GPU record")
    passed("direct GPU-record atomic replacement preserves a previously existing broad-ACL file")

    outside = tmp / "external state file"
    outside.write_bytes(state.read_bytes())
    original, modified = outside.read_bytes(), outside.stat().st_mtime_ns
    state.unlink()
    try:
        state.symlink_to(outside)
    except OSError as error:
        if error.winerror != 1314:  # ERROR_PRIVILEGE_NOT_HELD
            raise
        print("SKIP file symlink destination requires Windows symbolic-link privileges", flush=True)
        return
    try:
        require(state.lstat().st_reparse_tag == stat.IO_REPARSE_TAG_SYMLINK, "missing native file-symlink fixture")
        rejected(existing.next_turn)
        require(state.is_symlink() and os.path.samefile(state, outside),
                "atomic state update replaced an existing reparse destination")
        require(outside.read_bytes() == original and outside.stat().st_mtime_ns == modified,
                "atomic state update changed the external symlink target")
        passed("existing state.json file symlink and external sentinel survived the refused update")
    finally:
        state.unlink(missing_ok=True)


def check_hardlinked_log(tmp, private_dir, stage_log):
    from compass._vendor.storage import atomic_json

    root, target_root = tmp / "hardlink plugin data", tmp / "hardlink external target"
    require(private_dir.ensure_private_dir(root)[0] and private_dir.ensure_private_dir(target_root)[0],
            "private hardlink fixture directories were not created")
    target = target_root / "outside database.json"
    atomic_json(target, {"opaque": "outside sentinel"})
    alias = root / stage_log.LOG_NAME
    os.link(target, alias)
    require(os.path.samefile(alias, target) and target.stat().st_nlink == 2, "ordinary NTFS hardlink not established")
    original, modified = target.read_bytes(), target.stat().st_mtime_ns
    wrote = stage_log.log("session_started", "ok", "hardlink-test", data_dir=root)
    require(not wrote and target.read_bytes() == original and target.stat().st_mtime_ns == modified,
            f"hardlinked log modified a private file outside plugin data (append returned {wrote})")
    passed("a same-volume regular-file hardlink cannot divert log writes into a private external sentinel")


def check_ancestor_rights(tmp, private_dir, session):
    ancestor = tmp / "ancestor permissions"
    existing = ancestor / "private child"
    require(private_dir.ensure_private_dir(ancestor)[0] and private_dir.ensure_private_dir(existing)[0],
            "failed to create private ordinary ancestor/child control")
    new_data = ancestor / "uncreated plugin directory"
    with everyone_grant(ancestor, "(WA)"):
        require(not private_dir.ensure_private_dir(new_data)[0] and not new_data.exists(),
                "created a child below an ancestor allowing Everyone to change its junction attribute")
    passed("effective Everyone WRITE_ATTRIBUTES on an ancestor prevents creation of a new data directory")
    # An INHERIT_ONLY ACE is not effective on the ancestor; existing has its own protected DACL.
    with everyone_grant(ancestor, "(OI)(CI)(IO)(WA)"):
        require(private_dir.ensure_private_dir(existing)[0], "inherit-only grant incorrectly rejected private child")
        require(session.Session("inheritance", root=existing).next_turn() == 0,
                "existing protected child below an inherit-only ACE could not persist a turn")
    passed("an inherit-only ancestor grant allowed an existing protected child to persist state")


def check_containment(tmp, gpu_probe, private_dir, session, stage_log):
    # Give the external destination a valid private DACL. A missing junction check would otherwise
    # be masked by an unrelated refusal of the inherited temp directory permissions.
    outside = tmp / "outside plugin state"
    require(private_dir.ensure_private_dir(outside)[0], "private external fixture control failed")
    for name, value in {
        "state.json": {"schema": 1, "next_turn": 40, "prompt_claims": {"sentinel": 1}},
        "suggested.json": {"schema": 1, "notes": [["outside-only-skill"]]},
        "gpu-probe.json": {"schema": gpu_probe.SCHEMA, "status": "present", "present": True,
                           "gpu": {"name": "outside-only GPU"}, "summary": "external sentinel GPU"},
        "pick.json": {"sentinel": True},
        "picks.jsonl": {"sentinel": True},
    }.items():
        (outside / name).write_text(json.dumps(value) + "\n", encoding="utf-8")
    before = snapshot(outside)
    root = tmp / "trusted plugin data"
    private_dir.ensure_private_path(root, "sessions")
    # Positive control exercises the same store and log on plain directories first.
    require(session.Session("positive", root=root).next_turn() == 0, "normal Session allocation failed")
    require(stage_log.log("session_started", "ok", "positive", data_dir=root),
            "normal opt-in stage record failed")
    with junction(root / "sessions" / "redirect", outside):
        target = session.Session("redirect", root=root)
        rejected(target.next_turn)
        rejected(lambda: target.record_suggested(["inside-skill"]))
        try:
            external_suggestions = target.suggested()
        except OSError:
            external_suggestions = None
        require(not external_suggestions, "session consumed suggestions through a junction")
        require(gpu_probe.read_session("redirect", root=root) is None, "GPU probe consumed an outside file")
        gpu_probe.probe_session("redirect", root=root)
        session.sweep(root, keep="redirect", log_on=False)
        require((root / "sessions" / "redirect").lstat().st_reparse_tag == 0xA0000003,
                "housekeeping unexpectedly removed the junction")
        require(snapshot(outside) == before, "session, GPU probe or sweep changed outside files")
    passed("a real session-directory junction could not expose or overwrite external state, GPU probe, or picks")

    via = root / "intermediate redirect"
    with junction(via, outside):
        nested = via / "uncreated nested folder"
        require(not private_dir.ensure_private_dir(nested)[0], "private folder was created through a junction")
        rejected(lambda: session.Session("escape", root=nested).next_turn())
        require(stage_log.prompt_digest("synthetic prompt", data_dir=nested) is None,
                "digest key escaped the data directory")
        require(not stage_log.log("session_started", "ok", "escaped", data_dir=nested),
                "stage log wrote through a junction ancestor")
        require(snapshot(outside) == before, "a junction ancestor allowed external directory creation or writes")
    passed("junction ancestors refused new nested directories, session state, log and HMAC key")

    broad = tmp / "normally private root"
    require(private_dir.ensure_private_dir(broad)[0], "broad ACL positive control failed")
    with everyone_grant(broad, "(OI)(CI)M"):
        old = snapshot(broad)
        require(not private_dir.ensure_private_dir(broad)[0], "root with Everyone Modify was accepted")
        rejected(lambda: session.Session("untrusted", root=broad).next_turn())
        require(stage_log.prompt_digest("synthetic prompt", data_dir=broad) is None,
                "digest key created in broadly writable root")
        require(not stage_log.log("session_started", "ok", "untrusted", data_dir=broad),
                "stage log wrote to a broadly writable root")
        require(snapshot(broad) == old and snapshot(outside) == before, "unsafe data root was touched")
    require(private_dir.ensure_private_dir(broad)[0], "root did not recover after removal of the broad ACE")
    passed("verified Everyone Modify on data root caused safe refusals without files or directory changes")

    require(stage_log.log("session_started", "ok", "private", data_dir=broad, prompt="synthetic prompt"),
            "private keyed-log positive control failed")
    key, log = broad / stage_log.KEY_NAME, broad / stage_log.LOG_NAME
    require(key.is_file() and log.is_file(), "positive control did not create private key/log")
    with everyone_grant(key, "R"):
        old = snapshot(broad)
        require(stage_log.prompt_digest("synthetic prompt", data_dir=broad) is None, "read a broad-ACL digest key")
        require(snapshot(broad) == old, "broad digest key or sibling was mutated")
    require(stage_log.prompt_digest("synthetic prompt", data_dir=broad) is not None, "private key did not recover")
    with everyone_grant(log, "M"):
        old = snapshot(broad)
        require(not stage_log.log("session_started", "ok", "unsafe-log", data_dir=broad),
                "appended to broad-ACL stage log")
        require(snapshot(broad) == old and snapshot(outside) == before, "broad log or another file was changed")
    passed("verified per-file Everyone Read/Modify rejected the unsafe HMAC key and stage log")
    check_existing_state(tmp, session)
    check_hardlinked_log(tmp, private_dir, stage_log)
    check_ancestor_rights(tmp, private_dir, session)


def fill_valid_log(path, limit):
    lines = path.read_bytes().splitlines()
    require(len(lines) == 1 and isinstance(json.loads(lines[0]), dict), "expected a single valid seed record")
    row = lines[0] + b"\n"
    repeat, padding = divmod(limit, len(row))
    require(repeat > 0, "log size too small")
    with path.open("wb") as stream:
        stream.write(row * (repeat - 1))
        stream.write(row[:-1] + b" " * padding + b"\n")  # trailing whitespace preserves valid JSONL
    require(path.stat().st_size == limit, "log fixture missed production rotation threshold")
    return hashlib.sha256(path.read_bytes()).digest()


def stage_worker(stage_log, data, key):
    print("READY", flush=True)
    require(sys.stdin.buffer.readline() == b"go\n", "missing worker release")
    require(stage_log.log("session_started", "ok", key, data_dir=data, prompt="rotation control"),
            "concurrent stage append failed")


def check_rotation(tmp, plugin, stage_log):
    data = tmp / "native rotation"
    prompt = "rotation control"
    require(stage_log.log("session_started", "ok", "rotation-0", data_dir=data, prompt=prompt),
            "initial production stage record failed")
    log = data / stage_log.LOG_NAME
    expected_hmac = hmac.new((data / stage_log.KEY_NAME).read_bytes(), prompt.encode(), hashlib.sha256).hexdigest()
    limit, keep = stage_log.LOG_MAX_BYTES, stage_log.LOG_KEEP
    require(0 < limit <= 64 * 1024 * 1024 and 1 <= keep <= 6, "unexpected rotation settings")
    generations = []

    def retained():
        names = {p.name for p in data.glob(stage_log.LOG_NAME + ".*")}
        expected = {log.name + "." + str(i) for i in range(1, min(keep, len(generations)) + 1)}
        require(names == expected, f"wrong retained stage log files: {names}")
        for i, digest in enumerate(generations[-keep:][::-1], 1):
            require(hashlib.sha256((data / (log.name + "." + str(i))).read_bytes()).digest() == digest,
                    f"stage log generation {i} lost or corrupted")

    for n in range(1, keep + 2):
        generations.append(fill_valid_log(log, limit))
        require(stage_log.log("session_started", "ok", f"rotation-{n}", data_dir=data, prompt=prompt),
                "production log rotation failed")
        records = [json.loads(line) for line in log.read_bytes().splitlines()]
        require(len(records) == 1 and records[0]["session_id"] == f"rotation-{n}"
                and records[0].get("prompt_digest") == expected_hmac, "rotated record/key mismatch")
        retained()
    passed(f"opt-in logging rotated at the {limit}-byte production boundary, preserving {keep} exact generations")

    # Start every process at the same full live log. Only the lock owner may rotate it.
    generations.append(fill_valid_log(log, limit))
    if os.name == "nt":
        def archives():
            return {item.name: hashlib.sha256(item.read_bytes()).digest()
                    for item in data.glob(stage_log.LOG_NAME + "*") if item.is_file()}

        original = archives()
        # A normal Windows CRT reader shares reads/writes and withholds FILE_SHARE_DELETE.
        with log.open("rb") as reader:
            require(reader.seek(0, os.SEEK_END) == limit, "normal reader did not hold the full live log")
            require(not stage_log.log("session_started", "ok", "busy-live-log", data_dir=data, prompt=prompt),
                    "stage writer unexpectedly rotated a file held without delete sharing")
            require(archives() == original, "failed live-log rename altered previously retained backup generations")
        passed("ordinary reader withholding delete sharing preserved the full live log and every older generation")
    barrier = threading.Barrier(6, timeout=25)

    def append(n):
        argv = [sys.executable, "-B", str(Path(__file__).resolve()), str(plugin), "--append-worker",
                str(data), "parallel-" + str(n)]
        with subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                require(proc.stdout.readline().strip() == b"READY", "native log worker failed during startup")
                barrier.wait()
                stdout, stderr = proc.communicate(b"go\n", timeout=30)
                require(proc.returncode == 0 and not stdout and not stderr,
                        f"concurrent append exit={proc.returncode} stderr={stderr[:500]!r}")
            finally:
                if proc.poll() is None:
                    proc.kill()

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        list(pool.map(append, range(6)))
    records = [json.loads(line) for line in log.read_bytes().splitlines()]
    require(len(records) == 6 and {r["session_id"] for r in records} == {"parallel-" + str(n) for n in range(6)},
            "lost or duplicated records while rotating the full log concurrently")
    require(all(r.get("prompt_digest") == expected_hmac for r in records), "concurrent HMAC key changed")
    retained()
    passed("6 native processes crossed the size limit together; one rotation preserved every record and HMAC")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plugin", type=Path)
    parser.add_argument("--case", choices=("all", "containment", "rotation"), default="all")
    parser.add_argument("--append-worker", nargs=2, help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.case != "rotation" and not args.append_worker:
        require(os.name == "nt", "native Windows with NTFS is required for containment")
    plugin = args.plugin.resolve()
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(plugin / "scripts/lib"))
    # Explicit data_dir arguments select distinct disposable roots in every scenario.
    for key in ("COMPASS_DATA_DIR", "CLAUDE_PLUGIN_DATA", "PLUGIN_DATA", "CURSOR_PLUGIN_DATA"):
        os.environ.pop(key, None)
    os.environ["COMPASS_STAGE_LOG"] = "1"
    from compass import gpu_probe, private_dir, session, stage_log

    if args.append_worker:
        stage_worker(stage_log, Path(args.append_worker[0]), args.append_worker[1])
        return
    with tempfile.TemporaryDirectory(prefix="NVIDIA private state ") as name:
        tmp = Path(name)
        if args.case in ("all", "containment"):
            check_containment(tmp, gpu_probe, private_dir, session, stage_log)
        if args.case in ("all", "rotation"):
            check_rotation(tmp, plugin, stage_log)
    passed(f"{sys.platform} private-state regressions completed")


if __name__ == "__main__":
    main()
