# LLM Service — Milestones M1 & M2

Multi-provider LLM API with streaming, structured extraction and grounded document question answering.

![Python](https://img.shields.io/badge/Python-3.11-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688?style=flat-square&logo=fastapi&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Containerized-2496ED?style=flat-square&logo=docker&logoColor=white)
![Cloudflare](https://img.shields.io/badge/Cloudflare-Workers_AI-F38020?style=flat-square&logo=cloudflare&logoColor=white)

**C3 iTech Technology · AI Engineering Internship**  
Developed by **Niyati R.**

[Live chat](https://lab-01-llm-service.vercel.app) · [Render API](https://lab-01-llm-service.onrender.com) · [Swagger UI](https://lab-01-llm-service.onrender.com/docs) · [Health check](https://lab-01-llm-service.onrender.com/health)

[Architecture](#2-system-architecture) · [M1 benchmark](#3-m1--llm-service) · [M2 RAG](#4-m2--chat-with-your-document) · [Evaluation](#5-m2-evaluation) · [Setup](#6-local-setup) · [API reference](#7-api-reference) · [Testing and CI](#8-testing-and-ci) · [Deployment](#9-docker-and-deployment)

| M1 benchmark success | M2 indexed chunks | M2 final correctness | M2 correct abstention | Backend tests |
| :---: | :---: | :---: | :---: | :---: |
| 27/27 | 155 | 25/30 (83.33%) | 6/6 | 138 passed |

## 1. Project overview

A lightweight FastAPI service developed across two internship milestones. M2 extends the existing M1 application instead of replacing it. Both milestones share the same repository and deployment.

| Milestone | Objective | Main capabilities |
|---|---|---|
| M1 — Build Your LLM Service | Reliable multi-provider LLM backend | SSE streaming, structured extraction, automatic fallback and TTL caching |
| M2 — Chat With Your Document | Evidence-grounded question answering | PDF ingestion, hybrid retrieval, reranking, conversation-aware rewriting, citations and relevance gating |

The Vercel frontend provides the original M1 streaming chat. M2 document answering is exposed through the FastAPI `/answer` endpoint and Swagger UI.

## 2. System architecture

### M1 — Multi-provider service

```mermaid
flowchart LR
    U[Browser or API client] --> A[FastAPI]
    A -->|/chat| C{Cache hit?}
    C -->|Yes| S[SSE response]
    C -->|No| R[Provider router]
    A -->|/extract| R
    R --> P[Gemini → Groq → NVIDIA]
    P --> S
    P --> J[Validated JSON]
```

### M2 — Retrieval-augmented generation

```mermaid
flowchart TD
    D[PDFs] --> P[Parse and review]
    P --> C[Chunk and embed]
    C --> I[Local vector index and BM25]
    Q[Question and history] --> W[Standalone question]
    W --> K{Cache hit?}
    K -->|Yes| A[Answer and citations]
    K -->|No| H[Hybrid retrieval and RRF]
    I --> H
    H --> R[Rerank top 20 to top 5]
    R --> G{Relevance gate}
    G -->|Pass| L[Gemini grounded generation]
    L --> V[Citation validation]
    V -->|Valid| A
    V -->|Invalid| N[Abstain]
    G -->|Reject| N
```

### Technology stack

| Layer | Technology |
|---|---|
| Backend and validation | Python 3.11, FastAPI, Uvicorn, Pydantic |
| LLM integration | OpenAI-compatible asynchronous SDK; HTTPX for Workers AI |
| Parsing and OCR | PyMuPDF, pdfplumber, Tesseract, Pillow; Gemini Vision comparison |
| Retrieval | NumPy cosine similarity, BM25, RRF, Cloudflare Workers AI |
| Cache and configuration | cachetools TTLCache, python-dotenv |
| Frontend | Vite, vanilla JavaScript, CSS |
| Testing and deployment | pytest, pytest-asyncio, Node.js test runner, GitHub Actions, Docker, Render, Vercel |

## 3. M1 — LLM Service

### Features

- Genuine upstream text streaming using Server-Sent Events (SSE).
- Structured extraction of `name`, `amount` and `date`, validated with Pydantic.
- Fixed fallback priority: Gemini → Groq → NVIDIA on eligible failures. Fallback stops once answer text has been emitted; midstream errors do not mix model outputs.
- Exact-match response caching for successfully completed chat responses.
- Provider deadlines, rate and concurrency limits, and controlled error responses.
- Browser chat showing provider, model, cache status, time to first token and service-reported latency.

### Provider latency benchmark

Three prompts × three repetitions × three providers = **27 measured requests**, excluding one warm-up per provider. Requests were streamed directly from providers, without the application cache or fallback router, using the same prompt configuration and temperature 0.2.

| Provider | Model | Success | Avg. TTFT (ms) | Avg. latency (ms) |
|---|---|---:|---:|---:|
| Gemini | `gemini-3.5-flash-lite` | 9/9 | 858.47 | 989.17 |
| Groq | `openai/gpt-oss-20b` | 9/9 | **412.53** | **456.13** |
| NVIDIA | `nvidia/nemotron-3.5-super-vl-120b-a12b` | 9/9 | 579.74 | 1262.34 |

Groq recorded the lowest average latency and TTFT in this small, network-inclusive experiment. TTFT measures time to the first nonempty answer chunk. The prescribed fallback order was retained. A separate M1 deployment test measured 570.23 ms uncached versus 1.84 ms cached for one identical request pair (99.68% reduction in service-reported latency).

```powershell
python -m scripts.benchmark
```

Results: [Individual measurements](results/benchmark_results.csv) · [Provider summary](results/benchmark_summary.csv) · [Latency comparison](results/latency_comparison.md). Re-running the benchmark makes live API calls and replaces the result files.

### Break the Bot self-testing

The 29-case baseline recorded 18 passes, 7 failures and 4 partial outcomes (provisional score: 9/58). Reciprocal peer testing was not performed. The selected fix added explicit calendar-date validation: `30 February 2026` now returns a null date rather than an invalid date string. The post-fix run passed 38 backend and 9 frontend tests.

[Score sheet](docs/break-the-bot/own_score_sheet.md) · [Self-testing report](docs/break-the-bot/self_test_results.md)

## 4. M2 — Chat With Your Document

### Corpus and ingestion

The corpus covers Indian Railways passenger information, including reservation, Tatkal, refunds, luggage, passenger amenities and policy circulars.

| Corpus statistic | Count |
|---|---:|
| Source PDFs | 16 |
| Selected and reviewed physical PDF pages | 32 |
| Indexed chunks | 155 |
| Text chunks (including 3 genuine scan chunks) | 125 |
| Table chunks | 30 |
| Embedding dimensions | 1,024 |

Sources: [Railway Board — Trains at a Glance 2026](https://rb.indianrailways.gov.in/show-directorate/preview/228), Railway Board reservation circulars and the [East Coast Railway circular listing](https://eastcoastrail.indianrailways.gov.in/offerings/schemes-and-services/preview/188). Source names, URLs and physical page numbers are retained in the index metadata. The corpus is reviewed, normalized factual evidence, not a verbatim transcription or a guarantee that every rule is currently in force.

The project owner reports that the source-use authorization issue has been resolved; the earlier evaluation report records the unresolved status at the time of measurement. Retain the supporting permission audit and applicable attribution. External processing and redistribution must remain within the established permissions. See the [Railway Board copyright policy](https://rb.indianrailways.gov.in/policies/copyright-policy).

### Parser comparison

Five representative pages were compared, including two normal-text pages, a structured table, a difficult table and a scan. The following are individual measured runs; they are not full-corpus accuracy estimates.

| Page type | Observed comparison | Selected approach |
|---|---|---|
| Normal text | Tatkal circular: PyMuPDF 0.016 s (288 words); pdfplumber 0.114 s (286 words) | PyMuPDF; pdfplumber fallback |
| Structured table | Both extracted the same 3 tables; pdfplumber 0.339 s vs PyMuPDF 1.296 s | pdfplumber; PyMuPDF fallback |
| Difficult luggage table | Both native table extractors returned no tables; Tesseract 3.089 s retained all 15 checked numeric values; Gemini Vision returned a RECITATION error | Tesseract and verified manual table reconstruction |
| Scanned reservation circular | Tesseract 1.330 s; Gemini Vision 4.201 s; both preserved 7 checked policy facts | Local Tesseract; flag uncertain output for review |

The unified parser routes by page characteristics, preserves headings and source metadata, and flags uncertain titles or extraction results. Text is chunked into up to 120 words with 30-word overlap; complete tables and necessary footnotes are kept together. Only reviewed chunks enter the index.

[Full parser comparison](docs/parser_comparison.md)

### Retrieval and answer generation

| Stage | Implementation |
|---|---|
| Embeddings | Cloudflare `@cf/qwen/qwen3-embedding-0.6b`, normalized 1,024-dimensional vectors |
| Dense and sparse search | NumPy cosine similarity and BM25 keyword matching |
| Hybrid ranking | Reciprocal rank fusion (RRF), up to 20 candidates |
| Reranking | Cloudflare `@cf/baai/bge-reranker-base`, top 5 evidence chunks; windowing for long passages |
| Conversation | Gemini rewrites follow-up questions into standalone retrieval queries |
| Cache | Rewritten question, index fingerprints and pipeline settings identify cached grounded answers |
| Relevance gate | Highest reranker score must be at least `0.15`; low-relevance requests bypass answer generation |
| Generation | Gemini receives only numbered evidence blocks and must use physical-page citation markers |
| Grounding validation | Validates chunk references, page markers and exact excerpts of normalized evidence; invalid responses fail closed |

Groq GPT-OSS 20B acts as an independent evaluation judge when deterministic grading is insufficient. NVIDIA remains available for M1; it is not used for M2 retrieval or generation. A versioned manifest validates index dimensions, ordering and SHA-256 fingerprints. `.gitattributes` preserves the exact bytes of committed index artifacts across Windows and Linux.

## 5. M2 evaluation

The [golden dataset](golden.json) has 30 questions: 12 normal-text, 6 table-based, 6 scanned-document and 6 unanswerable. All configurations use the same corpus; answer caching is disabled during measurement. The baseline is vector-only retrieval without rewriting or a relevance gate.

### Incremental comparison

| Configuration | Right page in top 5 | Expected citation | Correct / 30 | Correct abstention | False gate rejection |
|---|---:|---:|---:|---:|---:|
| Vector-only baseline | 23/24 | 20/24 | 25 | 5/6 | 0/24 |
| + Hybrid retrieval | 23/24 | 21/24 | 27 | 6/6 | 0/24 |
| + Reranking | 22/24 | 21/24 | 27 | 6/6 | 0/24 |
| + Question rewriting | 24/24 | 22/24 | 28 | 6/6 | 0/24 |
| + Initial relevance gate (0.84769380) | 24/24 | 18/24 | 23 | 6/6 | 5/24 |
| **Final (gate 0.15 + revised prompt)** | **24/24** | **20/24** | **25** | **6/6** | **0/24** |

### Baseline vs final latency and cost

| Metric | Baseline | Final |
|---|---:|---:|
| Correctness | 83.33% | 83.33% |
| Top-5 source-page retrieval | 95.83% | 100% |
| Correct abstention | 83.33% | 100% |
| Median latency | 2.185 s | 2.649 s |
| p95 latency | 6.149 s | 7.879 s |
| Recorded input tokens/question | 1,449.3 | 1,502.6 |
| Recorded output tokens/question | 137.8 | 144.8 |
| Partial estimated paid cost/question | $0.000641 | $0.000678 |

Latency excludes judging and pacing. Cost estimates are incomplete: only 82 of 172 recorded calls in the final run had priced usage, so these figures are not total costs or actual billing. See the full report for token accounting and pricing assumptions.

### Findings and attempted fixes

| Failure | Attempted improvement | Outcome |
|---|---|---|
| High relevance threshold rejected answerable questions | Lowered threshold from 0.84769380 to 0.15 | Four previously rejected cases became correct; final false gate rejections fell from 5 to 0 |
| `table-06`: invalid grounded output | Lowered threshold; preserved strict validation | Correct retrieval, but answer still rejected |
| `scan-04`: omitted requested time calculation | Revised prompt to require all requested parts and evidence-supported calculations | Final answer still graded incorrect |
| `text-06`: correct answer, unexpected citation | Question rewriting improved expected-page retrieval | Expected citation still missing from final answer |

The final system improves retrieval and abstention relative to baseline, but does not improve overall correctness or expected citation coverage. The ungated rewritten variant recorded the highest correctness (28/30, 93.33%). The final gate trades off generation cost and safety against possible rejection. Threshold tuning used the golden set, so the headline result is in-sample rather than an independent generalization estimate.

[Full evaluation report](report.md) · [Evaluator](eval.py) · [Golden questions](golden.json)

## 6. Local setup

### Prerequisites

Python 3.11, Git and valid Gemini, Groq, NVIDIA and Cloudflare credentials. Docker Desktop is optional for local container testing. Tesseract OCR and separate ingestion dependencies are needed only to rebuild parsed document content.

```powershell
git clone https://github.com/rniyati07/Lab-01-LLM-Service.git
Set-Location Lab-01-LLM-Service
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements-dev.txt
Copy-Item .env.example .env
```

Configure `.env`:

```dotenv
GEMINI_API_KEY=your_gemini_api_key
GEMINI_MODEL=gemini-3.5-flash-lite
GROQ_API_KEY=your_groq_api_key
GROQ_MODEL=openai/gpt-oss-20b
NVIDIA_API_KEY=your_nvidia_api_key
NVIDIA_MODEL=nvidia/nemotron-3.5-super-vl-120b-a12b
CLOUDFLARE_ACCOUNT_ID=your_cloudflare_account_id
CLOUDFLARE_API_TOKEN=your_cloudflare_api_token
RAG_MIN_RERANK_SCORE=0.15
```

Use a Cloudflare token scoped to the relevant account with Workers AI model-run permission. See [Cloudflare REST setup](https://developers.cloudflare.com/workers-ai/get-started/rest-api/). Never commit `.env`, include credentials in screenshots or embed secrets in the Docker image.

### Start the API

```powershell
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

[Swagger UI](http://127.0.0.1:8000/docs) · [ReDoc](http://127.0.0.1:8000/redoc) · [Health check](http://127.0.0.1:8000/health)

### Use or rebuild the index

The small prebuilt index is loaded from `data/parsed/`. No separate vector database is required. The runtime needs `chunks.json`, `vectors.npy` and `manifest.json` together; do not edit them independently.

```powershell
# Optional: ingestion dependencies (not needed for API serving)
python -m pip install -r requirements-ingest.txt
# Test Cloudflare connectivity using synthetic passages only
python -m scripts.check_retrieval --synthetic
# Validate current chunks without API calls
python -m scripts.embed_documents --dry-run
# Rebuild only when external processing of the source is authorized
python -m scripts.embed_documents --confirm-source-use
```

The parser, chunker and embedder are in `scripts/`. Use each script's `--help` for input and output paths. Source documents and intermediate parsing/evaluation artifacts are kept local.

### M1 browser frontend (optional)

Use Node.js 20.19+ (20.x) or 22.12+. Set `CORS_ALLOWED_ORIGINS=http://127.0.0.1:5173` in the root `.env` and restart FastAPI.

```powershell
Set-Location frontend
Copy-Item .env.example .env.local
npm.cmd ci
npm.cmd run dev
```

Open [local chat](http://127.0.0.1:5173). The frontend example points to `http://127.0.0.1:8000`.

## 7. API reference

| Method | Endpoint | Description |
|---|---|---|
| GET | `/health` | Application availability; no external API call |
| POST | `/chat` | Stream a general LLM response via SSE |
| POST | `/extract` | Extract validated structured payment information |
| POST | `/answer` | Answer from indexed documents with citations or abstain |

### 7.1 M1 — Streaming and extraction

```powershell
'{"message":"Explain artificial intelligence in two sentences."}' |
    curl.exe -N -sS -X POST "http://127.0.0.1:8000/chat" `
    -H "Content-Type: application/json" --data-binary "@-"
```

The `text/event-stream` response uses `meta`, `token`, `done` and `error` events. Repeating a successful identical request within its TTL returns `cache_hit: true`.

```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:8000/extract" `
    -Method Post -ContentType "application/json" `
    -Body '{"text":"Rahul paid 500 rupees on 3 Dec."}' |
    ConvertTo-Json -Depth 5
```

Expected extracted data: `{"name":"Rahul","amount":500.0,"date":"3 Dec"}`. Missing, invalid or ambiguous fields are represented by `null` where applicable. The response also includes provider and latency metadata.

### 7.2 M2 — Document answering

Request:

```json
{
  "question": "What is the normal advance reservation period?",
  "history": []
}
```

Illustrative grounded response using a verified indexed excerpt (actual wording may vary):

```json
{
  "answer": "The advance reservation period is 60 days, excluding the journey date [p.1].",
  "found": true,
  "citations": [
    {
      "source": "Advance Reservation Circular 2024.pdf",
      "page": 1,
      "quote": "Effective 1 November 2024 advance reservation reduced from 120 days to 60 days excluding journey date."
    }
  ]
}
```

For follow-up questions, include previous `user` and `assistant` messages in the `history` array. History accepts up to 10 messages; questions and message content are limited to 3,000 characters. The system rewrites the follow-up before retrieval.

Example PowerShell call against the deployed API:

```powershell
Invoke-RestMethod -Uri "https://lab-01-llm-service.onrender.com/answer" `
    -Method Post -ContentType "application/json" `
    -Body '{"question":"What is the normal advance reservation period?","history":[]}' |
    ConvertTo-Json -Depth 5
```

If evidence is insufficient or generated citations fail validation, the response is:

```json
{
  "answer": "I don't know. I could not find this in the document.",
  "found": false,
  "citations": []
}
```

### Reliability and error handling

| Setting | Default |
|---|---:|
| Connect / first-token / provider / overall deadline | 5 / 15 / 30 / 75 s |
| Input length | 3,000 characters |
| M1 chat / extraction token budgets | 512 / 256 |
| Concurrent upstream requests | 2 |
| Application-wide rate limit | 30 requests/minute |
| Cache size / TTL | 256 responses / 30 minutes |

HTTP `400` indicates provider refusal, `422` invalid input or an overlong reranking query, `429` a request limit and `503` temporary service failure. After an SSE stream starts, errors are emitted as SSE events rather than changing the HTTP status.

## 8. Testing and CI

```powershell
python -m pytest -q
npm.cmd --prefix frontend test
```

**Recorded results:** 138 backend tests passed locally and on GitHub Actions; 9 frontend tests passed in the M1 validation. Backend tests cover provider routing, streaming, cache, CORS, extraction, index integrity, chunking, retrieval, grounding and evaluation logic. Mocked provider calls avoid unnecessary live API consumption.

### Reproduce the evaluation

Run live evaluation only when source and provider permissions are established. Use separate report paths to preserve the consolidated report.

```powershell
# Required ten-case regression gate
python eval.py --n 10 --min-score 0.70 --stage improved --confirm-source-use --report data/parsed/ci_report.md
# Full five-stage experiment using the configured threshold
python eval.py --n 30 --confirm-source-use --report data/parsed/full_eval_report.md
# Offline BM25 coverage diagnostic (not a replacement for live evaluation)
python eval.py --offline
```

The original experiments and threshold calibration are documented in [report.md](report.md). New live runs can vary due to provider availability and model responses.

### GitHub Actions

The [evaluation workflow](.github/workflows/eval.yml) runs on push using Python 3.11. It installs development dependencies, runs the mocked test suite and executes a ten-question live evaluation against the same index. The score gate returns a nonzero exit status below 70%.

Required repository secrets: `GEMINI_API_KEY`, `GROQ_API_KEY`, `NVIDIA_API_KEY`, `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN`. The inspected workflow also checks the repository variable `RAG_SOURCE_USE_CONFIRMED=true` before sending source material to providers. This flag records authorization; it does not establish permission by itself.

**CI status:** 138 tests verified passing; the latest inspected golden-evaluation run was blocked by the authorization-variable check. A successful live CI run, a deliberate prompt-regression failure and a restored green run must be verified and documented separately. Do not count a configuration failure as a score-based regression demonstration.

[Workflow runs](https://github.com/rniyati07/Lab-01-LLM-Service/actions)

## 9. Docker and deployment

```powershell
docker build -t llm-service:latest .
docker run -d --name llm-service-container --env-file .env -p 127.0.0.1:8001:8000 llm-service:latest
Invoke-RestMethod http://127.0.0.1:8001/health
docker logs llm-service-container
docker stop llm-service-container
```

The image uses `python:3.11-slim`, pinned runtime dependencies, a non-root user and one Uvicorn worker. Only the prebuilt runtime index is copied into the application image; ingestion tools and raw documents are excluded. Credentials are injected at runtime.

| Deployment | Configuration |
|---|---|
| Render API | Docker, Free instance, `main` branch, port 8000, `/health` health check |
| Vercel chat | `frontend/` root, `npm run build`, `dist/` output |
| Production CORS | `CORS_ALLOWED_ORIGINS=https://lab-01-llm-service.vercel.app` |
| Frontend API URL | `VITE_API_BASE_URL=https://lab-01-llm-service.onrender.com` |

M2 uses the existing Render service with the additional Cloudflare variables and configured relevance threshold. A Windows/Linux line-ending hash mismatch initially caused `/answer` to return 503; preserving index bytes in Git addressed this deployment blocker. The project owner reports completion of live text, table, scan, follow-up and abstention checks after redeployment. Individual response payloads have not been independently verified in this README revision.

## 10. Repository structure

```text
Lab-01-LLM-Service/
├── app/                     # M1 service, answer.py and retrieval.py
├── scripts/                 # Benchmark, parser, chunker, embedder and diagnostics
├── data/parsed/
│   ├── chunks.json          # Reviewed evidence and source metadata
│   ├── vectors.npy          # Normalized embedding matrix
│   └── manifest.json        # Index integrity metadata
├── frontend/                # M1 Vite chat
├── tests/                   # Automated regression tests
├── results/                 # M1 latency benchmark artifacts
├── docs/                    # Parser comparison and implementation evidence
├── .github/workflows/eval.yml
├── .gitattributes           # Cross-platform index integrity
├── .env.example
├── main.py
├── golden.json              # M2 evaluation questions
├── eval.py                  # M2 evaluation runner
├── report.md                # Consolidated M2 results
├── requirements.txt         # API runtime
├── requirements-dev.txt     # Testing
├── requirements-ingest.txt  # Offline ingestion
├── Dockerfile
└── README.md
```

## 11. Evidence and limitations

| Artifact | Reference |
|---|---|
| M1 implementation screenshots | [Evidence directory](docs/evidence/) |
| M1 self-testing | [Break-the-Bot report](docs/break-the-bot/self_test_results.md) |
| M2 parser experiment | [Parser comparison](docs/parser_comparison.md) |
| M2 evaluation | [Consolidated report](report.md) |
| M2 CI | [GitHub Actions](https://github.com/rniyati07/Lab-01-LLM-Service/actions) — green/red screenshot verification pending |

- Free-tier APIs and Render cold starts can affect availability and latency. In-memory caches and rate limits reset on restart; they are not complete public API abuse protection.
- The corpus contains selected pages and reviewed factual summaries, not complete documents. Answers reflect indexed evidence rather than live railway updates.
- Correct retrieval does not guarantee correct generation. Strict citation validation can reject otherwise useful responses; the final run retains all five incorrect cases.
- The relevance threshold was tuned on observed golden questions; cost accounting and independent generalization validation remain incomplete.

## Author

**Niyati R.**  
B.E. Computer Science and Engineering (AI & ML)  
Sri Sairam Engineering College

Developed as part of the C3 iTech Technology AI Engineering Internship — Lab 01 (M1) and Lab 02 (M2).
