"""`hermes sift-fetch setup | status | stop`."""
from __future__ import annotations

import json
import time

from . import sidecar


def setup_parser(parser) -> None:
    subs = parser.add_subparsers(dest="sift_fetch_command")
    setup = subs.add_parser("setup", help="Install the server's environment, models and Chromium now "
                                          "(otherwise this happens on the first web_extract)")
    setup.add_argument("--accelerator", choices=["auto", "gpu", "cpu"],
                       help="override the accelerator setting for this setup")
    setup.add_argument("--start", action="store_true", help="start the server when done")
    subs.add_parser("status", help="Show setup and server state")
    subs.add_parser("stop", help="Stop the server (it starts again on the next web_extract)")


def handler(ctx):
    def run(args) -> int:
        command = getattr(args, "sift_fetch_command", None) or "status"
        if not sidecar.supported():
            print("The managed sift-fetch server is not supported on this OS yet "
                  "(set the service_url setting to use an existing server).")
            return 1
        settings = sidecar.Settings.from_ctx(ctx, getattr(args, "accelerator", None))
        if command == "setup":
            try:
                sidecar.prepare(settings, echo=lambda msg: print(f"sift-fetch: {msg}", flush=True))
            except Exception as exc:
                print(f"sift-fetch: setup failed: {exc}")
                return 1
            if args.start:
                import asyncio
                try:
                    base, _ = asyncio.run(sidecar.ensure_server(settings, wait=180))
                except sidecar.NotReady as exc:
                    print(f"sift-fetch: {exc}")
                    return 1
                print(f"sift-fetch: server up at {base}")
            return 0
        if command == "stop":
            print("sift-fetch: stopped" if sidecar.stop() else "sift-fetch: not running")
            return 0
        report = sidecar.status(settings)
        server = report["server"]
        if server:
            server["uptime_s"] = round(time.time() - server.pop("started", time.time()))
        print(json.dumps(report, indent=2, default=str))
        return 0

    return run
