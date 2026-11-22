# Start the durable job worker.
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root
& (Join-Path $PSScriptRoot "python.ps1") -m server.worker --poll 1.0
exit $LASTEXITCODE
