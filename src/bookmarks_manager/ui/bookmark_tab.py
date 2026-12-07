import webbrowser
from typing import Optional

from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
                               QLabel, QTreeWidget, QTreeWidgetItem, QMenu,
                               QInputDialog, QDialog, QComboBox, QMessageBox,
                               QStyle)
from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QAction

from bookmarks_manager.models.bookmark_manager import BookmarkManager
from bookmarks_manager.models.browser_bookmarks import BrowserBookmarks
from bookmarks_manager.models.bookmark import Bookmark, BookmarkFolder
from bookmarks_manager.ui.bookmark_dialog import BookmarkDialog
from bookmarks_manager.ui.save_confirmation import confirm_save_while_running
from bookmarks_manager.persistence.app_info_cache import app_info_cache
from lib.logger import logger
from lib.translations import _


# app_info_cache key of the browser selected in the combo box.
BROWSER_KEY = "bookmark_tab_browser"


class BookmarkTab(QWidget):
    """Tree of one browser's bookmarks, with add/edit/delete.

    The tree shows the in-memory model. Only Refresh reads the file again;
    every action changes the model, saves, and redraws the tree, keeping the
    expanded folders and the selection.
    """
    status_message = Signal(str, bool)  # message, is_error

    def __init__(self, bookmark_manager: BookmarkManager):
        super().__init__()
        self.bookmark_manager = bookmark_manager
        self._shown_browser = None  # browser whose items the tree holds
        self.setup_ui()

    def setup_ui(self):
        layout = QVBoxLayout(self)

        # Browser selection
        browser_layout = QHBoxLayout()
        self.browser_combo = QComboBox()
        self.browser_combo.currentIndexChanged.connect(self.on_browser_changed)
        refresh_button = QPushButton(_("Refresh"))
        refresh_button.clicked.connect(self.refresh_bookmarks)

        browser_layout.addWidget(QLabel(_("Browser:")))
        browser_layout.addWidget(self.browser_combo)
        browser_layout.addWidget(refresh_button)
        layout.addLayout(browser_layout)

        # Bookmark tree
        self.tree = QTreeWidget()
        self.tree.setHeaderLabel(_("Bookmarks"))
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.show_context_menu)
        layout.addWidget(self.tree)

        self.load_supported_browsers()

    def load_supported_browsers(self):
        """Fill the browser list with the browsers that loaded, and show the
        first one that has bookmarks."""
        available = self.bookmark_manager.load_supported_browsers()
        if not available:
            QMessageBox.critical(self, _("Error"), _("No browser bookmark paths were found"))
            return

        self.bookmark_manager.ensure_loaded()
        loaded = [b for b in available
                  if self.bookmark_manager.get_browser_instance(b).root_folder is not None]
        if not loaded:
            QMessageBox.critical(self, _("Error"), _("Failed to load bookmarks from any browser"))
            return

        # The browser chosen last time, if it loaded; else the first with bookmarks.
        start = next((b for b in loaded if b.value == app_info_cache.get(BROWSER_KEY)), None)
        if start is None:
            start = next((b for b in loaded
                          if self.bookmark_manager.get_browser_instance(b).has_bookmarks()),
                         loaded[0])
        logger.debug("Starting with browser", browser=start.value)
        self.bookmark_manager.current_browser = start

        self.browser_combo.blockSignals(True)
        for browser in loaded:
            self.browser_combo.addItem(browser.value, browser)
        self.browser_combo.setCurrentIndex(loaded.index(start))
        self.browser_combo.blockSignals(False)
        self.show_current_browser()

    def refresh_bookmarks(self):
        """Read the current browser's file again."""
        browser_instance = self.bookmark_manager.get_current_browser_instance()
        if not browser_instance:
            self.status_message.emit(_("No browser selected"), True)
            return

        if browser_instance.refresh_bookmarks():
            self.show_current_browser()
            self.status_message.emit(_("Bookmarks refreshed successfully"), False)
        else:
            QMessageBox.critical(self, _("Error"), _("Failed to refresh bookmarks"))
            self.status_message.emit(_("Failed to refresh bookmarks"), True)

    def on_browser_changed(self, index: int):
        """Show the selected browser, loading it if it was not loaded yet."""
        if index < 0:
            return
        browser = self.browser_combo.itemData(index)
        self.bookmark_manager.current_browser = browser
        app_info_cache.set(BROWSER_KEY, browser.value)
        browser_instance = self.bookmark_manager.get_current_browser_instance()
        if browser_instance.root_folder is None:
            if not browser_instance.load_browser_bookmarks():
                self.tree.clear()
                self._shown_browser = None
                QMessageBox.critical(self, _("Error"),
                                     _("Failed to load bookmarks for {0}").format(browser.value))
                self.status_message.emit(_("Failed to load bookmarks"), True)
                return
            self.status_message.emit(_("Loaded bookmarks from {0}").format(browser.value), False)
        self.show_current_browser()

    def show_current_browser(self):
        """Redraw the tree from the current browser's model. Expanded folders
        and the selection are kept while the same browser stays shown."""
        browser_instance = self.bookmark_manager.get_current_browser_instance()
        browser = browser_instance.browser_type if browser_instance else None
        same_browser = browser is not None and browser == self._shown_browser
        expanded, selected = self._tree_state() if same_browser else (set(), None)

        self.tree.clear()
        self._shown_browser = None
        if not browser_instance or not browser_instance.root_folder:
            return
        self.populate_tree(browser_instance.root_folder)
        self._shown_browser = browser
        self._restore_tree_state(expanded, selected)

    def _tree_state(self):
        expanded, selected = set(), None
        for item in self._tree_items():
            if item.isExpanded():
                expanded.add(item.data(0, Qt.UserRole))
        current = self.tree.currentItem()
        if current is not None:
            selected = current.data(0, Qt.UserRole)
        return expanded, selected

    def _restore_tree_state(self, expanded, selected):
        for item in self._tree_items():
            item_id = item.data(0, Qt.UserRole)
            if item_id in expanded:
                item.setExpanded(True)
            if item_id == selected:
                self.tree.setCurrentItem(item)

    def _tree_items(self):
        stack = [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())]
        while stack:
            item = stack.pop()
            yield item
            stack.extend(item.child(i) for i in range(item.childCount()))

    def populate_tree(self, folder: BookmarkFolder, parent_item: QTreeWidgetItem = None):
        """Add `folder`'s children to the tree, under `parent_item`."""
        if parent_item is None:
            parent_item = self.tree
        folder_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_DirIcon)
        bookmark_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon)

        for child in folder.children:
            item = QTreeWidgetItem(parent_item)
            item.setText(0, child.title)
            item.setData(0, Qt.UserRole, child.id)
            if isinstance(child, BookmarkFolder):
                item.setIcon(0, folder_icon)
                self.populate_tree(child, item)
            else:
                item.setIcon(0, bookmark_icon)

    def show_context_menu(self, position):
        """Show the context menu for the item under `position`."""
        item = self.tree.itemAt(position)
        if not item:
            return
        menu = self.build_context_menu(item.data(0, Qt.UserRole))
        if menu is not None:
            menu.exec_(self.tree.mapToGlobal(position))
            menu.deleteLater()

    def build_context_menu(self, item_id: str) -> Optional[QMenu]:
        """The context menu for the item with `item_id`, or None when there is
        nothing to offer. Browsers that cannot be saved get no edit actions,
        and top-level folders cannot be deleted."""
        browser_instance = self.bookmark_manager.get_current_browser_instance()
        if not browser_instance or not browser_instance.root_folder:
            return None
        bookmark_item = browser_instance.root_folder.find_child(item_id)
        if bookmark_item is None:
            return None
        editable = browser_instance.can_save
        if isinstance(bookmark_item, BookmarkFolder) and not editable:
            return None

        menu = QMenu(self)

        def add_action(text, handler):
            action = QAction(text, menu)
            action.triggered.connect(handler)
            menu.addAction(action)

        if isinstance(bookmark_item, Bookmark):
            add_action(_("Open in Browser"), lambda: self.open_bookmark(bookmark_item))
            if editable:
                add_action(_("Edit"), lambda: self.edit_bookmark(bookmark_item))
                add_action(_("Delete"), lambda: self.delete_bookmark(item_id))
        else:
            add_action(_("Add Bookmark"), lambda: self.add_bookmark(item_id))
            add_action(_("Add Folder"), lambda: self.add_folder(item_id))
            if not browser_instance.is_root_folder(bookmark_item):
                add_action(_("Delete"), lambda: self.delete_bookmark(item_id))
        return menu

    def open_bookmark(self, bookmark: Bookmark):
        """Open the bookmark in the default browser"""
        webbrowser.open(bookmark.url)

    def _save_and_show(self, browser_instance: BrowserBookmarks, success_message: str) -> bool:
        """Redraw the tree after a change, then save.

        If the user declines saving to a running browser, or the save fails,
        the change stays in memory and marked modified, so Save All Changes
        in the Cross-Browser tab (or closing the window) can save it later.
        """
        self.show_current_browser()
        name = browser_instance.browser_type.value
        if not confirm_save_while_running(self, browser_instance):
            self.status_message.emit(
                _("Not saved: {0} is running. Close it, then use Save All Changes "
                  "in the Cross-Browser tab.").format(name), True)
            return False
        if not browser_instance.save_bookmarks():
            QMessageBox.critical(
                self, _("Error"),
                _("Failed to save bookmarks for {0}. The change is kept; use Save All "
                  "Changes in the Cross-Browser tab to try again.").format(name))
            self.status_message.emit(_("Failed to save bookmarks for {0}").format(name), True)
            return False
        self.status_message.emit(success_message, False)
        return True

    def edit_bookmark(self, bookmark: Bookmark):
        """Edit a bookmark's title and URL"""
        dialog = BookmarkDialog(self, bookmark)
        if dialog.exec() != QDialog.Accepted:
            return
        if not dialog.is_valid():
            QMessageBox.warning(self, _("Error"), _("Title and URL are required"))
            self.status_message.emit(_("Failed to update bookmark - missing fields"), True)
            return
        browser_instance = self.bookmark_manager.get_current_browser_instance()
        if browser_instance:
            browser_instance.edit_bookmark(bookmark, dialog.title(), dialog.url())
            self._save_and_show(browser_instance, _("Bookmark updated successfully"))

    def add_bookmark(self, parent_id: str = None):
        """Add a new bookmark"""
        dialog = BookmarkDialog(self)
        if dialog.exec() != QDialog.Accepted:
            return
        if not dialog.is_valid():
            QMessageBox.warning(self, _("Error"), _("Title and URL are required"))
            self.status_message.emit(_("Failed to add bookmark - missing fields"), True)
            return
        browser_instance = self.bookmark_manager.get_current_browser_instance()
        if browser_instance and browser_instance.add_bookmark(dialog.title(), dialog.url(), parent_id):
            self._save_and_show(browser_instance, _("Bookmark added successfully"))
        else:
            self.status_message.emit(_("Failed to add bookmark"), True)

    def add_folder(self, parent_id: str = None):
        """Add a new folder"""
        title, ok = QInputDialog.getText(self, _("Add Folder"), _("Enter folder name:"))
        if not ok:
            return
        title = title.strip()
        if not title:
            self.status_message.emit(_("Failed to add folder - missing name"), True)
            return
        browser_instance = self.bookmark_manager.get_current_browser_instance()
        if browser_instance and browser_instance.add_folder(title, parent_id):
            self._save_and_show(browser_instance, _("Folder added successfully"))
        else:
            self.status_message.emit(_("Failed to add folder"), True)

    def delete_bookmark(self, item_id: str):
        """Delete a bookmark or folder after asking"""
        browser_instance = self.bookmark_manager.get_current_browser_instance()
        item = None
        if browser_instance and browser_instance.root_folder:
            item = browser_instance.root_folder.find_child(item_id)
        if item is None or browser_instance.is_root_folder(item):
            QMessageBox.critical(self, _("Error"), _("Failed to delete item"))
            self.status_message.emit(_("Failed to delete item"), True)
            return

        if isinstance(item, BookmarkFolder):
            count = _count_items(item)
            question = _("Delete the folder \"{0}\" and the {1} items in it?").format(item.title, count)
        else:
            question = _("Delete the bookmark \"{0}\"?").format(item.title)
        answer = QMessageBox.question(
            self, _("Delete"), question,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return

        if browser_instance.delete_item(item_id):
            self._save_and_show(browser_instance, _("Item deleted successfully"))
        else:
            QMessageBox.critical(self, _("Error"), _("Failed to delete item"))
            self.status_message.emit(_("Failed to delete item"), True)


def _count_items(folder: BookmarkFolder) -> int:
    """Bookmarks and folders inside `folder`, at any depth."""
    return sum(1 + (_count_items(c) if isinstance(c, BookmarkFolder) else 0)
               for c in folder.children)
