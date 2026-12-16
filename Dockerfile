FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

RUN apt-get update && apt-get install -y --no-install-recommends \
      build-essential g++ libgomp1 openmpi-bin libopenmpi-dev \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements-prod.txt ./requirements-prod.txt
# This service has CPU inference. Avoid downloading the much larger CUDA wheels.
RUN python -m pip install --upgrade pip \
    && python -m pip install --index-url https://download.pytorch.org/whl/cpu torch torchvision \
    && python -m pip install -r requirements-prod.txt

COPY app ./app
COPY cuda ./cuda
COPY static ./static
COPY data/sources ./data/sources

ENV SDW_ENVIRONMENT=production \
    SDW_DATA_DIR=/var/data \
    SDW_SOURCE_DIR=/app/data/sources \
    SDW_UPLOAD_DIR=/var/data/vault \
    SDW_EVIDENCE_DIR=/var/data/evidence \
    SDW_COOKIE_SECURE=true \
    SDW_DEMO_MODE=false \
    SDW_MPI_RANKS=4 \
    OMPI_ALLOW_RUN_AS_ROOT=1 \
    OMPI_ALLOW_RUN_AS_ROOT_CONFIRM=1 \
    OMPI_MCA_rmaps_base_oversubscribe=1 \
    HF_HOME=/var/data/huggingface

EXPOSE 10000
CMD ["sh", "-c", "exec python -m uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-10000}"]
