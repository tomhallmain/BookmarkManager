"""Integration tests: real websockets, loopback only.

The root conftest makes websockets.serve/connect raise. `loopback_websockets`
puts the real ones back, wrapped so that only 127.0.0.1 can be served on or
connected to; Zeroconf stays fake.
"""
import socket

import pytest
import websockets

# Captured at import, before the root conftest's autouse fixture patches them.
_real_serve = websockets.serve
_real_connect = websockets.connect


@pytest.fixture
def loopback_websockets(monkeypatch):
    def serve(handler, host, port, *args, **kwargs):
        if host != "127.0.0.1":
            raise RuntimeError(f"Integration tests serve on 127.0.0.1 only, not {host}")
        return _real_serve(handler, host, port, *args, **kwargs)

    def connect(uri, *args, **kwargs):
        if not uri.startswith("ws://127.0.0.1:"):
            raise RuntimeError(f"Integration tests connect to 127.0.0.1 only, not {uri}")
        return _real_connect(uri, *args, **kwargs)

    monkeypatch.setattr(websockets, "serve", serve)
    monkeypatch.setattr(websockets, "connect", connect)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]
