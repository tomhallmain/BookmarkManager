import webbrowser
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional, Set, Tuple

from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout, QPushButton,
                               QLabel, QTreeWidget, QTreeWidgetItem, QMenu,
                               QInputDialog, QDialog, QComboBox, QMessageBox,
                               QStyle, QLineEdit, QAbstractItemView, QFileDialog)
from PySide6.QtCore import QItemSelectionModel, QPoint, QStandardPaths, Qt, Signal
from PySide6.QtGui import QAction

from bookmarks_manager.models import bookmark_html
from bookmarks_manager.models.bookmark_manager import BookmarkManager
from bookmarks_manager.models.browser_bookmarks import BrowserBookmarks
from bookmarks_manager.models.bookmark import Bookmark, BookmarkFolder
from bookmarks_manager.ui.bookmark_dialog import BookmarkDialog
from bookmarks_manager.ui.bookmark_picker_dialog import (BookmarkImportDialog,
                                                         BookmarkPickerDialog)
from bookmarks_manager.ui.folder_picker_dialog import FolderPickerDialog
from bookmarks_manager.ui.save_confirmation import confirm_save_while_running
from bookmarks_manager.persistence.app_info_cache import app_info_cache
from lib.logger import logger
from lib.translations import _


# app_info_cache keys: the browser selected in the combo box, and per
# browser the folder bookmarks were last moved to.
BROWSER_KEY = "bookmark_tab_browser"
MOVE_TARGETS_KEY = "move_target_folders"

# Ids from the top-level folder down to an item. A moved item's path changes.
ItemPath = Tuple[str, ...]


@dataclass
class _TreeState:
    """What a redraw of the tree restores."""
    expanded: Set[str] = field(default_factory=set)  # folder ids
    shown: List[ItemPath] = field(default_factory=list)  # rows, top to bottom
    current: Optional[ItemPath] = None
    current_selected: bool = False
    top: Optional[ItemPath] = None  # first row in the viewport
    top_offset: int = 0  # its y; negative when partly scrolled out


