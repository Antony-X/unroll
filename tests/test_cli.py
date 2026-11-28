"""The `unroll` command (python -m unroll): help, version, health, and a clear message when the port is taken."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import unittest

from tests._support import REPO, LocalServer, free_port

import unroll


def cli(*args: str, timeout: float = 60) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if not k.startswith("UNROLL_")}
    return subprocess.run([sys.executable, "-m", "unroll", *args], cwd=str(REPO), env=env, capture_output=True,
                          text=True, timeout=timeout)


class Cli(unittest.TestCase):
    def test_help_and_version(self) -> None:
        r = cli("--help")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn("serve", r.stdout)
        self.assertIn("health", r.stdout)
        r = cli("--version")
        self.assertEqual((r.returncode, r.stdout.strip()), (0, f"unroll {unroll.__version__}"))
        r = cli("serve", "--help")
        self.assertEqual(r.returncode, 0, r.stderr)
        for flag in ("--host", "--port", "--data", "--public-url", "--key", "--quiet"):
            self.assertIn(flag, r.stdout)

    def test_health(self) -> None:
        with LocalServer() as srv:
            r = cli("health", srv.url)
        self.assertEqual(r.returncode, 0, r.stderr)
        info = json.loads(r.stdout)
        self.assertEqual((info["ok"], info["backend"], info["version"]), (True, "local", unroll.__version__))
        r = cli("health", f"http://127.0.0.1:{free_port(8900)}")
        self.assertEqual(r.returncode, 1)
        self.assertIn("cannot reach", r.stderr)

    def test_a_taken_port_is_reported_not_stolen(self) -> None:
        port = free_port()
        with socket.socket() as holder:
            holder.bind(("127.0.0.1", port))
            holder.listen()
            r = cli("serve", "--host", "127.0.0.1", "--port", str(port), "--data", str(REPO / ".no-such-data"), timeout=30)
        self.assertEqual(r.returncode, 1)
        self.assertIn("cannot listen", r.stderr)
        self.assertIn(f"--port {port + 1}", r.stderr)


if __name__ == "__main__":
    unittest.main()
