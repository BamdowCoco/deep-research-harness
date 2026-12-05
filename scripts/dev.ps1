<#
.SYNOPSIS
    一键启动/停止本项目的三个本地进程：API、worker、前端 dev server。

.DESCRIPTION
    用法：
        pwsh scripts/dev.ps1 start        # 起 API(8200)、worker、前端(5173)
        pwsh scripts/dev.ps1 stop         # 停掉上面三个（按 PID 文件 + 端口兜底）
        pwsh scripts/dev.ps1 restart
        pwsh scripts/dev.ps1 status       # 看端口/PID/存活
        pwsh scripts/dev.ps1 logs api     # 实时跟某个服务的输出（Ctrl+C 退出）
        pwsh scripts/dev.ps1 logs         # 打印三份日志的最后几十行
        pwsh scripts/dev.ps1 start -WithDb  # 顺带 docker compose 起 MySQL

    设计要点：
    - 每个服务一个进程，PID 写进 .dev/pids.json，日志在 .dev/logs/；
    - 停止时先按 PID 杀进程树（uvicorn 会派生子进程），再按端口兜底清理孤儿；
    - 端口已被占用就跳过启动，避免重复起一份把端口抢坏。

.NOTES
    仅本机开发用；生产请用进程管理器（systemd / NSSM / 容器编排）。
#>
param(
    [ValidateSet('start', 'stop', 'restart', 'status', 'logs')]
    [string]$Command = 'start',
    [ValidateSet('all', 'api', 'worker', 'web')]
    [string]$Name = 'all',
    [int]$Tail = 40,
    [switch]$WithDb
)

$ErrorActionPreference = 'Stop'
$Repo = Split-Path -Parent $PSScriptRoot
$StateDir = Join-Path $Repo '.dev'
$LogDir = Join-Path $StateDir 'logs'
$PidFile = Join-Path $StateDir 'pids.json'

$Services = @(
    @{ Name = 'api';    Port = 8200; Exe = 'uv';   Args = @('run', 'uvicorn', 'app.main:app', '--host', '127.0.0.1', '--port', '8200', '--log-level', 'warning'); Dir = $Repo },
    @{ Name = 'worker'; Port = $null; Exe = 'uv';  Args = @('run', 'python', '-m', 'app.worker.main'); Dir = $Repo },
    @{ Name = 'web';    Port = 5173; Exe = 'node'; Args = @((Join-Path $Repo 'web/node_modules/vite/bin/vite.js'), '--host', '127.0.0.1', '--port', '5173'); Dir = (Join-Path $Repo 'web') }
)

function Initialize-State {
    foreach ($dir in @($StateDir, $LogDir)) {
        if (-not (Test-Path $dir)) { New-Item -ItemType Directory -Path $dir | Out-Null }
    }
}

function Read-Pids {
    if (-not (Test-Path $PidFile)) { return @{} }
    try {
        $raw = Get-Content $PidFile -Raw -Encoding utf8
        if ([string]::IsNullOrWhiteSpace($raw)) { return @{} }
        $obj = $raw | ConvertFrom-Json
        $map = @{}
        foreach ($prop in $obj.PSObject.Properties) { $map[$prop.Name] = [int]$prop.Value }
        return $map
    } catch {
        Write-Warning "PID 文件损坏，按空处理：$PidFile"
        return @{}
    }
}

function Write-Pids([hashtable]$map) {
    Initialize-State
    $map | ConvertTo-Json | Set-Content -Path $PidFile -Encoding utf8
}

function Test-Port([int]$port) {
    if ($null -eq $port) { return $false }
    $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue
    return [bool]$conn
}

function Get-PortOwner([int]$port) {
    $conn = Get-NetTCPConnection -LocalPort $port -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($conn) { return [int]$conn.OwningProcess }
    return $null
}

function Test-Alive([int]$processId) {
    return [bool](Get-Process -Id $processId -ErrorAction SilentlyContinue)
}

