FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TSL_DATA_DIR=/app/data \
    TSL_JOURNAL_DB_PATH=/app/data/paper_journal.sqlite3 \
    TSL_AUTO_LIVE_DB_PATH=/app/data/auto_live.sqlite3 \
    TSL_RESEARCH_DB=/app/data/forecast_monitor.sqlite3 \
    TSL_LIVE_JOURNAL_PATH=/app/data/live_execution.sqlite3 \
    TSL_JOURNAL_PERSISTENT=true

WORKDIR /app
RUN mkdir -p /app/data

# The Blitz build context is the repository root. The application source is in backend/.
COPY backend/requirements.txt ./requirements.txt
COPY backend/requirements-ml.txt ./requirements-ml.txt
COPY backend/requirements-vision.txt ./requirements-vision.txt

RUN pip install --no-cache-dir -r requirements.txt
RUN pip install --no-cache-dir "numpy>=1.26,<3"
RUN pip install --no-cache-dir -r requirements-ml.txt
RUN pip install --no-cache-dir --no-deps "opencv-python-headless>=4.10,<5"

COPY backend/ ./

EXPOSE 8000
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]
