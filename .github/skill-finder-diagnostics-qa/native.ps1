$ErrorActionPreference = 'Stop'
$subject = Join-Path $env:GITHUB_WORKSPACE 'subject'
$sha = (Get-Content -LiteralPath (Join-Path $PSScriptRoot 'subject.sha') -Raw).Trim()
if ((& git -C $subject rev-parse HEAD).Trim() -ne $sha) { throw 'Incorrect checkout' }
$python = (Get-Command python.exe -CommandType Application | Select-Object -First 1).Source
$os = Get-CimInstance Win32_OperatingSystem -Property Caption, BuildNumber
Write-Host "Native guest: $($os.Caption) build $($os.BuildNumber), runner $env:RUNNER_ARCH"
$group = 'SFDiag' + [guid]::NewGuid().ToString('N').Substring(0,10)
$root = Join-Path ([IO.Path]::GetPathRoot($env:SystemRoot)) $group
$sidType = [Security.Principal.SecurityIdentifier]
$inherit = [Security.AccessControl.InheritanceFlags]'ContainerInherit,ObjectInherit'
$modify = [Security.AccessControl.FileSystemRights]::Modify
$io = [Security.AccessControl.PropagationFlags]::InheritOnly
$null = New-Item -ItemType Directory -Path $root
$madeGroup = $false
try {
    $acl = Get-Acl -LiteralPath $root
    $acl.SetAccessRuleProtection($true, $false)
    $owner = [Security.Principal.WindowsIdentity]::GetCurrent().User
    $acl.SetOwner($owner)
    foreach ($trusted in $owner.Value,'S-1-5-18','S-1-5-32-544') {
        $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($sidType::new($trusted), 'FullControl', $inherit, 'None', 'Allow'))
    }
    Set-Acl -LiteralPath $root -AclObject $acl
    & "$env:WINDIR/System32/net.exe" localgroup $group /add | Out-Null
    if ($LASTEXITCODE) { throw 'Cannot create disposable group' }
    $madeGroup = $true
    $localSid = [Security.Principal.NTAccount]::new($env:COMPUTERNAME, $group).Translate($sidType).Value
    $sids = @($localSid) + @(1..4 | ForEach-Object { "S-1-15-3-1024-117-223-331-449-557-661-773-88$_" })
    $profile = Join-Path $root 'unsafe-profile'
    $null = New-Item -ItemType Directory -Path $profile
    $acl = Get-Acl -LiteralPath $profile
    foreach ($s in $sids) {
        $acl.AddAccessRule([Security.AccessControl.FileSystemAccessRule]::new($sidType::new($s), $modify, $inherit, $io, 'Allow'))
    }
    Set-Acl -LiteralPath $profile -AclObject $acl
    $appData = Join-Path $profile 'AppData'
    $null = New-Item -ItemType Directory -Path $appData
    $rules = (Get-Acl -LiteralPath $appData).GetAccessRules($true, $true, $sidType)
    $parentRules = (Get-Acl -LiteralPath $profile).GetAccessRules($true, $true, $sidType)
    foreach ($s in $sids) {
        if (-not ($parentRules | Where-Object { $_.IdentityReference.Value -eq $s -and ($_.PropagationFlags -band $io) })) { throw "Missing inherit-only origin $s" }
        if (-not ($rules | Where-Object { $_.IdentityReference.Value -eq $s -and $_.IsInherited -and $_.AccessControlType -eq 'Allow' -and
                    ($_.InheritanceFlags -band $inherit) -eq $inherit -and (-not ($_.PropagationFlags -band $io)) -and ($_.FileSystemRights -band $modify) -eq $modify })) { throw "Missing inherited effective Modify at $appData for $s" }
        Write-Host "Verified $appData inherited (OI)(CI)(M) for $s"
    }
    & $python -I -B (Join-Path $PSScriptRoot 'exercise.py') $subject $root $sha @sids
    if ($LASTEXITCODE) { throw "Diagnostic assertions failed with exit $LASTEXITCODE" }
} finally {
    if ($madeGroup) { & "$env:WINDIR/System32/net.exe" localgroup $group /delete | Out-Null }
    Remove-Item -LiteralPath $root -Force -Recurse
}
