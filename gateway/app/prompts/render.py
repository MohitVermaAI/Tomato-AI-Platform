"""Prompt templates use {{variable}} placeholders."""
import re

PLACEHOLDER = re.compile(r"\{\{\s*(\w+)\s*\}\}")


def variables_of(template: str) -> list[str]:
    return sorted(set(PLACEHOLDER.findall(template)))


def render(template: str, values: dict) -> str:
    missing = [v for v in variables_of(template) if v not in values]
    if missing:
        raise ValueError("Missing variables: " + ", ".join(missing))
    # One pass only, so a value that contains {{x}} is never expanded again
    return PLACEHOLDER.sub(lambda m: str(values[m.group(1)]), template)
