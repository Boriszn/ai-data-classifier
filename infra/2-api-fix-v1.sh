#!/usr/bin/env bash
# api-fix-v2.sh — re/create index, skillset, indexers and run them
set -euo pipefail

RG="${RG:-rg-search-poc}"
SEARCH_NAME="${SEARCH_NAME:-sfilespoc1869}"   # your existing service
SEARCH_ENDPOINT="https://${SEARCH_NAME}.search.windows.net"
SEARCH_KEY="$(az search admin-key show -g "$RG" --service-name "$SEARCH_NAME" --query primaryKey -o tsv)"

# API versions: stable for index/skillset/indexer; preview for azurefile datasource
API_STABLE="2025-09-01"            # latest stable for indexes/skillsets/indexers
API_PREVIEW="2024-05-01-preview"   # required for 'azurefile' data source (preview)  # docs: preview is required

# Names (adapt if yours differ)
INDEX_NAME="${INDEX_NAME:-idx-files-classified}"
SKILLSET_NAME="${SKILLSET_NAME:-ss-classify-webapi}"
DS1="${DS1:-ds-files1}"
DS2="${DS2:-ds-files2}"
IX1="${IX1:-ix-files1}"
IX2="${IX2:-ix-files2}"

# Your deployed Function endpoint (with key)
FUNC_URL="${FUNC_URL:-https://api-classification-skill.azurewebsites.net/api/classify?code=[function key]}"

rest() {
  az rest --resource https://search.azure.com \
    --headers "Content-Type=application/json" "api-key=$SEARCH_KEY" "$@"
}

echo "→ Ensure data sources exist (azurefile uses PREVIEW API)"
# If you already created them earlier with connection strings, you can skip these two calls.
# Otherwise, uncomment and provide $CONN1 and $CONN2 (full connection strings).
#: "${CONN1:?Set CONN1 to StorageAccount1 connection string}"
#: "${CONN2:?Set CONN2 to StorageAccount2 connection string}"
# rest --method put --uri "$SEARCH_ENDPOINT/datasources/$DS1?api-version=$API_PREVIEW" --body @- <<EOF
# { "name":"$DS1","type":"azurefile","credentials":{"connectionString":"$CONN1"},"container":{"name":"share1"} }
# EOF
# rest --method put --uri "$SEARCH_ENDPOINT/datasources/$DS2?api-version=$API_PREVIEW" --body @- <<EOF
# { "name":"$DS2","type":"azurefile","credentials":{"connectionString":"$CONN2"},"container":{"name":"share2"} }
# EOF

echo "→ (Re)create Index ($INDEX_NAME) — STABLE API"
rest --method put --uri "$SEARCH_ENDPOINT/indexes/$INDEX_NAME?api-version=$API_STABLE" --body @- <<EOF
{
  "name": "$INDEX_NAME",
  "fields": [
    { "name": "ID", "type": "Edm.String", "key": true, "searchable": false, "filterable": true, "sortable": true, "facetable": false },
    { "name": "content", "type": "Edm.String", "searchable": true },

    { "name": "metadata_storage_name", "type": "Edm.String", "filterable": true, "sortable": true },
    { "name": "metadata_storage_path", "type": "Edm.String", "filterable": true, "sortable": true },
    { "name": "metadata_storage_size", "type": "Edm.Int64",  "filterable": true, "sortable": true },
    { "name": "metadata_storage_content_type", "type": "Edm.String", "filterable": true, "sortable": true },
    { "name": "metadata_storage_last_modified", "type": "Edm.DateTimeOffset", "filterable": true, "sortable": true },

    { "name": "classification", "type": "Edm.String", "filterable": true, "facetable": true },
    { "name": "classification_confidence", "type": "Edm.Double", "filterable": true, "sortable": true },
    { "name": "has_pii", "type": "Edm.Boolean", "filterable": true, "facetable": true },
    { "name": "has_special_category", "type": "Edm.Boolean", "filterable": true, "facetable": true },
    { "name": "pii_flags", "type": "Collection(Edm.String)", "filterable": true, "facetable": true },
    { "name": "classification_reasons", "type": "Collection(Edm.String)" }
  ]
}
EOF

echo "→ (Re)create Skillset ($SKILLSET_NAME) — STABLE API"
rest --method put --uri "$SEARCH_ENDPOINT/skillsets/$SKILLSET_NAME?api-version=$API_STABLE" --body @- <<EOF
{
  "name": "$SKILLSET_NAME",
  "skills": [
    {
      "@odata.type": "#Microsoft.Skills.Custom.WebApiSkill",
      "name": "classifier-skill",
      "description": "Calls Function to classify document content",
      "uri": "$FUNC_URL",
      "httpMethod": "POST",
      "timeout": "PT30S",
      "batchSize": 16,
      "context": "/document",
      "inputs": [ { "name": "text", "source": "/document/content" } ],
      "outputs": [
        { "name": "classification", "targetName": "classification" },
        { "name": "confidence", "targetName": "classification_confidence" },
        { "name": "has_pii", "targetName": "has_pii" },
        { "name": "has_special_category", "targetName": "has_special_category" },
        { "name": "pii_flags", "targetName": "pii_flags" },
        { "name": "reasons", "targetName": "classification_reasons" }
      ]
    }
  ]
}
EOF


make_indexer () {
  local IX="$1" DS="$2"
  echo "→ (Re)create Indexer: $IX  (dataSource=$DS) — STABLE API"
  rest --method put --uri "$SEARCH_ENDPOINT/indexers/$IX?api-version=$API_STABLE" --body @- <<EOF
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
  rest --method post --uri "$SEARCH_ENDPOINT/indexers/$IX/run?api-version=$API_STABLE" --body '{}' >/dev/null
}

make_indexer "$IX1" "$DS1"
make_indexer "$IX2" "$DS2"

echo "✅ Recreated: index, skillset, indexers (and started them)."
echo "   Endpoint: $SEARCH_ENDPOINT"
echo "   Index:    $INDEX_NAME"
