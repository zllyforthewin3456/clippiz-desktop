#Requires -Version 5.1
<#
.SYNOPSIS
    One-step installer for Clippiz for Windows (built-in FFmpeg capture).

.DESCRIPTION
    Installs missing prerequisites directly from official sources: Python
    3.12 from python.org and FFmpeg from gyan.dev (SHA-256 verified). Clippiz
    now captures the desktop itself with FFmpeg gdigrab, so OBS is optional
    and only installed when -InstallObs is passed (from the official GitHub
    release). Requires internet access but does not need winget. Python is
    installed per-user; OBS Studio may show a UAC prompt if requested. Then
    installs Clippiz under %LOCALAPPDATA%\Programs\Clippiz, Python
    dependencies into a private virtual environment, and Desktop/Start Menu
    shortcuts.

.PARAMETER InstallDir
    Clippiz application folder (default: %LOCALAPPDATA%\Programs\Clippiz).

.PARAMETER InstallObs
    Also install OBS Studio for the optional legacy OBS capture backend.
    By default OBS is not installed because built-in FFmpeg capture is used.

.PARAMETER NoFfmpeg
    Skip installing FFmpeg (FFmpeg is required for built-in capture,
    thumbnails, and custom sounds).

.PARAMETER NoDesktopShortcut
    Do not create a Desktop shortcut.

.PARAMETER NoStartMenuShortcut
    Do not create Start Menu shortcuts.

.PARAMETER NoLaunch
    Do not launch Clippiz after installation.

.PARAMETER StartWithWindows
    Also enable per-user Start with Windows (HKCU Run entry) so Clippiz
    launches minimized to the tray and can be toggled from Settings.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File windows\install.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File windows\install.ps1 -InstallObs -NoLaunch
#>
[CmdletBinding()]
param(
    [string]$InstallDir = "",
    [switch]$InstallObs,
    [switch]$NoFfmpeg,
    [switch]$NoDesktopShortcut,
    [switch]$NoStartMenuShortcut,
    [switch]$NoLaunch,
    [switch]$StartWithWindows
)

Set-StrictMode -Version 2.0
$ErrorActionPreference = "Stop"

$script:EmbeddedPayloadBase64 = ""
# __CLIPPIZ_EMBEDDED_PAYLOAD__
$script:PayloadTempDir = $null
$script:DownloadTempDir = $null

