"""Decides the order in which providers are tried."""
POLICIES = ("cheapest", "fastest", "quality")
latency: dict[str, float] = {}  # moving average in seconds


def record_latency(name: str, seconds: float):
    latency[name] = 0.8 * latency.get(name, seconds) + 0.2 * seconds


def order(providers, policy: str, model: str | None):
    if model in POLICIES:
        policy = model
    keys = {
        "cheapest": lambda p: p.input_price + p.output_price,
        "fastest": lambda p: latency.get(p.name, 0.0),
        "quality": lambda p: -p.quality,
    }
    ranked = sorted(providers, key=keys[policy])
    # A known model name goes first; unknown names such as "auto" follow the policy
    return sorted(ranked, key=lambda p: p.model != model)