function Start-Service($svc, [hashtable]$pids) {
    $name = $svc.Name
    if ($svc.Port -and (Test-Port $svc.Port)) {
        $owner = Get-PortOwner $svc.Port
        Write-Host ("  {0,-7} 已在运行（端口 {1} 被 PID {2} 占用），跳过" -f $name, $svc.Port, $owner) -ForegroundColor Yellow
        return
    }
    $exe = Get-Command $svc.Exe -ErrorAction SilentlyContinue
    if (-not $exe) {
        throw "找不到可执行文件 $($svc.Exe)；API/worker 需要 uv，前端需要 node"
    }
    $outLog = Join-Path $LogDir "$name.out.log"
    $errLog = Join-Path $LogDir "$name.err.log"
    # Start-Process 的重定向会截断已有文件；先把它挪成 .prev.log，保留上一次的现场
    foreach ($logPath in @($outLog, $errLog)) {
        if (Test-Path $logPath) { Move-Item -Path $logPath -Destination "$logPath.prev" -Force }
    }
    $proc = Start-Process -FilePath $exe.Source -ArgumentList $svc.Args -WorkingDirectory $svc.Dir `
        -RedirectStandardOutput $outLog -RedirectStandardError $errLog -PassThru -WindowStyle Hidden
    $pids[$name] = $proc.Id
    Write-Host ("  {0,-7} 已启动 PID {1}（日志 {2}）" -f $name, $proc.Id, $outLog) -ForegroundColor Green
}

function Invoke-TaskKill([int]$processId) {
    # taskkill 失败（进程已退出 / 权限不足 / 子进程仍在收尾）属正常情况：
    # 先临时放宽容错，否则 native stderr 会把整个 stop 流程打断
    $previous = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try {
        $null = taskkill /PID $processId /T /F 2>&1
    } catch {
        # 忽略：下面按端口兜底还会再试一次
    } finally {
        $ErrorActionPreference = $previous
    }
}

function Stop-ByPid([int]$processId, [string]$name) {
    if (-not (Test-Alive $processId)) { return }
    # /T 连同子进程一起结束：uv 会派生 python，uvicorn 也可能再起 reload 子进程
    Invoke-TaskKill $processId
    if (Test-Alive $processId) {
        Write-Host ("  {0,-7} 停止 PID {1} 时被拒绝，交给端口兜底" -f $name, $processId) -ForegroundColor Yellow
    } else {
        Write-Host ("  {0,-7} 已停止 PID {1}" -f $name, $processId) -ForegroundColor Green
    }
}

function Stop-ByPort([int]$port, [string]$name) {
    if (-not (Test-Port $port)) { return }
    $owner = Get-PortOwner $port
    if ($owner) {
        Invoke-TaskKill $owner
        Write-Host ("  {0,-7} 端口 {1} 仍被 PID {2} 占用，已清理" -f $name, $port, $owner) -ForegroundColor Yellow
    }
}

function Invoke-Start {
    Initialize-State
    $pids = Read-Pids
    Write-Host '启动本地服务：'
    if ($WithDb) {
        & docker compose -f (Join-Path $Repo 'docker-compose.yml') up -d mysql | Out-Null
        Write-Host '  mysql   已由 docker compose 启动' -ForegroundColor Green
    }
    foreach ($svc in $Services) { Start-Service $svc $pids }
    Write-Pids $pids
    Write-Host ''
    Write-Host '等待 API 就绪…'
    for ($i = 0; $i -lt 20; $i++) {
        if (Test-Port 8200) { break }
        Start-Sleep -Milliseconds 500
    }
    Write-Host '  前端 http://127.0.0.1:5173   API http://127.0.0.1:8200/api/v1/health'
}

function Invoke-Stop {
    $pids = Read-Pids
    Write-Host '停止本地服务：'
    foreach ($svc in $Services) {
        $name = $svc.Name
        if ($pids.ContainsKey($name)) { Stop-ByPid $pids[$name] $name }
    }
    # PID 文件可能过期（手工杀过/重启过机器），再按端口兜底一次
    foreach ($svc in $Services) {
        if ($svc.Port) { Stop-ByPort $svc.Port $svc.Name }
    }
    Write-Pids @{}
    Write-Host '  已全部停止（MySQL 容器未动，需要就 docker compose stop mysql）'
}

function Get-LogPaths([string]$serviceName) {
    return @(
        (Join-Path $LogDir "$serviceName.out.log"),
        (Join-Path $LogDir "$serviceName.err.log")
    ) | Where-Object { Test-Path $_ }
}

function Invoke-Logs([string]$serviceName) {
    if (-not (Test-Path $LogDir)) {
        Write-Host '还没有日志：先用 dev.ps1 start 起服务' -ForegroundColor Yellow
        return
    }

    if ($serviceName -ne 'all') {
        $paths = Get-LogPaths $serviceName
        if (-not $paths) { Write-Host "没有找到 $serviceName 的日志" -ForegroundColor Yellow; return }
        Write-Host "跟随 $serviceName 的输出（Ctrl+C 退出）" -ForegroundColor DarkGray
        # 多个文件时 Get-Content 会自动加文件名前缀，stdout/stderr 一眼能分开
        Get-Content -Path $paths -Wait -Tail $Tail
        return
    }

    foreach ($svc in $Services) {
        $paths = Get-LogPaths $svc.Name
        Write-Host ''
        Write-Host ("=== {0} ===" -f $svc.Name) -ForegroundColor Cyan
        if (-not $paths) { Write-Host '  （无日志）' -ForegroundColor DarkGray; continue }
        foreach ($path in $paths) {
            Write-Host ("--- {0} ---" -f (Split-Path $path -Leaf)) -ForegroundColor DarkGray
            Get-Content -Path $path -Tail $Tail -ErrorAction SilentlyContinue
        }
    }
    Write-Host ''
    Write-Host '想实时跟某一个：pwsh scripts/dev.ps1 logs api|worker|web（Ctrl+C 退出）' -ForegroundColor DarkGray
}

function Invoke-Status {
    $pids = Read-Pids
    Write-Host ("{0,-8}{1,-8}{2,-8}{3}" -f '服务', '端口', 'PID', '状态')
    foreach ($svc in $Services) {
        $pidText = if ($pids.ContainsKey($svc.Name)) { $pids[$svc.Name] } else { '-' }
        $alive = $pids.ContainsKey($svc.Name) -and (Test-Alive $pids[$svc.Name])
        $portText = if ($svc.Port) { $svc.Port } else { '-' }
        $state = if ($alive) { '运行中' } elseif ($svc.Port -and (Test-Port $svc.Port)) { '端口被别的进程占用' } else { '未运行' }
        Write-Host ("{0,-8}{1,-8}{2,-8}{3}" -f $svc.Name, $portText, $pidText, $state)
    }
    if (Test-Port 3320) { Write-Host 'mysql    3320    容器' -ForegroundColor DarkGray }
}

switch ($Command) {
    'start'   { Invoke-Start }
    'stop'    { Invoke-Stop }
    'restart' { Invoke-Stop; Invoke-Start }
    'status'  { Invoke-Status }
    'logs'    { Invoke-Logs $Name }
}