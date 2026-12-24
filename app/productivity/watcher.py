"""Module 7: Deterministic Website Watcher (0 LLM calls for change detection)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.core.exceptions import AuthorizationError, NotFoundError, ValidationFailedError, PolicyViolationError
from app.core.security import canonical_hash
from app.db.models import WatcherRecord
from app.productivity.notifications import emit_notification


def normalize_records(
    rows: list[dict[str, Any]],
    *,
    ignore_fields: list[str] | None = None,
) -> list[dict[str, Any]]:
    ignore = {f.strip().lower() for f in (ignore_fields or [])}
    normalized: list[dict[str, Any]] = []
    for row in rows:
        cleaned = {
            str(k): str(v).strip()
            for k, v in row.items()
            if str(k).strip().lower() not in ignore
        }
        normalized.append(cleaned)
    return sorted(normalized, key=canonical_hash)


def compare_snapshots(
    *,
    previous_rows: list[dict[str, Any]],
    current_rows: list[dict[str, Any]],
    key_field: str = "ID",
    watch_fields: list[str] | None = None,
    ignore_fields: list[str] | None = None,
    threshold_count_delta: int = 1,
    thresholds: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Deterministically diff two structured table snapshots."""
    prev_norm = normalize_records(previous_rows, ignore_fields=ignore_fields)
    curr_norm = normalize_records(current_rows, ignore_fields=ignore_fields)

    count_delta = len(curr_norm) - len(prev_norm)
    prev_by_key = {str(r.get(key_field, canonical_hash(r))): r for r in prev_norm}
    curr_by_key = {str(r.get(key_field, canonical_hash(r))): r for r in curr_norm}

    added_keys = sorted(set(curr_by_key.keys()) - set(prev_by_key.keys()))
    removed_keys = sorted(set(prev_by_key.keys()) - set(curr_by_key.keys()))

    field_changes: list[dict[str, Any]] = []
    watch_set = {f.strip() for f in (watch_fields or [])}
    for k in sorted(set(prev_by_key.keys()) & set(curr_by_key.keys())):
        old_r = prev_by_key[k]
        new_r = curr_by_key[k]
        cols = watch_set if watch_set else (set(old_r.keys()) | set(new_r.keys()))
        for c in sorted(cols):
            if old_r.get(c) != new_r.get(c):
                field_changes.append(
                    {"key": k, "field": c, "old": old_r.get(c), "new": new_r.get(c)}
                )

    meaningful = (
        abs(count_delta) >= max(1, threshold_count_delta)
        or bool(added_keys)
        or bool(removed_keys)
        or bool(field_changes)
    )
    import operator
    comparisons = {"gt": operator.gt, "gte": operator.ge, "lt": operator.lt,
                   "lte": operator.le, "eq": operator.eq, "ne": operator.ne}
    threshold_hits = []
    for rule in thresholds or []:
        try:
            compare = comparisons[rule["operator"]]
            target = float(rule["value"])
            field = rule["field"]
        except (KeyError, TypeError, ValueError) as exc:
            raise ValidationFailedError("Threshold needs field, operator (gt/gte/lt/lte/eq/ne) and numeric value.") from exc
        def matches(records):
            if field == "__count__":
                return compare(len(records), target)
            for row in records:
                try:
                    if compare(float(row.get(field)), target):
                        return True
                except (ValueError, TypeError):
                    continue
            return False
        if matches(curr_norm) and not matches(prev_norm):
            threshold_hits.append(rule)
    if thresholds:
        meaningful = bool(threshold_hits)
    return {
        "changed": meaningful,
        "count_previous": len(prev_norm),
        "count_current": len(curr_norm),
        "count_delta": count_delta,
        "added_keys": added_keys,
        "removed_keys": removed_keys,
        "field_changes": field_changes,
        "current_hash": canonical_hash(curr_norm),
        "threshold_hits": threshold_hits,
    }


def evaluate_watcher_update(
    db: Session,
    *,
    watcher_id: str,
    user_id: str,
    current_rows: list[dict[str, Any]],
    dedup_window_seconds: int = 300,
) -> dict[str, Any]:
    watcher = db.query(WatcherRecord).filter(WatcherRecord.id == watcher_id).first()
    if not watcher:
        raise NotFoundError(f"Watcher '{watcher_id}' not found.")
    if watcher.user_id != user_id:
        raise AuthorizationError("Access denied for this watcher.")
    if watcher.status != "active":
        raise PolicyViolationError("Watcher is not active.")

    prev_rows = watcher.last_snapshot_json or []
    is_baseline = watcher.last_snapshot_hash is None
    diff = compare_snapshots(
        previous_rows=prev_rows,
        current_rows=current_rows,
        key_field=watcher.key_field,
        watch_fields=watcher.watch_fields_json or [],
        ignore_fields=watcher.ignore_fields_json or [],
        threshold_count_delta=watcher.threshold_count_delta,
        thresholds=watcher.thresholds_json or [],
    )

    watcher.last_snapshot_json = normalize_records(
        current_rows, ignore_fields=watcher.ignore_fields_json or []
    )
    watcher.last_snapshot_hash = diff["current_hash"]
    watcher.last_checked_at = datetime.now(timezone.utc)
    db.commit()

    notification_id = None
    if not is_baseline and diff["changed"]:
        parts = []
        if diff["added_keys"]:
            parts.append(f"{len(diff['added_keys'])} added")
        if diff["removed_keys"]:
            parts.append(f"{len(diff['removed_keys'])} removed")
        if diff["field_changes"]:
            parts.append(f"{len(diff['field_changes'])} field change(s)")
        if not parts and diff["count_delta"] != 0:
            parts.append(f"count delta {diff['count_delta']:+d}")
        notif = emit_notification(
            db,
            user_id=user_id,
            category="website_change",
            severity="info",
            title=f"Change detected: {watcher.name}",
            message=f"Detected {', '.join(parts)} on {watcher.target_url}.",
            related_entity_id=watcher.id,
            dedup_window_seconds=dedup_window_seconds,
            metadata=diff,
        )
        notification_id = notif.id if notif else None

    return {
        "watcher_id": watcher.id,
        "is_baseline": is_baseline,
        "notification_id": notification_id,
        **diff,
    }
