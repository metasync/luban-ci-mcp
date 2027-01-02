"""Write capability handlers and the shared plan/apply renderer
(FR-S2-030 … FR-S2-041).

Every write is a catalog entry dispatched through ``Runtime.call`` (Art. I), so
policy, authorization, audit and tracing are inherited from S0. The server is a
**trigger + observer**: each handler submits a ``WorkflowTemplate`` and returns
an ``Operation`` immediately — it never provisions, mutates Git, or shells out
(Art. III).

``render_submission`` is the single place a submission is computed. Both
``render_plan`` and every mutating tool's ``dry_run`` path call it, so the plan
and the apply can never diverge (FR-S2-030/032).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from .contracts import IdentityContext, Precondition, RenderPlan, Target
from .identity import AuthorizationError, effective_target, principal_key
from .operations import (
    CLUSTER_LABEL,
    ENVIRONMENT_LABEL,
    PROJECT_LABEL,
    TOOL_LABEL,
    WorkflowSubmission,
)
from .platform import TargetRejected, resolve_cluster
from .readiness import require_platform_ready
from .tenancy import slugify_dns_label

if TYPE_CHECKING:  # pragma: no cover
    from .capabilities import Runtime

# --- parameter builders ----------------------------------------------------
#
# Each builder turns the bounded caller arguments (plus the target) into the
# WorkflowTemplate's parameters. Only the parameters the template declares are
# ever produced: no raw repository URL, namespace, or shell string can reach a
# submission (FR-S2-039, Art. VIII).


def _target(arguments: dict[str, Any]) -> Target | None:
    raw = arguments.get("target")
    return Target.model_validate(raw) if isinstance(raw, dict) else None


def _project(target: Target | None, arguments: dict[str, Any]) -> str:
    project = (target.project if target else None) or arguments.get("project")
    if not project:
        raise TargetRejected("a target project is required")
    return str(project)


def _environment(target: Target | None, arguments: dict[str, Any]) -> str:
    environment = (target.environment if target else None) or arguments.get("environment")
    return str(environment or "snd")


def _str(arguments: dict[str, Any], key: str, default: str = "") -> str:
    value = arguments.get(key)
    return str(value) if value is not None else default


def _common_git(arguments: dict[str, Any]) -> dict[str, str]:
    return {
        "git_organization": _str(arguments, "git_organization"),
        "git_provider": _str(arguments, "git_provider", "azure"),
    }


def _project_params(
    runtime: "Runtime", identity: IdentityContext, target: Target | None, arguments: dict
) -> dict[str, str]:
    environments = arguments.get("environments") or ["snd", "prd"]
    return {
        "project_name": _project(target, arguments),
        "environments": json.dumps(list(environments)),
        "developer_group": _str(arguments, "developer_group"),
        "admin_group": _str(arguments, "admin_group"),
        "registry_visibility": _str(arguments, "registry_visibility", "private"),
        **_common_git(arguments),
    }


def _app_name(arguments: dict[str, Any], default: str | None = None) -> str:
    app = arguments.get("app_name") or default
    if not app:
        raise TargetRejected("an 'app_name' is required")
    return str(app)


def _app_params(
    runtime: "Runtime", identity: IdentityContext, target: Target | None, arguments: dict
) -> dict[str, str]:
    return {
        "project_name": _project(target, arguments),
        "app_name": _app_name(arguments),
        "environment": _environment(target, arguments),
        "setup_source_repo": _str(arguments, "setup_source_repo", "yes"),
        **_common_git(arguments),
    }


def _platform_params(
    runtime: "Runtime", identity: IdentityContext, target: Target | None, arguments: dict
) -> dict[str, str]:
    return {
        "project_name": _project(target, arguments),
        "app_name": _app_name(arguments, "dagster-platform"),
        "environment": _environment(target, arguments),
        "setup_source_repo": _str(arguments, "setup_source_repo", "yes"),
        "register_in_gateway": _str(arguments, "register_in_gateway", "yes"),
        "dagster_gateway_project": _str(arguments, "dagster_gateway_project"),
        "dagster_gateway_app": _str(arguments, "dagster_gateway_app", "dagster-gateway"),
        "platform_access_groups": _str(arguments, "platform_access_groups", "dagster-access"),
        **_common_git(arguments),
    }


def _gateway_params(
    runtime: "Runtime", identity: IdentityContext, target: Target | None, arguments: dict
) -> dict[str, str]:
    return {
        "project_name": _project(target, arguments),
        "app_name": _app_name(arguments, "dagster-gateway"),
        "environment": _environment(target, arguments),
        **_common_git(arguments),
    }


def _code_location_params(
    runtime: "Runtime", identity: IdentityContext, target: Target | None, arguments: dict
) -> dict[str, str]:
    return {
        "project_name": _project(target, arguments),
        "app_name": _app_name(arguments),
        "environment": _environment(target, arguments),
        "setup_source_repo": _str(arguments, "setup_source_repo", "yes"),
        "dagster_platform_project": _str(arguments, "dagster_platform_project"),
        "dagster_platform_app": _str(arguments, "dagster_platform_app", "dagster-platform"),
        **_common_git(arguments),
    }


def _dbt_code_location_params(
    runtime: "Runtime", identity: IdentityContext, target: Target | None, arguments: dict
) -> dict[str, str]:
    params = _code_location_params(runtime, identity, target, arguments)
    params["default_env"] = _str(arguments, "default_env", "sandbox")
    return params


def _register_location_params(
    runtime: "Runtime", identity: IdentityContext, target: Target | None, arguments: dict
) -> dict[str, str]:
    return {
        "project_name": _project(target, arguments),
        "app_name": _app_name(arguments),
        "environment": _environment(target, arguments),
        "dagster_platform_project": _str(arguments, "dagster_platform_project"),
        "dagster_platform_app": _str(arguments, "dagster_platform_app", "dagster-platform"),
        **_common_git(arguments),
    }


def _register_platform_params(
    runtime: "Runtime", identity: IdentityContext, target: Target | None, arguments: dict
) -> dict[str, str]:
    return {
        "project_name": _project(target, arguments),
        "app_name": _app_name(arguments, "dagster-platform"),
        "environment": _environment(target, arguments),
        "dagster_gateway_project": _str(arguments, "dagster_gateway_project"),
        "dagster_gateway_app": _str(arguments, "dagster_gateway_app", "dagster-gateway"),
        "platform_access_groups": _str(arguments, "platform_access_groups", "dagster-access"),
        **_common_git(arguments),
    }


def _bootstrap_params(
    runtime: "Runtime", identity: IdentityContext, target: Target | None, arguments: dict
) -> dict[str, str]:
    """Org-scoped bring-up parameters, bounded and resolved server-side (FR-S3-021).

    ``git_organization`` is required (a caller value or the configured default);
    ``luban_provisioner_image`` is deliberately omitted — the template resolves it
    from ``luban-config`` itself, so no image string can be supplied here.
    """
    settings = runtime.settings
    organization = _str(arguments, "git_organization", settings.bootstrap_default_git_organization)
    if not organization:
        raise TargetRejected("a 'git_organization' is required for bootstrap_platform")
    return {
        "git_organization": organization,
        "git_provider": _str(arguments, "git_provider", settings.bootstrap_default_git_provider),
        "project_name": _str(arguments, "project_name", settings.bootstrap_project_name),
    }


def _promote_params(
    runtime: "Runtime", identity: IdentityContext, target: Target | None, arguments: dict
) -> dict[str, str]:
    """Bounded snd→prd promotion parameters (FR-S3.5-011).

    Only the parameters the promotion template declares are produced: a
    ``project_name`` (tenant-scoped) and ``app_name``, plus the server-resolved
    ``git_organization``/``git_provider``. No free-form URL, namespace, or shell
    string can reach the submission (Art. VIII). The environment is fixed to
    ``prd`` by the runtime (FR-S3.5-012); the template takes no environment
    parameter.
    """
    return {
        "project_name": _project(target, arguments),
        "app_name": _app_name(arguments),
        **_common_git(arguments),
    }


def _rebuild_app_name(arguments: dict[str, Any]) -> str:
    app = arguments.get("app") or arguments.get("app_name")
    if not app:
        raise TargetRejected("an 'app' is required")
    return str(app)


def _git_provider_from_url(repo_url: str) -> str:
    """Infer the CI provider from a repository URL (server-side, never caller-set)."""
    host = repo_url.lower()
    if any(marker in host for marker in ("visualstudio.com", "dev.azure.com")):
        return "azure"
    return "github"


def _resolve_build_repo_url(
    runtime: "Runtime",
    identity: IdentityContext,
    arguments: dict[str, Any],
    project: str,
    app: str,
) -> str:
    """Resolve an app's repository URL server-side from the registry (FR-S6-043).

    The ArgoCD Application (``<env>-<project>-<app>``) records the app's source
    repository, so the caller supplies only the ``app`` — never a URL. A caller
    from project X cannot resolve project Y's app because the tenant check in
    :func:`_rebuild_params` runs first.
    """
    target = _target(arguments)
    environment = _environment(target, arguments)
    client = runtime.platform_client(_resolve_cluster(runtime, identity, arguments))
    wanted = (
        f"{environment}-{slugify_dns_label(project)}-{slugify_dns_label(app)}"
    )
    for application in client.list_applications(runtime.settings.platform_argocd_namespace):
        metadata = application.get("metadata") or {}
        if metadata.get("name") != wanted:
            continue
        source = (application.get("spec") or {}).get("source") or {}
        repo_url = source.get("repoURL")
        if repo_url:
            return str(repo_url)
    raise TargetRejected(f"no repository coordinates are registered for app '{app}'")


def _rebuild_params(
    runtime: "Runtime", identity: IdentityContext, target: Target | None, arguments: dict
) -> dict[str, str]:
    """Bounded dispatcher parameters, resolved server-side (FR-S6-011/043).

    The caller supplies **intent** only — an ``app`` plus an optional ``ref`` (a
    rebuild) or a prior ``build`` (a retry). The repository URL, the git
    provider, the credential Secret, the namespace and the ``git_ref → revision``
    mapping are resolved server-side; no URL, namespace, revision or secret is
    accepted (Art. VIII). A caller outside the project is refused before any
    coordinate is resolved (Art. I).
    """
    settings = runtime.settings
    project = _project(target, arguments)
    if project not in identity.tenant_grants:
        raise AuthorizationError(
            f"principal '{identity.subject}' is not authorized for project '{project}'"
        )
    app = _rebuild_app_name(arguments)

    repo_url = _resolve_build_repo_url(runtime, identity, arguments, project, app)
    # The provider is derived from the resolved repository URL, never the caller:
    # no free-form value may reach the submission (FR-S6-043/031).
    provider = _git_provider_from_url(repo_url)
    git_ref = _str(arguments, "ref", "") or settings.build_default_git_ref

    # A retry pins the prior build's revision; a plain rebuild re-runs the app's
    # latest build revision for its app+ref stream. Either way the revision is
    # resolved server-side — the caller names an app/build, never a revision
    # (FR-S6-031/043). The dispatcher requires a concrete revision, so a stream
    # with no recorded build is refused here rather than submitted to fail.
    from .builds import resolve_build_revision, resolve_stream_revision

    cluster = _resolve_cluster(runtime, identity, arguments)
    build = arguments.get("build")
    if build:
        revision = resolve_build_revision(runtime, identity, app, str(build), cluster)
    else:
        revision = resolve_stream_revision(runtime, identity, app, git_ref, cluster)

    return {
        "repo_url": repo_url,
        "revision": revision,
        "app_name": app,
        "git_ref": git_ref,
        "git_provider": provider,
        "git_creds_secret": settings.build_git_creds_secret,
    }


@dataclass(frozen=True)
class WriteSpec:
    """A mutating capability: the template it submits and its parameter builder."""

    template: str
    steps: tuple[str, ...]
    build: Callable[["Runtime", IdentityContext, Target | None, dict], dict[str, str]]
    preconditions: tuple[Precondition, ...] = ()
    # Whether the template is a ClusterWorkflowTemplate (resolved cluster-wide)
    # rather than a namespaced WorkflowTemplate. Only the promotion template is
    # cluster-scoped; the reference must carry ``clusterScope`` for Argo to find
    # it (FR-S3.5-010, Art. III).
    cluster_scope: bool = False
    # Name of the ``Settings`` attribute holding the WorkflowTemplate to submit,
    # when the entry point is configuration-driven rather than fixed (FR-S6-051).
    # The dispatcher entry point re-emitted by ``rebuild_app`` is one such case.
    template_setting: str | None = None


# The declared precondition that a project-scoped write needs a bootstrapped
# platform (FR-S3-030/032). Declaring it here lets ``render_plan`` surface the
# ordering requirement without probing readiness; ``require_platform_ready``
# enforces it on the apply path.
PLATFORM_READY_PRECONDITION = Precondition(
    name="platform_bootstrapped",
    remedy="run 'bootstrap_platform' to bootstrap the shared platform infrastructure first",
)


WRITE_SPECS: dict[str, WriteSpec] = {
    "setup_project": WriteSpec(
        template="luban-project-setup-template",
        steps=("git-project-setup", "harbor-project-setup", "ci-infra-provision", "argocd-project"),
        build=_project_params,
        preconditions=(PLATFORM_READY_PRECONDITION,),
    ),
    "bootstrap_platform": WriteSpec(
        template="luban-infra-setup-template",
        steps=("init-ci-repo", "init-cd-repo", "write-status-marker"),
        build=_bootstrap_params,
    ),
    "setup_python_app": WriteSpec(
        template="luban-python-app-setup-template",
        steps=("generate-config", "provision-gitops-repo", "setup-argocd-app", "provision-source-repo"),
        build=_app_params,
    ),
    "setup_dagster_platform": WriteSpec(
        template="luban-dagster-platform-setup-template",
        steps=("generate-config", "provision-gitops-repo", "setup-argocd-app", "register-platform-in-gateway"),
        build=_platform_params,
    ),
    "setup_dagster_gateway": WriteSpec(
        template="luban-dagster-gateway-setup-template",
        steps=("generate-config", "provision-gitops-repo", "setup-argocd-app"),
        build=_gateway_params,
    ),
    "setup_dagster_code_location": WriteSpec(
        template="luban-dagster-code-location-setup-template",
        steps=("generate-config", "provision-gitops-repo", "setup-argocd-app", "register-code-location"),
        build=_code_location_params,
    ),
    "setup_dagster_dbt_code_location": WriteSpec(
        template="luban-dagster-dbt-starrocks-code-location-setup-template",
        steps=("generate-config", "provision-gitops-repo", "setup-argocd-app", "register-code-location"),
        build=_dbt_code_location_params,
    ),
    "register_location": WriteSpec(
        template="register-location-template",
        steps=("register-location",),
        build=_register_location_params,
    ),
    "register_platform": WriteSpec(
        template="register-platform-template",
        steps=("register-platform",),
        build=_register_platform_params,
    ),
    "promote": WriteSpec(
        template="luban-promotion-template",
        steps=("promote-snd-to-prd",),
        build=_promote_params,
        # The promotion template is a ClusterWorkflowTemplate (spec §7), so the
        # submission's ``workflowTemplateRef`` must be cluster-scoped.
        cluster_scope=True,
    ),
    # FR-S6-011: the trigger re-emits the CI **dispatcher** entry point — the
    # same WorkflowTemplate the GitHub sensor drives — so the CI pipeline and its
    # supersede/dedup run unchanged. The entry point is configuration-driven
    # (FR-S6-051); the server never submits kpack (Art. III).
    "rebuild_app": WriteSpec(
        template="",
        steps=("dispatch-build",),
        build=_rebuild_params,
        template_setting="build_dispatch_template",
    ),
}


def render_submission(
    runtime: "Runtime",
    tool: str,
    identity: IdentityContext,
    target: Target | None,
    arguments: dict[str, Any],
) -> WorkflowSubmission:
    """Compute the exact submission the apply path would perform (FR-S2-030).

    Read-only and side-effect-free: it resolves the cluster via a read-only
    registry lookup and never mutates the cluster or submits a workflow. The
    namespace and cluster are resolved server-side; a caller-supplied namespace is
    rejected (FR-S2-013, Art. VIII).
    """
    spec = WRITE_SPECS.get(tool)
    if spec is None:
        raise TargetRejected(f"'{tool}' is not a submit capability")
    if arguments.get("namespace") is not None:
        raise TargetRejected("a caller-supplied namespace is not accepted; it is resolved server-side")

    parameters = spec.build(runtime, identity, target, arguments)
    cluster = _resolve_cluster(runtime, identity, arguments)
    labels = _labels(runtime, identity, target, tool, arguments, parameters, cluster=cluster)
    # A configuration-driven entry point (the re-emitted dispatcher) resolves its
    # template from settings, so no template name is hardcoded and no caller value
    # can override it (FR-S6-051, Art. VIII).
    template = str(getattr(runtime.settings, spec.template_setting)) if spec.template_setting else spec.template
    return WorkflowSubmission(
        tool=tool,
        template=template,
        namespace=runtime.settings.workflow_submit_namespace,
        parameters=parameters,
        labels=labels,
        steps=spec.steps,
        cluster=cluster,
        cluster_scope=spec.cluster_scope,
    )


def _resolve_cluster(runtime: "Runtime", identity: IdentityContext, arguments: dict) -> str:
    requested = arguments.get("cluster")
    if requested is None:
        target = _target(arguments)
        requested = target.cluster if target else None
    return resolve_cluster(
        identity_clusters=identity.clusters,
        registry=runtime.cluster_registry(),
        requested=requested,
    )


def derived_idempotency_key(
    *,
    principal: str,
    tool: str,
    target: Target | None,
    cluster: str | None,
    parameters: dict[str, str],
) -> str:
    """A server-derived idempotency key for a write with no caller key (FR-S8-032).

    Computed from the **resolved invocation** — the principal, tool, target,
    cluster and the **bound parameters** — so a retry (on any replica) maps to
    the same ``Operation`` without caller cooperation. Deriving from the bound
    parameters (the built ``WorkflowSubmission`` parameters) rather than the raw
    arguments is what makes ``render_plan`` and its apply agree: the plan
    envelope and a direct tool call differ structurally, but both bind to the
    same parameters, so they derive the *same* key. The result is a hex digest,
    so it is always a valid label value (a raw principal may contain ``:``).
    """
    material = {
        "principal": principal,
        "tool": tool,
        "target": target.model_dump(mode="json") if target is not None else None,
        "cluster": cluster,
        "parameters": parameters,
    }
    blob = json.dumps(material, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:32]


def _labels(
    runtime: "Runtime",
    identity: IdentityContext,
    target: Target | None,
    tool: str,
    arguments: dict[str, Any],
    parameters: dict[str, str],
    *,
    cluster: str | None = None,
) -> dict[str, str]:
    settings = runtime.settings
    # Attribution is mandatory (FR-S3.5-051, Art. IX): an agent submission is
    # attributed to its distinct `agent:<name>` principal, any other to its
    # subject. A principal with neither is refused rather than submitted
    # anonymously.
    requester = principal_key(identity)
    if not requester or not requester.strip():
        raise TargetRejected(
            "a submission would lack attribution: the principal has no 'requested-by'"
        )
    labels = {
        settings.attribution_requested_by_label: requester,
        TOOL_LABEL: tool,
    }
    if identity.on_behalf_of:
        labels[settings.attribution_on_behalf_of_label] = identity.on_behalf_of
    # The resolved cluster is server-stamped so an Operation is reconstructible
    # from the workflow alone (FR-S4-040); a caller value can never override it.
    if cluster:
        labels[CLUSTER_LABEL] = cluster
    if target and target.project:
        labels[PROJECT_LABEL] = target.project
    if target and target.environment:
        labels[ENVIRONMENT_LABEL] = target.environment
    # The idempotency label is required-or-derived (FR-S8-032): a caller key is
    # honoured, and when none is given the server derives a stable key from the
    # resolved invocation (the bound parameters) so a plan and its apply — and a
    # cross-replica retry — dedup to one Operation.
    key = arguments.get("idempotency_key")
    labels[settings.idempotency_label] = (
        str(key)
        if key
        else derived_idempotency_key(
            principal=requester,
            tool=tool,
            target=target,
            cluster=cluster,
            parameters=parameters,
        )
    )
    return labels


def plan_payload(tool: str, submission: WorkflowSubmission, target: Target | None) -> dict[str, Any]:
    """The ``RenderPlan`` for a submission, shared by ``render_plan``/``dry_run``.

    The declared ``preconditions`` are static (FR-S3-032), so the plan needs no
    readiness probe while still telling the caller what the apply path will
    require.
    """
    spec = WRITE_SPECS.get(tool)
    plan = RenderPlan(
        tool=tool,
        template=submission.template,
        namespace=submission.namespace,
        cluster=submission.cluster,
        parameters=dict(submission.parameters),
        labels=dict(submission.labels),
        preconditions=list(spec.preconditions) if spec else [],
        target=target,
    )
    return plan.model_dump(mode="json", exclude_none=True)


def _effective_target(runtime: "Runtime", tool: str, arguments: dict) -> Target | None:
    """The tool's effective target, with a prod-tier environment pinned to ``prd``.

    Keeps the plan and the submission consistent with the environment the runtime
    authorizes against (FR-S3.5-012/015): a prod-tier capability is always shown
    as targeting ``prd`` even when the caller did not supply one.
    """
    target = _target(arguments)
    entry = runtime.catalog.get(tool)
    return effective_target(entry, target) if entry is not None else target


async def _render_plan(runtime: "Runtime", identity: IdentityContext, arguments: dict) -> dict:
    """FR-S2-030: return the plan for a submit capability, mutating nothing."""
    tool = str(arguments.get("tool") or "")
    if tool not in WRITE_SPECS:
        raise TargetRejected(f"'{tool}' is not a submit capability")
    target = _effective_target(runtime, tool, arguments)
    submission = render_submission(runtime, tool, identity, target, arguments)
    return plan_payload(tool, submission, target)


def _make_write_handler(tool: str) -> Callable[..., Any]:
    spec = WRITE_SPECS[tool]
    requires_platform = PLATFORM_READY_PRECONDITION in spec.preconditions

    async def handler(runtime: "Runtime", identity: IdentityContext, arguments: dict) -> dict:
        target = _effective_target(runtime, tool, arguments)
        submission = render_submission(runtime, tool, identity, target, arguments)
        if arguments.get("dry_run"):
            # FR-S2-032: identical to render_plan, and submits nothing. The
            # precondition is surfaced in the plan, not enforced (FR-S3-032).
            return plan_payload(tool, submission, target)
        if requires_platform:
            # FR-S3-030/031: fail fast before submitting when the platform is
            # authoritatively/heuristically not bootstrapped; never over-blocks.
            require_platform_ready(runtime, tool)
        operation = await runtime.backend.submit(
            tool=tool,
            target=target,
            steps=list(submission.steps),
            submission=submission,
        )
        return operation.model_dump(mode="json", exclude_none=True)

    return handler


WRITE_HANDLERS: dict[str, Callable[..., Any]] = {
    "render_plan": _render_plan,
    **{tool: _make_write_handler(tool) for tool in WRITE_SPECS},
}

__all__ = ["WRITE_HANDLERS", "WRITE_SPECS", "render_submission", "plan_payload"]
