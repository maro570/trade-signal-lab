FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /opt/tsl-research
RUN groupadd --system research && useradd --system --gid research --home-dir /opt/tsl-research research
COPY research/requirements.txt ./requirements.txt
RUN python -m pip install --upgrade pip && pip install -r requirements.txt
COPY research/ ./research/
COPY backend/strategy_engine.py backend/strategy_config_store.py backend/historical_validation.py backend/timeframe_catalog.py ./backend/
USER research

ENTRYPOINT ["python", "research/run_research_cycle.py"]
