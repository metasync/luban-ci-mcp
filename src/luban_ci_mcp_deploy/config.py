"""``deploy.yaml`` model and loader.

The config is the single source of truth for the generated GitOps tree. It is
validated strictly and fails **closed** (Art. VII/VIII): unknown keys, missing
required keys, bad types, or zero environments all raise ``ConfigError``.
"""

from __future__ import annotations

from pathlib import Path

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

DEFAULT_CONFIG_FILENAME = "deploy.yaml"


class ConfigError(Exception):
    """Raised when the deploy config is missing or invalid."""


class Image(BaseModel):
    model_config = ConfigDict(extra="forbid")

    registry: str
    namespace: str
    name: str
    tag: str = "0.2.0"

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
