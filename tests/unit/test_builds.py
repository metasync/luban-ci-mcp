"""Build operations — observability, the bounded trigger and governance
(FR-S6-010 … FR-S6-060, AC-S6-001 … AC-S6-006).

Everything is driven through ``Runtime.call`` against an in-memory platform, so
the build reads and the trigger are exercised exactly as in production: the CI
namespace, repository coordinates and credential Secret are resolved server-side,
and the trigger re-emits the dispatcher entry point without ever touching kpack.
"""

from __future__ import annotations

import io
import json

from luban_ci_mcp.config import Settings
from luban_ci_mcp.contracts import IdentityContext
from luban_ci_mcp.operations import ArgoOperationBackend, MockOperationBackend
from luban_ci_mcp.ratelimit import RateLimiter

ARGOCD = "argocd"
WORKFLOW_KIND = "Workflow"
# The dispatcher's supersede stream key for app `api` at `refs/heads/main`
# (`slugify("api-refs/heads/main")`); the server reads this exact stream.
STREAM_KEY = "api-refs-heads-main"
STREAM_REVISION = "abc1234"


def _identity(**overrides) -> IdentityContext:
    base = {
        "subject": "dev",
        "kind": "service",
        "tenant_grants": ["demo"],
        "environments": ["snd"],
        "clusters": ["snd"],
    }
    base.update(overrides)
    return IdentityContext(**base)


def _events(stream: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line]


def _build(
    name: str,
    *,
    app: str = "api",
    phase: str = "Succeeded",
    revision: str | None = None,
    run_ref: str | None = None,
    message: str | None = None,
) -> dict:
    """A CI build run: an Argo workflow labeled with the app (and revision)."""
    labels = {"app": app}
    if revision is not None:
        labels["luban-revision"] = revision
    if run_ref is not None:
        labels["luban-supersede-key"] = run_ref
    status: dict = {"phase": phase, "startedAt": "2026-12-20T14:29:41Z"}
    if phase in ("Succeeded", "Failed", "Error"):
        status["finishedAt"] = "2026-12-20T14:30:10Z"
    if message is not None:
        status["message"] = message
    return {"metadata": {"name": name, "labels": labels}, "status": status}


def _application(name: str, *, repo_url: str) -> dict:
    """An ArgoCD Application recording an app's source repository."""
    return {
        "metadata": {"name": name, "namespace": ARGOCD},
        "spec": {"source": {"repoURL": repo_url}},
    }


def _argo_backend(platform, settings: Settings) -> ArgoOperationBackend:
    return ArgoOperationBackend(client_for=lambda cluster: platform, settings=settings)


def _dispatcher_platform(
    fake_platform,
    *,
    repo_url: str = "https://github.com/acme/demo-api.git",
    workflows: dict | None = None,
    **kwargs,
):
    """A fake platform serving the app's registry entry + its build stream.

    ``rebuild_app`` resolves the revision from the app's current ``app+ref``
    stream, so the default platform carries one build for ``api`` at the default
    ref; pass ``workflows=`` to override (e.g. an empty stream).
    """
    if workflows is None:
        workflows = {
            "ci-demo": [
                _build("api-build-1", revision=STREAM_REVISION, run_ref=STREAM_KEY)
            ]
        }
    return fake_platform(
        applications={ARGOCD: [_application("snd-demo-api", repo_url=repo_url)]},
        workflows=workflows,
        **kwargs,
    )


# -- M2: build observability (FR-S6-020 … FR-S6-023) ------------------------


async def test_list_builds_returns_an_apps_stream_within_scope(make_runtime, fake_platform) -> None:
    """FR-S6-020/043: an app's builds are resolved server-side from its CI ns."""
    platform = fake_platform(
        workflows={
            "ci-demo": [_build("api-build-1"), _build("api-build-2", phase="Running")],
            "ci-other": [_build("other-build-1", app="other")],
        }
    )
    runtime = make_runtime(platform=platform)

    result = await runtime.call("list_builds", _identity(), {"app": "api"})

    assert result["accepted"] is True
    history = result["result"]
    assert history["app"] == "api"
    assert history["namespaces"] == ["ci-demo"]
    assert [item["name"] for item in history["items"]] == ["api-build-1", "api-build-2"]


