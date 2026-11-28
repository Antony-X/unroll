"""Test helpers: free ports, a local `unroll serve` in a subprocess, small media files made in memory.

Votes in these tests are cast through the API by clearly named test raters ("test-rater-..."), only in test code.
"""
from __future__ import annotations

import io
import math
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time
import wave
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

import unroll  # noqa: E402

DEMO_IMG = REPO / "run" / "rounds" / "demo" / "img"


def free_port(start: int = 8800, span: int = 200) -> int:
    """The first port from `start` up that nothing listens on (the machine's other servers use 8000, 8765, 8766)."""
    for port in range(start, start + span):
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"no free port in {start}..{start + span}")


def wav_tone(freq: float, seconds: float = 0.5, rate: int = 8000) -> bytes:
    """A short sine tone as WAV bytes (test media, not a vote)."""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(rate)
        n = int(seconds * rate)
        w.writeframes(b"".join(struct.pack("<h", int(6000 * math.sin(2 * math.pi * freq * i / rate))) for i in range(n)))
    return buf.getvalue()


class LocalServer:
    """`python -m unroll serve` on 127.0.0.1 and a free port, with a temporary data folder. Use as a context
    manager or call start()/stop()."""

    def __init__(self, data_dir: str | None = None, key: str | None = None, port: int | None = None) -> None:
        self._tmp = None if data_dir else tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.data_dir = data_dir or self._tmp.name   # type: ignore[union-attr]
        self.key = key
        self.port = port or free_port()
        self.url = f"http://127.0.0.1:{self.port}"
        self.proc: subprocess.Popen | None = None

    def start(self) -> "LocalServer":
        env = dict(os.environ)
        env.pop("UNROLL_SERVE_KEY", None)
        if self.key:
            env["UNROLL_SERVE_KEY"] = self.key
        self.proc = subprocess.Popen([sys.executable, "-m", "unroll", "serve", "--host", "127.0.0.1", "--port",
                                      str(self.port), "--data", self.data_dir, "--quiet"], cwd=str(REPO), env=env,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        client = unroll.Client(self.url, timeout=2, retries=0)
        for _ in range(150):
            if self.proc.poll() is not None:
                raise RuntimeError("unroll serve exited: " + (self.proc.stdout.read() if self.proc.stdout else ""))
            try:
                client.health()
                return self
            except unroll.UnrollError:
                time.sleep(0.1)
        self.stop()
        raise RuntimeError("unroll serve did not start in 15 s")

    def stop(self, cleanup: bool = True) -> None:
        if self.proc is not None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(timeout=10)
            if self.proc.stdout:
                self.proc.stdout.close()
            self.proc = None
        if cleanup and self._tmp is not None:
            self._tmp.cleanup()

    def __enter__(self) -> "LocalServer":
        return self.start()

    def __exit__(self, *exc: object) -> None:
        self.stop()
