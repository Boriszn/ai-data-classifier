"""Document Intelligence OCR client."""

import time
import requests


def ocr_read(
    *,
    endpoint: str,
    key: str,
    api_version: str,
    content_bytes: bytes,
    content_type: str,
    timeout_sec: int,
    max_poll_sec: int,
    poll_interval_sec: float = 1.5,
) -> str:
    url = f"{endpoint}/documentintelligence/documentModels/prebuilt-read:analyze"
    headers = {
        "Ocp-Apim-Subscription-Key": key,
        "Content-Type": content_type,
    }
    params = {"api-version": api_version}

    r = requests.post(url, headers=headers, params=params, data=content_bytes, timeout=timeout_sec)
    r.raise_for_status()

    op_loc = r.headers.get("operation-location") or r.headers.get("Operation-Location")
    if not op_loc:
        raise RuntimeError("Missing Operation-Location from Document Intelligence response")

    start = time.time()
    while True:
        pr = requests.get(op_loc, headers={"Ocp-Apim-Subscription-Key": key}, timeout=timeout_sec)
        pr.raise_for_status()
        body = pr.json()

        status = (body.get("status") or "").lower()
        if status == "succeeded":
            ar = body.get("analyzeResult", {}) or {}
            return (ar.get("content") or "").strip()
        if status == "failed":
            raise RuntimeError(f"OCR failed: {body}")

        if (time.time() - start) > max_poll_sec:
            raise TimeoutError(f"OCR polling exceeded {max_poll_sec}s")

        time.sleep(poll_interval_sec)
