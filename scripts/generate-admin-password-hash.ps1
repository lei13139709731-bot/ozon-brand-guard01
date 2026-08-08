param(
    [string]$OutputPath = ".env.admin-hash.generated"
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 2.0

if (-not (Test-Path -LiteralPath ".\.venv\Scripts\python.exe")) {
    throw "缺少 Python 虚拟环境。请先安装项目依赖。"
}

$first = Read-Host "输入管理员密码（至少 16 位，包含大小写字母、数字和符号）" -AsSecureString
$second = Read-Host "再次输入管理员密码" -AsSecureString
$plainFirst = $null
$plainSecond = $null
$firstPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($first)
$secondPointer = [Runtime.InteropServices.Marshal]::SecureStringToBSTR($second)
try {
    $plainFirst = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($firstPointer)
    $plainSecond = [Runtime.InteropServices.Marshal]::PtrToStringBSTR($secondPointer)
    if ($plainFirst -cne $plainSecond) {
        throw "两次输入的密码不一致。"
    }
    if (
        $plainFirst.Length -lt 16 -or
        $plainFirst -cnotmatch "[A-Z]" -or
        $plainFirst -cnotmatch "[a-z]" -or
        $plainFirst -notmatch "\d" -or
        $plainFirst -notmatch "[^A-Za-z0-9]"
    ) {
        throw "密码不满足最小长度和复杂度要求。"
    }
    $hash = $plainFirst | .\.venv\Scripts\python.exe -c "import sys; from app.admin.security import hash_admin_password; print(hash_admin_password(sys.stdin.read().rstrip('\r\n')))"
    if ($LASTEXITCODE -ne 0 -or -not $hash.StartsWith("pbkdf2_sha256`$")) {
        throw "管理员密码哈希生成失败。"
    }
    [System.IO.File]::WriteAllText(
        [System.IO.Path]::GetFullPath($OutputPath),
        "ADMIN_PASSWORD_HASH=$hash`r`n",
        (New-Object System.Text.UTF8Encoding($false))
    )
}
finally {
    if ($null -ne $plainFirst) { $plainFirst = $null }
    if ($null -ne $plainSecond) { $plainSecond = $null }
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($firstPointer)
    [Runtime.InteropServices.Marshal]::ZeroFreeBSTR($secondPointer)
}
Write-Host "管理员密码哈希已写入：$OutputPath"
Write-Host "明文密码未写入文件、参数或日志。"
