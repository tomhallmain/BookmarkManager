"""Network protocol pieces without sockets. Zeroconf and websockets are
blocked by the root conftest; end-to-end tests are in tests/integration/."""
import asyncio
import concurrent.futures
import inspect
import json

import pytest

from bookmarks_manager.models.network.loop_thread import LoopThread
from bookmarks_manager.models.network.network_client import NetworkClient
from bookmarks_manager.models.network.network_events import NetworkCallType
from bookmarks_manager.models.network.network_handler import NetworkHandler


def test_send_bookmarks_accepts_call_type():
    sig = inspect.signature(NetworkClient.send_bookmarks)
    sig.bind(NetworkClient(), [], NetworkCallType.SHARE_BOOKMARKS)


def test_client_can_request_bookmarks():
    assert callable(getattr(NetworkClient, "request_bookmarks", None))


def test_connection_handler_accepts_connection_only():
    sig = inspect.signature(NetworkHandler._handle_connection)
    sig.bind(object(), object())


# --- Encryption and message envelope ----------------------------------------------

PEER = "192.0.2.1"


def paired():
    """A client and a handler that have exchanged keys, as after connect()."""
    client, handler = NetworkClient(), NetworkHandler()
    client.peer_key = handler.public_key
    client.connected = True
    handler.peer_keys[PEER] = client.public_key
    return client, handler


def test_client_message_decrypts_on_handler():
    client, handler = paired()

    ciphertext = client._encrypt_message('{"type": "ping"}')

    assert isinstance(ciphertext, str)
    assert json.loads(handler._decrypt_message(ciphertext, PEER)) == {"type": "ping"}


def test_handler_reply_opens_on_client():
    client, handler = paired()
    reply = json.dumps({"type": "pong", "data": None, "session_token": client.session_token})
    envelope = json.dumps({
        "data": handler._encrypt_message(reply, PEER),
        "signature": client._create_signature(reply),
    })

    assert client._open_message(envelope)["type"] == "pong"


@pytest.mark.parametrize("tamper", ["signature", "token", "garbage"])
def test_client_rejects_bad_messages(tamper):
    client, handler = paired()
    token = "someone-else" if tamper == "token" else client.session_token
    reply = json.dumps({"type": "pong", "data": None, "session_token": token})
    envelope = {"data": handler._encrypt_message(reply, PEER),
                "signature": client._create_signature(reply)}
    if tamper == "signature":
        envelope["signature"] = "0" * 64
    raw = "not json" if tamper == "garbage" else json.dumps(envelope)

    with pytest.raises(ValueError):
        client._open_message(raw)


def test_client_dispatches_bookmarks_and_errors():
    received, errors = [], []
    client = NetworkClient(on_bookmarks_received=lambda b, ct: received.append((b, ct)),
                           on_peer_error=errors.append)

    client._dispatch({"type": "bookmarks", "call_type": "sync_bookmarks", "data": [{"title": "A"}]})
    client._dispatch({"type": "bookmarks", "call_type": "bogus", "data": []})
    client._dispatch({"type": "bookmarks", "data": "not a list"})
    client._dispatch({"type": "error", "message": "Bookmark request refused"})
    client._dispatch({"type": "pong"})

    assert received == [([{"title": "A"}], NetworkCallType.SYNC_BOOKMARKS)]
    assert errors == ["Bookmark request refused"]


# --- Handler message handling --------------------------------------------------------

def test_handler_passes_shared_bookmarks_on():
    handler = NetworkHandler()
    got = []
    handler.add_bookmarks_received_handler(lambda b, ct, peer: got.append((b, ct, peer)))

    response = handler._receive_bookmarks(
        {"type": "bookmarks", "call_type": "share_bookmarks", "data": [{"title": "A"}],
         "session_token": "t"}, PEER)

    assert response["type"] == "ack"
    assert got == [([{"title": "A"}], NetworkCallType.SHARE_BOOKMARKS, PEER)]


