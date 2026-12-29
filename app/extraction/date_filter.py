"""Deterministic relative date filter parsing, promotion helpers, and application."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any

from app.core.exceptions import ValidationFailedError

DATE_FILTER_PARAM_KEYS = ("date_filter", "date_range", "timeframe", "period")
DATE_COLUMN_ALIASES = frozenset(
    {
        "created",
        "created at",
        "created date",
        "date created",
        "added",
        "added on",
        "date added",
        "date",
    }
)
_MISSING_MARKERS = frozenset({"", "-", "—", "–", "n/a", "na", "none", "null"})
_MONTH_NAME_RE = (
    r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|jun(?:e)?|"
    r"jul(?:y)?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
)
_MONTH_MAP = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6,
    "jul": 7, "aug": 8, "sep": 9, "oct": 10, "nov": 11, "dec": 12,
}
_EXPLICIT_RANGE_PATTERNS = (
    # "November 1 through November 30, 2026" / "Nov 1 to Nov 30, 2026"
    re.compile(
        rf"\b({_MONTH_NAME_RE})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:\s*,?\s*(\d{{4}}))?\s+"
        rf"(?:through|to|-|–|—)\s+({_MONTH_NAME_RE})\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*,?\s*(\d{{4}})\b",
        re.IGNORECASE,
    ),
    # "November 1-30, 2026" / "Nov 1–30, 2026"
    re.compile(
        rf"\b({_MONTH_NAME_RE})\s+(\d{{1,2}})(?:st|nd|rd|th)?\s*(?:through|to|-|–|—)\s*(\d{{1,2}})(?:st|nd|rd|th)?\s*,?\s*(\d{{4}})\b",
        re.IGNORECASE,
    ),
    # "2026-11-01 to 2026-11-30" / "2026-11-01 through 2026-11-30"
    re.compile(
        r"\b(\d{4}-\d{2}-\d{2})\s+(?:through|to|-|–|—)\s+(\d{4}-\d{2}-\d{2})\b",
        re.IGNORECASE,
    ),
)
_WORD_NUMBERS = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7,
    "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13,
    "fourteen": 14, "fifteen": 15, "twenty": 20, "thirty": 30, "sixty": 60, "ninety": 90,
}
_WORD_NUM_RE = "|".join(_WORD_NUMBERS.keys())
_RELATIVE_IN_TEXT_RE = re.compile(
    rf"\b("
    rf"daily|today|yesterday|this\s+week|last\s+month|"
    rf"(?:last|past)\s+(-?\d+|{_WORD_NUM_RE})\s+days?"
    rf")\b",
    re.IGNORECASE,
)
_EXTRACTION_ACTIONS = frozenset({"extract_table", "paginate_and_extract"})


def _parse_explicit_range_match(text: str) -> dict[str, Any] | None:
    """Parse explicit start/end calendar date ranges into a canonical date_range spec."""
    m0 = _EXPLICIT_RANGE_PATTERNS[0].search(text)
    if m0:
        m_start, d_start, y_start, m_end, d_end, y_end = m0.groups()
        end_year = int(y_end)
        start_year = int(y_start) if y_start else end_year
        try:
            start_d = date(start_year, _MONTH_MAP[m_start[:3].lower()], int(d_start))
            end_d = date(end_year, _MONTH_MAP[m_end[:3].lower()], int(d_end))
        except ValueError as exc:
            raise ValidationFailedError(f"Invalid calendar date in range '{m0.group(0)}'.") from exc
        if start_d > end_d:
            raise ValidationFailedError(
                f"Date range start ({start_d.isoformat()}) cannot be after end ({end_d.isoformat()})."
            )
        return {
            "kind": "date_range",
            "start_date": start_d.isoformat(),
            "end_date": end_d.isoformat(),
            "raw": f"{start_d.isoformat()} to {end_d.isoformat()}",
        }

    m1 = _EXPLICIT_RANGE_PATTERNS[1].search(text)
    if m1:
        m_name, d_start, d_end, y_val = m1.groups()
        year = int(y_val)
        month = _MONTH_MAP[m_name[:3].lower()]
        try:
            start_d = date(year, month, int(d_start))
            end_d = date(year, month, int(d_end))
        except ValueError as exc:
            raise ValidationFailedError(f"Invalid calendar date in range '{m1.group(0)}'.") from exc
        if start_d > end_d:
            raise ValidationFailedError(
                f"Date range start ({start_d.isoformat()}) cannot be after end ({end_d.isoformat()})."
            )
        return {
            "kind": "date_range",
            "start_date": start_d.isoformat(),
            "end_date": end_d.isoformat(),
            "raw": f"{start_d.isoformat()} to {end_d.isoformat()}",
        }

    m2 = _EXPLICIT_RANGE_PATTERNS[2].search(text)
    if m2:
        try:
            start_d = date.fromisoformat(m2.group(1))
            end_d = date.fromisoformat(m2.group(2))
        except ValueError as exc:
            raise ValidationFailedError(f"Invalid calendar date in range '{m2.group(0)}'.") from exc
        if start_d > end_d:
            raise ValidationFailedError(
                f"Date range start ({start_d.isoformat()}) cannot be after end ({end_d.isoformat()})."
            )
        return {
            "kind": "date_range",
            "start_date": start_d.isoformat(),
            "end_date": end_d.isoformat(),
            "raw": f"{start_d.isoformat()} to {end_d.isoformat()}",
        }
    return None


def _norm_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _norm_col(col: str) -> str:
    base = re.sub(r"_\d+$", "", col.strip().lower())
    return re.sub(r"[^a-z0-9]+", " ", base).strip()


def parse_date_filter_spec(raw: Any) -> dict[str, Any]:
    """Parse a relative date filter string or dict into a canonical spec.

    Raises ValidationFailedError on malformed or unsupported specs rather than
    silently dropping the filter.
    """
    if isinstance(raw, dict):
        kind = str(raw.get("kind") or "").strip().lower()
        raw_label = _norm_ws(str(raw.get("raw") or ""))
        if kind == "today":
            return {"kind": "today", "raw": raw_label or "today"}
        if kind == "yesterday":
            return {"kind": "yesterday", "raw": raw_label or "yesterday"}
        if kind == "this_week":
            return {"kind": "this_week", "raw": raw_label or "this week"}
        if kind == "last_month":
            return {"kind": "last_month", "raw": raw_label or "last month"}
        if kind == "date_range":
            try:
                start_d = date.fromisoformat(str(raw.get("start_date") or "").strip())
                end_d = date.fromisoformat(str(raw.get("end_date") or "").strip())
            except ValueError as exc:
                raise ValidationFailedError(f"Invalid date_range bounds: {raw!r}.") from exc
            if start_d > end_d:
                raise ValidationFailedError(
                    f"Date range start ({start_d.isoformat()}) cannot be after end ({end_d.isoformat()})."
                )
            return {
                "kind": "date_range",
                "start_date": start_d.isoformat(),
                "end_date": end_d.isoformat(),
                "raw": raw_label or f"{start_d.isoformat()} to {end_d.isoformat()}",
            }
        if kind == "last_n_days":
            days_val = raw.get("days")
            try:
                days = int(days_val)
            except (TypeError, ValueError) as exc:
                raise ValidationFailedError(
                    f"Unsupported date filter days value: {days_val!r}."
                ) from exc
            if isinstance(days_val, bool) or not (1 <= days <= 3650):
                raise ValidationFailedError(
                    f"Date filter day count must be between 1 and 3650, got {days_val!r}."
                )
            return {"kind": "last_n_days", "days": days, "raw": raw_label or f"last {days} days"}
        raise ValidationFailedError(f"Unsupported date filter specification: {raw!r}.")

    if not isinstance(raw, str):
        raise ValidationFailedError(f"Unsupported date filter value: {raw!r}.")

    text = _norm_ws(raw).lower()
    if not text:
        raise ValidationFailedError("Date filter cannot be empty.")
    if text in {"today", "daily"}:
        return {"kind": "today", "raw": text}
    if text == "yesterday":
        return {"kind": "yesterday", "raw": "yesterday"}
    if text == "this week":
        return {"kind": "this_week", "raw": "this week"}
    if text == "last month":
        return {"kind": "last_month", "raw": "last month"}
    explicit = _parse_explicit_range_match(raw)
    if explicit is not None:
        return explicit
    m = re.fullmatch(rf"(?:last|past)\s+(-?\d+|{_WORD_NUM_RE})\s+days?", text)
    if m:
        raw_num = m.group(1).lower()
        days = _WORD_NUMBERS[raw_num] if raw_num in _WORD_NUMBERS else int(raw_num)
        if not (1 <= days <= 3650):
            raise ValidationFailedError(
                f"Date filter day count must be between 1 and 3650, got {days}."
            )
        return {"kind": "last_n_days", "days": days, "raw": f"last {days} days"}

    raise ValidationFailedError(
        f"Unsupported date filter '{raw}'. Supported filters: "
        "today, daily, yesterday, this week, last month, last N days, or explicit date range."
    )


def spec_identity(spec: dict[str, Any]) -> tuple[Any, ...]:
    """Canonical comparable key ignoring harmless wording differences (e.g. daily vs today)."""
    kind = spec.get("kind")
    if kind == "last_n_days":
        return (kind, int(spec["days"]))
    if kind == "date_range":
        return (kind, spec["start_date"], spec["end_date"])
    return (kind,)


def extract_date_filter_from_text(text: str | None) -> dict[str, Any] | None:
    """Extract a relative or explicit date filter from natural-language text, failing on conflicts."""
    if not text:
        return None
    explicit = _parse_explicit_range_match(text)
    if explicit is not None:
        return explicit
    matches: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for m in _RELATIVE_IN_TEXT_RE.finditer(text):
        spec = parse_date_filter_spec(m.group(1))
        ident = spec_identity(spec)
        if ident not in seen:
            seen.add(ident)
            matches.append(spec)
    if len(matches) > 1:
        labels = ", ".join(s["raw"] for s in matches)
        raise ValidationFailedError(
            f"Conflicting date filters found in instruction: {labels}."
        )
    return matches[0] if matches else None


def resolve_task_date_filter(
    *,
    instruction: str | None = None,
    intent_params: dict[str, Any] | None = None,
    steps: list[dict[str, Any]] | None = None,
    postconditions: dict[str, Any] | None = None,
) -> dict[str, Any] | None:
    """Collect and verify a single consistent relative date filter across task metadata.

    Raises ValidationFailedError if any explicit filter is unsupported/malformed or if
    two sources disagree.
    """
    found: list[tuple[str, dict[str, Any]]] = []

    if postconditions and postconditions.get("date_filter") is not None:
        found.append(("postconditions.date_filter", parse_date_filter_spec(postconditions["date_filter"])))

    for step in steps or []:
        params = step.get("parameters") or {}
        if not isinstance(params, dict):
            continue
        for key in DATE_FILTER_PARAM_KEYS:
            if params.get(key) not in (None, ""):
                found.append((f"step[{step.get('step_index', '?')}].parameters.{key}", parse_date_filter_spec(params[key])))

    if isinstance(intent_params, dict):
        for key in DATE_FILTER_PARAM_KEYS:
            if intent_params.get(key) not in (None, ""):
                found.append((f"intent.parameters.{key}", parse_date_filter_spec(intent_params[key])))

    instr_spec = extract_date_filter_from_text(instruction)
    if instr_spec is not None:
        found.append(("instruction", instr_spec))

    if not found:
        return None

    first_src, first_spec = found[0]
    first_id = spec_identity(first_spec)
    for src, spec in found[1:]:
        if spec_identity(spec) != first_id:
            raise ValidationFailedError(
                f"Conflicting date filters: {first_src}='{first_spec['raw']}' vs {src}='{spec['raw']}'."
            )
    return first_spec


def resolve_date_bounds(spec: dict[str, Any], *, reference_date: date | None = None) -> tuple[date, date]:
    """Resolve a canonical relative date filter into inclusive (start_date, end_date)."""
    today = reference_date or datetime.now().astimezone().date()
    kind = spec["kind"]
    if kind == "today":
        return today, today
    if kind == "yesterday":
        y = today - timedelta(days=1)
        return y, y
    if kind == "this_week":
        monday = today - timedelta(days=today.weekday())
        return monday, today
    if kind == "last_month":
        first_of_this_month = today.replace(day=1)
        last_of_prev_month = first_of_this_month - timedelta(days=1)
        first_of_prev_month = last_of_prev_month.replace(day=1)
        return first_of_prev_month, last_of_prev_month
    if kind == "date_range":
        return date.fromisoformat(spec["start_date"]), date.fromisoformat(spec["end_date"])
    if kind == "last_n_days":
        days = int(spec["days"])
        return today - timedelta(days=days), today
    raise ValidationFailedError(f"Unsupported date filter kind: {kind!r}.")


def select_date_column(columns: list[str], *, column_hint: str | None = None) -> str:
    """Resolve a single unambiguous record-date column, failing safely if missing or ambiguous."""
    if column_hint:
        hint_clean = column_hint.strip()
        exact = [c for c in columns if c == hint_clean]
        if len(exact) == 1:
            return exact[0]
        ci = [c for c in columns if c.strip().lower() == hint_clean.lower()]
        if len(ci) == 1:
            return ci[0]
        available = ", ".join(columns) or "none"
        raise ValidationFailedError(
            f"Cannot apply date filter: configured date column '{hint_clean}' was not found or is ambiguous. "
            f"Available columns: {available}."
        )

    matches = [
        c
        for c in columns
        if "contacted" not in c.lower()
        and _norm_col(c) in DATE_COLUMN_ALIASES
    ]
    if len(matches) == 1:
        return matches[0]
    available = ", ".join(columns) or "none"
    if not matches:
        raise ValidationFailedError(
            f"Cannot apply date filter: no unambiguous Created/Date column was found. "
            f"Available columns: {available}."
        )
    raise ValidationFailedError(
        f"Cannot apply date filter: multiple competing date columns found ({', '.join(matches)}). "
        f"Specify one date column explicitly."
    )


def parse_row_date(raw_val: Any) -> date | None:
    """Parse a table cell date into a local date; return None for blank/null markers.

    Raises ValidationFailedError for non-blank values that cannot be parsed.
    """
    if raw_val is None:
        return None
    if isinstance(raw_val, datetime):
        return raw_val.astimezone().date() if raw_val.tzinfo else raw_val.date()
    if isinstance(raw_val, date):
        return raw_val
    text = _norm_ws(str(raw_val))
    if text.lower() in _MISSING_MARKERS:
        return None

    for fmt in ("%b %d, %Y", "%B %d, %Y", "%Y-%m-%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%d/%m/%Y"):
        try:
            return datetime.strptime(text, fmt).date()
        except ValueError:
            pass
    try:
        iso_dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return iso_dt.astimezone().date() if iso_dt.tzinfo else iso_dt.date()
    except ValueError as exc:
        raise ValidationFailedError(
            f"Cannot apply date filter: row contains unparseable date value {raw_val!r}."
        ) from exc


def apply_relative_date_filter(
    *,
    columns: list[str],
    rows: list[dict[str, Any]],
    date_filter: Any,
    column_hint: str | None = None,
    reference_date: date | None = None,
    pagination_complete: bool | None = None,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Filter extracted rows by a relative date spec with strict fail-safe verification."""
    spec = parse_date_filter_spec(date_filter)
    if pagination_complete is False:
        raise ValidationFailedError(
            f"Cannot apply date filter '{spec['raw']}': pagination did not complete."
        )

    date_col = select_date_column(columns, column_hint=column_hint)
    today = reference_date or datetime.now().astimezone().date()
    start_date, end_date = resolve_date_bounds(spec, reference_date=today)

    filtered: list[dict[str, Any]] = []
    missing_date_rows = 0
    for row in rows:
        d = parse_row_date(row.get(date_col))
        if d is None:
            missing_date_rows += 1
            continue
        if start_date <= d <= end_date:
            filtered.append(row)

    if missing_date_rows:
        raise ValidationFailedError(
            f"Cannot apply date filter '{spec['raw']}': some rows have missing values in '{date_col}'."
        )

    meta: dict[str, Any] = {
        **spec,
        "column": date_col,
        "start_date": start_date.isoformat(),
        "end_date": end_date.isoformat(),
        "reference_date": today.isoformat(),
        "source_record_count": len(rows),
        "matched_record_count": len(filtered),
        "missing_date_rows": missing_date_rows,
        "date_filter_verified": True,
    }
    return filtered, meta


def is_extraction_action(action_type: Any) -> bool:
    val = action_type.value if hasattr(action_type, "value") else str(action_type)
    return val in _EXTRACTION_ACTIONS
