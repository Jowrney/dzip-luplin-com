[CmdletBinding()]
param([switch]$Rollback)
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'deploy-config.ps1')
$taskName=$ingressTask
$task=Get-ScheduledTask -TaskName $taskName
if (-not $env:DZIP_LEGACY_LAUNCHER -or -not $env:DZIP_LEGACY_LISTENER) { throw 'Set the legacy ingress launcher and listener paths' }
$oldScript=(Get-Item -LiteralPath $env:DZIP_LEGACY_LAUNCHER).FullName
$oldListener=(Get-Item -LiteralPath $env:DZIP_LEGACY_LISTENER).FullName
$newScript=Join-Path $root 'ops\Start-Native.ps1'
$backup=Join-Path $root 'ops\previous-ingress-action.json'
$current=$task.Actions[0]
if($current.Arguments -notmatch [regex]::Escape($oldScript) -and $current.Arguments -notmatch [regex]::Escape($newScript)){throw 'Unexpected ingress task action'}
if(!(Test-Path -LiteralPath $backup)){
    if($current.Arguments -notmatch [regex]::Escape($oldScript)){throw 'No original action to save'}
    $current | Select-Object Execute,Arguments,WorkingDirectory | ConvertTo-Json | Set-Content -LiteralPath $backup -Encoding UTF8
}
$saved=Get-Content -LiteralPath $backup -Encoding UTF8 -Raw | ConvertFrom-Json
$originalAction=New-ScheduledTaskAction -Execute $saved.Execute -Argument $saved.Arguments -WorkingDirectory $saved.WorkingDirectory
if($Rollback){$action=$originalAction}
else{
    $health=Invoke-RestMethod "http://127.0.0.1:$enginePort/health" -TimeoutSec 3
    if($health.status -ne 'ok' -or !$health.skill){throw 'New engine failed readiness check'}
    $action=New-ScheduledTaskAction -Execute $saved.Execute -Argument ('-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "'+$newScript+'" -Role ingress') -WorkingDirectory $root
}
function Stop-OwnedIngress {
    Stop-ScheduledTask -TaskName $taskName
    for($i=0;$i -lt 5;$i++){
        $listener=Get-NetTCPConnection -LocalPort $ingressPort -State Listen -ErrorAction SilentlyContinue
        if(!$listener){return}
        $owner=Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)"
        if($owner.CommandLine -notmatch [regex]::Escape($oldListener) -and $owner.CommandLine -notmatch ($releasePathPattern+'public_gateway\.py(?=["\s]|$)')){throw 'Unexpected ingress listener owner'}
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
            if(($Rollback -and $response.service) -or (!$Rollback -and $response.status -eq 'ok' -and $response.generation)){
                Write-Output 'Ingress health check passed'
                exit 0
            }
        }catch{}
        Start-Sleep -Milliseconds 350
    }
    throw 'Ingress did not pass health check'
}catch{
    if(!$Rollback){
        Set-ScheduledTask -TaskName $taskName -Action $originalAction | Out-Null
        Stop-OwnedIngress
        Start-ScheduledTask -TaskName $taskName
    }
    throw
}
