import concurrent.futures
from typing import Callable, Dict, List, Optional

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
    QListWidget, QListWidgetItem, QLabel, QMessageBox,
    QGroupBox, QLineEdit, QCheckBox, QDialog
)
from PySide6.QtCore import Qt, QObject, QTimer, Signal

from bookmarks_manager.models.bookmark_manager import BookmarkManager
from bookmarks_manager.models.network.loop_thread import LoopThread
from bookmarks_manager.models.network.network_client import NetworkClient
from bookmarks_manager.models.network.network_connection_status import NetworkConnectionStatus
from bookmarks_manager.models.network.network_events import (ServiceDiscoveredEvent, ConnectionStatusEvent,
                                           NetworkCallType, NetworkConnectionStatusType)
from bookmarks_manager.models.network.network_handler import NetworkHandler
from bookmarks_manager.models.network.service_browser import ServiceBrowser
from bookmarks_manager.ui.bookmark_picker_dialog import BookmarkPickerDialog
from bookmarks_manager.ui.save_confirmation import confirm_save_while_running
from bookmarks_manager.persistence.app_info_cache import app_info_cache
from lib.logger import logger
from lib.translations import _

DEFAULT_PORT = 8765


# app_info_cache keys. Host and port are stored when a manual connect is tried.
HOST_KEY = "network_host"
PORT_KEY = "network_port"
SHARE_ALL_KEY = "share_all_bookmarks"
SYNC_KEY = "two_way_sync"


def _cached_str(key, default):
    value = app_info_cache.get(key)
    return value if isinstance(value, str) else default


class _MainThreadBridge(QObject):
    """Carries calls from network threads to the Qt main thread. The object
    lives on the main thread, so its signals are delivered there (queued)
    whichever thread emits them."""
    call_done = Signal(object, object)               # callback, concurrent future
    service_discovered = Signal(object)              # ServiceDiscoveredEvent
    connection_status = Signal(object)               # ConnectionStatusEvent
    bookmarks_received = Signal(object, object, str) # dicts, NetworkCallType, peer
    bookmarks_requested = Signal(object, str, object)  # NetworkCallType, peer, future
    connection_lost = Signal()
    peer_error = Signal(str)


