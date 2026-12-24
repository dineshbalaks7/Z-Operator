"""Parse the local demo CRM's known form without guessing user values or DOM selectors."""
from __future__ import annotations
import re
from urllib.parse import urlsplit, urlencode
from app.schemas.plan import ActionStep, ActionType, IntentUnderstanding, RiskLevel, TaskPlan
from app.core.text import normalize_email_spacing

_CREATE = re.compile(r'\b(?:add|create)\s+(?:(?:a|an|the|new)\s+)*(?:customer|name|enquir(?:y|ies)|inquir(?:y|ies)|record)\b', re.I)
_EMAIL = re.compile(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b')
_NAME = re.compile(r'\b(?:named|name(?:\s+is)?)\s+["\']?(.+?)(?=["\']|\s+(?:with|and|email|subject|status)\b|[,;]|$)', re.I)
_SUBJECT = re.compile(r'\bsubject\s*(?:(?:is|like|as|of)\s+|:\s*)?["\']?(.+?)(?=["\']|\s+(?:and\s+)?(?:make|set|change)\s+(?:the\s+)?status|\s+(?:and\s+)?status(?:es)?\b|Follow-up detail:|$)', re.I)
_CUSTOMER_FOR = re.compile(
    r'\b(?:(?:customer\s+)?(?:enquiry|inquiry)|customer|record)\s+for\s+["\']?(.+?)'
    r'(?=["\']|[.;,\n]|\s+(?:with|whose|and|email|subject|status|about|regarding|concerning)\b|$)', re.I)
_TOPIC = re.compile(
    r'\b(?:(?:(?:the\s+)?(?:query|enquiry|inquiry|issue|problem))\s+(?:is\s+)?(?:about|regarding|concerning)|regarding|concerning)'
    r'\s+["\']?(.+?)(?=["\']|[.;\n]|\s+(?:(?:and|with)\s+)?(?:status|email)\b|\s+[A-Za-z0-9._%+-]+@|Follow-up detail:|$)', re.I)


def plan_demo_enquiry(text: str, *, url: str | None, settings) -> TaskPlan | None:
    text = normalize_email_spacing(text)
    if not _CREATE.search(text):
        return None
    base = settings.base_demo_url
    if url:
        try:
            actual, expected = urlsplit(url), urlsplit(base)
            if (actual.scheme != expected.scheme or actual.hostname not in {expected.hostname, 'localhost', '127.0.0.1'}
                    or actual.port != expected.port or not (actual.path == '/demo-crm' or actual.path.startswith('/demo-crm/'))):
                return None
        except ValueError:
            return None
        base = actual._replace(path='/demo-crm', query='', fragment='').geturl()
    else:
        return None

    # Follow-up details can supply or explicitly correct fields; retain the last named value.
    names = list(_NAME.finditer(text))
    subjects = list(_SUBJECT.finditer(text))
    if not names:
        names = list(_CUSTOMER_FOR.finditer(text))
    if not subjects:
        subjects = list(_TOPIC.finditer(text))
    customer = names[-1].group(1).strip() if names else None
    subject = subjects[-1].group(1).strip() if subjects else None
    emails = list(dict.fromkeys(_EMAIL.findall(text)))
    email = emails[0] if len(emails) == 1 else None
    last_detail = re.split(r'Follow-up detail:', text, flags=re.I)[-1].strip()
    if len(emails) > 1 and re.search(r'Follow-up detail:', text, re.I):
        correction = _EMAIL.fullmatch(last_detail.rstrip('.'))
        if correction:
            email = correction.group(0)

    status_phrases = list(re.finditer(r'\bstatus(?:es)?\b([^:]*?)(?=Follow-up detail:|$)', text, re.I))
    status = 'Pending' if not status_phrases else None  # documented default of this form
    if status_phrases:
        last_phrase = status_phrases[-1].group(1)
        statuses = re.findall(r'\b(Pending|Open|Resolved|Closed|Escalated|In Progress)\b', last_phrase, re.I)
        if len({s.lower() for s in statuses}) == 1:
            status = statuses[-1].title()
        elif len(statuses) > 1 and re.search(r'\b(?:no|actually|instead|correction)\b', last_phrase, re.I):
            status = statuses[-1].title()
    missing = [key for key, value in [('customer', customer), ('email', email), ('subject', subject)] if not value]
    if status not in {'Pending', 'Open', 'Resolved'}:
        missing.append('status')
    values = {key: value for key, value in dict(customer=customer, email=email, subject=subject, status=status).items() if value}
    form_url = base + '/enquiries/new'
    if missing:
        return TaskPlan(intent=IntentUnderstanding(intent='clarification_needed', summary='New CRM enquiry needs clarification',
            target_url=form_url, parameters=values, missing_fields=missing,
            clarification_question='Please provide or clarify: ' + ', '.join(missing) + '. Supported statuses: Pending, Open, Resolved.'), steps=[])

    priority_match = re.search(r'priority\s+(?:to\s+)?(Low|Medium|High)\b', text, re.I)
    fields = {'customer': customer, 'email': email, 'subject': subject, 'status': status}
    if priority_match: fields['priority'] = priority_match.group(1).title()
    return build_demo_enquiry_plan(fields, base_url=base)


def build_demo_enquiry_plan(fields: dict[str, str], *, base_url: str) -> TaskPlan:
    """Use reviewed values directly; never reparse them from a generated sentence."""
    customer, email, subject, status = (fields[key] for key in ('customer', 'email', 'subject', 'status'))
    form_url = base_url + '/enquiries/new'
    plan = TaskPlan(
        intent=IntentUnderstanding(intent='submit_action', summary='Create a new CRM enquiry', target_url=form_url, parameters=fields),
        steps=[
            ActionStep(step_index=0, action_type=ActionType.NAVIGATE, target=form_url),
            ActionStep(step_index=1, action_type=ActionType.FILL_FORM, target='form',
                value={'#customer': customer, '#email': email, '#subject': subject}, risk_level=RiskLevel.MEDIUM),
            ActionStep(step_index=2, action_type=ActionType.SELECT_OPTION, target='#status', value=status),
            ActionStep(step_index=3, action_type=ActionType.SUBMIT, target='#submit-enquiry',
                description='Submit the reviewed CRM enquiry', parameters=fields, requires_approval=True, risk_level=RiskLevel.HIGH),
            ActionStep(step_index=4, action_type=ActionType.NAVIGATE, target=base_url + '/enquiries?' + urlencode({'q': customer})),
            ActionStep(step_index=5, action_type=ActionType.VERIFY_TEXT, value=email),
            ActionStep(step_index=6, action_type=ActionType.VERIFY_TEXT, value=subject),
            ActionStep(step_index=7, action_type=ActionType.SCREENSHOT, parameters={'label': 'customer_created'}),
        ],
        verification_rules={'require_url_contains': '/demo-crm/enquiries'},
        expected_outcome='Reviewed enquiry created and confirmation captured.', planner_source='deterministic')
    if fields.get('priority'):
        plan.steps.insert(3, ActionStep(step_index=3, action_type=ActionType.SELECT_OPTION, target='#priority', value=fields['priority']))
        for index, step in enumerate(plan.steps): step.step_index = index
    return plan


def demo_enquiry_base_url(*, settings, target_url=None):
    """Resolve only the supported local destination without creating an operation."""
    from app.core.exceptions import ValidationFailedError
    base = settings.base_demo_url
    if not target_url:
        from app.core.exceptions import ValidationFailedError
        raise ValidationFailedError('Specify a CRM destination for the reviewed enquiry; no demo CRM is selected automatically.')
    if target_url:
        try:
            actual, expected = urlsplit(target_url), urlsplit(base)
            valid = (actual.scheme == expected.scheme and actual.hostname in {expected.hostname, 'localhost', '127.0.0.1'}
                     and actual.port == expected.port and (actual.path == '/demo-crm' or actual.path.startswith('/demo-crm/'))
                     and not actual.username and not actual.password)
        except ValueError:
            valid = False
        if not valid:
            raise ValidationFailedError('Structured enquiry entry currently supports the configured demo CRM destination.')
        base = actual._replace(path='/demo-crm', query='', fragment='').geturl()
    return base


def reviewed_enquiry_plan(fields, *, settings, target_url=None):
    return build_demo_enquiry_plan(fields.model_dump(), base_url=demo_enquiry_base_url(settings=settings, target_url=target_url))
