"""Approved, content-bound SMTP and official WhatsApp delivery with durable deduplication."""
from __future__ import annotations
import base64
import hashlib
import mimetypes
import re
import smtplib
import ssl
import uuid
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import make_msgid
from pathlib import Path
from urllib.parse import urlparse
import httpx
from app.core.exceptions import AuthorizationError, NotFoundError, PolicyViolationError, ValidationFailedError
from app.core.security import canonical_hash
from app.db.models import DeliveryLogRecord, ExtractionResultRecord, TaskRecord
from app.extraction.proof_receipt import format_proof_receipt_footer
from app.productivity.report_studio import get_owned_report
from app.productivity.safety import claim
from app.workflows.service import get_owned_workflow

_EMAIL_RE = re.compile(r"^[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+$")
_PHONE_E164_RE = re.compile(r"^\+?[1-9]\d{7,14}$")


def validate_email_list(emails, *, label="recipient"):
    cleaned = []
    for raw in emails:
        if '\r' in raw or '\n' in raw:
            raise ValidationFailedError("Email headers cannot contain newlines.")
        addr = raw.strip().lower()
        if len(addr) > 254 or not _EMAIL_RE.fullmatch(addr):
            raise ValidationFailedError(f"Invalid {label} email address.")
        if addr not in cleaned:
            cleaned.append(addr)
    return cleaned


def validate_phone_list(phones):
    cleaned = []
    for raw in phones:
        value = re.sub(r"[\s\-()]", "", raw.strip())
        if not _PHONE_E164_RE.fullmatch(value):
            raise ValidationFailedError("Invalid WhatsApp recipient. Use E.164 format.")
        value = '+' + value.lstrip('+')
        if value not in cleaned:
            cleaned.append(value)
    return cleaned


def _render_template(template, variables):
    for key, value in (variables or {}).items():
        template = template.replace('{{' + key + '}}', str(value))
    return template


def _attachment(db, rec):
    if not rec.report_id:
        return None, None
    report = get_owned_report(db, rec.report_id, rec.user_id)
    path = Path(report.file_path)
    if not path.is_file() or report.file_format not in {'xlsx', 'csv'} or path.suffix.lower() != '.' + report.file_format:
        raise ValidationFailedError("Attachment must be an existing generated Excel or CSV report.")
    if path.stat().st_size > 20 * 1024 * 1024:
        raise ValidationFailedError("Attachment exceeds 20 MB limit.")
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def delivery_scope(rec, attachment_hash):
    return canonical_hash(dict(user=rec.user_id, channel=rec.channel, to=sorted(rec.recipients_json),
        cc=sorted(rec.cc_json), bcc=sorted(rec.bcc_json), subject=rec.subject, body=rec.body_preview,
        report=rec.report_id, attachment=attachment_hash, task=rec.task_id, workflow=rec.workflow_id,
        transport=rec.transport_mode, template=rec.template_json or {}))


