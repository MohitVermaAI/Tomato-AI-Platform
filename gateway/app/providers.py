"""Provider = LLM company. Sabka interface same: send(body) -> httpx.Response."""
import json
import httpx
from . import config

client = httpx.AsyncClient(timeout=httpx.Timeout(30.0, connect=5.0))


class Provider:
    def __init__(self, name, url, key, model):
        self.name, self.url, self.key, self.model = name, url, key, model

    async def send(self, body: dict) -> httpx.Response:
        request = client.build_request(
            "POST", self.url,
            json={**body, "model": self.model},
            headers={"Authorization": f"Bearer {self.key}"},
        )
        # stream=True: body turant download nahi hoti, chunk by chunk padh sakte hain
        return await client.send(request, stream=bool(body.get("stream")))


class MockProvider(Provider):
    """Nakli provider: testing aur load test ke liye, quota kharch nahi hota."""
    def __init__(self, name):
        super().__init__(name, "", "", "mock-model")

    async def send(self, body: dict) -> httpx.Response:
        text = f"Hello from {self.name}"
        if body.get("stream"):
            chunk = {"object": "chat.completion.chunk",
                     "choices": [{"index": 0, "delta": {"content": text}}]}
            sse = f"data: {json.dumps(chunk)}\n\ndata: [DONE]\n\n"
            return httpx.Response(200, content=sse.encode())
        return httpx.Response(200, json={
            "object": "chat.completion", "model": self.model,
            "choices": [{"index": 0, "finish_reason": "stop",
                         "message": {"role": "assistant", "content": text}}],
            "usage": {"prompt_tokens": 5, "completion_tokens": 3, "total_tokens": 8},
        })


def load_providers() -> list[Provider]:
    providers = []
    for name in (n.strip() for n in config.PROVIDER_ORDER):
        if name.startswith("mock"):
            providers.append(MockProvider(name))
        elif name in config.REAL_PROVIDERS and config.REAL_PROVIDERS[name]["key"]:
            providers.append(Provider(name, **config.REAL_PROVIDERS[name]))
    return providers
