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

# Granite family: flowstate_r1 and granite_ttm_r2, one package, Apache-2.0, ~45 MB of weights.
# Best-effort for the same reason as above - a family that will not install must not cost the
# build, and the registry then names the missing piece instead of claiming the engine.
# torch is constrained to the CPU wheel already installed; without the constraint pip resolves
# granite-tsfm's torch floor against PyPI and pulls the CUDA build, which is gigabytes of GPU
# runtime this host can never use.
RUN (printf 'torch==2.5.1\n' > /tmp/torch-constraint.txt \
     && pip install --no-cache-dir -c /tmp/torch-constraint.txt "granite-tsfm" \
     && python -c "from huggingface_hub import snapshot_download; snapshot_download('ibm-granite/granite-timeseries-ttm-r2', local_dir='/app/models/granite-ttm-r2'); snapshot_download('ibm-granite/granite-timeseries-flowstate-r1', local_dir='/app/models/granite-timeseries-flowstate-v1')") \
    || echo "granite layer skipped; those two engines will report themselves unavailable with the reason"

# The extra engine families are added one per build, not in a batch: the 6.1 GB image that
# carried the granite pair and Toto together went Live on the platform on 2026-12-21 and never
# served a request, and the size is the first suspect. Each family gets its own build and its
# own verification, so a failure is attributable. The order, and what each costs, is in
# docs/WHOLE_SYSTEM_2026-12-21_AR.md.
#
# Next up: toto (toto_2_4m + toto_2_22m, package toto-2, Apache-2.0).
# The assembled system runs one cycle an hour by default: 0 turns it off.
ENV TSL_SYSTEM_CYCLE_MINUTES=60

EXPOSE 8000
CMD ["sh", "-c", "uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]