function Write-Step {
    param([string]$Message)
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Write-Ok {
    param([string]$Message)
    Write-Host "  OK: $Message" -ForegroundColor Green
}

function Write-Warn {
    param([string]$Message)
    Write-Host "  Warning: $Message" -ForegroundColor Yellow
}

function Remove-InstallTemp {
    foreach ($name in @("PayloadTempDir", "DownloadTempDir")) {
        $value = Get-Variable -Name $name -Scope Script -ValueOnly -ErrorAction SilentlyContinue
        if ($value) {
            try {
                Remove-Item -LiteralPath $value -Recurse -Force -ErrorAction SilentlyContinue
            } catch {
            }
            Set-Variable -Name $name -Value $null -Scope Script
        }
    }
}

function Fail {
    param([string]$Message)
    Write-Host "ERROR: $Message" -ForegroundColor Red
    Remove-InstallTemp
    exit 1
}

function Refresh-ProcessPath {
    $machinePath = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $parts = @()
    foreach ($value in @($machinePath, $userPath)) {
        if ($value) { $parts += [Environment]::ExpandEnvironmentVariables($value) }
    }
    $env:Path = ($parts -join ";")
}

function Add-ToUserPath {
    param([string]$Directory)
    if (-not $Directory) { return }
    $clean = $Directory.TrimEnd("\")
    if (-not $clean) { return }
    $current = [Environment]::GetEnvironmentVariable("Path", "User")
    $parts = @()
    if ($current) {
        $parts = @($current.Split(";") | Where-Object { $_ -and $_.Trim() })
    }
    $already = $false
    foreach ($part in $parts) {
        if ($part.TrimEnd("\") -ieq $clean) { $already = $true; break }
    }
    if (-not $already) {
        $newPath = if ($parts.Count -gt 0) { ($parts -join ";") + ";" + $clean } else { $clean }
        [Environment]::SetEnvironmentVariable("Path", $newPath, "User")
    }
    $processParts = @($env:Path.Split(";") | Where-Object { $_ -and $_.Trim() })
    $onProcessPath = $false
    foreach ($part in $processParts) {
        if ($part.TrimEnd("\") -ieq $clean) { $onProcessPath = $true; break }
    }
    if (-not $onProcessPath) {
        $env:Path = ($processParts -join ";") + ";" + $clean
    }
}

function Test-PythonCandidate {
    param([string]$Path)
    if (-not $Path) { return $false }
    if ($Path -like "*\WindowsApps\*") { return $false }
    if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) { return $false }
    try {
        $version = & $Path -c "import sys; print('%d.%d' % sys.version_info[:2])" 2>$null
        if ($LASTEXITCODE -ne 0) { return $false }
        $line = $version | Select-Object -First 1
        if (-not $line) { return $false }
        $parts = ([string]$line).Trim().Split(".")
        if ($parts.Length -lt 2) { return $false }
        $major = [int]$parts[0]
        $minor = [int]$parts[1]
        return ($major -gt 3 -or ($major -eq 3 -and $minor -ge 10))
    } catch {
        return $false
    }
}

function Find-Python {
    $candidates = New-Object System.Collections.Generic.List[string]
    $py = Get-Command py.exe -ErrorAction SilentlyContinue
    if ($py) {
        try {
            $exe = & $py.Source -3 -c "import sys; print(sys.executable)" 2>$null
            if ($LASTEXITCODE -eq 0 -and $exe) {
                $line = $exe | Select-Object -First 1
                if ($line) { $candidates.Add(([string]$line).Trim()) }
            }
        } catch {
        }
    }
    $localPython = Join-Path $env:LOCALAPPDATA "Programs\Python"
    if (Test-Path -LiteralPath $localPython) {
        $found = Get-ChildItem -LiteralPath $localPython -Filter "python.exe" -Recurse -ErrorAction SilentlyContinue |
            Sort-Object FullName -Descending
        foreach ($item in $found) { $candidates.Add($item.FullName) }
    }
    $programPython = Join-Path $env:ProgramFiles "Python"
    if (Test-Path -LiteralPath $programPython) {
        $found = Get-ChildItem -LiteralPath $programPython -Filter "python.exe" -Recurse -ErrorAction SilentlyContinue |
            Sort-Object FullName -Descending
        foreach ($item in $found) { $candidates.Add($item.FullName) }
    }
    $cmd = Get-Command python.exe -ErrorAction SilentlyContinue
    if ($cmd) { $candidates.Add($cmd.Source) }
    foreach ($candidate in $candidates) {
        if (Test-PythonCandidate $candidate) { return $candidate }
    }
    return $null
}

function Find-Obs {
    $cmd = Get-Command obs64.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $pf86 = [Environment]::GetEnvironmentVariable("ProgramFiles(x86)")
    $bases = @(
        $env:ProgramFiles,
        $pf86,
        (Join-Path $env:LOCALAPPDATA "Programs")
    )
    foreach ($base in $bases) {
        if (-not $base) { continue }
        $direct = Join-Path $base "obs-studio\bin\64bit\obs64.exe"
        if (Test-Path -LiteralPath $direct -PathType Leaf) { return $direct }
        $root = Join-Path $base "obs-studio"
        if (Test-Path -LiteralPath $root) {
            $found = Get-ChildItem -LiteralPath $root -Filter "obs64.exe" -Recurse -ErrorAction SilentlyContinue |
                Select-Object -First 1
            if ($found) { return $found.FullName }
        }
    }
    return $null
}

function Find-Ffmpeg {
    $cmd = Get-Command ffmpeg.exe -ErrorAction SilentlyContinue
    if ($cmd) { return $cmd.Source }
    $candidates = New-Object System.Collections.Generic.List[string]
    $candidates.Add((Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Links\ffmpeg.exe"))
    $packagesRoot = Join-Path $env:LOCALAPPDATA "Microsoft\WinGet\Packages"
    if (Test-Path -LiteralPath $packagesRoot) {
        $packages = Get-ChildItem -LiteralPath $packagesRoot -Directory -Filter "*FFmpeg*" -ErrorAction SilentlyContinue
        foreach ($package in $packages) {
            $found = Get-ChildItem -LiteralPath $package.FullName -Filter "ffmpeg.exe" -Recurse -ErrorAction SilentlyContinue |
                Select-Object -First 1
            if ($found) { $candidates.Add($found.FullName) }
        }
    }
    $candidates.Add((Join-Path $env:ProgramFiles "ffmpeg\bin\ffmpeg.exe"))
    foreach ($candidate in $candidates) {
        if ($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)) {
            return $candidate
        }
    }
    return $null
}

function Get-DownloadTempDir {
    if (-not $script:DownloadTempDir) {
        $dir = Join-Path ([IO.Path]::GetTempPath()) ("clippiz-download-" + [guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
        $script:DownloadTempDir = $dir
    }
    return $script:DownloadTempDir
}

function Enable-Tls12 {
    try {
        [Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12
    } catch {
    }
}

function Download-File {
    param([string]$Url, [string]$Destination, [string]$Label)
    Write-Step "Downloading $Label..."
    Enable-Tls12
    try {
        Invoke-WebRequest -Uri $Url -OutFile $Destination -UseBasicParsing `
            -Headers @{ "User-Agent" = "Clippiz-Installer" } -TimeoutSec 1800
    } catch {
        Fail "Could not download $Label from $Url : $($_.Exception.Message)"
    }
    if (-not (Test-Path -LiteralPath $Destination -PathType Leaf)) {
        Fail "Downloaded $Label file is missing."
    }
    try {
        $length = (Get-Item -LiteralPath $Destination).Length
    } catch {
        $length = 0
    }
    if ($length -le 0) {
        Fail "Downloaded $Label file is empty."
    }
}

function Assert-ValidSignature {
    param([string]$Path, [string]$Name)
    try {
        $signature = Get-AuthenticodeSignature -FilePath $Path
    } catch {
        Fail "Could not verify the $Name installer signature: $($_.Exception.Message)"
    }
    if ($signature.Status -ne "Valid") {
        Fail "Downloaded $Name installer failed Windows signature verification ($($signature.Status)). Refusing to run it."
    }
    Write-Ok "$Name installer signature verified"
}

function Test-IsAdmin {
    try {
        $identity = [Security.Principal.WindowsIdentity]::GetCurrent()
        $principal = New-Object Security.Principal.WindowsPrincipal($identity)
        return $principal.IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
    } catch {
        return $false
    }
}

function Install-PythonDirect {
    $url = "https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe"
    $installer = Join-Path (Get-DownloadTempDir) "python-3.12.10-amd64.exe"
    Download-File -Url $url -Destination $installer -Label "Python 3.12.10 installer"
    Assert-ValidSignature -Path $installer -Name "Python"
    Write-Step "Running Python installer for current user..."
    $arguments = "/quiet InstallAllUsers=0 PrependPath=1 Include_test=0 Include_launcher=1"
    try {
        $process = Start-Process -FilePath $installer -ArgumentList $arguments -Wait -PassThru
    } catch {
        Fail "Could not run the Python installer: $($_.Exception.Message)"
    }
    if ($process -and $process.ExitCode -ne 0 -and $process.ExitCode -ne 3010) {
        Fail "Python installer failed with exit code $($process.ExitCode)."
    }
    Refresh-ProcessPath
}

function Get-ObsDownloadInfo {
    $api = "https://api.github.com/repos/obsproject/obs-studio/releases/latest"
    Enable-Tls12
    try {
        $release = Invoke-RestMethod -Uri $api -TimeoutSec 30 -Headers @{
            "User-Agent" = "Clippiz-Installer"
            "Accept" = "application/vnd.github+json"
        }
        $assets = @($release.assets)
        $asset = $assets | Where-Object {
            $_.name -match '^OBS-Studio-.*-Windows-x64-Installer\.exe$'
        } | Select-Object -First 1
        if ($asset -and $asset.browser_download_url -and $release.tag_name) {
            return @{
                Url = [string]$asset.browser_download_url
                Version = [string]$release.tag_name
            }
        }
    } catch {
    }
    # Fallback if GitHub API is rate-limited/unavailable.
    return @{
        Url = "https://github.com/obsproject/obs-studio/releases/download/33.0.3/OBS-Studio-33.0.3-Windows-x64-Installer.exe"
        Version = "33.0.3"
    }
}

function Install-ObsDirect {
    $info = Get-ObsDownloadInfo
    $installer = Join-Path (Get-DownloadTempDir) ("OBS-Studio-" + $info.Version + "-Windows-x64-Installer.exe")
    Download-File -Url $info.Url -Destination $installer -Label ("OBS Studio " + $info.Version + " installer")
    Assert-ValidSignature -Path $installer -Name "OBS Studio"
    Write-Step "Running OBS Studio installer silently..."
    try {
        if (Test-IsAdmin) {
            $process = Start-Process -FilePath $installer -ArgumentList "/S" -Wait -PassThru
        } else {
            Write-Host "  Windows will ask for administrator permission (UAC) to install OBS Studio..."
            $process = Start-Process -FilePath $installer -ArgumentList "/S" -Verb RunAs -Wait -PassThru
        }
    } catch {
        Fail "Could not run the OBS Studio installer: $($_.Exception.Message)"
    }
    if ($process) {
        try {
            if ($process.ExitCode -ne 0 -and $process.ExitCode -ne 3010) {
                Fail "OBS Studio installer failed with exit code $($process.ExitCode)."
            }
        } catch {
        }
    }
}

function Install-FfmpegDirect {
    param([string]$InstallDir)
    $url = "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip"
    $temp = Get-DownloadTempDir
    $zipPath = Join-Path $temp "ffmpeg-release-essentials.zip"
    Download-File -Url $url -Destination $zipPath -Label "FFmpeg essentials build"
    Enable-Tls12
    try {
        $checksumText = (Invoke-WebRequest -Uri ($url + ".sha256") -UseBasicParsing -TimeoutSec 30).Content
        $expected = ([string]$checksumText).Trim().Split()[0].ToLowerInvariant()
        if ($expected -notmatch "^[0-9a-f]{64}$") {
            Fail "FFmpeg checksum response was invalid; refusing to install unverified binaries."
        }
        $actual = (Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($actual -ne $expected) {
            Fail "FFmpeg checksum mismatch (expected $expected, got $actual)."
        }
        Write-Ok "FFmpeg SHA-256 verified"
    } catch {
        Fail "Could not verify the FFmpeg SHA-256 checksum (fail-closed): $($_.Exception.Message)"
    }
    $toolsRoot = Join-Path $InstallDir "tools\ffmpeg"
    $extractDir = Join-Path $temp "ffmpeg-extract"
    try {
        if (Test-Path -LiteralPath $extractDir) {
            Remove-Item -LiteralPath $extractDir -Recurse -Force
        }
        Expand-ZipArchive -ZipPath $zipPath -DestinationPath $extractDir
    } catch {
        Fail "Could not extract FFmpeg: $($_.Exception.Message)"
    }
    $found = Get-ChildItem -LiteralPath $extractDir -Filter "ffmpeg.exe" -Recurse -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if (-not $found) {
        Fail "Could not find ffmpeg.exe in the downloaded archive."
    }
    $binSource = Split-Path -Parent $found.FullName
    $binDest = Join-Path $toolsRoot "bin"
    try {
        if (Test-Path -LiteralPath $toolsRoot) {
            Remove-Item -LiteralPath $toolsRoot -Recurse -Force
        }
        New-Item -ItemType Directory -Path $toolsRoot -Force | Out-Null
        Copy-Item -LiteralPath $binSource -Destination $binDest -Recurse -Force
    } catch {
        Fail "Could not install FFmpeg files: $($_.Exception.Message)"
    }
    Add-ToUserPath $binDest
    return (Join-Path $binDest "ffmpeg.exe")
}

function Expand-ZipArchive {
    param(
        [string]$ZipPath,
        [string]$DestinationPath
    )
    Add-Type -AssemblyName System.IO.Compression -ErrorAction SilentlyContinue
    Add-Type -AssemblyName System.IO.Compression.FileSystem -ErrorAction SilentlyContinue
    $destRoot = [IO.Path]::GetFullPath($DestinationPath)
    New-Item -ItemType Directory -Path $destRoot -Force | Out-Null
    $archive = [System.IO.Compression.ZipFile]::OpenRead($ZipPath)
    try {
        foreach ($entry in $archive.Entries) {
            if (-not $entry.Name) {
                $dirTarget = [IO.Path]::GetFullPath((Join-Path $destRoot $entry.FullName))
                if (-not $dirTarget.StartsWith($destRoot, [StringComparison]::OrdinalIgnoreCase)) {
                    throw "Refusing to extract outside destination: $($entry.FullName)"
                }
                New-Item -ItemType Directory -Path $dirTarget -Force | Out-Null
                continue
            }
            $target = [IO.Path]::GetFullPath((Join-Path $destRoot $entry.FullName))
            if (-not $target.StartsWith($destRoot, [StringComparison]::OrdinalIgnoreCase)) {
                throw "Refusing to extract outside destination: $($entry.FullName)"
            }
            $parent = Split-Path -Parent $target
            if ($parent) {
                New-Item -ItemType Directory -Path $parent -Force | Out-Null
            }
            if (Test-Path -LiteralPath $target) {
                Remove-Item -LiteralPath $target -Force
            }
            $entryStream = $entry.Open()
            try {
                $fileStream = [IO.File]::Open($target, [IO.FileMode]::Create, [IO.FileAccess]::Write, [IO.FileShare]::None)
                try {
                    $entryStream.CopyTo($fileStream)
                } finally {
                    $fileStream.Dispose()
                }
            } finally {
                $entryStream.Dispose()
            }
        }
    } finally {
        $archive.Dispose()
    }
}

function Resolve-SourceRoot {
    if ($PSScriptRoot) {
        $candidateWindows = $PSScriptRoot
        if ((Test-Path -LiteralPath (Join-Path $candidateWindows "clippiz_win")) -and
            (Test-Path -LiteralPath (Join-Path $candidateWindows "run_clippiz.py"))) {
            return @{
                Root = (Split-Path -Parent $candidateWindows)
                WindowsDir = $candidateWindows
            }
        }
    }
    if ($script:EmbeddedPayloadBase64) {
        $temp = Join-Path ([IO.Path]::GetTempPath()) ("clippiz-payload-" + [guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Path $temp -Force | Out-Null
        $script:PayloadTempDir = $temp
        try {
            $zip = Join-Path $temp "payload.zip"
            $bytes = [Convert]::FromBase64String([string]$script:EmbeddedPayloadBase64)
            [IO.File]::WriteAllBytes($zip, $bytes)
            $extract = Join-Path $temp "extracted"
            Expand-ZipArchive -ZipPath $zip -DestinationPath $extract
        } catch {
            Fail "Could not unpack the embedded Clippiz payload: $($_.Exception.Message)"
        }
        return @{
            Root = $extract
            WindowsDir = (Join-Path $extract "windows")
        }
    }
    return $null
}

function New-ClippizShortcut {
    param(
        [string]$LinkPath,
        [string]$TargetPath,
        [string]$Arguments,
        [string]$WorkingDirectory,
        [string]$IconPath
    )
    $parent = Split-Path -Parent $LinkPath
    if (-not (Test-Path -LiteralPath $parent)) {
        New-Item -ItemType Directory -Path $parent -Force | Out-Null
    }
    $shell = New-Object -ComObject WScript.Shell
    $shortcut = $shell.CreateShortcut($LinkPath)
    $shortcut.TargetPath = $TargetPath
    if ($Arguments) { $shortcut.Arguments = $Arguments }
    if ($WorkingDirectory) { $shortcut.WorkingDirectory = $WorkingDirectory }
    $shortcut.Description = "Clippiz game clipping app"
    if ($IconPath -and (Test-Path -LiteralPath $IconPath)) {
        $shortcut.IconLocation = "$IconPath,0"
    }
    $shortcut.Save()
}

try {
    if (-not $InstallDir) {
        $InstallDir = Join-Path $env:LOCALAPPDATA "Programs\Clippiz"
    }
    $InstallDir = [IO.Path]::GetFullPath($InstallDir)

    Write-Host ""
    Write-Host "Clippiz one-step installer for Windows" -ForegroundColor White
    Write-Host "Install folder: $InstallDir"
    Write-Host ""

    $sourceInfo = Resolve-SourceRoot
    if (-not $sourceInfo) {
        Fail "Clippiz files were not found next to this script. Run windows\install.ps1 from the Clippiz folder, or build ClippizInstaller.exe with windows\build_installer.ps1."
    }
    $SourceRoot = $sourceInfo.Root
    $SourceWindows = $sourceInfo.WindowsDir

    Write-Step "Checking Python..."
    $PythonExe = Find-Python
    if (-not $PythonExe) {
        Install-PythonDirect
        $PythonExe = Find-Python
        if (-not $PythonExe) {
            Fail "Python 3.10+ was not found after installation. Install it from https://www.python.org/downloads/ and run this installer again."
        }
    }
    Write-Ok "Python: $PythonExe"

    $ObsExe = $null
    if (-not $InstallObs) {
        Write-Step "Skipping optional OBS Studio install (built-in FFmpeg capture needs no OBS; pass -InstallObs to install legacy OBS)."
    } else {
        Write-Step "Checking OBS Studio..."
        $ObsExe = Find-Obs
        if (-not $ObsExe) {
            Install-ObsDirect
            Refresh-ProcessPath
            $ObsExe = Find-Obs
            if (-not $ObsExe) {
                Fail "OBS Studio was not found after installation. Install it from https://obsproject.com/ and run this installer again."
            }
        }
        Write-Ok "OBS Studio: $ObsExe"
    }

    $FfmpegExe = $null
    if ($NoFfmpeg) {
        Write-Step "Skipping FFmpeg install (-NoFfmpeg)."
        Write-Warn "FFmpeg is required for built-in capture. Install FFmpeg and add it to PATH before starting capture."
    } else {
        Write-Step "Checking FFmpeg..."
        $FfmpegExe = Find-Ffmpeg
        if (-not $FfmpegExe) {
            $FfmpegExe = Install-FfmpegDirect -InstallDir $InstallDir
            Refresh-ProcessPath
            if (-not (Test-Path -LiteralPath $FfmpegExe -PathType Leaf)) {
                $FfmpegExe = Find-Ffmpeg
            }
        }
        if ($FfmpegExe) {
            Add-ToUserPath (Split-Path -Parent $FfmpegExe)
            Write-Ok "FFmpeg: $FfmpegExe"
        } else {
            Write-Warn "FFmpeg was not found. FFmpeg is required for built-in capture, thumbnails, and custom sounds."
        }
    }

    Write-Step "Installing Clippiz application files..."
    $AppDir = Join-Path $InstallDir "app"
    $VenvDir = Join-Path $InstallDir ".venv"
    try {
        if (Test-Path -LiteralPath $AppDir) {
            Remove-Item -LiteralPath $AppDir -Recurse -Force
        }
    } catch {
        Fail "Could not replace $AppDir. Close Clippiz if it is running and try again: $($_.Exception.Message)"
    }
    New-Item -ItemType Directory -Path (Join-Path $AppDir "windows") -Force | Out-Null
    New-Item -ItemType Directory -Path (Join-Path $AppDir "src\clippiz") -Force | Out-Null

    $required = @(
        (Join-Path $SourceWindows "clippiz_win"),
        (Join-Path $SourceWindows "run_clippiz.py"),
        (Join-Path $SourceWindows "requirements.txt"),
        (Join-Path $SourceRoot "src\clippiz\__init__.py"),
        (Join-Path $SourceRoot "src\clippiz\categories.py"),
        (Join-Path $SourceRoot "src\clippiz\paths.py"),
        (Join-Path $SourceRoot "src\clippiz\safe_fs.py"),
        (Join-Path $SourceRoot "src\clippiz\trim.py"),
        (Join-Path $SourceRoot "src\clippiz\frame.py"),
        (Join-Path $SourceRoot "src\clippiz\merge.py"),
        (Join-Path $SourceRoot "src\clippiz\theme_config.py"),
        (Join-Path $SourceRoot "src\clippiz\assets"),
        (Join-Path $SourceRoot "upgrades")
    )
    foreach ($path in $required) {
        if (-not (Test-Path -LiteralPath $path)) {
            Fail "Install source is incomplete (missing $path)."
        }
    }

    Copy-Item -LiteralPath (Join-Path $SourceWindows "clippiz_win") -Destination (Join-Path $AppDir "windows\clippiz_win") -Recurse -Force
    Copy-Item -LiteralPath (Join-Path $SourceWindows "run_clippiz.py") -Destination (Join-Path $AppDir "windows\run_clippiz.py") -Force
    Copy-Item -LiteralPath (Join-Path $SourceWindows "requirements.txt") -Destination (Join-Path $AppDir "windows\requirements.txt") -Force
    $iconSource = Join-Path $SourceWindows "clippiz.ico"
    if (Test-Path -LiteralPath $iconSource) {
        Copy-Item -LiteralPath $iconSource -Destination (Join-Path $AppDir "windows\clippiz.ico") -Force
    }
    $winReadme = Join-Path $SourceWindows "README.md"
    if (Test-Path -LiteralPath $winReadme) {
        Copy-Item -LiteralPath $winReadme -Destination (Join-Path $AppDir "windows\README.md") -Force
    }
    foreach ($name in @("__init__.py", "categories.py", "paths.py", "safe_fs.py", "trim.py", "frame.py", "merge.py", "theme_config.py")) {
        Copy-Item -LiteralPath (Join-Path $SourceRoot "src\clippiz\$name") -Destination (Join-Path $AppDir "src\clippiz\$name") -Force
    }
    Copy-Item -LiteralPath (Join-Path $SourceRoot "src\clippiz\assets") -Destination (Join-Path $AppDir "src\clippiz\assets") -Recurse -Force
    Copy-Item -LiteralPath (Join-Path $SourceRoot "upgrades") -Destination (Join-Path $AppDir "upgrades") -Recurse -Force

    foreach ($doc in @("LICENSE", "THIRD_PARTY_NOTICES.md")) {
        $docSource = Join-Path $SourceRoot $doc
        if (Test-Path -LiteralPath $docSource) {
            Copy-Item -LiteralPath $docSource -Destination (Join-Path $InstallDir $doc) -Force
        }
    }

    $cacheDirs = @(Get-ChildItem -LiteralPath $AppDir -Recurse -Directory -Force -ErrorAction SilentlyContinue |
        Where-Object { $_.Name -eq "__pycache__" })
    foreach ($dir in $cacheDirs) {
        Remove-Item -LiteralPath $dir.FullName -Recurse -Force -ErrorAction SilentlyContinue
    }
    $pycFiles = @(Get-ChildItem -LiteralPath $AppDir -Recurse -Filter "*.pyc" -Force -ErrorAction SilentlyContinue)
    foreach ($file in $pycFiles) {
        Remove-Item -LiteralPath $file.FullName -Force -ErrorAction SilentlyContinue
    }
    Write-Ok "Application files copied to $AppDir"

    Write-Step "Creating private Python environment..."
    try {
        if (Test-Path -LiteralPath $VenvDir) {
            Remove-Item -LiteralPath $VenvDir -Recurse -Force
        }
    } catch {
        Fail "Could not replace $VenvDir. Close Clippiz if it is running and try again: $($_.Exception.Message)"
    }
    & $PythonExe -m venv $VenvDir
    $VenvPython = Join-Path $VenvDir "Scripts\python.exe"
    $VenvPythonw = Join-Path $VenvDir "Scripts\pythonw.exe"
    if ($LASTEXITCODE -ne 0 -or -not (Test-Path -LiteralPath $VenvPython)) {
        Fail "Could not create the Python virtual environment at $VenvDir."
    }

    Write-Step "Installing Python packages (PySide6, websocket-client, pip)..."
    & $VenvPython -m pip install --upgrade pip --disable-pip-version-check --no-warn-script-location
    if ($LASTEXITCODE -ne 0) {
        Fail "Could not upgrade pip. Check your internet connection and try again."
    }
    & $VenvPython -m pip install -r (Join-Path $AppDir "windows\requirements.txt") --disable-pip-version-check --no-warn-script-location
    if ($LASTEXITCODE -ne 0) {
        Fail "Could not install Clippiz Python packages. Check your internet connection and try again."
    }
    & $VenvPython -c "import PySide6, websocket" 2>$null
    if ($LASTEXITCODE -ne 0) {
        Fail "Python packages installed but could not be imported. Re-run this installer."
    }
    Write-Ok "Python environment ready"

    $RunScript = Join-Path $AppDir "windows\run_clippiz.py"
    $IconPath = Join-Path $AppDir "windows\clippiz.ico"
    $workingDir = Split-Path -Parent $RunScript
    $runArgs = '"' + $RunScript + '"'

    # Double-click/CLI helper launchers inside the install folder. These use
    # paths relative to the installer folder (%~dp0) so the ASCII batch files
    # stay valid even when the install path contains non-ASCII characters.
    $guiLauncher = "@echo off`r`nsetlocal`r`nstart `"`" `"%~dp0.venv\Scripts\pythonw.exe`" `"%~dp0app\windows\run_clippiz.py`" %*`r`n"
    Set-Content -LiteralPath (Join-Path $InstallDir "Clippiz.cmd") -Value $guiLauncher -Encoding ASCII
    $cliLauncher = "@echo off`r`nsetlocal`r`n`"%~dp0.venv\Scripts\python.exe`" `"%~dp0app\windows\run_clippiz.py`" %*`r`n"
    Set-Content -LiteralPath (Join-Path $InstallDir "ClippizCLI.cmd") -Value $cliLauncher -Encoding ASCII

    if (-not $NoStartMenuShortcut) {
        $startDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Clippiz"
        New-ClippizShortcut -LinkPath (Join-Path $startDir "Clippiz.lnk") -TargetPath $VenvPythonw -Arguments $runArgs -WorkingDirectory $workingDir -IconPath $IconPath
        New-ClippizShortcut -LinkPath (Join-Path $startDir "Clippiz Tray.lnk") -TargetPath $VenvPythonw -Arguments ($runArgs + " --minimized") -WorkingDirectory $workingDir -IconPath $IconPath
        Write-Ok "Start Menu shortcuts created"
    }
    if (-not $NoDesktopShortcut) {
        $desktop = [Environment]::GetFolderPath("Desktop")
        if ($desktop) {
            New-ClippizShortcut -LinkPath (Join-Path $desktop "Clippiz.lnk") -TargetPath $VenvPythonw -Arguments $runArgs -WorkingDirectory $workingDir -IconPath $IconPath
            Write-Ok "Desktop shortcut created"
        }
    }
    if ($StartWithWindows) {
        $runKey = "HKCU:\Software\Microsoft\Windows\CurrentVersion\Run"
        if (-not (Test-Path -LiteralPath $runKey)) {
            New-Item -Path $runKey -Force | Out-Null
        }
        $startupCommand = '"' + $VenvPythonw + '" "' + $RunScript + '" --minimized'
        New-ItemProperty -Path $runKey -Name "Clippiz" -Value $startupCommand -PropertyType String -Force | Out-Null
        # Keep config.json in sync so the first Settings Apply keeps startup
        # enabled instead of the checkbox showing false and removing the Run key.
        $configDir = Join-Path $env:LOCALAPPDATA "Clippiz"
        $configPath = Join-Path $configDir "config.json"
        try {
            New-Item -ItemType Directory -Path $configDir -Force | Out-Null
            $configObj = @{}
            if (Test-Path -LiteralPath $configPath) {
                $parsedConfig = Get-Content -LiteralPath $configPath -Raw -Encoding UTF8 | ConvertFrom-Json
                if ($parsedConfig) {
                    foreach ($prop in $parsedConfig.PSObject.Properties) {
                        $configObj[$prop.Name] = $prop.Value
                    }
                }
            }
            $configObj["start_with_windows"] = $true
            $configJson = $configObj | ConvertTo-Json -Depth 20
            $utf8NoBom = New-Object System.Text.UTF8Encoding($false)
            [System.IO.File]::WriteAllText($configPath, $configJson, $utf8NoBom)
        } catch {
            Fail "Start with Windows registry entry was written but config.json could not be updated: $($_.Exception.Message)"
        }
        # Remove any legacy Startup-folder shortcut so Settings and -StartWithWindows
        # use the same HKCU Run mechanism (and unchecking Settings disables it).
        $legacyStartup = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup\Clippiz.lnk"
        if (Test-Path -LiteralPath $legacyStartup) {
            Remove-Item -LiteralPath $legacyStartup -Force -ErrorAction SilentlyContinue
        }
        Write-Ok "Start with Windows enabled (starts minimized in the tray)"
    }

    $clipsDir = Join-Path $env:USERPROFILE "Videos\Clippiz"
    New-Item -ItemType Directory -Path $clipsDir -Force | Out-Null

    Write-Host ""
    Write-Host "Clippiz installed successfully!" -ForegroundColor Green
    Write-Host "  App folder: $InstallDir"
    Write-Host "  Clips folder: $clipsDir"
    Write-Host ""
    Write-Host "Getting started with built-in capture:" -ForegroundColor White
    Write-Host "  1. Open Clippiz and click Start Capture. Clippiz records your desktop with FFmpeg; no OBS needed."
    Write-Host "  2. Click Save Clip or press Ctrl+Shift+S to save the replay buffer as a clip."
    Write-Host "  3. Adjust buffer length, FPS, bitrate, and audio/mic devices in Settings."
    Write-Host "     Clips are saved to: $clipsDir"
    Write-Host ""
    if ($ObsExe) {
        Write-Host "Optional legacy OBS backend detected:" -ForegroundColor White
        Write-Host "  To use OBS instead of built-in capture, enable OBS WebSocket + Replay Buffer and choose"
        Write-Host "  OBS Studio (legacy) in Clippiz Settings."
        Write-Host ""
    }

    if (-not $NoLaunch) {
        Write-Step "Launching Clippiz..."
        Start-Process -FilePath $VenvPythonw -ArgumentList $runArgs -WorkingDirectory $workingDir
    }
} finally {
    Remove-InstallTemp
}
