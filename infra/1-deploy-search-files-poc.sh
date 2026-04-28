#!/usr/bin/env bash
# deploy-search-files-poc.sh
# Requirements: Azure CLI (logged in), search CLI extension, jq
set -euo pipefail

# ========= Config (edit if needed) =========
SUBSCRIPTION="${SUBSCRIPTION:-}"                 # optional: set to sub id
LOCATION="${LOCATION:-germanywestcentral}"       # EU region
RG="${RG:-rg-search-poc}"
SEARCH_NAME="${SEARCH_NAME:-sfilespoc$RANDOM}"   # must be globally unique
SKU="${SKU:-standard}"
REPLICAS="${REPLICAS:-1}"
PARTITIONS="${PARTITIONS:-1}"

SA1="${SA1:-pocfilesa1$RANDOM}"
SA2="${SA2:-pocfilesa2$RANDOM}"
SHARE1="${SHARE1:-share1}"
SHARE2="${SHARE2:-share2}"

INDEX_NAME="${INDEX_NAME:-idx-files-classified}"
SKILLSET_NAME="${SKILLSET_NAME:-ss-classify-webapi}"
DS1="${DS1:-ds-files1}"
DS2="${DS2:-ds-files2}"
IX1="${IX1:-ix-files1}"
IX2="${IX2:-ix-files2}"

FUNC_URL="${FUNC_URL:-https://api-classification-skill.azurewebsites.net/api/classify?code=[function key]}"

# ========= Prep =========
[[ -n "$SUBSCRIPTION" ]] && az account set --subscription "$SUBSCRIPTION"
az extension add --name search --only-show-errors >/dev/null 2>&1 || true

echo "→ Create resource group: $RG ($LOCATION)"
az group create -n "$RG" -l "$LOCATION" --only-show-errors 1>/dev/null

echo "→ Create Azure AI Search: $SEARCH_NAME ($SKU)"
az search service create \
  --name "$SEARCH_NAME" \
  --resource-group "$RG" \
  --location "$LOCATION" \
  --sku "$SKU" \
  --partition-count "$PARTITIONS" \
  --replica-count "$REPLICAS" \
  --only-show-errors 1>/dev/null

SEARCH_ENDPOINT="https://${SEARCH_NAME}.search.windows.net"
SEARCH_KEY="$(az search admin-key show -g "$RG" --service-name "$SEARCH_NAME" --query primaryKey -o tsv)"

echo "→ Create Storage Accounts + SMB file shares"
for SA in "$SA1" "$SA2"; do
  az storage account create -n "$SA" -g "$RG" -l "$LOCATION" \
    --sku Standard_LRS --kind StorageV2 --https-only true --only-show-errors 1>/dev/null
done

# Create file shares via ARM (no connection string needed)
az storage share-rm create --resource-group "$RG" --storage-account "$SA1" --name "$SHARE1" --quota 5120 --only-show-errors 1>/dev/null
az storage share-rm create --resource-group "$RG" --storage-account "$SA2" --name "$SHARE2" --quota 5120 --only-show-errors 1>/dev/null

# Connection strings for Azure Files indexer (preview requires connectionString)
CONN1="$(az storage account show-connection-string -n "$SA1" -g "$RG" --query connectionString -o tsv)"
CONN2="$(az storage account show-connection-string -n "$SA2" -g "$RG" --query connectionString -o tsv)"

echo "→ Create Data Sources (type: azurefile, preview API)"
az rest --method put \
  --uri "$SEARCH_ENDPOINT/datasources/$DS1?api-version=2024-05-01-preview" \
  --headers "Content-Type=application/json" "api-key=$SEARCH_KEY" \
  --body @- <<EOF
{
  "name": "$DS1",
  "type": "azurefile",
  "credentials": { "connectionString": "$CONN1" },
  "container": { "name": "$SHARE1" }
}
EOF

az rest --method put \
  --uri "$SEARCH_ENDPOINT/datasources/$DS2?api-version=2024-05-01-preview" \
  --headers "Content-Type=application/json" "api-key=$SEARCH_KEY" \
  --body @- <<EOF
{
  "name": "$DS2",
  "type": "azurefile",
  "credentials": { "connectionString": "$CONN2" },
  "container": { "name": "$SHARE2" }
}
EOF

echo "→ Create Index ($INDEX_NAME)"
az rest --method put \
  --uri "$SEARCH_ENDPOINT/indexes/$INDEX_NAME?api-version=2025-09-01" \
  --headers "Content-Type=application/json" "api-key=$SEARCH_KEY" \
  --body @- <<'EOF'
{
  "name": "'"$INDEX_NAME"'",
  "fields": [
    { "name": "ID", "type": "Edm.String", "key": true,  "searchable": false, "filterable": true, "sortable": false, "facetable": false },
    { "name": "content", "type": "Edm.String", "searchable": true, "filterable": false, "sortable": false, "facetable": false },

    { "name": "metadata_storage_name", "type": "Edm.String", "searchable": false, "filterable": true, "sortable": true, "facetable": false },
    { "name": "metadata_storage_path", "type": "Edm.String", "searchable": false, "filterable": true, "sortable": true, "facetable": false },
    { "name": "metadata_storage_size", "type": "Edm.Int64", "searchable": false, "filterable": true, "sortable": true, "facetable": false },
    { "name": "metadata_storage_content_type", "type": "Edm.String", "searchable": true, "filterable": true, "sortable": true, "facetable": false },
    { "name": "metadata_storage_last_modified", "type": "Edm.DateTimeOffset", "searchable": false, "filterable": true, "sortable": true, "facetable": false },

    { "name": "classification", "type": "Edm.String", "searchable": false, "filterable": true, "sortable": false, "facetable": true },
    { "name": "classification_confidence", "type": "Edm.Double", "searchable": false, "filterable": true, "sortable": true, "facetable": false },
    { "name": "has_pii", "type": "Edm.Boolean", "searchable": false, "filterable": true, "sortable": false, "facetable": true },
    { "name": "has_special_category", "type": "Edm.Boolean", "searchable": false, "filterable": true, "sortable": false, "facetable": true },
    { "name": "pii_flags", "type": "Collection(Edm.String)", "searchable": false, "filterable": true, "sortable": false, "facetable": true },
    { "name": "classification_reasons", "type": "Collection(Edm.String)", "searchable": true, "filterable": false, "sortable": false, "facetable": false }
  ]
}
EOF

