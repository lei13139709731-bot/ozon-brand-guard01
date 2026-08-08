Set-StrictMode -Version 2.0

function Get-ProjectRoot {
    return (Split-Path -Parent $PSScriptRoot)
}

function Read-EnvironmentFile {
    param([Parameter(Mandatory = $true)][string]$Path)

    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
        throw "缺少环境文件：$Path"
    }
    $values = @{}
    foreach ($line in Get-Content -LiteralPath $Path -Encoding UTF8) {
        $trimmed = $line.Trim()
        if (-not $trimmed -or $trimmed.StartsWith("#")) {
            continue
        }
        $separator = $trimmed.IndexOf("=")
        if ($separator -lt 1) {
            throw "环境文件包含无效行。请检查键值格式。"
        }
        $key = $trimmed.Substring(0, $separator).Trim()
        $value = $trimmed.Substring($separator + 1).Trim()
        $values[$key] = $value
    }
    return $values
}

function Assert-ProductionEnvironment {
    param([Parameter(Mandatory = $true)][string]$Path)

    $values = Read-EnvironmentFile -Path $Path
    $required = @(
        "SECRET_KEY",
        "ADMIN_API_TOKEN",
        "ADMIN_PASSWORD_HASH",
        "POSTGRES_PASSWORD",
        "DATABASE_URL"
    )
    foreach ($key in $required) {
        if (-not $values.ContainsKey($key) -or [string]::IsNullOrWhiteSpace($values[$key])) {
            throw "生产环境变量 $key 未设置。"
        }
    }
    if ($values["SECRET_KEY"].Length -lt 32) {
        throw "SECRET_KEY 至少需要 32 个字符。"
    }
    if ($values["ADMIN_API_TOKEN"].Length -lt 24) {
        throw "ADMIN_API_TOKEN 至少需要 24 个字符。"
    }
    if (-not $values["ADMIN_PASSWORD_HASH"].StartsWith("pbkdf2_sha256`$")) {
        throw "ADMIN_PASSWORD_HASH 不是受支持的 PBKDF2 哈希。"
    }
    if ($values["POSTGRES_PASSWORD"].Length -lt 16 -or $values["POSTGRES_PASSWORD"] -match "change-me") {
        throw "POSTGRES_PASSWORD 必须是至少 16 字符的独立强密码。"
    }
    if (-not $values["DATABASE_URL"].StartsWith("postgresql+asyncpg://")) {
        throw "生产 DATABASE_URL 必须使用 postgresql+asyncpg。"
    }

    $safeValues = @{
        "APP_ENV" = "production"
        "DEBUG" = "false"
        "OZON_API_ENABLED" = "false"
        "OZON_ALLOW_REAL_NETWORK" = "false"
        "OZON_READ_ONLY_MODE" = "true"
        "OZON_LIVE_MODE" = "false"
        "REPRICING_DRY_RUN" = "true"
        "REMOTE_IMAGE_DOWNLOAD_ENABLED" = "false"
        "ADMIN_SESSION_SECURE_COOKIE" = "true"
        "ADMIN_SESSION_HTTPONLY" = "true"
    }
    foreach ($key in $safeValues.Keys) {
        if (-not $values.ContainsKey($key) -or $values[$key].ToLowerInvariant() -ne $safeValues[$key]) {
            throw "安全开关 $key 必须保持为 $($safeValues[$key])。"
        }
    }
    if ($values.ContainsKey("FORWARDED_ALLOW_IPS") -and $values["FORWARDED_ALLOW_IPS"] -eq "*") {
        throw "FORWARDED_ALLOW_IPS 不得无条件信任全部代理。"
    }
    return $values
}

function Assert-DockerAvailable {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
        throw "未找到 Docker CLI。请安装并启动 Docker Desktop。"
    }
    & docker info --format "{{.ServerVersion}}" 2>$null | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "Docker 引擎未运行。请启动 Docker Desktop 后重试。"
    }
    & docker compose version | Out-Null
    if ($LASTEXITCODE -ne 0) {
        throw "docker compose v2 不可用。请更新 Docker Desktop。"
    }
}

function Invoke-SafeCompose {
    param(
        [Parameter(Mandatory = $true)][string]$EnvironmentFile,
        [Parameter(Mandatory = $true)][string[]]$Arguments
    )

    & docker compose --env-file $EnvironmentFile @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "docker compose 命令执行失败。"
    }
}

function Assert-ComposeConfiguration {
    param([Parameter(Mandatory = $true)][string]$EnvironmentFile)

    Invoke-SafeCompose -EnvironmentFile $EnvironmentFile -Arguments @("config", "--quiet")
}

function Assert-PortAvailable {
    param([Parameter(Mandatory = $true)][int]$Port)

    $listeners = [System.Net.NetworkInformation.IPGlobalProperties]::GetIPGlobalProperties().GetActiveTcpListeners()
    if ($listeners | Where-Object { $_.Port -eq $Port }) {
        throw "本机端口 $Port 已被占用。请修改 APP_PORT 或停止占用程序。"
    }
}

function Wait-LocalHealth {
    param(
        [int]$Port = 8000,
        [int]$TimeoutSeconds = 120
    )

    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
    $uri = "http://127.0.0.1:$Port/health/ready"
    while ([DateTime]::UtcNow -lt $deadline) {
        try {
            $response = Invoke-WebRequest -Uri $uri -UseBasicParsing -TimeoutSec 5
            if ($response.StatusCode -eq 200) {
                return
            }
        }
        catch {
            Start-Sleep -Seconds 2
        }
    }
    throw "应用健康检查在 $TimeoutSeconds 秒内未通过。请查看 docker compose logs app。"
}
