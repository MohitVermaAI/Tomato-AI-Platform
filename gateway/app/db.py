"""Database: teams aur unki API keys."""
import hashlib
import secrets
from sqlalchemy import JSON, ForeignKey, select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column
from . import config

engine = create_async_engine(config.DATABASE_URL)
Session = async_sessionmaker(engine, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


class Team(Base):
    __tablename__ = "teams"
    id: Mapped[int] = mapped_column(primary_key=True)
    rpm: Mapped[int | None]           # requests per minute (Step 3 me lagega)
    budget_inr: Mapped[float | None]  # Step 3 me lagega
    blocked_topics: Mapped[list] = mapped_column(JSON, default=list)  # Step 4


class ApiKey(Base):
    __tablename__ = "api_keys"
    # Asli key kabhi save nahi hoti, sirf uska hash
    key_hash: Mapped[str] = mapped_column(primary_key=True)
    team_id: Mapped[int] = mapped_column(ForeignKey("teams.id"))


def hash_key(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


async def init_db():
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def create_team(rpm, budget_inr, blocked_topics) -> str:
    key = "tk-" + secrets.token_urlsafe(32)
    async with Session() as session, session.begin():
        team = Team(rpm=rpm, budget_inr=budget_inr, blocked_topics=blocked_topics)
        session.add(team)
        await session.flush()  # team.id mil jata hai
        session.add(ApiKey(key_hash=hash_key(key), team_id=team.id))
    return key


async def find_team(key: str) -> Team | None:
    query = select(Team).join(ApiKey).where(ApiKey.key_hash == hash_key(key))
    async with Session() as session:
        return await session.scalar(query)
