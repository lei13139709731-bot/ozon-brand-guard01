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
Invoke-SafeCompose -EnvironmentFile $resolvedEnvironment -Arguments @("down", "--remove-orphans")
Write-Host "服务已停止。数据库和 storage 命名卷均已保留。"
