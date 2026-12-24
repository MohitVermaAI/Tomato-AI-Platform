"""Endpoints used by the automated tests. Enabled with ENABLE_TEST_HOOKS."""
from typing import Literal
from fastapi import APIRouter, Request
from pydantic import BaseModel
from ..core import config
from ..core.errors import error
from ..db import store

router = APIRouter(prefix="/api/eval")


class TeamIn(BaseModel):
    rpm: int | None = None
    budget_inr: float | None = None
    token_budget: int | None = None
    blocked_topics: list[str] = []
    policy: Literal["cheapest", "fastest", "quality"] | None = None


@router.post("/team")
async def create_team(data: TeamIn | None = None):
    if not config.ENABLE_TEST_HOOKS:
        return error(404, "Not found", "not_found")
    fields = (data or TeamIn()).model_dump()
    fields["policy"] = fields["policy"] or config.DEFAULT_POLICY
    key, _ = await store.create_team(**fields)
    return {"api_key": key}


@router.get("/providers")
async def list_providers(request: Request):
    if not config.ENABLE_TEST_HOOKS:
        return error(404, "Not found", "not_found")
    return {"providers": [p.name for p in request.app.state.providers]}
