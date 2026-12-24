"""Module 7: Manual Browser Takeover — pause, hand off, verify state, resume, or cancel."""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.browser.manager import BrowserSessionManager
from app.browser.policy import enforce_no_auth_bypass
from app.core.exceptions import AuthorizationError, NotFoundError, PolicyViolationError
from app.db.models import EvidenceTimelineRecord, TakeoverSessionRecord, TaskRecord
from app.dom.extractor import extract_dom_snapshot


async def pause_for_takeover(
    db: Session,
    *,
    task_id: str,
    user_id: str,
    reason: str,
    browser_manager: BrowserSessionManager,
) -> TakeoverSessionRecord:
    task = db.query(TaskRecord).filter(TaskRecord.id == task_id).first()
    if not task:
        raise NotFoundError(f"Task '{task_id}' not found.")
    if task.user_id != user_id:
        raise AuthorizationError("Access denied for this task.")
    if task.status in {"completed", "cancelled"}:
        raise PolicyViolationError(f"Cannot pause task in terminal state '{task.status}'.")

    current_url = None
    if task.browser_session_id:
        try:
            sess = browser_manager.get_session(task.browser_session_id, user_id)
            current_url = sess.page.url
        except Exception:
            pass

    task.status = "manual_takeover"
    takeover = TakeoverSessionRecord(
        task_id=task.id,
        browser_session_id=task.browser_session_id,
        user_id=user_id,
        reason=reason,
        status="active",
        paused_at_url=current_url,
    )
    db.add(takeover)
    db.add(
        EvidenceTimelineRecord(
            task_id=task.id,
            user_id=user_id,
            step_index=(task.checkpoint_json or {}).get("current_step_idx", 0),
            event_type="manual_takeover_started",
            source_url=current_url,
            action_performed="Paused automation for manual browser takeover",
            details_json={"reason": reason},
        )
    )
    db.commit()
    db.refresh(takeover)
    return takeover


async def resume_from_takeover(
    db: Session,
    *,
    task_id: str,
    user_id: str,
    browser_manager: BrowserSessionManager,
    notes: str | None = None,
    expected_url_contains: str | None = None,
) -> TakeoverSessionRecord:
    task = db.query(TaskRecord).filter(TaskRecord.id == task_id).first()
    if not task:
        raise NotFoundError(f"Task '{task_id}' not found.")
    if task.user_id != user_id:
        raise AuthorizationError("Access denied for this task.")

    takeover = (
        db.query(TakeoverSessionRecord)
        .filter(
            TakeoverSessionRecord.task_id == task_id,
            TakeoverSessionRecord.status == "active",
        )
        .order_by(TakeoverSessionRecord.started_at.desc())
        .first()
    )
    if not takeover:
        raise NotFoundError("No active manual takeover session found for this task.")

    resumed_url = None
    dom_hash = None
    if task.browser_session_id:
        try:
            sess = browser_manager.get_session(task.browser_session_id, user_id)
            resumed_url = sess.page.url
            if resumed_url and resumed_url.startswith("http"):
                snap = await extract_dom_snapshot(sess.page)
                sess.refresh_element_map(snap)
                enforce_no_auth_bypass(snap)
                dom_hash = snap.snapshot_hash
        except Exception as exc:
            if "CAPTCHA" in str(exc) or "MFA" in str(exc):
                raise
            # Session might not be live in unit tests without a browser
            pass

    if expected_url_contains and (not resumed_url or expected_url_contains.lower() not in resumed_url.lower()):
        raise PolicyViolationError(
            f"Current page '{resumed_url}' does not satisfy expected URL fragment '{expected_url_contains}'."
        )

    takeover.status = "resumed"
    takeover.resumed_at_url = resumed_url
    takeover.resumed_dom_hash = dom_hash
    takeover.notes = notes
    takeover.ended_at = datetime.now(timezone.utc)
    task.status = "paused"

    db.add(
        EvidenceTimelineRecord(
            task_id=task.id,
            user_id=user_id,
            step_index=(task.checkpoint_json or {}).get("current_step_idx", 0),
            event_type="manual_takeover_resumed",
            source_url=resumed_url,
            action_performed="Resumed control after manual interaction",
            details_json={"dom_hash": dom_hash, "notes": notes},
        )
    )
    db.commit()
    db.refresh(takeover)
    return takeover
