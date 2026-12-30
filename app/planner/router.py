"""Deterministic router handling known commands with zero LLM calls."""

from __future__ import annotations

import re

from app.core.config import Settings
from app.schemas.plan import ActionStep, ActionType, IntentUnderstanding, RiskLevel, TaskPlan

_STATUS_WORDS = ("pending", "open", "resolved", "closed", "escalated", "in progress", "all")

_DEMO_CRM_RE = re.compile(r"\b(demo\s+crm|crm)\b", re.IGNORECASE)
_EXTRACT_RE = re.compile(r"\b(retrieve|extract|get|fetch|export|list|collect|pull|display|show|view)\b", re.IGNORECASE)
_ENQUIRY_RE = re.compile(r"\b(enquir(?:y|ies)|inquir(?:y|ies)|tickets?|records?|table|rows?)\b", re.IGNORECASE)
_EXCEL_RE = re.compile(r"\b(excel|xlsx|spreadsheet|report)\b", re.IGNORECASE)
_DELETE_RE = re.compile(r"\b(delete|remove|erase|purge|drop)\b", re.IGNORECASE)
_SEND_RE = re.compile(r"\b(send\s+email|email|notify|message|reply\s+to|broadcast)\b", re.IGNORECASE)
_SUBMIT_RE = re.compile(r"\b(submit|create\s+enquiry|create\s+customer|create\s+record|add\s+customer|add\s+enquiry|new\s+customer|update\s+status|save\s+form)\b", re.IGNORECASE)
_URL_RE = re.compile(r"https?://[^\s,;\"']+", re.IGNORECASE)
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_NAMED_RE = re.compile(r"\bnamed\s+([A-Z][a-z]+(?:\s+[A-Z][a-z]+){0,2})", re.IGNORECASE)


def _extract_status_filter(text: str) -> str | None:
    lowered = text.lower()
    if re.search(r'\bpending\b', lowered):
        return "Pending"
    if re.search(r'\bqualified\b', lowered):
        return "Qualified"
    if re.search(r'\bcontacted\b', lowered):
        return "Contacted"
    if re.search(r'\bconverted\b', lowered):
        return "Converted"
    if re.search(r'\bin\s+progress\b', lowered):
        return "In Progress"
    if re.search(r'\bescalated\b', lowered):
        return "Escalated"
    if re.search(r'\bresolved\b', lowered):
        return "Resolved"
    if re.search(r'\bclosed\b', lowered):
        return "Closed"
    if re.search(r"\b(status\s+(?:is\s+)?open|open\s+(?:enquir|lead|ticket|record|item|follow))", lowered):
        return "Open"
    return None


def _extract_priority_filter(text: str) -> str | None:
    lowered = text.lower()
    if re.search(r"\bhigh[\s-]+priority\b|\bpriority\s+(?:is\s+)?high\b", lowered):
        return "High"
    if re.search(r"\burgent[\s-]+priority\b|\bpriority\s+(?:is\s+)?urgent\b|\burgent\b", lowered):
        return "Urgent"
    if re.search(r"\bmedium[\s-]+priority\b|\bpriority\s+(?:is\s+)?medium\b", lowered):
        return "Medium"
    if re.search(r"\blow[\s-]+priority\b|\bpriority\s+(?:is\s+)?low\b", lowered):
        return "Low"
    return None


def _extract_url(text: str, explicit_url: str | None) -> str | None:
    if explicit_url:
        return explicit_url.strip()
    match = _URL_RE.search(text)
    return match.group(0).rstrip(".)") if match else None


