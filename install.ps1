param([string]$Python = 'python')

$ErrorActionPreference = 'Stop'
Set-Location -LiteralPath $PSScriptRoot
$env:UV_CACHE_DIR = Join-Path $PSScriptRoot '.uv-cache'
uv venv --allow-existing --python $Python .venv
if ($LASTEXITCODE) { exit $LASTEXITCODE }
uv pip install --python .venv/Scripts/python.exe -r requirements.txt
exit $LASTEXITCODE
