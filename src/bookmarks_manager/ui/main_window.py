from PySide6.QtWidgets import (QMainWindow, QWidget, QVBoxLayout, 
                             QHBoxLayout, QPushButton, QTreeView,
                             QLabel, QLineEdit, QMessageBox, QComboBox,
                             QDialog, QFormLayout, QDialogButtonBox,
                             QTreeWidget, QTreeWidgetItem, QMenu, QTabWidget,
                             QInputDialog, QGroupBox, QSpinBox, QDoubleSpinBox,
                             QCheckBox)
from PySide6.QtCore import Qt, QByteArray, QModelIndex, QTimer, Signal
from PySide6.QtGui import QStandardItemModel, QStandardItem, QIcon, QAction

from bookmarks_manager.models.bookmark_manager import BookmarkManager
from bookmarks_manager.models.browser_bookmarks import BrowserBookmarks
from bookmarks_manager.models.bookmark import Bookmark, BookmarkFolder
from bookmarks_manager.ui.cross_browser_tab import CrossBrowserTab
from bookmarks_manager.persistence.app_info_cache import app_info_cache
from lib.logger import logger
from lib.translations import _
from bookmarks_manager.ui.network_tab import NetworkTab
from bookmarks_manager.ui.bookmark_tab import BookmarkTab
from bookmarks_manager.ui.save_confirmation import confirm_save_while_running
from bookmarks_manager.models.network.loop_thread import LoopThread
from bookmarks_manager.models.network.network_handler import NetworkHandler
from bookmarks_manager.ui.app_style import AppStyle
import threading

## TODO add a way to access bookmarks from other computers on the same network or via HFS etc

# app_info_cache keys.
GEOMETRY_KEY = "main_window_geometry"
TAB_KEY = "main_window_tab_index"
CACHE_STORE_INTERVAL_MS = 60_000


