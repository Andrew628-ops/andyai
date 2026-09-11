FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app
COPY backend/requirements.txt backend/requirements.txt
RUN python -m pip install --no-cache-dir -r backend/requirements.txt

RUN groupadd --gid 10001 andyai \
    && useradd --uid 10001 --gid andyai --no-create-home andyai \
    && mkdir -p /app/backend/data \
    && chown andyai:andyai /app/backend/data

COPY backend/app backend/app
COPY backend/run.py backend/healthcheck.py backend/
USER andyai

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=10s --start-period=30s --retries=3 \
    CMD ["python", "backend/healthcheck.py"]
CMD ["python", "backend/run.py"]
