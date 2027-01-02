"""Risk-tier enforcement in the single pipeline (FR-S3.5-020/021, AC-S3.5-003).

A declared ``destructive`` tier is **fail-closed**: ``Runtime.call()`` denies it
unless the policy explicitly allows it, and its ``prd`` grant is still required.
The tool is named ``promote`` so a real handler is registered; the tier — not the
handler — is what this module exercises, and it never reaches the handler.
"""

from __future__ import annotations

import io
import json

from conftest import FakePlatformFactory
from opentelemetry import trace

from luban_ci_mcp.capabilities import Runtime
from luban_ci_mcp.catalog import Catalog, CatalogEntry
from luban_ci_mcp.contracts import IdentityContext
from luban_ci_mcp.observability import AuditEmitter
from luban_ci_mcp.operations import ArgoOperationBackend, MockOperationBackend
from luban_ci_mcp.policies import AllowAllPolicy, PolicyDecision

TARGET = {"project": "demo"}


class _ExplicitAllow:
    """A policy that explicitly allows a destructive tool through a matched rule."""

    name = "local-config"

    def decide(self, *, identity, tool, target):
        return PolicyDecision(
            outcome="allow",
            provider=self.name,
            reason="rule:allow-destructive",
            matched_rule="allow-destructive",
        )


def _destructive_catalog() -> Catalog:
    """A catalog whose single tool declares the ``destructive`` tier."""
    return Catalog(
        catalog_version="0.5.0",
        tools=[
            CatalogEntry(
                name="promote",
                kind="tool",
                title="A destructive stand-in",
                description="declares the destructive tier for enforcement tests",
                risk_tier="destructive",
                operation_kind="argo_workflow",
                idempotent=True,
                tenant_scoped=True,
                environment_scope="prd",
                mutates=["git"],
            )
        ],
    )


def _identity(**overrides) -> IdentityContext:
    base = {
        "subject": "dev",
        "kind": "service",
        "tenant_grants": ["demo"],
        "environments": ["snd", "prd"],
        "clusters": ["snd"],
    }
    base.update(overrides)
    return IdentityContext(**base)


def _runtime(settings, *, policy, stream, platform=None, backend=None) -> Runtime:
    return Runtime(
        settings=settings,
        catalog=_destructive_catalog(),
        backend=backend or MockOperationBackend(),
        policy=policy,
        audit=AuditEmitter("stderr", stream=stream),
        tracer=trace.get_tracer("luban-ci-mcp-tests"),
        platform_factory=FakePlatformFactory(home=platform) if platform is not None else None,
    )


def _events(stream: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line]


async def test_destructive_tool_is_denied_by_default(settings, fake_platform) -> None:
    """AC-S3.5-003: fail-closed — denied under the shipped (allow-all) policy."""
    stream = io.StringIO()
    platform = fake_platform()
    runtime = _runtime(settings, policy=AllowAllPolicy(), stream=stream, platform=platform)

    result = await runtime.call("promote", _identity(), {"target": TARGET, "app_name": "api"})

    assert result["accepted"] is False
    assert "destructive" in result["denied_reason"]
    assert platform.calls == []

    events = _events(stream)
    assert len(events) == 1
    assert events[0]["result_status"] == "denied"
    assert events[0]["risk_tier"] == "destructive"


async def test_destructive_tool_is_allowed_under_an_explicit_policy_allow(
    settings, fake_platform
) -> None:
    """FR-S3.5-020: an explicit policy allow (a matched rule) permits it."""
    platform = fake_platform()
    runtime = _runtime(
        settings,
        policy=_ExplicitAllow(),
        stream=io.StringIO(),
        platform=platform,
        backend=ArgoOperationBackend(client_for=lambda cluster: platform, settings=settings),
    )

    result = await runtime.call("promote", _identity(), {"target": TARGET, "app_name": "api"})

    assert result["accepted"] is True
    # FR-S8-032: every write now carries a required-or-derived idempotency key,
    # so the backend checks for a prior operation before creating exactly one.
    assert [call[0] for call in platform.calls].count("create_workflow") == 1


async def test_destructive_tool_still_requires_a_prd_grant(settings, fake_platform) -> None:
    """FR-S3.5-020: even an explicit allow cannot bypass the ``prd`` grant."""
    runtime = _runtime(
        settings, policy=_ExplicitAllow(), stream=io.StringIO(), platform=fake_platform()
    )

    result = await runtime.call(
        "promote",
        _identity(environments=["snd"]),  # no prd grant
        {"target": TARGET, "app_name": "api"},
    )

    assert result["accepted"] is False
    assert "environment 'prd'" in result["denied_reason"]
