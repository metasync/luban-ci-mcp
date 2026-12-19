"""``deployer``: generate the luban-ci-mcp GitOps deploy tree from ``deploy.yaml``.

This sub-package is intentionally independent of the server runtime
(``luban_ci_mcp``); it carries its own version so the deploy tool can evolve
without touching the server (S1.6, FR-S1.6-010/011).
"""

__version__ = "0.1.0"
