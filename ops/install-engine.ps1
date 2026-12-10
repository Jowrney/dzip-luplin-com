[CmdletBinding()]
param()
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'deploy-config.ps1')
if(!(Test-Path -LiteralPath "$root\current.txt")){throw 'Stage a Dzip release first'}
$prior=Get-ScheduledTask -TaskName $ingressTask
foreach ($role in 'engine','site') {
    $name=if ($role -eq 'engine') { $engineTask } else { $siteTaskName }
    if (!(Get-ScheduledTask -TaskName $name -ErrorAction SilentlyContinue)) {
        $argsRole='-NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "'+(Join-Path $root 'ops\Start-Native.ps1')+'" -Role '+$role
        $action=New-ScheduledTaskAction -Execute $prior.Actions.Execute -Argument $argsRole -WorkingDirectory $root
        $trigger=New-ScheduledTaskTrigger -AtStartup
        $settings=New-ScheduledTaskSettingsSet -ExecutionTimeLimit ([TimeSpan]::Zero) -MultipleInstances IgnoreNew -StartWhenAvailable -RestartCount 3 -RestartInterval (New-TimeSpan -Minutes 1)
        Register-ScheduledTask -TaskName $name -Action $action -Trigger $trigger -Settings $settings -Principal $prior.Principal -Description "Dzip $role" | Out-Null
    }
    if ((Get-ScheduledTask -TaskName $name).State -ne 'Running') { Start-ScheduledTask -TaskName $name }
    Get-ScheduledTask -TaskName $name | Select-Object TaskName,State
}
