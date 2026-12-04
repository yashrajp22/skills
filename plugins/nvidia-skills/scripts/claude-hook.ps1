# SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
# SPDX-License-Identifier: Apache-2.0
# Claude sources this file in either sh or PowerShell. PowerShell treats the sh section as a here-string.
echo @'
' >/dev/null
run_hook() {
    if "$@" -I -S -c 'import sys; sys.exit(sys.version_info < (3, 9))' </dev/null >/dev/null 2>&1; then
        exec "$@" -B -X utf8 "$CLAUDE_PLUGIN_ROOT/scripts/launch.py" --host claude-code --schema 1 claude_event
    fi
}
if [ "${OS:-}" = Windows_NT ]; then
    export PYTHON_MANAGER_AUTOMATIC_INSTALL=false
    unset PYLAUNCHER_ALLOW_INSTALL PYLAUNCHER_ALWAYS_INSTALL
    run_hook py -3
fi
run_hook python3
run_hook python
printf '%s\n' '{}'
: <<'POWERSHELL'
'@ | Out-Null

$env:PYTHON_MANAGER_AUTOMATIC_INSTALL = 'false'
$env:PYLAUNCHER_ALLOW_INSTALL = $null
$env:PYLAUNCHER_ALWAYS_INSTALL = $null
$launch = Join-Path $PSScriptRoot 'launch.py'
foreach ($name in 'py.exe', 'python3.exe', 'python.exe') {
    $python = Get-Command $name -CommandType Application -ErrorAction SilentlyContinue
    if (!$python) { continue }
    $flags = @()
    if ($name -eq 'py.exe') { $flags = @('-3') }
    $null | & $python @flags -I -S -c 'import sys; sys.exit(sys.version_info < (3, 9))' *> $null
    if ($LASTEXITCODE -ne 0) { continue }
    & $python @flags -B -X utf8 $launch --host claude-code --schema 1 claude_event
    exit $LASTEXITCODE
}
'{}'
exit 0
POWERSHELL
