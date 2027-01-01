"""The approval path (S5, FR-S5-030 … FR-S5-034).

A ``require_approval`` decision no longer denies: it **holds** the invocation
behind a distinct ``Approval`` handle and submits nothing until the approval is
granted (FR-S5-031). The handle is managed by an ``ApprovalProvider`` — the
self-contained, deterministic ``in-memory`` provider (the default) or one
mediated by the AIOps ``policy-center`` (SPEC-089).

The handle is deliberately *not* an ``Operation`` phase, so Article IV's
``Operation`` lifecycle is unchanged; the backing operation is created only once
the approval is granted (FR-S5-032).
"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from datetime import timedelta
from typing import Any, Callable, Protocol

from pydantic import ValidationError

from .contracts import Approval, Target, utcnow


class ApprovalError(Exception):
    """Raised when an approval cannot be created or decided."""


class ApprovalProvider(Protocol):
    """Requests and looks up approval handles (FR-S5-030/032)."""

    name: str

    def request(
        self,
        *,
        tool: str,
        target: Target | None,
        requested_by: str,
        on_behalf_of: str | None,
        idempotency_key: str,
        reason: str | None,
        matched_rule: str | None,
    ) -> Approval: ...

    def get(self, approval_id: str) -> Approval | None: ...


class InMemoryApprovalProvider:
    """A self-contained, deterministic ``ApprovalProvider`` (the default).

    It dedupes by the invocation's idempotency key, so a repeated call that is
    already pending returns the **same** ``Approval`` (FR-S5-031, §8 decision
    11). An approval expires once its TTL elapses; ``decide`` records the
    approver and the outcome on the handle (FR-S5-034). ``decide`` is the
    approver-facing seam — in production it is driven by ``policy-center``; here
    it is the local/test entry point.
    """

    name = "in-memory"

    def __init__(self, *, ttl_seconds: float = 3600.0) -> None:
        self._ttl = ttl_seconds
        self._by_id: dict[str, Approval] = {}
        self._by_key: dict[str, Approval] = {}
        self._counter = 0

    def request(
        self,
        *,
        tool: str,
        target: Target | None = None,
        requested_by: str,
        on_behalf_of: str | None = None,
        idempotency_key: str,
        reason: str | None = None,
        matched_rule: str | None = None,
    ) -> Approval:
        existing = self._by_key.get(idempotency_key)
        if existing is not None:
            return self._expire(existing)
        self._counter += 1
        now = utcnow()
        approval = Approval(
            approval_id=f"approval-{self._counter:06d}",
            status="pending",
            tool=tool,
            target=target,
            idempotency_key=idempotency_key,
            requested_by=requested_by,
            on_behalf_of=on_behalf_of,
            reason=reason,
            policy_matched_rule=matched_rule,
            created_at=now,
            expires_at=now + timedelta(seconds=self._ttl),
        )
        self._by_key[idempotency_key] = approval
        self._by_id[approval.approval_id] = approval
        return approval

    def get(self, approval_id: str) -> Approval | None:
        approval = self._by_id.get(approval_id)
        return self._expire(approval) if approval is not None else None

    def decide(
        self, approval_id: str, *, approved: bool, approver: str, reason: str | None = None
    ) -> Approval:
        """Grant or deny a pending approval, recording the approver (FR-S5-034)."""
        approval = self._by_id.get(approval_id)
        if approval is None:
            raise ApprovalError(f"approval not found: {approval_id}")
        approval = self._expire(approval)
        if approval.status != "pending":
            raise ApprovalError(f"approval '{approval_id}' is already {approval.status}")
        approval.status = "approved" if approved else "denied"
        approval.approver = approver
        approval.decided_at = utcnow()
        if reason is not None:
            approval.reason = reason
        return approval

    def _expire(self, approval: Approval) -> Approval:
        if (
            approval.status == "pending"
            and approval.expires_at is not None
            and approval.expires_at <= utcnow()
        ):
            approval.status = "expired"
            approval.decided_at = utcnow()
            if approval.reason is None:
                approval.reason = "approval expired"
        return approval


class PolicyCenterApprovalProvider:
    """An ``ApprovalProvider`` mediated by the AIOps ``policy-center`` (SPEC-089).

    The handle is created and looked up through the policy-center approval API.
    Any transport failure or malformed response is normalized to
    ``ApprovalError`` so the runtime denies the call (fail-closed — nothing is
    submitted) (FR-S5-030/031). ``http`` is injectable (``method, url, payload ->
    dict``) so tests drive it without a live service.
    """

    name = "policy-center"

    def __init__(
        self,
        *,
        endpoint: str,
        token: str | None = None,
        timeout_seconds: float = 5.0,
        http: Callable[[str, str, dict[str, Any] | None], dict[str, Any]] | None = None,
    ) -> None:
        self._endpoint = endpoint.rstrip("/")
        self._token = token
        self._timeout = timeout_seconds
        self._http = http or self._urlopen

    def _urlopen(
        self, method: str, url: str, payload: dict[str, Any] | None
    ) -> dict[str, Any]:
        headers = {"Content-Type": "application/json"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        with urllib.request.urlopen(request, timeout=self._timeout) as response:
            return json.loads(response.read().decode("utf-8"))

    def request(
        self,
        *,
        tool: str,
        target: Target | None = None,
        requested_by: str,
        on_behalf_of: str | None = None,
        idempotency_key: str,
        reason: str | None = None,
        matched_rule: str | None = None,
    ) -> Approval:
        payload = {
            "tool": tool,
            "requested_by": requested_by,
            "idempotency_key": idempotency_key,
        }
        if target is not None:
            payload["target"] = target.model_dump(mode="json", exclude_none=True)
        if on_behalf_of:
            payload["on_behalf_of"] = on_behalf_of
        if reason:
            payload["reason"] = reason
        if matched_rule:
            payload["policy_matched_rule"] = matched_rule
        try:
            response = self._http("POST", f"{self._endpoint}/approvals", payload)
            return Approval.model_validate(response)
        except ApprovalError:
            raise
        except (urllib.error.URLError, OSError, json.JSONDecodeError, ValidationError) as exc:
            raise ApprovalError(f"policy-center approval create failed: {exc}") from exc

    def get(self, approval_id: str) -> Approval | None:
        try:
            response = self._http("GET", f"{self._endpoint}/approvals/{approval_id}", None)
            return Approval.model_validate(response) if response else None
        except ApprovalError:
            raise
        except (urllib.error.URLError, OSError, json.JSONDecodeError, ValidationError) as exc:
            raise ApprovalError(f"policy-center approval lookup failed: {exc}") from exc
