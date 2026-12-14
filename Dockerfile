FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TSL_DATA_DIR=/app/data \
    TSL_AUTO_LIVE_DB_PATH=/app/data/auto_live.sqlite3 \
    TSL_RESEARCH_DB=/app/data/forecast_monitor.sqlite3 \
    TSL_LIVE_JOURNAL_PATH=/app/data/live_execution.sqlite3

WORKDIR /app
RUN mkdir -p /app/data

# The Blitz build context is the repository root. The application source is in backend/.
COPY backend/requirements.lock ./requirements.lock
COPY backend/requirements-ml.lock ./requirements-ml.lock
COPY backend/requirements-vision.lock ./requirements-vision.lock

RUN pip install --no-cache-dir --require-hashes -r requirements.lock
RUN pip install --no-cache-dir --require-hashes -r requirements-ml.lock
RUN pip install --no-cache-dir --require-hashes -r requirements-vision.lock

COPY backend/ ./

EXPOSE 8000
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]