async def test_list_builds_never_reads_another_tenants_namespace(
    make_runtime, fake_platform
) -> None:
    """FR-S6-023/AC-S6-006: only the caller's own ci-<project> is ever queried."""
    platform = fake_platform(
        workflows={"ci-other": [_build("other-build-1", app="api")]}
    )
    runtime = make_runtime(platform=platform)

    result = await runtime.call("list_builds", _identity(), {"app": "api"})

    assert result["result"]["items"] == []
    # The foreign namespace was never touched.
    assert [call[:2] for call in platform.calls if call[0] == "list_workflows"] == [
        ("list_workflows", "ci-demo")
    ]


async def test_list_builds_scopes_the_selector_to_the_app(make_runtime, fake_platform) -> None:
    """FR-S6-020: the stream is the app-labeled slice, not the whole namespace."""
    platform = fake_platform(
        workflows={"ci-demo": [_build("api-build-1"), _build("web-build-1", app="web")]}
    )
    runtime = make_runtime(platform=platform)

    result = await runtime.call("list_builds", _identity(), {"app": "api"})

    assert [item["name"] for item in result["result"]["items"]] == ["api-build-1"]
    selectors = [call[2] for call in platform.calls if call[0] == "list_workflows"]
    assert selectors == ["app=api"]


async def test_get_build_surfaces_a_machine_readable_failure_reason(
    make_runtime, fake_platform
) -> None:
    """FR-S6-021: a failed build carries a machine-readable reason."""
    platform = fake_platform(
        workflows={
            "ci-demo": [
                _build("api-build-1", phase="Failed", message="image build failed"),
                _build(
                    "api-build-2",
                    phase="Failed",
                    message="workflow superseded by a newer revision",
                ),
            ]
        }
    )
    runtime = make_runtime(platform=platform)

    failed = await runtime.call("get_build", _identity(), {"app": "api", "build": "api-build-1"})
    superseded = await runtime.call(
        "get_build", _identity(), {"app": "api", "build": "api-build-2"}
    )

    assert failed["result"]["phase"] == "Failed"
    assert failed["result"]["failure_reason"] == "build_failed"
    assert superseded["result"]["failure_reason"] == "superseded"


async def test_get_build_reports_no_failure_reason_on_success(make_runtime, fake_platform) -> None:
    """FR-S6-021: a succeeded build has no failure reason (dropped by ``exclude_none``)."""
    platform = fake_platform(workflows={"ci-demo": [_build("api-build-1", revision="abc1234")]})
    runtime = make_runtime(platform=platform)

    result = await runtime.call("get_build", _identity(), {"app": "api", "build": "api-build-1"})

    assert result["result"]["phase"] == "Succeeded"
    assert result["result"]["revision"] == "abc1234"
    assert "failure_reason" not in result["result"]


async def test_get_build_refuses_a_build_from_another_app(make_runtime, fake_platform) -> None:
    """FR-S6-023: a guessed name cannot read a sibling app's build."""
    platform = fake_platform(workflows={"ci-demo": [_build("web-build-1", app="web")]})
    runtime = make_runtime(platform=platform)

    result = await runtime.call("get_build", _identity(), {"app": "api", "build": "web-build-1"})

    assert result["accepted"] is False
    assert result["error"]["code"] == "not_found"


async def test_get_build_logs_defaults_to_the_configured_tail(
    make_runtime, fake_platform, settings: Settings
) -> None:
    """FR-S6-022: with no request, logs are windowed to the configured default."""
    platform = fake_platform(
        workflows={"ci-demo": [_build("api-build-1", phase="Failed")]},
        logs={("ci-demo", "api-build-1"): "\n".join(f"line {i}" for i in range(5))},
    )
    runtime = make_runtime(platform=platform)

    result = await runtime.call(
        "get_build_logs", _identity(), {"app": "api", "build": "api-build-1"}
    )

    assert result["result"]["tail_lines"] == settings.build_log_default_lines
    assert result["result"]["namespace"] == "ci-demo"


