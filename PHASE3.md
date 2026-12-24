# Phase 3 - Business Productivity

Phase 3 is implemented in `app/productivity`, `app/api/productivity.py` and the existing workflow, security, executor and database services. The application remains backend only. No MCP integration, additional LLM provider, additional model or payment feature was added. Groq remains locked to `openai/gpt-oss-20b`.

## Implementation

| Service | Behavior |
|---|---|
| Excel input | Bounded XLSX/CSV uploads, worksheet selection, detected headers, workflow parameter mapping, required/type validation, empty rows, duplicate detection, invalid row details and preview |
| Bulk operator | Snapshot of validated records and workflow version, exact scope approval, bounded chunks/concurrency, individual task references, progress, pause/resume/cancel, persistent claims, safe recovery and Excel results |
| Report Studio | XLSX/CSV, selected columns, Excel number formats, styled headers, filters, extra worksheets, numeric statistics, record counts, timestamps, source URLs and evidence references |
| Email | SMTP with STARTTLS or SSL, To/CC/BCC, deterministic templates, owned report attachments, approval, durable deduplication, bounded safe retries and per-recipient SMTP evidence |
| WhatsApp | Explicit mock mode or official Meta Graph API with approved templates and XLSX document media; no browser messaging or unofficial APIs |
| Scheduler | Persistent one-time/daily/weekly/monthly/interval schedules, UTC occurrences, IANA timezones, calendar triggers, pause/resume/update/cancel, missed execution policies, history and atomic worker claims |
| Website watcher | Saved extraction replay, normalized snapshots, count/content/field/status/new/removed comparisons, ignored fields, threshold crossings and notifications |
| Notifications | Transactional task completion/failure, approval, report, delivery failure and budget alerts; scheduled failure and website change alerts; persistent deduplication; optional approved email delivery |
| Audit/access | User ownership checks on uploads, batches, workflows, schedules, watchers, notifications, deliveries and report downloads; task/workflow/report/approval/provider associations |

The demo CRM retains its existing HTML fixture. Its store now supports concurrent bulk writes, deterministic updates/removals and identifiers that remain unique after deletion. No product frontend was created.

## Execution and approval rules

Bulk previews validate every eligible record against the saved workflow parameter schema. Duplicate uploaded rows are recorded as skipped. Invalid upload rows stay in the upload validation report and are excluded from execution. Batch approval binds the exact parameter data, workflow definition/version, chunk size and concurrency. A changed scope needs a new preview and approval. `/items` exposes the actual parameters for review.

A durable execution claim is written before each record runs. The same user/workflow definition/parameter combination cannot execute again in another batch. Successful, failed, skipped and unconfirmed records remain separate. A worker interruption or unknown runner result is unconfirmed. Unconfirmed operations are never retried automatically. Recovery only releases a stale batch worker claim, retains per-record claims and permits remaining pending records to continue. Pause/cancel stop new records; in-flight records finish so their outcomes can be recorded. Resume after a pause waits for the existing worker to drain.

Productivity replay reuses the Phase 2 browser engine, workflow substitution, risk classification, action approvals, evidence timeline and execution checkpoints. It disables LLM healing. High-risk steps receive fresh action-bound approval records under the verified batch/schedule authorization. Unknown modifications require review. Modifying workflows need a configured verification condition or successful verification action; a click alone cannot confirm a productivity modification. The generic task executor and checkpoint resume APIs cannot restart productivity or unconfirmed tasks.

Delivery approval binds To/CC/BCC, rendered subject/body, channel/transport, official template parameters, report association and attachment content hash. Changes invalidate approval. A database claim prevents concurrent sends and resends across identical previews. Sending the same accepted delivery again returns its recorded outcome. A lost response or partial acceptance is unconfirmed and blocks automatic resend. Only explicit temporary SMTP rejection is retried, at most `EMAIL_MAX_RETRIES + 1` attempts. BCC addresses are included in the envelope and excluded from message headers.

Scheduled modifications require `authorize_recurring=true`. Authorization includes the workflow definition/version, parameters (including recipients/actions), calendar frequency/timezone, missed execution policy and validity period. Scope changes and workflow edits require renewed authorization. Expired authorization pauses execution. Unconfirmed scheduled outcomes also pause the schedule for review. Scheduled occurrences use a persisted UTC key, a unique constraint and an atomic parent claim; workers sharing the same SQLite database cannot claim the same occurrence or overlap different occurrences of the same schedule.

## Setup and environment

