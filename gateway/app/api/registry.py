"""Prompt registry and eval endpoints."""
from typing import Literal
from fastapi import APIRouter, Request
from pydantic import BaseModel, Field
from ..core.errors import error
from ..db import registry, store
from ..evals import runner
from ..prompts.render import render
from .admin import authorized, deny
from .chat import bearer

router = APIRouter()
NAME = r"^[a-z0-9_-]{1,64}$"


class PromptIn(BaseModel):
    name: str = Field(pattern=NAME)
    template: str = Field(min_length=1, max_length=20000)


class DatasetIn(BaseModel):
    name: str = Field(pattern=NAME)
    match: Literal["exact", "contains"] = "exact"
    cases: list[dict] = Field(min_length=1, max_length=200)


class EvalIn(BaseModel):
    prompt: str
    versions: list[int] = Field(min_length=1, max_length=5)
    models: list[str] = Field(min_length=1, max_length=5)  # provider names or model names
    dataset: str


class PromoteIn(BaseModel):
    version: int


class RenderIn(BaseModel):
    variables: dict = {}
    version: int | None = None


def denied(request: Request):
    return deny(request)


@router.post("/api/admin/prompts")
async def add_version(request: Request, data: PromptIn):
    if not authorized(request):
        return denied(request)
    return await registry.create_version(data.name, data.template)


@router.get("/api/admin/prompts")
async def prompts(request: Request):
    if not authorized(request):
        return denied(request)
    return {"prompts": await registry.list_prompts()}


@router.post("/api/admin/prompts/{name}/promote")
async def promote(request: Request, name: str, data: PromoteIn):
    if not authorized(request):
        return denied(request)
    if not await registry.promote(name, data.version):
        return error(404, "Prompt or version not found", "not_found")
    return {"name": name, "active_version": data.version}


@router.post("/api/admin/datasets")
async def add_dataset(request: Request, data: DatasetIn):
    if not authorized(request):
        return denied(request)
    for case in data.cases:
        if not isinstance(case.get("vars"), dict) or not isinstance(case.get("expected"), str):
            return error(400, 'Each case needs "vars" (an object) and "expected" (a string)', "invalid_request_error")
    await registry.save_dataset(data.name, data.match, data.cases)
    return {"name": data.name, "cases": len(data.cases)}


@router.post("/api/admin/evals")
async def start_eval(request: Request, data: EvalIn):
    if not authorized(request):
        return denied(request)
    dataset = await registry.get_dataset(data.dataset)
    if dataset is None:
        return error(404, "Dataset not found", "not_found")
    available = request.app.state.providers
    chosen = [p for p in available if p.name in data.models or p.model in data.models]
    if len(chosen) != len(set(data.models)):
        return error(400, "Unknown model. Use a provider name or model name from /health", "invalid_request_error")
    for version in data.versions:
        found = await registry.get_version(data.prompt, version)
        if found is None:
            return error(404, f"Version {version} not found", "not_found")
        try:
            [render(found[1], case["vars"]) for case in dataset.cases]
        except ValueError as problem:
            return error(400, f"Version {version}: {problem}", "invalid_request_error")
    if len(data.versions) * len(chosen) * len(dataset.cases) > runner.MAX_CALLS:
        return error(400, f"A run may make at most {runner.MAX_CALLS} model calls", "invalid_request_error")
    run_id = await registry.create_run(prompt_name=data.prompt, dataset=data.dataset,
                                       versions=data.versions, models=[p.name for p in chosen])
    runner.start(run_id, data.prompt, data.versions, chosen, dataset)
    return {"run_id": run_id, "status": "running"}


@router.get("/api/admin/evals/{run_id}")
async def eval_result(request: Request, run_id: int):
    if not authorized(request):
        return denied(request)
    run = await registry.get_run(run_id)
    if run is None:
        return error(404, "Run not found", "not_found")
    return {c.name: getattr(run, c.name) for c in run.__table__.columns}


@router.post("/v1/prompts/{name}/render")
async def render_prompt(request: Request, name: str, data: RenderIn):
    """Used by applications: always returns the version that is live right now."""
    if await store.find_team(bearer(request)) is None:
        return error(401, "Invalid API key", "authentication_error")
    found = await registry.get_version(name, data.version)
    if found is None:
        return error(404, "Prompt not found", "not_found")
    try:
        return {"name": name, "version": found[0], "text": render(found[1], data.variables)}
    except ValueError as problem:
        return error(400, str(problem), "invalid_request_error")
