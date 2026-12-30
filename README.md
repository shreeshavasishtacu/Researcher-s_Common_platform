# Chanakya Research Commons

A web platform where university members connect, post and discuss research, save
papers to a shared library, and search any topic in one place. Search,
deduplication, recommendations, trend and spam detection, a research assistant
and an analytics dashboard all run inside the application and are evaluated with
numbers against baselines.

## Architecture

Data moves through three zones:

1. **Raw zone (MinIO, bucket `raw`)**: OpenAlex API responses stored unchanged.
2. **Platform zone (PostgreSQL + pgvector)**: clean tables for members, posts,
   papers, saves, events and embeddings, plus duplicate clusters and monitoring flags.
3. **Analytics zone (Parquet + DuckDB)**: a star schema in `data/warehouse`
   queried by the Streamlit dashboard.

Components: Django (web app, F1 to F3), `mining/` (search, dedup,
recommendations, monitoring, assistant), `pipeline/` (ingestion, synthetic
data, warehouse build), `dashboard/` (Streamlit, F9), `eval/` (evaluation scripts,
planted ground truth, relevance labels).

## Setup

Requirements: Docker Desktop, Python 3.12 or newer, a free OpenAlex API key.

1. Copy `.env.example` to `.env` and fill in every value (passwords, the
   OpenAlex key, a Django secret key).
2. Start the services: `docker compose up -d`. On a fresh database the SQL files
   in `db/init` run automatically in order.
3. Create the environment and install packages:
   `python -m venv .venv`, activate it, then `pip install -r requirements.txt`.

## Build the data (in this order)

    python pipeline\ingest_openalex.py       # raw API pages into MinIO
    python pipeline\transform_load.py        # clean, Parquet, load Postgres
    python pipeline\generate_members.py      # 60 synthetic members
    python pipeline\generate_activity.py     # posts, saves, events (seeded)
    python pipeline\plant_ground_truth.py    # duplicates, spam, spikes, answer key
    python pipeline\embed_papers.py          # embeddings with pgvector index
    python mining\dedup.py                   # duplicate clusters
    python mining\monitor.py                 # spam flags and spike alerts
    python pipeline\build_warehouse.py       # Parquet star schema

All generators use fixed random seeds. OpenAlex results change over time, so the
exact papers depend on the day of ingestion.

## Run

    cd app
    python manage.py migrate
    python manage.py runserver               # http://127.0.0.1:8000

    streamlit run dashboard\app.py           # http://localhost:8501

Register an account on the web app. To view flagged accounts, set your role to
`admin` in the `users` table.

## Reproduce every evaluation

| Feature | Command | Result file |
|---|---|---|
| Search (keyword, semantic, hybrid) | `python eval\evaluate_search.py` | `eval/results/search_eval_per_query.csv` |
| Deduplication | `python mining\dedup.py` | printed table |
| Recommendations | `python eval\evaluate_recommend.py` | `eval/results/recommend_eval.csv` |
| Spam and spike detection | `python eval\evaluate_monitor.py` | `eval/results/monitor_eval.csv` |
| Research assistant retrieval | `python eval\evaluate_assistant.py` | `eval/results/assistant_eval.csv` |

Relevance judgements for search are in `eval/relevance_labels.csv`. The planted
duplicates, name variants, spam accounts and topic spikes are recorded in
`eval/ground_truth.json`.

## Settings

`MEMBERS_ONLY` and `ALLOWED_EMAIL_DOMAINS` are optional (see `.env.example`).
`OLLAMA_MODEL` is optional; when empty the assistant answers extractively.