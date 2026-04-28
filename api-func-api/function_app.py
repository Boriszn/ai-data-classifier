import json, logging, os, re
from typing import List, Dict, Any
import azure.functions as func
import numpy as np
from fastembed import TextEmbedding
from ocr_crawler_logic.runner import run_once
import requests  # add near top with other imports


# --------------------------------------------------------------------------------------
# Azure Functions (Python v2) entry-point container
# --------------------------------------------------------------------------------------
app = func.FunctionApp()

# --------------------------------------------------------------------------------------
# Labels: concise descriptions become "targets" for zero-shot classification.
# The embedder compares document text to these label texts via cosine similarity.
# --------------------------------------------------------------------------------------
LABELS = {
  "Public": (
    "öffentliche Informationen; non-confidential; pour le grand public; para el público; "
    "per il pubblico; para o público; для всех; halka açık; broschüren, pressemitteilungen, website text"
  ),
  "Internal": (
    "interne Informationen; internal procedures; procédures internes; procesos internos; "
    "procedure interne; procedimentos internos; внутренние процедуры; iç süreçler; handbuch, team-notiz"
  ),
  "Confidential": (
    "vertrauliche geschäftsinformationen; confidential business info; informations confidentielles; "
    "información confidencial; informazioni riservate; informações confidenciais; конфиденциальная; gizli; "
    "verträge, preiskonditionen, auditplan, nda, finanzprognose, nicht extern"
  ),
  "Sensitive": (
    "besonders schützenswerte daten (art.9 dsgvo); special-category personal data; "
    "données personnelles sensibles; datos personales sensibles; dati personali sensibili; "
    "dados pessoais sensíveis; чувствительные персональные данные; hassas kişisel veriler; "
    "gesundheit, klinischer bericht, anamnese, therapie, mentale gesundheit, genetisch, biometrisch"
  )
}

SAMPLES = {
  "Public": [
    "Öffentliche Broschüre über ein neues Produkt.",
    "Public brochure about a new service.",
    "Texte de site destiné au grand public.",
    "Folleto público con información sobre un producto."
  ],
  "Internal": [
    "Interne Notiz zu Teamabläufen und Besprechungsroutinen.",
    "Internal note on team procedures and meeting routines.",
    "Note interne sur les procédures d’équipe.",
    "Nota interna sobre procesos y reuniones del equipo."
  ],
  "Confidential": [
    "Vertragliche Konditionen und Preisstaffeln, nicht zur externen Weitergabe.",
    "Contract terms and pricing schedules not for external distribution.",
    "Conditions contractuelles non destinées à l’extérieur.",
    "Términos de contrato y escalas de precios reservados."
  ],
  "Sensitive": [
    "Klinischer Befundbericht für Forschungszwecke, anonymisiert.",
    "Clinical case report for research use only, anonymized.",
    "Rapport clinique dédié à la recherche, anonymisé.",
    "Relatório clínico para pesquisa, anonimizado."
  ]
}

# --------------------------------------------------------------------------------------
# Regex: quick, deterministic PII & special-category signals (cheap + explainable).
# These guide/override the embedding decision to stay conservative when PII is present.
# --------------------------------------------------------------------------------------
RE_EMAIL   = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
RE_PHONE   = re.compile(r"\b(?:\+?\d{1,3}[-.\s]?)?(?:\(?\d{2,4}\)?[-.\s]?)?\d{3,4}[-.\s]?\d{3,4}\b")
RE_IBAN    = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{1,30}\b")
RE_CCARD   = re.compile(r"\b(?:\d[ -]*?){13,19}\b")
RE_NATID   = re.compile(r"\b(?:passport|id card|national id|sozialversicherungsnummer|ausweis)\b", re.I)
RE_HEALTH  = re.compile(r"\b(?:diagnosis|medical|gesundheit|patient|lab results|blood|icd-10)\b", re.I)
RE_SPECIAL = re.compile(r"\b(?:religion|ethnicity|sexual orientation|political|union|biometric|fingerprint|face scan)\b", re.I)

