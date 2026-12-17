"""Entry point for ``luban-ci-mcp-server``."""

from __future__ import annotations

import argparse
import asyncio
import logging

from . import __version__
from .bridge import REMOTE_URL_ENV, resolve_token, run_bridge
from .config import get_settings
from .server import build_server


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="luban-ci-mcp-server", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--log-level", default="INFO")
    sub = parser.add_subparsers(dest="command")

    serve = sub.add_parser("serve", help="run the MCP server")
    serve.add_argument("--transport", choices=["stdio", "streamable-http"], default=None)
    serve.add_argument("--host", default=None)
    serve.add_argument("--port", type=int, default=None)

    bridge = sub.add_parser("bridge", help="run the local stdio bridge to a remote server")
    bridge.add_argument("--url", default=None)
    bridge.add_argument("--token", default=None)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    logging.basicConfig(level=getattr(logging, args.log_level.upper(), logging.INFO))

    command = args.command or "serve"
    settings = get_settings()

    if command == "bridge":
        remote_url = args.url or settings.resource_server_url
        if not remote_url:
            import os

            remote_url = os.environ.get(REMOTE_URL_ENV)
        if not remote_url:
            parser.error(f"no remote URL; pass --url or set {REMOTE_URL_ENV}")
        token = resolve_token(args.token)
        asyncio.run(run_bridge(settings, token=token, remote_url=remote_url))
        return 0

    overrides = {
        k: v
        for k, v in {
            "transport": args.transport,
            "host": args.host,
            "port": args.port,
        }.items()
        if v is not None
    }
    if overrides:
        import os

        for key, value in overrides.items():
            os.environ[f"LUBAN_CI_MCP_{key.upper()}"] = str(value)
        get_settings.cache_clear()
        settings = get_settings()

    server = build_server(settings)
    if settings.transport == "stdio":
        import asyncio as _asyncio

        _asyncio.run(server.run_stdio_async())
    else:
        server.run("streamable-http", host=settings.host, port=settings.port)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
