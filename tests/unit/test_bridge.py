"""The local stdio bridge holds no cluster credentials (AC-007 / T-S0-073).

The bridge forwards stdio MCP clients to the remote server using only the
caller's token. These tests prove it: it refuses to start without a token, it
authenticates with nothing but a bearer token, and its source references no
cluster-credential source at all.
"""

from __future__ import annotations

import contextlib
import json
from collections.abc import AsyncIterator
from pathlib import Path
from types import SimpleNamespace

import pytest
from mcp import ClientSession
from mcp.client._memory import InMemoryTransport
from mcp.types import Tool

from luban_ci_mcp import bridge
from luban_ci_mcp.server import WHOAMI_URI

CLUSTER_CREDENTIAL_MARKERS = (
    "kubeconfig",
    "kubernetes",
    "load_kube_config",
    "load_incluster_config",
)

# The bridge forwards the caller's token and resolves no policy: it must gain no
# policy seam and hold no policy-center credential (FR-S5-051/070, Art. V).
POLICY_SEAM_MARKERS = (
    "policy_center",
    "policy-center",
    "policy_provider",
    "approval_provider",
    "policies",
    "approvals",
)


def test_resolve_token_requires_a_caller_token(monkeypatch) -> None:
    monkeypatch.delenv(bridge.TOKEN_ENV, raising=False)
    with pytest.raises(RuntimeError, match="never reads cluster credentials"):
        bridge.resolve_token()


def test_resolve_token_prefers_an_explicit_token(monkeypatch) -> None:
    monkeypatch.setenv(bridge.TOKEN_ENV, "env-token")
    assert bridge.resolve_token("explicit-token") == "explicit-token"


def test_resolve_token_falls_back_to_the_environment(monkeypatch) -> None:
    monkeypatch.setenv(bridge.TOKEN_ENV, "env-token")
    assert bridge.resolve_token() == "env-token"


def test_bridge_source_references_no_cluster_credential_source() -> None:
    source = Path(bridge.__file__).read_text(encoding="utf-8").lower()
    for marker in CLUSTER_CREDENTIAL_MARKERS:
        assert marker not in source, f"bridge references cluster credentials via {marker!r}"


def test_bridge_source_resolves_no_policy_and_holds_no_policy_center_credential() -> None:
    """FR-S5-051/070: the stdio bridge gains no policy seam and no policy-center
    credential — it forwards the caller's token and resolves no policy."""
    source = Path(bridge.__file__).read_text(encoding="utf-8").lower()
    for marker in POLICY_SEAM_MARKERS:
        assert marker not in source, f"bridge references the policy seam via {marker!r}"


async def test_run_bridge_authenticates_with_only_the_caller_token(
    monkeypatch, settings
) -> None:
    captured: dict = {}

    class _FakeClient:
        async def __aenter__(self) -> "_FakeClient":
            return self

        async def __aexit__(self, *exc: object) -> bool:
            return False

    def _fake_create_client(*, headers=None) -> _FakeClient:
        captured["headers"] = headers
        return _FakeClient()

    class _Stop(Exception):
        pass

    @contextlib.asynccontextmanager
    async def _fake_stream(url: str, *, http_client=None) -> AsyncIterator[object]:
        captured["url"] = url
        raise _Stop
        yield  # pragma: no cover - never reached

    monkeypatch.setattr(bridge, "create_mcp_http_client", _fake_create_client)
    monkeypatch.setattr(bridge, "streamable_http_client", _fake_stream)

    with pytest.raises(_Stop):
        await bridge.run_bridge(settings, token="tok-123", remote_url="https://ci.example/mcp")

    assert captured["headers"] == {"Authorization": "Bearer tok-123"}
    assert captured["url"] == "https://ci.example/mcp"


class _FakeRemoteSession:
    """Stands in for the MCP client session backed by the remote server."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict]] = []

    async def read_resource(self, uri: str) -> SimpleNamespace:
        assert uri == WHOAMI_URI
        return SimpleNamespace(contents=[SimpleNamespace(text='{"subject": "remote-user"}')])

    async def call_tool(self, name: str, arguments: dict) -> SimpleNamespace:
        self.calls.append((name, arguments))
        return SimpleNamespace(
            structured_content=None,
            content=[SimpleNamespace(text=json.dumps({"accepted": True, "operation_id": "op-1"}))],
        )


async def test_bridge_proxies_resources_and_tools_to_the_remote_session() -> None:
    remote = _FakeRemoteSession()
    remote_tool = Tool(
        name="get_operation",
        description="Get an operation",
        input_schema={
            "type": "object",
            "properties": {"operation_id": {"type": "string"}},
            "required": ["operation_id"],
        },
    )
    server = bridge.build_bridge_server(remote, [remote_tool])

    async with InMemoryTransport(server) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            tools = await session.list_tools()
            assert [tool.name for tool in tools.tools] == ["get_operation"]
            assert tools.tools[0].input_schema["required"] == ["operation_id"]

            payload = await session.call_tool("get_operation", {"operation_id": "op-1"})
            assert json.loads(payload.content[0].text) == {
                "accepted": True,
                "operation_id": "op-1",
            }

            whoami = await session.read_resource(WHOAMI_URI)
            assert whoami.contents[0].text == '{"subject": "remote-user"}'

    assert remote.calls == [("get_operation", {"operation_id": "op-1"})]
