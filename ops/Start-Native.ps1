[CmdletBinding()]
param([ValidateSet('engine','ingress','site')][string]$Role='engine',[string]$ProbeRelease)
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'deploy-config.ps1')
$release=if ($ProbeRelease) { $ProbeRelease } else { (Get-Content -Raw -LiteralPath (Join-Path $root 'current.txt')).Trim() }
if ($release -notmatch '^r[0-9]{8}T[0-9]{6}[a-f0-9]{4}$') {throw 'Invalid release ID'}
$app=Join-Path $root "releases\$release"
$env:DZIP_KIT=Join-Path $root 'runtime'
$env:DZIP_DATA_ROOT=Join-Path $env:DZIP_KIT 'data'
$env:AUTORAG_CHECKOUT=Join-Path $env:DZIP_KIT 'sdk'
$env:DZIP_STATE=Join-Path $root 'state'
$env:PATH=(Join-Path $env:DZIP_KIT 'bin') + ';' + $env:PATH
if ($ProbeRelease) {
    if ($Role -ne 'engine') { throw 'Only the loopback engine supports a release probe' }
    $probePort=if ($env:DZIP_PROBE_PORT) { [int]$env:DZIP_PROBE_PORT } else { 18767 }
    if ($probePort -in @($enginePort,$ingressPort,$sitePort) -or $probePort -lt 1 -or $probePort -gt 65535) { throw 'Set a distinct probe port' }
    $env:DZIP_PORT=[string]$probePort
    $env:DZIP_STATE=Join-Path $root 'probe-state'
    $env:DZIP_ENABLE_SOL='0'
}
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
    if (-not $env:DZIP_SITE_PORT -and (Get-ScheduledTask -TaskName $siteTaskName -ErrorAction SilentlyContinue)) {
        $env:DZIP_SITE_PORT=[string]$sitePort
    }
    & $launcher -B -X utf8 -u (Join-Path $app 'ops\public_gateway.py')
    exit $LASTEXITCODE
}
$arguments='-B -X utf8 -u "'+(Join-Path $app 'ops\hosted.py')+'" --skill-key-stdin'
if ($Role -eq 'site') {
    $env:DZIP_SITE_PORT=[string]$sitePort
    $private=Join-Path $root 'private'
    $env:DZIP_ADMIN_FILE=Join-Path $private 'admin.json'
    $env:DZIP_RUNTIME_FILE=Join-Path $private 'runtime.json'
    $env:DZIP_UPDATE_LOG=Join-Path $private 'update-log.json'
    $arguments='-B -X utf8 -u "'+(Join-Path $app 'app\dzip_site.py')+'" --port '+$sitePort+' --engine http://127.0.0.1:'+$enginePort+' --key-stdin'
}
$keyFile=Join-Path $env:DZIP_KIT 'private\skill.dpapi'
if (Test-Path -LiteralPath $keyFile -PathType Leaf) {
    Add-Type -AssemblyName System.Security
    $raw=[Security.Cryptography.ProtectedData]::Unprotect([IO.File]::ReadAllBytes($keyFile),$null,[Security.Cryptography.DataProtectionScope]::LocalMachine)
} elseif ($Role -eq 'engine') {
    & $launcher -B -X utf8 -u (Join-Path $app 'ops\hosted.py')
    exit $LASTEXITCODE
} elseif ($env:DZIP_SKILL_KEY) {
    $raw=[Text.Encoding]::ASCII.GetBytes($env:DZIP_SKILL_KEY)
} else {
    throw 'Configure the shared skill key for the site relay'
}
try {
    $start=[Diagnostics.ProcessStartInfo]::new($launcher,$arguments)
    $start.UseShellExecute=$false
    $start.RedirectStandardInput=$true
    $start.CreateNoWindow=$true
    $child=[Diagnostics.Process]::Start($start)
    try { $child.StandardInput.WriteLine([Text.Encoding]::ASCII.GetString($raw)) }
    finally { $child.StandardInput.Close() }
} finally {[Array]::Clear($raw,0,$raw.Length)}
$child.WaitForExit()
exit $child.ExitCode
