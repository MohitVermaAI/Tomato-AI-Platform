"""Teams, API keys and usage totals."""
import hashlib
import secrets
import time
from sqlalchemy import JSON, ForeignKey, Index, insert, select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from ..core import config

engine_options = {"pool_pre_ping": True}  # reconnect if the database dropped an idle connection
if config.DATABASE_URL.startswith("postgresql"):
    engine_options["connect_args"] = {"statement_cache_size": 0}  # safe behind connection poolers
engine = create_async_engine(config.DATABASE_URL, **engine_options)
Session = async_sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Team(Base):
    __tablename__ = "teams"
    id: Mapped[int] = mapped_column(primary_key=True)
    policy: Mapped[str]
    rpm: Mapped[int | None]
    budget_inr: Mapped[float | None]
    token_budget: Mapped[int | None]
    blocked_topics: Mapped[list] = mapped_column(JSON, default=list)


class ApiKey(Base):
    __tablename__ = "api_keys"
    key_hash: Mapped[str] = mapped_column(primary_key=True)  # raw keys are never stored
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))


class Usage(Base):
    __tablename__ = "usage"
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"), primary_key=True)
    tokens: Mapped[int] = mapped_column(default=0)
    cost_inr: Mapped[float] = mapped_column(default=0.0)


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def create_team(**fields) -> str:
    key = "tk-" + secrets.token_urlsafe(32)
    async with Session() as session, session.begin():
        team = Team(**fields)
        session.add(team)
        await session.flush()
        session.add_all([ApiKey(key_hash=hash_key(key), team_id=team.id), Usage(team_id=team.id)])
    return key


team_cache: dict[str, tuple[float, Team]] = {}  # key hash -> (expires, team)
TEAM_CACHE_SECONDS = 30


async def find_team(key: str) -> Team | None:
    """Teams rarely change, so a valid key is remembered for a short time instead of asking the database."""
    key_hash = hash_key(key)
    cached = team_cache.get(key_hash)
    if cached and cached[0] > time.monotonic():
        return cached[1]
    query = select(Team).join(ApiKey).where(ApiKey.key_hash == key_hash)
    async with Session() as session:
        team = await session.scalar(query)
    if team is not None:  # unknown keys are never cached, so a new key works at once
        if len(team_cache) > 10000:
            team_cache.clear()
        team_cache[key_hash] = (time.monotonic() + TEAM_CACHE_SECONDS, team)
    return team


async def get_usage(team_id: int) -> Usage:
    async with Session() as session:
        return await session.get(Usage, team_id)


async def add_usage(team_id: int, tokens: int, cost_inr: float):
    query = update(Usage).where(Usage.team_id == team_id).values(
        tokens=Usage.tokens + tokens, cost_inr=Usage.cost_inr + cost_inr)
    async with Session() as session, session.begin():
        await session.execute(query)


class Trace(Base):
    __tablename__ = "traces"
    id: Mapped[int] = mapped_column(primary_key=True)
    ts: Mapped[float] = mapped_column(index=True)  # unix time
    team_id: Mapped[int]
    policy: Mapped[str | None]
    model: Mapped[str | None]
    provider: Mapped[str | None]  # "cache" when the cache answered
    status: Mapped[int]
    error_code: Mapped[str | None]
    stream: Mapped[bool]
    cache_hit: Mapped[bool]
    fallback: Mapped[bool]
    tokens: Mapped[int]
    cost_inr: Mapped[float]
    latency_ms: Mapped[float]
    overhead_ms: Mapped[float]


async def insert_traces(rows: list[dict]):
    async with Session() as session, session.begin():
        await session.execute(insert(Trace), rows)