# --------------------------------------------------------------------------------------
# Tunables (env vars): tweak behavior at runtime without redeploy.
# - EMBED_MODEL: any FastEmbed-supported model (see TextEmbedding.list_supported_models()).
#   Good default for PoC: multilingual MiniLM (fast, small).
# - MIN_CONFIDENCE: if top semantic similarity is too low, prefer "Internal" over "Public".
# - SIM_SENSITIVE_BIAS: small nudge toward safer labels when PII is detected.
# --------------------------------------------------------------------------------------
DEFAULT_MODEL = "sentence-transformers/paraphrase-multilingual-mpnet-base-v2"
MIN_CONFIDENCE = float(os.getenv("MIN_CONFIDENCE", "0.45"))
SIM_SENSITIVE_BIAS = float(os.getenv("SIM_SENSITIVE_BIAS", "0.08"))
REQUESTED_MODEL    = os.getenv("EMBED_MODEL", DEFAULT_MODEL)
ALPHA = float(os.getenv("PROTOTYPE_WEIGHT", "0.7"))  # weight for prototypes vs. base label text

# Precompute label keys/texts for speed.
_LABEL_NAMES = list(LABELS.keys())
_LABEL_TEXTS = list(LABELS.values())

# Caches filled at cold-start.
MODEL: TextEmbedding | None = None
MODEL_NAME: str = REQUESTED_MODEL
_LABEL_EMBS: np.ndarray | None = None  # shape: (4, dim)


_LABEL_BASE = None      # (4, dim) from LABELS
_LABEL_PROTOS = None    # (4, dim) from SAMPLES
_LABEL_EMBS = None      # (4, dim) blended + normalized

# --------------------------------------------------------------------------------------
# Model loader with safe fallback:
#  - Uses requested model if supported; otherwise falls back to DEFAULT_MODEL.
#  - FastEmbed downloads ONNX weights on first use; cached under /tmp/fastembed by default.
# --------------------------------------------------------------------------------------
def _load_fastembed() -> tuple[TextEmbedding | None, str]:
    try:
        supported = {m.get("model"): m for m in TextEmbedding.list_supported_models()}
        name = REQUESTED_MODEL if REQUESTED_MODEL in supported else DEFAULT_MODEL
        if name != REQUESTED_MODEL:
            logging.warning("FastEmbed model '%s' not supported, falling back to '%s'", REQUESTED_MODEL, name)
        m = TextEmbedding(model_name=name, cache_dir="/tmp/fastembed")
        logging.info("FastEmbed model loaded: %s", name)
        return m, name
    except Exception as e:
        logging.exception("FastEmbed load failed: %s", e)
        return None, REQUESTED_MODEL

MODEL, MODEL_NAME = _load_fastembed()

# --------------------------------------------------------------------------------------
# Helpers: normalization, embedding, cosine, PII detection
# --------------------------------------------------------------------------------------
def _l2norm(x: np.ndarray) -> np.ndarray:
    """Row-wise L2 normalization so dot product == cosine similarity in [-1, 1]."""
    n = np.linalg.norm(x, axis=1, keepdims=True) + 1e-12
    return x / n

def _embed_texts(texts: List[str]) -> np.ndarray:
    """
    Encodes texts to embeddings.
    - E5 models like the 'passage:' prefix; MiniLM/mpnet do not need it.
    - FastEmbed returns an iterator; convert to ndarray and L2-normalize.
    """
    is_e5 = "e5" in (MODEL_NAME or "").lower()
    prompts = [(f"passage: {t}" if is_e5 else t) for t in texts]
    embs = list(MODEL.embed(prompts, batch_size=32, parallel=1))  # generator -> list
    return _l2norm(np.asarray(embs, dtype=np.float32))

def _ensure_label_embs() -> None:
    """Computes label embeddings once per process (cold-start) for fast scoring."""
    global _LABEL_BASE, _LABEL_PROTOS, _LABEL_EMBS
    if MODEL is None: return
    if _LABEL_BASE is None:
        _LABEL_BASE = _embed_texts(list(LABELS.values()))
    if _LABEL_PROTOS is None:
        protos = []
        for name in (_LABEL_NAMES):
            embs = _embed_texts(SAMPLES[name])
            protos.append(embs.mean(axis=0))
        _LABEL_PROTOS = _l2norm(np.vstack(protos))
    if _LABEL_EMBS is None:
        _LABEL_EMBS = _l2norm(ALPHA * _LABEL_PROTOS + (1.0 - ALPHA) * _LABEL_BASE)

def _cos(a: np.ndarray, b: np.ndarray) -> float:
    """Cosine similarity (dot product on unit vectors)."""
    return float(np.dot(a, b))

