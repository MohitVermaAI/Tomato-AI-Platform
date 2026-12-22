"""Prompt registry, eval datasets and eval runs."""
import time
from sqlalchemy import JSON, ForeignKey, UniqueConstraint, func, select, update
from sqlalchemy.orm import Mapped, mapped_column
from .store import Base, Session
from ..prompts.render import variables_of


class Prompt(Base):
    __tablename__ = "prompts"
    name: Mapped[str] = mapped_column(primary_key=True)
    active_version: Mapped[int | None]  # promoting a version only changes this number


class PromptVersion(Base):
    __tablename__ = "prompt_versions"
    __table_args__ = (UniqueConstraint("prompt_name", "version"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    prompt_name: Mapped[str] = mapped_column(ForeignKey("prompts.name"))
    version: Mapped[int]
    template: Mapped[str]
    variables: Mapped[list] = mapped_column(JSON)
    created: Mapped[float]


class EvalDataset(Base):
    __tablename__ = "eval_datasets"
    name: Mapped[str] = mapped_column(primary_key=True)
    match: Mapped[str]  # "exact" or "contains"
    cases: Mapped[list] = mapped_column(JSON)  # [{"vars": {...}, "expected": "..."}]


class EvalRun(Base):
    __tablename__ = "eval_runs"
    id: Mapped[int] = mapped_column(primary_key=True)
    status: Mapped[str]  # running, done, failed
    prompt_name: Mapped[str]
    dataset: Mapped[str]
    versions: Mapped[list] = mapped_column(JSON)
    models: Mapped[list] = mapped_column(JSON)
    created: Mapped[float]
    finished: Mapped[float | None]
    results: Mapped[dict | None] = mapped_column(JSON)
    error: Mapped[str | None]


async def create_version(name: str, template: str) -> dict:
    async with Session() as session, session.begin():
        prompt = await session.get(Prompt, name)
        if prompt is None:
            prompt = Prompt(name=name, active_version=None)
            session.add(prompt)
        same = await session.scalar(select(PromptVersion.version).where(
            PromptVersion.prompt_name == name, PromptVersion.template == template))
        if same:  # identical text already exists, so do not create a duplicate version
            return {"name": name, "version": same, "variables": variables_of(template), "created": False}
        last = await session.scalar(select(func.max(PromptVersion.version)).where(PromptVersion.prompt_name == name))
        version = (last or 0) + 1
        session.add(PromptVersion(prompt_name=name, version=version, template=template,
                                  variables=variables_of(template), created=time.time()))
        if prompt.active_version is None:
            prompt.active_version = version  # the first version goes live on its own
    return {"name": name, "version": version, "variables": variables_of(template),
            "created": True}


async def get_version(name: str, version: int | None = None):
    """Returns (version, template). version=None means the active one."""
    async with Session() as session:
        if version is None:
            prompt = await session.get(Prompt, name)
            version = prompt.active_version if prompt else None
        if version is None:
            return None
        row = await session.scalar(select(PromptVersion).where(
            PromptVersion.prompt_name == name, PromptVersion.version == version))
        return (row.version, row.template) if row else None


async def promote(name: str, version: int) -> bool:
    if await get_version(name, version) is None:
        return False
    async with Session() as session, session.begin():
        await session.execute(update(Prompt).where(Prompt.name == name).values(active_version=version))
    return True


async def list_prompts() -> list:
    async with Session() as session:
        prompts = (await session.scalars(select(Prompt))).all()
        versions = (await session.scalars(select(PromptVersion).order_by(PromptVersion.version))).all()
    return [{"name": p.name, "active_version": p.active_version,
             "versions": [{"version": v.version, "variables": v.variables, "template": v.template}
                          for v in versions if v.prompt_name == p.name]} for p in prompts]


async def save_dataset(name: str, match: str, cases: list):
    async with Session() as session, session.begin():
        await session.merge(EvalDataset(name=name, match=match, cases=cases))


async def get_dataset(name: str):
    async with Session() as session:
        return await session.get(EvalDataset, name)


async def create_run(**fields) -> int:
    async with Session() as session, session.begin():
        run = EvalRun(status="running", created=time.time(), finished=None, results=None, error=None, **fields)
        session.add(run)
        await session.flush()
        return run.id


async def finish_run(run_id: int, status: str, results=None, error=None):
    async with Session() as session, session.begin():
        await session.execute(update(EvalRun).where(EvalRun.id == run_id).values(
            status=status, results=results, error=error, finished=time.time()))


async def get_run(run_id: int):
    async with Session() as session:
        return await session.get(EvalRun, run_id)


async def fail_interrupted():
    """Runs that were still going when the server stopped cannot continue."""
    async with Session() as session, session.begin():
        await session.execute(update(EvalRun).where(EvalRun.status == "running").values(
            status="failed", error="Server restarted during the run", finished=time.time()))
