$ErrorActionPreference = 'Stop'
$projectRoot = Split-Path -Parent $PSScriptRoot
$runtimeHome = Join-Path $projectRoot '.runtime-home'
$logPath = Join-Path $PSScriptRoot 'server.log'
New-Item -ItemType Directory -Force -Path $runtimeHome | Out-Null
$env:HOME = $runtimeHome
$env:USERPROFILE = $runtimeHome
Set-Location $projectRoot
& 'D:\pyth\python.exe' -u -m flask --app main run --host 0.0.0.0 --port 5000 --no-reload *>> $logPath
