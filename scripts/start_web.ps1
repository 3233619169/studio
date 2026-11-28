# Start the FastAPI backend from a stable interpreter.
param(
    [switch]$Reload
)
$Root = Split-Path -Parent $PSScriptRoot
Set-Location $Root

$hostAddress = if ($env:STUDIO_HOST) { $env:STUDIO_HOST } else { "127.0.0.1" }
$port = if ($env:STUDIO_PORT) { $env:STUDIO_PORT } else { "1661" }
$uvicornArgs = @("-m", "uvicorn", "server.app:app", "--host", $hostAddress, "--port", $port)
$DevModeFile = Join-Path $Root ".studio\dev-reload.mode"
if ($Reload) {
    # 开发热重载：重启端点不退出进程，而是触发一次 reloader 重启（见 system.py）。
    # 同时落一个模式标记：子进程环境变量不可靠时，端点仍能识别 dev 模式。
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $DevModeFile) | Out-Null
    Set-Content -LiteralPath $DevModeFile -Value "1" -Encoding ASCII
    $env:STUDIO_DEV_RELOAD = "1"
    $uvicornArgs += "--reload"
    $uvicornArgs += "--reload-include"
    $uvicornArgs += "*.trigger"
} else {
    Remove-Item -LiteralPath $DevModeFile -Force -ErrorAction SilentlyContinue
}

Write-Host "API  http://${hostAddress}:${port}$(if ($Reload) { '  [dev reload]' } else { '' })"
$exitCode = 0
while ($true) {
    & (Join-Path $PSScriptRoot "python.ps1") @uvicornArgs
    $exitCode = $LASTEXITCODE
    if ($exitCode -eq 75) {
        Write-Host "API restart requested; starting a new process..."
        Start-Sleep -Seconds 1
        continue
    }
    break
}
exit $exitCode
