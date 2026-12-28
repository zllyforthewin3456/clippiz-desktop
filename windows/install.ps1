#Requires -Version 5.1
<#
.SYNOPSIS
    One-step installer for Clippiz for Windows (OBS-backed).

.DESCRIPTION
    Installs missing prerequisites (Python 3.12, OBS Studio, FFmpeg) through
    winget, installs Clippiz under %LOCALAPPDATA%\Programs\Clippiz, installs
    Python dependencies into a private virtual environment, and creates
    Desktop and Start Menu shortcuts. No files are installed system-wide by
    this script; winget may show a UAC prompt for OBS/Python.

.PARAMETER InstallDir
    Clippiz application folder (default: %LOCALAPPDATA%\Programs\Clippiz).

.PARAMETER NoObs
    Skip installing OBS Studio (use when OBS is already installed).

.PARAMETER NoFfmpeg
    Skip installing FFmpeg (thumbnails/custom sounds need it; built-in sounds work).

.PARAMETER NoDesktopShortcut
    Do not create a Desktop shortcut.

.PARAMETER NoStartMenuShortcut
    Do not create Start Menu shortcuts.

.PARAMETER NoLaunch
    Do not launch Clippiz after installation.

.PARAMETER StartWithWindows
    Also create a Startup shortcut that launches Clippiz minimized to tray.

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File windows\install.ps1

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File windows\install.ps1 -NoObs -NoLaunch
#>
[CmdletBinding()]
param(
    [string]$InstallDir = "",
    [switch]$NoObs,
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

function Remove-PayloadTemp {
    if ($script:PayloadTempDir) {
        try {
            Remove-Item -LiteralPath $script:PayloadTempDir -Recurse -Force -ErrorAction SilentlyContinue
        } catch {
        }
        $script:PayloadTempDir = $null
    }
}

function Fail {
    param([string]$Message)
    Write-Host "ERROR: $Message" -ForegroundColor Red
    Remove-PayloadTemp
    exit 1
}

function Refresh-ProcessPath {
    $machinePath = [Environment]::GetEnvironmentVariable("Path", "Machine")
    $userPath = [Environment]::GetEnvironmentVariable("Path", "User")
    $parts = @()
    foreach ($value in @($machinePath, $userPath)) {
        if ($value) { $parts += $value }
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

function Get-WingetPath {
    $cmd = Get-Command winget.exe -ErrorAction SilentlyContinue
    if (-not $cmd) { $cmd = Get-Command winget -ErrorAction SilentlyContinue }
    if ($cmd) { return $cmd.Source }
    return $null
}

function Install-WingetPackage {
    param([string]$Id, [string]$Name)
    $winget = Get-WingetPath
    if (-not $winget) {
        Fail "winget is required to install $Name automatically. Update 'App Installer' from the Microsoft Store or install $Name manually, then run this installer again."
    }
    Write-Step "Installing $Name via winget ($Id)..."
    $silentArgs = @(
        "install", "--id", $Id, "--exact", "--source", "winget",
        "--accept-package-agreements", "--accept-source-agreements",
        "--silent", "--disable-interactivity"
    )
    & $winget @silentArgs
    $code = $LASTEXITCODE
    if ($code -ne 0) {
        Write-Warn "winget returned exit code $code for $Name; retrying without --silent..."
        $normalArgs = @(
            "install", "--id", $Id, "--exact", "--source", "winget",
            "--accept-package-agreements", "--accept-source-agreements",
            "--disable-interactivity"
        )
        & $winget @normalArgs
    }
    Refresh-ProcessPath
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
            Expand-Archive -Path $zip -DestinationPath $extract -Force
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
        Install-WingetPackage -Id "Python.Python.3.12" -Name "Python 3.12"
        $PythonExe = Find-Python
        if (-not $PythonExe) {
            Fail "Python 3.10+ was not found after installation. Install it from https://www.python.org/downloads/ and run this installer again."
        }
    }
    Write-Ok "Python: $PythonExe"

    if ($NoObs) {
        Write-Step "Skipping OBS Studio install (-NoObs)."
    } else {
        Write-Step "Checking OBS Studio..."
        $ObsExe = Find-Obs
        if (-not $ObsExe) {
            Install-WingetPackage -Id "OBSProject.OBSStudio" -Name "OBS Studio"
            $ObsExe = Find-Obs
            if (-not $ObsExe) {
                Fail "OBS Studio was not found after installation. Install it from https://obsproject.com/ and run this installer again."
            }
        }
        Write-Ok "OBS Studio: $ObsExe"
    }

    if ($NoFfmpeg) {
        Write-Step "Skipping FFmpeg install (-NoFfmpeg)."
        $FfmpegExe = $null
    } else {
        Write-Step "Checking FFmpeg..."
        $FfmpegExe = Find-Ffmpeg
        if (-not $FfmpegExe) {
            Install-WingetPackage -Id "Gyan.FFmpeg" -Name "FFmpeg"
            $FfmpegExe = Find-Ffmpeg
        }
        if ($FfmpegExe) {
            Add-ToUserPath (Split-Path -Parent $FfmpegExe)
            Write-Ok "FFmpeg: $FfmpegExe"
        } else {
            Write-Warn "FFmpeg was not found. Thumbnails and custom sounds need FFmpeg on PATH."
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
        (Join-Path $SourceRoot "src\clippiz\assets")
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
    foreach ($name in @("__init__.py", "categories.py", "paths.py")) {
        Copy-Item -LiteralPath (Join-Path $SourceRoot "src\clippiz\$name") -Destination (Join-Path $AppDir "src\clippiz\$name") -Force
    }
    Copy-Item -LiteralPath (Join-Path $SourceRoot "src\clippiz\assets") -Destination (Join-Path $AppDir "src\clippiz\assets") -Recurse -Force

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

    # Double-click/CLI helper launchers inside the install folder.
    $cmdEscape = { param($value) $value.Replace("%", "%%") }
    $guiLauncher = "@echo off`r`nstart `"`" `"$(& $cmdEscape $VenvPythonw)`" `"$(& $cmdEscape $RunScript)`" %*`r`n"
    Set-Content -LiteralPath (Join-Path $InstallDir "Clippiz.cmd") -Value $guiLauncher -Encoding ASCII
    $cliLauncher = "@echo off`r`n`"$(& $cmdEscape $VenvPython)`" `"$(& $cmdEscape $RunScript)`" %*`r`n"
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
        $startup = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup"
        New-ClippizShortcut -LinkPath (Join-Path $startup "Clippiz.lnk") -TargetPath $VenvPythonw -Arguments ($runArgs + " --minimized") -WorkingDirectory $workingDir -IconPath $IconPath
        Write-Ok "Startup shortcut created (starts minimized in the tray)"
    }

    $clipsDir = Join-Path $env:USERPROFILE "Videos\Clippiz"
    New-Item -ItemType Directory -Path $clipsDir -Force | Out-Null

    Write-Host ""
    Write-Host "Clippiz installed successfully!" -ForegroundColor Green
    Write-Host "  App folder: $InstallDir"
    Write-Host "  Clips folder: $clipsDir"
    Write-Host ""
    Write-Host "One-time OBS setup:" -ForegroundColor White
    Write-Host "  1. Open OBS Studio -> Tools -> WebSocket Server Settings -> enable the WebSocket server (port 4455)."
    Write-Host "  2. OBS Settings -> Output -> Output Mode: Advanced -> Replay Buffer: enable it and set"
    Write-Host "     Replay Buffer Directory to: $clipsDir"
    Write-Host "  3. Open Clippiz -> Settings -> enter the OBS password if you set one, then click Start Capture."
    Write-Host ""

    if (-not $NoLaunch) {
        Write-Step "Launching Clippiz..."
        Start-Process -FilePath $VenvPythonw -ArgumentList $runArgs -WorkingDirectory $workingDir
    }
} finally {
    Remove-PayloadTemp
}
