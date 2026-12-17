"""Local stdio bridge (FR-S0-041, AC-007).

Forwards stdio MCP clients to the remote server using only the caller's token.
It holds no cluster credentials.
"""

from __future__ import annotations

import inspect
import json
import logging
import os
from typing import Any

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.server.mcpserver import MCPServer
from mcp.shared._httpx_utils import create_mcp_http_client

from . import __version__
from .config import Settings
from .server import WHOAMI_URI

logger = logging.getLogger(__name__)

TOKEN_ENV = "LUBAN_CI_MCP_TOKEN"
REMOTE_URL_ENV = "LUBAN_CI_MCP_REMOTE_URL"


def resolve_token(explicit: str | None = None) -> str:
    token = explicit or os.environ.get(TOKEN_ENV)
    if not token:
        raise RuntimeError(
            f"no caller token provided; pass --token or set {TOKEN_ENV}. "
            "The bridge never reads cluster credentials."
        )
    return token


def _extract(result: Any) -> Any:
    """Reduce a remote CallToolResult to a JSON-serializable value."""
    structured = getattr(result, "structured_content", None)
    if structured is not None:
        return structured
    content = getattr(result, "content", None) or []
    if len(content) == 1:
        text = getattr(content[0], "text", None)
        if text is not None:
            try:
                return json.loads(text)
            except (TypeError, ValueError):
                return text
    return [getattr(block, "text", None) for block in content]


def _proxy_signature(input_schema: dict[str, Any]) -> inspect.Signature:
    """Mirror the remote tool's input schema as the proxy's signature.

    The MCP server derives a tool's input schema from its function signature, so
    reproducing the remote parameters here keeps the bridge transparent (Art. I).
    """
    properties = input_schema.get("properties") or {}
    required = set(input_schema.get("required") or [])
    parameters = [
        inspect.Parameter(
            name,
            inspect.Parameter.KEYWORD_ONLY,
            default=inspect.Parameter.empty if name in required else None,
            annotation=Any,
        )
        for name in properties
    ]
    return inspect.Signature(parameters)


def build_bridge_server(session: ClientSession, tools: list[Any]) -> MCPServer:
    """Build the local stdio server that proxies to ``session``."""
    server = MCPServer(
        name="luban-ci-mcp-bridge",
        version=__version__,
        instructions="Local bridge to the remote luban-ci-mcp server.",
    )

    @server.resource(WHOAMI_URI, name="whoami", mime_type="application/json")
    async def whoami() -> str:
        result = await session.read_resource(WHOAMI_URI)  # type: ignore[arg-type]
        contents = getattr(result, "contents", []) or []
        return contents[0].text if contents else "{}"

    for tool in tools:
        def _make_proxy(remote: Any):
            async def _proxy(**arguments: Any) -> Any:
                result = await session.call_tool(remote.name, arguments)
                return _extract(result)

            _proxy.__name__ = remote.name
            _proxy.__doc__ = remote.description
            _proxy.__signature__ = _proxy_signature(remote.input_schema or {})
            return _proxy

        server.add_tool(_make_proxy(tool), name=tool.name)

    return server


async def run_bridge(settings: Settings, *, token: str, remote_url: str) -> None:
    headers = {"Authorization": f"Bearer {token}"}
    http_client = create_mcp_http_client(headers=headers)
    async with http_client:
        async with streamable_http_client(remote_url, http_client=http_client) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                listed = await session.list_tools()
                server = build_bridge_server(session, listed.tools)
                await server.run_stdio_async()
