FROM python:3.12-slim

WORKDIR /app
COPY pipelines/pyproject.toml pipelines/uv.lock pipelines/README.md /app/pipelines/
COPY pipelines/src /app/pipelines/src
RUN pip install --no-cache-dir uv \
    && uv sync --project /app/pipelines --locked --extra embeddings --no-dev

ENTRYPOINT ["uv", "run", "--project", "/app/pipelines", "--locked", "--extra", "embeddings", "evidencegraph-pipeline"]
CMD ["serve-query-embeddings", "--host", "0.0.0.0", "--port", "8081"]
