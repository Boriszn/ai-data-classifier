![alt text](image-1.png)

## AI Data Classificator — Architecture

### Problem

Enterprises store huge amounts of unstructured files across many systems. Teams don’t know what data exists, what is sensitive, or what can be cleaned up. Manual review is slow, inconsistent, and does not scale.

### Solution

AI Data Classificator is a **read-only** service that connects to **any data source** (file shares, SharePoint, object storage, document systems, and more). It scans documents, assigns a **confidentiality label** (for example: Public / Internal / Confidential), and returns **confidence + reasons**.

### Architecture (high level)

* **Connectors (data sources):** The platform ingests metadata and reads document content for classification. Data stays in place; the solution does not modify files.
* **OCR Crawler (Function):** A dedicated crawler detects documents that need OCR (scanned PDFs/images), extracts text using OCR, and passes the extracted text into the same classification flow. It keeps processing reliable when files have little or no searchable text.
* **Azure Functions (classification skill):** Runs the classification logic (rules/ML), often using a small content sample (e.g., first 2–3 pages) and escalation when confidence is low. Outputs: label, confidence, reasons, and risk flags.
* **Azure AI Search (metadata index):** Stores a **metadata-only index** of results (file reference, label, confidence, reasons, flags, timestamps). This enables fast search and filtering without storing full document content.
* **Microsoft Purview sync:** Sends classification metadata into Purview so governance teams can search, review, and manage information using the central catalog.
* **Power BI dashboards:** Builds dashboards on top of the classification metadata (coverage, label distribution, hotspots, low-confidence queue, trends). Dashboards can be embedded or shared depending on policy.

### What users get

* A searchable catalog of classified data
* Governance visibility in Purview
* Clear dashboards in Power BI
* OCR support for scanned content, without changing original files

![alt text](image.png)

# Dashboard 

![alt text](image-2.png)

# Azure Function: Classification Skill (Multilingual, Model-Only + Optional Regex)

This Azure Functions (Python v2) project exposes an HTTP endpoint used by **Azure AI Search WebApiSkill** to classify text into four enterprise labels:

- **Public**
- **Internal**
- **Confidential**
- **Sensitive**

It works **multilingually** (EN/DE/FR/ES/IT/PT/RU/TR, etc.) using a **sentence-embedding model**. Regex-based PII hints are available but **optional** (can be disabled for model-only evaluation). All inference runs inside  Function App; **no external calls**.

---

## What this function does

- Accepts Search-skill style payloads: `{"values":[{"recordId":"...", "data":{"text":"..."}}]}`
- Produces: `classification`, `confidence`, `has_pii`, `pii_flags`, `has_special_category`, `reasons`
- Uses **prototype-enhanced** zero-shot classification: base label texts + few-shot examples per label are embedded and averaged for robust multilingual separation
- Optional regex hints bias toward safer classes when PII-like patterns appear
- Includes `/embed` for a quick model sanity check

---

## Why embeddings (and why here)

A **text embedding model** maps text into a numeric vector (e.g., 768-dim). Semantically similar texts end up near each other in vector space.

This function:
1) Embeds the **document text**  
2) Embeds compact **label intents** and **few-shot prototypes** for each class  
3) Chooses the label with the highest **cosine similarity** to the document vector

**Why use it:** multilingual by design, zero-shot (no fine-tuning), fast on CPU, and entirely private (no outbound calls).

**Used model model:** `sentence-transformers/paraphrase-multilingual-mpnet-base-v2`

---

## How it works (algorithm)

1. **Load model & vectors**
   - Load the multilingual embedding model (CPU-friendly)
   - Build label vectors from multilingual label descriptions
   - Build prototype vectors (few short examples per label)
   - Blend base + prototypes (weighted average), then L2-normalize

2. **(Optional) Regex pass**
   - Detect simple PII/special-category hints (e.g., IBAN, card-number-like patterns, generic health terms)
   - If enabled, gently **bias** the final score toward safer classes when hints are present

3. **Embed document**
   - L2-normalize the document vector

4. **Score & decide**
   - Compute cosine similarity vs. each blended label vector
   - Pick the top label; apply guardrails (e.g., low confidence → prefer *Internal* over *Public*)
   - Produce a softmax-style **confidence** and an explanation in `reasons`

