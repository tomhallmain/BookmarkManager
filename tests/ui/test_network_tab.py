"""NetworkTab with Zeroconf and websockets replaced by the root conftest."""
import pytest
from PySide6.QtWidgets import QListWidgetItem
from PySide6.QtCore import Qt

from models.network.network_events import NetworkConnectionStatusType
from models.network.network_handler import NetworkHandler
from ui.network_tab import NetworkTab


@pytest.fixture
def network_tab(qtbot, chrome_manager):
    tab = NetworkTab(NetworkHandler(), chrome_manager)
    qtbot.addWidget(tab)
    return tab


@pytest.mark.xfail(
    reason="connect_manual calls the async NetworkClient.connect without "
           "running it, then sets the status to CONNECTED",
)
def test_manual_connect_failure_is_reported(qtbot, network_tab):
    """websockets.connect is blocked in tests, so the attempt must end in
    ERROR (possibly asynchronously), never in CONNECTED."""
    network_tab.host_input.setText("127.0.0.1")
    network_tab.port_input.setText("9")

    network_tab.connect_manual()

    status = network_tab.connection_status
    qtbot.waitUntil(lambda: status.is_status_type(NetworkConnectionStatusType.ERROR),
                    timeout=2000)


@pytest.mark.xfail(
    reason="connect_to_instance is not wired to the instance list or a button",
)
def test_double_click_on_discovered_instance_connects(qtbot, chrome_manager, monkeypatch):
    calls = []
    monkeypatch.setattr(NetworkTab, "connect_to_instance", lambda self: calls.append(self))
    tab = NetworkTab(NetworkHandler(), chrome_manager)
    qtbot.addWidget(tab)
    item = QListWidgetItem("peer (192.0.2.1:8765)")
    item.setData(Qt.UserRole, {"name": "peer", "address": "192.0.2.1", "port": 8765})
    tab.instance_list.addItem(item)

    tab.instance_list.itemDoubleClicked.emit(item)

    assert calls


@pytest.mark.xfail(
    reason="_run_browser uses run_until_complete(start()), so the loop closes "
           "right after start and the stale-service cleanup task never runs",
)
def test_service_browser_thread_keeps_running(qtbot, network_tab):
    qtbot.waitUntil(lambda: network_tab.service_browser._is_running, timeout=2000)
    qtbot.wait(200)

    assert network_tab.browser_thread.is_alive()
