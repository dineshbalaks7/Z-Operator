"""Deterministic exact column equality filtering for extracted tables."""

from __future__ import annotations

import re
from typing import Any

from app.core.exceptions import ValidationFailedError


def _norm_col(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", re.sub(r"_\d+$", "", name.strip().lower())).strip()


def _norm_val(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value if value is not None else "")).strip().casefold()


def resolve_filter_column(columns: list[str], target_column: str) -> str:
    """Resolve one unambiguous column name; fail safely if missing or ambiguous."""
    wanted = target_column.strip()
    if not wanted:
        raise ValidationFailedError("Filter column name cannot be empty.")

    norm_wanted = _norm_col(wanted)
    norm_matches = [c for c in columns if _norm_col(c) == norm_wanted]
    if len(norm_matches) > 1:
        raise ValidationFailedError(
            f"Cannot filter records: column '{wanted}' is ambiguous ({', '.join(norm_matches)})."
        )

    exact = [c for c in columns if c == wanted]
    if len(exact) == 1:
        return exact[0]

    ci = [c for c in columns if c.strip().lower() == wanted.lower()]
    if len(ci) == 1:
        return ci[0]

    if len(norm_matches) == 1:
        return norm_matches[0]

    available = ", ".join(columns) or "none"
    if not norm_matches and not ci:
        raise ValidationFailedError(
            f"Cannot filter records: column '{wanted}' was not found. Available columns: {available}."
        )
    raise ValidationFailedError(
        f"Cannot filter records: column '{wanted}' is ambiguous ({', '.join(norm_matches or ci)})."
    )


def apply_column_filters(
    *,
    columns: list[str],
    rows: list[dict[str, Any]],
    filters: dict[str, Any],
    pagination_complete: bool | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Filter rows by exact case-insensitive column equality, failing safely on errors."""
    if not isinstance(filters, dict) or not filters:
        raise ValidationFailedError("Column filter requires at least one column/value pair.")
    if pagination_complete is False:
        raise ValidationFailedError("Cannot filter records: pagination did not complete.")

    resolved_rules: list[tuple[str, str, str]] = []
    for raw_col, raw_val in filters.items():
        col = resolve_filter_column(columns, str(raw_col))
        expected = _norm_val(raw_val)
        if not expected:
            raise ValidationFailedError(f"Filter value for column '{col}' cannot be empty.")
        resolved_rules.append((col, str(raw_val).strip(), expected))

    filtered = [
        row for row in rows
        if all(_norm_val(row.get(col)) == expected_norm for col, _, expected_norm in resolved_rules)
    ]

    meta = {
        "filters": {col: display_val for col, display_val, _ in resolved_rules},
        "source_record_count": len(rows),
        "matched_record_count": len(filtered),
        "column_filter_verified": True,
    }
    return filtered, meta
