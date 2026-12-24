"""Free Telegram Bot delivery API (messages and Excel/CSV report attachments)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.api.deps import get_db
from app.core.security import get_current_user
from app.db.models import ReportRecord

router = APIRouter(prefix="/api/v1/telegram", tags=["Telegram"])


class TelegramMessageRequest(BaseModel):
    text: str
    chat_id: str | None = None


class TelegramReportRequest(BaseModel):
    report_id: str
    caption: str = "Latest verified report from Z-Operator"
    chat_id: str | None = None


def _get_config() -> tuple[str, str]:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[2] / ".env", override=False)
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    default_chat = os.getenv("TELEGRAM_DEFAULT_CHAT_ID", "").strip()
    return token, default_chat


@router.get("/status")
def telegram_status(user_id: str = Depends(get_current_user)) -> dict[str, Any]:
    token, default_chat = _get_config()
    return {
        "configured": bool(token),
        "has_default_chat_id": bool(default_chat),
    }


@router.post("/send-message")
async def send_telegram_message(
    payload: TelegramMessageRequest,
    user_id: str = Depends(get_current_user),
) -> dict[str, Any]:
    token, default_chat = _get_config()
    if not token:
        raise HTTPException(status_code=503, detail="TELEGRAM_BOT_TOKEN is not configured in .env.")
    chat_id = (payload.chat_id or default_chat).strip()
    if not chat_id:
        raise HTTPException(status_code=400, detail="Provide chat_id or set TELEGRAM_DEFAULT_CHAT_ID in .env.")
    url = f"https://api.telegram.org/bot{token}/sendMessage"
    async with httpx.AsyncClient(timeout=20.0) as client:
        resp = await client.post(url, json={"chat_id": chat_id, "text": payload.text})
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail=f"Telegram error: {resp.text[:300]}")
    data = resp.json()
    return {"ok": True, "message_id": data.get("result", {}).get("message_id"), "chat_id": chat_id}


@router.post("/send-report")
async def send_telegram_report(
    payload: TelegramReportRequest,
    user_id: str = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict[str, Any]:
    token, default_chat = _get_config()
    if not token:
        raise HTTPException(status_code=503, detail="TELEGRAM_BOT_TOKEN is not configured in .env.")
    chat_id = (payload.chat_id or default_chat).strip()
    if not chat_id:
        raise HTTPException(status_code=400, detail="Provide chat_id or set TELEGRAM_DEFAULT_CHAT_ID in .env.")

    report = db.query(ReportRecord).filter(ReportRecord.id == payload.report_id, ReportRecord.user_id == user_id).first()
    if not report or not report.file_path:
        raise HTTPException(status_code=404, detail="Report not found.")
    path = Path(report.file_path)
    if not path.exists():
        raise HTTPException(status_code=404, detail="Report file missing on disk.")

    url = f"https://api.telegram.org/bot{token}/sendDocument"
    content = path.read_bytes()
    async with httpx.AsyncClient(timeout=30.0) as client:
        resp = await client.post(
            url,
            data={"chat_id": chat_id, "caption": payload.caption or report.name},
            files={"document": (path.name, content)},
        )
    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail=f"Telegram error: {resp.text[:300]}")
    data = resp.json()
    return {
        "ok": True,
        "message_id": data.get("result", {}).get("message_id"),
        "chat_id": chat_id,
        "report_name": report.name,
    }
