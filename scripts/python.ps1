# Runs the project Python from a stable interpreter outside the repository.
#
# On this Windows host a Python launcher located inside the checkout can hit a
# SQLite file-write restriction: `CREATE TABLE` returns success but the schema
# stays empty.  The same interpreter started from its uv-managed install path
# writes normally.  Keep this wrapper as the single entry point for local
# backend commands; Linux/Docker can still use `python` directly.

$Root = Split-Path -Parent $PSScriptRoot
$ProjectPython = Join-Path $Root ".venv\Lib\site-packages"

$Candidates = @()
try {
    $Candidates += (& uv python find 3.13 --system 2>$null)
} catch { }
if (-not $Candidates) {
    $Candidates += (Get-Command python -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Source)
}
$Python = $Candidates | Where-Object { $_ -and (Test-Path $_) } | Select-Object -First 1
if (-not $Python) {
    throw "Python 3.13 not found. Run: uv python install 3.13"
}

$env:PYTHONPATH = "$Root;$ProjectPython"
& $Python @args
exit $LASTEXITCODE
