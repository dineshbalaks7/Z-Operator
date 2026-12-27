"""Required evidence is inferred independently of model verification rules."""

import re

_ENTITY_RE = r'(?:enquir(?:ies|y)|leads?|customers?|opportunities?|quotations?|records?|rows?)'
_AMOUNT_CRITERION_RE = r'(?:amount|estimated\s+value|value|revenue|total|price|budget)'
_ANY_RANK_CRITERION_RE = re.compile(
    r'\b(?:by\s+(?:amount|estimated\s+value|value|revenue|total|price|budget|date|created|last\s+contacted|name|company|status|priority)|'
    r'with\s+(?:the\s+)?(?:amount|value|estimated\s+value)|'
    r'newest|oldest|most\s+recent|latest|recent|alphabetical(?:ly)?|highest\s+(?:value|amount)|lowest\s+(?:value|amount))\b',
    re.I,
)
_RANK_LIMIT_RE = re.compile(
    r'\b(?:top|bottom|highest|lowest|best|largest|biggest|smallest)\s+(\d+)\b',
    re.I,
)


def current_instruction(instruction):
    return instruction.split('\n\nConversation context:', 1)[0].strip()


def ranking_direction(instruction) -> str:
    text = current_instruction(instruction)
    if re.search(r'\b(bottom|lowest|smallest|asc|ascending)\b', text, re.I):
        return 'asc'
    return 'desc'


def amount_ranking_request(instruction):
    text = current_instruction(instruction)
    if not re.search(rf'\b{_AMOUNT_CRITERION_RE}\b', text, re.I):
        return None
    # Match "top 5 leads by value", "Rank those leads by Value descending and show only the top 5", etc.
    match = _RANK_LIMIT_RE.search(text)
    if match:
        limit = int(match[1])
        if 0 < limit <= 1000:
            return limit
    return None


def ambiguous_ranking_request(instruction) -> tuple[int, str] | None:
    """Detect 'show the top 5 leads' when no ranking criterion was specified."""
    text = current_instruction(instruction)
    if re.search(r'\b(create|add|delete|remove|update|submit|send|convert)\b', text, re.I):
        return None
    limit_match = _RANK_LIMIT_RE.search(text)
    if not limit_match:
        return None
    if _ANY_RANK_CRITERION_RE.search(text):
        return None
    limit = int(limit_match[1])
    if not (0 < limit <= 1000):
        return None
    entity_match = re.search(rf'\b({_ENTITY_RE})\b', text, re.I)
    entity = entity_match[1].lower() if entity_match else 'records'
    return limit, entity


def needs_extraction(instruction, intent):
    if intent in {'extract_data', 'filter_and_extract'}:
        return True
    text = current_instruction(instruction)
    if re.search(r'\b(create|add|delete|remove|update|submit|send|convert)\b', text, re.I):
        return False
    return bool(re.search(r'\b(show|get|list|retrieve|fetch|extract|collect|pull|display|rank)\b', text, re.I)
                and re.search(r'\b(enquiries|inquiries|records|customers|leads|rows|follow[ -]?ups)\b', text, re.I))
