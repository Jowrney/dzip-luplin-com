[CmdletBinding()]
param([Parameter(Mandatory=$true)][string]$Release)
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'deploy-config.ps1')
if($Release -notmatch '^r[0-9]{8}T[0-9]{6}[a-f0-9]{4}$' -or !(Test-Path -LiteralPath "$root\releases\$Release\server.py")){throw 'Unknown Dzip release'}
$previous=(Get-Content -Raw -LiteralPath "$root\current.txt").Trim()
if($previous -notmatch '^r[0-9]{8}T[0-9]{6}[a-f0-9]{4}$'){throw 'Invalid previous release ID'}
$launcher=Join-Path $root 'ops\Start-Native.ps1'
$siteTask=Get-ScheduledTask -TaskName $siteTaskName -ErrorAction SilentlyContinue
$originalPointer=$previous
$siteProcessPattern=[regex]::Escape((Join-Path $root 'releases\'))+'(r[0-9]{8}T[0-9]{6}[a-f0-9]{4})\\app\\dzip_site\.py(?=["\s]|$)'
if ($siteTask) {
    if ($siteTask.Actions.Count -ne 1 -or $siteTask.Actions[0].Arguments -notmatch ([regex]::Escape($launcher)+'"?\s+-Role\s+site(?:\s|$)')) { throw 'Unexpected site task action' }
    if (!(Test-Path -LiteralPath "$root\releases\$Release\app\dzip_site.py" -PathType Leaf)) { throw 'This host requires a site-capable release' }
    if (!(Test-Path -LiteralPath "$root\releases\$previous\app\dzip_site.py" -PathType Leaf)) {
        $listener=Get-NetTCPConnection -LocalPort $sitePort -State Listen -ErrorAction Stop
        $owner=Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)"
        if ($owner.CommandLine -notmatch $siteProcessPattern) { throw 'No verified site-capable rollback release' }
        $previous=$Matches[1]
        if (!(Test-Path -LiteralPath "$root\releases\$previous\app\dzip_site.py" -PathType Leaf)) { throw 'Missing site rollback release' }
    }
}
function Start-Release([string]$Id){
    # Even older app releases must use the launcher for the migrated runtime.
    $source=Join-Path $root 'ops\Start-Native.candidate.ps1'
    if ((Get-FileHash -LiteralPath $source).Hash -ne (Get-FileHash -LiteralPath $launcher).Hash) {
        $next=Join-Path $root "ops\launcher-$([guid]::NewGuid()).tmp"
        [IO.File]::Copy($source,$next)
        [IO.File]::Replace($next,$launcher,(Join-Path $root 'ops\last-launcher.ps1'))
    }
    if ((Get-Content -Raw -LiteralPath "$root\current.txt").Trim() -ne $Id) {
        $next=Join-Path $root "current-$([guid]::NewGuid()).tmp"
        [IO.File]::WriteAllText($next,$Id)
        [IO.File]::Replace($next,"$root\current.txt","$root\previous.txt")
    }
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
    if ($siteTask) {
        Stop-ScheduledTask -TaskName $siteTaskName
        Start-Sleep -Milliseconds 350
        $listener=Get-NetTCPConnection -LocalPort $sitePort -State Listen -ErrorAction SilentlyContinue
        if ($listener) {
            $owner=Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)"
            if ($owner.CommandLine -notmatch $siteProcessPattern) { throw 'Unexpected site listener' }
            Stop-Process -Id $owner.ProcessId
        }
        Start-ScheduledTask -TaskName $siteTaskName
        $siteReady=$false
        for ($i=0;$i -lt 30;$i++) {
            try {
                $page=Invoke-WebRequest "http://127.0.0.1:$sitePort/admin" -UseBasicParsing -TimeoutSec 1
                if ($page.StatusCode -eq 200) { $siteReady=$true; break }
            } catch {}
            Start-Sleep -Milliseconds 400
        }
        if (!$siteReady) { throw 'Site failed readiness check' }
    }
    $active=(Get-ScheduledTask -TaskName $ingressTask).Actions.Arguments
    if($active -match [regex]::Escape($launcher)){
        & powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$root\ops\switch-ingress.ps1"
        if($LASTEXITCODE -ne 0){throw 'Could not switch Dzip ingress'}
    }
}
try{
    Start-Release $Release
    if ($originalPointer -ne $previous) {
        $next=Join-Path $root "previous-$([guid]::NewGuid()).tmp"
        [IO.File]::WriteAllText($next,$previous)
        [IO.File]::Replace($next,"$root\previous.txt","$root\previous-before-site.txt")
    }
}catch{
    if($previous -ne $Release){Start-Release $previous}
    throw
}