class NetworkTab(QWidget):
    """Connect to other instances, share bookmarks with them and sync.

    Threads: the service browser and the client each run on a LoopThread;
    the NetworkHandler runs on MainWindow's. Everything they report reaches
    this widget through `_MainThreadBridge`.
    """
    network_status = Signal(str, bool)  # message, is_error
    # Received bookmarks were imported into the model; views must redraw.
    bookmarks_imported = Signal()

    def __init__(self, network_handler: NetworkHandler, bookmark_manager: BookmarkManager):
        super().__init__()
        self.network_handler = network_handler
        self.bookmark_manager = bookmark_manager
        self.connection_status = NetworkConnectionStatus()
        self._peer_name: Optional[str] = None
        self._cleaned_up = False

        self._bridge = _MainThreadBridge()
        # Bound methods of this widget, so the slots run on its (main) thread.
        self._bridge.call_done.connect(self._call_done)
        self._bridge.service_discovered.connect(self.handle_service_discovered)
        self._bridge.connection_status.connect(self.handle_connection_status)
        self._bridge.bookmarks_received.connect(self.handle_bookmarks_received)
        self._bridge.bookmarks_requested.connect(self.handle_bookmarks_requested)
        self._bridge.connection_lost.connect(self.handle_connection_lost)
        self._bridge.peer_error.connect(self.handle_peer_error)

        self.network_client = NetworkClient(
            on_bookmarks_received=lambda bookmarks, call_type: self._bridge.bookmarks_received.emit(
                bookmarks, call_type, self._peer_name or ""),
            on_connection_lost=self._bridge.connection_lost.emit,
            on_peer_error=self._bridge.peer_error.emit,
        )
        self.client_thread = LoopThread("network-client").start()

        # Handler and service browser report from their own threads.
        self.network_handler.add_service_discovered_handler(self._bridge.service_discovered.emit)
        self.network_handler.add_connection_status_handler(self._bridge.connection_status.emit)
        self.network_handler.add_bookmarks_received_handler(
            lambda bookmarks, call_type, peer: self._bridge.bookmarks_received.emit(bookmarks, call_type, peer))
        self.network_handler.bookmark_provider = self._provide_bookmarks

        self.service_browser = ServiceBrowser()
        self.service_browser.add_discovery_handler(self._bridge.service_discovered.emit)
        # The loop keeps running after start() so the browser's periodic
        # stale-service cleanup runs.
        self.browser_thread = LoopThread("service-browser").start()
        self.browser_thread.submit(self.service_browser.start()).add_done_callback(
            lambda f: _log_failure(f, _("Error starting service browser: {0}")))

        self.setup_ui()
        self.setup_timer()
        self.refresh_instances()

    def setup_ui(self):
        layout = QVBoxLayout(self)

        # Manual connection section
        manual_group = QGroupBox(_("Manual Connection"))
        manual_layout = QHBoxLayout()

        self.host_input = QLineEdit()
        self.host_input.setPlaceholderText(_("Enter IP address or hostname"))
        self.port_input = QLineEdit()
        self.port_input.setPlaceholderText(_("Port (default: {0})").format(DEFAULT_PORT))
        self.host_input.setText(_cached_str(HOST_KEY, ""))
        self.port_input.setText(_cached_str(PORT_KEY, str(DEFAULT_PORT)))

        connect_button = QPushButton(_("Connect"))
        connect_button.clicked.connect(self.connect_manual)

        manual_layout.addWidget(QLabel(_("Host:")))
        manual_layout.addWidget(self.host_input)
        manual_layout.addWidget(QLabel(_("Port:")))
        manual_layout.addWidget(self.port_input)
        manual_layout.addWidget(connect_button)
        manual_group.setLayout(manual_layout)
        layout.addWidget(manual_group)

        # Auto-discovery section
        auto_group = QGroupBox(_("Automatic Discovery"))
        auto_layout = QVBoxLayout()

        self.instance_list = QListWidget()
        self.instance_list.itemDoubleClicked.connect(self._on_instance_double_clicked)
        instance_buttons = QHBoxLayout()
        connect_instance_button = QPushButton(_("Connect to Selected"))
        connect_instance_button.clicked.connect(self.connect_to_instance)
        refresh_button = QPushButton(_("Refresh"))
        refresh_button.clicked.connect(self.refresh_instances)
        instance_buttons.addWidget(connect_instance_button)
        instance_buttons.addWidget(refresh_button)

        auto_layout.addWidget(self.instance_list)
        auto_layout.addLayout(instance_buttons)
        auto_group.setLayout(auto_layout)
        layout.addWidget(auto_group)

        # Bookmarks section
        bookmarks_group = QGroupBox(_("Bookmark Operations"))
        bookmarks_layout = QVBoxLayout()

        # Share options
        share_options = QHBoxLayout()
        self.share_all_checkbox = QCheckBox(_("Share All Bookmarks"))
        self.share_all_checkbox.setChecked(app_info_cache.get(SHARE_ALL_KEY, True) is not False)
        self.share_all_checkbox.toggled.connect(lambda on: app_info_cache.set(SHARE_ALL_KEY, on))
        share_options.addWidget(self.share_all_checkbox)

        # Sync options
        sync_options = QHBoxLayout()
        self.sync_checkbox = QCheckBox(_("Enable Two-Way Sync"))
        self.sync_checkbox.setChecked(app_info_cache.get(SYNC_KEY, True) is not False)
        self.sync_checkbox.toggled.connect(lambda on: app_info_cache.set(SYNC_KEY, on))
        sync_options.addWidget(self.sync_checkbox)

        # Operation buttons
        buttons_layout = QHBoxLayout()
        share_button = QPushButton(_("Share Bookmarks"))
        share_button.clicked.connect(self.share_bookmarks)
        sync_button = QPushButton(_("Sync Bookmarks"))
        sync_button.clicked.connect(self.sync_bookmarks)

        buttons_layout.addWidget(share_button)
        buttons_layout.addWidget(sync_button)

        bookmarks_layout.addLayout(share_options)
        bookmarks_layout.addLayout(sync_options)
        bookmarks_layout.addLayout(buttons_layout)
        bookmarks_group.setLayout(bookmarks_layout)
        layout.addWidget(bookmarks_group)

        # Status section
        self.status_label = QLabel(_("Not connected"))
        layout.addWidget(self.status_label)

    def setup_timer(self):
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.refresh_instances)
        self.timer.start(5000)  # Refresh every 5 seconds

    # --- Running client coroutines -------------------------------------------

    def _run(self, coro, on_done: Callable[[concurrent.futures.Future], None]) -> None:
        """Run `coro` on the client's loop; `on_done(future)` is then called
        on the Qt main thread."""
        try:
            future = self.client_thread.submit(coro)
        except RuntimeError as e:
            failed = concurrent.futures.Future()
            failed.set_exception(e)
            on_done(failed)
            return
        future.add_done_callback(lambda f: self._bridge.call_done.emit(on_done, f))

    def _call_done(self, callback, future):
        callback(future)

    # --- Connecting ------------------------------------------------------------

    def refresh_instances(self):
        """Refresh the list of available instances."""
        self.instance_list.clear()
        for service in self.service_browser.get_available_services():
            item = QListWidgetItem(f"{service['name']} ({service['address']}:{service['port']})")
            item.setData(Qt.UserRole, service)
            self.instance_list.addItem(item)

    def connect_manual(self):
        host = self.host_input.text().strip()
        port_text = self.port_input.text().strip()

        if not host:
            QMessageBox.warning(self, _("Error"), _("Please enter a host address"))
            return
        try:
            port = int(port_text) if port_text else DEFAULT_PORT
        except ValueError:
            QMessageBox.warning(self, _("Error"), _("The port must be a number"))
            return
        app_info_cache.set(HOST_KEY, host)
        app_info_cache.set(PORT_KEY, str(port))
        self._connect(host, port, {'name': host, 'address': f"{host}:{port}"})

    def _on_instance_double_clicked(self, item: QListWidgetItem):
        self.instance_list.setCurrentItem(item)
        self.connect_to_instance()

    def connect_to_instance(self):
        selected = self.instance_list.currentItem()
        if not selected:
            QMessageBox.warning(self, _("Error"), _("Please select an instance to connect to"))
            return
        service = selected.data(Qt.UserRole)
        self._connect(service['address'], service['port'], service)

    def _connect(self, host: str, port: int, service_info: Dict):
        self._peer_name = str(service_info.get('name', host))
        self.status_label.setText(_("Connecting to {0}:{1}...").format(host, port))

        def done(future):
            error = _future_error(future)
            if error is not None:
                QMessageBox.critical(self, _("Connection Error"),
                                     _("Failed to connect to {0}:{1}: {2}").format(host, port, error))
                self.handle_connection_status(ConnectionStatusEvent(
                    error_message=_("Connection failed"),
                    status_type=NetworkConnectionStatusType.ERROR
                ))
                self.status_label.setText(_("Not connected"))
            else:
                self.handle_connection_status(ConnectionStatusEvent(
                    service_info=service_info,
                    status_type=NetworkConnectionStatusType.CONNECTED
                ))
                self.status_label.setText(_("Connected to {0}").format(self._peer_name))

        self._run(self.network_client.connect(host, port), done)

    # --- Sharing and syncing ---------------------------------------------------

    def _current_bookmark_dicts(self) -> Optional[List[Dict]]:
        """The current browser's bookmarks as dicts; None (after telling the
        user) if there are none."""
        browser_instance = self.bookmark_manager.get_current_browser_instance()
        if not browser_instance:
            QMessageBox.warning(self, _("Warning"), _("No browser selected"))
            return None
        bookmarks = browser_instance.get_all_bookmarks()
        if not bookmarks:
            QMessageBox.warning(self, _("Warning"), _("No bookmarks to share"))
            return None
        return [b.to_dict() for b in bookmarks]

    def _require_connection(self) -> bool:
        if self.network_client.connected:
            return True
        QMessageBox.warning(self, _("Warning"), _("Not connected to another instance"))
        return False

    def _chosen_bookmark_dicts(self) -> Optional[List[Dict]]:
        """Bookmarks the user checks in a picker over the current browser's
        tree; None if they cancel or check nothing."""
        browser_instance = self.bookmark_manager.get_current_browser_instance()
        if not browser_instance or not browser_instance.root_folder:
            QMessageBox.warning(self, _("Warning"), _("No browser selected"))
            return None
        dialog = BookmarkPickerDialog(
            self, browser_instance.root_folder,
            _("Share Bookmarks from {0}").format(browser_instance.browser_type.value))
        if dialog.exec() != QDialog.Accepted:
            return None
        chosen = dialog.selected_bookmarks()
        if not chosen:
            QMessageBox.warning(self, _("Warning"), _("No bookmarks selected"))
            return None
        return [b.to_dict() for b in chosen]

    def share_bookmarks(self):
        """Send the current browser's bookmarks to the connected peer: all of
        them, or with "Share All Bookmarks" unchecked, those the user picks."""
        if not self._require_connection():
            return
        if self.share_all_checkbox.isChecked():
            bookmark_dicts = self._current_bookmark_dicts()
        else:
            bookmark_dicts = self._chosen_bookmark_dicts()
        if bookmark_dicts is None:
            return

        def done(future):
            error = _future_error(future)
            if error is not None:
                QMessageBox.critical(self, _("Error"), _("Failed to share bookmarks: {0}").format(error))
                self.network_status.emit(_("Failed to share bookmarks"), True)
            else:
                self.network_status.emit(
                    _("Shared {0} bookmarks").format(len(bookmark_dicts)), False)

        self._run(self.network_client.send_bookmarks(bookmark_dicts, NetworkCallType.SHARE_BOOKMARKS), done)

    def sync_bookmarks(self):
        """Two-way sync: send the current browser's bookmarks and ask the peer
        for theirs. Each side's user confirms what they receive."""
        if not self.sync_checkbox.isChecked():
            QMessageBox.warning(self, _("Warning"), _("Two-way sync is disabled"))
            return
        if not self._require_connection():
            return
        bookmark_dicts = self._current_bookmark_dicts()
        if bookmark_dicts is None:
            return

        async def sync():
            await self.network_client.send_bookmarks(bookmark_dicts, NetworkCallType.SYNC_BOOKMARKS)
            await self.network_client.request_bookmarks(NetworkCallType.SYNC_BOOKMARKS)

        def done(future):
            error = _future_error(future)
            if error is not None:
                QMessageBox.critical(self, _("Error"), _("Failed to sync bookmarks: {0}").format(error))
                self.network_status.emit(_("Failed to sync bookmarks"), True)
            else:
                self.network_status.emit(_("Sync initiated"), False)

        self._run(sync(), done)

    # --- Incoming (all on the Qt main thread, via the bridge) -------------------

    def handle_bookmarks_received(self, bookmark_dicts: List[Dict], call_type: NetworkCallType,
                                  peer: str):
        """Offer to import bookmarks a peer sent into the current browser."""
        peer = peer or _("another instance")
        browser_instance = self.bookmark_manager.get_current_browser_instance()
        if browser_instance is None or not browser_instance.can_save:
            QMessageBox.information(
                self, _("Bookmarks Received"),
                _("Received {0} bookmarks from {1}, but the selected browser cannot "
                  "store them.").format(len(bookmark_dicts), peer))
            return

        browser = browser_instance.browser_type
        answer = QMessageBox.question(
            self, _("Bookmarks Received"),
            _("{0} sent {1} bookmarks. Import them into {2}? Bookmarks whose URL "
              "is already there are skipped.").format(peer, len(bookmark_dicts), browser.value),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return

        folder_title = _("From {0}").format(peer)
        added = self.bookmark_manager.import_bookmarks(browser, bookmark_dicts, folder_title)
        if added == 0:
            QMessageBox.information(self, _("Bookmarks Received"),
                                    _("There were no new bookmarks to import"))
            return
        self.bookmarks_imported.emit()

        saved = (confirm_save_while_running(self, browser_instance)
                 and browser_instance.save_bookmarks())
        message = _("Imported {0} bookmarks into the folder \"{1}\"").format(added, folder_title)
        if saved:
            self.network_status.emit(message, False)
        else:
            self.network_status.emit(
                message + " " + _("(not saved yet; use Save All Changes in the Cross-Browser tab)"),
                True)

    def _provide_bookmarks(self, call_type: NetworkCallType, peer: str) -> concurrent.futures.Future:
        """NetworkHandler.bookmark_provider. Called on the handler's thread;
        the answer comes from the main thread."""
        future = concurrent.futures.Future()
        self._bridge.bookmarks_requested.emit(call_type, peer, future)
        return future

    def handle_bookmarks_requested(self, call_type: NetworkCallType, peer: str,
                                   future: concurrent.futures.Future):
        """Ask the user whether a peer may have the current browser's
        bookmarks; resolve `future` with them, or None to refuse."""
        browser_instance = self.bookmark_manager.get_current_browser_instance()
        bookmarks = browser_instance.get_all_bookmarks() if browser_instance else []
        result = None
        if bookmarks:
            answer = QMessageBox.question(
                self, _("Bookmark Request"),
                _("{0} asks for your {1} bookmarks ({2}). Send them?").format(
                    peer, browser_instance.browser_type.value, len(bookmarks)),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if answer == QMessageBox.StandardButton.Yes:
                result = [b.to_dict() for b in bookmarks]
        if not future.done():
            future.set_result(result)

    def handle_connection_lost(self):
        self.handle_connection_status(ConnectionStatusEvent(
            error_message=_("Connection lost"),
            status_type=NetworkConnectionStatusType.DISCONNECTED
        ))
        self.status_label.setText(_("Not connected"))
        QMessageBox.warning(self, _("Connection Lost"), _("The connection to the remote instance was lost"))

    def handle_peer_error(self, message: str):
        """The peer answered with an error, e.g. its user refused a request.
        The message is untranslated protocol text from the peer; known ones
        are shown in the local language, others as received."""
        self.network_status.emit(
            _("The other instance reported: {0}").format(_peer_error_text(message)), True)

    def handle_service_discovered(self, event: ServiceDiscoveredEvent):
        """Handle a discovered service event"""
        self.connection_status.update_from_service_discovery(event)
        self.network_status.emit(self.connection_status.get_status_message(), False)

    def handle_connection_status(self, event: ConnectionStatusEvent):
        """Handle a connection status event"""
        self.connection_status.update_from_event(event)
        self.network_status.emit(
            self.connection_status.get_status_message(),
            self.connection_status.is_status_type(NetworkConnectionStatusType.ERROR)
        )

    def get_connection_status(self) -> NetworkConnectionStatus:
        """Get the network connection status object"""
        return self.connection_status

    # --- Shutdown ----------------------------------------------------------------

    def closeEvent(self, event):
        # Fires only while the tab is a top-level window; inside MainWindow,
        # MainWindow.closeEvent calls cleanup().
        self.cleanup()
        super().closeEvent(event)

    def cleanup(self):
        """Disconnect the client, stop the service browser and end both
        threads. Safe to call more than once."""
        if self._cleaned_up:
            return
        self._cleaned_up = True
        self.timer.stop()
        if self.network_handler.bookmark_provider == self._provide_bookmarks:
            self.network_handler.bookmark_provider = None
        for thread, coro in ((self.client_thread, self.network_client.cleanup()),
                             (self.browser_thread, self.service_browser.stop())):
            try:
                thread.run(coro, timeout=5)
            except Exception as e:
                logger.error(_("Error during network cleanup: {0}").format(e), browser="NetworkTab")
            thread.stop()


def _peer_error_text(message: str) -> str:
    """The local wording of an error message from NetworkHandler."""
    known = {
        "Bookmark request refused": _("The bookmark request was refused"),
        "Invalid bookmarks message": _("The bookmarks sent were not in a valid format"),
        "Unknown message type": _("The other instance did not understand the request"),
    }
    return known.get(message, message)


def _future_error(future: concurrent.futures.Future) -> Optional[BaseException]:
    if future.cancelled():
        return RuntimeError(_("The operation was cancelled"))
    return future.exception()


def _log_failure(future: concurrent.futures.Future, template: str) -> None:
    error = _future_error(future)
    if error is not None:
        logger.error(template.format(error), browser="NetworkTab")