def _detect_pii(text: str) -> Dict[str, Any]:
    """
    Applies regex to detect common PII/special-category terms.
    Returns flags + booleans used for bias/overrides and for auditability.
    """
    flags = []
    if RE_EMAIL.search(text):   flags.append("email")
    if RE_PHONE.search(text):   flags.append("phone")
    if RE_IBAN.search(text):    flags.append("iban")
    if RE_CCARD.search(text):   flags.append("card")
    if RE_NATID.search(text):   flags.append("national_id")
    if RE_HEALTH.search(text):  flags.append("health_terms")
    if RE_SPECIAL.search(text): flags.append("special_category_terms")
    return {
        "flags": flags,
        "has_pii": bool(flags),
        "has_special": any(f in flags for f in ["health_terms", "special_category_terms"])
    }

# --------------------------------------------------------------------------------------
# Core classifier: combines regex signals + semantic similarity to labels.
# - Rules-only fallback if model not loaded or text is empty.
# - Biases/overrides enforce conservative labeling when PII is present.
# --------------------------------------------------------------------------------------
def _classify(snippet: str) -> Dict[str, Any]:
    snippet = (snippet or "")[:4000]  # trim for predictable latency
    pii = _detect_pii(snippet)

    # Fallback path: rules-only (occurs if model failed to load or text empty).
    if MODEL is None or not snippet.strip():
        label = "Sensitive" if pii["has_special"] else ("Confidential" if pii["has_pii"] else "Internal")
        return {"label": label, "confidence": 0.5, "pii": pii, "reasons": ["rules_only_fallback"]}

    _ensure_label_embs()
    emb_doc = _embed_texts([snippet])[0]
    sims = [_cos(emb_doc, _LABEL_EMBS[i]) for i in range(len(_LABEL_NAMES))]

    # Safety bias toward stricter classes if PII present.
    if pii["has_special"]:
        sims[_LABEL_NAMES.index("Sensitive")] += SIM_SENSITIVE_BIAS
    elif pii["has_pii"]:
        sims[_LABEL_NAMES.index("Confidential")] += SIM_SENSITIVE_BIAS / 2.0

    # Pick top label, then apply guardrails.
    top_idx   = int(np.argmax(sims))
    top_label = _LABEL_NAMES[top_idx]
    top_sim   = sims[top_idx]

    # Low semantic confidence → prefer Internal over Public.
    if top_sim < MIN_CONFIDENCE and top_label in ["Public", "Internal"]:
        top_label = "Internal"
    # PII guardrails.
    if pii["has_special"]:
        top_label = "Sensitive"
    elif pii["has_pii"] and top_label == "Public":
        top_label = "Confidential"

    # Softmax probability as an easy-to-read confidence (0..1).
    exp   = np.exp(np.array(sims, dtype=np.float32) - np.max(sims))
    probs = exp / np.sum(exp)
    conf  = float(probs[top_idx])

    reasons = []
    if pii["has_pii"]:
        reasons.append("pii:" + ",".join(pii["flags"]))
    reasons.append(f"embed_top={top_label}({top_sim:.3f})")

    return {"label": top_label, "confidence": round(conf, 3), "pii": pii, "reasons": reasons}

# --------------------------------------------------------------------------------------
# Response helpers in the exact shape Azure AI Search expects from a Web API skill.
# --------------------------------------------------------------------------------------
def _ok(record_id: str, payload: Dict[str, Any]) -> Dict[str, Any]:
    return {"recordId": record_id, "data": payload}

def _err(record_id: str, msg: str) -> Dict[str, Any]:
    return {"recordId": record_id, "errors": [{"message": msg}]}

