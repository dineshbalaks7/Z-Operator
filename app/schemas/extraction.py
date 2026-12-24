"""Data extraction and Excel export schemas."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel


class ExtractionResultResponse(BaseModel):
    id: str
    task_id: str
    source_url: str
    columns_json: list[str]
    rows_json: list[dict[str, Any]]
    raw_row_count: int
    deduped_row_count: int
    expected_row_count: int | None = None
    count_verified: bool
    duplicates_removed: int
    excel_available: bool = False
    excel_download_url: str | None = None
    metadata_json: dict[str, Any] | None = None
    extracted_at: datetime

    model_config = {"from_attributes": True}


class ScreenshotEvidenceResponse(BaseModel):
    id: str
    task_id: str
    label: str
    source_url: str | None = None
    redacted: bool
    download_url: str | None = None
    created_at: datetime

    model_config = {"from_attributes": True}
