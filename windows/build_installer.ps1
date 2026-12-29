#Requires -Version 5.1
<#
.SYNOPSIS
    Builds a single-file Clippiz Windows installer EXE with the app embedded.

.DESCRIPTION
    Packages the current Windows app files into an embedded payload (base64),
    injects it into windows\install.ps1, and compiles the result with ps2exe
    into ClippizInstaller.exe. The generated installer can be copied alone to
    another Windows PC and run there; it still downloads Python/FFmpeg from
    their official sources and PyPI packages during installation (OBS is
    optional legacy only and is installed only with -InstallObs; no winget).

    Also writes the standalone ClippizInstaller.ps1 and a double-click
    ClippizInstaller.cmd next to the EXE as fallbacks.
#>
[CmdletBinding()]
param(
    [string]$OutputFile = ""
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = Split-Path -Parent $ScriptDir
if (-not $OutputFile) {
    $OutputFile = Join-Path $Root "dist\windows\ClippizInstaller.exe"
}
$OutputFile = [IO.Path]::GetFullPath($OutputFile)
$OutputDir = Split-Path -Parent $OutputFile
New-Item -ItemType Directory -Path $OutputDir -Force | Out-Null

$tempRoot = Join-Path ([IO.Path]::GetTempPath()) ("clippiz-installer-build-" + [guid]::NewGuid().ToString("N"))
$payloadDir = Join-Path $tempRoot "payload"

try {
    New-Item -ItemType Directory -Path (Join-Path $payloadDir "windows") -Force | Out-Null
    New-Item -ItemType Directory -Path (Join-Path $payloadDir "src\clippiz") -Force | Out-Null

    Write-Host "Collecting Clippiz Windows files..."
    Copy-Item -LiteralPath (Join-Path $ScriptDir "clippiz_win") -Destination (Join-Path $payloadDir "windows\clippiz_win") -Recurse -Force
    foreach ($name in @("run_clippiz.py", "requirements.txt", "README.md", "clippiz.ico")) {
        $source = Join-Path $ScriptDir $name
        if (Test-Path -LiteralPath $source) {
            Copy-Item -LiteralPath $source -Destination (Join-Path $payloadDir "windows\$name") -Force
        }
    }
    foreach ($name in @("__init__.py", "categories.py", "paths.py", "safe_fs.py", "trim.py", "frame.py", "merge.py", "theme_config.py")) {
        $source = Join-Path $Root "src\clippiz\$name"
        if (-not (Test-Path -LiteralPath $source)) {
            throw "Missing shared Clippiz source file: $source"
        }
        Copy-Item -LiteralPath $source -Destination (Join-Path $payloadDir "src\clippiz\$name") -Force
    }
    $assetsSource = Join-Path $Root "src\clippiz\assets"
    if (-not (Test-Path -LiteralPath $assetsSource)) {
        throw "Missing Clippiz assets folder: $assetsSource"
    }
    Copy-Item -LiteralPath $assetsSource -Destination (Join-Path $payloadDir "src\clippiz\assets") -Recurse -Force
    $upgradesSource = Join-Path $Root "upgrades"
    if (-not (Test-Path -LiteralPath $upgradesSource)) {
        throw "Missing Clippiz upgrades folder: $upgradesSource"
    }
    Copy-Item -LiteralPath $upgradesSource -Destination (Join-Path $payloadDir "upgrades") -Recurse -Force
    foreach ($doc in @("LICENSE", "THIRD_PARTY_NOTICES.md")) {
        $docSource = Join-Path $Root $doc
        if (Test-Path -LiteralPath $docSource) {
            Copy-Item -LiteralPath $docSource -Destination (Join-Path $payloadDir $doc) -Force
        }
    }
    $cacheDirs = @(Get-ChildItem -LiteralPath $payloadDir -Recurse -Directory -Force -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -eq "__pycache__" })
    foreach ($dir in $cacheDirs) {
        Remove-Item -LiteralPath $dir.FullName -Recurse -Force -ErrorAction SilentlyContinue
    }
    $pycFiles = @(Get-ChildItem -LiteralPath $payloadDir -Recurse -Filter "*.pyc" -Force -ErrorAction SilentlyContinue)
    foreach ($file in $pycFiles) {
        Remove-Item -LiteralPath $file.FullName -Force -ErrorAction SilentlyContinue
    }

    Write-Host "Creating embedded payload..."
    $zipPath = Join-Path $tempRoot "payload.zip"
    Compress-Archive -Path (Join-Path $payloadDir "*") -DestinationPath $zipPath -Force
    $bytes = [IO.File]::ReadAllBytes($zipPath)
    $base64 = [Convert]::ToBase64String($bytes)
    $chunks = New-Object System.Collections.Generic.List[string]
    $index = 0
    while ($index -lt $base64.Length) {
        $length = [Math]::Min(120, $base64.Length - $index)
        $chunks.Add($base64.Substring($index, $length))
        $index += $length
    }
    $literal = "`$script:EmbeddedPayloadBase64 = @'`r`n" + ($chunks -join "`r`n") + "`r`n'@"

    $installerSource = Get-Content -LiteralPath (Join-Path $ScriptDir "install.ps1") -Raw
    $marker = "# __CLIPPIZ_EMBEDDED_PAYLOAD__"
    if (-not $installerSource.Contains($marker)) {
        throw "windows\install.ps1 is missing the embedded payload marker."
    }
    $embeddedSource = $installerSource.Replace($marker, $literal)

    $scriptOut = Join-Path $OutputDir "ClippizInstaller.ps1"
    Set-Content -LiteralPath $scriptOut -Value $embeddedSource -Encoding UTF8
    Write-Host "Wrote standalone script: $scriptOut"

    $cmdOut = Join-Path $OutputDir "ClippizInstaller.cmd"
    $cmdContent = "@echo off`r`nsetlocal`r`ntitle Clippiz Installer`r`npowershell.exe -NoProfile -ExecutionPolicy Bypass -File `"%~dp0ClippizInstaller.ps1`" %*`r`nset `"RC=%ERRORLEVEL%`"`r`necho.`r`nif not `"%RC%`"==`"0`" (`r`n    echo Clippiz installation failed ^(exit code %RC%^).`r`n) else (`r`n    echo Clippiz installation finished.`r`n)`r`necho.`r`npause`r`nexit /b %RC%`r`n"
    Set-Content -LiteralPath $cmdOut -Value $cmdContent -Encoding ASCII
    Write-Host "Wrote fallback launcher: $cmdOut"

    Write-Host "Preparing ps2exe..."
    $ps2exe = Get-Module -ListAvailable -Name ps2exe | Select-Object -First 1
    if (-not $ps2exe) {
        Write-Host "Installing ps2exe module for current user..."
        try {
            [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
        } catch {
        }
        if (-not (Get-PackageProvider -Name NuGet -ListAvailable -ErrorAction SilentlyContinue)) {
            Install-PackageProvider -Name NuGet -MinimumVersion 2.8.5.201 -Force -Scope CurrentUser | Out-Null
        }
        if (Get-PSRepository -Name PSGallery -ErrorAction SilentlyContinue) {
            Set-PSRepository -Name PSGallery -InstallationPolicy Trusted
        }
        Install-Module -Name ps2exe -Scope CurrentUser -Force -AllowClobber
    }
    Import-Module ps2exe -Force

    Write-Host "Compiling installer EXE..."
    $iconFile = Join-Path $ScriptDir "clippiz.ico"
    if (Test-Path -LiteralPath $iconFile) {
        Invoke-PS2EXE -InputFile $scriptOut -OutputFile $OutputFile -IconFile $iconFile
    } else {
        Invoke-PS2EXE -InputFile $scriptOut -OutputFile $OutputFile
    }
    if (-not (Test-Path -LiteralPath $OutputFile)) {
        throw "ps2exe did not produce $OutputFile"
    }
    Write-Host ""
    Write-Host "Built installer: $OutputFile" -ForegroundColor Green
    Write-Host "Copy that single EXE to a Windows PC and run it."
} finally {
    if (Test-Path -LiteralPath $tempRoot) {
        Remove-Item -LiteralPath $tempRoot -Recurse -Force -ErrorAction SilentlyContinue
    }
}
