# Build a standalone Windows Clippiz folder/exe using PyInstaller.
# Run from anywhere after installing Python 3.10+ and OBS Studio.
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
    --hidden-import "clippiz.categories" `
    --hidden-import "clippiz.paths" `
    --add-data "$(Join-Path $Root 'src\clippiz\assets');assets" `
    @IconArgs `
    (Join-Path $WindowsDir "run_clippiz.py")

Write-Host "Built: $BuildDir\Clippiz.exe"
