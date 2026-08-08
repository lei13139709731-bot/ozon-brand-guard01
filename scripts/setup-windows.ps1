$ErrorActionPreference = "Stop"
Set-StrictMode -Version 2.0
. "$PSScriptRoot\windows-common.ps1"

if ($PSVersionTable.PSVersion -lt [Version]"5.1") {
    throw "需要 Windows PowerShell 5.1 或 PowerShell 7。"
}

$root = Get-ProjectRoot
Set-Location -LiteralPath $root
Assert-DockerAvailable

$environmentFile = Join-Path $root ".env.production"
if (-not (Test-Path -LiteralPath $environmentFile)) {
    Copy-Item -LiteralPath (Join-Path $root ".env.production.example") -Destination $environmentFile
    Write-Host "已创建 .env.production 安全模板。请先生成密钥和管理员密码哈希，再填写数据库强密码。"
    Write-Host "模板不包含真实密钥，当前不会启动服务。"
    exit 2
}

Assert-ProductionEnvironment -Path $environmentFile | Out-Null
Assert-ComposeConfiguration -EnvironmentFile $environmentFile
Write-Host "Windows 部署前置检查通过。"
