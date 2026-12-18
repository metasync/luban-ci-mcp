"""Tenant scoping (FR-S1-040 … FR-S1-042).

The read ServiceAccount can see *broadly* (all `ci-*` namespaces, `argocd`,
`luban-ci`), so the server — not Kubernetes RBAC — narrows every result to the
caller's tenant grants. This is deliberately coarse: the platform stays the
source of truth for authorization beyond tenant narrowing (Art. II).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .contracts import IdentityContext


def slugify_dns_label(value: str) -> str:
    """Port of the dispatcher's slug rule so reads and CI agree (FR-S1-041)."""
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower())
    return re.sub(r"-+", "-", slug).strip("-")


def project_to_namespaces(project: str, environment: str | None = None) -> list[str]:
    """`ci-<slug(project)>` / `<env>-<slug(project)>` (FR-S1-041)."""
    slug = slugify_dns_label(project)
    if not slug:
        return []
    if environment is not None:
        return [f"ci-{slug}", f"{environment}-{slug}"]
    return [f"ci-{slug}", f"snd-{slug}", f"prd-{slug}"]


@dataclass(frozen=True)
class TenantScope:
    """The caller's granted projects and environments, used to narrow reads."""

    projects: tuple[str, ...]
    environments: tuple[str, ...]

    @classmethod
    def from_identity(cls, identity: IdentityContext) -> "TenantScope":
        return cls(
            projects=tuple(identity.tenant_grants),
            environments=tuple(identity.environments),
        )

    def allowed_namespaces(self) -> set[str]:
        environments: tuple[str, ...] = self.environments or ("snd", "prd")
        namespaces: set[str] = set()
        for project in self.projects:
            for environment in environments:
                namespaces.update(project_to_namespaces(project, environment))
        return namespaces

    def allows_namespace(self, namespace: str) -> bool:
        return namespace in self.allowed_namespaces()
