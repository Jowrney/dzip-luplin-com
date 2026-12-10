[CmdletBinding()]
param([switch]$Restart,[int]$Port = 0,[switch]$DisableSol)
$ErrorActionPreference='Stop'
$root=$PSScriptRoot
$state=if ($env:DZIP_STATE) {$env:DZIP_STATE} else {Join-Path $root '.runtime'}
New-Item -ItemType Directory -Force -Path $state | Out-Null
$pidFile=Join-Path $state 'listener.json'
$scriptPath=Join-Path $root 'server.py'
if(Test-Path -LiteralPath $pidFile){
    $previous=Get-Content $pidFile -Raw | ConvertFrom-Json
    $proc=Get-CimInstance Win32_Process -Filter "ProcessId=$([int]$previous.pid)" -ErrorAction SilentlyContinue
    if($proc -and $proc.CommandLine -like "*$scriptPath*"){
        if(!$Restart){Write-Output $previous.url; return}
        Stop-Process -Id $proc.ProcessId
        Wait-Process -Id $proc.ProcessId -Timeout 10 -ErrorAction SilentlyContinue
    }
    if(!$Port){$Port=$previous.port}
}
if(!$Port -and $env:DZIP_PORT){$Port=[int]$env:DZIP_PORT}
if(!$Port){
    $Port=8766
    if([Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners().Port -contains $Port){
        $socket=[Net.Sockets.TcpListener]::new([Net.IPAddress]::Loopback,0)
        $socket.Start()
        $Port=$socket.LocalEndpoint.Port
        $socket.Stop()
    }
}
$pythonPath=if($env:DZIP_PYTHON){$env:DZIP_PYTHON}else{(Get-Command python.exe).Source}
$env:DZIP_ENABLE_SOL=if($DisableSol){'0'}else{'1'}
$env:PYTHONUTF8='1'
$proc=Start-Process -WindowStyle Hidden -FilePath $pythonPath -ArgumentList @('-B','-X','utf8',('"' + $scriptPath + '"'),'--port',$Port) -WorkingDirectory $root -PassThru -RedirectStandardOutput (Join-Path $state 'web.out') -RedirectStandardError (Join-Path $state 'web.err')
$url="http://127.0.0.1:$Port"
for($i=0;$i -lt 40;$i++){
    if($proc.HasExited){throw "Dzip process exited. See $state\web.err"}
    try{
        $h=Invoke-RestMethod "$url/health" -TimeoutSec 2
        if($h.status -eq 'ok'){
            $record=@{pid=$proc.Id;port=$Port;url=$url}
            [IO.File]::WriteAllText($pidFile,($record | ConvertTo-Json))
            Write-Output $url
            return
        }
    } catch {}
    Start-Sleep -Milliseconds 250
}
throw "Dzip health check timed out. See $state\web.err"
