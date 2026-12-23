import os

GATEWAY_URL = os.getenv("GATEWAY_URL", "http://localhost:8000").rstrip("/")
GATEWAY_API_KEY = os.getenv("GATEWAY_API_KEY", "")  # the agent's own team key
PROMPT_NAME = os.getenv("PROMPT_NAME", "refund_agent")
MAX_STEPS = int(os.getenv("MAX_STEPS", "6"))
