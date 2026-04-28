#!/usr/bin/env bash
# fix-index-no-content-and-run-both.sh
# 1) Recreate index WITHOUT raw 'content' (prevents term-too-large failures)
# 2) Recreate BOTH indexers WITHOUT mapping content
# 3) Fix output mappings to match skillset targetName paths:
#    /document/classification_confidence and /document/classification_reasons
# 4) Reset + run BOTH indexers serially

set -euo pipefail

# === EDIT THESE IF NEEDED ===
SUB="<sub id>"
RG="rg-search-poc"
SEARCH_NAME="sfilespoc1869"
API="2025-09-01"

INDEX="idx-files-classified"
SKILLSET="ss-classify-webapi"

DS1="ds-files1"
IX1="ix-files1"

DS2="ds-files2"
IX2="ix-files2"
# ============================

az account set --subscription "$SUB"

SEARCH_ENDPOINT="https://${SEARCH_NAME}.search.windows.net"
SEARCH_KEY="$(az search admin-key show -g "$RG" --service-name "$SEARCH_NAME" --query primaryKey -o tsv)"

rest() {
  az rest --resource https://search.azure.com \
    --headers "api-key=$SEARCH_KEY" "Content-Type=application/json" "$@"
}

echo "→ (Re)create index without 'content' field: $INDEX"
rest --method delete --url "$SEARCH_ENDPOINT/indexes/$INDEX?api-version=$API" || true
rest --method put --url "$SEARCH_ENDPOINT/indexes/$INDEX?api-version=$API" --body @- <<EOF
{
  "name": "$INDEX",
  "fields": [
    { "name": "ID", "type": "Edm.String", "key": true, "filterable": true, "sortable": true },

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

recreate_indexer () {
  local IX="$1" DS="$2"
  echo "→ Delete indexer if exists: $IX"
  rest --method delete --url "$SEARCH_ENDPOINT/indexers/$IX?api-version=$API" || true

  echo "→ Create indexer: $IX (content-safe + correct output mappings)"
  rest --method put --url "$SEARCH_ENDPOINT/indexers/$IX?api-version=$API" --body @- <<EOF
{
  "name": "$IX",
  "dataSourceName": "$DS",
  "targetIndexName": "$INDEX",
  "skillsetName": "$SKILLSET",
  "parameters": {
    "configuration": {
      "dataToExtract": "contentAndMetadata",
      "indexedFileNameExtensions": ".pdf,.doc,.docx,.txt,.rtf,.html,.ppt,.pptx,.xls,.xlsx,.msg,.epub,.xml,.md,.json,.csv,.zip"
    }
  },
  "fieldMappings": [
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
    { "sourceFieldName": "/document/classification",            "targetFieldName": "classification" },
    { "sourceFieldName": "/document/classification_confidence", "targetFieldName": "classification_confidence" },
    { "sourceFieldName": "/document/has_pii",                   "targetFieldName": "has_pii" },
    { "sourceFieldName": "/document/has_special_category",      "targetFieldName": "has_special_category" },
    { "sourceFieldName": "/document/pii_flags",                 "targetFieldName": "pii_flags" },
    { "sourceFieldName": "/document/classification_reasons",    "targetFieldName": "classification_reasons" }
  ]
}
EOF
}

run_indexer () {
  local IX="$1"
  echo "→ Reset: $IX"
  rest --method post --url "$SEARCH_ENDPOINT/indexers/$IX/reset?api-version=$API" --body '{}'
  echo "→ Run:   $IX"
  rest --method post --url "$SEARCH_ENDPOINT/indexers/$IX/run?api-version=$API"   --body '{}'
  echo "→ Wait:  $IX"
  while true; do
    st=$(rest --method get --url "$SEARCH_ENDPOINT/indexers/$IX/status?api-version=$API" \
          | jq -r '.status // .lastResult.status' | tr 'A-Z' 'a-z')
    echo "   status=$st"
    [[ "$st" == "running" || "$st" == "inprogress" ]] && sleep 10 || break
  done
}

# Run both indexers serially to avoid "concurrent invocations" conflict
# recreate_indexer "$IX1" "$DS1"
# run_indexer "$IX1"

# sleep 20

recreate_indexer "$IX2" "$DS2"
run_indexer "$IX2"

echo "✅ Done. Check Search Explorer on index: $INDEX"