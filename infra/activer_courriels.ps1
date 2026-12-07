# Active l'e-mail « mot de passe oublié » : Azure Communication Services avec un domaine géré par Azure
# (DoNotReply@xxxx.azurecomm.net, rien à configurer côté DNS), envoi autorisé pour l'identité managée du site,
# puis ACS_ENDPOINT et EMAIL_EXPEDITEUR ajoutés aux paramètres d'App Service. Aucune clé n'est créée.
# Prérequis : infra\deployer.ps1 déjà lancé (identité managée du site en place).
#   powershell -ExecutionPolicy Bypass -File infra\activer_courriels.ps1
param([string]$Rg = "rg-boutique", [string]$WebApp = "", [switch]$Oui)
$ErrorActionPreference = "Stop"
function Test-Az($Msg) { if ($LASTEXITCODE -ne 0) { Write-Host $Msg -ForegroundColor Red; exit 1 } }

$Fichier = Join-Path $PSScriptRoot "deploiement.txt"
if (-not $WebApp) {
    $l = Get-Content $Fichier -ErrorAction SilentlyContinue | Where-Object { $_ -like "WEBAPP=*" }
    if (-not $l) { Write-Host "Nom de l'application inconnu : lancez d'abord infra\deployer.ps1" -ForegroundColor Red; exit 1 }
    $WebApp = $l.Split("=", 2)[1]
}
$Suffixe   = $WebApp.Split("-")[-1]
$EmailNom  = "email-teranga-$Suffixe"
$AcsNom    = "acs-teranga-$Suffixe"
$Donnees   = "Europe"                   # emplacement des données (les ressources elles-mêmes sont « global »)

az account show --query "{abonnement:name}" -o table; Test-Az "Lancez d'abord : az login"
if (-not $Oui) {
    $Rep = Read-Host "Créer $EmailNom et $AcsNom dans $Rg pour $WebApp ? (oui/non)"
    if ($Rep -ne "oui") { exit 0 }
}
az extension add --name communication --upgrade -o none 2>$null

Write-Host "=== 1. Service d'e-mail et domaine géré par Azure ==="
az communication email create -n $EmailNom -g $Rg --location global --data-location $Donnees -o none
Test-Az "Échec de la création du service d'e-mail."
az communication email domain create --domain-name AzureManagedDomain --email-service-name $EmailNom -g $Rg `
  --location global --domain-management AzureManaged -o none
Test-Az "Échec de la création du domaine."
$Domaine = az communication email domain show --domain-name AzureManagedDomain --email-service-name $EmailNom -g $Rg -o json | ConvertFrom-Json

Write-Host "=== 2. Ressource Communication Services reliée au domaine ==="
az communication create -n $AcsNom -g $Rg --location global --data-location $Donnees --linked-domains $Domaine.id -o none
Test-Az "Échec de la création de Communication Services."
$Acs = az communication show -n $AcsNom -g $Rg -o json | ConvertFrom-Json

Write-Host "=== 3. Envoi autorisé pour l'identité managée du site ==="
$Principal = az webapp identity show -g $Rg -n $WebApp --query principalId -o tsv
az role assignment create --role "Communication and Email Service Owner" --assignee-object-id $Principal `
  --assignee-principal-type ServicePrincipal --scope $Acs.id -o none
Test-Az "Échec de l'attribution du rôle d'envoi d'e-mails."

Write-Host "=== 4. Paramètres d'App Service ==="
$Expediteur = "DoNotReply@$($Domaine.mailFromSenderDomain)"
az webapp config appsettings set -g $Rg -n $WebApp -o none --settings `
  "ACS_ENDPOINT=https://$($Acs.hostName)" "EMAIL_EXPEDITEUR=$Expediteur" "LIEN_REINITIALISATION_A_L_ECRAN=0"
Test-Az "Échec de la configuration."
if (-not (Select-String -Path $Fichier -Pattern "^ACS=" -Quiet)) { Add-Content $Fichier "ACS=$AcsNom" }
Write-Host "E-mails actifs : expéditeur $Expediteur (l'autorisation peut mettre quelques minutes à s'appliquer)." -ForegroundColor Green
