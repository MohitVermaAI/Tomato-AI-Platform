"""Settings are read from environment variables. No secrets in code."""
import os

DATABASE_URL = os.getenv("DATABASE_URL", "sqlite+aiosqlite:///./tomato.db")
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
        "input_price": 0.25, "output_price": 1.50, "quality": 2,
    },
}

EMBEDDING_URL = "https://generativelanguage.googleapis.com/v1beta/openai/embeddings"
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "gemini-embedding-001")
CACHE_THRESHOLD = float(os.getenv("CACHE_THRESHOLD", "0.95"))
CACHE_SEMANTIC = os.getenv("CACHE_SEMANTIC", "true").lower() == "true"
CACHE_EMBED_TIMEOUT = float(os.getenv("CACHE_EMBED_TIMEOUT", "1.5"))
CACHE_TTL_SECONDS = int(os.getenv("CACHE_TTL_SECONDS", "3600"))
