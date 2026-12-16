$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot

if (-not (Test-Path '.venv-windows\Scripts\python.exe')) {
    py -3.11 -m venv .venv-windows
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the Windows Python 3.11 environment.' }
}
$python = Join-Path $PSScriptRoot '.venv-windows\Scripts\python.exe'
& $python -m pip install -r requirements-desktop.txt
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }

# One-folder builds avoid unpacking the entire app on each launch. Do not
# distribute just the exe: the accompanying _internal folder is required.
& $python -m PyInstaller --noconfirm --clean --windowed --onedir `
    --name AstroTrade --collect-all webview --collect-all pythonnet `
    --collect-all clr_loader --hidden-import uvicorn.logging `
    --hidden-import uvicorn.loops.auto --hidden-import uvicorn.loops.asyncio `
    --hidden-import uvicorn.protocols.http.auto --hidden-import uvicorn.protocols.http.h11_impl `
    --hidden-import uvicorn.lifespan.on desktop_astro_trade.py
if ($LASTEXITCODE -ne 0) { throw 'PyInstaller failed.' }

# This starts the bundled server and verifies the app and an API endpoint.
$process = Start-Process -FilePath "$PSScriptRoot\dist\AstroTrade\AstroTrade.exe" -ArgumentList '--smoke-test' -Wait -PassThru
if ($process.ExitCode -ne 0) { throw "Packaged smoke test failed ($($process.ExitCode))." }
Write-Host 'Build complete: dist\AstroTrade\AstroTrade.exe (keep the whole AstroTrade folder).'
