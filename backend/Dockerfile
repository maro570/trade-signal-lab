FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

ENV TSL_DATA_DIR=/app/data \
    HF_HOME=/app/data/hf-cache \
    HF_HUB_CACHE=/app/data/hf-cache/hub \
    HUGGINGFACE_HUB_CACHE=/app/data/hf-cache/hub \
    TSL_FOUNDATION_DEVICE=cpu \
    TSL_JOURNAL_DB_PATH=/app/data/paper_journal.sqlite3 \
    TSL_AUTO_LIVE_DB_PATH=/app/data/auto_live.sqlite3 \
    TSL_AUTO_PAPER_DB_PATH=/app/data/auto_paper.sqlite3 \
    TSL_RESEARCH_DB=/app/data/forecast_monitor.sqlite3 \
    TSL_LIVE_JOURNAL_PATH=/app/data/live_execution.sqlite3 \
    TSL_JOURNAL_PERSISTENT=true

RUN mkdir -p /app/data

COPY requirements.txt ./requirements.txt
COPY requirements-ml.txt ./requirements-ml.txt
COPY requirements-vision.txt ./requirements-vision.txt
# Split large dependency layers to avoid registry upload limits.
RUN pip install --no-cache-dir -r requirements.txt
RUN pip install --no-cache-dir "numpy>=1.26,<3"
RUN pip install --no-cache-dir -r requirements-ml.txt
RUN pip install --no-cache-dir --no-deps "opencv-python-headless>=4.10,<5"
COPY . .

EXPOSE 8000
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]
