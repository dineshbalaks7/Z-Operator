"""User-isolated Team Contacts directory API (for CEO, Team Lead, Manager emails & WhatsApp)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core.security import get_current_user
from app.db.models import TeamContactsRecord

router = APIRouter(prefix="/api/v1/team-contacts", tags=["Team Contacts"])

_STORE_PATH = Path("data/team_contacts.json")

_DEFAULT_CONTACTS: list[dict[str, Any]] = [
    {
        "id": "ceo-1",
        "name": "Chief Executive Officer",
        "role": "CEO",
        "email": "ceo@meridiancrm.demo",
        "whatsapp": "+91 98765 00001",
        "telegram_chat_id": "",
        "telegram_access": False,
        "department": "Executive",
    },
    {
        "id": "lead-1",
        "name": "Team Lead",
        "role": "Team Lead",
        "email": "teamlead@meridiancrm.demo",
        "whatsapp": "+91 98765 00002",
        "telegram_chat_id": "",
        "telegram_access": False,
        "department": "Sales Operations",
    },
    {
        "id": "mgr-1",
        "name": "Sales Manager",
        "role": "Sales Manager",
        "email": "manager@meridiancrm.demo",
        "whatsapp": "+91 98765 00003",
        "telegram_chat_id": "",
        "telegram_access": False,
        "department": "Sales",
    },
    {
        "id": "ops-1",
        "name": "Operations Head",
        "role": "Operations",
        "email": "ops@meridiancrm.demo",
        "whatsapp": "+91 98765 00004",
        "telegram_chat_id": "",
        "telegram_access": False,
        "department": "Operations",
    },
]


def _load_legacy_json_store() -> dict[str, list[dict[str, Any]]]:
    if _STORE_PATH.exists():
        try:
            data = json.loads(_STORE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def load_team_contacts(
    db: Session,
    user_id: str,
    *,
    default_if_missing: bool = True,
    single_tenant_fallback: bool = False,
) -> list[dict[str, Any]]:
    """Load contacts from Postgres/SQLite, falling back to legacy JSON if DB has no row."""
    rec = db.get(TeamContactsRecord, user_id)
    if rec is not None and isinstance(rec.contacts_json, list):
        return rec.contacts_json

    if single_tenant_fallback:
        all_rows = db.query(TeamContactsRecord).all()
        if len(all_rows) == 1 and isinstance(all_rows[0].contacts_json, list):
            return all_rows[0].contacts_json

    legacy = _load_legacy_json_store()
    if user_id in legacy and isinstance(legacy[user_id], list):
        return legacy[user_id]
    if single_tenant_fallback and len(legacy) == 1:
        sole = next(iter(legacy.values()))
        if isinstance(sole, list):
            return sole

    return list(_DEFAULT_CONTACTS) if default_if_missing else []


def save_team_contacts(
    db: Session,
    user_id: str,
    contacts: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    rec = db.get(TeamContactsRecord, user_id)
    if rec is None:
        rec = TeamContactsRecord(user_id=user_id, contacts_json=contacts)
        db.add(rec)
    else:
        rec.contacts_json = contacts
    db.commit()
    db.refresh(rec)
    return rec.contacts_json


def is_telegram_chat_authorized(db: Session, chat_id: str) -> bool:
    """Return True if any DB-stored team contact enables Telegram access for chat_id."""
    cid = str(chat_id).strip()
    if not cid:
        return False

    rows = db.query(TeamContactsRecord).all()
    if rows:
        for rec in rows:
            for c in rec.contacts_json or []:
                if (
                    isinstance(c, dict)
                    and bool(c.get("telegram_access"))
                    and str(c.get("telegram_chat_id") or "").strip() == cid
                ):
                    return True
        return False

    # Fallback to legacy JSON only when DB table is completely empty.
    for contacts in _load_legacy_json_store().values():
        if not isinstance(contacts, list):
            continue
        for c in contacts:
            if (
                isinstance(c, dict)
                and bool(c.get("telegram_access"))
                and str(c.get("telegram_chat_id") or "").strip() == cid
            ):
                return True
    return False


@router.get("")
def list_team_contacts(
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    return load_team_contacts(db, user_id, default_if_missing=True)


@router.put("")
def replace_team_contacts(
    contacts: list[dict[str, Any]],
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict[str, Any]]:
    return save_team_contacts(db, user_id, contacts)
