param(
    [switch]$SkipBuild,
    [switch]$OpenBrowser,
    [string]$BindAddress = "127.0.0.1",
    [int]$Port = 8081,
    [string]$PublicUrl = ""
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$Dist = Join-Path $Root "frontend\dist"
$LogDir = Join-Path $Root ".runtime"
$StartupLog = Join-Path $LogDir "launcher.log"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Write-StartupLog([string]$Message) {
    $line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    Add-Content -Path $StartupLog -Value $line -Encoding UTF8
}

Write-Host "Vérification de PostgreSQL..."
Write-StartupLog "PostgreSQL : vérification."
& (Join-Path $PSScriptRoot "start-postgres.ps1")

if (-not $SkipBuild) {
    $npm = Get-Command npm -ErrorAction SilentlyContinue
    if (-not $npm) {
        throw "npm introuvable. Installez Node.js LTS ou exécutez setup-windows.ps1."
    }
    Write-Host "Compilation du frontend..."
    Write-StartupLog "Compilation du frontend : début."
    $buildStarted = Get-Date
    Push-Location (Join-Path $Root "frontend")
    try {
        npm run build
        $buildExit = $LASTEXITCODE
    }
    finally {
        Pop-Location
    }
    $indexFile = Join-Path $Dist "index.html"
    $buildFresh = (Test-Path $indexFile) -and ((Get-Item $indexFile).LastWriteTime -ge $buildStarted.AddSeconds(-2))
    Write-StartupLog "Compilation terminée : code=$buildExit, build_frais=$buildFresh."
    if ($buildExit -ne 0 -and -not $buildFresh) {
        throw "Échec de la compilation du frontend (code $buildExit)."
    }
    if ($buildExit -ne 0) {
        Write-Host "Avertissement : npm a signalé une erreur après une compilation réussie. Le build généré est utilisé."
        Write-StartupLog "Avertissement npm ignoré : build frais présent."
    }
}

if (-not (Test-Path (Join-Path $Dist "index.html"))) {
    throw "Frontend compilé introuvable. Exécutez npm run build dans frontend."
}

$env:SERVE_FRONTEND = "true"
$env:FRONTEND_DIST = $Dist
$env:APP_ENV = "production"
if (-not $PublicUrl) {
    $PublicUrl = "http://127.0.0.1:$Port"
}
$env:PUBLIC_BASE_URL = $PublicUrl
if ($PublicUrl -match '^https://') {
    $env:SECURE_COOKIES = "true"
    $env:TRUST_PROXY_HEADERS = "true"
}
else {
    $env:SECURE_COOKIES = "false"
    $env:TRUST_PROXY_HEADERS = "false"
}

if ($OpenBrowser) {
    $browserCommand = "for (`$i = 0; `$i -lt 120; `$i++) { try { `$r = Invoke-WebRequest 'http://127.0.0.1:$Port/api/v1/health/ready' -UseBasicParsing -TimeoutSec 2; if (`$r.StatusCode -eq 200) { Start-Process '$PublicUrl'; break } } catch {}; Start-Sleep -Milliseconds 1000 }"
    Start-Process powershell.exe -WindowStyle Hidden -ArgumentList "-NoProfile", "-Command", $browserCommand | Out-Null
}

Set-Location (Join-Path $Root "backend")
Write-Host "SI PILOT : $PublicUrl"
Write-Host "Écoute : $BindAddress`:$Port"
Write-Host "Documentation API : $PublicUrl/api/docs"
Write-StartupLog "Démarrage de l'application sur $BindAddress`:$Port."
& .\.venv\Scripts\uvicorn.exe app.main:app --host $BindAddress --port $Port
$appExit = $LASTEXITCODE
Write-StartupLog "Application arrêtée (code $appExit)."
if ($appExit -ne 0) {
    exit $appExit
}
