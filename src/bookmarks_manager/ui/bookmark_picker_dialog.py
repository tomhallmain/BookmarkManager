"""Dialogs for choosing bookmarks and folders from a tree."""
from typing import Callable, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QComboBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QStyle,
                               QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from bookmarks_manager.models.bookmark import Bookmark, BookmarkFolder
from lib.translations import _


class BookmarkPickerDialog(QDialog):
    """The folder tree with a check box per item. Checking a folder checks
    everything inside it.

    With `offer_folders_only`, the user can switch to a tree without
    bookmarks. It starts with everything checked, and a folder can stay
    checked there while those inside it are not. Folders for which `exclude`
    returns True are not shown.
    """

    def __init__(self, parent, root: BookmarkFolder, title: str, *,
                 prompt: Optional[str] = None, checked: bool = False,
                 offer_folders_only: bool = False,
                 exclude: Optional[Callable[[BookmarkFolder], bool]] = None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self._root = root
        self._start_checked = checked
        self._exclude = exclude
        layout = QVBoxLayout(self)

        self.options = QFormLayout()  # subclasses add their own rows
        self.content_combo = QComboBox()
        self.content_combo.addItem(_("Folders and bookmarks"), False)
        self.content_combo.addItem(_("Folders only"), True)
        self.content_combo.currentIndexChanged.connect(self._fill_tree)
        if offer_folders_only:
            self.options.addRow(_("Include:"), self.content_combo)
        else:
            self.content_combo.setParent(self)
            self.content_combo.hide()
        layout.addLayout(self.options)
        layout.addWidget(QLabel(prompt or _("Check the bookmarks or folders to send:")))

        self.tree = QTreeWidget()
        self.tree.setHeaderLabel(_("Bookmarks"))
        self._folder_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_DirIcon)
        self._bookmark_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon)
        self._fill_tree()
        self.tree.itemChanged.connect(self._on_item_changed)
        layout.addWidget(self.tree)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(500, 600)

    def folders_only(self) -> bool:
        return bool(self.content_combo.currentData())

    def _fill_tree(self):
        self.tree.blockSignals(True)
        self.tree.clear()
        self._add_children(self._root, self.tree.invisibleRootItem())
        self.tree.blockSignals(False)

    def _add_children(self, folder: BookmarkFolder, parent_item: QTreeWidgetItem):
        folders_only = self.folders_only()
        state = (Qt.CheckState.Checked if folders_only or self._start_checked
                 else Qt.CheckState.Unchecked)
        for child in folder.children:
            is_folder = isinstance(child, BookmarkFolder)
            if folders_only and not is_folder:
                continue
            if is_folder and self._exclude is not None and self._exclude(child):
                continue
            item = QTreeWidgetItem(parent_item)
            item.setText(0, child.title)
            item.setData(0, Qt.UserRole, child)
            item.setCheckState(0, state)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            if is_folder:
                if not folders_only:
                    item.setFlags(item.flags() | Qt.ItemFlag.ItemIsAutoTristate)
                item.setIcon(0, self._folder_icon)
                self._add_children(child, item)
            else:
                item.setIcon(0, self._bookmark_icon)

    def _on_item_changed(self, item: QTreeWidgetItem, _column: int):
        """With folders only: a change applies to the folders inside, and a
        checked folder needs the ones above it. ItemIsAutoTristate does this
        for the full tree, but would tie a folder's state to its contents."""
        if not self.folders_only():
            return
        state = item.checkState(0)
        self.tree.blockSignals(True)
        for below in self._items_from([item]):
            below.setCheckState(0, state)
        parent = item.parent()
        while parent is not None and state == Qt.CheckState.Checked:
            parent.setCheckState(0, state)
            parent = parent.parent()
        self.tree.blockSignals(False)

    def items(self):
        """Every item, depth first."""
        return self._items_from(
            [self.tree.topLevelItem(i) for i in range(self.tree.topLevelItemCount())])

    @staticmethod
    def _items_from(top_items: List[QTreeWidgetItem]):
        stack = list(reversed(top_items))
        while stack:
            item = stack.pop()
            yield item
            stack.extend(item.child(i) for i in reversed(range(item.childCount())))

    def selected_bookmarks(self) -> List[Bookmark]:
        """The checked bookmarks, in tree order."""
        return [item.data(0, Qt.UserRole) for item in self.items()
                if isinstance(item.data(0, Qt.UserRole), Bookmark)
                and item.checkState(0) == Qt.CheckState.Checked]

    def selected_tree(self) -> BookmarkFolder:
        """A copy of the tree with the checked bookmarks and folders, and the
        folders above them."""
        def copy_checked(item: QTreeWidgetItem, target: BookmarkFolder):
            for i in range(item.childCount()):
                child = item.child(i)
                if child.checkState(0) == Qt.CheckState.Unchecked:
                    continue
                source = child.data(0, Qt.UserRole)
                if isinstance(source, BookmarkFolder):
                    folder = BookmarkFolder(title=source.title)
                    target.add_child(folder)
                    copy_checked(child, folder)
                else:
                    target.add_child(Bookmark(title=source.title, url=source.url))

        tree = BookmarkFolder(title=self._root.title)
        copy_checked(self.tree.invisibleRootItem(), tree)
        return tree


class BookmarkImportDialog(BookmarkPickerDialog):
    """Chooses what to import from a file's tree, and where it goes."""

    def __init__(self, parent, root: BookmarkFolder, title: str):
        super().__init__(parent, root, title, checked=True, offer_folders_only=True,
                         prompt=_("Check the bookmarks or folders to import:"))
        self.target_combo = QComboBox()
        self.target_combo.addItem(_("Merge into my folders"), False)
        self.target_combo.addItem(_("Put into one new folder"), True)
        self.options.addRow(_("Import to:"), self.target_combo)

    def into_new_folder(self) -> bool:
        return bool(self.target_combo.currentData())
