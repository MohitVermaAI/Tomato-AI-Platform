# Tomato Refund Agent

Reference app for the Tomato AI gateway. It resolves refund requests with tools on a mock orders database.
It never talks to an LLM provider directly: every call goes to the gateway with the agent's own team key.

## Run
    export GATEWAY_URL=http://localhost:8000
    export GATEWAY_API_KEY=<team key>        # create one with POST /api/eval/team
    python -m uvicorn app.main:app --port 8100

Open http://localhost:8100. The system prompt comes from the gateway's prompt registry (`refund_agent`),
so promoting a new version changes the agent without a deploy. Create it once with `scripts/seed_prompt.py`.

## Design notes
- Business rules (7 day window, refundable reasons, amount limit, no double refund) live in `app/tools.py`,
  not in the prompt, so the model cannot be talked into an illegal refund.
- The loop stops after `MAX_STEPS` and escalates to a human.
- Orders hold a phone number. The gateway redacts it before it reaches the provider.
