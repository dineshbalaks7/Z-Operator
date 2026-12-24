<div align="center">

# Z-Operator

### Agentic AI for Intelligent Business Automation

**Ask. Automate. Extract. Report. Repeat.**

Transform natural-language business requests into intelligent, executable, secure and reusable workflows.

![Python](https://img.shields.io/badge/Python-3776AB?style=for-the-badge&logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=for-the-badge&logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-20232A?style=for-the-badge&logo=react&logoColor=61DAFB)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?style=for-the-badge&logo=typescript&logoColor=white)
![LangGraph](https://img.shields.io/badge/LangGraph-1C3C3C?style=for-the-badge)
![Playwright](https://img.shields.io/badge/Playwright-2EAD33?style=for-the-badge&logo=playwright&logoColor=white)
![Groq](https://img.shields.io/badge/Groq-F55036?style=for-the-badge)
![SQLite](https://img.shields.io/badge/SQLite-003B57?style=for-the-badge&logo=sqlite&logoColor=white)
![Telegram](https://img.shields.io/badge/Telegram-26A5E4?style=for-the-badge&logo=telegram&logoColor=white)

[Overview](#overview) · [Features](#key-features) · [Architecture](#system-architecture) · [Installation](#getting-started) · [API](#api-reference)

</div>

---

## Overview

**Z-Operator** is an agentic AI-powered business productivity platform that automates repetitive browser-based operations using natural-language instructions.

Instead of manually navigating applications, filtering records, filling forms and preparing spreadsheets, users can instruct Z-Operator to perform these operations through an intelligent conversational interface.

> Open our CRM, retrieve all pending enquiries and generate an Excel report.

Z-Operator understands the request, plans the required actions, operates the browser, extracts information, verifies results and generates structured reports.

The platform combines **LLM-assisted reasoning with deterministic automation**, reducing unnecessary AI calls while maintaining human control over sensitive operations.

---

## Key Features

| Feature | Description |
|---|---|
| 💬 Z-Ask | Intelligent conversational workspace with multi-turn context |
| 🌐 Browser Automation | Automated navigation, clicking, filtering and form filling |
| 🧠 Agentic AI | Multi-step planning and execution using LangGraph |
| 🎙️ Voice Commands | Speech-to-text integration using Sarvam AI |
| 📊 Data Extraction | Structured extraction with pagination and duplicate detection |
| 📁 Excel Reports | Download business data as formatted Excel workbooks |
| 🔄 Saved Workflows | Save and replay business operations without repeated LLM calls |
| ⏰ Scheduler | Schedule recurring business workflows |
| 📥 Bulk Operator | Execute supported operations using Excel and CSV inputs |
| 🛡️ Human Approval | Review and approve sensitive actions before execution |
| 📧 Email Delivery | Deliver reports using SMTP or Resend |
| 📱 WhatsApp Delivery | Report delivery through configured WhatsApp adapters |
| 🤖 Telegram Bot | Interactive CRM access and instant Excel exports |
| 👥 Team Contacts | Manage business contacts and communication permissions |
| 👁️ Website Monitoring | Monitor configured data and notify users of changes |
| 📋 Task History | Review execution details, results and evidence |
| ⚡ Token Optimization | Deterministic routing, caching and controlled LLM budgets |

---

## System Architecture

```mermaid
flowchart TD
    U["Business User"] --> UI["Z-Operator Web Workspace"]
    U --> TG["Telegram Bot"]

    UI --> API["FastAPI Backend"]
    TG --> API

    API --> INTENT["Intent Engine"]
    INTENT --> DECISION{"Known Operation?"}

    DECISION -->|Yes| RULES["Deterministic Planner"]
    DECISION -->|No| LLM["Groq LLM + Cache"]

    RULES --> LG["LangGraph Orchestrator"]
    LLM --> LG

    LG --> RISK{"Approval Required?"}
    RISK -->|Yes| APPROVAL["Human Approval"]
    RISK -->|No| PW["Playwright Browser Engine"]
    APPROVAL -->|Approved| PW
    APPROVAL -->|Rejected| STOP["Stop Execution"]

    PW --> ZCRM["Z-CRM / Authorized Web Applications"]
    ZCRM --> VER["Result Verification"]
    VER --> EXT["Data Extraction & Evidence"]

    EXT --> XLSX["Excel Reports"]
    EXT --> DB["SQLite Storage"]

    XLSX --> EMAIL["Email Delivery"]
    XLSX --> WHATSAPP["WhatsApp Delivery"]
    XLSX --> TELEGRAM["Telegram Delivery"]

    API --> STT["Sarvam AI Speech-to-Text"]
    API --> SCHED["Workflow Scheduler"]
    SCHED --> LG
```

---

## How Z-Operator Works

```mermaid
sequenceDiagram
    actor User
    participant UI as Z-Ask
    participant AI as Intent Engine
    participant LG as LangGraph
    participant Browser as Playwright
    participant CRM as Z-CRM

    User->>UI: Retrieve all pending enquiries
    UI->>AI: Submit instruction
    AI->>LG: Generate executable plan
    LG->>Browser: Open CRM and apply filters
    Browser->>CRM: Retrieve business records
    CRM-->>Browser: Filtered records
    Browser-->>LG: Extracted data
    LG->>LG: Verify and generate Excel
    LG-->>UI: Results and execution evidence
    UI-->>User: View and download report
```

---

## Z-Ask — Intelligent Business Workspace

Z-Ask provides a conversational interface for performing business operations without requiring technical knowledge.

### Example Commands

```text
Retrieve all pending enquiries from our CRM.

Show the top 10 highest-value opportunities.

Extract all leads created today.

Generate an Excel report of high-priority enquiries.

Show customers contacted within the last seven days.

Schedule the pending enquiries report every Monday.

Retrieve all customers and display their details.
```

### Workspace Capabilities

- Persistent multi-turn conversations
- Live execution timeline
- Structured data previews
- Downloadable Excel reports
- Saved workflow selection
- Context-aware follow-up requests
- Date filtering and record ranking

---

## Z-CRM — Business Integration

Z-CRM is a standalone, full-stack customer relationship management application developed to demonstrate Z-Operator's automation capabilities in a realistic business environment.

### CRM Modules

- Dashboard
- Enquiry management
- Lead management
- Customer management
- Follow-up management
- Opportunity management
- Quotation management
- User and role management
- Secure API key management

### Demo Dataset

| Module | Records |
|---|---:|
| Enquiries | 150 |
| Leads | 100 |
| Customers | 101 |
| Follow-ups | 50 |

Z-CRM operates independently and does not contain any LLM or AI orchestration logic.

---

## Agentic AI Execution Engine

Z-Operator uses LangGraph to coordinate the complete execution lifecycle.

```mermaid
flowchart LR
    A[Understand] --> B[Check Cache]
    B --> C[Plan]
    C --> D[Observe]
    D --> E[Execute]
    E --> F[Verify]
    F --> G{Successful?}
    G -->|Yes| H[Complete]
    G -->|Recoverable| I[Recover]
    I --> D
    G -->|Failed| J[Finalize]
```

### Execution Capabilities

- Multi-step task planning
- Persistent execution checkpoints
- Browser DOM and ARIA understanding
- Dynamic element resolution
- Error recovery and bounded retries
- Infinite-loop detection
- Task cancellation and timeouts
- Human approval interruptions
- Result verification and evidence collection

---

## Token Optimization

Z-Operator is designed to avoid unnecessary LLM token consumption.

### Hybrid Intelligence

| Operation | LLM Requirement |
|---|---|
| Unfamiliar natural-language instructions | As required |
| Known deterministic commands | Zero LLM calls |
| Saved workflow replay | Zero LLM calls |
| Scheduled workflows | Zero LLM calls |
| Excel report generation | Zero LLM calls |
| Record ranking and filtering | Zero LLM calls |
| Cached CRM retrieval | Zero LLM calls |
| Executive email drafting | Optional |

### Optimization Strategies

- Deterministic-first routing when enabled
- Centralized LLM gateway
- Prompt and response caching
- Compact DOM representation
- Stable prompt context and prefix caching
- Reusable workflow definitions
- Controlled concurrency
- Per-task token and request budgets
- Restricted retry limits
- Deterministic post-processing
- Alternative routing for unnecessary clarification requests

### LLM Configuration

```env
MAX_LLM_CALLS_PER_TASK=10
MAX_TOTAL_TOKENS_PER_TASK=12000
MAX_CONCURRENT_LLM_REQUESTS=1
MAX_LLM_RETRIES=2
```

**LLM Provider:** Groq  
**Model:** `openai/gpt-oss-20b`

The architectural objective is to use AI only when interpretation or reasoning is necessary, rather than for every automation step.

---

## Telegram Integration

Access business information directly through an interactive Telegram bot.

- View CRM dashboard information
- Retrieve enquiries, leads and customers
- Apply interactive filters
- Access cached business records
- Download Excel reports instantly
- Manage authorized users through Team Contacts

CRM records are periodically refreshed in memory to support responsive interactions without repeated LLM calls.

---

## Security & Human-in-the-Loop

Z-Operator incorporates deterministic security controls to maintain user oversight.

- API key and Bearer authentication
- User-isolated sessions, tasks and caches
- SHA-256 action-bound approvals
- Automatic approval invalidation when parameters change
- URL allowlisting
- Redirect and new-tab validation
- Sensitive-data redaction
- Prompt-injection mitigation
- CAPTCHA and MFA safety interruptions
- Explicit approval for configured sensitive actions
- Execution and approval audit history

The system is designed to assist users rather than bypass application security controls.

---

## Technology Stack

| Layer | Technologies |
|---|---|
| Frontend | React, TypeScript, Vite, Tailwind CSS |
| Backend | Python, FastAPI |
| AI Orchestration | LangGraph |
| LLM | Groq — openai/gpt-oss-20b |
| Browser Automation | Playwright, Chromium |
| Database | SQLite, SQLAlchemy |
| Voice Intelligence | Sarvam AI |
| Report Generation | OpenPyXL |
| Communication | Telegram Bot API, SMTP, Resend, WhatsApp adapters |
| Authentication | API Keys, Bearer Authentication, JWT and RBAC in Z-CRM |
| Testing | Pytest |
| Deployment | Docker, Render, Vercel configuration |

---

## Project Structure

```text
Z-Operator/
│
├── app/
│   ├── api/              # REST API endpoints
│   ├── browser/          # Playwright browser engine
│   ├── core/             # Configuration and application foundation
│   ├── db/               # Database and migrations
│   ├── dom/              # DOM intelligence
│   ├── executor/         # LangGraph execution engine
│   ├── extraction/       # Data extraction and report generation
│   ├── llm/              # Centralized LLM gateway
│   ├── planner/          # Intent understanding and planning
│   ├── productivity/     # Business productivity integrations
│   ├── security/         # Risk classification and approvals
│   ├── demo_crm/         # Local CRM test fixture
│   └── main.py
│
├── frontend/             # React application
├── data/                 # Application storage
├── tests/                # Automated test suite
├── Dockerfile
├── render.yaml
├── requirements.txt
├── .env.example
└── README.md
```

---

## Getting Started

### Prerequisites

- Python
- Node.js and npm
- Groq API access
- Playwright Chromium

### 1. Clone the Repository

```bash
git clone https://github.com/dineshbalaks7/Z-Operator.git
cd Z-Operator
```

### 2. Configure the Backend

```powershell
python -m venv .venv

.venv\Scripts\Activate.ps1

pip install -r requirements.txt

python -m playwright install chromium

Copy-Item .env.example .env
```

Configure the required environment variables in `.env` using `.env.example` as the reference.

Never commit API keys, passwords or sensitive configuration.

### 3. Start the Backend

```powershell
uvicorn app.main:app --host 127.0.0.1 --port 8000 --reload --reload-dir app --timeout-graceful-shutdown 5 --loop app.core.event_loop:browser_event_loop
```

### 4. Start the Frontend

Open a separate terminal.

```bash
cd frontend
npm install
npm run dev
```

### Application URLs

| Service | URL |
|---|---|
| Z-Operator Frontend | http://localhost:5173 |
| Backend API | http://localhost:8000 |
| Swagger Documentation | http://localhost:8000/docs |
| Health Check | http://localhost:8000/health |
| Local Demo CRM Fixture | http://localhost:8000/demo-crm/enquiries |

---

## API Reference

| Method | Endpoint | Description |
|---|---|---|
| GET | `/health` | Application health |
| POST | `/api/v1/sessions` | Create browser session |
| GET | `/api/v1/sessions` | List browser sessions |
| POST | `/api/v1/tasks` | Create automation task |
| GET | `/api/v1/tasks` | Retrieve task history |
| GET | `/api/v1/tasks/{task_id}` | Retrieve task details |
| POST | `/api/v1/tasks/{task_id}/execute` | Execute task |
| POST | `/api/v1/tasks/{task_id}/cancel` | Cancel task |
| GET | `/api/v1/tasks/{task_id}/events` | Stream execution progress |
| GET | `/api/v1/tasks/{task_id}/review` | Retrieve execution evidence |
| GET | `/api/v1/approvals` | List pending approvals |
| POST | `/api/v1/approvals/{approval_id}/approve` | Approve action |
| POST | `/api/v1/approvals/{approval_id}/reject` | Reject action |
| GET | `/api/v1/results/{task_id}/excel` | Download Excel report |
| GET | `/api/v1/usage/llm` | Retrieve LLM usage statistics |

Explore the complete API documentation through Swagger UI.

---

## Testing & Verification

Run the automated backend tests:

```bash
python -m pytest -v
```

Build and validate the frontend:

```bash
cd frontend
npm run build
```

### Reported Verification Results

| Verification | Status |
|---|---|
| Z-Operator frontend build | ✅ Passed |
| Backend Python syntax validation | ✅ Passed |
| Saved workflow schema validation | ✅ 6/6 passed |
| Telegram delivery and polling | ✅ HTTP 200 |
| Z-CRM API tests | ✅ 8 passed, 0 failed |
| Z-CRM frontend build | ✅ Passed |
| Historical Phase 1 test baseline | ✅ 19 passed |

Automated backend tests mock Groq LLM requests to avoid unnecessary token consumption.

The historical Phase 1 browser acceptance test extracted all seven pending enquiries from the local demo fixture, generated a verified Excel workbook and completed with zero LLM calls.

Detailed historical test information is available in [TEST_RESULTS.md](TEST_RESULTS.md).

---

## Deployment

Z-Operator includes deployment configuration for containerized browser automation.

- Docker-based backend with Chromium
- Render service blueprint
- Frontend production build
- SPA routing support
- Configurable backend URL
- Health check endpoint
- Environment-based configuration

Deployment configuration is included. Public hosting availability depends on the configured infrastructure and external service credentials.

---

## Known Limitations

- Unfamiliar browser workflows may require LLM-assisted planning.
- CAPTCHA and MFA require human intervention.
- Multi-worker event streaming requires additional shared infrastructure.
- External integrations require valid service credentials.
- Production deployment requires persistent storage, security validation and infrastructure testing.

---

## Future Enhancements

- Distributed execution workers
- Multi-tenant enterprise workspaces
- Advanced workflow self-healing
- Expanded ERP and CRM integrations
- Centralized observability
- Enterprise SSO
- Advanced workflow analytics

---

## Author

**Dinesh Bala KS**

Software Engineer | Full Stack Developer | Agentic AI Enthusiast

[![GitHub](https://img.shields.io/badge/GitHub-Dinesh_Bala_KS-181717?style=for-the-badge&logo=github)](https://github.com/dineshbalaks7)

---

<div align="center">

### Z-Operator

**Less manual work. Fewer unnecessary tokens. Smarter business operations.**

Built with Python, React and Agentic AI.

⭐ Star the repository if you find this project useful.

</div>
