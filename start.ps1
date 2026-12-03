# Start the Azisly.ai CRM on this PC: http://localhost:8000
# Run from PowerShell:  D:\Azisly\start.ps1   (keep the window open; press Ctrl+C to stop)
$backend = Join-Path $PSScriptRoot "backend"
$python = Join-Path $backend ".venv\Scripts\python.exe"
if (-not (Test-Path $python)) { Write-Host "Python environment not found at $python"; exit 1 }
$busy = Get-NetTCPConnection -LocalPort 8000 -State Listen -ErrorAction SilentlyContinue
if ($busy) { Write-Host "The CRM is already running at http://localhost:8000"; Start-Process "http://localhost:8000"; exit 0 }
Write-Host "Starting Azisly.ai CRM at http://localhost:8000 ... (Ctrl+C to stop)"
Start-Job -ScriptBlock { Start-Sleep 4; Start-Process "http://localhost:8000" } | Out-Null
Set-Location $backend
& $python -m uvicorn app.main:app --port 8000
