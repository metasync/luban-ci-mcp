"""Per-principal, per-tool rate limiting for write tiers (FR-S3.5-040 … FR-S3.5-042;
hardened in S8, FR-S8-030).

A small, sliding-window limiter consulted in the single ``Runtime.call()``
pipeline *before* a write is submitted. On exceed the call is denied with a
structured reason and the audit records ``rate_limited``; no workflow is
submitted (Art. VIII). The clock is injectable so tests are deterministic.

The limiter is a *coarse, fail-closed* guard, not a replacement for platform
RBAC (Art. II). The counters live behind a ``RateLimitStore`` seam: the
in-process store is the default (single-replica/dev, unchanged behaviour), and a
**shared** store makes the limit hold across replicas in production (FR-S8-030).
A store outage **denies** — the guard never silently admits.
"""

from __future__ import annotations

import math
import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


@dataclass(frozen=True)
class RateLimit:
    """Whether a call may proceed under the configured limit, and why not."""

    allowed: bool
    reason: str | None = None


@dataclass(frozen=True)
class RateLimitDecision:
    """A store's verdict for one attempt (``retry_in`` seconds until it clears)."""

    allowed: bool
    retry_in: float = 0.0


class RateLimitStoreError(Exception):
    """Raised when a shared store cannot be consulted — the caller denies."""


@runtime_checkable
class RateLimitStore(Protocol):
    """Counts attempts per (principal, tool) within a window (FR-S8-030).

    One store instance may back many limiter instances/replicas, so the limit is
    configured once and holds across pods. An implementation MUST count each
    ``hit`` atomically and MUST raise ``RateLimitStoreError`` rather than admit
    when it cannot (fail-closed).
    """

    def hit(
        self,
        principal: str,
        tool: str,
        *,
        now: float,
        window_seconds: float,
        max_requests: int,
    ) -> RateLimitDecision: ...


class InProcessRateLimitStore:
    """The default, process-local sliding-window counter (single-replica/dev).

    Identical in behaviour to the pre-S8 limiter: a per-(principal, tool) deque
    of attempt timestamps, pruned to the rolling window. It is correct only when
    one replica serves the load; production selects a shared store instead.
    """

    def __init__(self) -> None:
        self._hits: dict[tuple[str, str], deque[float]] = {}

    def hit(
        self,
        principal: str,
        tool: str,
        *,
        now: float,
        window_seconds: float,
        max_requests: int,
    ) -> RateLimitDecision:
        window = self._hits.setdefault((principal, tool), deque())
        cutoff = now - window_seconds
        while window and window[0] <= cutoff:
            window.popleft()
        if len(window) >= max_requests:
            retry_in = max(window[0] + window_seconds - now, 0.0)
            return RateLimitDecision(allowed=False, retry_in=retry_in)
        window.append(now)
        return RateLimitDecision(allowed=True)


class RedisRateLimitStore:
    """A shared counter in Redis so the limit holds across replicas (FR-S8-030).

    A **fixed-window** counter: each attempt increments a per-(principal, tool)
    key scoped to the window it falls in, and the key expires with that window.
    ``INCR`` is atomic, so the count is exact across pods with no transaction or
    script. The window is coarser than the in-process sliding one — a burst
    straddling a boundary may admit up to twice the limit — which is the accepted
    trade-off for a *coarse, fail-closed* guard (Art. II/VIII).

    Any store error is raised as ``RateLimitStoreError`` so the runtime **denies**
    (an unreachable store never silently admits). ``client`` is injectable so
    tests drive it without a live server; ``url`` builds the default synchronous
    Redis client — the call pipeline already performs blocking cluster I/O.
    """

    def __init__(
        self,
        *,
        url: str | None = None,
        client: Any | None = None,
        prefix: str = "luban-ci-mcp:ratelimit:",
    ) -> None:
        if client is None:
            import redis  # imported lazily: only the shared store needs it

            client = redis.Redis.from_url(url) if url else redis.Redis()
        self._client = client
        self._prefix = prefix

    def hit(
        self,
        principal: str,
        tool: str,
        *,
        now: float,
        window_seconds: float,
        max_requests: int,
    ) -> RateLimitDecision:
        bucket = int(now // window_seconds)
        key = f"{self._prefix}{principal}:{tool}:{bucket}"
        retry_in = max((bucket + 1) * window_seconds - now, 0.0)
        try:
            pipe = self._client.pipeline()
            pipe.incr(key)
            pipe.expire(key, max(1, math.ceil(retry_in)))
            count, _ = pipe.execute()
        except Exception as exc:  # redis.RedisError and connection errors alike
            raise RateLimitStoreError(str(exc)) from exc
        if int(count) <= max_requests:
            return RateLimitDecision(allowed=True)
        return RateLimitDecision(allowed=False, retry_in=retry_in)


class RateLimiter:
    """A per-(principal, tool) sliding-window limiter over a ``RateLimitStore``.

    ``window_seconds`` and ``max_requests`` are configuration; ``clock`` is
    injectable (defaulting to a monotonic clock) so window rollover is testable
    without sleeping (FR-S3.5-042). A ``max_requests`` of ``0`` disables the
    limiter (an explicit deployment choice). ``store`` defaults to the
    in-process store, so behaviour is unchanged when it is unset (FR-S8-050).
    """

    def __init__(
        self,
        *,
        window_seconds: float,
        max_requests: int,
        clock: Callable[[], float] = time.monotonic,
        store: RateLimitStore | None = None,
    ) -> None:
        if window_seconds <= 0:
            raise ValueError("rate-limit window must be positive")
        if max_requests < 0:
            raise ValueError("rate-limit maximum must be non-negative")
        self._window = float(window_seconds)
        self._max = int(max_requests)
        self._clock = clock
        self._store = store if store is not None else InProcessRateLimitStore()

    def check(self, *, principal: str, tool: str) -> RateLimit:
        """Record an attempt and decide whether it is within the limit.

        The ``max_requests + 1``-th attempt for a (principal, tool) pair inside
        the rolling window is denied with a structured reason; earlier attempts
        are admitted and counted (FR-S3.5-040). A shared-store outage **denies**
        (fail-closed) rather than admitting (FR-S8-030, Art. VIII).
        """
        if self._max <= 0:
            return RateLimit(allowed=True)
        now = self._clock()
        try:
            outcome = self._store.hit(
                principal, tool, now=now, window_seconds=self._window, max_requests=self._max
            )
        except RateLimitStoreError as exc:
            return RateLimit(
                allowed=False,
                reason=(
                    f"rate limit unavailable for principal '{principal}' on tool '{tool}': "
                    f"{exc}; denying (fail-closed)"
                ),
            )
        if outcome.allowed:
            return RateLimit(allowed=True)
        return RateLimit(
            allowed=False,
            reason=(
                f"rate limit exceeded for principal '{principal}' on tool '{tool}': "
                f"at most {self._max} write(s) per {self._window:g}s; "
                f"retry in {outcome.retry_in:.1f}s"
            ),
        )