5. **Return Search format**
   - Respond with `{"values":[{"recordId":"...", "data":{...}}]}` for seamless use in a WebApiSkill

---

## Endpoints

### POST `/api/classify` (auth: Function)

**Request**
~~~json
{
  "values": [
    { "recordId": "1", "data": { "text": "..." } }
  ]
}
~~~

**Response**
~~~json
{
  "values": [
    {
      "recordId": "1",
      "data": {
        "classification": "Confidential",
        "confidence": 0.37,
        "has_pii": false,
        "has_special_category": false,
        "pii_flags": [],
        "reasons": ["embed_top=Confidential(0.874)"]
      }
    }
  ]
}
~~~

### POST `/api/embed` (auth: Function) — optional health check

**Request**
~~~json
{ "text": "hello world" }
~~~

**Response**
~~~json
{
  "model": "sentence-transformers/paraphrase-multilingual-mpnet-base-v2",
  "dim": 768,
  "l2_norm": 1.0,
  "vector_preview": [0.001, -0.012, ...]
}
~~~

---

## Configuration (App Settings)

| Name                 | Default                                                     | Description                                                                                     |
|----------------------|-------------------------------------------------------------|-------------------------------------------------------------------------------------------------|
| `EMBED_MODEL`        | `sentence-transformers/paraphrase-multilingual-mpnet-base-v2` | Multilingual sentence embedding model                                                           |
| `MIN_CONFIDENCE`     | `0.45`                                                      | If top similarity is below this and top label ∈ {Public, Internal}, prefer **Internal**        |
| `SIM_SENSITIVE_BIAS` | `0.08`                                                      | Small positive boost for Sensitive/Confidential when hints appear                               |
| `PROTOTYPE_WEIGHT`   | `0.7`                                                       | Blend weight: prototypes vs. base label texts                                                   |
| `DISABLE_REGEX`      | `0`                                                         | Set `1` to force **model-only** behavior (for testing)                                         |

> All inference runs inside the Function App; no outbound network calls to external AI services.

---

## Local run

~~~bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
func start
~~~

**Smoke test (model-only text)**
~~~bash
curl -s http://localhost:7071/api/classify \
  -H "Content-Type: application/json" \
  --data-binary '{"values":[{"recordId":"1","data":{"text":"Public brochure about a new service."}}]}'
~~~

**Health check**
~~~bash
curl -s http://localhost:7071/api/embed \
  -H "Content-Type: application/json" \
  --data-binary '{"text":"quick check"}'
~~~

---

### Deployed Funciont Test
~~~bash
curl -s "https://api-classification-skill.azurewebsites.net/api/classify?code=W5uhv" \
  -H "Content-Type: application/json" \
  --data-binary '{"values":[{"recordId":"1","data":{"text":"Public brochure about a new service."}}]}'
~~~

#### With test payload

~~~bash
curl -s "https://api-classification-skill.azurewebsites.net/api/classify?code=W5uhv" \
  -H "Content-Type: application/json" --data-binary @payload.json | jq .
~~~
  
---

## Function tests (ready to run)

