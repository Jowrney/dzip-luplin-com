[CmdletBinding()]
param([ValidateSet('engine','ingress')][string]$Role='engine')
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'deploy-config.ps1')
$release=(Get-Content -Raw -LiteralPath (Join-Path $root 'current.txt')).Trim()
if ($release -notmatch '^r[0-9]{8}T[0-9]{6}[a-f0-9]{4}$') {throw 'Invalid release ID'}
$app=Join-Path $root "releases\$release"
$env:DZIP_KIT=Join-Path $root 'DzipKit'
if (-not $env:DZIP_DATA_ROOT) { $env:DZIP_DATA_ROOT=Join-Path $env:DZIP_KIT 'data' }
if (-not $env:DZIP_STATE) { $env:DZIP_STATE=Join-Path $root 'state' }
$env:PYTHONUTF8='1'
if ($env:DZIP_ENABLE_SOL -eq '1') {
    if (-not $env:HERMES_AGENT_ROOT) { $env:HERMES_AGENT_ROOT=Join-Path $env:LOCALAPPDATA 'hermes\hermes-agent' }
    $env:PYTHONPATH=(Join-Path $env:HERMES_AGENT_ROOT 'venv\Lib\site-packages') + ';' + $env:PYTHONPATH
    if (-not (Get-Command codex.exe -ErrorAction SilentlyContinue)) {
        $package=Get-AppxPackage -Name 'OpenAI.Codex' | Select-Object -First 1
        if ($package) { $env:PATH=(Join-Path $package.InstallLocation 'app\resources') + ';' + $env:PATH }
    }
}
$launcher=if ($env:DZIP_PYTHON) { $env:DZIP_PYTHON } else { (Get-Command python.exe).Source }
Set-Location -LiteralPath $app
if ($Role -eq 'ingress') {
    & $launcher -B -X utf8 -u (Join-Path $app 'ops\public_gateway.py')
    exit $LASTEXITCODE
}
if (-not $env:DZIP_SKILL_DPAPI) {
    & $launcher -B -X utf8 -u (Join-Path $app 'ops\hosted.py')
    exit $LASTEXITCODE
}
Add-Type -AssemblyName System.Security
$raw=[Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($env:DZIP_SKILL_DPAPI),$null,[Security.Cryptography.DataProtectionScope]::LocalMachine)
try {
    $start=[Diagnostics.ProcessStartInfo]::new($launcher,('-B -X utf8 -u "'+(Join-Path $app 'ops\hosted.py')+'" --skill-key-stdin'))
    $start.UseShellExecute=$false
    $start.RedirectStandardInput=$true
    $start.CreateNoWindow=$true
    $child=[Diagnostics.Process]::Start($start)
    $child.StandardInput.WriteLine([Text.Encoding]::ASCII.GetString($raw))
    $child.StandardInput.Close()
} finally {[Array]::Clear($raw,0,$raw.Length)}
$child.WaitForExit()
exit $child.ExitCode
