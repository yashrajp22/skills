"""Private Windows exercise for the commands shipped in NVIDIA's Claude hook manifest."""

import argparse
import base64
import concurrent.futures
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path


EVENTS = ("SessionStart", "UserPromptSubmit", "PreToolUse")
CUDF = "accelerated-computing-cudf"
MATCH = "Speed up my pandas groupby and merge on a 20 GB parquet dataset using the GPU with cuDF"
UNRELATED = "Write a Python one-liner that reverses a string"
START_OUTPUT = {"hookSpecificOutput": {"hookEventName": "SessionStart", "reloadSkills": True}}
BLOCKED = ("bash", "sh", "git", "python", "python3")
PLACEHOLDERS = re.compile(r"\$\{(CLAUDE_(?:PLUGIN_ROOT|PLUGIN_DATA|PROJECT_DIR))\}")


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def passed(message):
    print("PASS", message, flush=True)


def ps_argv(shell, expression):
    encoded = base64.b64encode(expression.encode("utf-16-le")).decode("ascii")
    return [str(shell), "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]


def output(data):
    return data.decode("utf-8", errors="replace").strip()


def run(argv, env, project, data=None, timeout=30):
    return subprocess.run(argv, input=data, env=env, cwd=project, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, timeout=timeout)


def find_launcher():
    probes = [shutil.which("py.exe"), Path(os.environ["WINDIR"]) / "py.exe",
              Path(os.environ["LOCALAPPDATA"]) / "Programs/Python/Launcher/py.exe"]
    return next((Path(p).resolve() for p in probes if p and Path(p).is_file()), None)


def hook_for(manifest, event, payload):
    match_value = payload.get("tool_name", payload.get("source", ""))
    matched = [h for group in manifest["hooks"][event]
               if not group.get("matcher") or re.fullmatch(group["matcher"], match_value)
               for h in group["hooks"]]
    check(len(matched) == 1 and matched[0].get("type") == "command",
          f"{event} expected one matching command handler, matched {len(matched)}")
    return matched[0]


def hook_args(hook, shell, env):
    if "args" in hook:
        expand = lambda text: PLACEHOLDERS.sub(lambda match: env[match.group(1)], text)
        executable = expand(hook["command"])
        found = shutil.which(executable, path=env["PATH"])
        check(found and Path(found).suffix.lower() == ".exe",
              f"exec form requires a real Windows executable, found {found!r} for {executable!r}")
        return [found, *(expand(arg) for arg in hook["args"])]
    check(hook.get("shell", "powershell") == "powershell",
          f"manifest selects a shell unavailable without Git Bash: {hook.get('shell')}")
    # Claude rewrites precisely these placeholders before handing the whole command to PowerShell.
    expression = PLACEHOLDERS.sub(lambda m: "${env:" + m.group(1) + "}", hook["command"])
    return ps_argv(shell, expression)


def invoke(manifest, event, env, shell, payload, timeout=None, expect_missing_python3=False):
    hook = hook_for(manifest, event, payload)
    argv = hook_args(hook, shell, env)
    started = time.monotonic()
    proc = run(argv, env, env["CLAUDE_PROJECT_DIR"], json.dumps(payload).encode("utf-8"),
               timeout=timeout or hook["timeout"])
    elapsed = time.monotonic() - started
    stdout, stderr = output(proc.stdout), output(proc.stderr)
    if expect_missing_python3:
        check(proc.returncode != 0 and "python3" in stderr.lower() and not stdout,
              f"{event} did not reproduce the specific missing-python3 error: "
              f"exit={proc.returncode} stdout={stdout[:250]} stderr={stderr[:350]}")
        return None, elapsed
    check(proc.returncode == 0 and not stderr and len(stdout.splitlines()) == 1,
          f"{event} exit={proc.returncode} stdout={stdout[:450]!r} stderr={stderr[:650]!r}")
    parsed = json.loads(stdout)
    check(isinstance(parsed, dict), f"{event} returned {parsed!r}")
    return parsed, elapsed


def assert_command_visibility(shell, env, positive):
    names = ",".join("'" + name + "'" for name in (*BLOCKED, "py", "node", "pwsh", "whoami", "icacls"))
    expr = ("$ProgressPreference='SilentlyContinue'; $found=@{}; foreach ($name in @(" + names + ")) {"
            "$app = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue | "
            "Select-Object -First 1; if ($app) {$found[$name]=$app.Source}}; "
            "$found['version']=$PSVersionTable.PSVersion.ToString(); "
            "$found | ConvertTo-Json -Compress")
    proc = run(ps_argv(shell, expr), env, env["CLAUDE_PROJECT_DIR"])
    check(proc.returncode == 0 and not output(proc.stderr), f"PATH audit failed: {output(proc.stderr)[:450]}")
    found = json.loads(output(proc.stdout))
    check(not set(BLOCKED).intersection(found), f"forbidden commands visible: {found}")
    check(("py" in found) == positive, f"unexpected py launcher visibility: {found}")
    check(("pwsh" in found) == (shell.stem.lower() == "pwsh"),
          f"PowerShell 5.1 needs to run without access to PowerShell 7: {found}")
    check("whoami" in found and "icacls" in found, f"system utilities must remain usable: {found}")
    print("  " + shell.name + " " + json.dumps(found, sort_keys=True), flush=True)


def prepare_path(tmp, launcher, shell5, needs_node):
    bin_dir, py_dir = tmp / "system tools", tmp / "PSF launcher only"
    bin_dir.mkdir()
    py_dir.mkdir()
    check(launcher.read_bytes()[:2] == b"MZ", f"py must be a native executable: {launcher}")
    shutil.copy2(launcher, py_dir / "py.exe")
    check(hashlib.sha256(launcher.read_bytes()).digest() == hashlib.sha256((py_dir / "py.exe").read_bytes()).digest(),
          "real Python launcher binary changed when copied")
    system32 = Path(os.environ["WINDIR"]) / "System32"
    extras = []
    if not any((system32 / (name + ".exe")).exists() for name in (*BLOCKED, "py")):
        extras.append(system32)
    else:
        # Some Windows images put a WSL bash.exe in System32. Expose only the native utilities there.
        for name in ("cmd.exe", "where.exe", "whoami.exe", "icacls.exe"):
            shutil.copy2(system32 / name, bin_dir / name)
            for resource in system32.glob("??-??/" + name + ".mui"):
                language = bin_dir / resource.parent.name
                language.mkdir(exist_ok=True)
                shutil.copy2(resource, language / resource.name)
    if needs_node:
        node = shutil.which("node.exe")
        check(node, "the shipped command calls node but no real node.exe was found")
        shutil.copy2(node, bin_dir / "node.exe")
    base_path = os.pathsep.join(map(str, [bin_dir, shell5.parent, *extras]))
    return base_path, str(py_dir) + os.pathsep + base_path


def make_env(tmp, root, label, path):
    project = tmp / "user project with spaces"
    project.mkdir(exist_ok=True)
    # Keep the native OS/launcher configuration and omit CI secrets and host-specific options.
    keys = ("SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP", "USERPROFILE", "APPDATA",
            "LOCALAPPDATA", "PROGRAMDATA", "ProgramFiles", "ProgramFiles(x86)", "ProgramW6432",
            "PROCESSOR_ARCHITECTURE", "NUMBER_OF_PROCESSORS", "SYSTEMDRIVE", "HOMEDRIVE", "HOMEPATH",
            "PSModulePath", "USERNAME", "USERDOMAIN")
    env = {key: os.environ[key] for key in keys if key in os.environ}
    env.update(PATH=path, CLAUDE_PLUGIN_ROOT=str(root), CLAUDE_PROJECT_DIR=str(project),
               CLAUDE_PLUGIN_DATA=str(tmp / ("plugin data " + label)), PYTHONDONTWRITEBYTECODE="1",
               PYTHONUTF8="1", PYTHON_MANAGER_AUTOMATIC_INSTALL="false")
    return env


def event_payload(env, event, session, **extra):
    return {"hook_event_name": event, "session_id": session, "cwd": env["CLAUDE_PROJECT_DIR"],
            "permission_mode": "default", **extra}


def cases(env, session):
    return (event_payload(env, EVENTS[0], session, source="startup"),
            event_payload(env, EVENTS[1], session, prompt=MATCH),
            event_payload(env, EVENTS[2], session, tool_name="Write", tool_input={
                "file_path": str(Path(env["CLAUDE_PROJECT_DIR"]) / "example.py"),
                "content": "import pandas as pd\nprint(pd.__version__)\n"}))


def concurrent_guards(call, permits):
    start = threading.Barrier(permits)

    def one(n):
        start.wait(timeout=15)
        return call(n)

    with concurrent.futures.ThreadPoolExecutor(max_workers=permits) as executor:
        return list(executor.map(one, range(permits)))


def concurrent_turns(env, root, shell):
    launcher = shutil.which("py.exe", path=env["PATH"])
    # The subprocesses announce readiness after importing the real Session class. Their first writes overlap.
    worker = ("import json,sys; sys.path.insert(0,sys.argv[1]); from compass.session import Session; "
              "s=Session('storage-lock-race'); print('ready',flush=True); input(); "
              "print(json.dumps([s.next_turn() for _ in range(10)]))")
    barrier = threading.Barrier(6, timeout=20)

    def write_turns(_):
        argv = [launcher, "-3", "-B", "-c", worker, str(root / "scripts/lib")]
        with subprocess.Popen(argv, cwd=env["CLAUDE_PROJECT_DIR"], env=env, stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                check(proc.stdout.readline().strip() == b"ready", "storage worker could not import Session")
                barrier.wait()
                stdout, stderr = proc.communicate(b"\n", timeout=25)
                check(proc.returncode == 0 and not output(stderr),
                      f"storage worker exit={proc.returncode} stderr={output(stderr)[:600]}")
                return json.loads(output(stdout))
            finally:
                if proc.poll() is None:
                    proc.kill()

    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        groups = list(pool.map(write_turns, range(6)))
    turns = sorted(n for group in groups for n in group)
    state = read_json(Path(env["CLAUDE_PLUGIN_DATA"]) / "sessions/storage-lock-race/state.json")
    check(turns == list(range(60)) and state.get("next_turn") == 60,
          f"concurrent storage updates were lost/duplicated: {turns!r}, state: {state!r}")
    passed(f"{shell.name} 6 native Python processes allocated all 60 distinct turns and persisted the final count")


def exercise(shell, env, missing_path, root, baseline=False, stage_log=False):
    manifest = read_json(root / "hooks/hooks.json")
    session = "native-windows-hooks"
    inputs = cases(env, session)
    assert_command_visibility(shell, env, positive=True)
    py_path = shutil.which("py.exe", path=env["PATH"])
    python = run([py_path, "-3", "-c", "import json,sys; print(json.dumps([sys.version_info[:2],sys.executable]))"],
                 env, env["CLAUDE_PROJECT_DIR"])
    check(python.returncode == 0, f"real py.exe -3 cannot start a registered interpreter: {output(python.stderr)}")
    runtime, exe = json.loads(output(python.stdout))
    check(runtime[0] == 3 and Path(exe).is_file(), f"Python 3 launcher output unexpected: {runtime}, {exe}")
    passed(f"{shell.name} py.exe -3 selected Python {runtime[0]}.{runtime[1]} at {exe}")
    if baseline:
        for event, payload in zip(EVENTS, inputs):
            invoke(manifest, event, env, shell, payload, expect_missing_python3=True)
            passed(f"{shell.name} baseline {event} reproduced missing python3")
        return
    if stage_log:
        env["COMPASS_STAGE_LOG"] = "1"

    def fire(event, payload, selected_env=None, timeout=None):
        result, elapsed = invoke(manifest, event, selected_env or env, shell, payload, timeout=timeout)
        print(f"  {shell.name} {event} {elapsed:.3f}s {'nonempty' if result else '{}'}", flush=True)
        return result

    data = Path(env["CLAUDE_PLUGIN_DATA"])
    store = data / "sessions" / session
    check(fire(EVENTS[0], inputs[0]) == START_OUTPUT, "startup did not request skill reload")
    probe = read_json(store / "gpu-probe.json")
    check(probe.get("status") in ("absent", "present", "unknown") and isinstance(probe.get("present"), bool),
          f"startup did not persist a genuine probe result: {probe}")
    passed(f"{shell.name} SessionStart reloadSkills=true, GPU probe persisted ({probe['status']})")

    note = fire(EVENTS[1], inputs[1])
    fields = note.get("hookSpecificOutput", {})
    text = fields.get("additionalContext", "")
    pin = read_json(root / "scripts/data/catalog.pin.json")
    install_tail = (f"npx skills@{pin['skills_cli_version']} add NVIDIA/skills@{pin['commit']} "
                    "--skill <name> -a claude-code -y")
    check(set(note) == {"hookSpecificOutput"} and fields.get("hookEventName") == EVENTS[1]
          and re.search(r"^1\. " + CUDF + ":", text, flags=re.MULTILINE)
          and f"To install: {install_tail}" in text, f"invalid matching-prompt response: {note!r}")
    check(read_json(store / "suggested.json")["notes"][0][0] == CUDF, "top cuDF skill was not persisted")
    passed(f"{shell.name} UserPromptSubmit ranked cuDF first, produced the pinned install hint and persisted cuDF")
    check(fire(EVENTS[1], dict(inputs[1], prompt=UNRELATED)) == {}, "unrelated prompt should abstain")
    check(fire(EVENTS[2], inputs[2]) == {}, "guard defaults to off")
    passed(f"{shell.name} unrelated prompt and default-off guard emitted empty JSON")

    advice_env = dict(env, CLAUDE_PLUGIN_OPTION_GPU_GUARD_MODE="advise")
    # Start the same real guard in six independent processes at once. The disk lock admits one advice.
    def advise(n):
        return fire(EVENTS[2], dict(inputs[2], tool_use_id=f"write-advice-{n}"), advice_env, timeout=45)

    outputs = concurrent_guards(advise, 6)
    nonempty = [o for o in outputs if o]
    check(len(nonempty) == 1, f"concurrent guard advice count was {len(nonempty)}, expected one: {outputs!r}")
    fields = nonempty[0].get("hookSpecificOutput", {})
    check(set(nonempty[0]) == {"hookSpecificOutput"} and set(fields) == {"hookEventName", "additionalContext"}
          and fields["hookEventName"] == EVENTS[2] and "cudf.pandas" in fields["additionalContext"]
          and CUDF in fields["additionalContext"], f"wrong guard advice: {nonempty!r}")
    check(read_json(store / "state.json")["advised"].count("pandas") == 1, "guard advice not persisted once")
    passed(f"{shell.name} 6 concurrent matching Write hooks produced 1 cuDF guard advice, 5 empty responses")
    concurrent_turns(env, root, shell)

    # Hosted runners have no real GPU. Set only the GPU record (after checking the real probe) to reach denial.
    probe.update(status="present", present=True, gpu={"name": "fixture CUDA GPU"},
                 gpu_count=1, summary="local GPU: fixture CUDA GPU", error=None)
    (store / "gpu-probe.json").write_text(json.dumps(probe), encoding="utf-8")
    refused_env = dict(env, CLAUDE_PLUGIN_OPTION_GPU_GUARD_MODE="refuse")
    for n in range(2):
        guard = fire(EVENTS[2], dict(inputs[2], tool_use_id=f"write-deny-{n}"), refused_env)
        fields = guard.get("hookSpecificOutput", {})
        reason = fields.get("permissionDecisionReason", "")
        check(fields.get("hookEventName") == EVENTS[2] and fields.get("permissionDecision") == "deny"
              and CUDF in reason and "cudf.pandas" in reason, f"wrong guard denial: {guard!r}")
    state = read_json(store / "state.json")
    check(state.get("refusals", {}).get("pandas") == 2, f"denial count lost: {state!r}")
    cap = fire(EVENTS[2], inputs[2], refused_env).get("hookSpecificOutput", {})
    check(cap.get("hookEventName") == EVENTS[2] and "will not refuse it again" in cap.get("additionalContext", ""),
          f"missing refusal cap notice: {cap}")
    check(fire(EVENTS[2], inputs[2], refused_env) == {}, "refusal cap did not return to normal")
    passed(f"{shell.name} simulated positive GPU evidence yielded 2 denials, 1 cap notice and an empty response")

    if stage_log:
        rows = [json.loads(line) for line in (data / "stage-log.jsonl").read_text(encoding="utf-8").splitlines()]
        stages = {row["stage"] for row in rows}
        check({"session_started", "selected", "abstained", "guard_advised", "guard_refused"} <= stages,
              f"stage records incomplete: {stages}")
        check(all(r.get("agent") == "claude-code" for r in rows), "stage records named an unexpected host")
        passed(f"{shell.name} opt-in stage logging persisted {len(rows)} valid Claude records")

    missing = dict(env, PATH=missing_path, CLAUDE_PLUGIN_DATA=str(data) + " no interpreter")
    assert_command_visibility(shell, missing, positive=False)
    for event, payload in zip(EVENTS, inputs):
        check(fire(event, payload, missing) == {}, f"missing interpreter returned nonempty {event} result")
    check(not Path(missing["CLAUDE_PLUGIN_DATA"]).exists(), "missing Python unexpectedly wrote plugin state")
    passed(f"{shell.name} all three hooks emitted exactly empty JSON with exit 0 and clean stderr without Python")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plugin", type=Path, help="source plugin directory (contains hooks/hooks.json)")
    parser.add_argument("--py", type=Path, help="installed PSF py.exe if absent from the original PATH")
    parser.add_argument("--shell", choices=("both", "powershell", "pwsh"), default="both")
    parser.add_argument("--baseline", action="store_true", help="assert main's exact missing-python3 failures")
    parser.add_argument("--stage-log", action="store_true", help="also require working opt-in stage logging")
    args = parser.parse_args()
    check(os.name == "nt", "run on native Windows")
    launcher = args.py or find_launcher()
    check(launcher and launcher.is_file(), "PSF py.exe is required; supply --py or install Python Launcher")
    shell5 = Path(os.environ["WINDIR"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    check(shell5.is_file(), "inbox Windows PowerShell is required")
    found7 = shutil.which("pwsh.exe")
    shell7 = Path(found7) if found7 else None
    check(args.shell == "powershell" or shell7, "PowerShell 7 missing; install or select --shell powershell")
    requested = {"both": (shell5, shell7), "powershell": (shell5,), "pwsh": (shell7,)}[args.shell]
    print("PSF launcher source:", launcher, flush=True)
    with tempfile.TemporaryDirectory(prefix="NVIDIA hook verification ") as tmp_name:
        tmp = Path(tmp_name)
        root = tmp / "plugin with spaces"
        shutil.copytree(args.plugin, root)
        hooks = read_json(root / "hooks/hooks.json")["hooks"]
        needs_node = any(re.search(r"\bnode(?:\.exe)?\b", h["command"], re.I)
                         for event in EVENTS for group in hooks[event] for h in group["hooks"])
        missing_path, usable_path = prepare_path(tmp, launcher, shell5, needs_node)
        for shell in requested:
            extra_path = (os.pathsep + str(shell7.parent)) if shell == shell7 else ""
            env = make_env(tmp, root, shell.stem, usable_path + extra_path)
            exercise(shell, env, missing_path + extra_path, root, args.baseline, args.stage_log)
    passed("all native Windows checks completed")


if __name__ == "__main__":
    main()