class BookmarkTab(QWidget):
    """Tree of one browser's bookmarks, with add/edit/delete/move.

    The tree shows the in-memory model. Only Refresh reads the file again;
    every action changes the model, saves, and redraws the tree, keeping the
    expanded folders, the current item and the scroll position.

    The filter field hides items whose title does not contain its text.
    Folders holding matches stay visible and expanded but cannot be
    selected, so selecting everything (Ctrl+A) selects only the matches.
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
        self.export_button = QPushButton(_("Export..."))
        self.export_button.clicked.connect(self.export_bookmarks)
        self.import_button = QPushButton(_("Import..."))
        self.import_button.clicked.connect(self.import_bookmarks)
        browser_layout.addWidget(self.export_button)
        browser_layout.addWidget(self.import_button)
        layout.addLayout(browser_layout)

        filter_layout = QHBoxLayout()
        self.filter_input = QLineEdit()
        self.filter_input.setPlaceholderText(_("Filter by name..."))
        self.filter_input.setClearButtonEnabled(True)
        self.filter_input.textChanged.connect(self.apply_filter)
        self.match_label = QLabel()
        filter_layout.addWidget(self.filter_input)
        filter_layout.addWidget(self.match_label)
        layout.addLayout(filter_layout)

        # Bookmark tree
        self.tree = QTreeWidget()
        self.tree.setHeaderLabel(_("Bookmarks"))
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.tree.setContextMenuPolicy(Qt.CustomContextMenu)
        self.tree.customContextMenuRequested.connect(self.show_context_menu)
        layout.addWidget(self.tree)

        self._update_file_buttons()
        self.load_supported_browsers()

    def _update_file_buttons(self):
        """Offer export and import as far as the current browser allows."""
        instance = self.bookmark_manager.get_current_browser_instance()
        loaded = instance is not None and instance.root_folder is not None
        self.export_button.setEnabled(loaded)
        self.import_button.setEnabled(loaded and instance.can_save)
        self.import_button.setToolTip(
            _("{0} bookmarks cannot be changed here. Import the file in {0} itself.").format(
                instance.browser_type.value) if loaded and not instance.can_save else "")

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
                self._update_file_buttons()
                QMessageBox.critical(self, _("Error"),
                                     _("Failed to load bookmarks for {0}").format(browser.value))
                self.status_message.emit(_("Failed to load bookmarks"), True)
                return
            self.status_message.emit(_("Loaded bookmarks from {0}").format(browser.value), False)
        self.show_current_browser()

    def show_current_browser(self):
        """Redraw the tree from the current browser's model. Expanded folders,
        the current item and the scroll position are kept while the same
        browser stays shown."""
        browser_instance = self.bookmark_manager.get_current_browser_instance()
        browser = browser_instance.browser_type if browser_instance else None
        same_browser = browser is not None and browser == self._shown_browser
        state = self._tree_state() if same_browser else _TreeState()

        self._update_file_buttons()
        self.tree.clear()
        self._shown_browser = None
        if not browser_instance or not browser_instance.root_folder:
            return
        self.populate_tree(browser_instance.root_folder)
        self._shown_browser = browser
        for item in self._tree_items():
            if item.data(0, Qt.UserRole) in state.expanded:
                item.setExpanded(True)
        self.apply_filter()
        # Last, because expanding and hiding rows shifts the others.
        self._restore_position(state)

    def apply_filter(self):
        """Show the items whose title contains the filter text, and the
        folders on the way to them."""
        query = self.filter_input.text().strip().lower()
        matches = 0

        def visit(item) -> bool:
            nonlocal matches
            match = bool(query) and query in item.text(0).lower()
            matches += match
            child_visible = False
            for i in range(item.childCount()):
                if visit(item.child(i)):
                    child_visible = True
            visible = not query or match or child_visible
            item.setHidden(not visible)
            selectable = not query or match
            flags = item.flags()
            item.setFlags(flags | Qt.ItemFlag.ItemIsSelectable if selectable
                          else flags & ~Qt.ItemFlag.ItemIsSelectable)
            if not selectable or not visible:
                item.setSelected(False)
            if query and child_visible:
                item.setExpanded(True)
            return visible

        for i in range(self.tree.topLevelItemCount()):
            visit(self.tree.topLevelItem(i))
        self.match_label.setText(_("{0} matches").format(matches) if query else "")

    def matching_items(self) -> List[QTreeWidgetItem]:
        """The items the filter matches; empty without a filter."""
        if not self.filter_input.text().strip():
            return []
        return [i for i in self._tree_items()
                if not i.isHidden() and i.flags() & Qt.ItemFlag.ItemIsSelectable]

    def select_all_matches(self):
        self.tree.clearSelection()
        for item in self.matching_items():
            item.setSelected(True)

    def selected_ids(self) -> List[str]:
        """Ids of the selected items that are visible, in tree order."""
        selected = {id(i) for i in self.tree.selectedItems()}
        return [i.data(0, Qt.UserRole) for i in self._tree_items_in_order()
                if id(i) in selected and not i.isHidden()]

    def _tree_items_in_order(self):
        stack = [self.tree.topLevelItem(i) for i in reversed(range(self.tree.topLevelItemCount()))]
        while stack:
            item = stack.pop()
            yield item
            stack.extend(item.child(i) for i in reversed(range(item.childCount())))

    def _tree_state(self) -> _TreeState:
        state = _TreeState()
        shown = set()
        for item in self._tree_items_in_order():
            path = _item_path(item)
            if item.isExpanded():
                state.expanded.add(path[-1])
            parent = item.parent()
            if not item.isHidden() and (
                    parent is None or (path[:-1] in shown and parent.isExpanded())):
                shown.add(path)
                state.shown.append(path)
        current = self.tree.currentItem()
        if current is not None:
            state.current = _item_path(current)
            state.current_selected = current.isSelected()
        top = self.tree.itemAt(QPoint(0, 0))
        if top is not None:
            state.top = _item_path(top)
            state.top_offset = self.tree.visualItemRect(top).top()
        return state

    def _restore_position(self, state: _TreeState):
        """Restore the current item and the scroll position. If the item was
        moved or deleted, the nearest row that stayed in place is used, so
        the view stays where the user was working."""
        items = {_item_path(i): i for i in self._tree_items() if not i.isHidden()}

        current = _nearest_item(state.current, state.shown, items)
        if current is not None:
            # A row standing in for the current one is not selected: the
            # user did not choose it.
            keep_selected = state.current_selected and _item_path(current) == state.current
            flag = QItemSelectionModel.SelectionFlag
            # Auto-scroll would expand the folders above the item and scroll to it.
            self.tree.setAutoScroll(False)
            self.tree.setCurrentItem(
                current, 0, flag.ClearAndSelect if keep_selected else flag.NoUpdate)
            self.tree.setAutoScroll(True)

        top = _nearest_item(state.top, state.shown, items)
        if top is not None:
            self.tree.scrollToItem(top, QAbstractItemView.ScrollHint.PositionAtTop)
            bar = self.tree.verticalScrollBar()
            bar.setValue(bar.value() - state.top_offset)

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
        """Show the context menu for the item under `position`, or for the
        whole selection if that item is part of it."""
        item = self.tree.itemAt(position)
        if not item:
            return
        item_id = item.data(0, Qt.UserRole)
        selected = self.selected_ids() if item.isSelected() else [item_id]
        menu = self.build_context_menu(item_id, selected)
        if menu is not None:
            menu.exec_(self.tree.mapToGlobal(position))
            menu.deleteLater()

    def build_context_menu(self, item_id: str,
                           selected_ids: Optional[List[str]] = None) -> Optional[QMenu]:
        """The context menu for the item with `item_id`, or for all of
        `selected_ids` when more than one is selected; None when there is
        nothing to offer. Browsers that cannot be saved get no edit actions,
        and top-level folders cannot be deleted or moved."""
        browser_instance = self.bookmark_manager.get_current_browser_instance()
        if not browser_instance or not browser_instance.root_folder:
            return None
        bookmark_item = browser_instance.root_folder.find_child(item_id)
        if bookmark_item is None:
            return None
        editable = browser_instance.can_save
        if not editable and (isinstance(bookmark_item, BookmarkFolder)
                             or (selected_ids and len(selected_ids) > 1)):
            return None

        menu = QMenu(self)

        def add_action(text, handler):
            action = QAction(text, menu)
            action.triggered.connect(handler)
            menu.addAction(action)

        if selected_ids and len(selected_ids) > 1:
            ids = list(selected_ids)
            add_action(_("Move {0} Items to Folder...").format(len(ids)),
                       lambda: self.move_items(ids))
            if self.matching_items():
                add_action(_("Select All Matches"), self.select_all_matches)
            return menu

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
        if editable:
            movable = not browser_instance.is_root_folder(bookmark_item)
            has_matches = bool(self.matching_items())
            if movable or has_matches:
                menu.addSeparator()
            if movable:
                add_action(_("Move to Folder..."), lambda: self.move_items([item_id]))
            if has_matches:
                add_action(_("Select All Matches"), self.select_all_matches)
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

    def move_items(self, item_ids: List[str]):
        """Ask for a destination folder (optionally a new one inside it)
        and move the items there."""
        browser_instance = self.bookmark_manager.get_current_browser_instance()
        if not browser_instance or not browser_instance.root_folder or not browser_instance.can_save:
            return
        root = browser_instance.root_folder
        items = [root.find_child(i) for i in item_ids]
        items = [i for i in items if i is not None]
        if not items:
            return
        browser = browser_instance.browser_type.value
        # A folder cannot go into itself; the Reading List takes no moves.
        disabled = {i.id for i in items if isinstance(i, BookmarkFolder)}
        stack = list(root.children)
        while stack:
            folder = stack.pop()
            if isinstance(folder, BookmarkFolder):
                if browser_instance.is_reading_list(folder):
                    disabled.add(folder.id)
                stack.extend(folder.children)
        last_targets = app_info_cache.get(MOVE_TARGETS_KEY)
        last_target = last_targets.get(browser) if isinstance(last_targets, dict) else None

        title = (_("Move \"{0}\"").format(items[0].title) if len(items) == 1
                 else _("Move {0} Items").format(len(items)))
        dialog = FolderPickerDialog(self, root, title, disabled, last_target)
        if dialog.exec() != QDialog.Accepted or dialog.target_id() is None:
            return

        target_id = dialog.target_id()
        new_title = dialog.new_folder_title()
        if new_title:
            target = browser_instance.add_folder(new_title, target_id)
        else:
            target = root.find_child(target_id)
        moved = browser_instance.move_items([i.id for i in items], target.id)
        if not moved and not new_title:
            self.status_message.emit(_("Nothing was moved: the items are already there "
                                       "or cannot be moved"), True)
            return

        targets = dict(last_targets) if isinstance(last_targets, dict) else {}
        targets[browser] = target.id
        app_info_cache.set(MOVE_TARGETS_KEY, targets)
        self._save_and_show(browser_instance,
                            _("Moved {0} items to \"{1}\"").format(moved, target.title))

    def export_bookmarks(self):
        """Save the folders and bookmarks the user checks to an HTML bookmark
        file."""
        browser_instance = self.bookmark_manager.get_current_browser_instance()
        if not browser_instance or not browser_instance.root_folder:
            return
        browser = browser_instance.browser_type.value
        dialog = BookmarkPickerDialog(
            self, browser_instance.root_folder, _("Export from {0}").format(browser),
            prompt=_("Check the bookmarks or folders to export:"),
            offer_folders_only=True, exclude=browser_instance.is_reading_list)
        if dialog.exec() != QDialog.Accepted:
            return
        chosen = dialog.selected_tree()
        if not bookmark_html.top_level_items(chosen):
            QMessageBox.warning(self, _("Warning"), _("There is nothing to export in the selection"))
            return
        path = self._ask_export_path(
            _("{0} bookmarks {1}.html").format(browser, date.today().isoformat()))
        if not path:
            return
        try:
            bookmark_html.write_file(path, chosen)
        except OSError as e:
            logger.error(_("Error exporting bookmarks: {0}").format(e), browser=browser)
            QMessageBox.critical(self, _("Error"), _("Failed to export bookmarks: {0}").format(e))
            self.status_message.emit(_("Failed to export bookmarks"), True)
            return
        self.status_message.emit(_("Exported to {0}").format(path), False)

    def _ask_export_path(self, suggested_name: str) -> Optional[str]:
        # Not getSaveFileName: with a default suffix set on the dialog, the
        # question before overwriting is about the final name.
        dialog = QFileDialog(self, _("Export Bookmarks"), _documents_dir(), _file_filter())
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.setDefaultSuffix("html")
        dialog.selectFile(suggested_name)
        if dialog.exec() != QDialog.Accepted:
            return None
        return next(iter(dialog.selectedFiles()), None)

    def import_bookmarks(self):
        """Add what the user checks in an HTML bookmark file to the current
        browser."""
        browser_instance = self.bookmark_manager.get_current_browser_instance()
        if (not browser_instance or not browser_instance.root_folder
                or not browser_instance.can_save):
            return
        browser = browser_instance.browser_type
        path, _filter = QFileDialog.getOpenFileName(
            self, _("Import Bookmarks"), _documents_dir(), _file_filter())
        if not path:
            return
        try:
            tree = bookmark_html.read_file(path)
        except OSError as e:
            logger.error(_("Error reading bookmark file: {0}").format(e), browser=browser.value)
            QMessageBox.critical(self, _("Error"), _("Failed to read the file: {0}").format(e))
            self.status_message.emit(_("Failed to import bookmarks"), True)
            return
        if not tree.children:
            QMessageBox.warning(self, _("Warning"),
                                _("No bookmarks or folders were found in this file"))
            return

        dialog = BookmarkImportDialog(self, tree, _("Import into {0}").format(browser.value))
        if dialog.exec() != QDialog.Accepted:
            return
        result = self.bookmark_manager.import_tree(
            browser, dialog.selected_tree(),
            Path(path).stem if dialog.into_new_folder() else None)
        if not result.changed:
            QMessageBox.information(
                self, _("Import Bookmarks"),
                _("There was nothing new to import ({0} bookmarks skipped)").format(result.skipped))
            return
        self._save_and_show(
            browser_instance,
            _("Imported {0} bookmarks and created {1} folders ({2} bookmarks skipped)").format(
                result.bookmarks, result.folders, result.skipped))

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


def _documents_dir() -> str:
    return QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)


def _file_filter() -> str:
    return _("Bookmark files (*.html *.htm)")


def _item_path(item: QTreeWidgetItem) -> ItemPath:
    ids = []
    while item is not None:
        ids.append(item.data(0, Qt.UserRole))
        item = item.parent()
    return tuple(reversed(ids))


def _nearest_item(path: Optional[ItemPath], shown: List[ItemPath],
                  items: Dict[ItemPath, QTreeWidgetItem]) -> Optional[QTreeWidgetItem]:
    """The item at `path`. If it is gone, the item of the next row in `shown`
    that still exists, else of the closest previous one."""
    if path in items or path not in shown:
        return items.get(path)
    at = shown.index(path)
    candidates = shown[at + 1:] + shown[:at][::-1]
    return next((items[p] for p in candidates if p in items), None)


def _count_items(folder: BookmarkFolder) -> int:
    """Bookmarks and folders inside `folder`, at any depth."""
    return sum(1 + (_count_items(c) if isinstance(c, BookmarkFolder) else 0)
               for c in folder.children)
