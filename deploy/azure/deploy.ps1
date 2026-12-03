# Azure deployment for the Azisly.ai platform (Azure CLI, PowerShell).
# Prerequisites: Azure CLI installed (`winget install Microsoft.AzureCLI`), `az login` done.
# The image is built in the cloud by Azure Container Registry - Docker is NOT needed on this PC.
#
# Creates: Resource group, Container Registry, PostgreSQL Flexible Server, Azure Cache for Redis,
#          Storage account + file share (uploads / Excel files), Container Apps environment,
#          3 container apps (api, worker, beat). Review pricing tiers before running.
#
# Usage:  ./deploy.ps1 -Prefix azisly -Location centralindia

param(
  [string]$Prefix = "azisly",
  [string]$Location = "centralindia",
  [string]$ResourceGroup = "$Prefix-rg"
)
$ErrorActionPreference = "Stop"
$acr = "$($Prefix)acr$((Get-Random -Maximum 9999))"
$pg = "$Prefix-pg"
$redis = "$Prefix-redis"
$sa = "$($Prefix)store$((Get-Random -Maximum 9999))"
$envName = "$Prefix-env"

function New-Secret { -join ((48..57) + (65..90) + (97..122) | Get-Random -Count 32 | ForEach-Object { [char]$_ }) }
$pgPassword = New-Secret
$secretKey = New-Secret + (New-Secret)
$adminPassword = New-Secret

az group create -n $ResourceGroup -l $Location | Out-Null

# Container registry + cloud build (no local Docker)
az acr create -g $ResourceGroup -n $acr --sku Basic --admin-enabled true | Out-Null
az acr build -r $acr -t azisly:latest (Resolve-Path "$PSScriptRoot/../..")

# PostgreSQL Flexible Server (Burstable B1ms is the smallest tier)
az postgres flexible-server create -g $ResourceGroup -n $pg -l $Location --tier Burstable --sku-name Standard_B1ms `
  --admin-user azisly --admin-password $pgPassword --version 16 --storage-size 32 --public-access 0.0.0.0 --yes | Out-Null
az postgres flexible-server db create -g $ResourceGroup -s $pg -d azisly | Out-Null
$dbUrl = "postgresql+psycopg://azisly:$pgPassword@$pg.postgres.database.azure.com:5432/azisly?sslmode=require"

# Redis (Basic C0)
az redis create -g $ResourceGroup -n $redis -l $Location --sku Basic --vm-size c0 | Out-Null
$redisKey = az redis list-keys -g $ResourceGroup -n $redis --query primaryKey -o tsv
$redisUrl = "rediss://:$redisKey@$redis.redis.cache.windows.net:6380/0?ssl_cert_reqs=required"

# Storage for uploads/Excel files (Azure Files mounted into the containers)
az storage account create -g $ResourceGroup -n $sa -l $Location --sku Standard_LRS | Out-Null
$saKey = az storage account keys list -g $ResourceGroup -n $sa --query "[0].value" -o tsv
az storage share create --account-name $sa --account-key $saKey -n storage | Out-Null

# Container Apps environment
az extension add --name containerapp --upgrade | Out-Null
az containerapp env create -g $ResourceGroup -n $envName -l $Location | Out-Null
az containerapp env storage set -g $ResourceGroup -n $envName --storage-name appstorage --azure-file-account-name $sa `
  --azure-file-account-key $saKey --azure-file-share-name storage --access-mode ReadWrite | Out-Null

$acrServer = az acr show -n $acr --query loginServer -o tsv
$acrUser = az acr credential show -n $acr --query username -o tsv
$acrPass = az acr credential show -n $acr --query "passwords[0].value" -o tsv
$image = "$acrServer/azisly:latest"
$secrets = "db-url=$dbUrl redis-url=$redisUrl secret-key=$secretKey admin-password=$adminPassword"
$envVars = "DATABASE_URL=secretref:db-url REDIS_URL=secretref:redis-url SECRET_KEY=secretref:secret-key " +
           "SEED_ADMIN_PASSWORD=secretref:admin-password STORAGE_DIR=/app/backend/storage ENVIRONMENT=production " +
           "EMAIL_MODE=simulation WHATSAPP_MODE=simulation"

az containerapp create -g $ResourceGroup -n "$Prefix-api" --environment $envName --image $image `
  --registry-server $acrServer --registry-username $acrUser --registry-password $acrPass `
  --target-port 8000 --ingress external --min-replicas 1 --max-replicas 3 --cpu 0.5 --memory 1.0Gi `
  --secrets $secrets.Split(" ") --env-vars $envVars.Split(" ") | Out-Null
foreach ($svc in @(@{n="worker"; c="celery -A app.worker.celery_app worker --loglevel=info --concurrency=2"},
                   @{n="beat"; c="celery -A app.worker.celery_app beat --loglevel=info --schedule /tmp/celerybeat-schedule"})) {
  az containerapp create -g $ResourceGroup -n "$Prefix-$($svc.n)" --environment $envName --image $image `
    --registry-server $acrServer --registry-username $acrUser --registry-password $acrPass `
    --min-replicas 1 --max-replicas 1 --cpu 0.5 --memory 1.0Gi --command $svc.c.Split(" ") `
    --secrets $secrets.Split(" ") --env-vars $envVars.Split(" ") | Out-Null
}
Write-Host "NOTE: mount the 'appstorage' volume at /app/backend/storage on the api and worker apps (Portal > Container App > Volumes) so both see uploaded files and generated Excel attachments."

$fqdn = az containerapp show -g $ResourceGroup -n "$Prefix-api" --query properties.configuration.ingress.fqdn -o tsv
az containerapp update -g $ResourceGroup -n "$Prefix-api" --set-env-vars "PUBLIC_APP_URL=https://$fqdn" "CORS_ORIGINS=https://$fqdn" | Out-Null

$credFile = Join-Path $PSScriptRoot "azure-credentials.local.txt"
"Admin login: admin@azisly.local / $adminPassword`nPostgreSQL password: $pgPassword" | Out-File -Encoding utf8 $credFile
Write-Host "Deployed: https://$fqdn  (credentials written to $credFile - store them in a password manager and delete the file)"
Write-Host "To send real email set EMAIL_MODE=smtp and SMTP_* (e.g. Azure Communication Services SMTP) on the api + worker apps."
