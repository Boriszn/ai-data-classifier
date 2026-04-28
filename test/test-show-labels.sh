# set these first
SEARCH_ENDPOINT="https://sfilespoc1869.search.windows.net"
SEARCH_KEY="<key>"
INDEX="idx-files-classified"

# 1) Peek 10 docs (path + classification)
curl -s "$SEARCH_ENDPOINT/indexes/$INDEX/docs/search?api-version=2025-09-01" \
  -H "api-key: $SEARCH_KEY" -H "Content-Type: application/json" \
  -d '{"search":"*", "select":"metadata_storage_path,classification,classification_confidence","top":10}' | jq .

# 2) See label distribution
curl -s "$SEARCH_ENDPOINT/indexes/$INDEX/docs/search?api-version=2025-09-01" \
  -H "api-key: $SEARCH_KEY" -H "Content-Type: application/json" \
  -d '{"search":"*", "facets":["classification,count:10"], "count": true, "top": 0}' | jq .

# 3) Filter example (only Sensitive)
curl -s "$SEARCH_ENDPOINT/indexes/$INDEX/docs/search?api-version=2025-09-01" \
  -H "api-key: $SEARCH_KEY" -H "Content-Type: application/json" \
  -d '{"search":"*", "filter":"classification eq '\''Sensitive'\''", "select":"metadata_storage_path,classification","top":5}' | jq .
