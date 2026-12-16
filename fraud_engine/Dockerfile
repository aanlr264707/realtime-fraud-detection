# Scoring API, stream worker, skimmer detector and replay tool share this image.
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1
WORKDIR /app

# CPU-only PyTorch keeps the image ~1 GB smaller than the default CUDA build.
RUN pip install --index-url https://download.pytorch.org/whl/cpu torch
COPY requirements.txt .
RUN pip install -r requirements.txt

COPY pyproject.toml .
COPY fraud_engine/ fraud_engine/
COPY models/ models/
RUN pip install --no-deps . && useradd --create-home --uid 1000 app
USER app

ENV MODEL_DIR=/app/models/fraudnet
EXPOSE 8000
CMD ["uvicorn", "fraud_engine.api:app", "--host", "0.0.0.0", "--port", "8000"]