def create_delivery_preview(db, *, user_id, channel, recipients, cc=None, bcc=None, subject=None,
                            message_template, template_vars=None, report_id=None, task_id=None,
                            workflow_id=None, transport_mode='mock', whatsapp_template=None):
    ch = channel.strip().lower()
    if ch == 'email':
        valid_to = validate_email_list(recipients)
        valid_cc, valid_bcc = validate_email_list(cc or []), validate_email_list(bcc or [])
    elif ch == 'whatsapp':
        valid_to = validate_phone_list(recipients)
        valid_cc, valid_bcc = [], []
        if cc or bcc:
            raise ValidationFailedError("WhatsApp does not support CC or BCC.")
    else:
        raise ValidationFailedError("Unsupported delivery channel.")
    if not valid_to or len(valid_to + valid_cc + valid_bcc) > 100:
        raise ValidationFailedError("Provide between 1 and 100 recipients.")
    if report_id:
        report = get_owned_report(db, report_id, user_id)
        if report.task_id:
            if task_id and task_id != report.task_id:
                raise ValidationFailedError('Delivery task must match the attached report task.')
            task_id = report.task_id
        if report.batch_id:
            from app.db.models import BulkBatchRecord
            batch = db.get(BulkBatchRecord, report.batch_id)
            if batch and batch.user_id == user_id:
                if workflow_id and workflow_id != batch.workflow_id:
                    raise ValidationFailedError('Delivery workflow must match the batch report workflow.')
                workflow_id = batch.workflow_id
    if task_id:
        task = db.get(TaskRecord, task_id)
        if not task or task.user_id != user_id:
            raise AuthorizationError("Task is unavailable to this user.")
        associated_workflow = (task.plan_json or {}).get('workflow_id')
        if associated_workflow:
            if workflow_id and workflow_id != associated_workflow:
                raise ValidationFailedError('Delivery workflow must match the associated task workflow.')
            workflow_id = associated_workflow
    if workflow_id:
        get_owned_workflow(db, workflow_id, user_id)
    rec = DeliveryLogRecord(user_id=user_id, channel=ch, recipients_json=valid_to,
        cc_json=valid_cc, bcc_json=valid_bcc, subject=_render_template(subject, template_vars) if subject else None,
        body_preview=_render_template(message_template, template_vars), report_id=report_id,
        task_id=task_id, workflow_id=workflow_id, transport_mode=transport_mode,
        template_json=whatsapp_template or {}, dedup_key='pending', status='pending', approval_status='pending')
    if rec.subject and any(c in rec.subject for c in '\r\n'):
        raise ValidationFailedError("Subject cannot contain newlines.")
    _, rec.attachment_hash = _attachment(db, rec)
    rec.dedup_key = delivery_scope(rec, rec.attachment_hash)
    db.add(rec)
    db.commit()
    db.refresh(rec)
    return rec


def get_owned_delivery(db, delivery_id, user_id):
    rec = db.get(DeliveryLogRecord, delivery_id)
    if not rec:
        raise NotFoundError("Delivery record not found.")
    if rec.user_id != user_id:
        raise AuthorizationError("Access denied for this delivery record.")
    return rec


def approve_delivery(db, *, delivery_id, user_id, approval_ref=None):
    rec = get_owned_delivery(db, delivery_id, user_id)
    if rec.status != 'pending':
        raise PolicyViolationError("Only pending deliveries can be approved.")
    _, digest = _attachment(db, rec)
    if delivery_scope(rec, digest) != rec.dedup_key:
        raise PolicyViolationError("Delivery preview changed; create a new preview.")
    rec.approval_status = 'approved'
    rec.approval_ref = approval_ref or f'user:{user_id}'
    rec.approved_scope_hash = rec.dedup_key
    db.commit()
    return rec


def _email_body_with_receipt(db, rec) -> str:
    body = rec.body_preview or ""
    if not rec.task_id:
        return body
    ext = (
        db.query(ExtractionResultRecord)
        .filter(
            ExtractionResultRecord.task_id == rec.task_id,
            ExtractionResultRecord.user_id == rec.user_id,
        )
        .order_by(ExtractionResultRecord.extracted_at.desc())
        .first()
    )
    receipt = (ext.metadata_json or {}).get("proof_receipt") if ext else None
    if isinstance(receipt, dict) and receipt.get("receipt_id"):
        return body + format_proof_receipt_footer(receipt)
    return body


