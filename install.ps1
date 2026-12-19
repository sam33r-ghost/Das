# Das: install on a new Windows PC, in one command, from the project folder.
#
#   powershell -ExecutionPolicy Bypass -File install.ps1
#
# Finds Python 3.13, makes .venv, installs requirements.txt, then hands over to
# setup_das.py, which checks Ollama, the model, the GPU and the launcher and
# asks before changing anything. Running it again on a working setup is safe.

$ErrorActionPreference = "Stop"
Set-Location -Path $PSScriptRoot

function Find-Python313 {
    $candidates = @(
        "$env:LOCALAPPDATA\Programs\Python\Python313\python.exe",
        "$env:ProgramFiles\Python313\python.exe"
    )
    foreach ($path in $candidates) {
        if (Test-Path $path) { return $path }
    }
    $launcher = Get-Command py -ErrorAction SilentlyContinue
    if ($null -ne $launcher) {
        $found = & py -3.13 -c "import sys; print(sys.executable)" 2>$null
        if ($LASTEXITCODE -eq 0 -and $found) { return $found.Trim() }
    }
    return $null
}

Write-Host "Das install" -ForegroundColor Cyan

$venvPython = Join-Path $PSScriptRoot ".venv\Scripts\python.exe"
if (-not (Test-Path $venvPython)) {
    $python = Find-Python313
    if ($null -eq $python) {
        Write-Host "  Python 3.13 is not installed. Install it, then run this again:" -ForegroundColor Yellow
        Write-Host "    winget install Python.Python.3.13"
        Write-Host "  or https://www.python.org/downloads/ (tick 'Add python.exe to PATH')."
        exit 1
    }
    Write-Host "  making .venv with $python"
    & $python -m venv .venv
    if ($LASTEXITCODE -ne 0) { Write-Host "  could not make .venv" -ForegroundColor Red; exit 1 }
    & $venvPython -m pip install --upgrade pip
    & $venvPython -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { Write-Host "  pip install failed" -ForegroundColor Red; exit 1 }
} else {
    Write-Host "  .venv already there"
}

& $venvPython setup_das.py @args
exit $LASTEXITCODE
