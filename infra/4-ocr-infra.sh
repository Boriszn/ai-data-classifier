#!/usr/bin/env bash
# 4-ocr-infra.sh
# Ensure Doc Intelligence exists (EU) + set ALL required Function App settings for OCR crawler + Search Push API.
# Safe to re-run.

set -euo pipefail

# ======= EDIT =======
SUB="<SUB ID>"

# Doc Intelligence resource group (can be same as Search RG)
RG="rg-search-poc"
LOCATION="germanywestcentral"
DOCINT_NAME="docint-poc-170147"

# Function App resource group + name (where api-classification-skill lives)
FUNC_RG="apiclassificationskill"
FUNC_APP_NAME="api-classification-skill"

# Azure AI Search (existing)
SEARCH_ENDPOINT="https://sfilespoc1869.search.windows.net"
SEARCH_INDEX_NAME="idx-files-classified"

# Existing classifier endpoint (your deployed function)
CLASSIFIER_URL="https://api-classification-skill.azurewebsites.net/api/classify?code=REPLACE_ME"

# File share sources (JSON string). Replace keys before running.
FILESHARE_SOURCES_JSON='[
  {"name":"files1","connectionString":"DefaultEndpointsProtocol=https;AccountName=pocfilesa131780;AccountKey=REPLACE_ME;EndpointSuffix=core.windows.net","share":"share1","path":""},
  {"name":"files2","connectionString":"DefaultEndpointsProtocol=https;AccountName=pocfilesa2403;AccountKey=REPLACE_ME;EndpointSuffix=core.windows.net","share":"share2","path":""}
]'
# ====================

# Doc Intelligence API version (v4.0 GA)
DOCINT_API_VERSION="2024-11-30"

# Crawler tuning defaults (optional)
# CRAWL_MAX_BYTES: max file size (in bytes) the crawler will process. Bigger files are skipped.
# CRAWL_EXT_ALLOW: comma-separated list of allowed file extensions to process (e.g. .pdf,.docx,.txt). Others are skipped.
# OCR_MIN_TEXT_CHARS: threshold for OCR. If extracted text length is below this number, OCR is triggered; otherwise OCR is skipped.
# CRAWL_PUSH_BATCH_SIZE: how many documents to send to Azure AI Search in one Push API request (batch).
# CRAWL_MAX_FILES: maximum number of files to process per crawler run (safety limit).

OCR_MIN_TEXT_CHARS="120"
CRAWL_MAX_BYTES="15000000"
CRAWL_EXT_ALLOW=".pdf,.docx"
CRAWL_PUSH_BATCH_SIZE="50"
CRAWL_MAX_FILES="200"


az account set --subscription "$SUB"

echo "→ Ensure RG exists: $RG"
az group create -n "$RG" -l "$LOCATION" 1>/dev/null

echo "→ Ensure Document Intelligence exists: $DOCINT_NAME"
if ! az cognitiveservices account show -g "$RG" -n "$DOCINT_NAME" >/dev/null 2>&1; then
  az cognitiveservices account create \
    -g "$RG" -n "$DOCINT_NAME" -l "$LOCATION" \
    --kind "FormRecognizer" \
    --sku "S0" \
    --yes 1>/dev/null
else
  echo "   already exists"
fi

DOCINT_ENDPOINT="$(az cognitiveservices account show -g "$RG" -n "$DOCINT_NAME" --query properties.endpoint -o tsv)"
DOCINT_KEY="$(az cognitiveservices account keys list -g "$RG" -n "$DOCINT_NAME" --query key1 -o tsv)"

echo "→ Resolve Search admin key from Search service in $RG"
SEARCH_NAME="$(echo "$SEARCH_ENDPOINT" | sed -E 's|https://([^.]*)\.search\.windows\.net|\1|')"
SEARCH_ADMIN_KEY="$(az search admin-key show -g "$RG" --service-name "$SEARCH_NAME" --query primaryKey -o tsv)"

echo "→ Set Function App settings on: $FUNC_APP_NAME (RG=$FUNC_RG)"
# NOTE: FILESHARE_SOURCES_JSON must be ONE LINE. jq -c ensures compact JSON.
FILESHARE_SOURCES_JSON_COMPACT="$(printf '%s' "$FILESHARE_SOURCES_JSON" | jq -c .)"

az functionapp config appsettings set \
  -g "$FUNC_RG" -n "$FUNC_APP_NAME" \
  --settings \
    "DOCINT_ENDPOINT=$DOCINT_ENDPOINT" \
    "DOCINT_KEY=$DOCINT_KEY" \
    "DOCINT_API_VERSION=$DOCINT_API_VERSION" \
    "OCR_MIN_TEXT_CHARS=$OCR_MIN_TEXT_CHARS" \
    "SEARCH_ENDPOINT=$SEARCH_ENDPOINT" \
    "SEARCH_ADMIN_KEY=$SEARCH_ADMIN_KEY" \
    "SEARCH_INDEX_NAME=$SEARCH_INDEX_NAME" \
    "CLASSIFIER_URL=$CLASSIFIER_URL" \
    "FILESHARE_SOURCES_JSON=$FILESHARE_SOURCES_JSON_COMPACT" \
    "CRAWL_MAX_BYTES=$CRAWL_MAX_BYTES" \
    "CRAWL_EXT_ALLOW=$CRAWL_EXT_ALLOW" \
    "CRAWL_PUSH_BATCH_SIZE=$CRAWL_PUSH_BATCH_SIZE" \
    "CRAWL_MAX_FILES=$CRAWL_MAX_FILES" \
  1>/dev/null

echo "✅ Done."
echo "Next:"
echo "  - Deploy the Function App code from VS Code"
echo "  - Manual trigger:"
echo "    curl -s \"https://${FUNC_APP_NAME}.azurewebsites.net/api/ocr-crawler/run?code=<FUNCTION_KEY>&limit=5\""