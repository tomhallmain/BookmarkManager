"""NetworkTab with Zeroconf and websockets replaced by the root conftest."""
import pytest
from PySide6.QtWidgets import QListWidgetItem
from PySide6.QtCore import Qt

from bookmarks_manager.models.bookmark import BrowserType
from bookmarks_manager.models.network.network_events import NetworkConnectionStatusType
from bookmarks_manager.models.network.network_handler import NetworkHandler
from bookmarks_manager.ui.network_tab import NetworkTab
from bookmarks_manager.models.network.network_events import NetworkCallType
from lib.translations import _


@pytest.fixture
def network_tab(qtbot, chrome_manager):
    # As after startup: browsers loaded, Chrome selected in the Bookmarks tab.
    chrome_manager.ensure_loaded()
    chrome_manager.current_browser = BrowserType.CHROME
    tab = NetworkTab(NetworkHandler(), chrome_manager)
    qtbot.addWidget(tab)
    return tab


def test_manual_connect_failure_is_reported(qtbot, network_tab):
    """websockets.connect is blocked in tests, so the attempt must end in
    ERROR (possibly asynchronously), never in CONNECTED."""
    network_tab.host_input.setText("127.0.0.1")
    network_tab.port_input.setText("9")

    network_tab.connect_manual()

    status = network_tab.connection_status
    qtbot.waitUntil(lambda: status.is_status_type(NetworkConnectionStatusType.ERROR),
                    timeout=2000)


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


def test_service_browser_thread_keeps_running(qtbot, network_tab):
    qtbot.waitUntil(lambda: network_tab.service_browser._is_running, timeout=2000)
    qtbot.wait(200)

    assert network_tab.browser_thread.is_alive()


def test_cleanup_ends_browser_loop_without_pending_tasks(qtbot, network_tab):
    """A task left pending on a closed loop is reported at exit as "Task was
    destroyed but it is pending!"."""
    qtbot.waitUntil(lambda: network_tab.service_browser._is_running, timeout=2000)
    cleanup_task = network_tab.service_browser._cleanup_task

    network_tab.cleanup()
    network_tab.cleanup()  # a second call is harmless

    assert not network_tab.browser_thread.is_alive()
    assert network_tab.browser_thread.loop.is_closed()
    assert network_tab.client_thread.loop.is_closed()
    assert cleanup_task.done()
    assert not network_tab.service_browser._is_running


# --- Sharing, receiving, requests ------------------------------------------------

