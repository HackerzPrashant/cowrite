import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).parent.parent


def start_server(port: int) -> subprocess.Popen:
    p = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "server.app:app", "--port", str(port), "--log-level", "warning"], cwd=ROOT, env=os.environ
    )
    for _ in range(100):
        try:
            httpx.get(f"http://127.0.0.1:{port}/api/docs/none")
            return p
        except httpx.TransportError:
            time.sleep(0.1)
    p.kill()
    raise RuntimeError("server did not start")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def servers():
    """Two separate server processes on one database."""
    ports = [free_port(), free_port()]
    procs = [start_server(p) for p in ports]
    yield [f"127.0.0.1:{p}" for p in ports]
    for p in procs:
        p.terminate()
        p.wait()


@pytest.fixture
def doc(servers):
    return httpx.post(f"http://{servers[0]}/api/docs", json={"title": "Notes"}).json()
