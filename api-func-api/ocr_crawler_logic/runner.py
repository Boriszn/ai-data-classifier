"""Crawler runner."""

import base64
from typing import Any, Dict, List

from .config import load_classifier, load_crawl, load_docint, load_fileshare_sources, load_search
from .fileshare import iter_files, download_bytes, build_file_url
from .extract import extract_text_conditional_ocr
from .classifier_client import classify_text
from .search_push import push_batch


def _stable_id(url: str) -> str:
    return base64.b64encode(url.encode("utf-8")).decode("ascii").rstrip("=")


def run_once(limit_files: int = 50) -> Dict[str, Any]:
    docint = load_docint()
    search = load_search()
    clf = load_classifier()
    crawl = load_crawl()
    sources = load_fileshare_sources()

    processed = 0
    pushed = 0
    skipped = 0
    errors: List[str] = []
    batch: List[Dict[str, Any]] = []

    for src in sources:
        name = src["name"]
        cs = src["connectionString"]
        share = src["share"]
        root = src.get("path", "") or ""

        for item in iter_files(cs, share, root_path=root):
            if processed >= min(limit_files, crawl.max_files_per_run):
                break

            processed += 1

            low = item.name.lower()
            if not any(low.endswith(ext) for ext in crawl.allowed_extensions):
                skipped += 1
                continue

            if item.size > crawl.max_bytes_per_file:
                skipped += 1
                continue

            try:
                content = download_bytes(cs, share, item.path)
                file_url = build_file_url(item.account_url, item.share, item.path)
                record_id = _stable_id(file_url)

                text, extract_reasons = extract_text_conditional_ocr(item.name, content, docint)

                if not text.strip():
                    skipped += 1
                    continue

                c = classify_text(clf, text=text, record_id=record_id)

                doc = {
                    "@search.action": "mergeOrUpload",
                    "ID": record_id,
                    "metadata_storage_name": item.name,
                    "metadata_storage_path": file_url,
                    "metadata_storage_size": item.size,
                    "metadata_storage_content_type": item.content_type or "application/octet-stream",
                    "metadata_storage_last_modified": item.last_modified or None,

                    "classification": c.get("classification"),
                    "classification_confidence": c.get("confidence"),
                    "has_pii": bool(c.get("has_pii", False)),
                    "has_special_category": bool(c.get("has_special_category", False)),
                    "pii_flags": c.get("pii_flags") or [],
                    "classification_reasons": (c.get("reasons") or []) + extract_reasons,
                }

                batch.append(doc)
                pushed += 1

                if len(batch) >= crawl.push_batch_size:
                    push_batch(search, batch)
                    batch = []

            except Exception as e:
                import logging, traceback
                logging.error("Crawler failed for %s:%s -> %s", name, item.path, repr(e))
                logging.error(traceback.format_exc())
                errors.append(f"{name}:{item.path}:{type(e).__name__}:{str(e)[:200]}")

    if batch:
        push_batch(search, batch)

    return {
        "ok": True,
        "processed": processed,
        "pushed": pushed,
        "skipped": skipped,
        "errors": errors[:20],
    }
