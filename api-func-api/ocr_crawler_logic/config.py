"""Configuration helpers.

All settings come from environment variables:
- local.settings.json (local dev)
- Function App Application Settings (Azure)

This keeps the crawler logic deployable without code changes per environment.
"""

from dataclasses import dataclass
import json
import os
from typing import Any, Dict, List


@dataclass(frozen=True)
class DocIntConfig:
    """Azure AI Document Intelligence (OCR) settings.

    OCR is used as a fallback when a document appears to have no usable text layer.
    """
    endpoint: str                 # e.g. https://<name>.cognitiveservices.azure.com
    key: str                      # key1/key2
    api_version: str              # e.g. 2024-11-30 (v4.0)
    min_text_chars: int           # if extracted text < this -> OCR
    timeout_sec: int              # request timeout per HTTP call
    max_poll_sec: int             # max time to wait for OCR to finish


@dataclass(frozen=True)
class SearchConfig:
    """Azure AI Search Push API settings."""
    endpoint: str                 # https://<search>.search.windows.net
    index_name: str               # idx-files-classified
    api_key: str                  # admin key for PoC
    api_version: str              # e.g. 2025-09-01


@dataclass(frozen=True)
class ClassifierConfig:
    """Existing classifier Function endpoint settings."""
    url: str                      # https://.../api/classify?code=...
    timeout_sec: int


@dataclass(frozen=True)
class CrawlConfig:
    """Crawler limits and file selection settings."""
    max_files_per_run: int        # safety for PoC
    max_bytes_per_file: int       # skip large files
    allowed_extensions: List[str] # only process these file types
    push_batch_size: int          # Push API batch size


def _must_env(name: str) -> str:
    v = os.getenv(name, "")
    if not v.strip():
        raise ValueError(f"Missing env var: {name}")
    return v.strip()


def load_docint() -> DocIntConfig:
    return DocIntConfig(
        endpoint=_must_env("DOCINT_ENDPOINT").rstrip("/"),
        key=_must_env("DOCINT_KEY"),
        api_version=os.getenv("DOCINT_API_VERSION", "2024-11-30").strip(),
        min_text_chars=int(os.getenv("OCR_MIN_TEXT_CHARS", "120")),
        timeout_sec=int(os.getenv("DOCINT_TIMEOUT_SEC", "30")),
        max_poll_sec=int(os.getenv("DOCINT_MAX_POLL_SEC", "120")),
    )


def load_search() -> SearchConfig:
    return SearchConfig(
        endpoint=_must_env("SEARCH_ENDPOINT").rstrip("/"),
        index_name=os.getenv("SEARCH_INDEX_NAME", "idx-files-classified").strip(),
        api_key=_must_env("SEARCH_ADMIN_KEY"),
        api_version=os.getenv("SEARCH_API_VERSION", "2025-09-01").strip(),
    )


def load_classifier() -> ClassifierConfig:
    return ClassifierConfig(
        url=_must_env("CLASSIFIER_URL"),
        timeout_sec=int(os.getenv("CLASSIFIER_TIMEOUT_SECONDS", "30")),
    )


def load_crawl() -> CrawlConfig:
    exts = os.getenv("CRAWL_EXT_ALLOW", ".pdf,.docx").strip()
    allowed = [x.strip().lower() for x in exts.split(",") if x.strip()]
    return CrawlConfig(
        max_files_per_run=int(os.getenv("CRAWL_MAX_FILES", "200")),
        max_bytes_per_file=int(os.getenv("CRAWL_MAX_BYTES", str(2 * 1024 * 1024))),
        allowed_extensions=allowed,
        push_batch_size=int(os.getenv("CRAWL_PUSH_BATCH_SIZE", "50")),
    )


def load_fileshare_sources() -> List[Dict[str, Any]]:
    """Azure Files sources provided as JSON in one env var."""
    raw = _must_env("FILESHARE_SOURCES_JSON")
    sources = json.loads(raw)
    if not isinstance(sources, list) or not sources:
        raise ValueError("FILESHARE_SOURCES_JSON must be a non-empty JSON list")

    normalized: List[Dict[str, Any]] = []
    for s in sources:
        if not isinstance(s, dict):
            continue
        cs = (s.get("connectionString") or "").strip()
        share = (s.get("share") or "").strip()
        if not cs or not share:
            continue
        normalized.append({
            "name": (s.get("name") or share).strip(),
            "connectionString": cs,
            "share": share,
            "path": (s.get("path") or "").strip(),
        })

    if not normalized:
        raise ValueError("No valid sources found in FILESHARE_SOURCES_JSON")
    return normalized
