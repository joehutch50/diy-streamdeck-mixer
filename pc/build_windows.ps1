$ErrorActionPreference = "Stop"

$ProjectRoot = Split-Path -Parent $PSScriptRoot
$DistDir = Join-Path $ProjectRoot "dist"
$BuildDir = Join-Path $ProjectRoot "build"

python -m pip install -r (Join-Path $PSScriptRoot "requirements.txt")
python -m pip install pyinstaller

python -m PyInstaller `
    --noconfirm `
    --clean `
    --onefile `
    --windowed `
    --name BIGMixer `
    --icon (Join-Path $PSScriptRoot "big_mixer.ico") `
    --add-data "$(Join-Path $PSScriptRoot 'big_mixer.ico');." `
    --add-data "$(Join-Path $PSScriptRoot 'big_mixer.png');." `
    --collect-all comtypes `
    --collect-all pycaw `
    --distpath $DistDir `
    --workpath $BuildDir `
    (Join-Path $PSScriptRoot "streamdeck_bg.py")

Write-Host "Built: $(Join-Path $DistDir 'BIGMixer.exe')"
