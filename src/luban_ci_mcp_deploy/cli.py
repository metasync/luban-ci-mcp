"""``deployer`` command-line interface.

Sub-commands:
  * ``init``   — render the deploy tree; fail if it already exists (use ``-f``).
  * ``render`` — render the deploy tree in place (the primitive).
  * ``diff``   — compare the existing tree against a fresh render; write nothing.

The CLI never runs ``git`` (AC-S1.6-009).
"""

from __future__ import annotations

import argparse
import sys

from . import __version__
from .commands import diff_tree, init_tree, render_tree, resolve_output
from .config import ConfigError, load_config


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="deployer",
        description="Generate the luban-ci-mcp GitOps deploy tree from deploy.yaml.",
    )
    parser.add_argument("--version", action="version", version=__version__)

    config_help = "config file to use (default: deploy.yaml)"
    output_help = "app-gitops working directory (overrides deploy.yaml:output)"

    # Common flags are accepted both before and after the sub-command. On the
    # sub-parsers the default is SUPPRESS so an absent flag does not clobber a
    # value already parsed at the top level.
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("-c", "--config", default=argparse.SUPPRESS, help=config_help)
    common.add_argument("-o", "--output", default=argparse.SUPPRESS, help=output_help)

    parser.add_argument("-c", "--config", default=None, help=config_help)
    parser.add_argument("-o", "--output", default=None, help=output_help)

    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser(
        "init", parents=[common], help="render the deploy tree (fail if it exists)"
    )
    init.add_argument(
        "-f", "--force", action="store_true", help="overwrite an existing deploy tree"
    )
    sub.add_parser("render", parents=[common], help="render the deploy tree in place")
    sub.add_parser("diff", parents=[common], help="diff the existing tree vs a fresh render")

    return parser


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)

    try:
        config = load_config(getattr(args, "config", None))
    except ConfigError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    output = resolve_output(config, getattr(args, "output", None))

    if args.command == "init":
        return init_tree(config, output, force=args.force)
    if args.command == "render":
        render_tree(config, output)
        return 0
    if args.command == "diff":
        return diff_tree(config, output)
    return 2  # pragma: no cover - argparse enforces a sub-command


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
