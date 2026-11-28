"""API keys of the hosted Unroll API. Keys are never printed; the Worker only ever sees their SHA-256 hashes.

    python api/keys.py new --name founder            make a key, save it to ~/.unroll_api_key (refuses to overwrite)
    python api/keys.py new --name ci --out PATH      ... or to another file
    python api/keys.py list                          names and hash prefixes of the keys in the registry
    python api/keys.py revoke --name ci              remove a key from the registry (then run push)
    python api/keys.py push                          send the hashed list to the Worker as the API_KEYS secret
    python api/keys.py dev-vars                      write api/.dev.vars for `wrangler dev` with the public dev key

The registry (~/.unroll_api_key_hashes.json) holds only names, hashes and dates, never a key. A key is
"unr_" + 43 random URL-safe characters (256 bits from the secrets module).

The dev key, for local `wrangler dev` and tests only, is the public string DEV_KEY below: it is not a secret and is
never accepted by the deployed Worker (push only sends the registry).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

API_DIR = Path(__file__).resolve().parent
REGISTRY = Path.home() / ".unroll_api_key_hashes.json"
DEFAULT_OUT = Path.home() / ".unroll_api_key"
DEV_KEY = "unroll-dev-key-not-a-secret"


def digest(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()


def load() -> list[dict]:
    return json.loads(REGISTRY.read_text(encoding="utf-8")) if REGISTRY.is_file() else []


def save(entries: list[dict]) -> None:
    REGISTRY.write_text(json.dumps(entries, indent=1) + "\n", encoding="utf-8")


def cmd_new(args: argparse.Namespace) -> int:
    out = Path(args.out).expanduser()
    if out.exists() and not args.force:
        print(f"{out} already exists; not overwriting it (pass --force to replace that key)", file=sys.stderr)
        return 1
    entries = load()
    if any(e["name"] == args.name for e in entries):
        print(f"a key named {args.name!r} is already in the registry; revoke it first or pick another name", file=sys.stderr)
        return 1
    key = "unr_" + secrets.token_urlsafe(32)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(key + "\n", encoding="utf-8")
    if os.name != "nt":
        out.chmod(0o600)
    entries.append({"name": args.name, "sha256": digest(key),
                    "created": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    save(entries)
    print(f"made key {args.name!r} (hash {digest(key)[:8]}...), saved to {out}")
    print("Now run:  python api/keys.py push")
    return 0


def cmd_list(_: argparse.Namespace) -> int:
    for e in load():
        print(f"{e['name']:<16} {e['sha256'][:8]}...  {e.get('created', '')}")
    return 0


def cmd_revoke(args: argparse.Namespace) -> int:
    entries = load()
    kept = [e for e in entries if e["name"] != args.name]
    if len(kept) == len(entries):
        print(f"no key named {args.name!r}", file=sys.stderr)
        return 1
    save(kept)
    print(f"removed {args.name!r} from the registry. Now run:  python api/keys.py push")
    return 0


def cmd_push(_: argparse.Namespace) -> int:
    entries = [{"name": e["name"], "sha256": e["sha256"]} for e in load()]
    if not entries:
        print("the registry is empty: make a key first (python api/keys.py new --name ...)", file=sys.stderr)
        return 1
    exe = "npx.cmd" if os.name == "nt" else "npx"
    # the hashed list goes to wrangler on standard input, never on a command line
    done = subprocess.run([exe, "-y", "wrangler@4", "secret", "put", "API_KEYS"], cwd=API_DIR,
                          input=json.dumps(entries), text=True)
    if done.returncode == 0:
        print(f"API_KEYS set: {len(entries)} key hash(es)")
    return done.returncode


def cmd_dev_vars(_: argparse.Namespace) -> int:
    path = API_DIR / ".dev.vars"
    value = json.dumps([{"name": "dev", "sha256": digest(DEV_KEY)}], separators=(",", ":"))
    path.write_text(f"API_KEYS='{value}'\n", encoding="utf-8")     # single quotes: dotenv keeps the JSON as is
    print(f"wrote {path} (dev key: {DEV_KEY!r}, public, for wrangler dev only)")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("new", help="make a key and save it to a file")
    p.add_argument("--name", required=True)
    p.add_argument("--out", default=str(DEFAULT_OUT))
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_new)
    sub.add_parser("list", help="list the registry").set_defaults(func=cmd_list)
    p = sub.add_parser("revoke", help="remove a key from the registry")
    p.add_argument("--name", required=True)
    p.set_defaults(func=cmd_revoke)
    sub.add_parser("push", help="set the API_KEYS secret from the registry").set_defaults(func=cmd_push)
    sub.add_parser("dev-vars", help="write api/.dev.vars for local wrangler dev").set_defaults(func=cmd_dev_vars)
    args = ap.parse_args()
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