# --------------------------------------------------------------------------------------
# /classify: main endpoint the Search WebApiSkill calls during indexing.
# Request:  {"values":[{"recordId":"...", "data":{"text": "..."}}, ...]}
# Response: {"values":[{"recordId":"...", "data":{classification,..}}, ...]}
# --------------------------------------------------------------------------------------
@app.route(route="classify", auth_level=func.AuthLevel.FUNCTION)
def classify(req: func.HttpRequest) -> func.HttpResponse:
    try:
        body = req.get_json()
    except Exception:
        return func.HttpResponse(json.dumps({"error":"Invalid JSON"}), status_code=400, mimetype="application/json")

    values  = body.get("values", [])
    results = []

    for rec in values:
        rid  = rec.get("recordId") or "unknown"
        data = rec.get("data") or {}
        # Accepts several common field names that upstream skills might produce.
        text = data.get("text") or data.get("content") or data.get("normalized_images_text") \
               or data.get("merged_content") or ""

        try:
            out = _classify(text)
            results.append(_ok(rid, {
                "classification":         out["label"],
                "confidence":             out["confidence"],
                "pii_flags":              out["pii"]["flags"],
                "has_pii":                out["pii"]["has_pii"],
                "has_special_category":   out["pii"]["has_special"],
                "reasons":                out["reasons"]
            }))
        except Exception as e:
            logging.exception("classification_failed")
            results.append(_err(rid, f"classification_failed: {e}"))

    return func.HttpResponse(json.dumps({"values": results}, ensure_ascii=False),
                             status_code=200, mimetype="application/json")

# --------------------------------------------------------------------------------------
# /embed (optional): quick health-check to verify the model runs and vectors are normalized.
# POST {"text":"hello"} → returns model name, dim, norm, and a small vector preview.
# --------------------------------------------------------------------------------------
@app.route(route="embed", auth_level=func.AuthLevel.FUNCTION)
def embed(req: func.HttpRequest) -> func.HttpResponse:
    try:
        body = req.get_json()
        text = (body.get("text") or "").strip()
    except Exception:
        return func.HttpResponse(json.dumps({"error":"Invalid JSON"}), status_code=400, mimetype="application/json")

    if MODEL is None:
        return func.HttpResponse(json.dumps({"error":"model_not_loaded"}), status_code=500, mimetype="application/json")
    if not text:
        return func.HttpResponse(json.dumps({"error":"missing text"}), status_code=400, mimetype="application/json")

    vec = _embed_texts([text])[0]
    dim = int(vec.shape[0])
    l2  = float(np.sqrt((vec**2).sum()))
    return func.HttpResponse(json.dumps({
        "model": MODEL_NAME, "dim": dim, "l2_norm": round(l2, 6),
        "vector_preview": [float(x) for x in vec[:8]]
    }, ensure_ascii=False), status_code=200, mimetype="application/json")


# @app.function_name(name="OcrCrawlerTimer")
# @app.schedule(schedule="0 */15 * * * *", arg_name="timer", run_on_startup=False, use_monitor=True)
# def ocr_crawler_timer(timer: func.TimerRequest) -> None:
#     # Runs every 15 minutes by default
#     limit = int(os.getenv("OCR_CRAWLER_LIMIT_FILES", "50"))
#     run_once(limit_files=limit)


@app.function_name(name="OcrCrawlerRunNow")
@app.route(route="ocr-crawler/run", auth_level=func.AuthLevel.FUNCTION, methods=["POST", "GET"])
def ocr_crawler_run_now(req: func.HttpRequest) -> func.HttpResponse:
    # Manual trigger: POST/GET /api/ocr-crawler/run?limit=10
    limit = int(req.params.get("limit", os.getenv("OCR_CRAWLER_LIMIT_FILES", "50")))
    res = run_once(limit_files=limit)
    return func.HttpResponse(body=str(res), status_code=200)



SEARCH_ENDPOINT = os.getenv("SEARCH_ENDPOINT", "").rstrip("/")
SEARCH_INDEX    = os.getenv("SEARCH_INDEX_NAME") or os.getenv("SEARCH_INDEX", "idx-files-classified")
SEARCH_API_KEY  = os.getenv("SEARCH_ADMIN_KEY") or os.getenv("SEARCH_API_KEY", "")
SEARCH_API_VER  = os.getenv("SEARCH_API_VERSION", "2025-09-01")

