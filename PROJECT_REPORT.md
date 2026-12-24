# Z-Operator & Z-CRM — Complete Project Report

## 1. Executive Summary

This project delivers two decoupled, production-ready applications working together:

1. **Z-Operator** (`E:\Z-Operator`) — An autonomous, human-approved browser automation and business-productivity platform powered by **FastAPI**, **LangGraph**, **Playwright**, and **Groq (`openai/gpt-oss-20b`)**, with a **React + TypeScript + Vite + Tailwind** frontend.
2. **Z-CRM — Meridian Cloud Systems** (`E:\Z-CRM`) — A standalone full-stack CRM (**FastAPI + SQLAlchemy 2 + React + TypeScript + Tailwind v4**) containing zero AI/LLM code, authenticated via JWT/RBAC and `zcrm_*` API keys.

---

## 2. System Architecture

```mermaid
flowchart LR
    User["User (Web UI / Voice / Telegram)"] --> FE["Z-Operator Frontend (:5173)"]
    User --> TG["Telegram Bot (Long-Polling)"]
    FE --> BE["Z-Operator Backend (:8000)"]
    TG --> BE
    BE --> LLM["Groq LLM (openai/gpt-oss-20b) + Cache"]
    BE --> Voice["Sarvam AI STT (saarika:v2.5)"]
    BE --> PW["Playwright Chromium Executor"]
    BE --> Mail["SMTP / Resend Email Delivery"]
    BE --> DB1[("z_operator.db (SQLite)")]
    PW --> CRM_FE["Z-CRM Frontend (:5174)"]
    TG --> CRM_BE["Z-CRM Backend (:8001)"]
    CRM_FE --> CRM_BE
    CRM_BE --> DB2[("z_crm.db (SQLite)")]
```

---

## 3. Z-Operator (`E:\Z-Operator`)

