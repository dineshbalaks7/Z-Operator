"""Narrow, deterministic normalization of transcript formatting."""
import re

_SPACED_EMAIL = re.compile(r'([A-Za-z0-9._%+-]+)[ \t]*@[ \t]*([A-Za-z0-9.-]+\.[A-Za-z]{2,})')


def normalize_email_spacing(text: str) -> str:
    """Join whitespace around an explicit @; never infer a username or domain."""
    return _SPACED_EMAIL.sub(lambda match: match[1] + '@' + match[2], text)