echo "→ Create Skillset ($SKILLSET_NAME) calling your Function"
az rest --method put \
  --uri "$SEARCH_ENDPOINT/skillsets/$SKILLSET_NAME?api-version=2025-09-01" \
  --headers "Content-Type=application/json" "api-key=$SEARCH_KEY" \
  --body @- <<EOF
{
  "name": "$SKILLSET_NAME",
  "skills": [
    {
      "@odata.type": "#Microsoft.Skills.Custom.WebApiSkill",
      "name": "classifier-skill",
      "description": "Calls custom classifier Function to assign classification",
      "uri": "$FUNC_URL",
      "httpMethod": "POST",
      "timeout": "PT30S",
      "batchSize": 16,
      "context": "/document",
      "inputs": [
        { "name": "text", "source": "/document/content" }
      ],
      "outputs": [
        { "name": "classification", "targetName": "classification" },
        { "name": "confidence", "targetName": "classification_confidence" },
        { "name": "has_pii", "targetName": "has_pii" },
        { "name": "has_special_category", "targetName": "has_special_category" },
        { "name": "pii_flags", "targetName": "pii_flags" },
        { "name": "reasons", "targetName": "classification_reasons" }
      ],
      "httpHeaders": [
        { "name": "Content-Type", "value": "application/json" }
      ]
    }
  ]
}
EOF

echo "→ Create Indexers for both shares"
# Note: map metadata_storage_path -> ID with base64Encode to ensure valid key characters
create_indexer () {
  local IX="$1" DS="$2"
  az rest --method put \
    --uri "$SEARCH_ENDPOINT/indexers/$IX?api-version=2025-09-01" \
    --headers "Content-Type=application/json" "api-key=$SEARCH_KEY" \
    --body @- <<EOF
{
  "name": "$IX",
  "dataSourceName": "$DS",
  "targetIndexName": "$INDEX_NAME",
  "skillsetName": "$SKILLSET_NAME",
  "parameters": {
    "configuration": {
      "dataToExtract": "contentAndMetadata",
      "indexedFileNameExtensions": ".pdf,.doc,.docx,.txt,.rtf,.html,.ppt,.pptx,.xls,.xlsx,.msg,.epub,.xml,.md,.json,.csv,.zip"
    }
  },
  "fieldMappings": [
    { "sourceFieldName": "content", "targetFieldName": "content" },
    { "sourceFieldName": "metadata_storage_name", "targetFieldName": "metadata_storage_name" },
    { "sourceFieldName": "metadata_storage_path", "targetFieldName": "metadata_storage_path" },
    { "sourceFieldName": "metadata_storage_size", "targetFieldName": "metadata_storage_size" },
    { "sourceFieldName": "metadata_storage_content_type", "targetFieldName": "metadata_storage_content_type" },
    {
      "sourceFieldName": "metadata_storage_path",
      "targetFieldName": "ID",
      "mappingFunction": { "name": "base64Encode" }
    }
  ],
  "outputFieldMappings": [
    { "sourceFieldName": "/document/classification", "targetFieldName": "classification" },
    { "sourceFieldName": "/document/confidence", "targetFieldName": "classification_confidence" },
    { "sourceFieldName": "/document/has_pii", "targetFieldName": "has_pii" },
    { "sourceFieldName": "/document/has_special_category", "targetFieldName": "has_special_category" },
    { "sourceFieldName": "/document/pii_flags", "targetFieldName": "pii_flags" },
    { "sourceFieldName": "/document/reasons", "targetFieldName": "classification_reasons" }
  ]
}
EOF
}

create_indexer "$IX1" "$DS1"
create_indexer "$IX2" "$DS2"

echo "→ Run both indexers"
az rest --method post \
  --uri "$SEARCH_ENDPOINT/indexers/$IX1/run?api-version=2025-09-01" \
  --headers "api-key=$SEARCH_KEY" 1>/dev/null

az rest --method post \
  --uri "$SEARCH_ENDPOINT/indexers/$IX2/run?api-version=2025-09-01" \
  --headers "api-key=$SEARCH_KEY" 1>/dev/null

echo "✅ Done."
echo "Search endpoint: $SEARCH_ENDPOINT"
echo "Index:          $INDEX_NAME"
echo "Skillset:       $SKILLSET_NAME"
echo "Datasources:    $DS1 ($SA1/$SHARE1), $DS2 ($SA2/$SHARE2)"
echo "Indexers:       $IX1, $IX2 (started)"
