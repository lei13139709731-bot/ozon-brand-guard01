[CmdletBinding()]
param(
    [string]$PythonExecutable = "",
    [string]$OutputDirectory = "dist\OzonBrandGuard-portable",
    [switch]$SkipDependencyInstall,
    [switch]$SkipSmokeTest
)

$ErrorActionPreference = "Stop"
Set-StrictMode -Version 2.0

$root = Split-Path -Parent $PSScriptRoot
Set-Location -LiteralPath $root

if ($PSVersionTable.PSVersion.Major -ge 6 -and -not $IsWindows) {
    throw "OzonBrandGuard.exe can only be built on Windows."
}

if (-not $PythonExecutable) {
    $venvPython = Join-Path $root ".venv\Scripts\python.exe"
    if (Test-Path -LiteralPath $venvPython -PathType Leaf) {
        $PythonExecutable = $venvPython
    }
    else {
        $pythonCommand = Get-Command python -ErrorAction SilentlyContinue
        if ($null -eq $pythonCommand) {
            throw "The build machine needs Python 3.12. End users do not need Python."
        }
        $PythonExecutable = $pythonCommand.Source
    }
}

function Invoke-NativeCommand {
    param(
        [Parameter(Mandatory = $true)][string]$Executable,
        [Parameter(Mandatory = $true)][string[]]$Arguments
    )

    & $Executable @Arguments
    if ($LASTEXITCODE -ne 0) {
        throw "External command failed: $Executable"
    }
}

function Resolve-SafeProjectPath {
    param([Parameter(Mandatory = $true)][string]$Path)

    $resolvedRoot = [System.IO.Path]::GetFullPath($root).TrimEnd("\") + "\"
    $resolvedPath = [System.IO.Path]::GetFullPath((Join-Path $root $Path))
    if (-not $resolvedPath.StartsWith($resolvedRoot, [System.StringComparison]::OrdinalIgnoreCase)) {
        throw "Build output must stay inside the project directory."
    }
    return $resolvedPath
}

$output = Resolve-SafeProjectPath -Path $OutputDirectory
$buildRoot = Resolve-SafeProjectPath -Path "work\portable-build"
$stagingDist = Join-Path $buildRoot "dist"
$workPath = Join-Path $buildRoot "work"
$specPath = Join-Path $root "portable\OzonBrandGuard.spec"
$instructionName = -join @(
    [char]0x542F, [char]0x52A8, [char]0x8BF4, [char]0x660E,
    [char]0x002E, [char]0x0074, [char]0x0078, [char]0x0074
)
$instructionPath = Join-Path (Join-Path $root "portable") $instructionName

Invoke-NativeCommand -Executable $PythonExecutable -Arguments @(
    "-c",
    "import sys; assert sys.version_info[:2] == (3, 12), 'Python 3.12 is required to build'"
)

if (-not $SkipDependencyInstall) {
    Invoke-NativeCommand -Executable $PythonExecutable -Arguments @(
        "-m", "pip", "install", "--disable-pip-version-check",
        "--requirement", "requirements.lock",
        "--requirement", "portable\requirements-build.lock"
    )
}

foreach ($path in @($buildRoot, $output)) {
    if (Test-Path -LiteralPath $path) {
        Remove-Item -LiteralPath $path -Recurse -Force
    }
}
New-Item -ItemType Directory -Path $stagingDist -Force | Out-Null
New-Item -ItemType Directory -Path $workPath -Force | Out-Null
New-Item -ItemType Directory -Path $output -Force | Out-Null

Invoke-NativeCommand -Executable $PythonExecutable -Arguments @(
    "-m", "PyInstaller",
    "--noconfirm",
    "--clean",
    "--distpath", $stagingDist,
    "--workpath", $workPath,
    $specPath
)

$builtExecutable = Join-Path $stagingDist "OzonBrandGuard.exe"
if (-not (Test-Path -LiteralPath $builtExecutable -PathType Leaf)) {
    throw "PyInstaller did not create OzonBrandGuard.exe."
}
if ((Get-Item -LiteralPath $builtExecutable).Length -lt 1MB) {
    throw "The generated EXE is unexpectedly small; refusing to publish it."
}

$publishedExecutable = Join-Path $output "OzonBrandGuard.exe"
Copy-Item -LiteralPath $builtExecutable -Destination $publishedExecutable
Copy-Item -LiteralPath $instructionPath -Destination (Join-Path $output $instructionName)

$gitCommand = Get-Command git -ErrorAction SilentlyContinue
$commit = "unknown"
if ($null -ne $gitCommand) {
    $candidate = & $gitCommand.Source rev-parse HEAD 2>$null
    if ($LASTEXITCODE -eq 0 -and $candidate) {
        $commit = $candidate.Trim()
    }
}
$hash = (Get-FileHash -LiteralPath $publishedExecutable -Algorithm SHA256).Hash.ToLowerInvariant()
$buildInfo = @(
    "source_commit=$commit",
    "built_at_utc=$([DateTime]::UtcNow.ToString('yyyy-MM-ddTHH:mm:ssZ'))",
    "sha256=$hash",
    "ozon_real_network=false",
    "live_repricing=false"
)
$buildInfo | Set-Content -LiteralPath (Join-Path $output "build-info.txt") -Encoding UTF8

if (-not $SkipSmokeTest) {
    & (Join-Path $PSScriptRoot "test-portable-exe.ps1") `
        -ExecutablePath $publishedExecutable
    if ($LASTEXITCODE -ne 0) {
        throw "Portable EXE smoke test failed."
    }
}

Write-Host "Windows portable build completed: $publishedExecutable"
Write-Host "SHA-256: $hash"
