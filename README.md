# Z-Operator - Business Productivity (Phase 3)

Backend-only autonomous browser agent powered by **FastAPI**, **LangGraph**, **Playwright (Chromium)**, **SQLite/SQLAlchemy**, **OpenPyXL**, and **Groq** (`openai/gpt-oss-20b` strictly locked).

> **Scope:** Backend only, no product frontend, no MCP, Groq only, `openai/gpt-oss-20b` only.

Phase 3 adds Excel/CSV input, approved bulk workflows, reports, SMTP/official WhatsApp adapters, persistent schedules, website monitoring and notifications. Start with the [Phase 3 implementation and API guide](PHASE3.md), [.env.example](.env.example), and [verified test results](TEST_RESULTS.md). The existing Phase 1/2 APIs remain available; the foundation walkthrough below is retained for compatibility.

---

## Architecture Overview

| Module | Path | Responsibility |
|---|---|---|
| **1. Project Foundation** | `app/core/`, `app/db/`, `app/main.py` | Config, structured JSON logging with redaction, API-key/Bearer auth, user isolation, domain exceptions, SQLite WAL DB & versioned migrations, Swagger UI |
| **2. Centralised LLM Gateway** | `app/llm/` | Single entrypoint locked to Groq `openai/gpt-oss-20b`, `reasoning_effort=low`, user-isolated SQLite cache, call/token budgets, concurrency semaphore, Retry-After handling, bounded retries |
| **3. Browser Engine** | `app/browser/` | Isolated Playwright Chromium sessions (headed/headless, persistent profiles), URL allowlist, redirect/new-tab validation, CAPTCHA/MFA safety stop |
| **4. DOM Intelligence** | `app/dom/` | Deterministic DOM + ARIA extractor, temporary element refs (`e1`, `e2`…), semantic locators, compact representation, secret redaction, prompt-injection neutralization |
| **5. Intent Engine & Planner** | `app/planner/` | Known deterministic rules first; LLM fallback for unfamiliar queries using observed page controls |
| **6. LangGraph Executor** | `app/executor/` | `understand_task → check_cache → plan → observe → execute → verify → complete/recover/finalize` with persistent checkpoints, loop detection, timeout, cancellation & strict verification |
| **7. Human Approval & Security** | `app/security/` | Deterministic risk classifier, SHA-256 action-hash binding, automatic invalidation on parameter change, cross-user protection |
| **8. Data Extraction & Evidence** | `app/extraction/` | Deduplication, expected-count verification, source URL & UTC timestamp metadata, OpenPyXL multi-sheet Excel reports, screenshot evidence |
| **9. Task History & APIs** | `app/api/` | Sessions, tasks, execution review, SSE event stream, approvals, JSON results, Excel/screenshot downloads, LLM usage stats |
| **10. Demo CRM & Tests** | `app/demo_crm/`, `tests/` | Local HTML CRM fixture with pagination, filters, forms & prompt-injection row; Pytest suite with all LLM calls mocked |

---

## Setup Instructions (Windows / PowerShell)

```powershell
cd E:\Z-Operator

# 1. Install dependencies
pip install -r requirements.txt

# 2. Install Playwright Chromium
python -m playwright install chromium

# 3. Configure environment
Copy-Item .env.example .env
# Edit .env and set GROQ_API_KEY (required for unfamiliar queries and recovery)

# 4. Run the API server
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --reload-dir app --timeout-graceful-shutdown 5 --loop app.core.event_loop:browser_event_loop
```

- **Swagger UI:** `http://127.0.0.1:8000/docs`
- **Demo CRM Fixture:** `http://127.0.0.1:8000/demo-crm/enquiries`
- **Health Check:** `http://127.0.0.1:8000/health`

`USE_LLM_FOR_CHAT=false` is the default. Known commands use deterministic rules
with zero LLM calls. Unfamiliar queries and unsupported conditions (such as
relative dates and exclusions) fall back to Groq using the target page's compact
DOM, conversation context and local date. Observed element references are bound
to selectors before execution. Existing approved plans and saved workflow
replays continue without reinterpreting their actions. Setting
`USE_LLM_FOR_CHAT=true` explicitly forces LLM planning for new requests.
Restart the backend after changing `.env`. Failed LLM requests report an error
rather than executing a guessed plan.

---

## Authentication

All `/api/v1/*` endpoints require authentication using either:
- Header `X-API-Key: zop-dev-key-change-me`
- Or `Authorization: Bearer zop-dev-key-change-me`

