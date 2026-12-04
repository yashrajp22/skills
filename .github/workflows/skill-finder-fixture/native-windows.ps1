$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$fixture = Join-Path $env:RUNNER_TEMP 'Native hook fixture'
New-Item -ItemType Directory -Force $fixture | Out-Null

$installed = Get-Command py.exe -ErrorAction SilentlyContinue | Select-Object -First 1
if (-not $installed -or -not (& $installed.Source -3 -c 'import sys;print(sys.executable)' 2>$null)) {
    $installer = Join-Path $fixture 'python-installer.exe'
    Invoke-WebRequest 'https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe' -OutFile $installer
    $sig = Get-AuthenticodeSignature $installer
    if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch 'Python Software Foundation') { throw 'Unexpected Python installer signature' }
    $process = Start-Process -FilePath $installer -Wait -PassThru -ArgumentList '/quiet InstallAllUsers=0 Include_launcher=1 InstallLauncherAllUsers=0 Include_pip=0 Include_test=0 PrependPath=0'
    if ($process.ExitCode -ne 0) { throw "Python installation exit $($process.ExitCode)" }
}
$pyPath = @((Get-Command py.exe -ErrorAction SilentlyContinue).Source, "$env:WINDIR\py.exe", "$env:LOCALAPPDATA\Programs\Python\Launcher\py.exe") | Where-Object { $_ -and (Test-Path $_ -PathType Leaf) } | Select-Object -First 1
if (-not $pyPath) { throw 'The Windows Python launcher is missing' }
$controller = (& $pyPath -3 -c 'import sys; print(sys.executable)').Trim()
if ($LASTEXITCODE -ne 0 -or -not (Test-Path $controller)) { throw 'py -3 cannot start an installed interpreter' }

$tarball = Join-Path $fixture 'claude.tgz'
Invoke-WebRequest 'https://registry.npmjs.org/@anthropic-ai/claude-code-win32-x64/-/claude-code-win32-x64-2.1.318.tgz' -OutFile $tarball
$hash = [Convert]::ToBase64String([Convert]::FromHexString((Get-FileHash $tarball -Algorithm SHA512).Hash))
if ($hash -ne 'g/fa2hqcU/+Qd3NMaY/8i+AoX6HQt3zBcj+V/Ot9icr5TN4PmOmuy6YhVNFLHb2IniLIrBA+gZFqonUe0aYLxg==') { throw 'Unexpected Claude release digest' }
tar.exe -xzf $tarball -C $fixture
if ($LASTEXITCODE -ne 0) { throw 'Claude release extraction failed' }
$claude = (Get-ChildItem "$fixture\package" -Recurse -File -Filter claude.exe | Select-Object -First 1).FullName
if (-not $claude) { throw 'The native Claude binary is missing' }