```powershell
cd E:\Z-Operator
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m playwright install chromium
Copy-Item .env.example .env
.\.venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

Do not overwrite an existing `.env`. All configuration examples are in [.env.example](.env.example). Settings are read on startup. Inject production secrets from a deployment secret store into the process environment; credentials are not stored in productivity database records or accepted/read back by configuration APIs. Protect local `.env` files with OS permissions; `.env` is ignored by version control. API status endpoints expose readiness without credentials. SMTP passwords/usernames and WhatsApp access tokens are excluded from Settings representations/serialization, and transport failures are recorded without raw credential-bearing exceptions. Credential-based SMTP requires TLS or SSL.

| Variables | Defaults / purpose |
|---|---|
| `MAX_UPLOAD_SIZE_MB`, `MAX_UPLOAD_ROWS` | `10`, `5000`; maximum accepted file size and data records |
| `BULK_DEFAULT_BATCH_SIZE`, `BULK_MAX_CONCURRENCY` | `25`, `2`; batching default and API concurrency cap |
| `EMAIL_TRANSPORT` | `mock` or `smtp`; production requires explicit SMTP selection |
| `SMTP_HOST`, `SMTP_PORT` | SMTP server; port `587` by default |
| `SMTP_USERNAME`, `SMTP_PASSWORD`, `SMTP_FROM_ADDRESS` | Inject server credentials and sender address |
| `SMTP_USE_TLS`, `SMTP_USE_SSL` | STARTTLS `true`, implicit SSL `false`; use SSL with the server's SSL port when needed |
| `EMAIL_MAX_RETRIES` | `2`; only safe, explicitly rejected attempts are retried |
| `WHATSAPP_TRANSPORT` | `mock` or `official_api`; mock responses are explicitly labelled |
| `WHATSAPP_API_URL` | `https://graph.facebook.com/v27.0`; configure an account-supported Meta API version |
| `WHATSAPP_PHONE_NUMBER_ID`, `WHATSAPP_ACCESS_TOKEN` | Official authorized sender ID and access token |
| `SCHEDULER_ENABLED`, `SCHEDULER_POLL_SECONDS` | `true`, `5`; persistent schedule polling starts/stops with application lifespan |
| `SCHEDULER_DEFAULT_TIMEZONE` | `UTC`; used when a schedule creation request omits timezone |
| `NOTIFICATION_DEDUP_WINDOW_SECONDS` | `300`; watcher notification cooldown; lifecycle notifications also use a five-minute cooldown |

The existing Groq/model, API keys, storage, database, browser allowlist, approval TTL and task timeouts still apply. No new dependency family was introduced; APScheduler is bounded to `<4` for the calendar-trigger API in use.

## Database migrations

Migrations run automatically at startup. Back up an existing database and artifact directory before deployment.

- v4 `phase3_business_productivity`: uploads, batch/items, reports, delivery audit, schedules/runs, watchers and notifications, plus lookup indexes.
- v5 `productivity_safety_and_runtime`: durable `operation_claims`; delivery approval/content hashes, accepted timestamp, official template metadata and recipient responses; schedule misfire policy/grace; watcher threshold rules.

The v5 migration adds missing columns to existing v4 tables without deleting data. Existing delivered timestamps are retained as historical data; new sends use `accepted_at` for acceptance. Legacy scope hashes must be renewed before new external operations. SQLite startup migrations are serialized with `BEGIN IMMEDIATE`, and schema updates/version records are committed atomically. Migration reruns are idempotent. Concurrent upgrade from a simulated v4 database is covered by tests.

## API reference

Swagger: `http://127.0.0.1:8000/docs`; OpenAPI: `/openapi.json`. All endpoints below require `X-API-Key` or Bearer authentication and are prefixed with `/api/v1`. Domain validation errors return 422, ownership/policy failures 403, missing entities 404. Phase 1 and Phase 2 routes remain available. Phase 3 response timestamps are UTC with an explicit offset.

