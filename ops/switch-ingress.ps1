[CmdletBinding()]
param([switch]$Rollback)
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'deploy-config.ps1')
if ($Rollback) {
    $previous=(Get-Content -Raw -LiteralPath (Join-Path $root 'previous.txt')).Trim()
    & powershell.exe -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File (Join-Path $root 'ops\activate-release.ps1') -Release $previous
    exit $LASTEXITCODE
}
$taskName=$ingressTask
$task=Get-ScheduledTask -TaskName $taskName
if ($task.Actions.Count -ne 1) { throw 'Expected one ingress action' }
$newScript=Join-Path $root 'ops\Start-Native.ps1'
$current=$task.Actions[0]
$oldScript=$env:DZIP_LEGACY_LAUNCHER
$oldListener=$env:DZIP_LEGACY_LISTENER
if ($current.Arguments -notmatch [regex]::Escape($newScript)) {
    if (-not $oldScript -or -not $oldListener -or $current.Arguments -notmatch [regex]::Escape($oldScript)) { throw 'Unexpected ingress task action' }
}
$originalAction=$current
$health=Invoke-RestMethod "http://127.0.0.1:$enginePort/health" -TimeoutSec 3
if ($health.status -ne 'ok' -or !$health.skill) { throw 'New engine failed readiness check' }
$action=New-ScheduledTaskAction -Execute $current.Execute -Argument ('-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "'+$newScript+'" -Role ingress') -WorkingDirectory $root
function Stop-OwnedIngress {
    Stop-ScheduledTask -TaskName $taskName
    for($i=0;$i -lt 5;$i++){
        $listener=Get-NetTCPConnection -LocalPort $ingressPort -State Listen -ErrorAction SilentlyContinue
        if(!$listener){return}
        $owner=Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)"
        if((-not $oldListener -or $owner.CommandLine -notmatch [regex]::Escape($oldListener)) -and $owner.CommandLine -notmatch ($releasePathPattern+'public_gateway\.py(?=["\s]|$)')){throw 'Unexpected ingress listener owner'}
        if($i -eq 2){Stop-Process -Id $owner.ProcessId}
        Start-Sleep -Milliseconds 250
    }
}
# First confirm that the scheduler accepted the changed action. The current process still serves traffic.
Set-ScheduledTask -TaskName $taskName -Action $action | Out-Null
try{
    Stop-OwnedIngress
    Start-ScheduledTask -TaskName $taskName
    for($i=0;$i -lt 16;$i++){
        try{
            $response=Invoke-RestMethod "http://127.0.0.1:$ingressPort/health" -TimeoutSec 1
            if($response.status -eq 'ok' -and $response.generation){
                Write-Output 'Ingress health check passed'
                exit 0
            }
        }catch{}
        Start-Sleep -Milliseconds 350
    }
    throw 'Ingress did not pass health check'
}catch{
    Set-ScheduledTask -TaskName $taskName -Action $originalAction | Out-Null
    Stop-OwnedIngress
    Start-ScheduledTask -TaskName $taskName
    throw
}
