FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.8.14 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    LUBAN_CI_MCP_SCHEMA_DIR=/app/shared/contracts/schemas

WORKDIR /app

COPY pyproject.toml uv.lock README.md ./
COPY src ./src
COPY shared ./shared

RUN uv sync --no-dev --frozen

RUN useradd --uid 10001 --no-create-home --shell /usr/sbin/nologin mcp
USER 10001

EXPOSE 8000
ENTRYPOINT ["/app/.venv/bin/luban-ci-mcp-server"]
CMD ["serve", "--transport", "streamable-http", "--host", "0.0.0.0", "--port", "8000"]
