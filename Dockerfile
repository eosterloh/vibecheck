# Host image. CI does not build or publish this. Deploy only when you mean to.
FROM python:3.12-slim-bookworm

COPY --from=ghcr.io/astral-sh/uv:0.13.5 /uv /uvx /bin/

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    EVALHOST_HOST=0.0.0.0 \
    PORT=8787 \
    EVALHOST_STATE_DIR=/var/lib/evalhost \
    EVALHOST_WORKER=inline

WORKDIR /app

COPY pyproject.toml uv.lock ./
COPY core core
COPY host host
COPY schemas schemas
COPY demos/rag_app demos/rag_app

RUN uv sync --frozen --no-dev --package evalhost \
    && mkdir -p /var/lib/evalhost

EXPOSE 8787

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import os,urllib.request; urllib.request.urlopen('http://127.0.0.1:'+os.environ.get('PORT','8787')+'/health', timeout=3)"

CMD ["evalhost", "serve", "--host", "0.0.0.0"]
