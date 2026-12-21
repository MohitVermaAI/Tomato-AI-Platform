"""Budget check with reservations, so parallel requests cannot all slip through."""
from collections import defaultdict
from ..db import store

reserved_inr: dict[int, float] = defaultdict(float)
reserved_tokens: dict[int, int] = defaultdict(int)


async def reserve(team, tokens: int, cost: float) -> bool:
    used = await store.get_usage(team.id)
    # No await below this line, so check and reserve happen together
    if team.budget_inr is not None and used.cost_inr + reserved_inr[team.id] >= team.budget_inr:
        return False
    if team.token_budget is not None and used.tokens + reserved_tokens[team.id] >= team.token_budget:
        return False
    reserved_inr[team.id] += cost
    reserved_tokens[team.id] += tokens
    return True


async def settle(team_id: int, held_tokens: int, held_cost: float, tokens: int, cost: float):
    try:
        if tokens:
            await store.add_usage(team_id, tokens, cost)
    finally:
        reserved_inr[team_id] -= held_cost
        reserved_tokens[team_id] -= held_tokens
