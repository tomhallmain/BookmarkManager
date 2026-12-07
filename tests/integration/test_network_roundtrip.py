"""NetworkClient against NetworkHandler over a real loopback websocket."""
import concurrent.futures
import time

import pytest

from bookmarks_manager.models.network.loop_thread import LoopThread
from bookmarks_manager.models.network.network_client import NetworkClient
from bookmarks_manager.models.network.network_events import NetworkCallType
from bookmarks_manager.models.network.network_handler import NetworkHandler
from tests.integration.conftest import free_port

BOOKMARKS = [{"type": "bookmark", "title": "Example", "url": "https://www.example.com/"}]


def wait_until(condition, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("condition not met in time")
        time.sleep(0.02)


def resolved(value):
    future = concurrent.futures.Future()
    future.set_result(value)
    return future


@pytest.fixture
def server(loopback_websockets):
    handler = NetworkHandler(port=free_port(), host="127.0.0.1")
    thread = LoopThread("test-handler").start()
    started = thread.submit(handler.start())
    if not handler.serving.wait(5):
        raise AssertionError(f"server did not start: {started.exception(timeout=1)}")
    handler.loop_thread = thread  # for tests that act on the server's loop
    yield handler
    thread.run(handler.stop())
    thread.stop()
    assert started.done() and started.exception() is None
    assert thread.loop.is_closed()


class Peer:
    """A NetworkClient on its own loop thread, recording its callbacks."""

    def __init__(self):
        self.received, self.errors, self.lost = [], [], []
        self.client = NetworkClient(
            on_bookmarks_received=lambda b, ct: self.received.append((b, ct)),
            on_peer_error=self.errors.append,
            on_connection_lost=lambda: self.lost.append(True))
        self.thread = LoopThread("test-client").start()

    def run(self, coro):
        return self.thread.run(coro, timeout=5)


@pytest.fixture
def peer(server):
    peer = Peer()
    peer.run(peer.client.connect("127.0.0.1", server.port))
    yield peer
    peer.run(peer.client.cleanup())
    peer.thread.stop()
    assert peer.thread.loop.is_closed()


def test_connect_exchanges_keys(server, peer):
    assert peer.client.connected
    wait_until(lambda: "127.0.0.1" in server.connections)


def test_shared_bookmarks_reach_the_handler(server, peer):
    got = []
    server.add_bookmarks_received_handler(lambda b, ct, address: got.append((b, ct, address)))

    peer.run(peer.client.send_bookmarks(BOOKMARKS, NetworkCallType.SHARE_BOOKMARKS))

    wait_until(lambda: got)
    assert got == [(BOOKMARKS, NetworkCallType.SHARE_BOOKMARKS, "127.0.0.1")]
    assert peer.errors == []


def test_request_is_answered_with_the_providers_bookmarks(server, peer):
    server.bookmark_provider = lambda call_type, address: resolved(BOOKMARKS)

    peer.run(peer.client.request_bookmarks(NetworkCallType.SYNC_BOOKMARKS))

    wait_until(lambda: peer.received)
    assert peer.received == [(BOOKMARKS, NetworkCallType.SYNC_BOOKMARKS)]


@pytest.mark.parametrize("provider", [None, lambda call_type, address: resolved(None)])
def test_refused_request_reports_an_error(server, peer, provider):
    server.bookmark_provider = provider

    peer.run(peer.client.request_bookmarks())

    wait_until(lambda: peer.errors)
    assert peer.received == []


def test_pings_keep_the_connection_usable(server, peer):
    got = []
    server.add_bookmarks_received_handler(lambda b, ct, address: got.append(b))
    peer.client.ping_interval = 0.05
    peer.run(peer.client.disconnect())
    peer.run(peer.client.connect("127.0.0.1", server.port))  # restart the monitor
    time.sleep(0.5)  # several pings, then a much larger message

    peer.run(peer.client.send_bookmarks(BOOKMARKS * 200))

    wait_until(lambda: got)
    assert peer.client.connected


def test_server_closing_the_connection_is_reported(server, peer):
    peer.client.max_reconnect_attempts = 0  # report at once, no reconnect
    wait_until(lambda: "127.0.0.1" in server.connections)

    server.loop_thread.run(server._close_connection("127.0.0.1"))

    wait_until(lambda: peer.lost)
    assert not peer.client.connected
