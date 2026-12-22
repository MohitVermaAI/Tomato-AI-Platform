"""JSON output validation. Works the same way for every provider."""
import json
from jsonschema import ValidationError, SchemaError, validate


def requested_schema(body: dict) -> dict | None:
    fmt = body.get("response_format") or {}
    if fmt.get("type") == "json_schema":
        return (fmt.get("json_schema") or {}).get("schema", {})
    if fmt.get("type") == "json_object":
        return {"type": "object"}
    return None


def instruction(schema: dict) -> dict:
    return {"role": "system", "content":
            "Reply with only JSON that matches this JSON Schema: " + json.dumps(schema)}


def check(content: str, schema: dict) -> tuple[str, str | None]:
    """Returns (cleaned content, problem or None)."""
    text = content.strip().removeprefix("```json").removeprefix("```").removesuffix("```").strip()
    try:
        validate(json.loads(text), schema)
    except (json.JSONDecodeError, ValidationError, SchemaError) as e:
        return text, str(e).split("\n")[0]
    return text, None