class MainWindow(QMainWindow):
    # Define a signal for status messages
    status_message = Signal(str, bool)  # message, is_error
    
    def __init__(self):
        super().__init__()
        self.setWindowTitle(_("Bookmark Manager"))
        self.setGeometry(100, 100, 1200, 800)
        self._restore_geometry()
        
        # Initialize app style
        self.app_style = AppStyle(theme="dark")
        self.setStyleSheet(self.app_style.get_application_style())
        
        # Initialize bookmark manager
        self.bookmark_manager = BookmarkManager()
        
        # Initialize network handler
        self.network_handler = NetworkHandler()
        
        # Create central widget and layout
        central_widget = QWidget()
        self.setCentralWidget(central_widget)
        layout = QVBoxLayout(central_widget)
        
        # Create status area at the top
        status_layout = QHBoxLayout()
        
        # Main status label
        self.status_label = QLabel(_("Ready"))
        self.status_label.setAlignment(Qt.AlignCenter)
        self.status_label.setStyleSheet(self.app_style.get_status_style())
        self.status_label.setMinimumHeight(30)
        
        # Network status label
        self.network_status_label = QLabel(_("Network: {0}").format(_("Not connected")))
        self.network_status_label.setAlignment(Qt.AlignCenter)
        self.network_status_label.setStyleSheet(self.app_style.get_status_style(is_disabled=True))
        self.network_status_label.setMinimumHeight(30)
        
        status_layout.addWidget(self.status_label)
        status_layout.addWidget(self.network_status_label)
        layout.addLayout(status_layout)
        
        # Create tab widget
        self.tab_widget = QTabWidget()
        self.tab_widget.setStyleSheet(self.app_style.get_tab_style())
        
        # Create tabs
        self.bookmark_tab = BookmarkTab(self.bookmark_manager)
        self.network_tab = NetworkTab(self.network_handler, self.bookmark_manager)
        self.cross_browser_tab = CrossBrowserTab(self.bookmark_manager)
        
        # Add tabs
        self.tab_widget.addTab(self.bookmark_tab, _("Bookmarks"))
        self.tab_widget.addTab(self.network_tab, _("Network"))
        self.tab_widget.addTab(self.cross_browser_tab, _("Cross-Browser"))
        
        # Connect the status signals to the status labels
        self.bookmark_tab.status_message.connect(self.show_status)
        self.network_tab.network_status.connect(self.show_network_status)
        self.cross_browser_tab.status_message.connect(self.show_status)
        self.cross_browser_tab.bookmarks_reloaded.connect(self.bookmark_tab.show_current_browser)
        self.network_tab.bookmarks_imported.connect(self.bookmark_tab.show_current_browser)
        
        layout.addWidget(self.tab_widget)
        index = app_info_cache.get(TAB_KEY, 0)
        if isinstance(index, int) and 0 <= index < self.tab_widget.count():
            self.tab_widget.setCurrentIndex(index)
        self.tab_widget.currentChanged.connect(lambda i: app_info_cache.set(TAB_KEY, i))

        # Selections are cached as they change; writing them out now and then
        # keeps them if the app does not close normally.
        self.cache_timer = QTimer(self)
        self.cache_timer.timeout.connect(lambda: app_info_cache.store(only_if_changed=True))
        self.cache_timer.start(CACHE_STORE_INTERVAL_MS)
        
        # The handler serves on its own loop thread until closeEvent stops it.
        self.network_thread = LoopThread("network-handler").start()
        self.network_thread.submit(self.network_handler.start()).add_done_callback(
            self._network_handler_ended)
        
        # BookmarkTab loaded the browsers while being built.
        loaded = [b for b in self.bookmark_manager.load_supported_browsers()
                  if self.bookmark_manager.get_browser_instance(b).root_folder is not None]
        if loaded:
            self.show_status(_("Loaded bookmarks from {0} browsers").format(len(loaded)), False)
        else:
            self.show_status(_("No bookmarks were loaded"), True)
        
    def _restore_geometry(self):
        """Restore the stored window size and position. Qt moves a window
        restored off every current screen back onto one."""
        stored = app_info_cache.get(GEOMETRY_KEY)
        if isinstance(stored, str):
            try:
                self.restoreGeometry(QByteArray.fromBase64(stored.encode("ascii")))
            except Exception as e:
                logger.warning(_("Could not restore the window position: {0}").format(e))

    def _store_ui_state(self):
        self.cache_timer.stop()
        app_info_cache.set(GEOMETRY_KEY, bytes(self.saveGeometry().toBase64()).decode("ascii"))
        app_info_cache.store(only_if_changed=True)

    def _network_handler_ended(self, future):
        """Runs on the handler's thread when start() returns."""
        if not future.cancelled() and future.exception() is not None:
            logger.error(_("Error in network handler: {0}").format(future.exception()),
                         browser="MainWindow")
            
    def closeEvent(self, event):
        """Handle window close event"""
        # Decide on saving first: declining keeps the window open.
        modified = self.bookmark_manager.modified_instances()
        if not all(confirm_save_while_running(self, i, closing=True) for i in modified):
            event.ignore()
            return

        logger.info(_("Main window closing, cleaning up resources"))
        self._store_ui_state()
        self.network_tab.cleanup()
        
        if self.network_thread.is_alive():  # a second close finds it stopped
            try:
                self.network_thread.run(self.network_handler.stop(), timeout=5)
            except Exception as e:
                logger.error(_("Error stopping network handler: {0}").format(e), browser="MainWindow")
            self.network_thread.stop()
        
        if modified:
            logger.info(_("Saving modified bookmarks before closing"))
            self.bookmark_manager.save_all_bookmarks()
        
        event.accept()
        
    def show_status(self, message: str, is_error: bool = False):
        """Show a status message in the status label"""
        logger.debug(f"Showing status message: {message} (error: {is_error})")
        # Ensure we're on the main thread
        if threading.current_thread() is not threading.main_thread():
            QTimer.singleShot(0, lambda: self.show_status(message, is_error))
            return
            
        self.status_label.setText(message)
        self.status_label.setStyleSheet(self.app_style.get_status_style(is_error=is_error))
        # Make sure the label is visible
        self.status_label.show()
        
        # Only clear temporary status messages
        if message != _("Ready"):
            # Clear the status after 5 seconds
            QTimer.singleShot(5000, lambda: self.show_status(_("Ready"), False))

    def show_network_status(self, message: str, is_error: bool = False):
        """Show a network status message in the network status label"""
        # Ensure we're on the main thread
        if threading.current_thread() is not threading.main_thread():
            QTimer.singleShot(0, lambda: self.show_network_status(message, is_error))
            return
            
        logger.debug(f"Showing network status: {message} (error: {is_error})")
        self.network_status_label.setText(_("Network: {0}").format(message))
        
        # Set style based on status
        is_disabled = message == _("Not connected")
        self.network_status_label.setStyleSheet(self.app_style.get_status_style(is_error=is_error, is_disabled=is_disabled))
        self.network_status_label.show()
        
        # Only clear temporary network status messages
        if message != _("Not connected"):
            # Clear the status after 5 seconds
            QTimer.singleShot(5000, lambda: self.show_network_status(_("Not connected"), False))

    def handle_service_discovered(self, service_info: dict):
        """Handle service discovery events"""
        message = _("Discovered service: {0} at {1}").format(service_info['name'], service_info['address'])
        self.show_network_status(message, False)

    def emit_status(self, message: str, is_error: bool = False):
        """Emit a status message that will be shown in the status label"""
        self.status_message.emit(message, is_error)
