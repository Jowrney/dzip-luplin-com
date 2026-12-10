# Shared settings for the Windows scheduled tasks. Run with the service account's environment.
if (-not $env:DZIP_DEPLOY_ROOT -or -not [IO.Path]::IsPathRooted($env:DZIP_DEPLOY_ROOT)) {
    throw 'Set DZIP_DEPLOY_ROOT to an absolute deployment folder'
}
$root = (Get-Item -LiteralPath $env:DZIP_DEPLOY_ROOT -ErrorAction Stop).FullName
if ($root -eq [IO.Path]::GetPathRoot($root)) { throw 'Select a deployment folder below the drive root' }
$engineTask = if ($env:DZIP_ENGINE_TASK) { $env:DZIP_ENGINE_TASK } else { 'Dzip-Hackathon-Engine' }
$ingressTask = if ($env:DZIP_INGRESS_TASK) { $env:DZIP_INGRESS_TASK } else { 'Dzip-Kakao-Skill' }
$siteTaskName = if ($env:DZIP_SITE_TASK) { $env:DZIP_SITE_TASK } else { 'Dzip-Site' }
$enginePort = if ($env:DZIP_PORT) { [int]$env:DZIP_PORT } else { 18766 }
$ingressPort = if ($env:DZIP_INGRESS_PORT) { [int]$env:DZIP_INGRESS_PORT } else { 8767 }
$sitePort = if ($env:DZIP_SITE_PORT) { [int]$env:DZIP_SITE_PORT } else { 18790 }
if ($sitePort -lt 1 -or $sitePort -gt 65535 -or $sitePort -in @($enginePort,$ingressPort)) { throw 'Set a distinct site port' }
$releasePathPattern = [regex]::Escape((Join-Path $root 'releases\')) + 'r[0-9]{8}T[0-9]{6}[a-f0-9]{4}\\ops\\'
