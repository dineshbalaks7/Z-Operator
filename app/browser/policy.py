"""Authorised destination validation and CAPTCHA/MFA safety guards."""

from __future__ import annotations

from urllib.parse import urlparse

from app.core.exceptions import ManualInterventionRequiredError, PolicyViolationError
from app.schemas.dom import DOMSnapshot

_DISALLOWED_SCHEMES = {"javascript", "data", "file", "vbscript", "chrome", "about"}


def validate_destination_url(url: str, allowed_hosts: list[str]) -> str:
    """Ensure URL uses http/https and targets an authorised host."""
    if not url or not url.strip():
        raise PolicyViolationError("Empty navigation URL is not allowed.")
    parsed = urlparse(url.strip())
    scheme = (parsed.scheme or "").lower()
    if scheme in _DISALLOWED_SCHEMES or scheme not in {"http", "https"}:
        raise PolicyViolationError(
            f"Navigation scheme '{scheme or 'missing'}' is forbidden. Only http/https are authorised.",
            details={"url": url},
        )
    hostname = (parsed.hostname or "").lower()
    if not hostname:
        raise PolicyViolationError(f"Invalid destination URL '{url}'.")

    normalized_allowed = [h.strip().lower() for h in allowed_hosts if h.strip()]
    if "*" not in normalized_allowed and hostname not in normalized_allowed:
        raise PolicyViolationError(
            f"Destination host '{hostname}' is not in the authorised allowlist.",
            details={"host": hostname, "allowed_hosts": normalized_allowed},
        )
    return url.strip()


def enforce_no_auth_bypass(snapshot: DOMSnapshot) -> None:
    """Stop autonomous execution if CAPTCHA or MFA is encountered."""
    if snapshot.has_captcha:
        raise ManualInterventionRequiredError(
            "CAPTCHA detected. Autonomous execution paused for manual user intervention.",
            details={"url": snapshot.url, "reason": "captcha"},
        )
    if snapshot.has_mfa_prompt:
        raise ManualInterventionRequiredError(
            "MFA / verification code prompt detected. Autonomous execution paused for manual user intervention.",
            details={"url": snapshot.url, "reason": "mfa"},
        )


# Phase 2 — Action Allowlist, File Upload & Data Exfiltration Guards
ALLOWED_AUTONOMOUS_ACTIONS = {
    "navigate",
    "click",
    "type",
    "fill_form",
    "select_option",
    "scroll",
    "switch_tab",
    "new_tab",
    "close_tab",
    "screenshot",
    "extract_table",
    "paginate_and_extract",
    "wait",
    "verify_text",
    "export_excel",
    "submit",
    "delete",
    "send_communication",
}


def validate_action_allowed(action_type: str) -> str:
    normalized = str(action_type).strip().lower()
    if normalized not in ALLOWED_AUTONOMOUS_ACTIONS:
        raise PolicyViolationError(
            f"Action '{action_type}' is not in the authorised action allowlist.",
            details={"action_type": action_type},
        )
    return normalized


def validate_upload_blocked(action_type: str, target: str | None = None, parameters: dict | None = None) -> None:
    """Block unauthorised file uploads in Phase 2."""
    combined = f"{action_type} {target or ''} {parameters or ''}".lower()
    if "upload" in combined or "set_input_files" in combined or "input[type=\"file\"]" in combined or "type='file'" in combined:
        raise PolicyViolationError(
            "Unauthorised file upload operation blocked by security policy.",
            details={"action_type": action_type, "target": target},
        )


def validate_no_cross_domain_transfer(
    current_url: str,
    target_url: str | None,
    allowed_hosts: list[str],
) -> None:
    """Ensure actions do not transfer data to an unauthorised external host."""
    if not target_url:
        return
    parsed = urlparse(target_url.strip())
    if parsed.scheme in {"http", "https"} and parsed.hostname:
        validate_destination_url(target_url, allowed_hosts)
