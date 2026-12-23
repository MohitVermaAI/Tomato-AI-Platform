"""The agent loop. Every LLM call goes through the Tomato gateway, never to a provider directly."""
import json
from datetime import date
import httpx
from . import config, tools

client = httpx.AsyncClient(timeout=90.0)  # long timeout: the free gateway may need a minute to wake up


class GatewayError(Exception):
    pass


async def gateway_chat(messages: list):
    """Returns (assistant message, provider name)."""
    response = await client.post(
        f"{config.GATEWAY_URL}/v1/chat/completions",
        headers={"Authorization": f"Bearer {config.GATEWAY_API_KEY}"},
        json={"model": "auto", "messages": messages, "tools": tools.SPEC, "temperature": 0, "max_tokens": 1500})
    if response.status_code != 200:
        raise GatewayError(f"Gateway returned {response.status_code}: {response.text[:200]}")
    return response.json()["choices"][0]["message"], response.headers.get("x-tomato-provider")


async def fetch_prompt() -> tuple[str, int]:
    """The live version of the system prompt. Promoting a new version changes the agent with no deploy."""
    response = await client.post(
        f"{config.GATEWAY_URL}/v1/prompts/{config.PROMPT_NAME}/render",
        headers={"Authorization": f"Bearer {config.GATEWAY_API_KEY}"},
        json={"variables": {"today": date.today().isoformat()}})
    if response.status_code != 200:
        raise GatewayError(f"Could not load prompt '{config.PROMPT_NAME}': {response.status_code}. Run scripts/seed_prompt.py")
    data = response.json()
    return data["text"], data["version"]


def hide_private(result: dict) -> dict:
    return {k: ("[hidden]" if k == "customer_phone" else v) for k, v in result.items()}


async def run(message: str, chat=gateway_chat, load_prompt=fetch_prompt) -> dict:
    system, version = await load_prompt()
    messages = [{"role": "system", "content": system}, {"role": "user", "content": message}]
    actions, providers = [], []
    for _ in range(config.MAX_STEPS):
        reply, provider = await chat(messages)
        providers.append(provider)
        calls = reply.get("tool_calls")
        if not calls:
            return {"reply": reply.get("content") or "", "prompt_version": version,
                    "providers": providers, "actions": actions}
        # Keep only the fields the API expects. tool_calls stay exactly as received.
        messages.append({"role": "assistant", "content": reply.get("content"), "tool_calls": calls})
        for call in calls:
            name = call["function"]["name"]
            try:
                arguments = json.loads(call["function"].get("arguments") or "{}")
                result = tools.execute(name, arguments)
            except json.JSONDecodeError:
                arguments, result = {}, {"error": "Arguments were not valid JSON."}
            actions.append({"tool": name, "arguments": arguments, "result": hide_private(result)})
            messages.append({"role": "tool", "tool_call_id": call["id"], "content": json.dumps(result)})
    # The model kept calling tools without finishing: hand over to a human
    ticket = tools.escalate_to_human("Agent did not finish within the step limit. " + message[:200])
    actions.append({"tool": "escalate_to_human", "arguments": {}, "result": ticket})
    return {"reply": "I have passed your case to a human agent who will contact you soon.",
            "prompt_version": version, "providers": providers, "actions": actions}
