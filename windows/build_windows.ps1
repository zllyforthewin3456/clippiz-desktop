# Build a standalone single-file Windows Clippiz.exe using PyInstaller.
# Bundles Python, PySide6, websocket-client, Clippiz assets, and FFmpeg tools
# (ffmpeg/ffprobe/ffplay) so the resulting Clippiz.exe needs no installation
# and no internet connection. Run on Windows after installing Python 3.10+.
$ErrorActionPreference = "Stop"
$WindowsDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$Root = Split-Path -Parent $WindowsDir

Set-Location $Root
python -m pip install --upgrade pip
python -m pip install -r windows\requirements.txt pyinstaller

$BuildDir = Join-Path $Root "dist\windows"
$WorkDir = Join-Path $WindowsDir "build"
$SpecDir = Join-Path $WindowsDir "build"

$IconPath = Join-Path $WindowsDir "clippiz.ico"
$IconArgs = @()
if (Test-Path $IconPath) {
    $IconArgs = @("--icon", $IconPath)
}

$FfmpegDirs = New-Object System.Collections.Generic.List[string]
$ffmpegCmd = Get-Command ffmpeg.exe -ErrorAction SilentlyContinue
if ($ffmpegCmd) {
    $FfmpegDirs.Add((Split-Path -Parent $ffmpegCmd.Source))
}
$installerFfmpegDir = Join-Path $env:LOCALAPPDATA "Programs\Clippiz\tools\ffmpeg\bin"
if (Test-Path -LiteralPath $installerFfmpegDir) {
    $FfmpegDirs.Add($installerFfmpegDir)
}
$FfmpegBinArgs = @()
foreach ($tool in @("ffmpeg.exe", "ffprobe.exe", "ffplay.exe")) {
    $found = $null
    foreach ($dir in $FfmpegDirs) {
        $candidate = Join-Path $dir $tool
        if (Test-Path -LiteralPath $candidate -PathType Leaf) {
            $found = $candidate
            break
        }
    }
    if ($found) {
        $FfmpegBinArgs += @("--add-binary", "$found;.")
    } elseif ($tool -eq "ffmpeg.exe") {
        Write-Warning "ffmpeg.exe was not found on PATH or in the Clippiz install folder; the built Clippiz.exe will need FFmpeg installed separately."
    }
}

python -m PyInstaller `
    --noconfirm `
    --clean `
    --windowed `
    --onefile `
    --name "Clippiz" `
    --distpath $BuildDir `
    --workpath $WorkDir `
    --specpath $SpecDir `
    --paths (Join-Path $Root "src") `
    --paths $WindowsDir `
    --hidden-import "clippiz" `
    --hidden-import "clippiz.categories" `
    --hidden-import "clippiz.paths" `
    --hidden-import "clippiz.safe_fs" `
    --hidden-import "clippiz.trim" `
    --hidden-import "clippiz.frame" `
    --hidden-import "clippiz.merge" `
    --hidden-import "clippiz.theme_config" `
    --hidden-import "clippiz_win.auto_category" `
    --hidden-import "clippiz_win.backend" `
    --hidden-import "clippiz_win.config" `
    --hidden-import "clippiz_win.console" `
    --hidden-import "clippiz_win.controller" `
    --hidden-import "clippiz_win.diagnostics" `
    --hidden-import "clippiz_win.favorites" `
    --hidden-import "clippiz_win.hotkey" `
    --hidden-import "clippiz_win.instance" `
    --hidden-import "clippiz_win.library" `
    --hidden-import "clippiz_win.maintenance" `
    --hidden-import "clippiz_win.native_capture" `
    --hidden-import "clippiz_win.obs" `
    --hidden-import "clippiz_win.paths" `
    --hidden-import "clippiz_win.player_state" `
    --hidden-import "clippiz_win.player_utils" `
    --hidden-import "clippiz_win.profiles" `
    --hidden-import "clippiz_win.share" `
    --hidden-import "clippiz_win.smoke" `
    --hidden-import "clippiz_win.sounds" `
    --hidden-import "clippiz_win.trash" `
    --hidden-import "clippiz_win.winutil" `
    --hidden-import "clippiz_win.ui.category_style_dialog" `
    --hidden-import "clippiz_win.ui.clip_grid" `
    --hidden-import "clippiz_win.ui.hotkey_filter" `
    --hidden-import "clippiz_win.ui.main_window" `
    --hidden-import "clippiz_win.ui.message_dialogs" `
    --hidden-import "clippiz_win.ui.move_dialog" `
    --hidden-import "clippiz_win.ui.player" `
    --hidden-import "clippiz_win.ui.profile_dialog" `
    --hidden-import "clippiz_win.ui.rename_clip_dialog" `
    --hidden-import "clippiz_win.ui.settings_dialog" `
    --hidden-import "clippiz_win.ui.theme" `
    --hidden-import "clippiz_win.ui.trim_dialog" `
    --hidden-import "websocket" `
    --collect-submodules "websocket" `
    --hidden-import "winreg" `
    --hidden-import "winsound" `
    --add-data "$(Join-Path $Root 'src\clippiz\assets');assets" `
    --add-data "$(Join-Path $Root 'upgrades');upgrades" `
    @FfmpegBinArgs `
    @IconArgs `
    (Join-Path $WindowsDir "run_clippiz.py")

Write-Host "Built: $BuildDir\Clippiz.exe"
