"""Classifier client."""

from typing import Any, Dict
import requests

from .config import ClassifierConfig


def classify_text(cfg: ClassifierConfig, text: str, record_id: str) -> Dict[str, Any]:
    payload = {"values": [{"recordId": record_id, "data": {"text": text or ""}}]}
    r = requests.post(cfg.url, json=payload, timeout=cfg.timeout_sec)
    r.raise_for_status()
    j = r.json()
    values = j.get("values") or []
    if not values:
        return {
            "classification": "Internal",
            "confidence": 0.0,
            "has_pii": False,
            "has_special_category": False,
            "pii_flags": [],
            "reasons": ["classifier_empty_response"],
        }
    return values[0].get("data") or {}