def test_handler_rejects_malformed_bookmarks():
    handler = NetworkHandler()
    got = []
    handler.add_bookmarks_received_handler(lambda *a: got.append(a))

    response = handler._receive_bookmarks({"type": "bookmarks", "data": "x"}, PEER)

    assert response["type"] == "error"
    assert got == []


def resolved(value):
    future = concurrent.futures.Future()
    future.set_result(value)
    return future


def answer(handler):
    return asyncio.run(handler._answer_bookmark_request(
        {"type": "request_bookmarks", "data": {"call_type": "sync_bookmarks"},
         "session_token": "t"}, PEER))


def test_bookmark_request_is_answered_by_provider():
    handler = NetworkHandler()
    asked = []
    handler.bookmark_provider = lambda ct, peer: asked.append((ct, peer)) or resolved([{"title": "A"}])

    response = answer(handler)

    assert asked == [(NetworkCallType.SYNC_BOOKMARKS, PEER)]
    assert response == {"type": "bookmarks", "call_type": "sync_bookmarks",
                        "data": [{"title": "A"}], "session_token": "t"}


@pytest.mark.parametrize("provider", [None, lambda ct, peer: resolved(None)])
def test_bookmark_request_is_refused_without_consent(provider):
    handler = NetworkHandler()
    handler.bookmark_provider = provider

    assert answer(handler)["type"] == "error"


def test_large_message_after_small_ones_is_accepted():
    handler = NetworkHandler()
    for _ in range(10):
        assert handler._check_message_size(PEER, 300)

    assert handler._check_message_size(PEER, 200_000)
    assert not handler._check_message_size(PEER, handler.max_message_size + 1)


def test_connection_attempts_record_last_attempt():
    handler = NetworkHandler()

    assert handler._check_connection_attempts(PEER)

    assert handler.connection_attempts[PEER]["last_attempt"] is not None


def test_stop_without_start_unregisters_once():
    handler = NetworkHandler()

    asyncio.run(handler.stop())
    asyncio.run(handler.stop())

    assert handler.zeroconf.registered == []
    assert handler.zeroconf.closed


# --- LoopThread ---------------------------------------------------------------------

def test_loop_thread_runs_coroutines_and_stops_cleanly():
    thread = LoopThread("test").start()

    async def add(a, b):
        return a + b

    async def forever():
        await asyncio.Event().wait()

    assert thread.run(add(1, 2)) == 3
    pending = thread.submit(forever())
    thread.stop()
    thread.stop()

    assert not thread.is_alive()
    assert thread.loop.is_closed()
    assert pending.cancelled()


def test_loop_thread_refuses_work_after_stop():
    thread = LoopThread("test").start()
    thread.stop()

    async def nothing():
        pass

    with pytest.raises(RuntimeError):
        thread.submit(nothing())


def test_close_survives_the_connections_own_cleanup():
    """While close() is awaited the connection's handler can end and run its
    own cleanup for the same address."""
    handler = NetworkHandler()

    class FakeWebsocket:
        async def close(self):
            await handler._close_connection(PEER, self)  # the handler's finally

    websocket = FakeWebsocket()
    handler.connections[PEER] = websocket
    handler.peer_keys[PEER] = handler.public_key
    handler.connection_states[PEER] = {}

    asyncio.run(handler._close_connection(PEER))

    assert PEER not in handler.connections
    assert PEER not in handler.peer_keys
    assert PEER not in handler.connection_states


def test_old_connections_cleanup_keeps_the_new_one():
    handler = NetworkHandler()
    closed = []

    class FakeWebsocket:
        async def close(self):
            closed.append(self)

    old, new = FakeWebsocket(), FakeWebsocket()
    handler.connections[PEER] = new

    asyncio.run(handler._close_connection(PEER, old))

    assert handler.connections[PEER] is new
    assert closed == [old]