def test_share_without_connection_warns(network_tab, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    warned = []
    monkeypatch.setattr(QMessageBox, "warning", lambda parent, title, text, *a, **kw: warned.append(text))
    sent = []
    monkeypatch.setattr(network_tab.network_client, "send_bookmarks",
                        lambda *a, **kw: sent.append(a))

    network_tab.share_bookmarks()

    assert warned == [_("Not connected to another instance")]
    assert sent == []


def received_dicts():
    return [
        {"type": "bookmark", "title": "New", "url": "https://new.example/"},
        {"type": "bookmark", "title": "Dup", "url": "http://example.com"},  # already there
        {"type": "bookmark", "title": "Script", "url": "javascript:alert(1)"},
    ]


def answer_questions(monkeypatch, button):
    from PySide6.QtWidgets import QMessageBox
    asked = []
    monkeypatch.setattr(QMessageBox, "question",
                        lambda parent, title, *a, **kw: asked.append(title) or button)
    return asked


def test_received_bookmarks_are_imported_after_confirmation(network_tab, chrome_manager,
                                                            chrome_file, monkeypatch):
    import json
    from PySide6.QtWidgets import QMessageBox
    answer_questions(monkeypatch, QMessageBox.StandardButton.Yes)
    imported = []
    network_tab.bookmarks_imported.connect(lambda: imported.append(True))

    network_tab.handle_bookmarks_received(received_dicts(), NetworkCallType.SHARE_BOOKMARKS, "peer")

    data = json.loads(chrome_file.read_text(encoding="utf-8"))
    folder = data["roots"]["other"]["children"][-1]
    assert folder["name"] == _("From {0}").format("peer")
    assert [(c["name"], c["url"]) for c in folder["children"]] == [("New", "https://new.example/")]
    assert imported == [True]


def test_received_bookmarks_declined_changes_nothing(network_tab, chrome_file, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    answer_questions(monkeypatch, QMessageBox.StandardButton.No)
    before = chrome_file.read_bytes()

    network_tab.handle_bookmarks_received(received_dicts(), NetworkCallType.SHARE_BOOKMARKS, "peer")

    assert chrome_file.read_bytes() == before
    assert not network_tab.bookmark_manager.is_modified


@pytest.mark.parametrize("button, expected_count", [("Yes", 2), ("No", None)])
def test_bookmark_request_needs_consent(network_tab, monkeypatch, button, expected_count):
    import concurrent.futures
    from PySide6.QtWidgets import QMessageBox
    answer_questions(monkeypatch, getattr(QMessageBox.StandardButton, button))
    future = concurrent.futures.Future()

    network_tab.handle_bookmarks_requested(NetworkCallType.SYNC_BOOKMARKS, "peer", future)

    result = future.result(timeout=0)
    assert (None if result is None else len(result)) == expected_count


def test_handler_requests_reach_the_tab(qtbot, network_tab, monkeypatch):
    """The provider runs on the handler's thread; the answer comes from the
    main thread through the bridge."""
    import threading
    from PySide6.QtWidgets import QMessageBox
    answer_questions(monkeypatch, QMessageBox.StandardButton.Yes)
    futures = []
    threading.Thread(target=lambda: futures.append(
        network_tab.network_handler.bookmark_provider(NetworkCallType.SYNC_BOOKMARKS, "peer"))).start()

    qtbot.waitUntil(lambda: bool(futures) and futures[0].done(), timeout=2000)

    assert len(futures[0].result()) == 2


def test_cleanup_releases_the_handlers_provider(network_tab):
    network_tab.cleanup()

    assert network_tab.network_handler.bookmark_provider is None


# --- Sharing selected bookmarks -------------------------------------------------------

def picker(qtbot, manager):
    from bookmarks_manager.ui.bookmark_picker_dialog import BookmarkPickerDialog
    root = manager.get_browser_instance(BrowserType.CHROME).root_folder
    dialog = BookmarkPickerDialog(None, root, "Pick")
    qtbot.addWidget(dialog)
    return dialog


def picker_item(dialog, title):
    return next(i for i in dialog.items() if i.text(0) == title)


def test_picker_starts_with_nothing_checked(qtbot, network_tab, chrome_manager):
    assert picker(qtbot, chrome_manager).selected_bookmarks() == []


def test_checking_a_folder_selects_its_bookmarks(qtbot, network_tab, chrome_manager):
    dialog = picker(qtbot, chrome_manager)

    picker_item(dialog, "Dev").setCheckState(0, Qt.CheckState.Checked)

    assert [b.title for b in dialog.selected_bookmarks()] == ["Python Docs"]


def test_checking_a_bookmark_selects_only_it(qtbot, network_tab, chrome_manager):
    dialog = picker(qtbot, chrome_manager)

    picker_item(dialog, "Example").setCheckState(0, Qt.CheckState.Checked)

    assert [b.title for b in dialog.selected_bookmarks()] == ["Example"]
    assert picker_item(dialog, "Bookmarks Bar").checkState(0) == Qt.CheckState.PartiallyChecked


def record_sends(qtbot, network_tab, monkeypatch):
    sent = []

    async def send_bookmarks(bookmarks, call_type=NetworkCallType.SHARE_BOOKMARKS):
        sent.append(([b["title"] for b in bookmarks], call_type))

    monkeypatch.setattr(network_tab.network_client, "send_bookmarks", send_bookmarks)
    monkeypatch.setattr(network_tab.network_client, "connected", True)
    return sent


def test_share_selected_sends_only_the_checked(qtbot, network_tab, monkeypatch):
    from tests.ui.conftest import accept_dialogs
    sent = record_sends(qtbot, network_tab, monkeypatch)
    network_tab.share_all_checkbox.setChecked(False)
    accept_dialogs(monkeypatch, before_accept=lambda dialog: picker_item(dialog, "Example")
                   .setCheckState(0, Qt.CheckState.Checked))

    network_tab.share_bookmarks()

    qtbot.waitUntil(lambda: bool(sent), timeout=2000)
    assert sent == [(["Example"], NetworkCallType.SHARE_BOOKMARKS)]


def test_share_selected_cancelled_or_empty_sends_nothing(qtbot, network_tab, monkeypatch):
    from tests.ui.conftest import accept_dialogs
    sent = record_sends(qtbot, network_tab, monkeypatch)
    network_tab.share_all_checkbox.setChecked(False)

    network_tab.share_bookmarks()  # the modal guard rejects the dialog
    accept_dialogs(monkeypatch)    # accepted with nothing checked
    network_tab.share_bookmarks()
    qtbot.wait(100)

    assert sent == []


def test_share_all_sends_every_bookmark(qtbot, network_tab, monkeypatch):
    sent = record_sends(qtbot, network_tab, monkeypatch)

    network_tab.share_bookmarks()

    qtbot.waitUntil(lambda: bool(sent), timeout=2000)
    assert sorted(sent[0][0]) == ["Example", "Python Docs"]


# --- Remembered settings -----------------------------------------------------------

def test_network_settings_are_restored(qtbot, network_tab, chrome_manager, monkeypatch):
    monkeypatch.setattr(network_tab, "_connect", lambda *a: None)
    network_tab.host_input.setText(" 192.0.2.7 ")
    network_tab.port_input.setText("9000")
    network_tab.connect_manual()
    network_tab.share_all_checkbox.setChecked(False)
    network_tab.sync_checkbox.setChecked(False)

    restarted = NetworkTab(NetworkHandler(), chrome_manager)
    qtbot.addWidget(restarted)
    try:
        assert restarted.host_input.text() == "192.0.2.7"
        assert restarted.port_input.text() == "9000"
        assert not restarted.share_all_checkbox.isChecked()
        assert not restarted.sync_checkbox.isChecked()
    finally:
        restarted.cleanup()


def test_invalid_port_is_not_remembered(network_tab, monkeypatch):
    from bookmarks_manager.persistence.app_info_cache import app_info_cache
    network_tab.host_input.setText("192.0.2.7")
    network_tab.port_input.setText("abc")

    network_tab.connect_manual()  # the modal guard answers the warning

    assert app_info_cache.get("network_port") is None


@pytest.mark.parametrize("wire, shown", [
    ("Bookmark request refused", "The bookmark request was refused"),
    ("Something new", "Something new"),
])
def test_peer_errors_are_shown_in_the_local_language(network_tab, wire, shown):
    from tests.ui.conftest import record_status
    messages = record_status(network_tab, "network_status")

    network_tab.handle_peer_error(wire)

    assert messages == [(_("The other instance reported: {0}").format(_(shown)), True)]
