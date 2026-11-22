# Start the FastAPI backend from a stable interpreter.
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$hostAddress = if ($env:STUDIO_HOST) { $env:STUDIO_HOST } else { "127.0.0.1" }
$port = if ($env:STUDIO_PORT) { $env:STUDIO_PORT } else { "8088" }

Write-Host "API  http://${hostAddress}:${port}"
& (Join-Path $PSScriptRoot "python.ps1") -m uvicorn server.app:app --host $hostAddress --port $port
exit $LASTEXITCODE
