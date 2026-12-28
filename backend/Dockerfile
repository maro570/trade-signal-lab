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

# Best-effort ML layer, resolved as one stack. The families do not agree on their own: chronos
# 3.0 needs transformers 5 and torch 2.7 or newer, granite-tsfm 0.3 needs torch 2.10 or newer
# and transformers below 6, so torch 2.11 and transformers 5 satisfy both at once. Installing
# them as separate layers with a torch pin let the second layer upgrade transformers under the
# first, and the live cycle then showed chronos failing to import its own code while granite
# ran - a conflict that no per-engine check could see.
#
# A failure here never fails the build: the registry then names the missing piece instead of
# pretending the engine is present.
RUN (pip install --no-cache-dir --index-url https://download.pytorch.org/whl/cpu "torch==2.11.0" \
     && pip install --no-cache-dir "chronos-forecasting==3.0.0" "granite-tsfm==0.3.12" \
     && python -c "from huggingface_hub import snapshot_download as d; d('amazon/chronos-bolt-tiny', local_dir='/app/models/chronos-bolt-tiny'); d('ibm-granite/granite-timeseries-ttm-r2', local_dir='/app/models/granite-ttm-r2'); d('ibm-granite/granite-timeseries-flowstate-r1', local_dir='/app/models/granite-timeseries-flowstate-v1')") \
    || echo "ML layer skipped; engines will report themselves unavailable with the reason"

# Chronos-2 and Chronos-3-mini are not a new runtime at all: chronos-forecasting 3.0.0, already
# installed for the bolt, ships Chronos2Pipeline and Chronos3Pipeline in the same package. The
# earlier note that they needed their own runtime was wrong, and the only thing missing is the
# weights. Downloads only, so nothing in the working stack can move.
RUN (python -c "from huggingface_hub import snapshot_download as d; d('amazon/chronos-2', local_dir='/app/models/chronos-2'); d('amazon/chronos-3-mini', local_dir='/app/models/chronos-3-mini')") \
    || echo "chronos-2 and chronos-3 checkpoints skipped; those engines will report the reason"

# Toto family: toto_2_4m and toto_2_22m, package toto-2, Apache-2.0. Its own layer, and the
# constraints are read from what is already installed rather than written by hand: the previous
# attempt at a second family upgraded transformers under the first and broke it, and a family
# that can move torch or transformers is a family that can take the running engines down with
# it. If the install or the import check fails, only toto is missing.
RUN (python -c "import torch, transformers; open('/tmp/installed.txt','w').write('torch==' + torch.__version__.split('+')[0] + '\ntransformers==' + transformers.__version__ + '\n')" \
     && pip install --no-cache-dir -c /tmp/installed.txt "toto-2==2.0.0" \
     && python -c "import toto2" \
     && python -c "from huggingface_hub import snapshot_download as d; d('Datadog/Toto-2.0-4m', local_dir='/app/models/toto-2.0-4m'); d('Datadog/Toto-2.0-22m', local_dir='/app/models/toto-2.0-22m')") \
    || echo "toto layer skipped; those two engines will report themselves unavailable with the reason"

# The extra engine families are added one per build, not in a batch: the 6.1 GB image that
# carried the granite pair and Toto together went Live on the platform on 2026-12-21 and never
# served a request, and the size is the first suspect. Each family gets its own build and its
# own verification, so a failure is attributable. The order, and what each costs, is in
# docs/WHOLE_SYSTEM_2026-12-21_AR.md.
#
# The assembled system runs one cycle an hour by default: 0 turns it off.
ENV TSL_SYSTEM_CYCLE_MINUTES=60

EXPOSE 8000
CMD ["sh", "-c", "cd /app && uvicorn main:app --host 0.0.0.0 --port ${PORT:-8000}"]
