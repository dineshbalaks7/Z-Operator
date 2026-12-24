# Query to editable CRM fields

Voice dictation is reviewed in the chat response area as separate **Name**, **Email**, **Subject** and **Status** fields before opening the CRM.

1. Dictate a query and stop the microphone. The extracted fields appear as a separate response in the conversation, outside the message input box. Typed/pasted queries go directly through the existing task flow and do not invoke cleanup or field review.
2. Check the extracted fields. Correct wrong mappings, fill missing values and choose a status. The original query remains available.
3. Choose **Confirm details**. Confirmation prepares the instruction; it does not create a record.
4. Choose **Send**. The backend fills the form using the reviewed values and pauses for the existing approval before submission.

**Edit details** reopens confirmed values without another LLM call. **New conversation** clears the draft and review. Invalid email addresses, empty required fields and unsupported statuses prevent confirmation. If no status was supplied, Pending is shown with an explicit CRM-default note.

The structured form currently covers a single new enquiry in the configured **Demo CRM**. Other requests retain the existing text preview and workflow behavior. External CRM destinations are never silently redirected to the demo. No new model/provider, migration or dependency is required.

## Backend contract

`POST /api/v1/instructions/clean` still requires normal API authentication and returns its existing text/clarification fields. It now also accepts optional `target_url` and returns:

```json
{
  "cleaned_instruction": "Create a CRM enquiry for Dinesh...",
  "needs_clarification": false,
  "clarification_question": null,
  "missing_fields": [],
  "enquiry_fields": {
    "customer": "Dinesh",
    "email": "dinesh@gmail.com",
    "subject": "Extraction is not working",
    "status": "Pending"
  },
  "defaulted_fields": ["status"]
}
```

Extraction values are unconfirmed drafts and may be null or invalid, so the user can see and correct the mapping. Missing subjects are not generated. Email whitespace around an explicit @ is normalized; new addresses and URLs absent from the source are rejected. Groq remains locked to `openai/gpt-oss-20b` through the existing gateway, budgets, retries and user-isolated cache.

After review, `POST /api/v1/tasks` optionally accepts `enquiry_fields` with required, validated customer/email/subject/status values. Existing clients omitting it retain their existing behavior. The server constructs the deterministic local workflow directly from those values. It does **not** serialize them into a sentence and parse them again. All submitted values are included in the exact action approval; edited fields cannot reuse an approval for different parameters.

The task instruction is a human-readable summary of the confirmed fields. Task planning for this structured path uses zero LLM calls; extraction normally uses one. Confirmation alone does not grant approval to submit the browser form.

## Verification coverage

- `tests/test_instruction_cleanup.py`: extracted/defaulted fields, corrected typed values, validation, destination isolation and no task creation during extraction.
- `tests/test_planner_voice_enquiry.py`: real local browser entry, approval and submission with reviewed values that contain wording unsuitable for regular-expression parsing.
- `tests/test_voice_cleanup_frontend.py`: typed-query bypass and voice entry, deliberately wrong email/subject mappings, inline validation, edit/confirm/reopen, exact structured payloads and no task execution before Send.

Build the frontend before running its browser integration tests. All external LLM responses and frontend HTTP calls are mocked in automated tests. Test evidence is recorded in `TEST_RESULTS.md` after verification.


## Windows browser startup

When using Uvicorn reload on Windows, start with `--loop app.core.event_loop:browser_event_loop` so Playwright can launch its driver subprocess. The default reload loop in the installed Uvicorn uses a selector loop, which raises a blank NotImplementedError for subprocess creation. Browser startup now detects that unsupported configuration and returns an actionable error instead of attempting LLM recovery. A live read-only navigation/screenshot probe against the local CRM completed successfully after switching the launcher; no enquiry was submitted.
