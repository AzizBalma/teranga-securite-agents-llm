# Active Application Insights : espace Log Analytics plafonné à 0,1 Go par jour (dans l'offre gratuite de 5 Go
# par mois), ressource Application Insights, puis APPLICATIONINSIGHTS_CONNECTION_STRING dans les paramètres
# d'App Service (jamais dans le code). Le site redémarre une fois.
# Prérequis : infra\deployer.ps1 déjà lancé.
#   powershell -ExecutionPolicy Bypass -File infra\activer_suivi.ps1
param([string]$Rg = "rg-boutique", [string]$WebApp = "", [string]$Region = "swedencentral", [switch]$Oui)
$ErrorActionPreference = "Stop"
function Test-Az($Msg) { if ($LASTEXITCODE -ne 0) { Write-Host $Msg -ForegroundColor Red; exit 1 } }

$Fichier = Join-Path $PSScriptRoot "deploiement.txt"
if (-not $WebApp) {
    $l = Get-Content $Fichier -ErrorAction SilentlyContinue | Where-Object { $_ -like "WEBAPP=*" }
    if (-not $l) { Write-Host "Nom de l'application inconnu : lancez d'abord infra\deployer.ps1" -ForegroundColor Red; exit 1 }
    $WebApp = $l.Split("=", 2)[1]
}
$Suffixe = $WebApp.Split("-")[-1]
$LogNom  = "log-teranga-$Suffixe"
$AppiNom = "appi-teranga-$Suffixe"

az account show --query "{abonnement:name}" -o table; Test-Az "Lancez d'abord : az login"
if (-not $Oui) {
    $Rep = Read-Host "Créer $LogNom et $AppiNom dans $Rg pour $WebApp ? (oui/non)"
    if ($Rep -ne "oui") { exit 0 }
}
az extension add --name application-insights --upgrade -o none 2>$null

Write-Host "=== 1. Espace Log Analytics (plafond 0,1 Go par jour, 30 jours de conservation) ==="
$LogId = az monitor log-analytics workspace create -g $Rg -n $LogNom -l $Region --retention-time 30 --quota 0.1 --query id -o tsv
Test-Az "Échec de la création de l'espace Log Analytics."

Write-Host "=== 2. Application Insights ==="
az monitor app-insights component create -a $AppiNom -g $Rg -l $Region --kind web --application-type web --workspace $LogId -o none
Test-Az "Échec de la création d'Application Insights."
$Chaine = az monitor app-insights component show -a $AppiNom -g $Rg --query connectionString -o tsv

Write-Host "=== 3. Paramètres d'App Service (redémarrage du site) ==="
az webapp config appsettings set -g $Rg -n $WebApp --settings "APPLICATIONINSIGHTS_CONNECTION_STRING=$Chaine" "OTEL_SERVICE_NAME=teranga-market" -o none
Test-Az "Échec de la mise à jour des paramètres."

if (-not (Select-String -Path $Fichier -Pattern "^APPI=" -Quiet)) { Add-Content $Fichier "APPI=$AppiNom" }
Write-Host "Application Insights actif : les traces arrivent en 2 à 5 minutes." -ForegroundColor Green
Write-Host "Pour les voir dans Foundry : portail Foundry > projet > Traçage > connecter $AppiNom." -ForegroundColor Green
