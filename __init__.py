"""sift-fetch for Hermes Agent: web_extract through a sift-fetch server that the plugin sets up and runs
itself (or an existing one, see the service_url setting). The plugin code is in hermes_plugin/; the
server is the sift_fetch package in src/, run from its own Python environment."""
from __future__ import annotations


def register(ctx) -> None:
    from .hermes_plugin import cli  # ty: ignore[import-not-found]
    from .hermes_plugin.provider import SiftFetchProvider  # ty: ignore[import-not-found]

    ctx.register_web_search_provider(SiftFetchProvider(ctx))
    ctx.register_cli_command(name="sift-fetch", help="Set up, check or stop the local sift-fetch server",
                             setup_fn=cli.setup_parser, handler_fn=cli.handler(ctx))
