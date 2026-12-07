# Renvoie le code du site sur App Service (à relancer après chaque modification).
#   powershell -ExecutionPolicy Bypass -File infra\mettre_a_jour.ps1
param([string]$Rg = "rg-boutique", [string]$WebApp = "")
$ErrorActionPreference = "Stop"
$Racine = Split-Path -Parent $PSScriptRoot
if (-not $WebApp) {
    $l = Get-Content (Join-Path $PSScriptRoot "deploiement.txt") -ErrorAction SilentlyContinue | Where-Object { $_ -like "WEBAPP=*" }
    if (-not $l) { Write-Host "Nom de l'application inconnu : lancez d'abord infra\deployer.ps1" -ForegroundColor Red; exit 1 }
    $WebApp = $l.Split("=", 2)[1]
}
$Zip = Join-Path $Racine "deploiement.zip"
if (Test-Path $Zip) { Remove-Item $Zip }
# Uniquement le code utile : jamais le .env, la base locale ni les traces
$Tmp = Join-Path ([System.IO.Path]::GetTempPath()) "teranga-deploiement"
if (Test-Path $Tmp) { Remove-Item $Tmp -Recurse -Force }
New-Item -ItemType Directory -Path $Tmp | Out-Null
Copy-Item (Join-Path $Racine "app") $Tmp -Recurse
Copy-Item (Join-Path $Racine "docs") $Tmp -Recurse
Copy-Item (Join-Path $Racine "requirements.txt") $Tmp
Get-ChildItem $Tmp -Recurse -Directory -Filter "__pycache__" | Remove-Item -Recurse -Force
Compress-Archive -Path (Join-Path $Tmp "*") -DestinationPath $Zip
az webapp deploy -g $Rg -n $WebApp --src-path $Zip --type zip -o none
if ($LASTEXITCODE -ne 0) { Write-Host "Échec du déploiement." -ForegroundColor Red; exit 1 }
Write-Host "Code envoyé : https://$WebApp.azurewebsites.net" -ForegroundColor Green
