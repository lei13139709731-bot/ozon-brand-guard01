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
$values = Assert-ProductionEnvironment -Path $resolvedEnvironment
Assert-ComposeConfiguration -EnvironmentFile $resolvedEnvironment

$port = 8000
if ($values.ContainsKey("APP_PORT") -and $values["APP_PORT"] -match "^\d+$") {
    $port = [int]$values["APP_PORT"]
}
Assert-PortAvailable -Port $port

Invoke-SafeCompose -EnvironmentFile $resolvedEnvironment -Arguments @("up", "--detach", "--build")

$databaseDeadline = [DateTime]::UtcNow.AddSeconds(120)
do {
    & docker compose --env-file $resolvedEnvironment exec -T postgres pg_isready 2>$null | Out-Null
    if ($LASTEXITCODE -eq 0) {
        break
    }
    Start-Sleep -Seconds 2
} while ([DateTime]::UtcNow -lt $databaseDeadline)
if ($LASTEXITCODE -ne 0) {
    throw "PostgreSQL 健康检查未通过。"
}

Wait-LocalHealth -Port $port -TimeoutSeconds 120
Write-Host "服务已安全启动：http://127.0.0.1:$port/admin"
Write-Host "真实 Ozon 网络、真实调价和远程图片下载仍保持关闭。"
