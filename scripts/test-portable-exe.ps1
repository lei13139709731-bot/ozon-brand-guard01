[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$ExecutablePath,
    [int]$Port = 18765,
    [int]$TimeoutSeconds = 120
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 2.0

$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root
$resolvedExecutable = (Resolve-Path -LiteralPath $ExecutablePath).Path
if (-not $resolvedExecutable.EndsWith(".exe", [System.StringComparison]::OrdinalIgnoreCase)) {
    throw "A Windows EXE is required."
}
if ($Port -lt 1024 -or $Port -gt 65535) {
    throw "The test port must be between 1024 and 65535."
}

$smokeRoot = [System.IO.Path]::GetFullPath((Join-Path $root "work\portable-smoke"))
$dataRoot = Join-Path $smokeRoot ([Guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $dataRoot -Force | Out-Null

$environmentNames = @(
    "OZON_PORTABLE_DATA_DIR",
    "OZON_PORTABLE_ADMIN_PASSWORD",
    "OZON_PORTABLE_NO_BROWSER",
    "OZON_PORTABLE_PORT",
    "OZON_ALLOW_REAL_NETWORK",
    "OZON_READ_ONLY_MODE",
    "OZON_LIVE_MODE",
    "REPRICING_DRY_RUN",
    "REMOTE_IMAGE_DOWNLOAD_ENABLED"
)
$previousEnvironment = @{}
foreach ($name in $environmentNames) {
    $previousEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, "Process")
}

$process = $null
$client = $null
try {
    $env:OZON_PORTABLE_DATA_DIR = $dataRoot
    $env:OZON_PORTABLE_ADMIN_PASSWORD = "PortableSmoke#2026"
    $env:OZON_PORTABLE_NO_BROWSER = "true"
    $env:OZON_PORTABLE_PORT = [string]$Port

    # Deliberately unsafe parent values verify that the launcher force-overrides them.
    $env:OZON_ALLOW_REAL_NETWORK = "true"
    $env:OZON_READ_ONLY_MODE = "false"
    $env:OZON_LIVE_MODE = "true"
    $env:REPRICING_DRY_RUN = "false"
    $env:REMOTE_IMAGE_DOWNLOAD_ENABLED = "true"

    $process = Start-Process -FilePath $resolvedExecutable -PassThru -WindowStyle Hidden
    $deadline = [DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
    $health = $null
    while ([DateTime]::UtcNow -lt $deadline) {
        if ($process.HasExited) {
            throw "Portable EXE exited before becoming healthy. Exit code: $($process.ExitCode)"
        }
        try {
            $health = Invoke-RestMethod `
                -Uri "http://127.0.0.1:$Port/health" `
                -TimeoutSec 3 `
                -UseBasicParsing
            if ($health.status -eq "healthy") {
                break
            }
        }
        catch {
            Start-Sleep -Milliseconds 500
        }
    }
    if ($null -eq $health -or $health.status -ne "healthy") {
        throw "Portable EXE did not become healthy within $TimeoutSeconds seconds."
    }
    if (
        $health.real_network_allowed -ne $false -or
        $health.ozon_read_only -ne $true -or
        $health.live_mode -ne $false -or
        $health.repricing_dry_run -ne $true
    ) {
        throw "Portable EXE safety defaults are incorrect."
    }

    $ready = Invoke-RestMethod `
        -Uri "http://127.0.0.1:$Port/health/ready" `
        -TimeoutSec 5 `
        -UseBasicParsing
    if ($ready.status -ne "ready" -or $ready.migration -ne "current") {
        throw "SQLite or Alembic was not initialized correctly."
    }
    $login = Invoke-WebRequest `
        -Uri "http://127.0.0.1:$Port/admin/login" `
        -TimeoutSec 5 `
        -UseBasicParsing
    if ($login.StatusCode -ne 200 -or $login.Content -notmatch 'lang="zh-CN"') {
        throw "The Chinese admin login page is unavailable."
    }

    $databasePath = Join-Path $dataRoot "ozon_brand_guard.db"
    $configPath = Join-Path $dataRoot "portable-config.json"
    if (
        -not (Test-Path -LiteralPath $databasePath -PathType Leaf) -or
        (Get-Item -LiteralPath $databasePath).Length -eq 0
    ) {
        throw "The SQLite database was not created."
    }
    $portableConfig = Get-Content -LiteralPath $configPath -Encoding UTF8 -Raw | ConvertFrom-Json
    if ($portableConfig.admin_password_hash -notlike "pbkdf2_sha256`$*") {
        throw "The admin password was not stored as a PBKDF2 hash."
    }
    if ((Get-Content -LiteralPath $configPath -Encoding UTF8 -Raw) -match "PortableSmoke#2026") {
        throw "The plaintext admin password was written to configuration."
    }

    Add-Type -AssemblyName System.Net.Http
    $client = New-Object System.Net.Http.HttpClient
    $client.DefaultRequestHeaders.Add("X-Admin-Token", [string]$portableConfig.admin_api_token)
    $productJson = @{
        offer_id = "portable-smoke-$([Guid]::NewGuid().ToString('N'))"
        sku = "portable-smoke"
        name = "Portable smoke test product"
        current_price = "100.00"
        minimum_price = "80.00"
        currency = "RUB"
        stock = 1
        monitoring_enabled = $true
        repricing_enabled = $true
    } | ConvertTo-Json
    $productContent = [System.Net.Http.StringContent]::new(
        $productJson,
        [System.Text.Encoding]::UTF8,
        "application/json"
    )
    $productResponse = $client.PostAsync(
        "http://127.0.0.1:$Port/api/products",
        $productContent
    ).GetAwaiter().GetResult()
    if ([int]$productResponse.StatusCode -ne 201) {
        throw "Portable EXE could not write a product to local SQLite."
    }
    $product = $productResponse.Content.ReadAsStringAsync().GetAwaiter().GetResult() | ConvertFrom-Json
    $applyContent = [System.Net.Http.StringContent]::new(
        '{"idempotency_key":"portable-smoke-apply"}',
        [System.Text.Encoding]::UTF8,
        "application/json"
    )
    $applyResponse = $client.PostAsync(
        "http://127.0.0.1:$Port/api/repricing/apply/$($product.id)",
        $applyContent
    ).GetAwaiter().GetResult()
    $applyBody = $applyResponse.Content.ReadAsStringAsync().GetAwaiter().GetResult()
    if ([int]$applyResponse.StatusCode -ne 403 -or $applyBody -notmatch "LIVE_REPRICING_NOT_AVAILABLE") {
        throw "The live repricing apply API did not remain fail-closed."
    }

    Write-Host "Portable EXE smoke test passed."
    Write-Host "SQLite, Alembic, health, Chinese admin UI, and repricing fail-closed checks passed."
}
finally {
    if ($null -ne $client) {
        $client.Dispose()
    }
    if ($null -ne $process -and -not $process.HasExited) {
        Stop-Process -Id $process.Id -Force
        $process.WaitForExit()
    }
    foreach ($name in $environmentNames) {
        $previous = $previousEnvironment[$name]
        if ($null -eq $previous) {
            [Environment]::SetEnvironmentVariable($name, $null, "Process")
        }
        else {
            [Environment]::SetEnvironmentVariable($name, [string]$previous, "Process")
        }
    }
}
