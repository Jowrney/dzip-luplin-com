[CmdletBinding()]
param()
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'deploy-config.ps1')

$name=$env:DZIP_TUNNEL_TASK
if (-not $name -or -not $env:DZIP_LEGACY_ROOT -or -not $env:DZIP_PUBLIC_BASE) {
    throw 'Configure DZIP_TUNNEL_TASK, DZIP_LEGACY_ROOT and DZIP_PUBLIC_BASE'
}
$public=[uri]$env:DZIP_PUBLIC_BASE
if ($public.Scheme -ne 'https' -or $public.UserInfo -or $public.AbsolutePath -ne '/' -or $public.Query -or $public.Fragment) {
    throw 'Expected a public HTTPS origin'
}
$healthUrl=[uri]::new($public,'/health')
$old=(Get-Item -LiteralPath $env:DZIP_LEGACY_ROOT).FullName.TrimEnd('\')
$new=(Get-Item -LiteralPath (Join-Path $root 'runtime')).FullName.TrimEnd('\')
if ($old -eq $new -or $new.StartsWith($old+'\',[StringComparison]::OrdinalIgnoreCase) -or $old.StartsWith($new+'\',[StringComparison]::OrdinalIgnoreCase)) {
    throw 'Select separate legacy and runtime directories'
}
$task=Get-ScheduledTask -TaskName $name
if ($task.Actions.Count -ne 1 -or $task.Principal.UserId -notin @('LOCAL SERVICE','S-1-5-19','NT AUTHORITY\LOCAL SERVICE')) {
    throw 'Unexpected tunnel task or service identity'
}
$action=$task.Actions[0]
if ([IO.Path]::GetFileName($action.Execute) -ine 'cloudflared.exe') { throw 'Unexpected connector executable' }
$oldDir=Join-Path $old 'private\tunnel'
$newDir=Join-Path $new 'private\tunnel'
$oldConfig=Join-Path $oldDir 'config.yml'
$newConfig=Join-Path $newDir 'config.yml'
$oldLog=Join-Path $old 'logs\tunnel\cloudflared.log'
$newLog=Join-Path $new 'logs\tunnel\cloudflared-live.log'

# Match whole option values in either quoted paths or paths without spaces.
function Get-OptionPattern([string]$Option,[string]$Path) {
    $literal=[regex]::Escape($Path)
    return '(?i)(?<!\S)(--'+$Option+'(?:\s+|=))(?:"'+$literal+'"|'+$literal+')(?=\s|$)'
}
$configPattern=Get-OptionPattern 'config' $oldConfig
$logPattern=Get-OptionPattern 'logfile' $oldLog
if ($action.WorkingDirectory -eq $newDir -and $action.Arguments -match (Get-OptionPattern 'config' $newConfig) -and
    $action.Arguments -match (Get-OptionPattern 'logfile' $newLog) -and $action.Arguments -notmatch [regex]::Escape($old+'\')) { return }
if ($action.WorkingDirectory -ne $oldDir -or [regex]::Matches($action.Arguments,$configPattern).Count -ne 1 -or
    [regex]::Matches($action.Arguments,$logPattern).Count -ne 1) { throw 'Unexpected tunnel task configuration' }

$argsNew=[regex]::Replace($action.Arguments,$configPattern,{param($m) $m.Groups[1].Value+'"'+$newConfig+'"'})
$argsNew=[regex]::Replace($argsNew,$logPattern,{param($m) $m.Groups[1].Value+'"'+$newLog+'"'})
if ($argsNew -match [regex]::Escape($old+'\') -or -not (Test-Path -LiteralPath $newConfig -PathType Leaf)) { throw 'Tunnel settings are not ready' }
$exe=$action.Execute
if ($exe.StartsWith($old+'\',[StringComparison]::OrdinalIgnoreCase)) {
    $exe=Join-Path $new $exe.Substring($old.Length+1)
    if ((Get-FileHash -LiteralPath $exe).Hash -ne (Get-FileHash -LiteralPath $action.Execute).Hash) { throw 'Copied connector differs' }
}
try {
    $ErrorActionPreference='Continue'
    & $exe tunnel --config $newConfig ingress validate *> $null
    $validationExit=$LASTEXITCODE
} finally { $ErrorActionPreference='Stop' }
if ($validationExit -ne 0) { throw 'Tunnel configuration validation failed' }
$next=New-ScheduledTaskAction -Execute $exe -Argument $argsNew -WorkingDirectory $newDir

function Get-OwnedTunnel([string]$Config,[string]$Executable) {
    $pattern=Get-OptionPattern 'config' $Config
    Get-CimInstance Win32_Process -Filter "Name='cloudflared.exe'" | Where-Object {
        $_.ExecutablePath -eq $Executable -and $_.CommandLine -match $pattern
    }
}
function Restart-Connector([string]$From,[string]$FromExe,[string]$To,[string]$ToExe) {
    Stop-ScheduledTask -TaskName $name
    Start-Sleep -Milliseconds 400
    foreach ($running in @(Get-OwnedTunnel $From $FromExe)) { Stop-Process -Id $running.ProcessId -ErrorAction SilentlyContinue }
    Start-ScheduledTask -TaskName $name
    for ($i=0; $i -lt 35; $i++) {
        try {
            $owned=@(Get-OwnedTunnel $To $ToExe)
            $health=Invoke-RestMethod $healthUrl -MaximumRedirection 0 -TimeoutSec 3
            if ($owned.Count -eq 1 -and $health.status -eq 'ok' -and $health.skill) { return }
        } catch {}
        Start-Sleep -Milliseconds 450
    }
    throw 'Public tunnel did not become ready'
}
$watch=[Diagnostics.Stopwatch]::StartNew()
Set-ScheduledTask -TaskName $name -Action $next | Out-Null
try {
    Restart-Connector $oldConfig $action.Execute $newConfig $exe
    [ordered]@{ms=$watch.ElapsedMilliseconds;publicHealth='ok'} | ConvertTo-Json -Compress
} catch {
    Set-ScheduledTask -TaskName $name -Action $action | Out-Null
    Restart-Connector $newConfig $exe $oldConfig $action.Execute
    throw
}