async def test_get_build_logs_is_bounded_by_the_server_cap(
    make_runtime, fake_platform, settings: Settings
) -> None:
    """FR-S6-022: a request above the cap is clamped server-side."""
    text = "\n".join(f"line {i}" for i in range(settings.build_log_max_lines + 500))
    platform = fake_platform(
        workflows={"ci-demo": [_build("api-build-1", phase="Failed")]},
        logs={("ci-demo", "api-build-1"): text},
    )
    runtime = make_runtime(platform=platform)

    result = await runtime.call(
        "get_build_logs",
        _identity(),
        {"app": "api", "build": "api-build-1", "tail_lines": 999_999},
    )

    assert result["result"]["tail_lines"] == settings.build_log_max_lines
    assert len(result["result"]["logs"].splitlines()) == settings.build_log_max_lines


# -- M3: the bounded build trigger (FR-S6-011/030/031/043) ------------------


async def test_rebuild_app_plan_re_emits_the_dispatcher_entry_point(
    make_runtime, fake_platform, settings: Settings
) -> None:
    """FR-S6-011/043: bounded params, server-resolved, no mutation on the plan."""
    platform = _dispatcher_platform(fake_platform)
    runtime = make_runtime(platform=platform)

    plan = (
        await runtime.call(
            "render_plan", _identity(), {"tool": "rebuild_app", "target": {"project": "demo"}, "app": "api"}
        )
    )["result"]

    assert plan["tool"] == "rebuild_app"
    assert plan["template"] == settings.build_dispatch_template
    assert plan["namespace"] == settings.workflow_submit_namespace
    assert plan["cluster"] == "snd"
    assert plan["parameters"] == {
        "repo_url": "https://github.com/acme/demo-api.git",
        "revision": STREAM_REVISION,
        "app_name": "api",
        "git_ref": settings.build_default_git_ref,
        "git_provider": "github",
        "git_creds_secret": settings.build_git_creds_secret,
    }
    # A plan mutates nothing.
    assert [call for call in platform.calls if call[0] == "create_workflow"] == []


async def test_rebuild_app_refuses_when_the_stream_has_no_build(
    make_runtime, fake_platform
) -> None:
    """FR-S6-043: with no build to pin, nothing is submitted — the dispatcher would reject it."""
    platform = _dispatcher_platform(fake_platform, workflows={})
    runtime = make_runtime(backend=MockOperationBackend(), platform=platform)

    result = await runtime.call(
        "rebuild_app", _identity(), {"target": {"project": "demo"}, "app": "api"}
    )

    assert result["accepted"] is False
    assert "no build is registered for app 'api'" in result["error"]["message"]
    assert [call for call in platform.calls if call[0] == "create_workflow"] == []


async def test_rebuild_app_submits_and_returns_an_operation(
    make_runtime, fake_platform, settings: Settings
) -> None:
    """FR-S6-030/AC-S6-003: the trigger returns an asynchronous Operation."""
    platform = _dispatcher_platform(fake_platform)
    runtime = make_runtime(backend=_argo_backend(platform, settings), platform=platform)

    result = await runtime.call("rebuild_app", _identity(), {"target": {"project": "demo"}, "app": "api"})

    assert result["accepted"] is True
    operation = result["result"]
    assert operation["tool"] == "rebuild_app"
    assert operation["phase"] == "submitted"
    creates = [call for call in platform.calls if call[0] == "create_workflow"]
    assert len(creates) == 1


