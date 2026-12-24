# Automated verification - Phase 3

Final full-suite result: **111 passed in 83.26 seconds**, with **0 failures and 0 skipped tests**.

Command (from `E:\Z-Operator`):

```powershell
.\.venv\Scripts\python.exe -m pytest -q --basetemp=.pytest_fields_release -p pytest_asyncio.plugin -p anyio.pytest_plugin -p no:cacheprovider --tb=short --junitxml=.pytest_fields_results.xml -o faulthandler_timeout=90
```

Machine-readable result: [.pytest_fields_results.xml](.pytest_fields_results.xml).

The suite includes all original Phase 1 and Phase 2 tests, the existing Phase 3 tests, a real local-browser acceptance test and the additional productivity safety/runtime tests. Verification used Python 3.14.6 on Windows. The dependency environment was installed in the workspace's `.venv` from `requirements.txt`. Live Groq, SMTP and WhatsApp production services were not contacted: Groq uses queued fake clients; SMTP is replaced in transport tests; official WhatsApp uses HTTPX MockTransport. Browser integration tests use headless Chromium against the local demo CRM.

## Acceptance evidence

[test_phase3_real_acceptance.py](tests/test_phase3_real_acceptance.py) executes all three scenarios with actual browser automation:

- Retrieves all seven pending enquiries, verifies an eight-row Excel worksheet (header plus seven records), enforces approval and records mock email acceptance with no delivered timestamp.
- Uploads an actual Excel workbook, validates saved workflow parameters, approves the exact batch, submits two CRM forms, verifies success, downloads the results report and checks a repeated execute creates no duplicate CRM records.
- Creates a persistent schedule referencing a saved paginated extraction workflow, invokes the dispatcher for two intended occurrences, establishes a real watcher baseline, changes the demo CRM and verifies a persisted website-change notification and completed run history.

The acceptance test asserts **zero calls** on the mocked Groq client and **zero persisted LLM usage calls**.

## Additional coverage

[test_phase3_safety_runtime.py](tests/test_phase3_safety_runtime.py) verifies malicious/invalid archives and CSVs, header and mapping collisions, worksheet selection, type validation, negative numbers, unique artifact paths, formula injection in headers/data, report formatting and numeric summaries, scope changes, workflow version changes, batch pause/resume/cancel, timeout and stale checkpoint recovery, durable cross-batch deduplication, attachment and recipient changes, SMTP partial acceptance and bounded rejection retries, no resend after uncertain outcomes, official WhatsApp template/media requests, concurrent delivery claims, scheduler overlap/persistence/misfires/DST/month ends, recurring scope expiry and renewal, uncertain-job pausing, threshold crossings, atomic notification cooldowns, lifecycle/budget alerts, optional email approval and user isolation.

The migration test reconstructs the previous v4 shape and runs two upgrade workers concurrently: one applies v5, the other observes it already applied; existing schemas are upgraded idempotently.

Unconfirmed tasks are tested against both generic execution and checkpoint resume routes to verify those APIs cannot bypass productivity recovery or invoke the LLM. A mocked successful browser click without a verification condition is tested as **unconfirmed**, not completed.

Live SMTP delivery, Meta account capabilities and recipient-delivery webhooks remain unverified/unavailable as described in [PHASE3.md](PHASE3.md).


## Spoken CRM planner regression

The final 87-test run includes `tests/test_planner_voice_enquiry.py`. The reported Arun Kumar instruction, including repeated follow-up details and the corrected email address, is tested with actual local browser form entry, an explicit approval pause, approval/resume and verified CRM values. This path makes zero Groq calls. Tests also verify missing/ambiguous value clarification, external CRM isolation, invalid executable step rejection, schema transmission, repair feedback and token accounting on a mocked invalid Groq response followed by a corrected response. Existing resource preview APIs remain compatible.


## Voice cleanup preview verification

Voice-preview baseline: **95 passed in 36.85 seconds**, including built-frontend Chromium interaction coverage; **0 failures, 0 skipped tests**. Frontend production build (`npm.cmd run build`) passed, with the existing bundle-size advisory. `npm.cmd run test:voice` passed **8** mocked recognition-event regressions. No external Groq service or microphone was used.

Cleanup tests verify authentication, bounded input, the locked Groq model, user-isolated caching, required-detail questions, no task/browser activity during cleanup, rejection/retry of invented destinations, and provider-failure handling. The built-UI test verifies automatic cleanup after finalized dictation, review before Send, acceptance of the cleaned instruction, preservation of original dictation, and cancellation of a delayed result without overwriting a manually edited draft.


## Natural CRM instruction regression

Latest full suite: **101 passed in 43.84 seconds**, 0 failures and 0 skipped tests. Includes the complete Dinesh screenshot instruction, natural customer/subject wording, whitespace-only email normalization, cleanup-to-planner compatibility, and a real local Chromium test that pauses before submission, then creates the correct record only after approval with zero LLM calls. Genuine missing email details still require clarification.


## Structured field review verification

Latest full suite: **111 passed in 83.26 seconds**, zero failures/skips. Frontend production build passed. The final suite was run with `PYTEST_DISABLE_PLUGIN_AUTOLOAD=1`, `LANGSMITH_TRACING=false`, `LANGCHAIN_TRACING_V2=false`, and the pytest-asyncio/AnyIO plugins explicitly enabled, after the local runner stalled during earlier verification attempts. These environment overrides applied only to the test process.

New tests verify extracted/defaulted fields; strict reviewed-field validation; exact use of edited values without sentence reparsing; external destination isolation; real browser form entry that pauses for approval; and both typed/voice frontend review with deliberately swapped email/subject values. The browser tests correct those values, confirm, reopen the form, and verify the final typed payload. No record is created by preview or confirmation alone. See [FIELD_REVIEW.md](FIELD_REVIEW.md) for usage and API behavior.