def _send_via_smtp(settings, rec, attachment_path, body_text: str | None = None):
    if not settings.smtp_host:
        raise PolicyViolationError("SMTP_HOST is not configured.")
    if settings.smtp_username and not (settings.smtp_use_tls or settings.smtp_use_ssl):
        raise PolicyViolationError("SMTP credentials require encrypted TLS or SSL transport.")
    validate_email_list([settings.smtp_from_address], label='sender')
    msg = EmailMessage()
    msg['From'] = settings.smtp_from_address
    msg['To'] = ', '.join(rec.recipients_json)
    if rec.cc_json:
        msg['Cc'] = ', '.join(rec.cc_json)
    msg['Subject'] = rec.subject or 'Z-Operator Report'
    msg['Message-ID'] = make_msgid()
    msg.set_content(body_text if body_text is not None else rec.body_preview)
    if attachment_path:
        mime = mimetypes.guess_type(str(attachment_path))[0] or 'application/octet-stream'
        main, sub = mime.split('/', 1)
        msg.add_attachment(attachment_path.read_bytes(), maintype=main, subtype=sub, filename=attachment_path.name)
    recipients = list(dict.fromkeys(rec.recipients_json + rec.cc_json + rec.bcc_json))
    transport = smtplib.SMTP_SSL if settings.smtp_use_ssl else smtplib.SMTP
    options = dict(timeout=20)
    if settings.smtp_use_ssl:
        options['context'] = ssl.create_default_context()
    with transport(settings.smtp_host, settings.smtp_port, **options) as smtp:
        if settings.smtp_use_tls and not settings.smtp_use_ssl:
            smtp.starttls(context=ssl.create_default_context())
        if settings.smtp_username:
            smtp.login(settings.smtp_username, settings.smtp_password)
        refused = smtp.send_message(msg, to_addrs=recipients)
    rec.provider_responses_json = [dict(recipient=r, status='failed' if r in refused else 'accepted') for r in recipients]
    if refused:
        rec.status = 'unconfirmed'
        rec.failure_reason = 'SMTP accepted only some recipients; automatic resend blocked.'
    return msg['Message-ID']


def _send_via_brevo(settings, rec, attachment_path, client, body_text: str | None = None):
    """Send transactional email via Brevo HTTPS API (port 443; works on Render Free)."""
    if not settings.brevo_api_key:
        raise PolicyViolationError("BREVO_API_KEY is not configured.")
    validate_email_list([settings.smtp_from_address], label='sender')
    url = urlparse(settings.brevo_api_url)
    if url.scheme != 'https' or url.hostname != 'api.brevo.com':
        raise PolicyViolationError("Brevo requires the official HTTPS api.brevo.com endpoint.")

    body: dict = {
        "sender": {"name": settings.brevo_sender_name or "Z-Operator", "email": settings.smtp_from_address},
        "to": [{"email": addr} for addr in rec.recipients_json],
        "subject": rec.subject or "Z-Operator Report",
        "textContent": body_text if body_text is not None else rec.body_preview,
    }
    if rec.cc_json:
        body["cc"] = [{"email": addr} for addr in rec.cc_json]
    if rec.bcc_json:
        body["bcc"] = [{"email": addr} for addr in rec.bcc_json]
    if attachment_path:
        body["attachment"] = [
            {
                "name": attachment_path.name,
                "content": base64.b64encode(attachment_path.read_bytes()).decode("ascii"),
            }
        ]
    resp = client.post(
        settings.brevo_api_url,
        headers={
            "api-key": settings.brevo_api_key,
            "accept": "application/json",
            "content-type": "application/json",
        },
        json=body,
    )
    resp.raise_for_status()
    data = resp.json() if resp.content else {}
    message_id = str(data.get("messageId") or "brevo-accepted")
    recipients = list(dict.fromkeys(rec.recipients_json + rec.cc_json + rec.bcc_json))
    rec.provider_responses_json = [dict(recipient=r, id=message_id, status='accepted') for r in recipients]
    return message_id


