"""Run the registered prompt under a stock process-level Restricted PowerShell policy."""
import os
from pathlib import Path
import sys
import tempfile
import native_hooks as h

shell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
plugin = Path(sys.argv[1])
manifest = h.read_json(plugin / "hooks/hooks.json")
with tempfile.TemporaryDirectory() as tmp:
    base = Path(tmp)
    _, usable = h.prepare_path(base, h.find_launcher(), shell, False)
    env = h.make_env(base, plugin, "restricted", usable)
    env["PSExecutionPolicyPreference"] = "Restricted"
    args = h.ps_argv(shell, "[string](Get-ExecutionPolicy)")
    actual = h.run(args, env, env["CLAUDE_PROJECT_DIR"])
    assert h.output(actual.stdout) == "Restricted", (actual.stdout, actual.stderr)
    event = h.cases(env, "policy")[1]
    result, _ = h.invoke(manifest, "UserPromptSubmit", env, shell, event)
    assert h.CUDF in result["hookSpecificOutput"]["additionalContext"]
    print("Native PowerShell 5.1 returned cuDF advice under Restricted policy.")
