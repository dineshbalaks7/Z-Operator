"""Sarvam AI Speech-to-Text proxy endpoint (keeps SARVAM_API_KEY server-side)."""

from __future__ import annotations

import os

import httpx
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile

from app.core.security import get_current_user

router = APIRouter(prefix="/api/v1/voice", tags=["Voice"])

_SARVAM_STT_URL = "https://api.sarvam.ai/speech-to-text"


def _get_sarvam_key() -> str:
    from pathlib import Path
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[2] / ".env", override=False)
    return os.getenv("SARVAM_API_KEY", "").strip()


@router.get("/status")
def voice_status(user_id: str = Depends(get_current_user)) -> dict:
    configured = bool(_get_sarvam_key())
    return {"provider": "sarvam" if configured else "browser", "sarvam_configured": configured}


@router.post("/transcribe")
async def transcribe_audio(
    file: UploadFile = File(...),
    language_code: str = Form(default="unknown"),
    model: str = Form(default="saarika:v2.5"),
    user_id: str = Depends(get_current_user),
) -> dict:
    api_key = _get_sarvam_key()
    if not api_key:
        raise HTTPException(
            status_code=503,
            detail="SARVAM_API_KEY is not configured in .env. Falling back to browser speech recognition.",
        )

    audio_bytes = await file.read()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="Empty audio recording.")

    filename = file.filename or "recording.webm"
    # Strip ";codecs=opus" etc. — Sarvam rejects MIME parameters on audio/webm.
    content_type = (file.content_type or "audio/webm").split(";")[0].strip() or "audio/webm"

    try:
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                _SARVAM_STT_URL,
                headers={"api-subscription-key": api_key},
                files={"file": (filename, audio_bytes, content_type)},
                data={"model": model, "language_code": language_code},
            )
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=f"Sarvam STT request failed: {exc}")

    if resp.status_code != 200:
        raise HTTPException(status_code=resp.status_code, detail=f"Sarvam STT error: {resp.text[:300]}")

    payload = resp.json()
    return {
        "transcript": str(payload.get("transcript") or "").strip(),
        "language_code": payload.get("language_code"),
        "provider": "sarvam",
    }
