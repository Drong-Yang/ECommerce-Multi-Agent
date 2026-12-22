# Run with powershell.exe -File scripts/check_usage_ui.ps1. Requires local Playwright and Edge.
$ErrorActionPreference='Stop'
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
node -e "require.resolve('playwright')"
if ($LASTEXITCODE -ne 0) { throw 'Playwright missing. Set NODE_PATH to your local Node dependencies.' }
if (Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.LocalPort -in @(8010,8015,5178,5185,5179,9115,8115) }) {throw 'test ports already occupied'}
$settings = @'
from dotenv import dotenv_values
from sqlalchemy.engine import make_url
import json
conn=make_url(dotenv_values('backend/.env')['POSTGRES_URI'])
assert conn.port==55435 and conn.host in ('localhost','127.0.0.1')
conn=conn.set(database='commerce_fusion_test')
print(json.dumps([conn.render_as_string(hide_password=False),conn.set(drivername='postgresql+asyncpg').render_as_string(hide_password=False)]))
'@ | .\backend\.venv\Scripts\python.exe - | ConvertFrom-Json
if (-not $settings[0] -or -not $settings[1]) {throw 'no fixture'}
$env:POSTGRES_URI=$settings[0]
$env:DATABASE_URL=$settings[1]
$env:FUSION_TEST_USAGE_UI='isolated'
$env:DEEPSEEK_API_KEY='fixture-never-dispatch'
$env:DEEPSEEK_MODEL='deepseek-flash'
New-Item -ItemType Directory -Force -Path '.runtime\gateway-tests' | Out-Null
$env:FUSION_TOKEN_BUDGET='1'
$env:FUSION_KB_MODE='sample'
$env:FUSION_ACTIVATE_RETRIEVAL='sample'
$env:FUSION_KNOWLEDGE_DIR=Join-Path (Get-Location) '.runtime\gateway-smoke\snapshots'
try {
 .\start.cmd -Live -SkipVoice -WithGateway
 if($LASTEXITCODE -ne 0){throw 'startup failed'}
 node scripts/usage_ui_smoke.cjs
 if ($LASTEXITCODE -ne 0) {throw 'UI failed'}
} finally { .\stop.cmd }
