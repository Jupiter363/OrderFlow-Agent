FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim
WORKDIR /app
ENV ORDERFLOW_DATA_DIR=/var/lib/orderflow
COPY pyproject.toml uv.lock README.md LICENSE ./
COPY orderflow ./orderflow
RUN uv sync --locked --no-dev --no-editable
EXPOSE 8100
CMD ["/app/.venv/bin/uvicorn", "orderflow.api:app", "--host", "0.0.0.0", "--port", "8100"]
