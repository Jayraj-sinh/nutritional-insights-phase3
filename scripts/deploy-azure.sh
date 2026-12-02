#!/usr/bin/env bash
# Provisions and deploys Phase 3 from Azure Cloud Shell.
#   git clone https://github.com/Jayraj-sinh/nutritional-insights-phase3 && cd nutritional-insights-phase3
#   bash scripts/deploy-azure.sh
set -euo pipefail

RG=${RG:-diet-analysis-p3-rg}
LOC=${LOC:-canadacentral}
SWA_LOC=${SWA_LOC:-westus2}               # Static Web Apps Free is not offered in Canada Central
SUFFIX=${SUFFIX:-jg1201}
ST=${ST:-dietp3${SUFFIX}}
COSMOS=${COSMOS:-diet-p3-cosmos-${SUFFIX}}
FUNC=${FUNC:-diet-insights-p3-${SUFFIX}}
SWA=${SWA:-diet-insights-p3-dashboard}
CSV=${CSV:-data/All_Diets_v1.csv}
COSMOS_LOCS=${COSMOS_LOCS:-"canadacentral westus2 eastus2 northcentralus southcentralus"}   # first region with capacity wins

step() { echo; echo "==> $*"; }

step "1. Resource group"
az group create -n "$RG" -l "$LOC" -o none

step "2. Storage account (raw + cleaned data, function runtime)"
az storage account create -n "$ST" -g "$RG" -l "$LOC" --sku Standard_LRS --min-tls-version TLS1_2 \
  --allow-blob-public-access false --https-only true -o none
CONN=$(az storage account show-connection-string -n "$ST" -g "$RG" -o tsv)
for c in datasets cleaned; do az storage container create -n "$c" --connection-string "$CONN" -o none; done

step "3. Cosmos DB (serverless, encrypted at rest) - results cache + users"
if ! az cosmosdb show -n "$COSMOS" -g "$RG" --query "provisioningState" -o tsv 2>/dev/null | grep -q Succeeded; then
  for CL in $COSMOS_LOCS; do
    echo "    trying $CL ..."
    az cosmosdb delete -n "$COSMOS" -g "$RG" --yes 2>/dev/null || true
    if az cosmosdb create -n "$COSMOS" -g "$RG" --locations regionName="$CL" failoverPriority=0 isZoneRedundant=False \
         --capabilities EnableServerless --default-consistency-level Session --minimal-tls-version Tls12 -o none 2>/tmp/cosmos.err; then
      echo "    Cosmos DB created in $CL"; break
    fi
    grep -o '"message":"[^.]*' /tmp/cosmos.err | head -1
  done
fi
az cosmosdb sql database create -a "$COSMOS" -g "$RG" -n nutrition -o none
for c in results users; do az cosmosdb sql container create -a "$COSMOS" -g "$RG" -d nutrition -n "$c" -p /id -o none; done
COSMOS_ENDPOINT=$(az cosmosdb show -n "$COSMOS" -g "$RG" --query documentEndpoint -o tsv)

step "4. Function App with a system-assigned managed identity"
az functionapp create -n "$FUNC" -g "$RG" --storage-account "$ST" --consumption-plan-location "$LOC" \
  --runtime python --runtime-version 3.11 --functions-version 4 --os-type Linux --assign-identity '[system]' -o none
PRINCIPAL=$(az functionapp identity show -n "$FUNC" -g "$RG" --query principalId -o tsv)

step "5. Let the identity read/write Cosmos DB data (built-in Data Contributor role) - no keys"
az cosmosdb sql role assignment create -a "$COSMOS" -g "$RG" \
  --role-definition-id 00000000-0000-0000-0000-000000000002 --principal-id "$PRINCIPAL" \
  --scope "$(az cosmosdb show -n "$COSMOS" -g "$RG" --query id -o tsv)" -o none

step "6. Static Web App"
az staticwebapp create -n "$SWA" -g "$RG" -l "$SWA_LOC" --sku Free -o none
SWA_HOST=$(az staticwebapp show -n "$SWA" -g "$RG" --query defaultHostname -o tsv)

step "7. App settings (secrets live here, never in the code)"
az functionapp config appsettings set -n "$FUNC" -g "$RG" -o none --settings \
  DATA_STORAGE="$CONN" COSMOS_ENDPOINT="$COSMOS_ENDPOINT" COSMOS_DATABASE=nutrition \
  JWT_SECRET="$(openssl rand -hex 32)" FRONTEND_URL="https://$SWA_HOST"
az functionapp config appsettings list -n "$FUNC" -g "$RG" --query "[].name" -o tsv | tr '\n' ' '; echo

step "8. Publish the function code"
sleep 30
(cd backend && func azure functionapp publish "$FUNC" --python)
FUNC_URL="https://$(az functionapp show -n "$FUNC" -g "$RG" --query defaultHostName -o tsv)"

step "9. CORS: only the dashboard may call the API"
az functionapp cors add -n "$FUNC" -g "$RG" --allowed-origins "https://$SWA_HOST" -o none

step "10. Deploy the dashboard"
sed -i "s#API_BASE: \".*\"#API_BASE: \"$FUNC_URL/api\"#" frontend/config.js
TOKEN=$(az staticwebapp secrets list -n "$SWA" -g "$RG" --query properties.apiKey -o tsv)
npx -y @azure/static-web-apps-cli deploy ./frontend --deployment-token "$TOKEN" --env production 2>&1 | grep -E "deployed|rror" || true

step "11. Upload the dataset - the blob trigger cleans and calculates it once"
az storage blob upload -c datasets -n All_Diets.csv -f "$CSV" --overwrite --connection-string "$CONN" -o none

step "Done"
echo "Dashboard            : https://$SWA_HOST"
echo "API                  : $FUNC_URL/api"
echo "GitHub OAuth callback: $FUNC_URL/api/auth/github/callback"
