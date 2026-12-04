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
    probe = base / "restricted-check.ps1"
    probe.write_text("[Console]::WriteLine('script ran')", encoding="utf-8")
    env["FIXTURE_POLICY_SCRIPT"] = str(probe)
    args = h.ps_argv(shell, ". $env:FIXTURE_POLICY_SCRIPT")
    actual = h.run(args, env, env["CLAUDE_PROJECT_DIR"])
    assert b"script ran" not in actual.stdout and (b"PSSecurityException" in actual.stderr or b"UnauthorizedAccess" in actual.stderr), (actual.stdout, actual.stderr)
    event = h.cases(env, "policy")[1]
    result, _ = h.invoke(manifest, "UserPromptSubmit", env, shell, event)
    assert h.CUDF in result["hookSpecificOutput"]["additionalContext"]
    print("Native PowerShell 5.1 returned cuDF advice under Restricted policy.")
