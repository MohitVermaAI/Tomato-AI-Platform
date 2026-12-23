"""Adapts a conversation to the provider that will receive it.

Gemini 3 models reject a tool call in the current turn if it has no thought signature, and a tool call made by
another provider (for example after a fallback from Groq) never has one. Other providers may reject the
extra field Gemini adds. So the gateway adjusts the history per provider.
"""
import json


def strip_signatures(messages: list) -> list:
    """For providers that do not know about signatures: remove Gemini's extra_content."""
    adapted = []
    for message in messages:
        if message.get("role") == "assistant" and message.get("tool_calls"):
            calls = [{k: v for k, v in call.items() if k != "extra_content"} for call in message["tool_calls"]]
            message = {**message, "tool_calls": calls}
        adapted.append(message)
    return adapted


def flatten_unsigned_tool_calls(messages: list) -> list:
    """For Gemini: if the current turn holds tool calls without a signature, write that part of the
    conversation as plain text. Text needs no signature, and the model still sees what happened."""
    users = [i for i, m in enumerate(messages) if m.get("role") == "user"]
    start = (users[-1] + 1) if users else 0
    tail = messages[start:]
    unsigned = any(call.get("extra_content") is None
                   for m in tail if m.get("role") == "assistant" for call in m.get("tool_calls") or [])
    if not unsigned:
        return messages
    names, flat = {}, []
    for message in tail:
        if message.get("role") == "assistant" and message.get("tool_calls"):
            lines = []
            for call in message["tool_calls"]:
                names[call.get("id")] = call["function"]["name"]
                lines.append(f"[Called tool {call['function']['name']} with arguments {call['function'].get('arguments', '{}')}]")
            text = (message.get("content") or "") + "\n" + "\n".join(lines)
            flat.append({"role": "assistant", "content": text.strip()})
        elif message.get("role") == "tool":
            name = names.get(message.get("tool_call_id"), "tool")
            content = message.get("content")
            flat.append({"role": "user", "content": f"[Result of tool {name}]: {content if isinstance(content, str) else json.dumps(content)}"})
        else:
            flat.append(message)
    return messages[:start] + flat


def adapt(messages: list, needs_signatures: bool) -> list:
    return flatten_unsigned_tool_calls(messages) if needs_signatures else strip_signatures(messages)
