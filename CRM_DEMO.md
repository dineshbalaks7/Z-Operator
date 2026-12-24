# Bharat Enterprise Solutions CRM

Start the CRM alone (no login required):

```powershell
.venv\Scripts\python.exe -m uvicorn app.demo_crm.standalone:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/demo-crm. Alternatively start the existing operator backend with `app.main:app` on the same port, then run `npm.cmd run dev` in `frontend` for Z-Operator. Do not run both backends on the same port.

The CRM uses the configured `DATABASE_URL` and a separate `crm_records` table. First use seeds 40 fictional enquiries. Existing operator tables are untouched. Reset only CRM customers and enquiries:

```powershell
.venv\Scripts\python.exe -m app.demo_crm.service --reset
```

Walkthrough:
1. Review Dashboard, Customers and overdue dates in Follow-ups.
2. In Z-Operator type or speak: “Open the CRM and create an enquiry for Dinesh Kumar. His email is dinesh@example.com. The subject is GST invoice export is not working. Set the status to Pending and priority to High.” Retain the existing voice review and approve submission. The saved reference appears in the CRM.
3. Edit that enquiry to add Chennai if needed: the spoken example does not supply a city and the application does not infer one.
4. Ask: “Retrieve all pending enquiries from Chennai and generate an Excel report.” The deterministic planner applies the Chennai and Pending filters. Reports also provides direct CSV and XLSX downloads with matching total counts, independent of pagination.
5. Edit an enquiry, add a follow-up note, and reload to show persistence.

Validation covers required values, email, Indian mobile, PIN, optional GSTIN, enums, follow-up dates and non-negative estimated values. Stable original automation IDs are retained. Enquiry submission tokens prevent duplicate retries; separate intentional submissions get separate references. Dates display in Indian format and timestamps in IST. Export dates remain ISO for spreadsheet interoperability.

Local demo only: no login, outbound messages or external integrations. Customer records and enquiries retain their own contact details; editing a customer does not rewrite past enquiries. Legacy fixture tests elsewhere may still assume the original 12 transient rows or controlled layout variants; those fixtures are not the persistent CRM dataset.

Checks: `python -m pytest tests/test_crm.py tests/test_planner_voice_enquiry.py -q -p no:cacheprovider`. Frontend: `npm.cmd run build` in `frontend`.
