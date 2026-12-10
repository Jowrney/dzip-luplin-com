[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$Release)
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'deploy-config.ps1')
if($Release -notmatch '^r[0-9]{8}T[0-9]{6}[a-f0-9]{4}$' -or !(Test-Path -LiteralPath "$root\releases\$Release\server.py")){throw 'Unknown Dzip release'}
$previous=(Get-Content -Raw -LiteralPath "$root\current.txt").Trim()
if($previous -notmatch '^r[0-9]{8}T[0-9]{6}[a-f0-9]{4}$'){throw 'Invalid previous release ID'}
$launcher=Join-Path $root 'ops\Start-Native.ps1'
function Start-Release([string]$Id){
    $source="$root\releases\$Id\ops\Start-Native.ps1"
    $next="$root\ops\launcher-$([guid]::NewGuid()).tmp"
    [IO.File]::Copy($source,$next)
    $backupLauncher="$root\ops\last-launcher.ps1"
    [IO.File]::Replace($next,$launcher,$backupLauncher)
    $next="$root\current-$([guid]::NewGuid()).tmp"
    [IO.File]::WriteAllText($next,$Id)
    [IO.File]::Replace($next,"$root\current.txt","$root\previous.txt")
    Stop-ScheduledTask -TaskName $engineTask
    Start-Sleep -Milliseconds 350
    $listener=Get-NetTCPConnection -LocalPort $enginePort -State Listen -ErrorAction SilentlyContinue
    if($listener){
        $owner=Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)"
        if($owner.CommandLine -notmatch ($releasePathPattern+'hosted\.py(?=["\s]|$)')){throw 'Unexpected engine listener'}
        Stop-Process -Id $owner.ProcessId
    }
    Start-ScheduledTask -TaskName $engineTask
    $healthy=$false
    for($i=0;$i -lt 30;$i++){
        try{
            $response=Invoke-RestMethod "http://127.0.0.1:$enginePort/health" -TimeoutSec 1
            if($response.status -eq 'ok' -and $response.skill){$healthy=$true;break}
        }catch{}
        Start-Sleep -Milliseconds 400
    }
    if(!$healthy){throw 'Engine failed readiness check'}
    $active=(Get-ScheduledTask -TaskName $ingressTask).Actions.Arguments
    if($active -match [regex]::Escape($launcher)){
        & powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$root\ops\switch-ingress.ps1"
        if($LASTEXITCODE -ne 0){throw 'Could not switch Dzip ingress'}
    }
}
try{Start-Release $Release}catch{
    if($previous -ne $Release){Start-Release $previous}
    throw
}