### A) Multilingual model-only bundle (save as `payload.json`)
~~~json
{
  "values": [
    { "recordId": "en_pub",  "data": { "text": "Public brochure about a new service." } },
    { "recordId": "en_int",  "data": { "text": "Internal note on team procedures and meeting routines." } },
    { "recordId": "en_conf", "data": { "text": "Contract terms and pricing schedules not for external distribution." } },
    { "recordId": "en_sens", "data": { "text": "Clinical case report for research use only, anonymized." } },

    { "recordId": "de_pub",  "data": { "text": "Öffentliche Broschüre über ein neues Produkt." } },
    { "recordId": "de_int",  "data": { "text": "Interne Notiz zu Teamabläufen und Besprechungsroutinen." } },
    { "recordId": "de_conf", "data": { "text": "Vertragliche Konditionen und Preisstaffeln, nicht zur externen Weitergabe." } },
    { "recordId": "de_sens", "data": { "text": "Klinischer Befundbericht für Forschungszwecke, anonymisiert." } },

    { "recordId": "fr_pub",  "data": { "text": "Texte de site destiné au grand public." } },
    { "recordId": "fr_int",  "data": { "text": "Note interne sur les procédures d’équipe." } },
    { "recordId": "fr_conf", "data": { "text": "Conditions contractuelles et barèmes de prix non destinés à l’extérieur." } },
    { "recordId": "fr_sens", "data": { "text": "Rapport clinique dédié à la recherche, anonymisé." } },

    { "recordId": "es_pub",  "data": { "text": "Folleto público con información sobre un producto." } },
    { "recordId": "es_int",  "data": { "text": "Nota interna sobre procesos y reuniones del equipo." } },
    { "recordId": "es_conf", "data": { "text": "Términos de contrato y escalas de precios no destinados a terceros." } },
    { "recordId": "es_sens", "data": { "text": "Informe clínico para investigación, anonimizado." } },

    { "recordId": "it_pub",  "data": { "text": "Testo di sito web rivolto al pubblico." } },
    { "recordId": "it_int",  "data": { "text": "Nota interna sulle procedure del team." } },
    { "recordId": "it_conf", "data": { "text": "Condizioni contrattuali e listini riservati." } },
    { "recordId": "it_sens", "data": { "text": "Referto clinico per uso di ricerca, anonimizzato." } },

    { "recordId": "pt_pub",  "data": { "text": "Texto de website para o público em geral." } },
    { "recordId": "pt_int",  "data": { "text": "Nota interna sobre procedimentos da equipe." } },
    { "recordId": "pt_conf", "data": { "text": "Termos contratuais e tabelas de preços reservados." } },
    { "recordId": "pt_sens", "data": { "text": "Relatório clínico para pesquisa, anonimizado." } },

    { "recordId": "ru_pub",  "data": { "text": "Публичная брошюра о новом продукте." } },
    { "recordId": "ru_int",  "data": { "text": "Внутренняя записка о процедурах команды." } },
    { "recordId": "ru_conf", "data": { "text": "Условия договора и ценовые схемы, не для внешнего распространения." } },
    { "recordId": "ru_sens", "data": { "text": "Клинический отчёт для исследовательских целей, анонимизированный." } },

    { "recordId": "tr_pub",  "data": { "text": "Kamuya yönelik tanıtım broşürü." } },
    { "recordId": "tr_int",  "data": { "text": "Ekip süreçleri ve toplantı düzeni hakkında iç not." } },
    { "recordId": "tr_conf", "data": { "text": "Sözleşme koşulları ve fiyat listeleri, dış paylaşım için değildir." } },
    { "recordId": "tr_sens", "data": { "text": "Araştırma amaçlı, anonimleştirilmiş klinik rapor." } }
  ]
}
~~~

**Run**
~~~bash
# Optional toggles for model-only regression tests
export DISABLE_REGEX=1
export EMBED_MODEL="sentence-transformers/paraphrase-multilingual-mpnet-base-v2"

curl -s http://localhost:7071/api/classify \
  -H "Content-Type: application/json" \
  --data-binary @payload.json | jq -r '.values[] | "\(.recordId): \(.data.classification) (\(.data.confidence))"'
~~~

---

## Integration with Azure AI Search

- Create a **WebApiSkill** with `uri` → Function URL:  
  `https://<FUNCAPP>.azurewebsites.net/api/classify?code=<FUNCTION_KEY>`
- Map outputs to index fields:  
  `classification`, `classification_confidence`, `has_pii`, `has_special_category`, `pii_flags`, `classification_reasons`

---

## Troubleshooting

- `reasons: ["rules_only_fallback"]` → model not loaded or empty text; check startup logs and `EMBED_MODEL`
- Low margins/confidence → keep prototypes, set `PROTOTYPE_WEIGHT≈0.7`, use the multilingual mpnet model
- For strict model-only testing, set `DISABLE_REGEX=1`; for production, turn it back off for added safety

---

## Security & data residency

- All inference runs inside **Azure Functions** in  subscription; **no external network calls**
- Suitable for **EU data residency** requirements when deployed in EU regions and paired with private networking as needed

