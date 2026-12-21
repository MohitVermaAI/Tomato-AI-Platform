"""Saari settings environment variables se aati hain. Code me koi secret nahi."""
import os

GATEWAY_API_KEY = os.getenv("GATEWAY_API_KEY", "dev-key")  # Step 2 me per-team keys
ENABLE_TEST_HOOKS = os.getenv("ENABLE_TEST_HOOKS", "false").lower() == "true"
PROVIDER_ORDER = os.getenv("PROVIDER_ORDER", "groq,gemini").split(",")

REAL_PROVIDERS = {
    "groq": {
        "url": "https://api.groq.com/openai/v1/chat/completions",
        "key": os.getenv("GROQ_API_KEY", ""),
        "model": os.getenv("GROQ_MODEL", "openai/gpt-oss-20b"),
    },
    "gemini": {
        "url": "https://generativelanguage.googleapis.com/v1beta/openai/chat/completions",
        "key": os.getenv("GEMINI_API_KEY", ""),
        "model": os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite"),
    },
}
