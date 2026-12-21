FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

ENV TSL_DATA_DIR=/app/data \
    TSL_AUTO_LIVE_DB_PATH=/app/data/auto_live.sqlite3 \
    TSL_RESEARCH_DB=/app/data/forecast_monitor.sqlite3 \
    TSL_LIVE_JOURNAL_PATH=/app/data/live_execution.sqlite3

RUN mkdir -p /app/data

COPY requirements.lock ./requirements.lock
COPY requirements-ml.lock ./requirements-ml.lock
COPY requirements-vision.txt ./requirements-vision.txt
COPY requirements-vision.lock ./requirements-vision.lock
# Keep the locked base, research and vision dependency layers separate for smaller image uploads.
RUN pip install --no-cache-dir --require-hashes -r requirements.lock
RUN pip install --no-cache-dir --require-hashes -r requirements-ml.lock
RUN pip install --no-cache-dir --require-hashes -r requirements-vision.lock
COPY . .

# Best-effort ML layer: the smallest approved engine, installed so that /system reports at
# least one engine that genuinely runs on this host. A failure here never fails the build -
# the registry then names the missing piece instead of pretending the engine is present, and
# that is a better outcome than an image that will not build. Weights land under /app/models,
# which the registry reads after the data volume.
RUN (pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu "torch==2.5.1" \
     && pip install --no-cache-dir "chronos-forecasting" \
     && python -c "from huggingface_hub import snapshot_download; snapshot_download('amazon/chronos-bolt-tiny', local_dir='/app/models/chronos-bolt-tiny')") \
    || echo "ML layer skipped; engines will report themselves unavailable with the reason"

# More approved engines, in value order. Each block is best-effort and guarded: a package that
# will not install, or weights that will not download, leave the build green and leave that
# engine reporting itself unavailable with the reason. Largest value first, not largest size:
# the granite pair is a different model family from chronos (state space, not attention), and
# Toto is a decoder trained on a different corpus. Together they add roughly 300 MB of weights
# plus their packages, which keeps the image inside the 15 GB disk with room to spare.
RUN (pip install --no-cache-dir "granite-tsfm" \
     && python -c "from huggingface_hub import snapshot_download as s; s('ibm-granite/granite-timeseries-flowstate-r1', local_dir='/app/models/granite-timeseries-flowstate-v1'); s('ibm-granite/granite-timeseries-ttm-r2', local_dir='/app/models/granite-ttm-r2')") \
    || echo "granite engines skipped; they will report the missing piece"
RUN (pip install --no-cache-dir "toto-2" \
     && python -c "from huggingface_hub import snapshot_download as s; s('Datadog/Toto-2.0-22m', local_dir='/app/models/toto-2.0-22m'); s('Datadog/Toto-2.0-4m', local_dir='/app/models/toto-2.0-4m')") \
    || echo "toto engines skipped; they will report the missing piece"

# The assembled system runs one cycle an hour by default: 0 turns it off.
ENV TSL_SYSTEM_CYCLE_MINUTES=60

EXPOSE 8000
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]
