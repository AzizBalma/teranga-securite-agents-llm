# Supprime TOUTES les ressources du projet (site, base, Foundry) pour arrêter la consommation de crédits.
#   powershell -ExecutionPolicy Bypass -File infra\supprimer.ps1
param([string]$Rg = "rg-boutique")
az resource list -g $Rg --query "[].{nom:name, type:type}" -o table
$Rep = Read-Host "Supprimer définitivement le groupe '$Rg' et tout son contenu, y compris Foundry et les agents ? (oui/non)"
if ($Rep -eq "oui") { az group delete --name $Rg --yes --no-wait; Write-Host "Suppression lancée." } else { Write-Host "Annulé." }
