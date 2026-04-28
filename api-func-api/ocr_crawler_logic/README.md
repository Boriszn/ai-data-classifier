# OCR Crawler Logic Bundle (Azure Files → OCR → Classifier → Azure AI Search)

This bundle contains a Python package `ocr_crawler_logic/` intended to be added to an existing Azure Functions project.

It implements **Plan B**:
- Azure Files (SMB) is polled by a timer/manual trigger.
- Files are processed **file-by-file**.
- **Text layer extraction** runs first.
- If extracted text is **too small**, OCR is executed via **Azure AI Document Intelligence (prebuilt-read)**.
- The final text is sent to the existing classifier Function (HTTP) to reuse the same labeling logic.
- Results are pushed to Azure AI Search via the **Push API**.

## Algorithm (plain English)

For each share:
1. List all files recursively.
2. For each file:
   - Skip if extension not allowed (`CRAWL_EXT_ALLOW`, default `.pdf,.docx`).
   - Skip if file is larger than `CRAWL_MAX_BYTES` (default 2 MB).
   - Download file bytes (temporary read; no permanent copy).
   - Extract text:
     - PDF: extract text from PDF text layer.
     - DOCX: extract paragraph text.
   - If extracted text has fewer than `OCR_MIN_TEXT_CHARS` characters:
     - PDF: run Document Intelligence OCR on the PDF.
     - DOCX: extract embedded images (word/media/*) and OCR each image, then append OCR text.
   - Send the final text to the existing classifier endpoint (`CLASSIFIER_URL`).
   - Push/merge a classification-only document to Azure AI Search.

## Why “text too small” triggers OCR

If `len(extracted_text.strip()) < OCR_MIN_TEXT_CHARS`, the document likely:
- has no text layer (scanned PDF), or
- stores important text inside images (photos/screenshots in DOCX/PDF)

In that case OCR is needed to detect PII and classify correctly.

## What is written to Azure AI Search

Only classification results + metadata are stored (no raw content):
- ID (stable base64 of file path URL)
- metadata_storage_* fields
- classification
- classification_confidence
- has_pii, has_special_category
- pii_flags (collection)
- classification_reasons (collection; includes OCR/extraction reasons)

## Required environment variables

### Sources
`FILESHARE_SOURCES_JSON` (JSON list):
```json
[
  {"name":"files1","connectionString":"<connStr1>","share":"share1","path":""},
  {"name":"files2","connectionString":"<connStr2>","share":"share2","path":""}
]
```

### Azure AI Search Push API
- SEARCH_ENDPOINT = https://<searchname>.search.windows.net
- SEARCH_ADMIN_KEY = <admin-key>
- SEARCH_INDEX_NAME = idx-files-classified
- SEARCH_API_VERSION = 2025-09-01

### Classifier endpoint (existing)
- CLASSIFIER_URL = https://<func>.azurewebsites.net/api/classify?code=<KEY>
- CLASSIFIER_TIMEOUT_SECONDS = 30

### Document Intelligence OCR
- DOCINT_ENDPOINT = https://<docint>.cognitiveservices.azure.com
- DOCINT_KEY = <key>
- DOCINT_API_VERSION = 2024-11-30
- DOCINT_TIMEOUT_SEC = 30
- DOCINT_MAX_POLL_SEC = 120
- OCR_MIN_TEXT_CHARS = 120

### Crawler tuning
- CRAWL_MAX_FILES = 200
- CRAWL_MAX_BYTES = 2097152
- CRAWL_EXT_ALLOW = .pdf,.docx
- CRAWL_PUSH_BATCH_SIZE = 50

## How to use from function_app.py (append-only)

Append these two triggers (example):

```python
import json, os, logging
import azure.functions as func
from ocr_crawler_logic.runner import run_once

@app.function_name(name="OcrCrawlerTimer")
@app.schedule(schedule="0 */15 * * * *", arg_name="timer", run_on_startup=False, use_monitor=True)
def ocr_crawler_timer(timer: func.TimerRequest) -> None:
    limit = int(os.getenv("OCR_CRAWLER_LIMIT_FILES", "50"))
    logging.info(run_once(limit_files=limit))

@app.function_name(name="OcrCrawlerRunNow")
@app.route(route="ocr-crawler/run", auth_level=func.AuthLevel.FUNCTION, methods=["POST", "GET"])
def ocr_crawler_run_now(req: func.HttpRequest) -> func.HttpResponse:
    limit = int(req.params.get("limit", os.getenv("OCR_CRAWLER_LIMIT_FILES", "50")))
    return func.HttpResponse(json.dumps(run_once(limit_files=limit)), mimetype="application/json")
```

## TODO (future improvements)
- Chunking/batching per page/section and aggregation rules
- Checkpointing by lastModified/ETag so only changed files are processed
- Parallelization via queue + multiple workers
- Smarter OCR triggering (page-level heuristics)
- Support more formats (PPTX/XLSX/images) and OCR embedded images there too
- Replace connection strings with Managed Identity + RBAC (production hardening)
- Better observability (metrics, OCR usage counters, latency histograms)
