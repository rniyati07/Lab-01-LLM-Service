# LLM Service — Lab 01

**Multi-provider LLM API · Real-time streaming · Structured extraction · Fault-tolerant routing**

![Python](https://img.shields.io/badge/Python-3.11.9-3776AB?style=flat-square&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688?style=flat-square&logo=fastapi&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Containerized-2496ED?style=flat-square&logo=docker&logoColor=white)
![Gemini](https://img.shields.io/badge/Gemini-API-4285F4?style=flat-square&logo=googlegemini&logoColor=white)
![Groq](https://img.shields.io/badge/Groq-API-F55036?style=flat-square)
![NVIDIA](https://img.shields.io/badge/NVIDIA-API-76B900?style=flat-square&logo=nvidia&logoColor=white)

**C3 iTech Technology · AI Engineering Internship · Milestone M1**  
Developed by **Niyati R.**

[Architecture](#3-system-architecture) · [Quick start](#7-local-setup-and-installation) · [API reference](#8-api-endpoints) · [Benchmarks](#10-model-latency-comparison) · [Docker](#12-docker-execution) · [Deployment](#13-deployment) · [Evidence](#14-implementation-evidence)

---

| LLM providers | Core lab features | Benchmark success | Fastest observed avg. latency |
| :---: | :---: | :---: | :---: |
| **3** | **4** | **27/27 (100%)** | **456.13 ms** (Groq) |

> [!NOTE]
> [Live chat on Vercel](https://lab-01-llm-service.vercel.app) · [Render API base URL](https://lab-01-llm-service.onrender.com) · [Swagger UI](https://lab-01-llm-service.onrender.com/docs) · [Health check](https://lab-01-llm-service.onrender.com/health)

## 1. Project Overview

A lightweight multi-provider LLM backend developed using FastAPI.
The service provides real-time response streaming, structured data
extraction, automatic provider fallback and response caching.
The Vercel frontend provides browser-based access to streaming chat.

The objective is to build a reliable and efficient LLM service using
free-tier API providers, reducing unnecessary API consumption while
maintaining service availability during provider failures.

## 2. Key Features

| Capability | Implementation |
|---|---|
| **Real-time streaming** | Genuine upstream LLM text streamed through Server-Sent Events (SSE). |
| **Structured extraction** | Schema-constrained JSON containing `name`, `amount` and `date`, independently validated with Pydantic. |
| **Automatic fallback** | Fixed priority: Gemini → Groq → NVIDIA, on eligible failures. |
| **Response caching** | Exact-match, bounded TTL cache for successfully completed chat responses; repeated requests bypass the providers. |
| Browser chat | Streams plain-text replies and shows provider, model, cache status, time to first token and service-reported latency. Each message is independent, and the transcript stays in page memory. |
| Reliability safeguards | Provider deadlines, concurrency limits, application-wide rate limiting and controlled errors. |
| Containerization | Slim Python image, pinned dependencies, non-root runtime and a single Uvicorn worker. |
| Interactive API documentation | FastAPI-generated Swagger UI and ReDoc. |

## 3. System Architecture

```mermaid
flowchart TD
    V[Vercel] -->|Serves frontend| B[Browser chat]
    B -->|POST /chat over HTTPS| A[FastAPI on Render]
    C[API client] --> A
    A -->|/health| H[Health status]
    A -->|/chat| K{Cache hit?}
    A -->|/extract| R[Fallback router]
    K -->|Yes| S[SSE response]
    K -->|No| R
    R --> P["Gemini → Groq → NVIDIA"]
    P -->|Chat| S
    P -->|Extraction| J[Validated JSON]
    S -->|SSE over HTTPS| B
```

Repeated chat requests are served from the TTL cache without an API call.
On a cache miss or extraction request, the router attempts providers in
priority order. Only successfully completed chat answers are cached.

> [!IMPORTANT]
> Chat fallback is allowed only before answer text is emitted. A midstream failure produces an SSE error instead of mixing answers from different models.

## 4. Technology Stack

| Component | Technology |
|---|---|
| Programming language | Python 3.11 |
| Backend framework | FastAPI |
| Frontend | Vite, vanilla JavaScript, CSS |
| ASGI server | Uvicorn |
| LLM integration | OpenAI-compatible asynchronous SDK |
| Data validation | Pydantic |
| Streaming protocol | Server-Sent Events (SSE) |
| Response cache | cachetools TTLCache |
| Configuration | python-dotenv |
| Testing | pytest, pytest-asyncio, Node.js test runner |
| Containerization | Docker |
| Deployment | Render (API), Vercel (frontend) |
| Version control | Git and GitHub |

## 5. Supported LLM Providers

| Priority | Provider | Model |
|---|---|---|
| 1 | Gemini | `gemini-3.5-flash-lite` |
| 2 | Groq | `openai/gpt-oss-20b` |
| 3 | NVIDIA | `nvidia/nemotron-3.5-super-vl-120b-a12b` |

All providers are accessed through OpenAI-compatible API interfaces.
The fallback order is fixed according to the lab requirements.

## 6. Project Structure

```text
Lab-01-LLM-Service/
├── app/
│   ├── __init__.py
│   ├── config.py
│   ├── schemas.py
│   ├── providers.py
│   ├── router.py
│   ├── cache.py
│   └── limits.py
├── scripts/
│   ├── smoke_test.py
│   └── benchmark.py
├── frontend/
│   ├── src/
│   │   ├── chat.js
│   │   ├── main.js
│   │   └── styles.css
│   ├── test/
│   │   └── chat.test.js
│   ├── .env.example
│   ├── index.html
│   ├── package.json
│   └── package-lock.json
├── tests/
│   ├── test_cors.py
│   └── test_service.py
├── results/
│   ├── benchmark_results.csv
│   ├── benchmark_summary.csv
│   └── latency_comparison.md
├── docs/
│   └── evidence/
├── main.py
├── Dockerfile
├── .dockerignore
├── .env.example
├── .gitignore
├── .python-version
├── requirements.txt
├── requirements-dev.txt
└── README.md
```

---

## 7. Local Setup and Installation

### Prerequisites

- Python 3.11
- Git
- Valid Gemini, Groq and NVIDIA API keys
- Docker Desktop (for containerized execution)

### Create a virtual environment

From the cloned project directory, execute:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

### Install dependencies

```powershell
python -m pip install -r requirements.txt
```

For development and automated testing:

```powershell
python -m pip install -r requirements-dev.txt
```

### Configure environment variables

Create a local `.env` file using the provided template:

```powershell
Copy-Item .env.example .env
```

Configure the following required variables in `.env`:

```dotenv
GEMINI_API_KEY=your_gemini_api_key
GEMINI_MODEL=gemini-3.5-flash-lite

GROQ_API_KEY=your_groq_api_key
GROQ_MODEL=openai/gpt-oss-20b

NVIDIA_API_KEY=your_nvidia_api_key
NVIDIA_MODEL=nvidia/nemotron-3.5-super-vl-120b-a12b
```

Use your own valid API credentials. Other configuration values
are documented in `.env.example`.

> [!CAUTION]
> Keep `.env` local. Never commit API credentials to GitHub or include them in screenshots.

### Start the application

```powershell
python -m uvicorn main:app --host 127.0.0.1 --port 8000
```

- Base URL: http://127.0.0.1:8000
- Swagger UI: http://127.0.0.1:8000/docs
- ReDoc: http://127.0.0.1:8000/redoc

### Start the chat frontend

Use Node.js 20.19+ on the 20.x line or Node.js 22.12+. Set
`CORS_ALLOWED_ORIGINS=http://127.0.0.1:5173` in the root `.env` and
start or restart FastAPI. Then run these commands from the repository root:

```powershell
Set-Location frontend
Copy-Item .env.example .env.local
npm.cmd ci
npm.cmd run dev
```

Open [local chat](http://127.0.0.1:5173). The sample sets
`VITE_API_BASE_URL` to `http://127.0.0.1:8000`.

## 8. API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| GET | `/health` | Check application availability |
| POST | `/chat` | Stream an LLM-generated answer |
| POST | `/extract` | Extract structured payment information |

### 8.1 Health Check

```powershell
Invoke-RestMethod http://127.0.0.1:8000/health
```

Response:

```json
{
  "status": "healthy",
  "service": "LLM Service",
  "milestone": "M1"
}
```

The health endpoint does not consume external API quota.

### 8.2 Streaming Chat

Request body:

```json
{
  "message": "Explain artificial intelligence in two sentences."
}
```

Example PowerShell request:

```powershell
'{"message":"Explain artificial intelligence in two sentences."}' |
    curl.exe -N -sS -X POST "http://127.0.0.1:8000/chat" `
    -H "Content-Type: application/json" --data-binary "@-"
```

The endpoint returns a `text/event-stream` response.

| SSE Event | Description |
|---|---|
| `meta` | Provider, model and cache status |
| `token` | Incremental answer text |
| `done` | Successful completion and latency metrics |
| `error` | Controlled streaming failure |

Repeating an identical successful request within the cache lifetime
returns the saved answer with `cache_hit: true`.

### 8.3 Structured Extraction

Request body:

```json
{
  "text": "Rahul paid 500 rupees on 3 Dec."
}
```

Example PowerShell request:

```powershell
Invoke-RestMethod `
    -Uri "http://127.0.0.1:8000/extract" `
    -Method Post `
    -ContentType "application/json" `
    -Body '{"text":"Rahul paid 500 rupees on 3 Dec."}' |
    ConvertTo-Json -Depth 5
```

Example response:

```json
{
  "data": {
    "name": "Rahul",
    "amount": 500.0,
    "date": "3 Dec"
  },
  "meta": {
    "provider": "gemini",
    "latency_ms": 850.25
  }
}
```

The latency value above is illustrative.

Missing or ambiguous fields are represented by `null`. Generated
JSON is independently validated using Pydantic before being returned.

## 9. Reliability and Configuration

| Parameter | Default value |
|---|---:|
| Connection timeout | 5 seconds |
| First answer chunk deadline | 15 seconds |
| Individual provider deadline | 30 seconds |
| Overall routing deadline | 75 seconds |
| Maximum input length | 3,000 characters |
| Chat output token budget | 512 |
| Extraction output token budget | 256 |
| Maximum concurrent upstream requests | 2 |
| Application request-rate limit | 30 requests/minute |
| Maximum cached responses | 256 |
| Cache lifetime | 30 minutes |

### Error Handling

| Status | Description |
|---|---|
| 200 | Successful response or established SSE stream |
| 400 | Explicit provider refusal before streaming |
| 422 | Invalid request body |
| 429 | Rate or concurrency limit exceeded |
| 503 | No eligible provider response available |

Errors occurring after SSE streaming begins are communicated through
an `error` event because the HTTP status has already been committed.

---

## 10. Model Latency Comparison

The three supported providers were benchmarked using direct streaming
requests, independently of the fallback router and response cache.

### Benchmark Methodology

- Three prompts covering factual, conceptual and reasoning tasks.
- Three repetitions per prompt per provider.
- Nine measured requests per provider.
- One warm-up request per provider, excluded from the measurements.
- Sequential execution with interleaved provider ordering.
- Identical system prompt and configured output token budget.
- Temperature: 0.2.
- Total measured requests: 27.

### Results

| Provider | Model | Successful | Avg TTFT (ms) | Avg Latency (ms) | Success Rate |
|---|---|---:|---:|---:|---:|
| Gemini | `gemini-3.5-flash-lite` | 9/9 | 858.47 | 989.17 | 100% |
| Groq | `openai/gpt-oss-20b` | 9/9 | **412.53** | **456.13** | 100% |
| NVIDIA | `nvidia/nemotron-3.5-super-vl-120b-a12b` | 9/9 | 579.74 | 1262.34 | 100% |

**TTFT:** Time to first non-empty answer chunk.

**Total latency:** Client-observed time from request initiation
through streaming completion and connection cleanup.

### Key Findings

> Groq delivered the lowest observed average latency in this run: **456.13 ms**, compared with 989.17 ms for Gemini.

- All 27 measured requests completed successfully.
- Groq achieved the lowest average TTFT and total latency.
- Groq recorded approximately 53.9% lower average total latency than Gemini.
- NVIDIA produced its first answer chunk faster than Gemini but had a higher average total latency.
- The prescribed Gemini → Groq → NVIDIA fallback order was retained.

These results represent a small, network-inclusive benchmark and
should not be interpreted as a comprehensive model quality evaluation.

### Reproduce the benchmark

```powershell
python -m scripts.benchmark
```

Benchmark artifacts:

- [Individual measurements](results/benchmark_results.csv)
- [Provider summary](results/benchmark_summary.csv)
- [Latency comparison](results/latency_comparison.md)

Re-running the benchmark makes live API requests and overwrites
the previous result files.

## 11. Testing and Validation

### Automated testing

```powershell
python -m pytest tests -v
npm.cmd --prefix frontend test
```

**Results:** All 22 backend tests and all 9 frontend tests passed.

The backend suite covers:

- Health endpoint and request validation
- Streaming response and cache retrieval
- Ordered provider fallback
- Complete provider failure
- First-token timeout
- Midstream interruption
- Explicit provider refusal
- Structured extraction fallback
- Concurrency and request-rate limits
- Streaming cancellation and resource cleanup
- Allowed and disallowed CORS origins

Provider responses are mocked during automated testing to avoid
unnecessary external API consumption. Frontend tests cover fragmented SSE,
Unicode, cache metadata, input validation and error handling.

### Live provider connectivity testing

```powershell
python -m scripts.smoke_test
```

Live validation covers non-streaming and streaming responses from
all three configured providers.

Fallback evidence uses simulated primary-provider failures with
real API responses from the selected fallback providers.

### Break the Bot self-testing

Niyati R. exercised 29 cases as both tester and service owner across classic traps, language and tokens,
structured extraction, engineering checks, and security. The baseline recorded
18 passes, seven failures, four partial outcomes, and zero blocked cases.
The provisional score was 9/58. Reciprocal peer testing was not performed.

The selected fix is Test 3.1. For `Rahul paid 500 rupees on 30 February 2026.`,
the deployed baseline returned `{"name":"Rahul","amount":500.0,"date":"30 February 2026"}`.
The local retest returned `{"name":"Rahul","amount":500.0,"date":null}`.
The extraction schema now checks explicit calendar dates and preserves valid
dates, relative date text, and ambiguous numeric dates.

The final automated run passed 38 backend and nine frontend tests.
See the [individual score sheet](docs/break-the-bot/own_score_sheet.md) and [consolidated report](docs/break-the-bot/self_test_results.md) for results and validation limits.

---

## 12. Docker Execution

Ensure Docker Desktop is running in Linux container mode.

### Build the image

```powershell
docker build -t llm-service:latest .
```

### Run the container

```powershell
docker run -d --name llm-service-container --env-file .env -p 127.0.0.1:8001:8000 llm-service:latest
```

API credentials are supplied at runtime and are not embedded
in the Docker image.

### Verify the container

```powershell
docker ps --filter "name=llm-service-container"
docker logs llm-service-container
```

### Check containerized API health

```powershell
Invoke-RestMethod http://127.0.0.1:8001/health
```

Docker API documentation:

http://127.0.0.1:8001/docs

### Stop the container

```powershell
docker stop llm-service-container
```

### Restart an existing container

```powershell
docker start llm-service-container
```

The application uses a single Uvicorn worker to maintain consistent
process-local caching and request-limit state.

## 13. Deployment

### Render API

**Platform:** Render\
**Runtime:** Docker (`python:3.11-slim`)\
**Instance type:** Free\
**Deployment status:** Successfully deployed\
**Branch:** `main`\
**Auto-deploy:** On Commit\
**Port:** `8000`\
**Health check path:** `/health`

Render builds the repository's `Dockerfile` and uses its default command
to start Uvicorn on `0.0.0.0:8000` with one worker. Render environment
variables supply API credentials and configuration at runtime.

### Vercel frontend

The chat is deployed on Vercel Hobby with `frontend/` as the root
directory, `npm run build` as the build command and `dist/` as the output
directory. Vercel builds with `VITE_API_BASE_URL=https://lab-01-llm-service.onrender.com`.
This value is public. Keep provider credentials in Render.

On Render, set `CORS_ALLOWED_ORIGINS=https://lab-01-llm-service.vercel.app`
as the sole production origin, without a trailing slash. FastAPI defaults
to an empty allowlist and permits `GET`, `POST` and `Content-Type` for
configured origins. Credentialed requests are disabled.

### Live Deployment Validation

| Test | Result |
|---|---|
| Health check | Passed (`healthy`) |
| Streaming chat | Passed (Groq, 11 chunks, 557.08 ms TTFT) |
| Repeated chat request | `cache_hit: true` (570.23 ms uncached, 1.84 ms cached) |
| Structured extraction | Passed (correct `name`, `amount` and `date`, 919.14 ms) |

The live timings are service-reported. Client-observed latency includes
network transit and client handling. The [provider benchmark](#10-model-latency-comparison)
used separate, direct client-to-provider requests. This single pair of
identical chat requests showed a 99.68% reduction in service-reported
latency (309.9× speedup).

## 14. Implementation Evidence

| Evidence | Screenshot |
|---|---|
| Provider connectivity | [View 1](docs/evidence/01_provider_connectivity-1.png) · [View 2](docs/evidence/01_provider_connectivity-2.png) |
| Streaming and response caching | [View](docs/evidence/02_streaming_and_cache.png) |
| Structured extraction | [View](docs/evidence/03_structured_extraction.png) |
| Automatic provider fallback | [View](docs/evidence/04_provider_fallback.png) |
| Automated testing | [View](docs/evidence/05_automated_tests.png) |
| Latency benchmarking | [View](docs/evidence/06_latency_benchmark.png) |
| Docker validation | [View](docs/evidence/07_docker_validation.png) |
| Render deployment | [View](docs/evidence/08_render_deployment.png) |
| Live API validation | [View 1](docs/evidence/09_live_api_validation-1.png) · [View 2](docs/evidence/09_live_api_validation-2.png) |
| Live Swagger UI | [View](docs/evidence/10_live_swagger.png) |

<details>
<summary>Preview: latency benchmark</summary>

![Terminal output showing the latency benchmark summary](docs/evidence/06_latency_benchmark.png)

</details>

## 15. Limitations

- Provider availability depends on external API services and free-tier quotas.
- The cache is in-memory and is cleared when the application restarts.
- Identical chat requests are cached using exact-match keys.
- Request limits are process-local and do not provide complete protection against public API abuse.
- Concurrent identical cache misses may generate separate API calls.
- The benchmark measures observed response latency rather than comprehensive response quality.
- A free-tier Render deployment may experience cold-start delays.

## M2 Cloudflare retrieval setup

In the Cloudflare dashboard, open **Workers & Pages**, select the **Free** account to use, and copy its **Account ID**. Open **My Profile → API Tokens → Create Token**, create a custom token with **Account → Workers AI → Read**, and restrict the token's account resources to **Include → Specific account →** that same account. The model-run API accepts Workers AI Read. The dashboard's Workers AI template grants both Read and Edit. [Cloudflare REST setup](https://developers.cloudflare.com/workers-ai/get-started/rest-api/) · [Run-model token permissions](https://developers.cloudflare.com/api/ai/methods/run-model/)

Add the account ID and token to the local, ignored `.env` as `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN`. Keep the existing M1 settings. M2 uses Gemini for generation and rewriting, Groq for evaluation, and Cloudflare for embeddings and reranking.

- `python -m scripts.check_retrieval --synthetic` sends two invented passages and an invented question to verify the Cloudflare account and both model responses.
- `python -m scripts.embed_documents --dry-run` validates chunks locally. Once the railway excerpts are authorized for Cloudflare, `python -m scripts.embed_documents --confirm-source-use` builds and validates the replacement index before publishing it in place.
- Once the railway excerpts are authorized for all three providers, `python eval.py --pilot --confirm-source-use` runs the ten-question pilot. `python eval.py --calibrate --confirm-source-use` measures the five variants. Set `RAG_MIN_RERANK_SCORE` to the measured Cloudflare threshold after reviewing the evaluation. The M2 endpoint requires a compatible index and a calibrated threshold.

---

## Author

**Niyati R.**  
B.E. Computer Science and Engineering (AI & ML)  
Sri Sairam Engineering College

Developed as part of the C3 iTech Technology AI Engineering Internship
— Lab 01, Milestone M1.
