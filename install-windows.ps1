#Requires -Version 5.1
<#
.SYNOPSIS
    One-command installer bootstrap for Clippiz on Windows.

.DESCRIPTION
    Downloads the latest published Windows installer payload and its SHA-256
    checksum manifest from GitHub, verifies the payload, runs the per-user
    installer, and cleans up the temporary download. Python, FFmpeg and Clippiz
    itself are installed per-user; OBS Studio is optional legacy only.

    Run from a Clippiz source checkout (next to windows\install.ps1) to install
    the local source directly instead.

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest/download/install-windows.ps1 | iex"

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\install-windows.ps1 -StartWithWindows

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File .\install-windows.ps1 -Version 0.1.1 -NoLaunch
#>
[CmdletBinding()]
param(
    [string]$Version = "",
    [string]$Repo = "",
    [string]$BaseUrl = "",
    [string]$GitHubToken = "",
    [string]$InstallDir = "",
    [switch]$InstallObs,
    [switch]$NoFfmpeg,
    [switch]$NoDesktopShortcut,
    [switch]$NoStartMenuShortcut,
    [switch]$NoLaunch,
    [switch]$StartWithWindows,
    [switch]$LocalSource,
    [switch]$Help
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = "Stop"

$DefaultRepo = "zllyforthewin3456/clippiz-desktop"
$AssetName = "ClippizInstaller.ps1"
$ChecksumName = "SHA256SUMS-windows.txt"

function Show-Usage {
    Write-Host @"
Clippiz Windows installer bootstrap

Installs the latest Clippiz release for the current user. Run with no options
for a standard install, or forward installer options such as -StartWithWindows,
-NoLaunch, -InstallObs, -NoFfmpeg, -NoDesktopShortcut, -NoStartMenuShortcut, or
-InstallDir C:\path.

One-line install:
  powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest/download/install-windows.ps1 | iex"

Options:
  -Version VERSION       Install a specific release (default: latest)
  -Repo OWNER/REPO       GitHub repository (default: $DefaultRepo)
  -BaseUrl URL           Download from a release mirror without GitHub credentials
  -GitHubToken TOKEN     For scripted use; set CLIPPIZ_GITHUB_TOKEN instead of putting tokens on the command line
  -LocalSource           Install windows\install.ps1 from this source checkout
  -Help                  Show this help

Environment:
  CLIPPIZ_VERSION, CLIPPIZ_REPO, CLIPPIZ_INSTALL_BASE_URL,
  CLIPPIZ_GITHUB_TOKEN (optional, for private GitHub releases)
"@
}

if ($Help) {
    Show-Usage
    return
}

try {
    [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
} catch {
}

if (-not $Repo) { $Repo = [string]$env:CLIPPIZ_REPO }
if (-not $Repo) { $Repo = $DefaultRepo }
if (-not $Version) { $Version = [string]$env:CLIPPIZ_VERSION }
if (-not $BaseUrl) { $BaseUrl = [string]$env:CLIPPIZ_INSTALL_BASE_URL }
if (-not $GitHubToken -and -not $BaseUrl) {
    $GitHubToken = [string]$env:CLIPPIZ_GITHUB_TOKEN
}

$installerArgs = @()
if ($InstallDir) { $installerArgs += @("-InstallDir", $InstallDir) }
if ($InstallObs) { $installerArgs += "-InstallObs" }
if ($NoFfmpeg) { $installerArgs += "-NoFfmpeg" }
if ($NoDesktopShortcut) { $installerArgs += "-NoDesktopShortcut" }
if ($NoStartMenuShortcut) { $installerArgs += "-NoStartMenuShortcut" }
if ($NoLaunch) { $installerArgs += "-NoLaunch" }
if ($StartWithWindows) { $installerArgs += "-StartWithWindows" }

function Invoke-ClippizInstaller {
    param([string]$ScriptPath)

    $powerShell = "powershell.exe"
    if ($env:SystemRoot) {
        $candidate = Join-Path $env:SystemRoot "System32\WindowsPowerShell\v1.0\powershell.exe"
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            $powerShell = $candidate
        }
    }
    $arguments = @("-NoProfile", "-ExecutionPolicy", "Bypass", "-File", $ScriptPath) + $installerArgs
    $savedCredentials = @{}
    try {
        foreach ($name in @("CLIPPIZ_GITHUB_TOKEN", "GITHUB_TOKEN", "GH_TOKEN")) {
            $savedCredentials[$name] = [Environment]::GetEnvironmentVariable($name, "Process")
            [Environment]::SetEnvironmentVariable($name, $null, "Process")
        }
        & $powerShell @arguments
        $code = $LASTEXITCODE
    } finally {
        foreach ($name in $savedCredentials.Keys) {
            [Environment]::SetEnvironmentVariable($name, $savedCredentials[$name], "Process")
        }
    }
    if ($code -ne 0) {
        throw "Clippiz installer failed with exit code $code."
    }
}

$scriptDir = ""
if ($PSScriptRoot) {
    $scriptDir = [string]$PSScriptRoot
}
$localInstaller = ""
if ($scriptDir) {
    $candidate = Join-Path $scriptDir "windows\install.ps1"
    if ((Test-Path -LiteralPath $candidate -PathType Leaf) -and
        (Test-Path -LiteralPath (Join-Path $scriptDir "windows\clippiz_win") -PathType Container)) {
        $localInstaller = $candidate
    }
}
if ($LocalSource -and -not $localInstaller) {
    throw "Local source installer was not found next to this script (windows\install.ps1)."
}
if ($localInstaller) {
    Write-Host "==> Installing Clippiz from local source" -ForegroundColor Cyan
    Invoke-ClippizInstaller -ScriptPath $localInstaller
    return
}

function Get-ReleaseHeaders {
    param(
        [uri]$Url,
        [string]$Accept = ""
    )
    $headers = @{ "User-Agent" = "Clippiz-Installer" }
    if (
        -not $BaseUrl -and $Url.IsAbsoluteUri -and
        $Url.Scheme -eq "https" -and $Url.Host -eq "api.github.com" -and
        $Url.IsDefaultPort -and -not $Url.UserInfo
    ) {
        if ($Accept) { $headers["Accept"] = $Accept }
        if ($GitHubToken) { $headers["Authorization"] = "Bearer $GitHubToken" }
    }
    return $headers
}

function Get-ReleaseAssetUrl {
    param([object]$Release, [string]$Name)
    $asset = $null
    foreach ($item in @($Release.assets)) {
        if ([string]$item.name -ieq $Name) {
            $asset = $item
            break
        }
    }
    if (-not $asset) {
        throw "Release asset '$Name' was not found in the latest published release."
    }
    if ($GitHubToken) {
        return [string]$asset.url
    }
    return [string]$asset.browser_download_url
}

function Resolve-ReleaseUrls {
    $resolved = @{ Installer = ""; Checksum = "" }
    if ($BaseUrl) {
        $base = $BaseUrl.TrimEnd("/")
        $resolved.Installer = "$base/$AssetName"
        $resolved.Checksum = "$base/$ChecksumName"
        return $resolved
    }
    if ($Repo -notmatch '^[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+$') {
        throw "Expected a GitHub repository in OWNER/REPO form."
    }
    if ($GitHubToken) {
        if ($Version) {
            $tag = "v" + ($Version -replace "^v", "")
            $endpoint = "https://api.github.com/repos/$Repo/releases/tags/$tag"
        } else {
            $endpoint = "https://api.github.com/repos/$Repo/releases/latest"
        }
        $apiHeaders = Get-ReleaseHeaders -Url $endpoint -Accept "application/vnd.github+json"
        try {
            $release = Invoke-RestMethod -Uri $endpoint -Headers $apiHeaders -UseBasicParsing -TimeoutSec 30
        } catch {
            throw "Could not query GitHub release metadata for ${Repo}: $($_.Exception.Message)"
        }
        $resolved.Installer = Get-ReleaseAssetUrl -Release $release -Name $AssetName
        $resolved.Checksum = Get-ReleaseAssetUrl -Release $release -Name $ChecksumName
        return $resolved
    }
    if ($Version) {
        $tag = "v" + ($Version -replace "^v", "")
        $base = "https://github.com/$Repo/releases/download/$tag"
    } else {
        $base = "https://github.com/$Repo/releases/latest/download"
    }
    $resolved.Installer = "$base/$AssetName"
    $resolved.Checksum = "$base/$ChecksumName"
    return $resolved
}

function Save-ReleaseFile {
    param([string]$Url, [string]$Destination, [string]$Label)
    $headers = Get-ReleaseHeaders -Url $Url -Accept "application/octet-stream"
    $lastMessage = "download failed"
    for ($attempt = 1; $attempt -le 2; $attempt++) {
        try {
            Invoke-WebRequest -Uri $Url -Headers $headers -OutFile $Destination -UseBasicParsing -TimeoutSec 180
            if (-not (Test-Path -LiteralPath $Destination -PathType Leaf)) {
                throw "Downloaded file is missing."
            }
            return
        } catch {
            $lastMessage = $_.Exception.Message
            if ($attempt -lt 2) { Start-Sleep -Seconds 1 }
        }
    }
    throw "Could not download $Label from $Url`: $lastMessage"
}

function Assert-ReleaseChecksum {
    param([string]$FilePath, [string]$ManifestPath, [string]$Name)
    $expected = ""
    foreach ($line in @(Get-Content -LiteralPath $ManifestPath -ErrorAction Stop)) {
        if ([string]$line -match '^\s*([0-9A-Fa-f]{64})\s+\*?(.+?)\s*$') {
            if ($Matches[2].Trim() -ieq $Name) {
                $expected = $Matches[1].ToLowerInvariant()
                break
            }
        }
    }
    if (-not $expected) {
        throw "Checksum entry for $Name was not found in the release manifest."
    }
    $actual = (Get-FileHash -LiteralPath $FilePath -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($actual -ne $expected) {
        throw "Checksum mismatch for $Name (expected $expected, got $actual). Refusing to run an unverified installer."
    }
    Write-Host "  OK: SHA-256 verified ($Name)" -ForegroundColor Green
}

$temp = Join-Path ([IO.Path]::GetTempPath()) ("clippiz-install-" + [guid]::NewGuid().ToString("N"))
New-Item -ItemType Directory -Path $temp -Force | Out-Null
try {
    Write-Host "==> Downloading latest Clippiz installer..." -ForegroundColor Cyan
    $urls = Resolve-ReleaseUrls
    $installerPath = Join-Path $temp $AssetName
    $checksumPath = Join-Path $temp $ChecksumName
    Save-ReleaseFile -Url $urls.Installer -Destination $installerPath -Label "Clippiz installer"
    Save-ReleaseFile -Url $urls.Checksum -Destination $checksumPath -Label "SHA-256 manifest"
    Assert-ReleaseChecksum -FilePath $installerPath -ManifestPath $checksumPath -Name $AssetName
    Invoke-ClippizInstaller -ScriptPath $installerPath
} finally {
    if (Test-Path -LiteralPath $temp) {
        Remove-Item -LiteralPath $temp -Recurse -Force -ErrorAction SilentlyContinue
    }
}
