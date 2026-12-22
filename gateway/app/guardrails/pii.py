"""Replaces personal data with placeholders before it leaves the gateway."""
import re

PATTERNS = [  # order matters: phone with country code before Aadhaar
    ("EMAIL", re.compile(r"[\w.+-]+@[\w-]+(\.[\w-]+)+")),
    ("PHONE", re.compile(r"\+91[\s-]?[6-9]\d{4}[\s-]?\d{5}(?!\d)")),
    ("AADHAAR", re.compile(r"(?<!\d)\d{4}[\s-]?\d{4}[\s-]?\d{4}(?!\d)")),
    ("PHONE", re.compile(r"(?<!\d)0?[6-9]\d{4}[\s-]?\d{5}(?!\d)")),
    ("PAN", re.compile(r"\b[A-Z]{5}\d{4}[A-Z]\b", re.IGNORECASE)),
]


def redact_text(text: str) -> str:
    for label, pattern in PATTERNS:
        text = pattern.sub(f"[{label}]", text)
    return text


def redact(value):
    """Walks messages, content parts and tool call arguments."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, list):
        return [redact(item) for item in value]
    if isinstance(value, dict):
        skip = ("role", "id", "tool_call_id", "type", "name", "url", "extra_content")
        return {k: v if k in skip else redact(v) for k, v in value.items()}
    return value