def _validate_whatsapp_configuration(settings, rec, attachment_path):
    url = urlparse(settings.whatsapp_api_url)
    if (url.scheme != 'https' or url.hostname != 'graph.facebook.com' or url.port not in {None, 443}
            or url.username or url.password or url.query or url.fragment or not re.fullmatch(r'/v\d+\.\d+', url.path.rstrip('/'))):
        raise PolicyViolationError("WhatsApp requires the official HTTPS graph.facebook.com endpoint.")
    if not settings.whatsapp_phone_number_id.isdigit() or not settings.whatsapp_access_token:
        raise PolicyViolationError("Official WhatsApp credentials are missing; live delivery is unavailable.")
    template = rec.template_json or {}
    if (not isinstance(template.get('name'), str) or not re.fullmatch(r'[a-z0-9_]+', template['name'])
            or not isinstance(template.get('language'), str) or not re.fullmatch(r'[a-z]{2,3}(?:_[A-Z]{2})?', template['language'])):
        raise PolicyViolationError("Live WhatsApp requires a Meta-approved template name and language.")
    if attachment_path and attachment_path.suffix.lower() == '.csv':
        raise PolicyViolationError("CSV documents are not enabled for this WhatsApp adapter; use XLSX.")
    if not isinstance(template.get('body_parameters', []), list):
        raise ValidationFailedError('WhatsApp body_parameters must be a list.')
    return template


def _send_whatsapp(settings, rec, attachment_path, client):
    template = _validate_whatsapp_configuration(settings, rec, attachment_path)
    headers = dict(Authorization='Bearer ' + settings.whatsapp_access_token)
    base = settings.whatsapp_api_url.rstrip('/') + '/' + settings.whatsapp_phone_number_id
    components = []
    if attachment_path:
        with attachment_path.open('rb') as file:
            response = client.post(base + '/media', headers=headers, data=dict(messaging_product='whatsapp'),
                files={'file': (attachment_path.name, file, mimetypes.guess_type(str(attachment_path))[0])})
        response.raise_for_status()
        media_id = response.json()['id']
        components.append(dict(type='header', parameters=[dict(type='document', document=dict(id=media_id, filename=attachment_path.name))]))
    if template.get('body_parameters'):
        components.append(dict(type='body', parameters=[dict(type='text', text=str(v)) for v in template['body_parameters']]))
    for recipient in rec.recipients_json:
        response = client.post(base + '/messages', headers=headers, json=dict(messaging_product='whatsapp',
            to=recipient.lstrip('+'), type='template', template=dict(name=template['name'],
            language=dict(code=template['language']), components=components)))
        response.raise_for_status()
        provider_id = response.json()['messages'][0]['id']
        rec.provider_responses_json = [*(rec.provider_responses_json or []),
                                       dict(recipient=recipient, id=provider_id, status='accepted')]
    return ','.join(r['id'] for r in rec.provider_responses_json)


