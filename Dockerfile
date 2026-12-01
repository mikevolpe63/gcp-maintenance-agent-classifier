FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /build

RUN apt-get update && apt-get install -y --no-install-recommends build-essential \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md ./
COPY src ./src

RUN python -m venv /opt/venv \
    && /opt/venv/bin/pip install --upgrade pip \
    && /opt/venv/bin/pip install ".[postgres]"

FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/opt/venv/bin:$PATH" \
    PORT=8080

RUN groupadd --system --gid 10001 agentuser \
    && useradd --system --uid 10001 --gid agentuser --home /app --shell /sbin/nologin agentuser

WORKDIR /app

COPY --from=builder /opt/venv /opt/venv
COPY --chown=agentuser:agentuser src ./src

USER agentuser

EXPOSE 8080

# Runs the ADK API server for Cloud Run or Vertex AI Agent Engine (BYOC)
CMD ["sh", "-c", "adk api_server --host 0.0.0.0 --port ${PORT} src"]
