"""Every provider exposes the same interface: send(body) -> httpx.Response."""
import asyncio
import json
import httpx
from ..core import config
from .history import adapt

client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0))


class Provider:
    def __init__(self, name, url, key, model, input_price, output_price, quality, needs_signatures=False):
        self.name, self.url, self.key, self.model = name, url, key, model
        self.needs_signatures = needs_signatures
        self.input_price, self.output_price, self.quality = input_price, output_price, quality

    def cost_inr(self, prompt_tokens: int, completion_tokens: int) -> float:
        usd = prompt_tokens * self.input_price + completion_tokens * self.output_price
        return usd / 1_000_000 * config.USD_TO_INR

    async def send(self, body: dict) -> httpx.Response:
        payload = {**body, "model": self.model, "messages": adapt(body["messages"], self.needs_signatures)}
        if body.get("stream"):  # ask the provider to report token counts
            payload["stream_options"] = {"include_usage": True}
        request = client.build_request("POST", self.url, json=payload,
                                       headers={"Authorization": f"Bearer {self.key}"})
        return await client.send(request, stream=bool(body.get("stream")))


class MockProvider(Provider):
    """Fake provider for tests and load tests."""
    def __init__(self, name):
        super().__init__(name, "", "", "mock-model", 1.0, 1.0, 0)

    async def send(self, body: dict) -> httpx.Response:
        if config.MOCK_DELAY_MS:
            await asyncio.sleep(config.MOCK_DELAY_MS / 1000)
        text = f"Hello from {self.name}"
        usage = {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8}
        if body.get("stream"):
            chunks = [{"choices": [{"index": 0, "delta": {"content": word + " "}}]} for word in text.split()]
            chunks.append({"choices": [], "usage": usage})
            sse = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
            return httpx.Response(200, content=sse.encode())
        message = {"role": "assistant", "content": text}
        return httpx.Response(200, json={
            "object": "chat.completion", "model": self.model, "usage": usage,
            "choices": [{"index": 0, "finish_reason": "stop", "message": message}]})


def load_providers() -> list[Provider]:
    providers = []
    for name in (n.strip() for n in config.PROVIDER_ORDER):
        if name.startswith("mock"):
            providers.append(MockProvider(name))
        elif name in config.REAL_PROVIDERS and config.REAL_PROVIDERS[name]["key"]:
            providers.append(Provider(name, **config.REAL_PROVIDERS[name]))
    return providers