def execute_delivery(db, *, delivery_id, user_id, settings, mock_email_sender=None,
                     mock_whatsapp_sender=None, http_client=None):
    rec = get_owned_delivery(db, delivery_id, user_id)
    if rec.approval_status != 'approved':
        raise PolicyViolationError("Delivery requires explicit approval before sending.")
    path, digest = _attachment(db, rec)
    mode = settings.email_transport if rec.channel == 'email' else settings.whatsapp_transport
    if (mode != rec.transport_mode or delivery_scope(rec, digest) != rec.approved_scope_hash):
        rec.approval_status = 'invalidated'
        db.commit()
        raise PolicyViolationError("Recipients, attachment, transport or message changed; renewed approval required.")
    if rec.status in {'accepted', 'delivered'}:
        return rec
    if rec.status in {'sending', 'unconfirmed', 'failed'}:
        raise PolicyViolationError("Delivery already attempted; review evidence before creating another delivery.")
    if mode == 'smtp' and not settings.smtp_host:
        raise PolicyViolationError("SMTP_HOST is not configured.")
    if mode == 'smtp':
        validate_email_list([settings.smtp_from_address], label='sender')
        if settings.smtp_username and not (settings.smtp_use_tls or settings.smtp_use_ssl):
            raise PolicyViolationError('SMTP credentials require encrypted TLS or SSL transport.')
    if mode == 'brevo':
        if not settings.brevo_api_key:
            raise PolicyViolationError("BREVO_API_KEY is not configured.")
        validate_email_list([settings.smtp_from_address], label='sender')
    if mode == 'official_api' and (not settings.whatsapp_access_token or not settings.whatsapp_phone_number_id):
        raise PolicyViolationError("Live WhatsApp unavailable: official credentials are missing.")
    if mode == 'official_api':
        _validate_whatsapp_configuration(settings, rec, path)
    claim(db, key=canonical_hash({'delivery_id': rec.id}), user_id=user_id, operation='delivery', entity_id=rec.id)
    rec.status = 'sending'
    db.commit()
    attempts = 1 + (settings.email_max_retries if rec.channel == 'email' else 0)
    for attempt in range(attempts):
        rec.retry_attempts = attempt + 1
        db.commit()
        try:
            if mode == 'mock':
                sender = mock_email_sender if rec.channel == 'email' else mock_whatsapp_sender
                response_id = sender(rec, path) if sender else 'mock-' + uuid.uuid4().hex
            elif mode == 'smtp':
                body_with_receipt = _email_body_with_receipt(db, rec)
                response_id = _send_via_smtp(settings, rec, path, body_text=body_with_receipt)
            elif mode == 'brevo':
                body_with_receipt = _email_body_with_receipt(db, rec)
                if http_client is not None:
                    response_id = _send_via_brevo(settings, rec, path, http_client, body_text=body_with_receipt)
                else:
                    with httpx.Client(timeout=20, follow_redirects=False) as client:
                        response_id = _send_via_brevo(settings, rec, path, client, body_text=body_with_receipt)
            else:
                if http_client is not None:
                    response_id = _send_whatsapp(settings, rec, path, http_client)
                else:
                    with httpx.Client(timeout=20, follow_redirects=False) as client:
                        response_id = _send_whatsapp(settings, rec, path, client)
            rec.provider_response_id = str(response_id)
            rec.accepted_at = datetime.now(timezone.utc)
            if rec.status == 'sending':
                rec.status = 'accepted'
                rec.failure_reason = None
            break
        except (smtplib.SMTPConnectError, smtplib.SMTPDataError) as exc:
            # Only explicit server rejection is safe to retry; lost responses are uncertain.
            rec.failure_reason = f'SMTP rejected request ({exc.smtp_code}).'
            if not 400 <= exc.smtp_code < 500 or attempt == attempts - 1:
                rec.status = 'failed'
                break
        except (PolicyViolationError, smtplib.SMTPAuthenticationError, smtplib.SMTPRecipientsRefused):
            rec.status, rec.failure_reason = 'failed', 'Transport configuration, authentication or recipients rejected.'
            break
        except httpx.HTTPStatusError as exc:
            rec.status = 'unconfirmed' if rec.provider_responses_json or exc.response.status_code >= 500 else 'failed'
            rec.failure_reason = f'Official provider rejected request ({exc.response.status_code}); review per-recipient evidence.'
            break
        except Exception as exc:
            rec.status, rec.failure_reason = 'unconfirmed', f'Transport response uncertain ({type(exc).__name__}); automatic resend blocked.'
            break
    db.commit()
    db.refresh(rec)
    return rec


def recover_delivery(db, *, delivery_id, user_id, stale_seconds=180):
    from app.db.models import OperationClaimRecord
    from app.productivity.safety import utc
    rec = get_owned_delivery(db, delivery_id, user_id)
    lock = db.get(OperationClaimRecord, canonical_hash({'delivery_id': rec.id}))
    if rec.status != 'sending':
        return rec
    if lock and (datetime.now(timezone.utc) - utc(lock.created_at)).total_seconds() < stale_seconds:
        raise PolicyViolationError('Delivery worker may still be active; recovery is blocked until its timeout.')
    rec.status, rec.failure_reason = 'unconfirmed', 'Worker interrupted during delivery; automatic resend blocked.'
    db.commit()
    return rec
