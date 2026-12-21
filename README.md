# Tomato AI Platform

## Run
    cp .env.example .env      # keys bharo
    docker compose up --build

## Test (API keys ki zarurat nahi)
    cd gateway
    pip install -r requirements.txt
    python -m pytest
