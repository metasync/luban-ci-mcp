"""``deployer``: generate the luban-ci-mcp GitOps deploy tree from ``deploy.yaml``.

This sub-package is intentionally independent of the server runtime
(``luban_ci_mcp``); it carries its own version so the deploy tool can evolve
without touching the server (S1.6, FR-S1.6-010/011).
"""

# Single source of truth for the deployer version. It is deliberately NOT derived
# from ``luban_ci_mcp.__version__`` and is tracked on its own changelog
# (``CHANGELOG.md`` in this package). Bump it here only.
__version__ = "0.1.0"
