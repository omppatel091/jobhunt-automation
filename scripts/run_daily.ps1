$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $PSScriptRoot
$Python = Join-Path $Root ".venv\Scripts\python.exe"
$LogDir = Join-Path $Root "data"
$LogFile = Join-Path $LogDir "daily_run.log"

New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
Start-Transcript -Path $LogFile -Force | Out-Null
try {
    Write-Host "[$(Get-Date -Format o)] Running JobHunt daily pipeline in $Root..."
    & $Python -m jobhunt --root $Root fetch --tier all
    & $Python -m jobhunt --root $Root report --hours 24 --send-email
    Write-Host "[$(Get-Date -Format o)] JobHunt daily pipeline complete."
}
finally {
    Stop-Transcript | Out-Null
}
