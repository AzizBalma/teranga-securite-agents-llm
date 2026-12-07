# Met en ligne Teranga Market sur Azure : base Azure SQL (offre gratuite), App Service (Linux, Python),
# identité managée autorisée à appeler Foundry, puis déploiement du code.
# Prérequis : az login sur le compte Azure for Students, agents créés (scripts/creer_agents.py).
# Lancement depuis la racine du projet :
#   powershell -ExecutionPolicy Bypass -File infra\deployer.ps1
$ErrorActionPreference = "Stop"

# ---- Paramètres ----
$Rg           = "rg-boutique"
$Region       = "swedencentral"          # région autorisée par votre abonnement étudiant
$FoundryNom   = "foundry-boutique-76336"
$ProjetNom    = "projet-boutique"
$Suffixe      = Get-Random -Maximum 99999
$SqlServeur   = "sql-teranga-$Suffixe"
$SqlBase      = "boutique"
$SqlAdmin     = "tmadmin"
$Plan         = "plan-teranga"
$PlanSku      = "B1"                     # F1 est gratuit mais limité à 60 min de calcul par jour
$WebApp       = "teranga-market-$Suffixe"

$Racine = Split-Path -Parent $PSScriptRoot
function Test-Az($Msg) { if ($LASTEXITCODE -ne 0) { Write-Host $Msg -ForegroundColor Red; exit 1 } }
function Lire-Env($Cle) {
    $l = Get-Content (Join-Path $Racine ".env") -ErrorAction SilentlyContinue | Where-Object { $_ -like "$Cle=*" }
    if ($l) { return $l.Split("=", 2)[1] } else { return "" }
}

az account show --query "{abonnement:name}" -o table; Test-Az "Lancez d'abord : az login"
$Rep = Read-Host "Déployer Teranga Market dans cet abonnement ($Region) ? (oui/non)"
if ($Rep -ne "oui") { exit 0 }
$AdminSite = Read-Host "Choisissez le mot de passe du back-office"

# Mot de passe SQL : lettres et chiffres uniquement (sans caractère à encoder dans l'URL)
$SqlMdp = "Tm" + ([guid]::NewGuid().ToString("N").Substring(0, 18)) + "9X"
$Secret = [guid]::NewGuid().ToString("N") + [guid]::NewGuid().ToString("N")

Write-Host "=== 1. Serveur et base Azure SQL (offre gratuite) ==="
az sql server create -n $SqlServeur -g $Rg -l $Region --admin-user $SqlAdmin --admin-password $SqlMdp -o none
Test-Az "Échec de création du serveur SQL."
az sql server firewall-rule create -g $Rg -s $SqlServeur -n AutoriserServicesAzure --start-ip-address 0.0.0.0 --end-ip-address 0.0.0.0 -o none
az sql db create -g $Rg -s $SqlServeur -n $SqlBase -e GeneralPurpose -f Gen5 -c 2 --compute-model Serverless --use-free-limit --free-limit-exhaustion-behavior AutoPause -o none
Test-Az "Échec de création de la base (vérifiez que votre offre n'est pas Azure for Students Starter)."

Write-Host "=== 2. Plan App Service et application web ==="
az appservice plan create -g $Rg -n $Plan -l $Region --is-linux --sku $PlanSku -o none
Test-Az "Échec de création du plan App Service."
az webapp create -g $Rg -p $Plan -n $WebApp --runtime "PYTHON:3.12" -o none
Test-Az "Échec de création de l'application web."

Write-Host "=== 3. Identité managée autorisée à appeler Foundry ==="
$Principal = az webapp identity assign -g $Rg -n $WebApp --query principalId -o tsv
$ProjetId = az cognitiveservices account project show --name $FoundryNom --resource-group $Rg --project-name $ProjetNom --query id -o tsv
az role assignment create --role "53ca6127-db72-4b80-b1b0-d745d6d5456d" --assignee-object-id $Principal --assignee-principal-type ServicePrincipal --scope $ProjetId -o none
Test-Az "Échec de l'attribution du rôle Foundry User à l'application."

Write-Host "=== 4. Configuration de l'application ==="
$DbUrl = "mssql+pymssql://${SqlAdmin}:${SqlMdp}@${SqlServeur}.database.windows.net/${SqlBase}"
az webapp config appsettings set -g $Rg -n $WebApp -o none --settings `
  "DATABASE_URL=$DbUrl" "SECRET_KEY=$Secret" "ADMIN_PASSWORD=$AdminSite" `
  "FOUNDRY_PROJECT_ENDPOINT=https://$FoundryNom.services.ai.azure.com/api/projects/$ProjetNom" `
  "MODEL_DEPLOYMENT_NAME=$(Lire-Env 'MODEL_DEPLOYMENT_NAME')" "VECTOR_STORE_ID=$(Lire-Env 'VECTOR_STORE_ID')" `
  "ASSISTANT_HORS_LIGNE=0" "SCM_DO_BUILD_DURING_DEPLOYMENT=true"
Test-Az "Échec de la configuration."
# Deux workers : l'historique des conversations est partagé dans Azure SQL
az webapp config set -g $Rg -n $WebApp -o none --startup-file "gunicorn -w 2 -k uvicorn.workers.UvicornWorker -b 0.0.0.0:8000 --timeout 120 app.main:app"

Write-Host "=== 5. Envoi du code ==="
& (Join-Path $PSScriptRoot "mettre_a_jour.ps1") -Rg $Rg -WebApp $WebApp

@"
WEBAPP=$WebApp
SQL_SERVEUR=$SqlServeur
"@ | Set-Content -Path (Join-Path $Racine "infra\deploiement.txt") -Encoding utf8

Write-Host ""
Write-Host "Site en ligne : https://$WebApp.azurewebsites.net" -ForegroundColor Green
Write-Host "Le premier démarrage prend 2 à 4 minutes (installation des dépendances)."
Write-Host "Le rôle Foundry de l'application peut mettre 5 à 10 minutes à s'appliquer."
Write-Host "Mot de passe SQL (à conserver) : $SqlMdp"
