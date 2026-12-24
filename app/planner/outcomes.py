"""Required evidence is inferred independently of model verification rules."""

import re


def current_instruction(instruction):
    return instruction.split('\n\nConversation context:', 1)[0].strip()


def amount_ranking_request(instruction):
    match = re.fullmatch(r'(?:get|show|list|retrieve|fetch)\s+(?:the\s+)?top\s+(\d+)\s+'
                         r'enquir(?:ies|y)\s+by\s+(?:amount|estimated\s+value)[.!?]?',
                         current_instruction(instruction), re.I)
    return int(match[1]) if match and 0 < int(match[1]) <= 1000 else None


def needs_extraction(instruction, intent):
    if intent in {'extract_data', 'filter_and_extract'}:
        return True
    text = current_instruction(instruction)
    if re.search(r'\b(create|add|delete|remove|update|submit|send|convert)\b', text, re.I):
        return False
    return bool(re.search(r'\b(show|get|list|retrieve|fetch|extract|collect|pull|display)\b', text, re.I)
                and re.search(r'\b(enquiries|inquiries|records|customers|leads|rows|follow[ -]?ups)\b', text, re.I))
