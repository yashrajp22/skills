: <<'WINDOWS'
@echo off
rem SPDX-FileCopyrightText: Copyright (c) 2026 NVIDIA CORPORATION & AFFILIATES. All rights reserved.
rem SPDX-License-Identifier: Apache-2.0
setlocal EnableExtensions DisableDelayedExpansion
set "PYTHON_MANAGER_AUTOMATIC_INSTALL=false"
set "PYLAUNCHER_ALLOW_INSTALL="
set "PYLAUNCHER_ALWAYS_INSTALL="
rem Search PATH explicitly. cmd.exe would otherwise prefer a py.exe in the user's project.
for %%P in (py.exe python3.exe python.exe) do (
    set "hook_python=%%~$PATH:P"
    set "version_flag="
    if "%%P"=="py.exe" set "version_flag=-3"
    if defined hook_python (
        call :check_version
        if not errorlevel 1 goto run_hook
    )
)
echo {}
exit /b 0
:check_version
"%hook_python%" %version_flag% -I -S -c "import sys; sys.exit(sys.version_info < (3, 9))" <nul >nul 2>&1
exit /b
:run_hook
"%hook_python%" %version_flag% -B -X utf8 "%~dp0launch.py" --host claude-code --schema 1 claude_event
exit /b
WINDOWS
# Claude uses sh on Unix and Git Bash on Windows. Ignore the batch section above.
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
