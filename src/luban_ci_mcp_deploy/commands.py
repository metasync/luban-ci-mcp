"""Command implementations for ``deployer`` (``render`` / ``init`` / ``diff``).

The CLI writes the tree only — it performs **no git operations** (AC-S1.6-009).
The rendered tree lives in the app-gitops working directory; committing/pushing
it is the operator's or CI's job.
"""

from __future__ import annotations

import difflib
import shutil
import sys
from pathlib import Path

from .config import DeployConfig
from .render import RenderedFile, render


def resolve_output(config: DeployConfig, cli_output: str | None) -> Path:
    """Resolve the app-gitops working directory.

    Precedence: ``-o/--output`` > ``deploy.yaml:output`` > ``../<app>-gitops``
    (FR-S1.6-040).
    """
    if cli_output:
        return Path(cli_output)
    if config.output:
        return Path(config.output)
    return Path(f"../{config.app}-gitops")


def tree_root(output: Path, config: DeployConfig) -> Path:
    """The generated deploy tree lives at ``<output>/<gitops.path>``."""
    return output / config.gitops.path


def _write(files: list[RenderedFile], root: Path) -> None:
    root.mkdir(parents=True, exist_ok=True)
    for file in files:
        target = root / file.path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(file.content, encoding="utf-8")


def _read(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


def render_tree(config: DeployConfig, output: Path) -> Path:
    """Write the rendered tree into ``<output>``; returns the tree root."""
    root = tree_root(output, config)
    _write(render(config), root)
    return root


def init_tree(config: DeployConfig, output: Path, *, force: bool) -> int:
    """``init``: render the tree, refusing an existing one unless ``force``."""
    root = tree_root(output, config)
    if root.exists():
        if not force:
            print(
                f"error: deploy tree already exists at {root}; "
                f"pass -f/--force to overwrite or use `diff` to compare",
                file=sys.stderr,
            )
            return 1
        shutil.rmtree(root)
    _write(render(config), root)
    return 0


def diff_tree(config: DeployConfig, output: Path) -> int:
    """``diff``: report differences between the existing and rendered trees.

    Writes nothing. Exits 0 when identical, 1 when they differ (or the tree is
    absent).
    """
    root = tree_root(output, config)
    expected = {file.path: file.content for file in render(config)}

    if not root.exists():
        print(f"error: no existing deploy tree at {root}", file=sys.stderr)
        return 1

    actual = _read(root)
    differences: list[str] = []
    for path in sorted(set(expected) | set(actual)):
        before = actual.get(path)
        after = expected.get(path)
        if before == after:
            continue
        differences.extend(
            difflib.unified_diff(
                (before or "").splitlines(keepends=True),
                (after or "").splitlines(keepends=True),
                fromfile=f"existing/{path}",
                tofile=f"rendered/{path}",
            )
        )

    if not differences:
        print("no differences")
        return 0

    sys.stdout.write("".join(differences))
    if not differences[-1].endswith("\n"):
        sys.stdout.write("\n")
    return 1