### Core Capabilities
- **Z-Ask Conversational Workspace** ([AskWorkspace.tsx](file:///E:/Z-Operator/frontend/src/pages/AskWorkspace.tsx))
  - Persistent multi-turn conversations with live vertical step timeline and collapsible **Extracted Records** table.
  - Built-in **Download Excel** button beside **Open Reports** for one-click `.xlsx` export.
  - Dedicated **Workflow** selector with a **Manage All Workflows** shortcut.
  - Instant zero-LLM follow-up ranking (`top N`, `highest N`, `lowest N`, `bottom N`, `first N`) on extracted tables.
  - Backend date filtering ([graph.py](file:///E:/Z-Operator/app/executor/graph.py#L685-L735)) for `daily`, `today`, `yesterday`, `last 7 days`, and `this week` applied before saving `ExtractionResultRecord` and generating Excel/email/Telegram attachments.
- **Planner, Browser Engine & Caching**
  - `USE_LLM_FOR_CHAT=true` lets Groq handle natural chat intent & multi-turn context while keeping saved Workflows, Scheduler, Bulk Operator, Reports, and Watchers **0-LLM deterministic**.
  - Static Z-CRM sitemap, filter selectors, and creation form selectors in [engine.py](file:///E:/Z-Operator/app/planner/engine.py#L104-L132) keep Groq's KV/prefix cache warm and prevent clarification loops.
  - Anti-loop fallback to deterministic routing if the LLM unnecessarily returns `clarification_needed`.
  - Playwright executor ([actions.py](file:///E:/Z-Operator/app/browser/actions.py)) supports custom accessible `<Select>` dropdowns (`aria-expanded` + `role="option"`), SPA pagination deduplication, and auto-authentication on local Z-CRM.
- **Saved Workflows & Scheduler**
  - Pre-loaded with **6 Z-CRM workflows** in `data/z_operator.db` (`View New Leads (Copy)`, `Extract Pending Enquiries`, `Extract High Priority Enquiries`, `Extract Contacted Leads`, `Extract All Leads (Watcher Ready)`, `Extract All Customers (Watcher Ready)`).
  - Read-only filter clicks skip approval pauses during scheduled replay so scheduled workflows complete hands-free.
  - Auto-detects browser timezone in Scheduler and supports automated email/WhatsApp report delivery to Team Contacts.
- **Approval Inbox & Delivery**
  - Hash-bound action approvals (`Approve & Resume` / `Reject`) and external delivery approvals (`Approve & Send` / `Reject`) in [ApprovalInboxPage.tsx](file:///E:/Z-Operator/frontend/src/pages/ApprovalInboxPage.tsx) and [productivity.py](file:///E:/Z-Operator/app/api/productivity.py#L426-L522).
  - LLM-drafted executive email subjects and bodies (`POST /api/v1/deliveries/draft-copy`) with deterministic fallback.
  - Live **SMTP (Gmail)** and **Resend** delivery support.
- **Two-Way Telegram Bot & Pre-Loaded CRM Cache**
  - Background long-polling listener ([telegram_bot.py](file:///E:/Z-Operator/app/productivity/telegram_bot.py)) + API ([telegram.py](file:///E:/Z-Operator/app/api/telegram.py)).
  - Pre-loads Z-CRM Dashboard, Enquiries (`150`), Leads (`100`), Customers (`101`), Follow-ups (`50`), Opportunities, and Quotations into memory (60s refresh) for `<100ms` button responses.
  - Interactive inline cards with filter pills (`Today`, `7 Days`, `New`, `Pending`, `High Priority`, `All`), pinned bottom keyboard, and instant **📥 Excel** (`openpyxl`) `.xlsx` export.
  - Dynamic access control via `TELEGRAM_DEFAULT_CHAT_ID` and **Team Contacts** (`Bot ON` / `Bot OFF`).
- **Team Contacts** ([TeamPage.tsx](file:///E:/Z-Operator/frontend/src/pages/TeamPage.tsx), [team_contacts.py](file:///E:/Z-Operator/app/api/team_contacts.py))
  - Directory for CEO/Founder, Team Lead, Sales Manager, Operations Head with Email, WhatsApp, Telegram Chat ID, and one-click Telegram Bot access toggle.
- **Sarvam AI Voice Input** ([voice.py](file:///E:/Z-Operator/app/api/voice.py), [useVoiceInput.ts](file:///E:/Z-Operator/frontend/src/hooks/useVoiceInput.ts))
  - Server-side proxy to Sarvam STT (`saarika:v2.5`) stripping `;codecs=opus` MIME parameters from Chrome recordings, with automatic browser Web Speech API fallback.
  - Animated ping + 3-bar equalizer while listening, switching to a spinning loader until transcription completes.
- **Bulk Operator**
  - Sample import file generated at [bulk_enquiries_sample.xlsx](file:///E:/Z-Operator/data/bulk_enquiries_sample.xlsx) (`5` enquiry rows).

---

## 4. Z-CRM — Meridian Cloud Systems (`E:\Z-CRM`)

- **Backend (`:8001`):** FastAPI + SQLAlchemy 2 + JWT/RBAC + `zcrm_*` SHA-256 hashed API keys ([admin.py](file:///E:/Z-CRM/backend/app/api/admin.py), [security.py](file:///E:/Z-CRM/backend/app/core/security.py)).
- **Frontend (`:5174`):** React + TypeScript + Vite + Tailwind v4 + Recharts with light-mode default (`@custom-variant dark`), `relative z-20` filter bars, centered API key modal, and **Created** + **Last Contacted** date columns in [LeadsPage.tsx](file:///E:/Z-CRM/frontend/src/pages/LeadsPage.tsx).
- **Seeded Demo Accounts (`@meridiancrm.demo`):**
  - Admin: `admin@meridiancrm.demo` / `Admin@12345`
  - Sales Manager: `manager@meridiancrm.demo` / `Manager@12345`
  - Sales Executive: `exec@meridiancrm.demo` / `Exec@12345`

---

## 5. Databases & Storage

| Component | Database | Location |
| :--- | :--- | :--- |
| Z-Operator | SQLite (`sqlite:///./data/z_operator.db`) | [z_operator.db](file:///E:/Z-Operator/data/z_operator.db) |
| Z-CRM | SQLite (`sqlite:///./data/z_crm.db`) | `E:\Z-CRM\backend\data\z_crm.db` |
| Team Contacts | JSON store | `E:\Z-Operator\data\team_contacts.json` |

---

## 6. Deployment Readiness (Render)

- **Z-Operator**
  - [Dockerfile](file:///E:/Z-Operator/Dockerfile) based on `mcr.microsoft.com/playwright/python:v1.52.0-noble` (Playwright Chromium pre-installed).
  - [render.yaml](file:///E:/Z-Operator/render.yaml) Blueprint defining `z-operator-backend` (Docker web service, `/health` check) and `z-operator-frontend` (Static Site with SPA rewrite `/* -> /index.html`).
  - CORS middleware in [main.py](file:///E:/Z-Operator/app/main.py#L75-L84) and `VITE_API_URL` support in [api.ts](file:///E:/Z-Operator/frontend/src/lib/api.ts#L31-L34).
- **Z-CRM**
  - Render Blueprint at [render.yaml](file:///E:/Z-CRM/render.yaml) and Vercel config at [vercel.json](file:///E:/Z-CRM/frontend/vercel.json).

---

## 7. Verification Summary

| Check | Scope | Result |
| :--- | :--- | :--- |
| Z-Operator Frontend Build | `npm run build` (`tsc -b && vite build`) | Passed (`2706` modules, `0` errors) |
| Z-Operator Python Syntax | `py_compile` on `main.py`, `graph.py`, `engine.py`, `telegram_bot.py`, `team_contacts.py` | Passed |
| Workflow Schema Validation | `WorkflowResponse.model_validate` across all `6` DB workflows | `6/6` Passed |
| Telegram Delivery & Polling | `sendMessage` & `getUpdates` | `200 OK` |
| Z-CRM API & Build | `pytest` (`test_crm_api.py`) & `npm run build` | `8 passed, 0 failed`; build clean |
