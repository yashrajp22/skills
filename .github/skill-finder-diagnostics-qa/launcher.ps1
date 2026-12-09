$ErrorActionPreference = 'Stop'
$existing = @((Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1).Source,
              "$env:WINDIR/py.exe", "$env:LOCALAPPDATA/Programs/Python/Launcher/py.exe") |
    Where-Object { $_ -and (Test-Path -LiteralPath $_ -PathType Leaf) -and $_ -notmatch '\\WindowsApps\\' } | Select-Object -First 1
if (-not $existing) {
    $cpu = if ($env:RUNNER_ARCH -eq 'ARM64') { 'arm64' } else { 'amd64' }
    $installer = Join-Path $env:RUNNER_TEMP 'psf-3119-launcher-fixture.exe'
    Invoke-WebRequest "https://www.python.org/ftp/python/3.11.9/python-3.11.9-$cpu.exe" -OutFile $installer
    $sig = Get-AuthenticodeSignature -LiteralPath $installer
    if ($sig.Status -ne 'Valid' -or $sig.SignerCertificate.Subject -notmatch 'Python Software Foundation') { throw 'Python installer signer mismatch' }
    $p = Start-Process $installer -PassThru -Wait -ArgumentList '/quiet InstallAllUsers=0 Include_launcher=1 InstallLauncherAllUsers=0 Include_pip=0 Include_test=0 PrependPath=0'
    if ($p.ExitCode) { throw "PSF installation exit $($p.ExitCode)" }
    $existing = @("$env:LOCALAPPDATA/Programs/Python/Launcher/py.exe","$env:WINDIR/py.exe") | Where-Object { Test-Path -LiteralPath $_ -PathType Leaf } | Select-Object -First 1
}
if (-not $existing) { throw 'Missing genuine native PSF py.exe' }
& $existing -3 -I -S -c 'import platform,sys;print("PSF launcher:",sys.version,platform.machine())'
if ($LASTEXITCODE) { throw 'py -3 did not start a registered interpreter' }
"SF_REAL_LAUNCHER=$existing" >> $env:GITHUB_ENV
(Split-Path -LiteralPath $existing) >> $env:GITHUB_PATH