API keys are configured in `.env` as comma-separated `user_id:api_key` pairs (`API_KEYS`). All tasks, sessions, caches, approvals, results, and usage stats are isolated by `user_id`.

---

## Acceptance Test Walkthrough (Swagger)

1. Open `http://127.0.0.1:8000/docs`.
2. Click **Authorize** and enter `zop-dev-key-change-me`.
3. Call `POST /api/v1/tasks` with:
   ```json
   {
     "instruction": "Open the demo CRM, retrieve all pending enquiries and generate an Excel report.",
     "execute_immediately": true
   }
   ```
4. Inspect the response:
   - `status`: `"completed"`
   - `verification_json.verified`: `true`
   - `llm_usage.calls_used`: `0` for this known deterministic command
   - `excel_download_url`: `"/api/v1/results/{task_id}/excel"`
5. Download the Excel workbook via `GET /api/v1/results/{task_id}/excel` (contains **Extracted Records** with all 7 pending enquiries and **Evidence Metadata** sheet).
6. Review full execution evidence via `GET /api/v1/tasks/{task_id}/review`.

---

## API Endpoint Summary

| Method | Endpoint | Purpose |
|---|---|---|
| `GET` | `/health` | Service health & locked LLM provider/model |
| `POST` | `/api/v1/sessions` | Create isolated browser session |
| `GET` | `/api/v1/sessions` | List user's browser sessions |
| `DELETE` | `/api/v1/sessions/{session_id}` | Close & persist browser session |
| `POST` | `/api/v1/tasks` | Create (and optionally execute) task |
| `POST` | `/api/v1/tasks/{task_id}/execute` | Execute pending/suspended task |
| `GET` | `/api/v1/tasks` | Task history (filterable by `status`) |
| `GET` | `/api/v1/tasks/{task_id}` | Task status, plan, verification & LLM usage |
| `POST` | `/api/v1/tasks/{task_id}/cancel` | Cancel running/pending task |
| `GET` | `/api/v1/tasks/{task_id}/review` | Full recorded execution review (actions, approvals, extractions, screenshots, LLM logs) |
| `GET` | `/api/v1/tasks/{task_id}/events` | Server-Sent Events (SSE) progress stream |
| `GET` | `/api/v1/approvals` | List approval requests |
| `POST` | `/api/v1/approvals/{approval_id}/approve` | Approve exact bound action hash (optional `?resume=true`) |
| `POST` | `/api/v1/approvals/{approval_id}/reject` | Reject action and cancel task |
| `GET` | `/api/v1/results/{task_id}` | Extracted JSON results |
| `GET` | `/api/v1/results/{task_id}/excel` | Download generated `.xlsx` report |
| `GET` | `/api/v1/results/{task_id}/screenshots/{screenshot_id}` | Download screenshot evidence |
| `GET` | `/api/v1/usage/llm` | Aggregated LLM usage & cache savings |
| `GET` | `/api/v1/usage/llm/logs` | Detailed LLM call logs |

---

## Default LLM Budgets

- `MAX_LLM_CALLS_PER_TASK=10` (retries count against budget)
- `MAX_TOTAL_TOKENS_PER_TASK=12000`
- `MAX_CONCURRENT_LLM_REQUESTS=1`
- `MAX_LLM_RETRIES=2`

---

## Running Tests

```powershell
python -m pytest -v
```

> On Windows environments where `%TEMP%` restricts `pytest` temp directories, pass `--basetemp=.pytest_tmp`.

All automated tests mock Groq LLM calls and use an isolated temporary SQLite database.

### Historical Phase 1 Baseline

- **Status:** `19 passed in 9.51s` (including live headless Chromium E2E acceptance test against `/demo-crm/enquiries`, extracting all 7 paginated `Pending` enquiries with `0` LLM calls, generating a verified `.xlsx` workbook, screenshot evidence, and enforcing cross-user isolation).

---

## Known Limitations (Phase 1)

- SSE event bus is in-memory (single-process); multi-worker deployments should swap in Redis Pub/Sub in a future phase.
- Deterministic planner covers standard read-only table extraction, filtering, pagination, Excel export, and simple navigation. Arbitrary multi-step forms fall back to the single-call Groq planner (`openai/gpt-oss-20b`).
- Screenshot redaction masks password fields and `[data-sensitive="true"]` elements; arbitrary PII rendered as plain text inside images is not OCR-masked in Phase 1.
- Live Groq API calls require a valid `GROQ_API_KEY` in `.env` with access to `openai/gpt-oss-20b`.
#   Z - O p e r a t o r  
 