# Prepare an isolated workspace and start the API for Playwright.
#
# Each port gets its own workspace so an auth-enabled server and a
# no-auth server cannot overwrite each other's active project. The seed is a
# small slice of projects/2: enough source/plan/script/storyboard data to
# exercise every read-only screen without calling an paid model.
param(
    [int]$Port = 8099,
    [switch]$Auth
)

$ErrorActionPreference = 'Stop'
$Root = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$Work = Join-Path $Root ('.tmp\e2e\ws-' + $Port)
$Projects = Join-Path $Work 'projects'

if (Test-Path $Work) { Remove-Item -LiteralPath $Work -Recurse -Force }
New-Item -ItemType Directory -Path $Projects -Force | Out-Null

$Src = Join-Path $Root 'projects\2'
$Dst = Join-Path $Projects 'e2e'
New-Item -ItemType Directory -Path $Dst -Force | Out-Null

# Top-level truth documents and small artifact folders; skip chapters/ and
# large source archives. The asset registry is small and exercises the real gallery.
foreach ($file in @(
    'meta.json', 'drama_meta.json', 'studio_config.json',
    '01-影像基底.md', '02-人物表.md', '03-画风锁.md', '04-素材接线单.md'
)) {
    $from = Join-Path $Src $file
    if (Test-Path $from) { Copy-Item -LiteralPath $from -Destination $Dst -Force }
}
# Small, parser-friendly 3-chapter source so chapter lists stay fast and the
# E2E import flow has a deterministic upload body.
Copy-Item -LiteralPath (Join-Path $PSScriptRoot 'fixtures\novel.txt') -Destination (Join-Path $Dst '00-原著全文.txt') -Force
foreach ($dir in @('assets', 'scripts', 'prompts', 'model', 'storyboard', 'h3')) {
    $from = Join-Path $Src $dir
    if (Test-Path $from) { Copy-Item -LiteralPath $from -Destination $Dst -Recurse -Force }
}
$payload = Join-Path $Src 'deliver\payload'
if (Test-Path $payload) {
    New-Item -ItemType Directory -Path (Join-Path $Dst 'deliver') -Force | Out-Null
    Copy-Item -LiteralPath $payload -Destination (Join-Path $Dst 'deliver') -Recurse -Force
}

# The real project has 1,453 planned episodes; the UI screens we cover only
# need episode 1. Trimming the plan keeps chapter lists and picker cards fast.
$planPath = Join-Path $Src 'episode_plan.json'
if (Test-Path $planPath) {
    $plan = Get-Content -LiteralPath $planPath -Raw -Encoding utf8 | ConvertFrom-Json
    $plan.episode_count = 1
    $plan.episodes = @($plan.episodes[0])
    $plan.source_index = @($plan.source_index[0])
    $plan.source_index[0].title = '雪夜归人'
    $plan.source_index[0].chars = 1200
    $plan.source_index[0].line_count = 40
    $plan | ConvertTo-Json -Depth 20 | Set-Content -LiteralPath (Join-Path $Dst 'episode_plan.json') -Encoding utf8
}
$meta = @{ name = 'e2e'; description = 'Playwright seed project' } | ConvertTo-Json
Set-Content -LiteralPath (Join-Path $Dst 'meta.json') -Value $meta -Encoding utf8

$env:STUDIO_WORKSPACE_ROOT = $Work
$env:STUDIO_DATABASE_URL = ''
$env:STUDIO_ALLOW_EXTERNAL_PROJECTS = 'false'
$env:STUDIO_MAX_UPLOAD_MB = '50'
$env:STUDIO_SESSION_SECRET = 'e2e-session-secret-not-for-production'
$env:STUDIO_AUTH_ENABLED = if ($Auth) { 'true' } else { 'false' }
$env:STUDIO_AUTH_USERNAME = 'e2e'
$env:STUDIO_CORS_ORIGINS = "http://127.0.0.1:$Port"

if ($Auth) {
    $env:STUDIO_AUTH_PASSWORD_HASH = (& (Join-Path $Root 'scripts\python.ps1') -c "from server.security import hash_password; print(hash_password('e2e-password'))").Trim()
}

& (Join-Path $Root 'scripts\python.ps1') -m alembic upgrade head | Out-Null
& (Join-Path $Root 'scripts\python.ps1') -m uvicorn server.app:app --host 127.0.0.1 --port $Port
