param(
    [switch]$NoBrowser
)

$ErrorActionPreference = "Stop"

$root = Split-Path -Parent $PSScriptRoot
$hostName = "127.0.0.1"

function Test-StudioPort {
    # 保留端口段里的端口不会回 RST，同步 Connect 会挂住十几秒；这里限时 400ms 探活
    $client = New-Object System.Net.Sockets.TcpClient
    try {
        $iar = $client.BeginConnect($hostName, $port, $null, $null)
        if (-not $iar.AsyncWaitHandle.WaitOne(400)) { return $false }
        $client.EndConnect($iar)
        return $true
    } catch {
        return $false
    } finally {
        $client.Dispose()
    }
}

function Test-StudioApi {
    # Studio 专属探针：/api/pipeline/runs 是只读、无认证接口，契约固定返回 { ok: true, runs: [...] }
    try {
        $resp = Invoke-WebRequest -Uri "$url/api/pipeline/runs?limit=1" -UseBasicParsing -TimeoutSec 3
        if ($resp.StatusCode -ne 200) { return $false }
        $doc = $resp.Content | ConvertFrom-Json
        return ($doc.ok -eq $true -and (@($doc.PSObject.Properties.Name) -contains "runs"))
    } catch {
        return $false
    }
}

function Stop-StudioLaunch {
    param([string]$Message)
    # 快捷方式以 -WindowStyle Hidden 运行，没有控制台；非无人值守时用对话框保证提示可见
    if (-not $NoBrowser) {
        try {
            Add-Type -AssemblyName System.Windows.Forms
            [System.Windows.Forms.MessageBox]::Show($Message, "短剧 Studio 启动失败", "OK", "Error") | Out-Null
        } catch {
        }
    }
    throw $Message
}

# python 提前定位：端口选口（studio_port.py）与 .env.local 同步（studio_server.py）都以子进程调用它
$python = (Get-Command py.exe -ErrorAction SilentlyContinue).Source
if (-not $python) {
    $python = (Get-Command python.exe -ErrorAction SilentlyContinue).Source
}
if (-not $python -or $python -like "*WindowsApps*") {
    if (Test-Path "$env:LOCALAPPDATA\Programs\Python\Python315\python.exe") {
        $python = "$env:LOCALAPPDATA\Programs\Python\Python315\python.exe"
    } elseif (Test-Path "C:\Program Files\python\python.exe") {
        $python = "C:\Program Files\python\python.exe"
    }
}
if (-not $python) {
    throw "Python was not found. Install Python or add python.exe to PATH."
}

function Select-StudioPort {
    # 经 studio_port.py 动态选口（netsh 排除段 + 真实 bind 双闸，契约 C-PORT-PICK@1）：
    # stdout 仅一行纯数字端口、选中 exit 0；全不可用 exit 1 且无 stdout。
    # PS5.1 在 EAP=Stop 下会把外部命令的 stderr 重定向升级为终止异常，这里临时降级 EAP 绕开。
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        $out = @(& $python (Join-Path $root "scripts\studio_port.py") --preferred "8088,8199,36215" --host $hostName)
    } finally {
        $ErrorActionPreference = $prevEap
    }
    if ($LASTEXITCODE -ne 0 -or $out.Count -eq 0) { return $null }
    $line = ([string]$out[-1]).Trim()
    if ($line -notmatch '^\d{1,5}$') { return $null }
    $picked = [int]$line
    if ($picked -lt 1 -or $picked -gt 65535) { return $null }
    return $picked
}

# R4: 端口不再写死——每次启动动态选取，对 Windows 保留段（Hyper-V/WSL 圈占且会漂移）免疫
$port = Select-StudioPort
if (-not $port) {
    Stop-StudioLaunch ("无法自动选取可用端口：偏好端口 8088、8199 及补扫段 8200-8399 全部不可用。`n通常是 Windows 保留端口段（Hyper-V/WSL 动态圈占）覆盖了这些端口。`n查看保留段：netsh interface ipv4 show excludedportrange protocol=tcp`n临时恢复：以管理员身份执行 net stop winnat 与 net start winnat 后重试。`n本次未启动服务，也未打开浏览器。")
}
$url = "http://$hostName`:$port"

$portOpen = Test-StudioPort
if ($portOpen -and -not (Test-StudioApi)) {
    Stop-StudioLaunch ("端口 {0} 已被其他程序占用，但响应不是短剧 Studio（/api/pipeline/runs 未返回 Studio 契约）。`n请先释放 {0}，或重新运行启动脚本（会自动跳过被占用端口另选可用端口）。`n本次未启动服务，也未打开浏览器。" -f $port)
}

if (-not $portOpen) {
    $server = Join-Path $root "scripts\studio_server.py"
    $tmpDir = Join-Path $root ".tmp"
    if (-not (Test-Path $tmpDir)) { New-Item -ItemType Directory -Path $tmpDir | Out-Null }
    $stdout = Join-Path $tmpDir "studio.log"
    $stderr = Join-Path $tmpDir "studio.err.log"
    $arguments = '"{0}" --project "{1}" --port {2}' -f $server, $root, $port
    Start-Process -FilePath $python `
        -ArgumentList $arguments `
        -WorkingDirectory $root `
        -WindowStyle Hidden `
        -RedirectStandardOutput $stdout `
        -RedirectStandardError $stderr | Out-Null

    for ($i = 0; $i -lt 40; $i++) {
        Start-Sleep -Milliseconds 250
        if (Test-StudioPort) { break }
    }
}

if (-not (Test-StudioPort)) {
    # 快捷方式以 -WindowStyle Hidden 运行，直接 throw 只会静默退出，必须走弹窗
    $errFile = Join-Path $root ".tmp\studio.err.log"
    $detail = ""
    try {
        if (Test-Path $errFile) { $detail = (Get-Content $errFile -Tail 8 -Encoding UTF8) -join "`n" }
    } catch {
    }
    Stop-StudioLaunch ("Studio 未能在 {0} 启动。`n若 studio.err.log 里出现 OSError [WinError 10013]，说明该端口在选口后被 Windows 保留段重新圈占（保留段会漂移）：请以管理员身份执行 net stop winnat 与 net start winnat 后重试，或重新运行启动脚本自动另选端口。`n另请留意 studio.log：服务自身 bind 失败时会自动降级换端口，并在日志中打印新地址。`n`n--- studio.err.log（末尾）---`n{1}" -f $url, $detail)
}

# R4: 启动探活通过后，把实际端口同步进 frontend/.env.local 的 STUDIO_API_TARGET（vite 5 会自动重启代理）
$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
try {
    & $python (Join-Path $root "scripts\studio_server.py") --sync-env-port $port | Out-Null
    $syncExit = $LASTEXITCODE
} finally {
    $ErrorActionPreference = $prevEap
}
if ($syncExit -ne 0) {
    Stop-StudioLaunch ("Studio 已在 {0} 运行，但同步 frontend/.env.local 的 STUDIO_API_TARGET 失败（exit {1}）。`n请手动把 frontend/.env.local 中的 STUDIO_API_TARGET 更新为 http://{2}:{0}，保存后刷新浏览器即可。" -f $port, $syncExit, $hostName)
}

if (-not $NoBrowser) {
    Start-Process $url
}
