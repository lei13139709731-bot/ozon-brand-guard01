param(
    [string]$EnvironmentFile = ".env.production"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 2.0
. "$PSScriptRoot\windows-common.ps1"

$root = Get-ProjectRoot
Set-Location -LiteralPath $root
$resolvedEnvironment = (Resolve-Path -LiteralPath $EnvironmentFile).Path
Assert-DockerAvailable
Assert-ProductionEnvironment -Path $resolvedEnvironment | Out-Null
Assert-ComposeConfiguration -EnvironmentFile $resolvedEnvironment

if (-not (Test-Path -LiteralPath ".\.venv\Scripts\python.exe")) {
    throw "缺少 .venv。请先按照 README 安装 Python 3.12 开发依赖。"
}

& .\.venv\Scripts\ruff.exe check .
if ($LASTEXITCODE -ne 0) { throw "Ruff 检查失败。" }
& .\.venv\Scripts\ruff.exe format --check .
if ($LASTEXITCODE -ne 0) { throw "Ruff 格式检查失败。" }
& .\.venv\Scripts\mypy.exe app
if ($LASTEXITCODE -ne 0) { throw "MyPy 检查失败。" }
& .\.venv\Scripts\pytest.exe
if ($LASTEXITCODE -ne 0) { throw "Pytest 检查失败。" }

Write-Host "本地质量门禁和 Compose 配置检查通过。"
