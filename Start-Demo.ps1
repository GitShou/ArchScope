$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
$python = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (!(Test-Path $python)) { throw "Run uv sync --frozen first." }
& $python -m archscope.web --workspace examples --repo examples/orders --config examples/orders/architecture.yaml --snapshot examples/demo/snapshot.json --mapping examples/demo/mapping.json
exit $LASTEXITCODE
