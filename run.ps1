# Starts everything on this machine: MLflow (5001), Prometheus (9090) and Grafana (3000) in Docker, then the app (8000).
# The first run also installs everything, which takes a few minutes.
# Close the app with Ctrl+C. MLflow stops with it; the Docker containers keep running until: docker compose stop
param([int]$Port = 8000)
Set-Location $PSScriptRoot
$python = ".\.venv\Scripts\python.exe"
$env:PYTHONPATH = "backend"

function Test-Port([int]$Number) { [bool](Get-NetTCPConnection -LocalPort $Number -State Listen -ErrorAction SilentlyContinue) }

if (Test-Port $Port) {
    Write-Host "Port $Port is already in use. Close the other server first (Ctrl+C in its window), then run this again."
    exit 1
}

function Stop-Setup([string]$Message) { Write-Host $Message; exit 1 }

if (-not (Test-Path ".\.venv\ready")) {
    Write-Host "First run: installing the Python packages."
    if (Test-Path $python) { }  # Keep an environment that is already there.
    elseif (Get-Command py -ErrorAction SilentlyContinue) { py -3 -m venv .venv }
    else { python -m venv .venv }
    if (-not (Test-Path $python)) { Stop-Setup "Python was not found. Install Python 3.11 or newer from python.org, then run this again." }
    & $python -m pip install --disable-pip-version-check -q -r backend\requirements.txt
    if ($LASTEXITCODE -ne 0) { Stop-Setup "The Python packages did not install. Check the internet connection and that Python is 3.11 or newer, then run this again." }
    Write-Host "First run: loading the packages once. Windows checks each new file, so this can take several minutes. Later starts are fast."
    & $python -W ignore -c "import mlflow.sklearn, mlflow.server, agartha.main"
    if ($LASTEXITCODE -ne 0) { Stop-Setup "The Python packages did not load. The message above says why." }
    New-Item -ItemType File ".\.venv\ready" -Force | Out-Null
}
if (-not (Test-Path ".\frontend\dist\index.html")) {
    if (-not (Get-Command npx -ErrorAction SilentlyContinue)) { Stop-Setup "Node.js was not found. Install version 22.12 or newer from nodejs.org, then run this again." }
    Write-Host "First run: building the pages."
    Push-Location frontend
    npx -y pnpm@11 install --frozen-lockfile
    if ($LASTEXITCODE -eq 0) { npx -y pnpm@11 build }
    $built = $LASTEXITCODE
    Pop-Location
    if ($built -ne 0) { Stop-Setup "The pages did not build. Check that Node.js is 22.12 or newer (node -v), then run this again." }
}
New-Item -ItemType Directory .agartha -Force | Out-Null

$mlflow = $null
if (-not (Test-Port 5001)) {
    $mlflow = Start-Process $python -PassThru -WindowStyle Hidden -ArgumentList "-m", "mlflow", "server", "--host", "127.0.0.1", "--port", "5001", "--backend-store-uri", "sqlite:///.agartha/mlflow.db"
    Write-Host "Starting MLflow."
    foreach ($i in 1..60) { if (Test-Port 5001) { break }; Start-Sleep 1 }  # It creates its database first, so the app can log to it.
}

$docker = Get-Command docker -ErrorAction SilentlyContinue
if ($docker) { docker compose up -d prometheus grafana }
if (-not $docker -or $LASTEXITCODE -ne 0) { Write-Host "Docker is not running, so Grafana is off. The rest works. Open Docker Desktop and run this again to get it." }

Write-Host "App: http://127.0.0.1:$Port   MLflow: http://localhost:5001   Grafana: http://localhost:3000"
try {
    & $python -W ignore -m uvicorn agartha.main:app --host 127.0.0.1 --port $Port
} finally {
    if ($mlflow) { taskkill /PID $mlflow.Id /T /F | Out-Null }
}
