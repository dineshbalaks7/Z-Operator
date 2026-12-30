"""Resolve CRM destinations from explicit requests or authenticated account bindings."""
import re
from urllib.parse import urlsplit
from app.core.exceptions import PolicyViolationError

CRM_REQUEST = re.compile(
    r'\b(?:'
    r'z[ -]?crm|crm|'
    r'enquir(?:y|ies)|inquir(?:y|ies)|customers?|leads?|'
    r'follow[ -]?ups?|quotations?|quotes?|'
    r'opportunities|opportunity|pipeline|deals?|'
    r'(?:monthly\s+sales|sales\s+pipeline|executive\s+performance|lead\s+conversion|customer\s+directory)(?:\s+reports?)?'
    r')\b',
    re.I,
)
URL = re.compile(r'https?://[^\s<>"\']+', re.I)

def resolve_crm_target(instruction, target_url, *, user_id, settings):
    if target_url and target_url.strip(): return target_url.strip()
    match = URL.search(instruction)
    if match: return match.group(0).rstrip('.,;)')
    if not CRM_REQUEST.search(instruction): return None
    configured = settings.crm_targets.get(user_id)
    if configured: return configured
    if user_id.startswith('zcrm-'): return settings.zcrm_frontend_url
    return None

def is_demo_url(url):
    path = urlsplit(url or '').path
    return path == '/demo-crm' or path.startswith('/demo-crm/')

def ensure_no_demo_fallback(plan, target_url):
    if is_demo_url(target_url): return
    for step in plan.steps:
        urls = [step.target] if step.action_type.value in {'navigate','new_tab'} else []
        if any(is_demo_url(url) for url in urls):
            raise PolicyViolationError('The plan selected the demo CRM without an explicit demo destination. Specify the website or configure the CRM for your API key.')
