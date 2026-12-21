"""Versioning guarantees — one source of truth per package (FR-S1.6-010/011).

The distribution/server version lives *only* in ``luban_ci_mcp.__version__``;
``pyproject.toml`` reads it (it must not carry a second, drift-prone literal).
The deployer's independence from the server is covered by the isolation tests in
``tests/deployment/test_generator.py``.
"""

import tomllib
from pathlib import Path

import luban_ci_mcp

REPO_ROOT = Path(__file__).resolve().parents[2]


def _pyproject() -> dict:
    return tomllib.loads((REPO_ROOT / "pyproject.toml").read_text())


def test_pyproject_has_no_static_version() -> None:
    """The server version has a single source of truth: the package constant."""
    project = _pyproject()["project"]
    assert "version" not in project  # no duplicated literal to drift out of sync
    assert "version" in project["dynamic"]


def test_distribution_version_is_read_from_the_server_package() -> None:
    """Hatchling derives the version from ``luban_ci_mcp.__init__.__version__``."""
    declared = _pyproject()["tool"]["hatch"]["version"]["path"]
    assert declared == "src/luban_ci_mcp/__init__.py"
    assert isinstance(luban_ci_mcp.__version__, str)
    assert luban_ci_mcp.__version__
