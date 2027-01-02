"""Integration tests over both MCP transports (AC-002 … AC-005 / T-S0-071).

One server object is exercised over the in-memory transport and over Streamable
HTTP, so both paths share a single catalog, backend, audit stream and tracer.
That is what proves Art. I — one governed surface — rather than two
configurations that merely happen to agree.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import socket
from collections.abc import AsyncIterator

import httpx
import uvicorn
from mcp import ClientSession
from mcp.client._memory import InMemoryTransport
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client

from luban_ci_mcp.config import Settings
from luban_ci_mcp.contracts import OperationError, Target
from luban_ci_mcp.operations import MockOperationBackend
from luban_ci_mcp.policies import LocalConfigPolicy
from luban_ci_mcp.server import WHOAMI_URI, build_server


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@contextlib.asynccontextmanager
async def _http_endpoint(server, *, path: str = "/mcp") -> AsyncIterator[str]:
    """Serve ``server`` over Streamable HTTP on an ephemeral loopback port."""
    app = server.streamable_http_app(streamable_http_path=path)
    port = _free_port()
    running = uvicorn.Server(
        uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning")
    )
    task = asyncio.create_task(running.serve())
    try:
        for _ in range(400):
            if running.started:
                break
            await asyncio.sleep(0.025)
        else:  # pragma: no cover - startup failure
            raise RuntimeError("streamable-http server did not start")
        yield f"http://127.0.0.1:{port}{path}"
    finally:
        running.should_exit = True
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(task, timeout=10)


@contextlib.asynccontextmanager
async def _in_memory_session(server) -> AsyncIterator[ClientSession]:
    async with InMemoryTransport(server) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session


@contextlib.asynccontextmanager
async def _http_session(url: str) -> AsyncIterator[ClientSession]:
    async with create_mcp_http_client() as http_client:
        async with streamable_http_client(url, http_client=http_client) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield session


async def _whoami(session: ClientSession) -> dict:
    result = await session.read_resource(WHOAMI_URI)
    return json.loads(result.contents[0].text)


async def _get_operation(session: ClientSession, operation_id: str) -> dict:
    result = await session.call_tool("get_operation", {"operation_id": operation_id})
    return json.loads(result.content[0].text)


async def _call_tool(session: ClientSession, name: str, arguments: dict) -> dict:
    result = await session.call_tool(name, arguments)
    return json.loads(result.content[0].text)


def _events(stream: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line]


async def test_whoami_is_identical_over_both_transports(make_runtime, settings: Settings) -> None:
    """AC-002 (identity resolves) and AC-003 (same context over both transports)."""
    server = build_server(settings, runtime=make_runtime())

    async with _in_memory_session(server) as session:
        over_in_memory = await _whoami(session)

    async with _http_endpoint(server) as url:
        async with _http_session(url) as session:
            over_http = await _whoami(session)

    assert over_in_memory == over_http
    assert over_in_memory["subject"] == "local-dev"
    assert over_in_memory["kind"] == "service"
    assert over_in_memory["tenant_grants"] == ["demo"]
    assert over_in_memory["environments"] == ["snd"]
    assert over_in_memory["clusters"] == ["snd"]


async def test_get_operation_phase_transitions_are_observable(
    make_runtime, settings: Settings, validate, schemas: dict[str, dict]
) -> None:
    """AC-004: get_operation returns a schema-valid Operation whose phase advances."""
    backend = MockOperationBackend()
    operation = await backend.submit(
        tool="provision_app",
        target=Target(project="demo", environment="snd", cluster="snd"),
        steps=["prepare", "apply", "verify"],
    )
    server = build_server(settings, runtime=make_runtime(backend=backend))
    schema = schemas["operation.schema.json"]

    async with _http_endpoint(server) as url:
        async with _in_memory_session(server) as session:
            submitted = await _get_operation(session, operation.operation_id)
        assert submitted["accepted"] is True
        assert submitted["result"]["phase"] == "submitted"
        validate(submitted["result"], schema)

        backend.advance(operation.operation_id, "running", step_phase="running")
        async with _http_session(url) as session:
            running = await _get_operation(session, operation.operation_id)
        assert running["result"]["phase"] == "running"

        backend.advance(
            operation.operation_id,
            "partial",
            step_phase="succeeded",
            error=OperationError(code="verify-failed", message="1 of 3 steps failed"),
            result={"created": 2},
        )
        async with _http_session(url) as session:
            partial = await _get_operation(session, operation.operation_id)

    assert partial["result"]["phase"] == "partial"
    assert partial["result"]["error"]["code"] == "verify-failed"
    assert partial["result"]["result"] == {"created": 2}
    validate(partial["result"], schema)


async def test_every_invocation_is_audited_and_traced_once(
    make_runtime, settings: Settings, tracer_and_exporter
) -> None:
    """AC-005: exactly one audit event and one span per invocation, correlated."""
    tracer, exporter = tracer_and_exporter
    stream = io.StringIO()
    backend = MockOperationBackend()
    operation = await backend.submit(
        tool="provision_app",
        target=Target(project="demo", environment="snd", cluster="snd"),
        steps=["prepare"],
    )
    runtime = make_runtime(backend=backend, stream=stream, tracer=tracer)
    server = build_server(settings, runtime=runtime)

    async with _in_memory_session(server) as session:
        await _whoami(session)
        await _get_operation(session, operation.operation_id)

    async with _http_endpoint(server) as url:
        async with _http_session(url) as session:
            await _whoami(session)

    events = _events(stream)
    spans = exporter.get_finished_spans()

    assert len(events) == 3
    assert len(spans) == 3
    assert {event["trace_id"] for event in events} == {
        format(span.get_span_context().trace_id, "032x") for span in spans
    }
    assert sorted(event["tool"] for event in events) == ["get_operation", "whoami", "whoami"]
    assert sorted(span.name for span in spans) == [
        "mcp/get_operation",
        "mcp/whoami",
        "mcp/whoami",
    ]
    assert all(event["result_status"] == "succeeded" for event in events)


async def test_unauthenticated_http_call_is_rejected() -> None:
    """AC-002: with authentication enabled, a token-less call is rejected."""
    auth_settings = Settings(
        audit_sink="none",
        oidc_issuer="https://idp.example/realms/snd",
        oidc_jwks_url="https://idp.example/realms/snd/protocol/openid-connect/certs",
        oidc_audience="luban-ci-mcp",
    )
    server = build_server(auth_settings)

    async with _http_endpoint(server) as url:
        async with httpx.AsyncClient() as client:
            response = await client.post(
                url,
                json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
                headers={
                    "accept": "application/json, text/event-stream",
                    "content-type": "application/json",
                },
            )

    assert response.status_code == 401
    assert "www-authenticate" in response.headers


async def test_registration_descriptor_is_served_and_validates(
    make_runtime, settings: Settings, validate, schemas: dict[str, dict]
) -> None:
    """T-S5-010/011: the broker reads a schema-valid descriptor from the HTTP app.

    The descriptor is published on the same Streamable HTTP app the broker fronts
    as a standard MCP upstream — there is no second protocol to speak.
    """
    server = build_server(settings, runtime=make_runtime())

    async with _http_endpoint(server) as url:
        base = url.removesuffix("/mcp")
        async with httpx.AsyncClient() as client:
            response = await client.get(f"{base}/descriptor")

    assert response.status_code == 200
    descriptor = response.json()
    validate(descriptor, schemas["registration-descriptor.schema.json"])
    assert descriptor["transport"]["type"] == "streamable-http"


async def test_read_is_identical_over_both_transports(
    make_runtime, settings: Settings, validate, schemas: dict[str, dict], fake_platform
) -> None:
    """AC-S1-006: a read returns identical, schema-valid results on both transports."""
    platform = fake_platform(
        appprojects={
            "argocd": [{"metadata": {"name": "snd-demo"}}, {"metadata": {"name": "snd-other"}}]
        }
    )
    server = build_server(settings, runtime=make_runtime(platform=platform))

    async with _in_memory_session(server) as session:
        over_in_memory = await _call_tool(session, "list_tenants", {})

    async with _http_endpoint(server) as url:
        async with _http_session(url) as session:
            over_http = await _call_tool(session, "list_tenants", {})

    assert over_in_memory == over_http
    assert over_in_memory["accepted"] is True
    assert [item["project"] for item in over_in_memory["result"]["items"]] == ["demo"]
    validate(over_in_memory["result"], schemas["tenant.schema.json"])


async def test_read_emits_exactly_one_audit_event_and_one_span(
    make_runtime, settings: Settings, tracer_and_exporter, fake_platform
) -> None:
    """AC-S1-004: every read is audited and traced once, correlated by trace_id."""
    tracer, exporter = tracer_and_exporter
    stream = io.StringIO()
    platform = fake_platform(
        workflows={
            "ci-demo": [
                {"metadata": {"name": "demo-run-1", "labels": {}}, "status": {"phase": "Succeeded"}}
            ]
        }
    )
    runtime = make_runtime(platform=platform, stream=stream, tracer=tracer)
    server = build_server(settings, runtime=runtime)

    async with _in_memory_session(server) as session:
        await _call_tool(session, "list_workflow_runs", {})

    events = _events(stream)
    spans = exporter.get_finished_spans()

    assert len(events) == 1
    assert len(spans) == 1
    assert events[0]["tool"] == "list_workflow_runs"
    assert events[0]["risk_tier"] == "read_only"
    assert events[0]["result_status"] == "succeeded"
    assert spans[0].name == "mcp/list_workflow_runs"
    assert {event["trace_id"] for event in events} == {
        format(span.get_span_context().trace_id, "032x") for span in spans
    }


async def test_write_plan_is_identical_over_both_transports(
    make_runtime, settings: Settings, validate, schemas: dict[str, dict], fake_platform
) -> None:
    """AC-S2-010: the plan/apply surface is identical on both transports."""
    server = build_server(settings, runtime=make_runtime(platform=fake_platform()))

    async with _in_memory_session(server) as session:
        plan_memory = await _call_tool(session, "render_plan", {"tool": "setup_project", "project": "demo"})
        dry_memory = await _call_tool(session, "setup_project", {"project": "demo", "dry_run": True})

    async with _http_endpoint(server) as url:
        async with _http_session(url) as session:
            plan_http = await _call_tool(session, "render_plan", {"tool": "setup_project", "project": "demo"})
            dry_http = await _call_tool(session, "setup_project", {"project": "demo", "dry_run": True})

    assert plan_memory == plan_http
    assert dry_memory == dry_http
    assert dry_memory["result"] == plan_memory["result"]
    validate(plan_memory["result"], schemas["render-plan.schema.json"])


async def test_submit_over_http_returns_a_schema_valid_operation(
    make_runtime, settings: Settings, validate, schemas: dict[str, dict], bootstrapped_platform
) -> None:
    """AC-S2-001/009: a submitted plan returns an Operation that validates."""
    server = build_server(settings, runtime=make_runtime(platform=bootstrapped_platform()))

    async with _http_endpoint(server) as url:
        async with _http_session(url) as session:
            result = await _call_tool(session, "setup_project", {"project": "demo"})

    assert result["accepted"] is True
    assert result["result"]["phase"] == "submitted"
    validate(result["result"], schemas["operation.schema.json"])


async def test_a_policy_denial_is_enforced_identically_over_both_transports(
    make_runtime, settings: Settings, fake_platform
) -> None:
    """FR-S5-013/050, AC-S5-006: reaching the server directly (no broker) is
    equally governed — a policy denial is enforced identically over both
    transports and nothing is submitted."""
    platform = fake_platform()
    policy = LocalConfigPolicy.from_dict(
        {
            "policy_version": "test",
            "default_outcome": "allow",
            "rules": [{"id": "deny-promote", "outcome": "deny", "match": {"tools": ["promote"]}}],
        }
    )
    server = build_server(settings, runtime=make_runtime(policy=policy, platform=platform))
    arguments = {"project": "demo", "app_name": "api"}

    async with _in_memory_session(server) as session:
        over_in_memory = await _call_tool(session, "promote", arguments)

    async with _http_endpoint(server) as url:
        async with _http_session(url) as session:
            over_http = await _call_tool(session, "promote", arguments)

    assert over_in_memory == over_http
    assert over_in_memory["accepted"] is False
    assert over_in_memory["denied_reason"]
    assert [call[0] for call in platform.calls].count("create_workflow") == 0


async def test_every_exposed_tool_is_a_governed_catalog_capability(
    make_runtime, settings: Settings
) -> None:
    """FR-S5-012/050: the MCP surface exposes the catalog's governed capabilities
    and nothing else — there is no second, hand-maintained tool list and no hidden
    capability outside the catalog.

    ``whoami`` is a catalog capability but is served as the ``luban://whoami``
    resource (not a tool), and guided flows (``kind: prompt``) are served through
    the MCP **prompt** namespace — so the tool list is exactly the ``kind: tool``
    entries.
    """
    runtime = make_runtime()
    server = build_server(settings, runtime=runtime)

    async with _in_memory_session(server) as session:
        listed = await session.list_tools()

    catalog_tool_names = {
        entry.name for entry in runtime.catalog.tools if entry.kind == "tool"
    }
    assert {tool.name for tool in listed.tools} == catalog_tool_names


async def test_every_guided_flow_is_served_as_a_prompt(
    make_runtime, settings: Settings
) -> None:
    """FR-S7-020/030: the catalogued guided flows are the MCP prompt surface."""
    runtime = make_runtime()
    server = build_server(settings, runtime=runtime)

    async with _in_memory_session(server) as session:
        prompts = await session.list_prompts()
        fetched = await session.get_prompt(
            "promote_app_to_prod", {"project": "demo", "app_name": "api"}
        )

    expected = {entry.name for entry in runtime.catalog.prompts()}
    assert {prompt.name for prompt in prompts.prompts} == expected
    assert fetched.messages  # guidance is rendered
    text = fetched.messages[0].content.text
    assert "demo" in text and "api" in text
    assert "promote" in text

