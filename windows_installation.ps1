# Run from PowerShell: .\windows_installation.ps1
$ErrorActionPreference = 'Stop'
Push-Location $PSScriptRoot
try {
    python -m venv .venv
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the Python virtual environment.' }
    & .\.venv\Scripts\python.exe -m pip install -r requirements.txt
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
    if (-not (Get-Command pdflatex -ErrorAction SilentlyContinue)) {
        Write-Warning 'Install a TeX distribution providing pdflatex, then restart your terminal. See README.md.'
    }
    Write-Host 'Start: .\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000'
    Write-Host 'Open http://127.0.0.1:8000 in your browser.'
} finally {
    Pop-Location
}
