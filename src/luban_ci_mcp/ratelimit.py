"""Per-principal, per-tool rate limiting for write tiers (FR-S3.5-040 … 042).

A small, in-process sliding-window limiter consulted in the single
``Runtime.call()`` pipeline *before* a write is submitted. On exceed the call is
denied with a structured reason and the audit records ``rate_limited``; no
workflow is submitted (Art. VIII). The clock is injectable so tests are
deterministic.

The limiter is a *coarse, fail-closed* guard, not a replacement for platform
RBAC (Art. II). The counter store is in-process for single-replica v1
(§11 Q1); a shared store is deferred.
"""

from __future__ import annotations

import time
from collections import deque
from collections.abc import Callable
from dataclasses import dataclass


@dataclass(frozen=True)
class RateLimit:
    """Whether a call may proceed under the configured limit, and why not."""

    allowed: bool
    reason: str | None = None


class RateLimiter:
    """A per-(principal, tool) sliding-window limiter.

    ``window_seconds`` and ``max_requests`` are configuration; ``clock`` is
    injectable (defaulting to a monotonic clock) so window rollover is testable
    without sleeping (FR-S3.5-042). A ``max_requests`` of ``0`` disables the
    limiter (an explicit deployment choice).
    """

    def __init__(
        self,
        *,
        window_seconds: float,
        max_requests: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if window_seconds <= 0:
            raise ValueError("rate-limit window must be positive")
        if max_requests < 0:
            raise ValueError("rate-limit maximum must be non-negative")
        self._window = float(window_seconds)
        self._max = int(max_requests)
        self._clock = clock
        self._hits: dict[tuple[str, str], deque[float]] = {}

    def check(self, *, principal: str, tool: str) -> RateLimit:
        """Record an attempt and decide whether it is within the limit.

        The ``max_requests + 1``-th attempt for a (principal, tool) pair inside
        the rolling window is denied with a structured reason; earlier attempts
        are admitted and counted (FR-S3.5-040).
        """
        if self._max <= 0:
            return RateLimit(allowed=True)
        now = self._clock()
        window = self._hits.setdefault((principal, tool), deque())
        cutoff = now - self._window
        while window and window[0] <= cutoff:
            window.popleft()
        if len(window) >= self._max:
            retry_in = max(window[0] + self._window - now, 0.0)
            return RateLimit(
                allowed=False,
                reason=(
                    f"rate limit exceeded for principal '{principal}' on tool '{tool}': "
                    f"at most {self._max} write(s) per {self._window:g}s; "
                    f"retry in {retry_in:.1f}s"
                ),
            )
        window.append(now)
        return RateLimit(allowed=True)
