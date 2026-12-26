"""Settings are read from environment variables. No secrets in code."""
import os
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit



def normalize_database_url(url: str) -> str:
    """Accepts the URL as hosting providers give it and adapts it for SQLAlchemy and asyncpg."""
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            url = "postgresql+asyncpg://" + url[len(prefix):]
    if not url.startswith("postgresql+asyncpg://"):
        return url  # leave SQLite and anything else untouched
    parts = urlsplit(url)
    query = []
    for key, value in parse_qsl(parts.query):
        if key == "sslmode":  # libpq name, asyncpg calls it "ssl"
            key = "ssl"
        if key != "channel_binding":  # not supported by asyncpg
            query.append((key, value))
    return urlunsplit(parts._replace(query=urlencode(query)))


DATABASE_URL = normalize_database_url(os.getenv("DATABASE_URL", "sqlite+aiosqlite:///./tomato.db"))
ENABLE_TEST_HOOKS = os.getenv("ENABLE_TEST_HOOKS", "false").lower() == "true"
PROVIDER_ORDER = os.getenv("PROVIDER_ORDER", "groq,gemini").split(",")
DEFAULT_POLICY = os.getenv("DEFAULT_POLICY", "cheapest")
USD_TO_INR = float(os.getenv("USD_TO_INR", "90"))

# Prices are USD per 1M tokens. They are estimates: verify on each provider's pricing page.
REAL_PROVIDERS = {
    "groq": {
        "url": "https://api.groq.com/openai/v1/chat/completions",
        "key": os.getenv("GROQ_API_KEY", ""),
        "model": os.getenv("GROQ_MODEL", "openai/gpt-oss-20b"),
        "input_price": 0.075, "output_price": 0.30, "quality": 1,
    },
    "gemini": {
        "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "key": os.getenv("GEMINI_API_KEY", ""),
        "model": os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
        "input_price": 0.25, "output_price": 1.50, "quality": 2, "needs_signatures": True,
    },
}

EMBEDDING_URL = "https://generativelanguage.googleapis.com/v1beta/openai/embeddings"
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "gemini-embedding-001")
CACHE_THRESHOLD = float(os.getenv("CACHE_THRESHOLD", "0.95"))
CACHE_SEMANTIC = os.getenv("CACHE_SEMANTIC", "true").lower() == "true"
CACHE_EMBED_TIMEOUT = float(os.getenv("CACHE_EMBED_TIMEOUT", "1.5"))
CACHE_TTL_SECONDS = int(os.getenv("CACHE_TTL_SECONDS", "3600"))

MOCK_DELAY_MS = float(os.getenv("MOCK_DELAY_MS", "0"))  # makes the mock provider as slow as a real one
MCP_TOKEN = os.getenv("MCP_TOKEN", "")  # read-only token that is only accepted on /mcp
VIEWER_TOKEN = os.getenv("VIEWER_TOKEN", "")  # read-only login for the dashboard and admin pages, safe to share
AGENT_URL = os.getenv("AGENT_URL", "https://tomato-refund-agent.onrender.com")
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "")  # protects /api/admin/*; empty means disabled

# Minimum seconds between two eval calls to the same provider (free tiers allow few requests per minute)
EVAL_CALL_INTERVAL = float(os.getenv("EVAL_CALL_INTERVAL", "4"))
