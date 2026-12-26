"""Control plane: teams, keys, limits. Protected by ADMIN_TOKEN."""
from typing import Literal
from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from ..core import config
from ..core.errors import error
from ..db import store
from ..limits import usage
from .admin import authorized, deny

router = APIRouter(prefix="/api/admin")
Topics = list[str]


class TeamIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    policy: Literal["cheapest", "fastest", "quality"] | None = None
    rpm: int | None = Field(default=None, ge=1)
    budget_inr: float | None = Field(default=None, ge=0)
    token_budget: int | None = Field(default=None, ge=0)
    blocked_topics: Topics = Field(default_factory=list, max_length=20)


class TeamChanges(BaseModel):
    """Only the fields that are sent are changed. Sending null removes a limit."""
    name: str | None = Field(default=None, min_length=1, max_length=80)
    policy: Literal["cheapest", "fastest", "quality"] | None = None
    rpm: int | None = Field(default=None, ge=1)
    budget_inr: float | None = Field(default=None, ge=0)
    token_budget: int | None = Field(default=None, ge=0)
    blocked_topics: Topics | None = Field(default=None, max_length=20)


def denied(request: Request):
    return deny(request)


@router.post("/teams", status_code=201)
async def create_team(request: Request, data: TeamIn):
    if not authorized(request):
        return denied(request)
    fields = data.model_dump()
    fields["policy"] = fields["policy"] or config.DEFAULT_POLICY
    fields["blocked_topics"] = [t.strip()[:60] for t in fields["blocked_topics"] if t.strip()]
    key, team_id = await store.create_team(**fields)
    return {"team_id": team_id, "api_key": key, "note": "Copy the key now. It cannot be shown again."}


@router.get("/teams")
async def list_teams(request: Request):
    if not authorized(request):
        return denied(request)
    teams = await store.list_teams()
    for team in teams:
        tokens, cost = await usage.get(team["id"])
        team.update(tokens_used=tokens, spend_inr=round(cost, 6))
    return {"teams": teams}


@router.patch("/teams/{team_id}")
async def change_team(request: Request, team_id: int, data: TeamChanges):
    if not authorized(request):
        return denied(request)
    changes = data.model_dump(exclude_unset=True)
    if "blocked_topics" in changes:
        changes["blocked_topics"] = [t.strip()[:60] for t in (changes["blocked_topics"] or []) if t.strip()]
    if changes.get("name") is None and "name" in changes or changes.get("policy") is None and "policy" in changes:
        return error(400, "name and policy cannot be removed", "invalid_request_error")
    if not await store.update_team(team_id, changes):
        return error(404, "Team not found", "not_found")
    return {"team_id": team_id, "changed": sorted(changes)}


@router.post("/teams/{team_id}/keys", status_code=201)
async def add_key(request: Request, team_id: int):
    if not authorized(request):
        return denied(request)
    key = await store.add_key(team_id)
    if key is None:
        return error(404, "Team not found", "not_found")
    return {"api_key": key, "note": "Copy the key now. It cannot be shown again."}


@router.delete("/keys/{key_id}")
async def revoke_key(request: Request, key_id: str):
    if not authorized(request):
        return denied(request)
    outcome = await store.revoke_key(key_id)
    if outcome != "ok":
        return error(404 if outcome == "not_found" else 400, f"Key {outcome.replace('_', ' ')}", "invalid_request_error")
    return {"revoked": key_id}