async def test_rebuild_app_resolves_coordinates_server_side(
    make_runtime, fake_platform, settings: Settings
) -> None:
    """FR-S6-043/Art. VIII: the URL/provider/secret/namespace are server-resolved."""
    platform = _dispatcher_platform(
        fake_platform, repo_url="https://dev.azure.com/acme/demo/_git/demo-api"
    )
    runtime = make_runtime(backend=_argo_backend(platform, settings), platform=platform)

    await runtime.call("rebuild_app", _identity(), {"target": {"project": "demo"}, "app": "api"})

    creates = [call for call in platform.calls if call[0] == "create_workflow"]
    # Submitted to the CI dispatcher namespace, never the app's CI namespace.
    assert creates[0][1] == settings.workflow_submit_namespace
    manifest = creates[0][2]
    assert manifest["kind"] == WORKFLOW_KIND
    assert manifest["spec"]["workflowTemplateRef"] == {"name": settings.build_dispatch_template}
    params = {p["name"]: p["value"] for p in manifest["spec"]["arguments"]["parameters"]}
    assert params["repo_url"] == "https://dev.azure.com/acme/demo/_git/demo-api"
    assert params["git_provider"] == "azure"  # inferred from the URL, not caller-set
    assert params["git_creds_secret"] == settings.build_git_creds_secret


async def test_rebuild_app_retry_pins_the_prior_build_revision(
    make_runtime, fake_platform, settings: Settings
) -> None:
    """FR-S6-031: a retry re-emits the dispatcher pinned to the prior revision."""
    platform = _dispatcher_platform(
        fake_platform,
        workflows={"ci-demo": [_build("api-build-1", revision="abc1234")]},
    )
    runtime = make_runtime(backend=_argo_backend(platform, settings), platform=platform)

    await runtime.call(
        "rebuild_app",
        _identity(),
        {"target": {"project": "demo"}, "app": "api", "build": "api-build-1"},
    )

    creates = [call for call in platform.calls if call[0] == "create_workflow"]
    params = {
        p["name"]: p["value"]
        for p in creates[0][2]["spec"]["arguments"]["parameters"]
    }
    assert params["revision"] == "abc1234"


async def test_rebuild_app_is_idempotent_on_the_key(
    make_runtime, fake_platform, settings: Settings
) -> None:
    """FR-S6-032: a repeated intent maps to the existing Operation."""
    platform = _dispatcher_platform(fake_platform)
    runtime = make_runtime(backend=_argo_backend(platform, settings), platform=platform)
    arguments = {"target": {"project": "demo"}, "app": "api", "idempotency_key": "k1"}

    first = await runtime.call("rebuild_app", _identity(), arguments)
    second = await runtime.call("rebuild_app", _identity(), arguments)

    assert first["result"]["operation_id"] == second["result"]["operation_id"]
    creates = [call for call in platform.calls if call[0] == "create_workflow"]
    assert len(creates) == 1


async def test_rebuild_app_without_a_key_dedups_on_the_derived_key(
    make_runtime, fake_platform, settings: Settings
) -> None:
    """FR-S8-032/AC-S8-005: a repeated intent with no caller key still dedups."""
    platform = _dispatcher_platform(fake_platform)
    runtime = make_runtime(backend=_argo_backend(platform, settings), platform=platform)
    arguments = {"target": {"project": "demo"}, "app": "api"}  # no idempotency_key

    first = await runtime.call("rebuild_app", _identity(), arguments)
    second = await runtime.call("rebuild_app", _identity(), arguments)

    assert first["result"]["operation_id"] == second["result"]["operation_id"]
    creates = [call for call in platform.calls if call[0] == "create_workflow"]
    assert len(creates) == 1
    # The derived key rides the workflow's idempotency label (never merely absent).
    assert creates[0][2]["metadata"]["labels"][settings.idempotency_label]


async def test_rebuild_app_never_submits_a_kpack_object(
    make_runtime, fake_platform, settings: Settings
) -> None:
    """FR-S6-010/AC-S6-004: only the dispatcher entry point is submitted."""
    platform = _dispatcher_platform(fake_platform)
    runtime = make_runtime(backend=_argo_backend(platform, settings), platform=platform)

    await runtime.call("rebuild_app", _identity(), {"target": {"project": "demo"}, "app": "api"})

    creates = [call for call in platform.calls if call[0] == "create_workflow"]
    assert len(creates) == 1
    manifest = creates[0][2]
    assert manifest["spec"]["workflowTemplateRef"]["name"] == settings.build_dispatch_template
    # No kpack resource (Image/Build CRD) is ever described.
    assert "kpack" not in json.dumps(manifest).lower()


