param(
    [Parameter(Mandatory = $true)][string]$DatabaseBackup,
    [string]$StorageBackup,
    [string]$EnvironmentFile = ".env.production",
    [string]$TargetDatabase = "",
    [switch]$ConfirmRestore
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 2.0
. "$PSScriptRoot\windows-common.ps1"

if (-not $ConfirmRestore) {
    throw "恢复会写入数据库。请先备份当前数据，并显式添加 -ConfirmRestore。"
}

$root = Get-ProjectRoot
Set-Location -LiteralPath $root
$resolvedEnvironment = (Resolve-Path -LiteralPath $EnvironmentFile).Path
$resolvedBackup = (Resolve-Path -LiteralPath $DatabaseBackup).Path
Assert-DockerAvailable
$values = Assert-ProductionEnvironment -Path $resolvedEnvironment
if (-not $TargetDatabase) {
    $TargetDatabase = "ozon_guard_restore_$([DateTime]::UtcNow.ToString('yyyyMMdd_HHmmss'))"
}
if ($TargetDatabase -notmatch "^[A-Za-z][A-Za-z0-9_]{0,62}$") {
    throw "目标数据库名不安全。"
}
if ($TargetDatabase -eq $values["POSTGRES_DB"]) {
    throw "默认禁止覆盖生产数据库。请恢复到新的测试数据库。"
}

$containerDump = "/tmp/restore-$([Guid]::NewGuid().ToString('N')).dump"
Invoke-SafeCompose -EnvironmentFile $resolvedEnvironment -Arguments @("cp", $resolvedBackup, "postgres:$containerDump")
$restoreCommand = 'export PGPASSWORD="$POSTGRES_PASSWORD"; if psql --username="$POSTGRES_USER" --dbname=postgres --tuples-only --command="SELECT 1 FROM pg_database WHERE datname = ''' + $TargetDatabase + '''" | grep -q 1; then echo "target exists" >&2; exit 9; fi; createdb --username="$POSTGRES_USER" "' + $TargetDatabase + '" && pg_restore --exit-on-error --no-owner --no-acl --username="$POSTGRES_USER" --dbname="' + $TargetDatabase + '" "' + $containerDump + '"'
try {
    Invoke-SafeCompose -EnvironmentFile $resolvedEnvironment -Arguments @("exec", "-T", "postgres", "sh", "-c", $restoreCommand)
}
finally {
    & docker compose --env-file $resolvedEnvironment exec -T postgres rm -f $containerDump 2>$null
}

Invoke-SafeCompose -EnvironmentFile $resolvedEnvironment -Arguments @(
    "run", "--rm", "--no-deps",
    "-e", "RESTORE_TARGET_DATABASE=$TargetDatabase",
    "app", "python", "/app/scripts/verify_restore.py"
)

if ($StorageBackup) {
    $resolvedStorage = (Resolve-Path -LiteralPath $StorageBackup).Path
    $validationRoot = Join-Path $root "work\restore-validation\$TargetDatabase"
    New-Item -ItemType Directory -Path $validationRoot -Force | Out-Null
    Expand-Archive -LiteralPath $resolvedStorage -DestinationPath $validationRoot
    Write-Host "storage 已解压到隔离验证目录：$validationRoot"
    Write-Host "脚本不会自动覆盖正式证据卷。"
}

Write-Host "恢复验证成功。目标测试数据库：$TargetDatabase"
Write-Host "生产数据库未被覆盖。请按 docs/BACKUP_RESTORE.md 完成人工核验。"
