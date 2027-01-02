"""Deterministic rendering of the deploy tree from the committed template.

The template ships as package data under ``templates/deploy/`` (committed app
code). Rendering walks it once for the shared ``base/`` files and once per
environment for the ``overlays/`` and ``argocd/`` files, substituting the
``__env__`` / ``__app__`` path tokens. Output is deterministic: templates are
iterated in sorted order, config maps are emitted with sorted keys, and nothing
time-dependent is written (FR-S1.6-035).
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from importlib import resources
from typing import Any

from jinja2 import Environment as JinjaEnvironment

from .config import DeployConfig

_TEMPLATE_PACKAGE = "luban_ci_mcp_deploy"
_TEMPLATE_PARTS = ("templates", "deploy")
_OVERLAY_DIR = "overlays/__env__"

# A single, immutable Jinja environment. autoescape is off (we emit YAML, not
# HTML); trailing newlines are preserved so files end cleanly.
_ENV = JinjaEnvironment(
    trim_blocks=True,
    lstrip_blocks=True,
    keep_trailing_newline=True,
    autoescape=False,
)


@dataclass(frozen=True)
class RenderedFile:
    """One generated file: a POSIX-style path relative to the tree root."""

    path: str
    content: str


def _template_root():
    root = resources.files(_TEMPLATE_PACKAGE)
    for part in _TEMPLATE_PARTS:
        root = root.joinpath(part)
    return root


def _iter_templates(subdir: str) -> Iterator[tuple[str, str]]:
    base = _template_root().joinpath(subdir)
    for entry in sorted(base.iterdir(), key=lambda item: item.name):
        if entry.name.endswith(".j2"):
            yield entry.name, entry.read_text(encoding="utf-8")


def _base_context(config: DeployConfig) -> dict[str, Any]:
    return {
        "app": config.app,
        "image": config.image,
        "image_repository": config.image.repository,
        "app_config": config.app_config,
        "gitops": config.gitops,
        "apiVersion": config.apiVersion,
    }


def _output_name(name: str, context: dict[str, Any]) -> str:
    stem = name[:-3] if name.endswith(".j2") else name
    return stem.replace("__env__", str(context.get("env_name", ""))).replace(
        "__app__", str(context["app"])
    )


def _render_one(name: str, text: str, context: dict[str, Any]) -> str:
    return _ENV.from_string(text).render(**context)


def render(config: DeployConfig) -> list[RenderedFile]:
    """Render the whole tree and return it as an ordered list of files."""
    base_context = _base_context(config)
    files: list[RenderedFile] = []

    for name, text in _iter_templates("base"):
        files.append(
            RenderedFile(
                path=f"base/{_output_name(name, base_context)}",
                content=_render_one(name, text, base_context),
            )
        )

    for env_name, environment in config.environments.items():
        context = {**base_context, "env_name": env_name, "env": environment}

        for name, text in _iter_templates(_OVERLAY_DIR):
            content = _render_one(name, text, context)
            # A template may opt out of an environment entirely (e.g. a grant
            # that only applies to a sandbox): a blank render emits no file, so
            # the overlay's kustomization need not list it for every env.
            if not content.strip():
                continue
            files.append(
                RenderedFile(
                    path=f"overlays/{env_name}/{_output_name(name, context)}",
                    content=content,
                )
            )

        for name, text in _iter_templates("argocd"):
            files.append(
                RenderedFile(
                    path=f"argocd/{_output_name(name, context)}",
                    content=_render_one(name, text, context),
                )
            )

    return files
