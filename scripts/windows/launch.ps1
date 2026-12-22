param(
    [switch]$SkipBuild,
    [int]$Port = 8081
)

$ErrorActionPreference = "Stop"
$Root = (Resolve-Path (Join-Path $PSScriptRoot "..\..")).Path
$LogDir = Join-Path $Root ".runtime"
$Log = Join-Path $LogDir "launcher.log"
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null

function Write-LauncherLog([string]$Message) {
    $line = "{0} {1}" -f (Get-Date -Format "yyyy-MM-dd HH:mm:ss"), $Message
    Add-Content -Path $Log -Value $line -Encoding UTF8
}

function Test-SipilotReady {
    try {
        $response = Invoke-WebRequest "http://127.0.0.1:$Port/api/v1/health/ready" -UseBasicParsing -TimeoutSec 3
        return $response.StatusCode -eq 200
    }
    catch {
        return $false
    }
}

try {
    $Host.UI.RawUI.WindowTitle = "SI PILOT"
    Write-LauncherLog "Démarrage du lanceur."

    $existing = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue
    if ($existing) {
        if (Test-SipilotReady) {
            Start-Process "http://127.0.0.1:$Port"
            Write-Host "SI PILOT est déjà démarré. Ouverture du navigateur..."
            Write-LauncherLog "Instance saine détectée sur $Port, ouverture du navigateur."
            Start-Sleep -Seconds 2
            exit 0
        }

        Write-Host "Une ancienne instance ne répond pas. Arrêt en cours..."
        Write-LauncherLog "Listener $Port non sain, arrêt forcé."
        $existing |
            Select-Object -ExpandProperty OwningProcess -Unique |
            ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }
        Start-Sleep -Seconds 2
    }

    Write-Host "Démarrage de SI PILOT..."
    if (-not $SkipBuild) {
        Write-Host "Compilation du frontend : comptez 30 à 60 secondes."
    }
    Write-LauncherLog "Lancement de start-app.ps1 (SkipBuild=$SkipBuild)."
    if ($SkipBuild) {
        & (Join-Path $PSScriptRoot "start-app.ps1") -OpenBrowser -SkipBuild -Port $Port
    }
    else {
        & (Join-Path $PSScriptRoot "start-app.ps1") -OpenBrowser -Port $Port
    }
    Write-LauncherLog "Arrêt de l'application."
}
catch {
    $message = $_.Exception.Message
    Write-LauncherLog "ERREUR : $message"
    Write-Host ""
    Write-Host "ERREUR : $message" -ForegroundColor Red
    Write-Host "Journal : $Log"
    Write-Host "Appuyez sur Entrée pour fermer cette fenêtre..."
    [void](Read-Host)
    exit 1
}
