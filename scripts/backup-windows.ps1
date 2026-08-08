param(
    [string]$EnvironmentFile = ".env.production",
    [string]$BackupRoot = "backups",
    [int]$RetentionDays = 0,
    [switch]$PruneOldBackups
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 2.0
. "$PSScriptRoot\windows-common.ps1"

$root = Get-ProjectRoot
Set-Location -LiteralPath $root
$resolvedEnvironment = (Resolve-Path -LiteralPath $EnvironmentFile).Path
Assert-DockerAvailable
Assert-ProductionEnvironment -Path $resolvedEnvironment | Out-Null

$stamp = [DateTime]::UtcNow.ToString("yyyyMMdd-HHmmssZ")
$safeRoot = [System.IO.Path]::GetFullPath((Join-Path $root $BackupRoot))
$backupDirectory = Join-Path $safeRoot "backup-$stamp"
if (Test-Path -LiteralPath $backupDirectory) {
    throw "备份目录已存在，拒绝覆盖。"
}
New-Item -ItemType Directory -Path $backupDirectory | Out-Null

$dumpName = "database-$stamp.dump"
$databaseBackup = Join-Path $backupDirectory $dumpName
$containerDump = "/tmp/$dumpName"
$dumpCommand = 'export PGPASSWORD="$POSTGRES_PASSWORD"; exec pg_dump --format=custom --no-owner --no-acl --username="$POSTGRES_USER" --dbname="$POSTGRES_DB" --file="' + $containerDump + '"'
try {
    Invoke-SafeCompose -EnvironmentFile $resolvedEnvironment -Arguments @("exec", "-T", "postgres", "sh", "-c", $dumpCommand)
    Invoke-SafeCompose -EnvironmentFile $resolvedEnvironment -Arguments @("cp", "postgres:$containerDump", $databaseBackup)
}
finally {
    & docker compose --env-file $resolvedEnvironment exec -T postgres rm -f $containerDump 2>$null
}
if (-not (Test-Path -LiteralPath $databaseBackup) -or (Get-Item $databaseBackup).Length -eq 0) {
    throw "数据库备份失败或文件为空。"
}

$storageCopy = Join-Path $backupDirectory "storage"
Invoke-SafeCompose -EnvironmentFile $resolvedEnvironment -Arguments @("cp", "app:/app/storage", $storageCopy)
$storageArchive = Join-Path $backupDirectory "storage-$stamp.zip"
Compress-Archive -LiteralPath $storageCopy -DestinationPath $storageArchive -CompressionLevel Optimal
Remove-Item -LiteralPath $storageCopy -Recurse -Force

$files = @($databaseBackup, $storageArchive)
$manifest = foreach ($file in $files) {
    $item = Get-Item -LiteralPath $file
    [ordered]@{
        file = $item.Name
        bytes = $item.Length
        sha256 = (Get-FileHash -LiteralPath $file -Algorithm SHA256).Hash.ToLowerInvariant()
    }
}
$manifestPath = Join-Path $backupDirectory "manifest.json"
$manifest | ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $manifestPath -Encoding UTF8

if ($PruneOldBackups -and $RetentionDays -gt 0) {
    $cutoff = [DateTime]::UtcNow.AddDays(-$RetentionDays)
    Get-ChildItem -LiteralPath $safeRoot -Directory |
        Where-Object { $_.Name -match "^backup-\d{8}-\d{6}Z$" -and $_.LastWriteTimeUtc -lt $cutoff } |
        ForEach-Object { Remove-Item -LiteralPath $_.FullName -Recurse -Force }
}

Write-Host "备份完成：$backupDirectory"
foreach ($entry in $manifest) {
    Write-Host "$($entry.file)  $($entry.bytes) bytes  SHA-256 $($entry.sha256)"
}
Write-Host ".env.production 未包含在备份中；敏感配置请由用户单独加密保管。"