| Method | Path | Purpose |
|---|---|---|
| POST | `/uploads` | Multipart `file`, optional `sheet_name`, `workflow_id`, `required_fields_json`, `field_types_json`, `column_mapping_json` |
| GET | `/uploads/{id}` | Header/row preview, valid/invalid/duplicate counts and errors |
| POST | `/uploads/{id}/map-columns` | JSON mapping, required fields/types, worksheet and optional saved workflow |
| POST | `/bulk/batches` | Preview using `upload_id`, `workflow_id`, name, batch size and concurrency |
| GET | `/bulk/batches/{id}` | Persistent status, counts and report link |
| GET | `/bulk/batches/{id}/items` | Exact parameters and individual outcomes/task references |
| POST | `/bulk/batches/{id}/approve` | Approve preview; supply `expected_scope_hash` |
| POST | `/bulk/batches/{id}/execute` | Execute approved pending records and produce a report |
| POST | `/bulk/batches/{id}/pause`, `/resume`, `/cancel`, `/recover` | Execution lifecycle and stale-worker recovery |
| GET | `/bulk/batches/{id}/events` | SSE using the existing event bus |
| POST | `/reports/from-task` | `task_id`, name, format, selected columns and `column_formats` |
| POST | `/reports` | Structured rows, columns, extra `sheets`, formatting, source/task/evidence metadata |
| GET | `/reports`, `/reports/{id}/download` | Owned report history/download |
| POST | `/deliveries/preview` | Channel, recipients, CC/BCC, deterministic subject/body variables, report/task/workflow and official template |
| POST | `/deliveries/{id}/approve`, `/send`, `/recover` | Exact delivery approval, send and stale-send review |
| GET | `/deliveries`, `/deliveries/{id}` | User-scoped delivery audit and provider evidence |
| GET | `/deliveries/config/status` | Non-secret email/WhatsApp readiness and limitations; configure transport through server environment |
| POST | `/schedules` | Create a validated saved-workflow schedule |
| GET | `/schedules`, `/schedules/{id}`, `/schedules/{id}/history` | Definition, next occurrence and execution history |
| PUT | `/schedules/{id}` | Replace definition, retaining ID/history; explicitly renew modified external-action authorization |
| POST | `/schedules/{id}/pause`, `/resume` | Schedule lifecycle |
| DELETE | `/schedules/{id}` | Cancel future occurrences |
| POST | `/watchers` | Authorized target URL, workflow, key/watch/ignore fields and thresholds |
| GET | `/watchers`, `/watchers/{id}` | User-owned monitor definitions |
| PUT | `/watchers/{id}` | Replace definition and reset baseline |
| POST | `/watchers/{id}/run` | Replay saved extraction with `params`; compare resulting snapshots |
| POST | `/watchers/{id}/check` | Deterministically compare supplied `current_rows` |
| POST | `/watchers/{id}/pause`, `/resume` | Monitor lifecycle |
| DELETE | `/watchers/{id}` | Cancel monitor |
| GET | `/notifications?unread_only=true&category=website_change` | Filter persistent notifications |
| POST | `/notifications/{id}/read` | Mark owned notification read |
| POST | `/notifications/{id}/email-preview` | `recipients`; deterministic email preview requiring the normal delivery approval/send steps |

Column mapping is source-to-parameter, e.g. `{"Full Name":"customer","Email Address":"email"}`. Supported input field types are `string`, `email`, `number`, `boolean`, `date`. Workbook formulas remain escaped text and are never calculated. This also escapes formula-like literal strings. Workbook macros, embedded files, external workbook links, oversized archives, duplicate/reserved headers and unsafe control characters are rejected. Reports escape formula-like headers, cells and metadata, including legacy Excel exports.

Report example:

```json
{"name":"Daily results","file_format":"xlsx","rows":[{"Customer":"Alice","Count":2}],"columns":["Customer","Count"],"column_formats":{"Count":"0"},"sheets":{"Details":[{"Note":"Reviewed"}]}}
```

Live WhatsApp preview includes the actual approved template identity/parameters alongside the local message preview:

```json
{"channel":"whatsapp","recipients":["+919876543210"],"message_template":"Daily report ready","report_id":"<owned-xlsx-report-id>","whatsapp_template":{"name":"report_ready","language":"en_US","body_parameters":["Daily"]}}
```

