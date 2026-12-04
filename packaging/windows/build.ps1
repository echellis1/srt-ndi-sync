# Build the portable Windows folder: dist\SrtSync\ (and dist\SrtSync-windows-x64.zip).
#
#   powershell -ExecutionPolicy Bypass -File packaging\windows\build.ps1
#
# Needs Python 3.12 (x64) on PATH to run pip and PyInstaller. The result holds:
#   SrtSync.exe          launcher (opens the admin page)
#   python\              Python 3.12 embeddable + fastapi, uvicorn and the
#                        GStreamer pip wheels (SRT, MPEG-TS, D3D11/NVIDIA decoders, NDI plugin)
#   app\srtsync\         this app
# The NDI runtime is not bundled: install NDI Tools (https://ndi.video/tools/).
$ErrorActionPreference = "Stop"
$PyVersion = if ($env:PY_EMBED_VERSION) { $env:PY_EMBED_VERSION } else { "3.12.10" }
$Root = Resolve-Path "$PSScriptRoot\..\.."
$Out = Join-Path $Root "dist\SrtSync"
$Work = Join-Path $Root "build\windows"

Remove-Item -Recurse -Force $Out, $Work -ErrorAction SilentlyContinue
New-Item -ItemType Directory -Force $Out, $Work | Out-Null

Write-Host "Python $PyVersion embeddable..."
$zip = Join-Path $Work "python-embed.zip"
Invoke-WebRequest "https://www.python.org/ftp/python/$PyVersion/python-$PyVersion-embed-amd64.zip" -OutFile $zip
Expand-Archive $zip -DestinationPath "$Out\python"

# The ._pth file decides sys.path for the embeddable Python: add site-packages and the app.
$pth = Get-ChildItem "$Out\python\python3*._pth" | Select-Object -First 1
$stdzip = (Get-ChildItem "$Out\python\python3*.zip" | Select-Object -First 1).Name
Set-Content -Encoding ascii $pth.FullName @"
$stdzip
.
Lib\site-packages
..\app
import site
"@

Write-Host "Installing fastapi, uvicorn and GStreamer wheels..."
$reqs = Get-Content (Join-Path $Root "requirements.txt") | Where-Object { $_ -notmatch "^\s*(#|pytest|$)" }
$reqs | Set-Content (Join-Path $Work "requirements-win.txt")
python -m pip install --disable-pip-version-check --no-compile `
  --target "$Out\python\Lib\site-packages" -r (Join-Path $Work "requirements-win.txt")

Write-Host "Copying the app..."
New-Item -ItemType Directory -Force "$Out\app" | Out-Null
Copy-Item -Recurse (Join-Path $Root "srtsync") "$Out\app\srtsync"
Get-ChildItem -Recurse -Directory "$Out\app" -Filter __pycache__ | Remove-Item -Recurse -Force
Copy-Item (Join-Path $Root "packaging\windows\README.txt") $Out

Write-Host "Building SrtSync.exe..."
python -m pip install --disable-pip-version-check pyinstaller
python -m PyInstaller --onefile --console --name SrtSync --distpath $Out `
  --workpath (Join-Path $Work "pyi") --specpath $Work (Join-Path $Root "packaging\windows\launcher.py")

Write-Host "Zipping..."
$zipOut = Join-Path $Root "dist\SrtSync-windows-x64.zip"
Remove-Item -Force $zipOut -ErrorAction SilentlyContinue
Compress-Archive -Path $Out -DestinationPath $zipOut
Write-Host "Done: $Out and $zipOut"
