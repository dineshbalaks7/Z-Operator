"""Deterministic ranking of extracted records using observed numeric columns."""

import re
from decimal import Decimal, InvalidOperation

from app.core.exceptions import ValidationFailedError


def amount_value(value):
    text = re.sub(r'(?i)\b(?:inr|rs\.?|usd)\s*', '', str(value)).strip()
    text = text.replace('₹', '').replace('$', '').replace(',', '').strip()
    match = re.fullmatch(r'(-?\d+(?:\.\d+)?)\s*(k|l|lac|lakh|lakhs|cr|crore|crores|m)?', text, re.I)
    if not match:
        raise ValidationFailedError('Cannot rank the results: an amount is missing or is not a supported numeric value.')
    scale = {'k': 1000, 'l': 100000, 'lac': 100000, 'lakh': 100000, 'lakhs': 100000,
             'cr': 10000000, 'crore': 10000000, 'crores': 10000000, 'm': 1000000}
    try:
        return Decimal(match[1]) * scale.get((match[2] or '').lower(), 1)
    except InvalidOperation as exc:
        raise ValidationFailedError('Cannot rank the results: an amount is not numeric.') from exc


def rank_amount_rows(columns, rows, limit, *, reverse=True):
    aliases = {'amount', 'amount inr', 'value', 'estimated value', 'estimated value inr', 'value inr', 'estimated amount'}
    # Extraction adds _2, _3, ... to duplicate headers. These still represent
    # competing amount columns and must not silently select the first one.
    matches = [col for col in columns if re.sub(r'[^a-z0-9]+', ' ', re.sub(r'_\d+$', '', col.lower())).strip() in aliases]
    if len(matches) != 1:
        available = ', '.join(columns) or 'none'
        raise ValidationFailedError('Cannot rank records by amount: the table must expose one Amount or Estimated Value column (VALUE is also supported). '
                                    f'Available columns: {available}.')
    column = matches[0]
    ranked = sorted(rows, key=lambda row: amount_value(row.get(column, '')), reverse=reverse)
    order = 'desc' if reverse else 'asc'
    return ranked[:limit], {'sort_column': column, 'sort_order': order, 'limit': limit,
                           'source_record_count': len(rows), 'ranking_verified': True}