@app.route(route="files", auth_level=func.AuthLevel.FUNCTION, methods=["GET"])
def files(req: func.HttpRequest) -> func.HttpResponse:
    """
    GET /api/files?top=5&search=*&classification=Sensitive&has_pii=true
    Returns: { "count": <optional>, "items": [ ... ] }
    """
    if not (SEARCH_ENDPOINT and SEARCH_API_KEY and SEARCH_INDEX):
        return func.HttpResponse(
            json.dumps({"error": "Missing SEARCH_ENDPOINT / SEARCH_API_KEY / SEARCH_INDEX"}),
            status_code=500,
            mimetype="application/json",
        )

    top = int(req.params.get("top", "5"))
    search = (req.params.get("search") or "*").strip()
    classification = (req.params.get("classification") or "").strip()
    has_pii = (req.params.get("has_pii") or "").strip()

    # Optional filters (minimal)
    filters = []
    if classification:
        safe = classification.replace("'", "''")
        filters.append(f"classification eq '{safe}'")
    if has_pii:
        v = has_pii.lower() in ("1", "true", "yes")
        filters.append(f"has_pii eq {str(v).lower()}")
    odata_filter = " and ".join(filters) if filters else None

    url = f"{SEARCH_ENDPOINT}/indexes/{SEARCH_INDEX}/docs/search?api-version={SEARCH_API_VER}"
    headers = {"Content-Type": "application/json", "api-key": SEARCH_API_KEY}

    body = {
        "search": search,
        "top": top,
        "count": True,
        # return exactly the fields you showed in jq (+path so UI can link)
        "select": "metadata_storage_name,metadata_storage_path,classification,has_pii,classification_reasons",
    }
    if odata_filter:
        body["filter"] = odata_filter

    r = requests.post(url, headers=headers, json=body, timeout=20)
    if r.status_code >= 400:
        return func.HttpResponse(
            json.dumps({"error": "Azure AI Search query failed", "status": r.status_code, "details": r.text}),
            status_code=502,
            mimetype="application/json",
        )

    data = r.json()
    return func.HttpResponse(
        json.dumps({"count": data.get("@odata.count"), "items": data.get("value", [])}, ensure_ascii=False),
        status_code=200,
        mimetype="application/json",
    )

@app.route(route="kpi", auth_level=func.AuthLevel.FUNCTION, methods=["GET"])
def kpi(req: func.HttpRequest) -> func.HttpResponse:
    """
    GET /api/kpi?classification=&has_pii=&path_prefix=
    Returns dashboard KPIs using Azure AI Search facets:
      - total_count
      - by_classification (facet counts)
      - by_has_pii (facet counts)
    """
    if not (SEARCH_ENDPOINT and SEARCH_API_KEY and SEARCH_INDEX):
        return func.HttpResponse(
            json.dumps({"error": "Missing SEARCH_ENDPOINT / SEARCH_API_KEY / SEARCH_INDEX"}),
            status_code=500,
            mimetype="application/json",
        )

    classification = (req.params.get("classification") or "").strip()
    has_pii = (req.params.get("has_pii") or "").strip()
    path_prefix = (req.params.get("path_prefix") or "").strip()

    # Optional filter (same logic style as /files)
    filters = []
    if classification:
        safe = classification.replace("'", "''")
        filters.append(f"classification eq '{safe}'")
    if has_pii:
        v = has_pii.lower() in ("1", "true", "yes")
        filters.append(f"has_pii eq {str(v).lower()}")
    if path_prefix:
        safe = path_prefix.replace("'", "''")
        filters.append(f"startswith(metadata_storage_path,'{safe}')")
    odata_filter = " and ".join(filters) if filters else None

    url = f"{SEARCH_ENDPOINT}/indexes/{SEARCH_INDEX}/docs/search?api-version={SEARCH_API_VER}"
    headers = {"Content-Type": "application/json", "api-key": SEARCH_API_KEY}

    body = {
        "search": "*",
        "top": 0,        # we only want counts, not rows
        "count": True,
        "facets": [
            "classification,count:20",
            "has_pii,count:2"
        ],
    }
    if odata_filter:
        body["filter"] = odata_filter

    r = requests.post(url, headers=headers, json=body, timeout=20)
    if r.status_code >= 400:
        return func.HttpResponse(
            json.dumps({"error": "Azure AI Search KPI query failed", "status": r.status_code, "details": r.text}),
            status_code=502,
            mimetype="application/json",
        )

    data = r.json()
    facets = data.get("@search.facets", {}) or {}

    by_classification = {x["value"]: x["count"] for x in facets.get("classification", [])}
    by_has_pii_raw = {str(x["value"]).lower(): x["count"] for x in facets.get("has_pii", [])}

    out = {
        "total_count": data.get("@odata.count", 0),
        "by_classification": by_classification,
        "by_has_pii": {
            "true": by_has_pii_raw.get("true", 0),
            "false": by_has_pii_raw.get("false", 0),
        },
    }

    return func.HttpResponse(
        json.dumps(out, ensure_ascii=False),
        status_code=200,
        mimetype="application/json",
    )