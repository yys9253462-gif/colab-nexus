# 星穹算力台（colab-nexus）Windows PowerShell 一键启动脚本（兼容 PowerShell 5.1）
param(
    [switch]$BuildFrontend,
    [string]$HostAddr = "",
    [int]$Port = 0,
    [string]$Mode = ""
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false)
$env:PYTHONUTF8 = "1"
$env:PYTHONIOENCODING = "utf-8"

$RepoRoot = (Resolve-Path (Join-Path $PSScriptRoot "..")).Path
Set-Location $RepoRoot

Write-Host "[星穹算力台] 仓库目录：$RepoRoot" -ForegroundColor Cyan

# 若存在本地 .env 文件，加载其中非注释的环境变量（不覆盖已显式设置的环境变量）
$EnvFile = Join-Path $RepoRoot ".env"
if (Test-Path $EnvFile) {
    Write-Host "[星穹算力台] 正在加载本地 .env 配置..." -ForegroundColor Cyan
    Get-Content $EnvFile -Encoding UTF8 | ForEach-Object {
        $Line = $_.Trim()
        if ($Line -and (-not $Line.StartsWith("#")) -and $Line.Contains("=")) {
            $Parts = $Line.Split("=", 2)
            $Key = $Parts[0].Trim()
            $Val = $Parts[1].Trim().Trim('"').Trim("'")
            if ($Key -and (-not (Test-Path "Env:$Key"))) {
                Set-Item -Path "Env:$Key" -Value $Val
            }
        }
    }
}

if ($HostAddr) { $env:COLAB_NEXUS_HOST = $HostAddr }
if ($Port -gt 0) { $env:COLAB_NEXUS_PORT = "$Port" }
if ($Mode) { $env:COLAB_NEXUS_MODE = $Mode }

$ListenHost = if ($env:COLAB_NEXUS_HOST) { $env:COLAB_NEXUS_HOST } else { "127.0.0.1" }
$ListenPort = if ($env:COLAB_NEXUS_PORT) { $env:COLAB_NEXUS_PORT } else { "8765" }

# 自动准备 Python 虚拟环境与依赖
$VenvPython = Join-Path $RepoRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $VenvPython)) {
    Write-Host "[星穹算力台] 未检测到虚拟环境，正在初始化 .venv..." -ForegroundColor Yellow
    $UvCmd = Get-Command uv -ErrorAction SilentlyContinue
    if ($UvCmd) {
        & uv venv .venv
        if ($LASTEXITCODE -ne 0) { throw "使用 uv 创建虚拟环境失败" }
        & uv pip install --python $VenvPython -e ".[dev]"
        if ($LASTEXITCODE -ne 0) { throw "使用 uv 安装依赖失败" }
    } else {
        & python -m venv .venv
        if ($LASTEXITCODE -ne 0) { throw "使用 python -m venv 创建虚拟环境失败" }
        & $VenvPython -m pip install --upgrade pip
        & $VenvPython -m pip install -e ".[dev]"
        if ($LASTEXITCODE -ne 0) { throw "使用 pip 安装依赖失败" }
    }
}

# 按需构建网页前端静态产物
$FrontendDir = Join-Path $RepoRoot "frontend"
$FrontendDistIndex = Join-Path $FrontendDir "dist\index.html"
if ($BuildFrontend -or (-not (Test-Path $FrontendDistIndex))) {
    if (Test-Path (Join-Path $FrontendDir "package.json")) {
        Write-Host "[星穹算力台] 正在安装前端依赖并构建静态面板..." -ForegroundColor Cyan
        Push-Location $FrontendDir
        try {
            & npm install --no-audit --no-fund
            if ($LASTEXITCODE -ne 0) { throw "前端依赖安装失败" }
            & npm run build
            if ($LASTEXITCODE -ne 0) { throw "前端生产构建失败" }
        } finally {
            Pop-Location
        }
    } else {
        Write-Host "[星穹算力台] 提示：未发现 frontend/package.json，将以纯后端接口模式启动。" -ForegroundColor Yellow
    }
}

Write-Host "[星穹算力台] 服务即将启动：http://${ListenHost}:${ListenPort}" -ForegroundColor Green
Write-Host "[星穹算力台] 接口文档地址：http://${ListenHost}:${ListenPort}/docs" -ForegroundColor Green

& $VenvPython -m uvicorn app.main:app --app-dir (Join-Path $RepoRoot "backend") --host $ListenHost --port $ListenPort
exit $LASTEXITCODE
