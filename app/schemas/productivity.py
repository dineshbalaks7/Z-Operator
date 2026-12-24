"""Phase 3 Pydantic schemas: Uploads, Bulk Batches, Reports, Delivery, Schedules, Watchers, Notifications."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class ProductivityResponse(BaseModel):
    @field_validator('*', mode='after')
    @classmethod
    def utc_timestamps(cls, value):
        if isinstance(value, datetime):
            return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)
        return value


class UploadResponse(ProductivityResponse):
    id: str
    original_filename: str
    safe_filename: str
    file_format: str
    size_bytes: int
    sheet_names_json: list[str]
    selected_sheet: str | None = None
    columns_json: list[str]
    column_mapping_json: dict[str, str]
    valid_count: int
    invalid_count: int
    duplicate_count: int
    empty_rows_skipped: int
    total_rows: int
    preview_valid: list[dict[str, Any]]
    invalid_rows_json: list[dict[str, Any]]
    duplicate_rows_json: list[dict[str, Any]]
    created_at: datetime


class UploadRemapRequest(BaseModel):
    column_mapping: dict[str, str]
    required_fields: list[str] = Field(default_factory=list)
    field_types: dict[str, str] = Field(default_factory=dict)
    sheet_name: str | None = None
    workflow_id: str | None = None


class BulkBatchCreateRequest(BaseModel):
    upload_id: str
    workflow_id: str
    name: str = "Bulk Execution"
    batch_size: int = Field(default=25, ge=1, le=500)
    concurrency: int = Field(default=1, ge=1, le=5)


class BulkBatchApproveRequest(BaseModel):
    expected_scope_hash: str | None = None


class BulkBatchResponse(ProductivityResponse):
    id: str
    upload_id: str
    workflow_id: str
    workflow_version: int
    name: str
    status: str
    batch_size: int
    concurrency: int
    scope_hash: str
    approval_status: str
    total_records: int
    succeeded_count: int
    failed_count: int
    skipped_count: int
    unconfirmed_count: int
    llm_calls_used: int
    report_id: str | None = None
    report_download_url: str | None = None
    created_at: datetime
    updated_at: datetime


class ReportCreateFromTaskRequest(BaseModel):
    task_id: str
    name: str = Field(min_length=2, max_length=200)
    file_format: Literal["xlsx", "csv"] = "xlsx"
    selected_columns: list[str] | None = None
    column_formats: dict[str, str] = Field(default_factory=dict)


class ReportCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=200)
    file_format: Literal["xlsx", "csv"] = "xlsx"
    rows: list[dict[str, Any]] = Field(default_factory=list)
    columns: list[str] | None = None
    sheets: dict[str, list[dict[str, Any]]] = Field(default_factory=dict)
    column_formats: dict[str, str] = Field(default_factory=dict)
    task_id: str | None = None
    source_url: str | None = None
    evidence_refs: list[str] = Field(default_factory=list)


class ReportResponse(ProductivityResponse):
    id: str
    task_id: str | None = None
    batch_id: str | None = None
    name: str
    file_format: str
    source_url: str | None = None
    record_count: int
    summary_json: dict[str, Any]
    columns_json: list[str]
    download_url: str
    created_at: datetime


class DeliveryPreviewRequest(BaseModel):
    channel: Literal["email", "whatsapp"]
    recipients: list[str]
    cc: list[str] = Field(default_factory=list)
    bcc: list[str] = Field(default_factory=list)
    subject: str | None = None
    message_template: str
    template_vars: dict[str, Any] = Field(default_factory=dict)
    report_id: str | None = None
    task_id: str | None = None
    workflow_id: str | None = None
    whatsapp_template: dict[str, Any] = Field(default_factory=dict)


class DeliveryResponse(ProductivityResponse):
    id: str
    channel: str
    recipients_json: list[str]
    cc_json: list[str]
    bcc_json: list[str]
    subject: str | None = None
    body_preview: str
    report_id: str | None = None
    approval_status: str
    approval_ref: str | None = None
    status: str
    retry_attempts: int
    provider_response_id: str | None = None
    transport_mode: str
    failure_reason: str | None = None
    delivered_at: datetime | None = None
    accepted_at: datetime | None = None
    task_id: str | None = None
    workflow_id: str | None = None
    dedup_key: str
    attachment_hash: str | None = None
    template_json: dict[str, Any] = Field(default_factory=dict)
    provider_responses_json: list[dict[str, Any]] = Field(default_factory=list)
    created_at: datetime

    model_config = {"from_attributes": True}


class ScheduleCreateRequest(BaseModel):
    workflow_id: str
    name: str = Field(min_length=2, max_length=160)
    schedule_type: Literal["once", "daily", "weekly", "monthly", "interval"]
    timezone: str = "UTC"
    run_at: datetime | None = None
    interval_minutes: int | None = Field(default=None, ge=1)
    hour: int = Field(default=9, ge=0, le=23)
    minute: int = Field(default=0, ge=0, le=59)
    day_of_week: str | None = None
    day_of_month: int | None = Field(default=None, ge=1, le=31)
    params: dict[str, Any] = Field(default_factory=dict)
    authorize_recurring: bool = False
    valid_days: int = Field(default=30, ge=1, le=365)
    misfire_policy: Literal["coalesce", "skip"] = "coalesce"
    misfire_grace_seconds: int = Field(default=300, ge=0, le=86400)


class ScheduleResponse(ProductivityResponse):
    id: str
    workflow_id: str
    workflow_version: int
    name: str
    schedule_type: str
    timezone: str
    status: str
    is_running: bool
    next_run_at: datetime | None = None
    last_run_at: datetime | None = None
    created_at: datetime
    params_json: dict[str, Any] = Field(default_factory=dict)
    recurring_auth_scope_hash: str | None = None
    recurring_auth_valid_until: datetime | None = None
    misfire_policy: str = "coalesce"
    misfire_grace_seconds: int = 300
    interval_minutes: int | None = None
    run_at: datetime | None = None
    hour: int = 9
    minute: int = 0
    day_of_week: str | None = None
    day_of_month: int | None = None

    model_config = {"from_attributes": True}


class WatcherCreateRequest(BaseModel):
    name: str = Field(min_length=2, max_length=160)
    target_url: str
    workflow_id: str | None = None
    key_field: str = "ID"
    watch_fields: list[str] = Field(default_factory=list)
    ignore_fields: list[str] = Field(default_factory=list)
    threshold_count_delta: int = Field(default=1, ge=1)
    thresholds: list[dict[str, Any]] = Field(default_factory=list)


class WatcherCheckRequest(BaseModel):
    current_rows: list[dict[str, Any]]


class WatcherResponse(ProductivityResponse):
    id: str
    name: str
    target_url: str
    workflow_id: str | None = None
    key_field: str
    watch_fields_json: list[str]
    ignore_fields_json: list[str]
    threshold_count_delta: int
    thresholds_json: list[dict[str, Any]] = Field(default_factory=list)
    status: str
    last_snapshot_hash: str | None = None
    last_checked_at: datetime | None = None
    created_at: datetime

    model_config = {"from_attributes": True}


class NotificationResponse(ProductivityResponse):
    id: str
    category: str
    severity: str
    title: str
    message: str
    related_task_id: str | None = None
    related_entity_id: str | None = None
    is_read: bool
    metadata_json: dict[str, Any]
    created_at: datetime

    model_config = {"from_attributes": True}


class NotificationEmailRequest(BaseModel):
    recipients: list[str] = Field(min_length=1, max_length=100)