async def test_rebuild_app_rejects_an_app_outside_the_tenant(
    make_runtime, fake_platform
) -> None:
    """FR-S6-023/Art. I: a caller outside the project is refused, nothing is submitted."""
    platform = _dispatcher_platform(fake_platform)
    runtime = make_runtime(backend=MockOperationBackend(), platform=platform)

    result = await runtime.call(
        "rebuild_app",
        _identity(tenant_grants=["other"]),
        {"target": {"project": "demo"}, "app": "api"},
    )

    assert result["accepted"] is False
    assert "project 'demo'" in result["denied_reason"]
    assert platform.calls == []


# -- M4: governance, scoping & safety (FR-S6-041/060) -----------------------


async def test_rebuild_app_is_rate_limited(
    make_runtime, fake_platform, settings: Settings
) -> None:
    """FR-S6-041: the mutating trigger is throttled, the second call denied."""
    platform = _dispatcher_platform(fake_platform)
    limiter = RateLimiter(window_seconds=60, max_requests=1)
    runtime = make_runtime(
        backend=_argo_backend(platform, settings), platform=platform, limiter=limiter
    )
    arguments = {"target": {"project": "demo"}, "app": "api"}

    first = await runtime.call("rebuild_app", _identity(), arguments)
    second = await runtime.call("rebuild_app", _identity(), arguments)

    assert first["accepted"] is True
    assert second["accepted"] is False
    assert "rate limit exceeded" in second["denied_reason"]
    creates = [call for call in platform.calls if call[0] == "create_workflow"]
    assert len(creates) == 1


async def test_a_build_read_emits_exactly_one_audit_event(
    make_runtime, fake_platform
) -> None:
    """FR-S6-060/AC-S6-005: every build read rides the one audited+spanned pipeline."""
    platform = fake_platform(workflows={"ci-demo": [_build("api-build-1")]})
    stream = io.StringIO()
    runtime = make_runtime(platform=platform, stream=stream)

    result = await runtime.call("list_builds", _identity(), {"app": "api"})

    assert result["accepted"] is True
    events = _events(stream)
    assert len(events) == 1
    assert events[-1]["tool"] == "list_builds"
    assert events[-1]["result_status"] == "succeeded"
    assert events[-1]["risk_tier"] == "read_only"


async def test_a_denied_build_trigger_is_audited_with_a_reason(
    make_runtime, fake_platform
) -> None:
    """FR-S6-060: a denied trigger is audited once with a reason, submitting nothing."""
    platform = _dispatcher_platform(fake_platform)
    stream = io.StringIO()
    runtime = make_runtime(platform=platform, stream=stream)

    await runtime.call(
        "rebuild_app",
        _identity(tenant_grants=["other"]),
        {"target": {"project": "demo"}, "app": "api"},
    )

    events = _events(stream)
    assert len(events) == 1
    assert events[-1]["tool"] == "rebuild_app"
    assert events[-1]["result_status"] == "denied"
    assert events[-1]["risk_tier"] == "mutating_snd"
    assert "project 'demo'" in events[-1]["reason"]


async def test_build_reads_are_not_rate_limited(make_runtime, fake_platform) -> None:
    """FR-S6-041: reads (read_only) are never throttled by the write limiter."""
    platform = fake_platform(workflows={"ci-demo": [_build("api-build-1")]})
    limiter = RateLimiter(window_seconds=60, max_requests=1)
    runtime = make_runtime(platform=platform, limiter=limiter)

    for _ in range(5):
        result = await runtime.call("list_builds", _identity(), {"app": "api"})
        assert result["accepted"] is True
