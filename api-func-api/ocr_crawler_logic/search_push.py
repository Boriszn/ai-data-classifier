"""Azure AI Search Push API."""

from typing import Any, Dict, List
import requests

from .config import SearchConfig


def push_batch(cfg: SearchConfig, docs: List[Dict[str, Any]]) -> None:
    url = f"{cfg.endpoint}/indexes/{cfg.index_name}/docs/index"
    headers = {"api-key": cfg.api_key, "Content-Type": "application/json"}
    payload = {"value": docs}
    r = requests.post(url, params={"api-version": cfg.api_version}, headers=headers, json=payload, timeout=60)
    if r.status_code >= 300:
        raise RuntimeError(f"Search Push failed {r.status_code}: {r.text[:1000]}")
