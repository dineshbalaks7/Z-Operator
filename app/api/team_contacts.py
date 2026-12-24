"""User-isolated Team Contacts directory API (for CEO, Team Lead, Manager emails & WhatsApp)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends

from app.core.security import get_current_user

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


def _load_store() -> dict[str, list[dict[str, Any]]]:
    if _STORE_PATH.exists():
        try:
            data = json.loads(_STORE_PATH.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:
            pass
    return {}


def _save_store(store: dict[str, list[dict[str, Any]]]) -> None:
    _STORE_PATH.parent.mkdir(parents=True, exist_ok=True)
    _STORE_PATH.write_text(json.dumps(store, indent=2), encoding="utf-8")


@router.get("")
def list_team_contacts(user_id: str = Depends(get_current_user)) -> list[dict[str, Any]]:
    store = _load_store()
    return store.get(user_id, _DEFAULT_CONTACTS)


@router.put("")
def replace_team_contacts(
    contacts: list[dict[str, Any]],
    user_id: str = Depends(get_current_user),
) -> list[dict[str, Any]]:
    store = _load_store()
    store[user_id] = contacts
    _save_store(store)
    return contacts
