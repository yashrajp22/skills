"""Private launcher edge cases. Run beside native_hooks.py on Windows with py -3 -B."""

import argparse
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import native_hooks as h


DECOY = """
using System;
using System.IO;
public class Decoy {
    public static int Main() {
        File.AppendAllText(Environment.GetEnvironmentVariable("HOOK_DECOY_MARKER"),
                            AppDomain.CurrentDomain.FriendlyName + Environment.NewLine);
        Console.WriteLine("{}");
        return 0;
    }
}
"""


def make_decoys(tmp, project):
    framework = Path(os.environ["WINDIR"]) / "Microsoft.NET"
    compiler = next((p for p in (framework / "Framework64/v4.0.30319/csc.exe",
                                 framework / "Framework/v4.0.30319/csc.exe") if p.is_file()), None)
    h.check(compiler, "inbox Windows .NET Framework compiler is required for executable marker control")
    source = tmp / "decoy.cs"
    source.write_text(DECOY, encoding="ascii")
    binary = project / "py.exe"
    built = subprocess.run([str(compiler), "/nologo", "/target:exe", "/out:" + str(binary), str(source)],
                           capture_output=True, timeout=30)
    h.check(built.returncode == 0, f"marker control failed to compile: {built.stdout[:400]!r} {built.stderr[:400]!r}")
    for name in ("python.exe", "python3.exe"):
        shutil.copy2(binary, project / name)
    marker = tmp / "decoy invocation marker"
    env = dict(os.environ, HOOK_DECOY_MARKER=str(marker))
    control = subprocess.run([str(binary)], cwd=project, capture_output=True, env=env, timeout=10)
    h.check(control.returncode == 0 and json.loads(control.stdout) == {} and marker.read_text().strip(),
            "explicit execution did not activate the marker control")
    marker.unlink()
    return marker


def controls(env, shell, manifest, marker, case):
    inputs = h.cases(env, "launcher-edge")
    for event, payload in zip(h.EVENTS, inputs):
        chosen = dict(env, CLAUDE_PLUGIN_OPTION_GPU_GUARD_MODE="advise") if event == h.EVENTS[2] else env
        try:
            result, _ = h.invoke(manifest, event, chosen, shell, payload)
        finally:
            h.check(not marker.exists(), f"{shell.name} {case}: executed a decoy from the user project")
        if event == h.EVENTS[0]:
            h.check(result == h.START_OUTPUT, f"{case}: startup was not handled by the real interpreter")
        else:
            fields = result.get("hookSpecificOutput", {})
            needle = "1. " + h.CUDF + ":" if event == h.EVENTS[1] else "cudf.pandas"
            h.check(fields.get("hookEventName") == event and needle in fields.get("additionalContext", ""),
                    f"{case}: {event} did not return the positive response: {result!r}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plugin", type=Path)
    parser.add_argument("--py", type=Path, help="installed PSF launcher, if absent from the original PATH")
    args = parser.parse_args()
    h.check(os.name == "nt", "native Windows is required")
    launcher = args.py or h.find_launcher()
    h.check(launcher and launcher.is_file(), "the installed Windows py.exe is required")
    ps5 = Path(os.environ["WINDIR"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    ps7 = shutil.which("pwsh.exe")
    h.check(ps5.is_file() and ps7, "both Windows PowerShell and PowerShell 7 are required")
    failures = []
    with tempfile.TemporaryDirectory(prefix="NVIDIA launcher edges ") as location:
        tmp = Path(location)
        project = tmp / "user project with spaces"
        project.mkdir()
        marker = make_decoys(tmp, project)
        manifest = h.read_json(args.plugin / "hooks/hooks.json")
        needs_node = any("node" in command["command"].lower() for event in h.EVENTS
                         for group in manifest["hooks"][event] for command in group["hooks"])
        empty, trusted = h.prepare_path(tmp, launcher, ps5, needs_node)
        for case, name in (("cwd shadowing", "ordinary plugin location"),
                           ("literal percent", "plugin with literal %TEMP% and spaces")):
            plugin = tmp / name
            shutil.copytree(args.plugin, plugin)
            for shell in (ps5, Path(ps7)):
                suffix = os.pathsep + str(shell.parent) if shell != ps5 else ""
                env = h.make_env(tmp, plugin, case + shell.stem, trusted + suffix)
                env["HOOK_DECOY_MARKER"] = str(marker)
                for with_python in (True, False):
                    mode = "trusted launcher's PATH" if with_python else "only project decoys"
                    try:
                        if with_python:
                            controls(env, shell, manifest, marker, case)
                        else:
                            hidden = dict(env, PATH=empty + suffix)
                            for event, payload in zip(h.EVENTS, h.cases(env, "without-python")):
                                try:
                                    result, _ = h.invoke(manifest, event, hidden, shell, payload)
                                finally:
                                    h.check(not marker.exists(), f"{event} executed the project-local interpreter")
                                h.check(result == {}, f"unexpected no-interpreter result for {event}: {result!r}")
                        h.passed(f"{shell.name} {case}, {mode}: all three shipped commands")
                    except Exception as error:
                        failures.append(f"{shell.name} {case}, {mode}: {error}")
                        print("FAIL", failures[-1], flush=True)
                    finally:
                        if marker.exists():
                            marker.unlink()
    h.check(not failures, "\n".join(failures))


if __name__ == "__main__":
    main()
