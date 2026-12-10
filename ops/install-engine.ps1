[CmdletBinding()]
param()
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'deploy-config.ps1')
$name=$engineTask
if(!(Test-Path -LiteralPath "$root\current.txt")){throw 'Stage a Dzip release first'}
if(!(Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue)){
    $prior=Get-ScheduledTask -TaskName $ingressTask
    $engine=New-ScheduledTaskAction -Execute $prior.Actions.Execute -Argument ('-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "'+(Join-Path $root 'ops/Start-Native.ps1')+'" -Role engine') -WorkingDirectory $root
    $trigger=New-ScheduledTaskTrigger -AtStartup
    $settings=New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
    Register-ScheduledTask -TaskName $name -Action $engine -Trigger $trigger -Settings $settings -Principal $prior.Principal -Description 'Dzip AutoRAG native engine for dzip.luplin.com' | Out-Null
}
if((Get-ScheduledTask -TaskName $name).State -ne 'Running'){Start-ScheduledTask -TaskName $name}
Get-ScheduledTask -TaskName $name | Select-Object TaskName,State
