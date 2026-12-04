: <<'WINDOWS'
@echo off
rem SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
rem SPDX-License-Identifier: Apache-2.0
setlocal DisableDelayedExpansion
rem Search PATH explicitly. cmd.exe would otherwise prefer a py.exe in the user's project.
for %%P in (py.exe) do set "hook_python=%%~$PATH:P"
set "version_flag=-3"
if not defined hook_python (
    for %%P in (python3.exe) do set "hook_python=%%~$PATH:P"
    set "version_flag="
)
if not defined hook_python (
    echo {}
    exit /b 0
)
"%hook_python%" %version_flag% -B "%~dp0launch.py" --host claude-code --schema 1 claude_event
exit /b %errorlevel%
WINDOWS
# Claude uses sh on Unix and Git Bash on Windows. Ignore the batch section above.
if [ "${OS:-}" = Windows_NT ] && command -v py >/dev/null 2>&1; then
    set -- py -3
elif command -v python3 >/dev/null 2>&1; then
    set -- python3
else
    printf '%s\n' '{}'
    exit 0
fi
exec "$@" -B "$CLAUDE_PLUGIN_ROOT/scripts/launch.py" --host claude-code --schema 1 claude_event
