"""``deploy.yaml`` model and loader.

The config is the single source of truth for the generated GitOps tree. It is
validated strictly and fails **closed** (Art. VII/VIII): unknown keys, missing
required keys, bad types, or zero environments all raise ``ConfigError``.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

DEFAULT_CONFIG_FILENAME = "deploy.yaml"

# An image digest as the registry reports it (FR-S8-022): the immutable pin a
# promotion references instead of a movable tag.
_DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")


def _check_digest(value: str | None) -> str | None:
    if value is not None and not _DIGEST_RE.match(value):
        raise ValueError("digest must be 'sha256:' followed by 64 lowercase hex digits")
    return value


class ConfigError(Exception):
    """Raised when the deploy config is missing or invalid."""


class Image(BaseModel):
    model_config = ConfigDict(extra="forbid")

    registry: str
    namespace: str
    name: str
    tag: str = "0.2.0"
    # S8: the immutable digest captured from the pushed artifact (FR-S8-020/022).
    # When set, the render pins `repo@sha256:…` and the tag is not used.
    digest: str | None = None

    @field_validator("digest")
    @classmethod
    def _valid_digest(cls, value: str | None) -> str | None:
        return _check_digest(value)

    @property
    def repository(self) -> str:
        return f"{self.registry}/{self.namespace}/{self.name}"


class GitOps(BaseModel):
    model_config = ConfigDict(extra="forbid")

    repo: str
    path: str = "deploy"
    revision: dict[str, str]


class Sync(BaseModel):
    model_config = ConfigDict(extra="forbid")

    automated: bool = False
    prune: bool = True
    selfHeal: bool = True


class Environment(BaseModel):
    model_config = ConfigDict(extra="forbid")

    namespace: str
    host: str
    tag: str
    # S8: this environment's immutable digest, captured from the pushed artifact
    # (FR-S8-021). When set it overrides `image.digest` for the overlay, so an
    # env is pinned to the exact bits the gate verified.
    digest: str | None = None
    replicas: int = 1
    app_config: dict[str, str] = Field(default_factory=dict)
    sync: Sync = Field(default_factory=Sync)
    # A sandbox environment runs with authentication disabled, so every request
    # is made by the single synthetic development identity. Under the S4
    # per-cluster impersonation model that identity must be impersonated under
    # the server SA and itself granted the read RBAC (register-cluster.md §5);
    # naming it here renders those two env-scoped grants. Unset for any
    # environment that authenticates real principals (e.g. prd).
    impersonate_caller: str | None = None
    # The name of a pre-existing Secret in this environment's namespace whose
    # keys are injected into the server as environment variables (an optional
    # `envFrom` secretRef). It carries the service credential the policy-center
    # approval/policy provider presents (FR-S8-031/050) without that secret ever
    # landing in the ConfigMap or in Git. The Secret is created out-of-band and
    # is never rendered by this deployer.
    secret_ref: str | None = None

    @field_validator("digest")
    @classmethod
    def _valid_digest(cls, value: str | None) -> str | None:
        return _check_digest(value)

    @field_validator("replicas")
    @classmethod
    def _replicas_is_positive(cls, value: int) -> int:
        if value < 1:
            raise ValueError("replicas must be >= 1")
        return value


class DeployConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    apiVersion: str = "luban/v1"
    app: str
    image: Image
    gitops: GitOps
    output: str | None = None
    app_config: dict[str, str] = Field(default_factory=dict)
    environments: dict[str, Environment]

    @field_validator("environments")
    @classmethod
    def _at_least_one_environment(
        cls, value: dict[str, Environment]
    ) -> dict[str, Environment]:
        if not value:
            raise ValueError("at least one environment is required")
        return value

    @model_validator(mode="after")
    def _revision_covers_every_environment(self) -> DeployConfig:
        missing = [name for name in self.environments if name not in self.gitops.revision]
        if missing:
            raise ValueError(
                "gitops.revision is missing entries for environment(s): " + ", ".join(missing)
            )
        return self


def load_config(path: str | None = None) -> DeployConfig:
    """Load and validate the deploy config.

    ``path`` selects the file (``-c/--config``); the default is ``deploy.yaml``
    in the current directory. A missing file or any validation failure raises
    ``ConfigError`` so the CLI can exit non-zero with a clear message.
    """
    target = Path(path) if path else Path(DEFAULT_CONFIG_FILENAME)
    if not target.is_file():
        raise ConfigError(f"config file not found: {target}")

    try:
        raw = yaml.safe_load(target.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ConfigError(f"invalid YAML in {target}: {exc}") from exc

    if not isinstance(raw, dict):
        raise ConfigError(f"{target} must contain a YAML mapping at the top level")

    try:
        return DeployConfig.model_validate(raw)
    except ValidationError as exc:
        raise ConfigError(f"invalid deploy config in {target}:\n{exc}") from exc
