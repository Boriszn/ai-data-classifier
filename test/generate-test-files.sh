#!/usr/bin/env bash
# push-samples.sh
set -euo pipefail

# <<< set these to what you used >>>
RG="rg-search-poc"
SEARCH_NAME="sfilespoc1869"
SA1="pocfilesa131780"   SHARE1="share1"
SA2="pocfilesa2403"   SHARE2="share2"
INDEXER1="ix-files1"   INDEXER2="ix-files2"

# build sample files
rm -rf samples; mkdir -p samples
cat > samples/public_en.txt      <<'EOF'
Public brochure about a new service. Contact via website.
EOF
cat > samples/internal_de.txt    <<'EOF'
Interne Notiz zu Teamabläufen und Besprechungsroutinen.
EOF
cat > samples/confidential_en.txt<<'EOF'
Contract terms and pricing schedules — not for external distribution.
EOF
cat > samples/sensitive_de.txt   <<'EOF'
Klinischer Befundbericht für Forschungszwecke, anonymisiert.
EOF
cat > samples/public_fr.txt      <<'EOF'
Texte de site destiné au grand public. Annonce produit.
EOF

# connection strings (for Azure Files data-plane)
CONN1=$(az storage account show-connection-string -g "$RG" -n "$SA1" -o tsv --query connectionString)
CONN2=$(az storage account show-connection-string -g "$RG" -n "$SA2" -o tsv --query connectionString)

# upload to share1 and share2
az storage file upload-batch --connection-string "$CONN1" --destination "$SHARE1" --source samples
az storage file upload-batch --connection-string "$CONN2" --destination "$SHARE2" --source samples

# kick indexers (serially)
API="2025-09-01"
SEARCH_ENDPOINT="https://${SEARCH_NAME}.search.windows.net"
KEY=$(az search admin-key show -g "$RG" --service-name "$SEARCH_NAME" --query primaryKey -o tsv)

az rest --resource https://search.azure.com --method post \
  --url "$SEARCH_ENDPOINT/indexers/$INDEXER1/run?api-version=$API" \
  --headers "api-key=$KEY" -b '{}'

# wait a bit, then second
sleep 10
az rest --resource https://search.azure.com --method post \
  --url "$SEARCH_ENDPOINT/indexers/$INDEXER2/run?api-version=$API" \
  --headers "api-key=$KEY" -b '{}'

echo "✅ Uploaded and triggered. Use Search explorer or run:"
echo "curl -s \"$SEARCH_ENDPOINT/indexes/idx-files-classified/docs/search?api-version=$API\" -H \"api-key: $KEY\" -H \"Content-Type: application/json\" -d '{\"search\":\"*\",\"select\":\"metadata_storage_path,classification,classification_confidence\",\"top\":10}' | jq ."
