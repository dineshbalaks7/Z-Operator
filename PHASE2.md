# Phase 2 — Intelligent Automation Summary

Phase 2 extends Z-Operator at `E:\Z-Operator` with reusable workflows, Teach Mode, Zero-AI replay, 7-layer self-healing, deterministic change previews, historical evidence replay, manual takeover, verified checkpoints, and strengthened security — **preserving 100% of Phase 1 APIs and tests**.

- **Strict constraints honoured:** Backend only, no MCP, Groq only, `openai/gpt-oss-20b` only, no email/WhatsApp/scheduling, all LLM calls mocked in tests.

---

## Database Migration v3 (`phase2_intelligent_automation`)

Added in [migrations.py](file:///E:/Z-Operator/app/db/migrations.py) and [models.py](file:///E:/Z-Operator/app/db/models.py):

| Table | Purpose |
|---|---|
| `workflows` | Reusable workflows, allowed domains, parameter schemas, sanitised actions, preconditions/postconditions, version & execution stats |
| `workflow_versions` | Immutable version history snapshots per workflow |
| `teach_recordings` | Manual recording sessions, raw events, converted actions, redaction counts |
| `workflow_locator_proposals` | Proposed self-healed locator updates (promoted only after verified success) |
| `recovery_attempts` | Audit log of element recovery layers, confidence, outcome, and LLM usage |
| `change_previews` | Deterministic state-change previews bound to `action_hash` + `state_hash` |
| `execution_checkpoints` | Per-step verified checkpoints with `side_effect_status` and `idempotency_key` |
| `evidence_timeline` | Chronological historical replay events with screenshot & verification refs |
| `takeover_sessions` | Manual browser takeover pause/resume audit trail |

Composite indexes added:
- `ix_workflows_user_name (user_id, name)`
- `ix_teach_user_status (user_id, status)`
- `ix_checkpoints_task_step (task_id, step_index)`
- `ix_evidence_task_created (task_id, created_at)`
- `ix_previews_task_status (task_id, status)`

---

## Phase 2 API Endpoints

| Group | Method | Endpoint | Purpose |
|---|---|---|---|
| **Workflows** | `POST` | `/api/v1/workflows` | Create workflow (strips sensitive inputs) |
| | `GET` | `/api/v1/workflows` | List user's workflows |
| | `GET` | `/api/v1/workflows/{id}` | Retrieve workflow |
| | `PUT` | `/api/v1/workflows/{id}` | Edit workflow (bumps version & saves snapshot) |
| | `POST` | `/api/v1/workflows/{id}/duplicate` | Duplicate workflow |
| | `DELETE` | `/api/v1/workflows/{id}` | Delete workflow |
| | `GET` | `/api/v1/workflows/{id}/versions` | Version history |
| | `POST` | `/api/v1/workflows/{id}/validate-params` | Validate & substitute runtime params |
| | `POST` | `/api/v1/workflows/from-task/{task_id}` | Promote **verified** completed task to workflow |
| | `POST` | `/api/v1/workflows/{id}/execute` | Zero-AI replay with optional 7-layer self-healing |
| | `GET` | `/api/v1/workflows/{id}/proposals` | List self-healed locator proposals |
| | `POST` | `/api/v1/workflows/proposals/{proposal_id}/promote` | Promote locator proposal into workflow |
| **Teach Mode** | `POST` | `/api/v1/teach/recordings` | Start recording |
| | `GET` | `/api/v1/teach/recordings` | List recordings |
| | `GET` | `/api/v1/teach/recordings/{id}` | Review recording & converted actions |
| | `POST` | `/api/v1/teach/recordings/{id}/events` | Append recorded event (redacts secrets) |
| | `POST` | `/api/v1/teach/recordings/{id}/pause` | Pause recording |
| | `POST` | `/api/v1/teach/recordings/{id}/resume` | Resume recording |
| | `POST` | `/api/v1/teach/recordings/{id}/stop` | Stop recording & finalise actions |
| | `POST` | `/api/v1/teach/recordings/{id}/save` | Convert & save as parameterised workflow |
| **Change Previews** | `POST` | `/api/v1/previews` | Generate deterministic state-change preview |
| | `GET` | `/api/v1/previews` | List previews |
| | `GET` | `/api/v1/previews/{id}` | Retrieve preview |
| | `POST` | `/api/v1/previews/{id}/validate-state` | Verify state unchanged (auto-invalidates approval if mutated) |
| **Evidence / Takeover / Recovery** | `GET` | `/api/v1/evidence/{task_id}/replay` | Chronological **historical** replay (`re_executed: false`) |
| | `POST` | `/api/v1/tasks/{task_id}/takeover/pause` | Pause automation for manual browser control |
| | `POST` | `/api/v1/tasks/{task_id}/takeover/resume` | Refresh DOM, verify state & resume |
| | `POST` | `/api/v1/tasks/{task_id}/checkpoint/resume` | Safe resume (blocks uncertain side effects) |
| | `GET` | `/api/v1/recovery/stats` | Self-healing layer & proposal stats |
| | `GET` | `/api/v1/recovery/attempts` | Recent recovery attempt records |

---

## LLM Consumption Measurements (Verified by Tests)

| Workflow / Operation | LLM Calls Used | Notes |
|---|---|---|
| Teach Mode recording + conversion | **0** | Pure deterministic deduplication, redaction & parameterisation |
| Zero-AI Replay on Demo CRM (`v1`) | **0** | Exact locator match, verified postconditions |
| Self-Healing Replay on Demo CRM (`?variant=v2`, renamed IDs) | **0** | Recovered via Layer 3 (`accessible_role_name`), proposal auto-promoted after verification |
| Ambiguous element recovery (2 equal `Delete` buttons) | **0** | Refuses to guess; flags manual review |
| Layer 7 LLM-assisted recovery (when all deterministic layers fail) | **1** | Uses `openai/gpt-oss-20b`, `reasoning_effort="low"`, respects task budget |
| Change Preview generation | **0** | Deterministic diff & consequence rules |

---

## Test Results

Ran `python -m pytest -v --basetemp=.pytest_tmp`:
- **`29 passed in 17.44s`** (all 19 Phase 1 tests + 10 Phase 2 tests, including live headless Chromium E2E tests against `/demo-crm/enquiries`, `?variant=v2`, and `/demo-crm/injection-test`).

---

## Known Limitations (Phase 2)

- Arbitrary third-party website state changes cannot always be predicted; previews set `manual_review_required=True` whenever downstream effects are unknown.
- Live Teach Mode event capture injects `TEACH_RECORDER_JS` into Playwright pages; headless environments without interactive user input can drive the recording API directly via `POST /api/v1/teach/recordings/{id}/events`.
- Cross-tab manual takeover relies on the active `BrowserSessionManager` process; restarting the server discards live in-memory browser handles while preserving all SQLite checkpoints.
