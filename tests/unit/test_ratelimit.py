"""Per-principal rate limiting (FR-S3.5-040 … FR-S3.5-042, AC-S3.5-004).

The limiter is consulted in the single ``Runtime.call()`` pipeline before a write
is submitted; exceeding it denies the call with a structured reason and submits
nothing. The clock is injectable so windows roll over deterministically.
"""

from __future__ import annotations

import io
import json

import fakeredis
import pytest
from conftest import FakePlatformFactory
from opentelemetry import trace

from luban_ci_mcp.capabilities import Runtime
from luban_ci_mcp.catalog import load_catalog
from luban_ci_mcp.contracts import IdentityContext
from luban_ci_mcp.observability import AuditEmitter
from luban_ci_mcp.operations import ArgoOperationBackend
from luban_ci_mcp.policies import AllowAllPolicy
from luban_ci_mcp.ratelimit import (
    InProcessRateLimitStore,
    RateLimiter,
    RateLimitStore,
    RateLimitStoreError,
    RedisRateLimitStore,
)

TARGET = {"project": "demo"}


class _Clock:
    """A manually advanced clock so window rollover needs no sleeping."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _identity(**overrides) -> IdentityContext:
    base = {
        "subject": "agent:promoter",
        "kind": "agent",
        "tenant_grants": ["demo"],
        "environments": ["snd", "prd"],
        "clusters": ["snd"],
    }
    base.update(overrides)
    return IdentityContext(**base)


def _runtime(settings, *, stream, limiter=None, platform=None) -> Runtime:
    return Runtime(
        settings=settings,
        catalog=load_catalog(settings.catalog_path, settings.schema_dir),
        backend=ArgoOperationBackend(client_for=lambda cluster: platform, settings=settings),
        policy=AllowAllPolicy(),
        audit=AuditEmitter("stderr", stream=stream),
        tracer=trace.get_tracer("luban-ci-mcp-tests"),
        limiter=limiter,
        platform_factory=FakePlatformFactory(home=platform) if platform is not None else None,
    )


def _events(stream: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line]


# --- the limiter itself (FR-S3.5-042) --------------------------------------


def test_admits_up_to_the_maximum_then_denies() -> None:
    limiter = RateLimiter(window_seconds=60, max_requests=2, clock=_Clock())

    assert limiter.check(principal="p", tool="t").allowed is True
    assert limiter.check(principal="p", tool="t").allowed is True
    denied = limiter.check(principal="p", tool="t")

    assert denied.allowed is False
    assert "rate limit exceeded" in denied.reason


def test_limits_are_per_principal_and_per_tool() -> None:
    limiter = RateLimiter(window_seconds=60, max_requests=1, clock=_Clock())

    assert limiter.check(principal="a", tool="t").allowed is True
    assert limiter.check(principal="a", tool="t").allowed is False
    assert limiter.check(principal="b", tool="t").allowed is True  # other principal
    assert limiter.check(principal="a", tool="u").allowed is True  # other tool


def test_the_window_rolls_over() -> None:
    clock = _Clock()
    limiter = RateLimiter(window_seconds=60, max_requests=1, clock=clock)

    assert limiter.check(principal="p", tool="t").allowed is True
    assert limiter.check(principal="p", tool="t").allowed is False
    clock.advance(61)
    assert limiter.check(principal="p", tool="t").allowed is True


def test_zero_disables_the_limiter() -> None:
    limiter = RateLimiter(window_seconds=60, max_requests=0, clock=_Clock())
    for _ in range(100):
        assert limiter.check(principal="p", tool="t").allowed is True


@pytest.mark.parametrize(
    "kwargs",
    [{"window_seconds": 0, "max_requests": 1}, {"window_seconds": 60, "max_requests": -1}],
)
def test_invalid_configuration_is_rejected(kwargs: dict) -> None:
    with pytest.raises(ValueError):
        RateLimiter(**kwargs)


# --- enforcement in the pipeline (FR-S3.5-040/041, AC-S3.5-004) -------------


async def test_exceeding_the_rate_limit_denies_and_submits_nothing(settings, fake_platform) -> None:
    """AC-S3.5-004: the n+1-th write is denied, submits nothing, audited once."""
    stream = io.StringIO()
    platform = fake_platform()
    limiter = RateLimiter(window_seconds=60, max_requests=1, clock=_Clock())
    runtime = _runtime(settings, limiter=limiter, stream=stream, platform=platform)

    first = await runtime.call("promote", _identity(), {"target": TARGET, "app_name": "api"})
    second = await runtime.call("promote", _identity(), {"target": TARGET, "app_name": "api"})

    assert first["accepted"] is True
    assert second["accepted"] is False
    assert "rate limit exceeded" in second["denied_reason"]
    # The second call submitted no workflow.
    assert [call[0] for call in platform.calls].count("create_workflow") == 1

    events = _events(stream)
    assert len(events) == 2  # exactly one audit event per invocation
    assert events[0]["result_status"] == "succeeded"
    assert events[1]["result_status"] == "rate_limited"
    assert "rate limit exceeded" in events[1]["reason"]


async def test_read_only_calls_are_not_throttled(settings, fake_platform) -> None:
    """FR-S3.5-041: reads are not throttled by the write limiter."""
    limiter = RateLimiter(window_seconds=60, max_requests=1, clock=_Clock())
    runtime = _runtime(settings, limiter=limiter, stream=io.StringIO(), platform=fake_platform())

    for _ in range(5):
        result = await runtime.call("whoami", _identity(), {})
        assert result["accepted"] is True


async def test_dry_run_is_not_throttled(settings, fake_platform) -> None:
    """A ``dry_run`` submits nothing, so it is not a throttled write."""
    platform = fake_platform()
    limiter = RateLimiter(window_seconds=60, max_requests=1, clock=_Clock())
    runtime = _runtime(settings, limiter=limiter, stream=io.StringIO(), platform=platform)

    applied = await runtime.call("promote", _identity(), {"target": TARGET, "app_name": "a"})
    planned = await runtime.call(
        "promote", _identity(), {"target": TARGET, "app_name": "b", "dry_run": True}
    )

    assert applied["accepted"] is True
    assert planned["accepted"] is True
    assert [call[0] for call in platform.calls].count("create_workflow") == 1


async def test_the_limit_comes_from_configuration(settings, fake_platform) -> None:
    """FR-S3.5-041: the configured maximum drives the limiter."""
    configured = settings.model_copy(update={"rate_limit_max_writes": 1})
    platform = fake_platform()
    runtime = _runtime(configured, stream=io.StringIO(), platform=platform)

    first = await runtime.call("promote", _identity(), {"target": TARGET, "app_name": "api"})
    second = await runtime.call("promote", _identity(), {"target": TARGET, "app_name": "api"})

    assert first["accepted"] is True
    assert second["accepted"] is False
    assert "rate limit exceeded" in second["denied_reason"]


# --- the shared store seam (FR-S8-030, AC-S8-003) --------------------------


class _ExplodingClient:
    """A Redis client whose every use fails — an unreachable shared store."""

    def pipeline(self):  # pragma: no cover - the raise is the point
        raise ConnectionError("redis unavailable")


def test_the_in_process_store_is_the_default_seam() -> None:
    """FR-S8-030/050: the limiter is backed by the in-process store when unset."""
    limiter = RateLimiter(window_seconds=60, max_requests=2, clock=_Clock())

    assert isinstance(limiter._store, InProcessRateLimitStore)
    assert isinstance(limiter._store, RateLimitStore)
    assert limiter.check(principal="p", tool="t").allowed is True
    assert limiter.check(principal="p", tool="t").allowed is True
    assert limiter.check(principal="p", tool="t").allowed is False


def test_two_limiters_over_one_shared_store_enforce_one_limit() -> None:
    """AC-S8-003 / T-S8-031: a shared store holds the limit across replicas.

    Two limiter instances (simulating two pods) over one ``RedisRateLimitStore``
    must deny the (max+1)-th attempt — the count is shared, not doubled per pod.
    """
    store = RedisRateLimitStore(client=fakeredis.FakeRedis())
    clock = _Clock()
    pod_a = RateLimiter(window_seconds=60, max_requests=2, clock=clock, store=store)
    pod_b = RateLimiter(window_seconds=60, max_requests=2, clock=clock, store=store)

    assert pod_a.check(principal="p", tool="t").allowed is True
    assert pod_b.check(principal="p", tool="t").allowed is True
    denied = pod_b.check(principal="p", tool="t")
    assert denied.allowed is False
    assert "rate limit exceeded" in denied.reason


def test_the_shared_store_rolls_over_with_the_window() -> None:
    """FR-S8-030: the shared counter clears once the window elapses."""
    store = RedisRateLimitStore(client=fakeredis.FakeRedis())
    clock = _Clock()
    limiter = RateLimiter(window_seconds=60, max_requests=1, clock=clock, store=store)

    assert limiter.check(principal="p", tool="t").allowed is True
    assert limiter.check(principal="p", tool="t").allowed is False
    clock.advance(61)
    assert limiter.check(principal="p", tool="t").allowed is True


def test_a_shared_store_error_is_a_store_error() -> None:
    """FR-S8-030: the Redis store surfaces a failure as ``RateLimitStoreError``."""
    store = RedisRateLimitStore(client=_ExplodingClient())

    with pytest.raises(RateLimitStoreError):
        store.hit("p", "t", now=1000.0, window_seconds=60, max_requests=5)


def test_a_store_outage_denies_fail_closed() -> None:
    """FR-S8-030: an unreachable store **denies** rather than admits."""
    limiter = RateLimiter(
        window_seconds=60,
        max_requests=5,
        clock=_Clock(),
        store=RedisRateLimitStore(client=_ExplodingClient()),
    )

    denied = limiter.check(principal="p", tool="t")
    assert denied.allowed is False
    assert "fail-closed" in denied.reason