The account must already have the corresponding authorized Meta template, with a document header when attaching XLSX. The adapter uploads media and sends template messages through the official API. See [Meta's media-template request](https://www.postman.com/meta/whatsapp-business-platform/request/2qbotrb/send-message-template-media).

Schedule example:

```json
{"workflow_id":"<saved-extraction-workflow-id>","name":"CRM daily monitor","schedule_type":"daily","timezone":"Asia/Kolkata","hour":9,"minute":30,"params":{},"misfire_policy":"coalesce"}
```

`once` uses `run_at`; `weekly` also accepts `day_of_week`; `monthly` accepts days 1-31 and skips months without that day; `interval` requires positive `interval_minutes`. `coalesce` executes one late occurrence and advances to the next future occurrence. `skip` records an overly late occurrence as skipped according to `misfire_grace_seconds`. Calendar jobs skip nonexistent spring-forward wall times and use the first occurrence of an ambiguous fall-back time. Intervals follow elapsed UTC time.

Attach a watcher to the same extraction workflow to evaluate snapshots after scheduled runs. The baseline emits no change alert. Record order, ignored timestamp fields and layout do not affect structured comparisons. Example threshold: `{"field":"Amount","operator":"gt","value":100}`; `__count__` targets record count. Operators: `gt`, `gte`, `lt`, `lte`, `eq`, `ne`. Configured threshold rules notify on crossing into the condition rather than on every poll while it remains true. Without threshold rules, ordinary record and field differences trigger alerts; `threshold_count_delta` applies to count comparisons, while record membership changes remain meaningful.

## Verification

Run:

```powershell
.\.venv\Scripts\python.exe -m pytest -q --basetemp=.pytest_phase3_verified --junitxml=.pytest_phase3_results.xml
```

The complete suite covers Phases 1, 2 and 3. Groq is mocked; SMTP and official WhatsApp are mocked; live browser tests call only the local demo CRM. The full end-to-end acceptance implementation is [test_phase3_real_acceptance.py](tests/test_phase3_real_acceptance.py):

1. Browser extraction retrieves all seven pending CRM enquiries, generates/downloads Excel and sends it through the approved mock email transport.
2. An actual Excel upload maps to a saved customer-creation workflow. After scope approval, browser form submissions create two CRM records, verify them and generate a downloadable batch result report. Re-execution creates no duplicate records.
3. Persisted schedule occurrences execute a saved paginated CRM extraction, establish a watcher baseline, detect an added record and persist a change notification.

The test checks both the mocked Groq client and persisted usage: zero LLM calls. Additional regressions cover malformed/malicious uploads, mapping/types, negative numbers, formula headers, unique files, partial failures, pause/resume/cancel, worker interruption, stale approval invalidation, cross-batch deduplication, concurrent delivery/schedule claims, SMTP refusal/uncertainty, official media requests, timezone/DST/month ends, migration upgrades, notification cooldowns, optional email approval and user isolation. See `TEST_RESULTS.md` for the final recorded run.

## Known limitations

- Live SMTP and Meta accounts were not used during testing. Mock acceptance is explicitly labelled and does not represent production delivery.
- SMTP acceptance and Meta message IDs establish `accepted`, never recipient `delivered`. No authenticated DSN/Meta webhook receiver is implemented, so recipient-confirmed delivery is unavailable. No API can arbitrarily mark a delivery delivered.
- Official WhatsApp requires valid account capabilities, credentials and pre-approved templates. XLSX media is supported; CSV media is rejected. Template creation/account verification and opt-in management remain external administrative responsibilities.
- Transport configuration is server environment configuration with a read-only readiness API. There is no database credential editor or production secret-store integration in the product API.
- Claims give at-most-once execution attempts. A database transaction cannot guarantee exactly-once external side effects after a lost provider/browser response; these are unconfirmed, retained for review and never silently retried. Generic task resume cannot bypass these guards.
- Schedules persist in SQLite and use APScheduler calendar triggers with a lightweight polling dispatcher. Workers must share the same database and artifact directory. Distributed multi-host databases/filesystems and PostgreSQL have not been validated. Dispatch within each worker is sequential; polling granularity defaults to five seconds and custom intervals are in minutes.
- SSE remains the existing process-local bus. In multi-worker deployments, use the persistent progress/history APIs for authoritative state; cross-worker event broadcast is not implemented.
- Watchers compare the latest stored structured snapshot. They do not provide a complete archive of every unchanged poll, semantic visual diffs or arbitrary JavaScript conditions. A modified watcher starts a new baseline.
- Reports/raw uploads are protected by authenticated ownership checks and the host filesystem; encryption at rest, retention cleanup and antivirus integration are outside this implementation.

## CRM dictation and planner schema handling

The local demo CRM recognizes explicit creation instructions such as:

> Open CRM and add customer named Arun Kumar with email arun@gmail.com and subject "Enterprise is not working" and status Pending.

Name, email and subject are required. The known form supports Pending, Open and Resolved. A missing/ambiguous value produces a clarification question; a missing subject is not replaced with generated content. Explicit subject/status values and an email-only final `Follow-up detail:` correction are preserved. The local selectors are used only for the configured local demo CRM, not arbitrary external CRM URLs. Creation pauses for approval before submission; approval binds all submitted parameters.

The Groq gateway now sends the actual Pydantic JSON Schema with structured requests. A schema-validation retry includes field paths and validation messages, counts against the existing budget, and retains token usage from invalid responses. It does not silently coerce unknown intents, invent selectors or turn malformed form steps into executable actions. The schema is part of the cache key. The provider/model remain Groq `openai/gpt-oss-20b`.

Regression coverage, including the full reported dictation, approval and local browser submission: `tests/test_planner_voice_enquiry.py`. No live enquiry is created by applying these code changes; integration tests use an isolated database and reset the local demo fixture.

## Voice instruction cleanup preview

Dictation now follows: microphone speech recognition -> finalized transcript -> Groq text cleanup -> editable user review -> explicit task submission -> the existing approval/execution flow. The original dictation remains available in the preview. Nothing is executed by the cleanup request itself.

After stopping the microphone, choose **Use cleaned text**, edit the draft if needed, then press Send. **Keep original** preserves the dictated wording. If information is missing, the preview asks a clarification question and offers **Use draft and add details**; edit the draft or dictate the missing information before sending. Recognition errors, unfinished speech and cleanup failures preserve the available text. Cancelled/obsolete responses cannot overwrite a newer draft.

`POST /api/v1/instructions/clean` requires the normal API authentication and accepts `{"transcript":"...","language":"en-IN"}`. It returns `cleaned_instruction`, `needs_clarification`, `clarification_question`, and `missing_fields`. Input is limited to 6000 characters; cleaned instructions are limited to the existing 2000-character task limit. It reuses the central Groq gateway, schema validation, user-isolated cache, bounded budgets/retries and LLM usage logs under `instruction_cleanup`. Rejected address/URL changes are removed from cache so retry can obtain a corrected preview. No new migration, provider, model or speech service is required.

Cleanup uses the configured `GROQ_API_KEY` and `openai/gpt-oss-20b`. A new cleanup normally uses one LLM call; subsequent task planning can use another if deterministic routing does not cover the instruction. This is a dedicated text-cleanup call, not an audio transcription model or an improvement to the browser's speech recognizer. Excel processing, reporting, scheduling, notifications and delivery services remain deterministic. Original browser-action approvals still apply after the cleaned instruction is submitted.

Automated checks: `tests/test_instruction_cleanup.py` mocks all Groq responses; `frontend/tests/voice-input.test.mjs` mocks microphone events; `tests/test_voice_cleanup_frontend.py` tests the built UI in Chromium with mocked speech and HTTP APIs, including review-before-submit and stale-response cancellation. Build with `npm.cmd run build` in `frontend` before running the UI integration test. No real microphone recording or live Groq call was used to validate this change.

## New conversation

The **New conversation** button in the Ask Z-Operator header opens a fresh chat view. It resets the draft, task/clarification context, selected workflow, attachment, execution details and voice cleanup preview. Microphone listeners are disposed and late responses from the previous view cannot restore old content. Existing tasks continue on the backend and remain in task history. The new view does not automatically reopen the latest historical task. Frontend build and the browser interaction regression (including late cleanup responses after reset) passed.

## Natural enquiry phrasing and email formatting

The local CRM planner now recognizes customer phrasing such as `create a customer inquiry for Dinesh` and subject phrasing such as `the query is about extraction not working` or `regarding extraction not working`. Explicit formatting whitespace around `@` is removed deterministically, so `dinesh @gmail.com` and `dinesh @ gmail.com` retain the explicitly supplied address `dinesh@gmail.com`.

The same narrow normalization is applied to cleanup input/output and its email-preservation check. The cleanup prompt requests explicit customer/email/subject phrasing to keep the review text compatible with the known CRM form, while the parser also accepts natural phrasing directly. A missing username, missing `@`, ambiguous address or absent subject is still a clarification case. The default CRM status remains Pending and appears in the submission approval parameters. Existing paused clarification plans are not changed retroactively; start a new conversation or submit a new task to reparse an instruction with the updated code.

Regression coverage includes the complete Dinesh screenshot text, common equivalent wording, cleanup-to-planner compatibility, missing-email behavior and browser execution that pauses for approval before creating the enquiry in the isolated demo fixture.


## Current review behavior: voice only

Editable extraction review applies only to microphone input. Voice cleanup and editable fields appear as a separate response in the conversation canvas, outside the message input box. Typed/pasted queries are sent directly using the existing task behavior; the typed-query automatic review gate and manual Review details button have been removed. Task clarification and external-action approval policies still apply to all input. See FIELD_REVIEW.md for the current flow.
