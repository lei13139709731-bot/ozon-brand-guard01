param(
    [string]$OutputPath = ".env.secret.generated"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 2.0

$bytes = New-Object byte[] 48
$generator = [System.Security.Cryptography.RandomNumberGenerator]::Create()
try {
    $generator.GetBytes($bytes)
}
finally {
    $generator.Dispose()
}
$secret = [Convert]::ToBase64String($bytes).TrimEnd("=").Replace("+", "-").Replace("/", "_")
[System.IO.File]::WriteAllText(
    [System.IO.Path]::GetFullPath($OutputPath),
    "SECRET_KEY=$secret`r`n",
    (New-Object System.Text.UTF8Encoding($false))
)
[Array]::Clear($bytes, 0, $bytes.Length)
Write-Host "SECRET_KEY 已写入受 .gitignore 保护的文件：$OutputPath"
Write-Host "脚本不会在终端显示密钥。请安全合并到 .env.production 后删除生成文件。"
