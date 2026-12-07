"""Network API shape. Zeroconf and websockets are blocked by the root conftest."""
import inspect

import pytest

from models.network.network_client import NetworkClient
from models.network.network_events import NetworkCallType
from models.network.network_handler import NetworkHandler


@pytest.mark.xfail(
    reason="NetworkTab passes a NetworkCallType to send_bookmarks, which takes "
           "only the bookmark list, so sharing raises TypeError",
)
def test_send_bookmarks_accepts_call_type():
    sig = inspect.signature(NetworkClient.send_bookmarks)
    sig.bind(NetworkClient(), [], NetworkCallType.SHARE_BOOKMARKS)


@pytest.mark.xfail(
    reason="NetworkTab.sync_bookmarks calls NetworkClient.request_bookmarks, "
           "which does not exist",
)
def test_client_can_request_bookmarks():
    assert callable(getattr(NetworkClient, "request_bookmarks", None))


@pytest.mark.xfail(
    reason="_handle_connection requires a 'path' argument; newer websockets "
           "releases call handlers with the connection only",
)
def test_connection_handler_accepts_connection_only():
    sig = inspect.signature(NetworkHandler._handle_connection)
    sig.bind(object(), object())
