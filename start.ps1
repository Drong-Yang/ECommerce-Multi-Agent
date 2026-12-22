param([switch]$Live, [switch]$WithVector, [switch]$SkipVoice, [switch]$WithMcp, [switch]$WithGateway)
$ErrorActionPreference = 'Stop'
$fusionRoot = $PSScriptRoot
if ($WithGateway) { $WithMcp = $true }
. (Join-Path $fusionRoot 'scripts\managed-processes.ps1')
$fusionBackend = Join-Path $fusionRoot 'backend'
$fusionPython = Join-Path $fusionBackend '.venv\Scripts\python.exe'
$fusionNode = (Get-Command node -ErrorAction Stop).Source
if (-not (Test-Path -LiteralPath $fusionPython)) {
    throw '先在 backend 运行 uv sync --frozen，安装 Python 3.13 依赖。'
}
& $fusionPython (Join-Path $fusionRoot 'scripts\configure_local.py')
Push-Location -LiteralPath $fusionRoot
try {
    if ($WithVector) { docker compose --profile vector up -d --wait }
    else { docker compose up -d --wait postgres }
    if ($LASTEXITCODE -ne 0) { throw '独立数据库或检索服务启动失败。' }
    $fusionVite = Join-Path $fusionRoot 'frontend-ops\node_modules\vite\bin\vite.js'
    if (-not (Test-Path -LiteralPath $fusionVite)) { throw '先在 frontend-ops 运行 npm ci。' }
    $fusionRuntime = Join-Path $fusionRoot '.runtime'
    # Text-only runs use a separate browser origin and API. RTC retains its existing ports.
    $fusionApiPort = if ($SkipVoice) { 8015 } else { 8010 }
    $fusionOpsPort = if ($SkipVoice) { 5185 } else { 5178 }
    $otherApiPort = if ($SkipVoice) { 8010 } else { 8015 }
    foreach ($listener in @(Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.LocalPort -in @($fusionApiPort,$fusionOpsPort,$otherApiPort) })) {
        $owner = Get-CimInstance Win32_Process -Filter "ProcessId=$($listener.OwningProcess)" -ErrorAction SilentlyContinue
        $ours = Test-FusionOwnedProcess $owner $fusionRoot
        if ($listener.LocalPort -eq $otherApiPort) {
            if ($ours) { throw '请先停止本项目当前运行的模式，再切换文字或语音。' }
        } elseif (-not $ours) {
            throw "端口 $($listener.LocalPort) 已被其他程序使用，未接管该服务。"
        }
    }
    $fusionServices = @()
    if ($WithMcp) { $fusionServices += @{name='knowledge';port=9115} }
    if ($WithGateway) { $fusionServices += @{name='bridge';port=8115} }
    foreach ($node in $fusionServices) {
        if (Get-NetTCPConnection -State Listen -LocalPort $node.port -ErrorAction SilentlyContinue) {
            throw "端口 $($node.port) 已占用，请检查服务状态。未停止已有进程。"
        }
    }
    $fusionMcpBefore = $env:FUSION_KNOWLEDGE_MCP
    $env:FUSION_KNOWLEDGE_MCP = if ($WithMcp) { '1' } else { '0' }
    $fusionPreviousPort = $env:FUSION_PORT
    $fusionPreviousTarget = $env:FUSION_API_TARGET
    $env:FUSION_PORT = "$fusionApiPort"
    $env:FUSION_API_TARGET = "http://127.0.0.1:$fusionApiPort"
    $fusionMockBefore = $env:MOCK_MODE
    $fusionRetrievalBefore = $env:FUSION_ACTIVATE_RETRIEVAL
    $env:MOCK_MODE = if ($Live) { 'false' } else { 'true' }
    if (-not $Live) { $env:FUSION_ACTIVATE_RETRIEVAL = 'sample' }
    elseif ($WithVector -and -not $env:FUSION_ACTIVATE_RETRIEVAL) { $env:FUSION_ACTIVATE_RETRIEVAL = 'milvus' }
    $fusionPids = @()
    try {
        $fusionHealthy = $false
        try {
            $fusionHealth = Get-FusionHealth -Uri "http://127.0.0.1:$fusionApiPort/health"
            $fusionHealthy = $fusionHealth.service -eq '电商运营Agent'
        } catch {}
        if ($fusionHealthy -and ($fusionHealth.mock -ne (-not $Live))) {
            throw '服务已用另一生成模式运行。请先运行 stop.cmd，再选择是否使用 -Live 启动。'
        }
        if ($fusionHealthy -and (($fusionHealth.knowledge_transport -eq 'mcp') -ne [bool]$WithMcp)) {
            throw '检索方式已改变，请先用 stop.cmd 停止旧服务。'
        }
        foreach ($node in $fusionServices) {
            $name = $node.name
            $fusionProcess = Start-Process -FilePath $fusionPython -ArgumentList @('run_node.py',$name) -WorkingDirectory $fusionBackend -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $fusionRuntime "$name-out.log") -RedirectStandardError (Join-Path $fusionRuntime "$name-error.log")
            $fusionPids += @{name=$name;id=$fusionProcess.Id}
        }
        if (-not $fusionHealthy) {
            $fusionProcess = Start-Process -FilePath $fusionPython -ArgumentList @('run_server.py') -WorkingDirectory $fusionBackend -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $fusionRuntime 'backend-out.log') -RedirectStandardError (Join-Path $fusionRuntime 'backend-error.log')
            $fusionPids += @{name='backend';id=$fusionProcess.Id}
        }
        $fusionWebOpen = Get-NetTCPConnection -State Listen -LocalPort $fusionOpsPort -ErrorAction SilentlyContinue
        if (-not $fusionWebOpen) {
            $fusionProcess = Start-Process -FilePath $fusionNode -ArgumentList @($fusionVite,'--host','127.0.0.1','--port',"$fusionOpsPort",'--strictPort') -WorkingDirectory (Join-Path $fusionRoot 'frontend-ops') -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $fusionRuntime 'frontend-out.log') -RedirectStandardError (Join-Path $fusionRuntime 'frontend-error.log')
            $fusionPids += @{name='frontend';id=$fusionProcess.Id}
        }
        $fusionVoiceStart = Join-Path $fusionRoot 'frontend-voice\node_modules\@craco\craco\dist\bin\craco.js'
        $fusionVoiceBuild = Join-Path $fusionRoot 'frontend-voice\build'
        if (-not $SkipVoice -and ((Test-Path -LiteralPath $fusionVoiceStart) -or (Test-Path -LiteralPath $fusionVoiceBuild))) {
            if (-not (Get-NetTCPConnection -State Listen -LocalPort 5179 -ErrorAction SilentlyContinue)) {
                if (Test-Path -LiteralPath $fusionVoiceBuild) {
                    $fusionProcess = Start-Process -FilePath $fusionPython -ArgumentList @('-m','http.server','5179','--bind','127.0.0.1','--directory',$fusionVoiceBuild) -WorkingDirectory $fusionRoot -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $fusionRuntime 'voice-out.log') -RedirectStandardError (Join-Path $fusionRuntime 'voice-error.log')
                } else {
                    $env:PORT='5179';$env:BROWSER='none';$env:HOST='127.0.0.1'
                    $fusionProcess = Start-Process -FilePath $fusionNode -ArgumentList @($fusionVoiceStart,'start') -WorkingDirectory (Join-Path $fusionRoot 'frontend-voice') -WindowStyle Hidden -PassThru -RedirectStandardOutput (Join-Path $fusionRuntime 'voice-out.log') -RedirectStandardError (Join-Path $fusionRuntime 'voice-error.log')
                }
                $fusionPids += @{name='voice';id=$fusionProcess.Id}
            }
        }
    } finally {
        $env:FUSION_KNOWLEDGE_MCP=$fusionMcpBefore
        $env:MOCK_MODE=$fusionMockBefore
        $env:FUSION_PORT=$fusionPreviousPort
        $env:FUSION_API_TARGET=$fusionPreviousTarget
        $env:FUSION_ACTIVATE_RETRIEVAL=$fusionRetrievalBefore
        # Even a partial launch must leave enough ownership information to stop it.
        $fusionPidPath=Join-Path $fusionRuntime 'pids.json'
        $fusionPids += @(Read-FusionProcessRecords $fusionPidPath)
        Save-FusionProcessRecords $fusionPidPath $fusionPids
    }
    if ($WithMcp) {
        $deadline = (Get-Date).AddSeconds(90)
        $checks = @(@{port=$fusionApiPort;service='电商运营Agent'})
        foreach ($node in $fusionServices) { $checks += @{port=$node.port;service="fusion-$($node.name)"} }
        foreach ($check in $checks) {
            $uri = "http://127.0.0.1:$($check.port)/health"
            do {
                $health = $null
                try { $health = Get-FusionHealth -Uri $uri -TimeoutSec 4 } catch {}
                if ($health.service -eq $check.service -and $health.status -eq 'healthy') { break }
                Start-Sleep -Milliseconds 500
            } while ((Get-Date) -lt $deadline)
            if ($health.service -ne $check.service -or $health.status -ne 'healthy') {
                throw "健康检查失败 $uri 请查看 .runtime 日志，使用 stop.cmd 清理本次启动的服务。"
            }
            Write-Output "$($check.service) $uri"
        }
    }
    Write-Output "工作台 http://127.0.0.1:$fusionOpsPort  API http://127.0.0.1:$fusionApiPort/docs"
} finally { Pop-Location }
