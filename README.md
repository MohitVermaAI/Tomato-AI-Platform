# Tomato AI Platform

## Run
    cp .env.example .env      # keys bharo
    docker compose up --build

## Test (No API keys required)
    cd gateway
    pip install -r requirements.txt
    python -m pytest
