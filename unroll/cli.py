"""The `unroll` command (also `python -m unroll`).

    unroll serve      run the local server: the /v1 API and the phone vote page on this computer
    unroll health     ask a server (local or hosted) whether it is up
    unroll --version
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from ._version import __version__

SERVE_HELP = """\
Run the local Unroll server: the full /v1 job API plus the phone vote page, standard library only.
Phones on the same Wi-Fi open the vote links it hands out. Jobs, pairs and votes are stored in --data.

Vote pages and vote calls are open to anyone who can reach the port; they never need a key.
Lab calls (create, list, read and delete jobs, upload files, results, the vote feed) need one of:
  - no key set: the call comes from a program on this computer (http://127.0.0.1:<port>), not
    through a proxy or tunnel. Phones and laptops on the Wi-Fi can vote but cannot read your jobs.
  - UNROLL_SERVE_KEY (or --key) set: the call sends "Authorization: Bearer <key>", from anywhere.
Requests must name this server in their Host header (see docs/SDK.md, "Who can reach it")."""


def _serve(args: argparse.Namespace) -> int:
    from .server import make_server

    key = args.key or os.environ.get("UNROLL_SERVE_KEY") or None
    data = Path(args.data).resolve()
    try:
        server = make_server(args.host, args.port, data, args.public_url, key, quiet=args.quiet)
    except ValueError as e:
        print(f"unroll serve: {e}", file=sys.stderr)
        return 2
    except OSError as e:
        print(f"unroll serve: cannot listen on {args.host}:{args.port} ({e.strerror or e}). "
              f"Is another server using that port? Try --port {args.port + 1}.", file=sys.stderr)
        return 1
    public = server.RequestHandlerClass.public_url  # type: ignore[attr-defined]
    local = f"http://127.0.0.1:{server.server_address[1]}"
    print(f"Unroll local server {__version__}")
    print(f"  API        {local}/v1   (health: {local}/v1/health)")
    if public != local:
        where = "the address you gave" if args.public_url else "same Wi-Fi only"
        print(f"  Phones     {public}   (vote links use this address: {where})")
    print(f"  Lab page   {local}/   (open jobs, their vote links and QR codes)")
    print(f"  Data       {data}")
    print("  Auth       " + ("API key required for lab calls" if key else
                             "no key: lab calls only from this computer; anyone who can reach the port can vote"))
    if args.public_url and not key:
        print("  Warning    --public-url without a key: lab calls through an HTTP proxy or tunnel are refused, but a raw")
        print("             TCP tunnel looks like this computer. Set UNROLL_SERVE_KEY when the address is public.")
    print("Stop with Ctrl+C.", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        server.server_close()
    return 0


def _health(args: argparse.Namespace) -> int:
    from .client import Client
    from .errors import UnrollError

    try:
        info = Client(args.url, timeout=10, retries=1).health()
    except UnrollError as e:
        print(f"unroll health: {e}", file=sys.stderr)
        return 1
    info.pop("limits", None)
    print(json.dumps(info, indent=2))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="unroll", description="Unroll: live human feedback for AI training. Pairs in, people's votes out.",
        epilog="Python API: import unroll; job = unroll.judge(pairs, ask='Which is better?'). Docs: docs/SDK.md, docs/API.md")
    parser.add_argument("--version", action="version", version=f"unroll {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="command")

    serve = sub.add_parser("serve", help="run the local server (API + phone vote page)", description=SERVE_HELP,
                           formatter_class=argparse.RawDescriptionHelpFormatter)
    serve.add_argument("--host", default="0.0.0.0",
                       help="address to listen on (default 0.0.0.0: phones on the same Wi-Fi can join; 127.0.0.1: this computer only)")
    serve.add_argument("--port", type=int, default=8800, help="port (default 8800)")
    serve.add_argument("--data", default="unroll-data", help="folder for the database and uploaded files (default ./unroll-data)")
    serve.add_argument("--public-url", default=None,
                       help="address put in vote links, e.g. a tunnel's https URL (default: http://<LAN address>:<port>)")
    serve.add_argument("--key", default=None, help="require this API key for lab-side calls (prefer UNROLL_SERVE_KEY: "
                                                   "a key on the command line is visible to other programs)")
    serve.add_argument("--quiet", action="store_true", help="do not log every request")
    serve.set_defaults(func=_serve)

    health = sub.add_parser("health", help="check that a server is up")
    health.add_argument("url", nargs="?", default=None,
                        help="server address (default: $UNROLL_BASE_URL, else the hosted API if $UNROLL_API_KEY is set, "
                             "else http://127.0.0.1:8800)")
    health.set_defaults(func=_health)

    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 0
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
