"""Tamper-evident Proof Receipt generation for verified extractions, Excel exports, and emails."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from app.core.security import canonical_hash


def _summarize_filters(metadata: dict[str, Any] | None) -> list[str]:
    if not metadata:
        return []
    rules: list[str] = []
    if metadata.get("status_filter"):
        rules.append(f"Status = {metadata['status_filter']}")
    if metadata.get("priority_filter"):
        rules.append(f"Priority = {metadata['priority_filter']}")
    if metadata.get("stage_filter"):
        rules.append(f"Stage = {metadata['stage_filter']}")
    if metadata.get("bucket_filter"):
        rules.append(f"Bucket = {metadata['bucket_filter']}")
    if metadata.get("search_q"):
        rules.append(f"Search ~ \"{metadata['search_q']}\"")
    df = metadata.get("date_filter")
    if isinstance(df, dict) and df.get("raw"):
        col = df.get("date_column") or "DATE"
        rules.append(f"{col}: {df['raw']} ({df.get('start_date')}..{df.get('end_date')})")
    cf = metadata.get("column_filter")
    if isinstance(cf, dict) and isinstance(cf.get("filters"), dict):
        for col, val in cf["filters"].items():
            rules.append(f"{col} = {val}")
    if metadata.get("ranking_verified"):
        rules.append(
            f"Ranked: {metadata.get('sort_column', 'VALUE')} {metadata.get('sort_order', 'desc')} "
            f"(top {metadata.get('limit')})"
        )
    return rules


def build_proof_receipt(
    *,
    source_url: str,
    columns: list[str],
    rows: list[dict[str, Any]],
    raw_row_count: int,
    deduped_row_count: int,
    count_verified: bool,
    execution_mode: str = "browser",
    metadata: dict[str, Any] | None = None,
    extracted_at: datetime | None = None,
) -> dict[str, Any]:
    """Compute a deterministic, tamper-evident Proof Receipt for an extraction."""
    ts = (extracted_at or datetime.now(timezone.utc)).astimezone(timezone.utc).isoformat()
    digest = canonical_hash({"columns": list(columns), "rows": list(rows)})
    short_hash = digest[:12].upper()
    return {
        "receipt_id": f"PR-{short_hash[:8]}",
        "sha256": digest,
        "short_hash": short_hash,
        "source": source_url or "unknown",
        "execution_mode": execution_mode,
        "verified_at_utc": ts,
        "rows_scanned": int(raw_row_count),
        "rows_returned": int(deduped_row_count),
        "count_verified": bool(count_verified),
        "filters_applied": _summarize_filters(metadata),
    }


def format_proof_receipt_footer(receipt: dict[str, Any]) -> str:
    """Render a compact, readable Proof Receipt footer for outbound emails."""
    filters = receipt.get("filters_applied") or []
    filter_line = "; ".join(filters) if filters else "None (all records)"
    verified_label = "Yes" if receipt.get("count_verified") else "Unverified"
    return (
        "\n\n---\n"
        f"Proof Receipt: {receipt.get('receipt_id', 'PR-UNKNOWN')} | "
        f"SHA-256: {receipt.get('short_hash', '')}\n"
        f"Source: {receipt.get('source', '')} ({receipt.get('execution_mode', 'unknown')})\n"
        f"Rows: {receipt.get('rows_returned', 0)} returned "
        f"(scanned: {receipt.get('rows_scanned', 0)}) | Count Verified: {verified_label}\n"
        f"Filters: {filter_line}\n"
        f"Verified At (UTC): {receipt.get('verified_at_utc', '')}"
    )
