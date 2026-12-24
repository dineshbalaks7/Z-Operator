# Build once, reuse a workflow

1. In **My Workflows**, select **New Workflow**.
2. Enter a name, the website URL and a task description. Select **Build & Run**.
3. The existing LLM planner receives the current page DOM. This explicit creation flow bypasses deterministic routing and cached plans. Existing limits, destination rules and approval controls still apply.
4. If requested, approve the run in **Approval Inbox**. Return to New Workflow; the current tab remembers the pending task and polls its status.
5. Once the task is completed and verified, inspect the steps and select **Save Workflow**. Failed and unverified tasks cannot be saved.
6. Select **Run** on the saved workflow, review or change its inputs and run again. Replay uses the saved steps with AI repair disabled in these UI paths; broken steps fail instead of silently planning a new workflow.

Verified completed tasks in **Ask Z-Operator** also have a workflow name field and **Save Workflow** button. Saved workflows appear in the workflow picker and support editable inputs there too.

Text inputs, native dropdown selections and form field values become parameters with the original values as defaults. Exact matching verification values are updated with them. Navigation addresses and custom dropdown CSS selectors remain fixed. Sensitive input fields are excluded from parameter defaults and use the existing secret sanitization.

Start the backend and frontend with the existing project commands. A working configured LLM provider is required for Build & Run. Synthetic browser tests cover LLM planning with a mock provider, verified saving, changed input values, and two subsequent real Chromium replays with zero provider calls. Live provider availability and arbitrary third-party websites are not guaranteed by those tests.

## CRM destination selection

The word “CRM” no longer selects the demo CRM. Valid Z-CRM API keys use `ZCRM_FRONTEND_URL` (default `http://localhost:5174`). Configured operator API users have no implicit CRM destination. Set `CRM_TARGETS` in the backend environment to bind authenticated user IDs to their CRM URLs. These user IDs are the left-hand side of entries in `API_KEYS`; do not put raw secret keys in `CRM_TARGETS`.

For an explicitly designated demo account only:

```dotenv
CRM_TARGETS={"demo-user":"http://127.0.0.1:8000/demo-crm/enquiries"}
```

An explicit website URL in the request takes priority. Without a URL or binding, CRM requests ask which website to use. LLM, cached and recovery plans cannot silently substitute `/demo-crm` for a non-demo destination. Restart the backend after changing environment configuration. Existing saved workflows retain their explicitly saved destinations.

## Live progress in Z-Ask

Chat requests and saved workflows in Z-Ask first prepare a pending task, then execute it through a separate authenticated request. The interface subscribes to the existing task event stream while execution continues, showing planning, step progress, verification, approval pauses and completion. Final chat replies are persisted when a task finishes. Stop also covers cancellation during task preparation. This uses the existing executor and SSE infrastructure, without a background job queue.