$tools = Join-Path $fixture 'bin'
New-Item -ItemType Directory -Force $tools | Out-Null
Copy-Item -LiteralPath $pyPath -Destination "$tools\py.exe"
$originalPath = $env:PATH
$originalDir = Get-Location
$moved = @()
try {
    $programDirs = @($env:ProgramFiles, ${env:ProgramFiles(x86)}, "$env:LOCALAPPDATA\Programs")
    $roots = @($programDirs | ForEach-Object { Join-Path $_ 'Git' }) + @("C:\msys64", "C:\cygwin64")
    if (Get-Command git.exe -ErrorAction SilentlyContinue) {
        $roots += Split-Path (Split-Path (Get-Command git.exe).Source)
    }
    foreach ($root in ($roots | Select-Object -Unique)) {
        foreach ($rel in @('bin\bash.exe', 'usr\bin\bash.exe', 'git-bash.exe')) {
            $file = Join-Path $root $rel
            if (Test-Path $file -PathType Leaf) {
                Rename-Item -LiteralPath $file -NewName ((Split-Path -Leaf $file) + '.fixture-disabled')
                $moved += $file
            }
        }
    }
    $env:PATH = @($tools, "$env:SystemRoot\System32\WindowsPowerShell\v1.0", $PSHOME) -join ';'
    Remove-Item Env:CLAUDE_CODE_GIT_BASH_PATH -ErrorAction SilentlyContinue
    foreach ($name in @('git','bash','python','python3','node')) {
        if (Get-Command $name -ErrorAction SilentlyContinue) { throw "Unexpected executable visible: $name" }
    }
    if ((Get-Command py.exe).Source -ne "$tools\py.exe") { throw 'Unexpected py.exe resolution' }
    & py.exe -3 -c 'import platform, sys; print(platform.platform(), sys.version)'
    if ($LASTEXITCODE -ne 0) { throw 'Python launcher failed under restricted PATH' }
    & $claude --version
    if ($LASTEXITCODE -ne 0) { throw 'Claude startup failed' }
    Write-Host "Git Bash executables disabled: $($moved.Count). Only py.exe is on PATH for Python."
    $subject = $env:GITHUB_WORKSPACE
    if (Test-Path (Join-Path $subject 'subject\.git')) { $subject = Join-Path $subject 'subject' }
    $plugin = Join-Path $fixture 'plugin with spaces'
    Copy-Item -Recurse -Path (Join-Path $subject 'plugins\nvidia-skills') -Destination $plugin
    Set-Location $fixture
    $scriptDir = Join-Path $env:GITHUB_WORKSPACE '.github\workflows\skill-finder-fixture'
    $failures = @()
    $env:TEST_PLUGIN_DIR = $plugin
    if (Test-Path (Join-Path $plugin 'scripts\lib\compass\windows_fs.py')) {
        & $controller -B -c "import os,sys,tempfile; from pathlib import Path; sys.path.insert(0,str(Path(os.environ['TEST_PLUGIN_DIR'])/'scripts/lib')); from compass import windows_fs as w, session; p=Path(tempfile.mkdtemp())/'fresh'; c=w.directory(p,create=True); print(c.__enter__()); c.__exit__(None,None,None); print(session.Session('smoke',root=p).next_turn()); print((p/'sessions'/'smoke'/'state.json').read_text())"
        if ($LASTEXITCODE -ne 0) { $failures += 'private state preflight' }
        & $controller -B (Join-Path $plugin 'scripts\selftest.py')
        if ($LASTEXITCODE -ne 0) { $failures += 'Python routing self-test' }
    }
    $nativeTest = Join-Path $scriptDir 'native_hooks.py'
    $manifest = Get-Content -Raw (Join-Path $plugin 'hooks\hooks.json') | ConvertFrom-Json
    $patched = $manifest.hooks.PreToolUse[0].hooks[0].onFailure -eq 'continue'
    if ((Test-Path $nativeTest) -and $patched) {
        & $controller -B $nativeTest $plugin --stage-log
        if ($LASTEXITCODE -ne 0) { $failures += 'manifest hook assertions' }
    } else {
        $env:CLAUDE_PLUGIN_ROOT = $plugin
        $registered = $manifest.hooks.PreToolUse[0].hooks[0].command
        $line = $registered.Replace('${CLAUDE_PLUGIN_ROOT}', '${env:CLAUDE_PLUGIN_ROOT}')
        $report = & powershell.exe -NoProfile -NonInteractive -Command $line 2>&1 | Out-String
        if ($LASTEXITCODE -eq 0 -or $report -notmatch 'python3') { throw "Unexpected unpatched hook result: $report" }
        Write-Host 'Reproduced the released PreToolUse failure with only py -3 available.'
    }
    $hostTest = Join-Path $scriptDir 'claude_host.py'
    if ((Test-Path $hostTest) -and $patched) {
        & $controller -B $hostTest $plugin $claude
        if ($LASTEXITCODE -ne 0) { $failures += 'Claude host assertions' }
    }
    $stateTest = Join-Path $scriptDir 'native_state.py'
    if (Test-Path $stateTest) {
        & $controller -B $stateTest $plugin
        if ($LASTEXITCODE -ne 0) { $failures += 'Windows private state assertions' }
    }
    $edges = Join-Path $scriptDir 'native_launcher_edges.py'
    if (Test-Path $edges) {
        & $controller -B $edges $plugin
        if ($LASTEXITCODE -ne 0) { $failures += 'launcher edge cases' }
    }
    $policyTest = Join-Path $scriptDir 'native_policy.py'
    if (Test-Path $policyTest) {
        & $controller -B $policyTest $plugin
        if ($LASTEXITCODE -ne 0) { $failures += 'restricted PowerShell launch' }
    }
    $upstreamTest = Join-Path $subject '.github\scripts\tests\test_skill_finder_windows_hooks.py'
    if (Test-Path $upstreamTest) {
        & $controller -B $upstreamTest -v
        if ($LASTEXITCODE -ne 0) { $failures += 'packaged Windows regression' }
    }
    if ($failures.Count) { throw ("Failed: " + ($failures -join ', ')) }
} finally {
    $env:PATH = $originalPath
    Set-Location $originalDir
    foreach ($file in $moved) { Rename-Item -LiteralPath ($file + '.fixture-disabled') -NewName (Split-Path -Leaf $file) }
}
exit 0