def route_deterministically(
    instruction: str,
    *,
    target_url: str | None,
    settings: Settings,
) -> TaskPlan | None:
    """Attempt to convert a known instruction into a validated TaskPlan with 0 LLM calls."""
    # Only route on the current user turn — never let previous Conversation context poison intent/filters.
    text = instruction.split("\n\nConversation context:", 1)[0].strip()
    if not text:
        return None

    url = _extract_url(text, target_url)
    wants_excel = bool(_EXCEL_RE.search(text))
    from urllib.parse import urlsplit
    from app.core.destinations import CRM_REQUEST, is_demo_url
    is_demo_crm = is_demo_url(url)
    url_netloc = urlsplit(url).netloc.lower() if url else ""
    configured_zcrm_netloc = urlsplit(settings.zcrm_frontend_url or "").netloc.lower()
    is_zcrm = bool(
        url
        and not is_demo_crm
        and (
            "127.0.0.1:5174" in url
            or "localhost:5174" in url
            or (configured_zcrm_netloc and url_netloc == configured_zcrm_netloc)
        )
    )
    status_filter = _extract_status_filter(text)
    priority_filter = _extract_priority_filter(text)
    unassigned_only = bool(re.search(r"\b(unassigned|not\s+assigned)\b", text, re.I))
    city_match = re.search(r'\b(Chennai|Bengaluru|Hyderabad|Mumbai|Pune|Delhi|Ahmedabad|Kochi)\b', text, re.I)
    if not url and CRM_REQUEST.search(text):
        return TaskPlan(intent=IntentUnderstanding(intent='clarification_needed', summary='CRM destination needed', missing_fields=['crm_url'], clarification_question='Which CRM website should I use? Provide its URL or configure a CRM destination for your API key.'), steps=[])

    if is_demo_crm and url and city_match and _EXTRACT_RE.search(text):
        from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode
        parts = urlsplit(url)
        url = urlunsplit(parts._replace(query=urlencode({**dict(parse_qsl(parts.query)), 'city': city_match.group(1).title()})))

    # The local fixture has a known schema; preserve explicit values and corrections.
    from app.planner.demo_enquiry import plan_demo_enquiry
    enquiry_plan = plan_demo_enquiry(text, url=url, settings=settings)
    if enquiry_plan is not None:
        return enquiry_plan

    # A single-status template cannot express unions of statuses.
    requested_statuses = set(re.findall(r'\b(?:pending|qualified|contacted|converted|in\s+progress|escalated|resolved|closed)\b', text, re.I))
    if re.search(r'\b(?:open\s+(?:enquir(?:y|ies)|leads?|tickets?|records?|or|and)|status\s+(?:is\s+)?open)\b', text, re.I):
        requested_statuses.add('open')
    if len({status.lower() for status in requested_statuses}) > 1:
        return None

    from app.planner.outcomes import amount_ranking_request
    ranking_limit = amount_ranking_request(text)
    if ranking_limit and (is_zcrm or is_demo_crm):
        from urllib.parse import urlsplit, urlunsplit
        parts = urlsplit(url)
        path = '/demo-crm/enquiries' if is_demo_crm else '/enquiries'
        enquiries_url = urlunsplit(parts._replace(path=path, query='', fragment=''))
        return TaskPlan(
            intent=IntentUnderstanding(intent='extract_data', target_url=enquiries_url,
                summary=f'Show the top {ranking_limit} enquiries by amount',
                parameters={'sort_by': 'amount', 'limit': ranking_limit}),
            steps=[ActionStep(step_index=0, action_type=ActionType.NAVIGATE, target=enquiries_url),
                   ActionStep(step_index=1, action_type=ActionType.PAGINATE_AND_EXTRACT,
                       target='table[data-testid="enquiries-table"]' if is_zcrm else 'table#enquiries-table',
                       parameters={'deduplicate': True, 'sort_by': 'amount', 'limit': ranking_limit})],
            verification_rules={'require_extraction': True, 'require_ranking': True},
            planner_source='deterministic')

    # If the user asked for any qualifier our deterministic rules don't parse, let Groq LLM plan it
    # instead of silently dropping filters and returning wrong rows.
    if re.search(
        r"\b(assigned\s+to|above|below|greater\s+than|less\s+than|more\s+than|under\s+\$?\d|over\s+\$?\d|between\s+|since\s+|before\s+|after\s+|last\s+\d+|top\s+\d+|except\s+|exclude\s+|excluding\s+|without\s+|sort\s+by|group\s+by|company\s+)\b",
        text,
        re.I,
    ):
        return None

    if is_zcrm and city_match and _EXTRACT_RE.search(text):
        return None  # Z-CRM's known template has no city filter control.

    # These conditions cannot be represented by the known filter templates.
    # Ask the LLM rather than silently losing a date, exclusion or negation.
    if re.search(
        r"\b(today|yesterday|tomorrow|this\s+(?:week|month|year)|last\s+(?:week|month|year)|"
        r"not|except|excluding|without|instead|rather\s+than)\b",
        text, re.I,
    ):
        return None

    # Multi-turn follow-up: user replied with email or company name after ambiguity prompt
    if is_zcrm and "\n\nConversation context:" in instruction:
        conv_ctx = instruction.split("\n\nConversation context:", 1)[1]
        prev_lead = re.search(r"Multiple leads may share the name '([^']+)'", conv_ctx)
        if prev_lead and len(text) <= 80 and not re.search(r"\b(retrieve|show|list|report|follow[\s-]?up|enquir|cancel)\b", text, re.I):
            lead_name = prev_lead.group(1).strip()
            search_val = (_EMAIL_RE.search(text).group(0) if _EMAIL_RE.search(text) else text.strip().rstrip("."))
            base = url.rstrip("/").split("/enquiries")[0].split("/customers")[0].split("/leads")[0].split("/reports")[0].split("/follow-ups")[0]
            leads_url = f"{base}/leads"
            return TaskPlan(
                intent=IntentUnderstanding(
                    intent="submit_action",
                    summary=f"Convert lead '{lead_name}' ({search_val}) to a customer in Z-CRM.",
                    target_url=leads_url,
                    requires_excel=False,
                    missing_fields=[],
                ),
                steps=[
                    ActionStep(
                        step_index=0,
                        action_type=ActionType.NAVIGATE,
                        description=f"Open {leads_url}",
                        target=leads_url,
                        risk_level=RiskLevel.LOW,
                        verification_hint="page_loaded",
                    ),
                    ActionStep(
                        step_index=1,
                        action_type=ActionType.TYPE,
                        description=f"Search leads for '{search_val}'",
                        target="input#leads-search",
                        value=search_val,
                        risk_level=RiskLevel.LOW,
                    ),
                    ActionStep(
                        step_index=2,
                        action_type=ActionType.WAIT,
                        description="Wait for matching lead row",
                        value=450,
                        risk_level=RiskLevel.LOW,
                    ),
                    ActionStep(
                        step_index=3,
                        action_type=ActionType.CLICK,
                        description=f"Convert lead '{lead_name}' ({search_val}) to customer",
                        target=f'button[aria-label="Convert lead {lead_name} to customer"]',
                        risk_level=RiskLevel.HIGH,
                        requires_approval=True,
                        verification_hint="lead_converted",
                    ),
                    ActionStep(
                        step_index=4,
                        action_type=ActionType.SCREENSHOT,
                        description="Capture evidence screenshot after converting lead",
                        target="page",
                        parameters={"label": "convert_lead_evidence"},
                        risk_level=RiskLevel.LOW,
                    ),
                ],
                planner_source="deterministic",
                verification_rules={"lead_name": lead_name, "filter": search_val},
            )

    # Z-CRM deterministic Convert Lead -> Customer route (requires human approval + unique email)
    convert_match = re.search(
        r"\bconvert\s+([A-Za-z][A-Za-z\s.'-]{1,60}?)\s+(?:from\s+(?:the\s+)?leads?\s+)?to\s+(?:a\s+|the\s+)?customer\b",
        text,
        re.I,
    )
    if is_zcrm and convert_match:
        lead_name = convert_match.group(1).strip()
        email_match = _EMAIL_RE.search(text)
        if not email_match:
            return TaskPlan(
                intent=IntentUnderstanding(
                    intent="clarification_needed",
                    summary=f"Need unique email/company to convert lead '{lead_name}' safely.",
                    target_url=f"{url.rstrip('/').split('/enquiries')[0].split('/customers')[0].split('/leads')[0].split('/reports')[0].split('/follow-ups')[0]}/leads",
                    missing_fields=["email_or_company"],
                    clarification_question=(
                        f"Multiple leads may share the name '{lead_name}'. "
                        "Please provide their email address or company name so I convert the exact right lead."
                    ),
                ),
                steps=[],
                planner_source="deterministic",
            )
        search_val = email_match.group(0)
        base = url.rstrip("/").split("/enquiries")[0].split("/customers")[0].split("/leads")[0].split("/reports")[0].split("/follow-ups")[0]
        leads_url = f"{base}/leads"
        return TaskPlan(
            intent=IntentUnderstanding(
                intent="submit_action",
                summary=f"Convert lead '{lead_name}' ({search_val}) to a customer in Z-CRM.",
                target_url=leads_url,
                requires_excel=False,
                missing_fields=[],
            ),
            steps=[
                ActionStep(
                    step_index=0,
                    action_type=ActionType.NAVIGATE,
                    description=f"Open {leads_url}",
                    target=leads_url,
                    risk_level=RiskLevel.LOW,
                    verification_hint="page_loaded",
                ),
                ActionStep(
                    step_index=1,
                    action_type=ActionType.TYPE,
                    description=f"Search for unique lead '{search_val}'",
                    target="input#leads-search",
                    value=search_val,
                    risk_level=RiskLevel.LOW,
                ),
                ActionStep(
                    step_index=2,
                    action_type=ActionType.WAIT,
                    description="Wait for matching lead row",
                    value=450,
                    risk_level=RiskLevel.LOW,
                ),
                ActionStep(
                    step_index=3,
                    action_type=ActionType.CLICK,
                    description=f"Convert lead '{lead_name}' ({search_val}) to customer",
                    target=f'button[aria-label="Convert lead {lead_name} to customer"]',
                    risk_level=RiskLevel.HIGH,
                    requires_approval=True,
                    verification_hint="lead_converted",
                ),
                ActionStep(
                    step_index=4,
                    action_type=ActionType.SCREENSHOT,
                    description="Capture evidence screenshot after converting lead",
                    target="page",
                    parameters={"label": "convert_lead_evidence"},
                    risk_level=RiskLevel.LOW,
                ),
            ],
            planner_source="deterministic",
            verification_rules={"lead_name": lead_name, "email": search_val},
        )

    # Z-CRM deterministic Follow-ups route (0 LLM calls)
    if is_zcrm and re.search(r"\bfollow[\s-]?ups?\b", text, re.I) and not re.search(r"\b(excel|xlsx|csv|report)\b", text, re.I):
        base = url.rstrip("/").split("/enquiries")[0].split("/customers")[0].split("/leads")[0].split("/reports")[0].split("/follow-ups")[0]
        fu_url = f"{base}/follow-ups"
        lowered = text.lower()
        bucket = "overdue" if "overdue" in lowered else ("upcoming" if "upcoming" in lowered else ("completed" if "completed" in lowered else "all"))
        bucket_label = bucket.title()
        steps: list[ActionStep] = [
            ActionStep(
                step_index=0,
                action_type=ActionType.NAVIGATE,
                description=f"Open {fu_url}",
                target=fu_url,
                risk_level=RiskLevel.LOW,
                verification_hint="page_loaded",
            )
        ]
        idx = 1
        if bucket != "all":
            steps.append(
                ActionStep(
                    step_index=idx,
                    action_type=ActionType.SELECT_OPTION,
                    description=f"Filter follow-ups by '{bucket_label}'",
                    target='button[data-testid="followups-bucket"]',
                    value=bucket_label,
                    parameters={"filter_label": "Bucket", "filter_value": bucket_label},
                    risk_level=RiskLevel.LOW,
                    verification_hint=f"filter_applied:{bucket_label}",
                )
            )
            idx += 1
            steps.append(
                ActionStep(
                    step_index=idx,
                    action_type=ActionType.WAIT,
                    description="Wait for follow-ups list to refresh",
                    value=400,
                    risk_level=RiskLevel.LOW,
                )
            )
            idx += 1
        steps.append(
            ActionStep(
                step_index=idx,
                action_type=ActionType.PAGINATE_AND_EXTRACT,
                description=f"Extract {bucket_label.lower()} follow-ups table",
                target="table",
                parameters={"deduplicate": True, "filter_status": bucket_label},
                risk_level=RiskLevel.LOW,
                verification_hint="records_extracted",
            )
        )
        idx += 1
        steps.append(
            ActionStep(
                step_index=idx,
                action_type=ActionType.SCREENSHOT,
                description="Capture evidence screenshot of follow-ups",
                target="page",
                parameters={"label": f"followups_{bucket}"},
                risk_level=RiskLevel.LOW,
            )
        )
        return TaskPlan(
            intent=IntentUnderstanding(
                intent="extract_data",
                summary=f"Show {bucket_label.lower()} follow-ups from Z-CRM.",
                target_url=fu_url,
                requires_excel=False,
                missing_fields=[],
            ),
            steps=steps,
            planner_source="deterministic",
            verification_rules={"bucket": bucket},
        )

    # Z-CRM deterministic Reports route (0 LLM calls, no username/password/date prompts)
    if is_zcrm and wants_excel and re.search(r"\b(monthly\s+sales|sales\s+pipeline|executive\s+performance|lead\s+conversion|customer\s+directory|overdue\s+follow[\s-]?ups?)\b", text, re.I):
        base = url.rstrip("/").split("/enquiries")[0].split("/customers")[0].split("/leads")[0].split("/reports")[0].split("/follow-ups")[0]
        reports_url = f"{base}/reports"
        lowered = text.lower()
        if "monthly sales" in lowered or "sales pipeline" in lowered:
            report_id, report_label = "monthly_sales", "Monthly Sales Pipeline"
        elif "executive" in lowered or "performance" in lowered:
            report_id, report_label = "exec_performance", "Sales Executive Performance"
        elif "lead conversion" in lowered:
            report_id, report_label = "lead_conversion", "Lead Conversion"
        elif "customer" in lowered:
            report_id, report_label = "customers", "Customer Directory"
        elif "overdue" in lowered:
            report_id, report_label = "overdue_follow_ups", "Overdue Follow-ups"
        else:
            report_id, report_label = "pending_enquiries", "Pending Enquiries"
        return TaskPlan(
            intent=IntentUnderstanding(
                intent="extract_data",
                summary=f"Open Z-CRM Reports and download {report_label} Excel report",
                target_url=reports_url,
                requires_excel=True,
                missing_fields=[],
            ),
            steps=[
                ActionStep(
                    step_index=0,
                    action_type=ActionType.NAVIGATE,
                    description=f"Open {reports_url}",
                    target=reports_url,
                    risk_level=RiskLevel.LOW,
                    verification_hint="page_loaded",
                ),
                ActionStep(
                    step_index=1,
                    action_type=ActionType.CLICK,
                    description=f"Download {report_label} Excel report",
                    target=f'button[data-testid="report-{report_id}-xlsx"]',
                    risk_level=RiskLevel.LOW,
                    verification_hint="report_downloaded",
                ),
                ActionStep(
                    step_index=2,
                    action_type=ActionType.SCREENSHOT,
                    description="Capture evidence screenshot of Reports page",
                    target="page",
                    parameters={"label": f"report_{report_id}"},
                    risk_level=RiskLevel.LOW,
                ),
            ],
            planner_source="deterministic",
            verification_rules={"report_id": report_id},
        )

    # 1. Known safe workflow: open Demo CRM / URL, optionally filter by status, extract paginated table, export Excel.
    if (
        (is_demo_crm or url)
        and (not is_zcrm or bool(_ENQUIRY_RE.search(text)))
        and _EXTRACT_RE.search(text)
        and (_ENQUIRY_RE.search(text) or wants_excel)
        and not _DELETE_RE.search(text)
        and not _SEND_RE.search(text)
        and not _SUBMIT_RE.search(text)
    ):
        nav_url = url
        if is_zcrm and nav_url and nav_url.rstrip("/").endswith(":5174"):
            nav_url = nav_url.rstrip("/") + "/enquiries"
        steps: list[ActionStep] = [
            ActionStep(
                step_index=0,
                action_type=ActionType.NAVIGATE,
                description=f"Open {nav_url}",
                target=nav_url,
                risk_level=RiskLevel.LOW,
                verification_hint="page_loaded",
            )
        ]
        idx = 1
        if is_demo_crm and status_filter and status_filter.lower() != "all":
            steps.append(
                ActionStep(
                    step_index=idx,
                    action_type=ActionType.SELECT_OPTION,
                    description=f"Filter enquiries by status '{status_filter}'",
                    target="select#status-filter",
                    value=status_filter,
                    parameters={"filter_label": "Status", "filter_value": status_filter},
                    risk_level=RiskLevel.LOW,
                    verification_hint=f"filter_applied:{status_filter}",
                )
            )
            idx += 1
            steps.append(
                ActionStep(
                    step_index=idx,
                    action_type=ActionType.CLICK,
                    description="Apply status filter",
                    target="button#apply-filter",
                    risk_level=RiskLevel.LOW,
                    verification_hint="table_visible",
                )
            )
            idx += 1
        elif is_zcrm and (status_filter or priority_filter or unassigned_only):
            if status_filter and status_filter.lower() != "all":
                steps.append(
                    ActionStep(
                        step_index=idx,
                        action_type=ActionType.SELECT_OPTION,
                        description=f"Filter Z-CRM enquiries by status '{status_filter.title()}'",
                        target='button[data-testid="enquiries-filter-status"]',
                        value=status_filter.title(),
                        parameters={"filter_label": "Status", "filter_value": status_filter.title()},
                        risk_level=RiskLevel.LOW,
                        verification_hint=f"filter_applied:{status_filter.title()}",
                    )
                )
                idx += 1
            if priority_filter:
                steps.append(
                    ActionStep(
                        step_index=idx,
                        action_type=ActionType.SELECT_OPTION,
                        description=f"Filter Z-CRM enquiries by priority '{priority_filter}'",
                        target='button[data-testid="enquiries-filter-priority"]',
                        value=priority_filter,
                        parameters={"filter_label": "Priority", "filter_value": priority_filter},
                        risk_level=RiskLevel.LOW,
                        verification_hint=f"filter_applied:{priority_filter}",
                    )
                )
                idx += 1
            if unassigned_only:
                steps.append(
                    ActionStep(
                        step_index=idx,
                        action_type=ActionType.CLICK,
                        description="Filter Z-CRM enquiries to unassigned only",
                        target='input[data-testid="enquiries-filter-unassigned"]',
                        risk_level=RiskLevel.LOW,
                        verification_hint="filter_applied:unassigned",
                    )
                )
                idx += 1
            steps.append(
                ActionStep(
                    step_index=idx,
                    action_type=ActionType.WAIT,
                    description="Wait for filtered enquiries table to refresh",
                    value=450,
                    risk_level=RiskLevel.LOW,
                )
            )
            idx += 1

        steps.append(
            ActionStep(
                step_index=idx,
                action_type=ActionType.PAGINATE_AND_EXTRACT,
                description="Extract all matching table records across pagination",
                target='table[data-testid="enquiries-table"]' if is_zcrm else ("table#enquiries-table" if is_demo_crm else "table"),
                parameters={
                    "deduplicate": True,
                    "expected_count_selector": "#record-count" if is_demo_crm else None,
                    "next_selector": "a#next-page" if is_demo_crm else None,
                    "filter_status": status_filter,
                },
                risk_level=RiskLevel.LOW,
                verification_hint="records_extracted",
            )
        )
        idx += 1
        steps.append(
            ActionStep(
                step_index=idx,
                action_type=ActionType.SCREENSHOT,
                description="Capture evidence screenshot of extracted records",
                target="page",
                parameters={"label": "extraction_evidence"},
                risk_level=RiskLevel.LOW,
            )
        )
        idx += 1

        if wants_excel:
            steps.append(
                ActionStep(
                    step_index=idx,
                    action_type=ActionType.EXPORT_EXCEL,
                    description="Generate downloadable Excel report from extracted records",
                    target="excel",
                    parameters={"status_filter": status_filter},
                    risk_level=RiskLevel.LOW,
                    verification_hint="excel_created",
                )
            )

        return TaskPlan(
            intent=IntentUnderstanding(
                intent="filter_and_extract" if status_filter else "extract_data",
                summary=f"Extract {status_filter or 'all'} enquiries"
                + (" and export Excel report" if wants_excel else ""),
                target_url=url,
                parameters={"status_filter": status_filter, "export_excel": wants_excel},
                confidence=0.96,
            ),
            steps=steps,
            expected_outcome=f"All {status_filter or 'matching'} records extracted"
            + (" and Excel workbook generated." if wants_excel else "."),
            verification_rules={
                "require_extraction": True,
                "require_excel": wants_excel,
                "require_count_verified": is_demo_crm,
                "filter_status": status_filter,
            },
            export_excel=wants_excel,
            planner_source="deterministic",
        )

    # 2. Pure navigation command
    if url and re.fullmatch(r"(?:open|go\s+to|navigate\s+to|visit)\s+\S+(?:\s+and\s+screenshot)?\.?", text, re.IGNORECASE):
        steps = [
            ActionStep(
                step_index=0,
                action_type=ActionType.NAVIGATE,
                description=f"Navigate to {url}",
                target=url,
                risk_level=RiskLevel.LOW,
            )
        ]
        if "screenshot" in text.lower():
            steps.append(
                ActionStep(
                    step_index=1,
                    action_type=ActionType.SCREENSHOT,
                    description="Capture page screenshot",
                    target="page",
                    parameters={"label": "navigation_evidence"},
                    risk_level=RiskLevel.LOW,
                )
            )
        return TaskPlan(
            intent=IntentUnderstanding(
                intent="navigate",
                summary=f"Open {url}",
                target_url=url,
                confidence=0.95,
            ),
            steps=steps,
            expected_outcome=f"Loaded {url}",
            verification_rules={"require_url_contains": url},
            planner_source="deterministic",
        )

    return None
