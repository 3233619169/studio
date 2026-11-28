# Start the local development stack: FastAPI (reload) + Vite dev server.
# The desktop shortcut runs this hidden; each service gets its own visible console.
param(
    [switch]$DryRun
)

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$StartWeb = Join-Path $PSScriptRoot "start_web.ps1"
$StartWorker = Join-Path $PSScriptRoot "start_worker.ps1"
$Frontend = Join-Path $Root "frontend"
$FrontendPort = 5173

# Keep the backend port in sync with Vite's proxy target.
$ApiTarget = "http://127.0.0.1:8088"
$EnvLocal = Join-Path $Frontend ".env.local"
if (Test-Path $EnvLocal) {
    $line = Get-Content $EnvLocal |
        Where-Object { $_ -match '^\s*STUDIO_API_TARGET\s*=' } |
        Select-Object -First 1
    if ($line -and $line -match '^\s*STUDIO_API_TARGET\s*=\s*(.+?)\s*$') {
        $ApiTarget = $Matches[1].Trim('"').Trim("'")
    }
}
$ApiUri = [Uri]$ApiTarget
$ApiHost = if ($ApiUri.Host) { $ApiUri.Host } else { "127.0.0.1" }
$ApiPort = if ($ApiUri.Port -gt 0) { $ApiUri.Port } else { 8088 }

function Test-Port([int]$Port) {
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $client.Connect("127.0.0.1", $Port)
        return $true
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}

# server.worker has no TCP port to probe; identify it by command line so that
# re-running start_dev.ps1 never spawns a second worker on the same ledger.
function Test-WorkerAlive {
    try {
        $workers = @(Get-CimInstance Win32_Process |
            Where-Object { $_.CommandLine -match "server\.worker" })
        return $workers.Count -gt 0
    } catch {
        return $false
    }
}

function Start-DevWindow([string]$Title, [string]$Command, [string]$WorkDir) {
    if ($DryRun) {
        Write-Host "[$Title] $Command"
        return
    }
    # Encode the child command as UTF-16LE so paths with spaces/quotes survive intact.
    $ChildScript = "`$Host.UI.RawUI.WindowTitle = '$Title'; $Command"
    $Encoded = [Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($ChildScript))
    $ArgLine = "-NoExit -NoProfile -ExecutionPolicy Bypass -EncodedCommand $Encoded"
    Start-Process -FilePath "powershell.exe" -WorkingDirectory $WorkDir -ArgumentList $ArgLine | Out-Null
}

$BackendRunning = Test-Port $ApiPort
$FrontendRunning = Test-Port $FrontendPort
$WorkerRunning = Test-WorkerAlive

$BackendCommand = "`$env:STUDIO_PORT='$ApiPort'; `$env:STUDIO_HOST='$ApiHost'; & '$StartWeb' -Reload"
$FrontendCommand = "if (Get-Command pnpm -ErrorAction SilentlyContinue) { pnpm dev } else { corepack pnpm dev }"
$WorkerCommand = "& '$StartWorker'"

if (-not $BackendRunning) {
    Start-DevWindow "Studio API" $BackendCommand $Root
}

if (-not $FrontendRunning) {
    Start-DevWindow "Studio Frontend" $FrontendCommand $Frontend
}

# Enqueued jobs are executed by a separate worker process; without it every
# task would stay queued forever.
if (-not $WorkerRunning) {
    Start-DevWindow "Studio Worker" $WorkerCommand $Root
}

if ($DryRun) {
    Write-Host "API target: $ApiTarget"
    Write-Host "Backend running: $BackendRunning; frontend running: $FrontendRunning; worker running: $WorkerRunning"
    Write-Host "[Studio API] $BackendCommand"
    Write-Host "[Studio Frontend] $FrontendCommand"
    Write-Host "[Studio Worker] $WorkerCommand"
    exit 0
}

# Wait for Vite to answer before opening the browser; existing frontend opens immediately.
for ($i = 0; $i -lt 30; $i++) {
    if (Test-Port $FrontendPort) { break }
    Start-Sleep -Seconds 1
}
Start-Process "http://127.0.0.1:$FrontendPort"
