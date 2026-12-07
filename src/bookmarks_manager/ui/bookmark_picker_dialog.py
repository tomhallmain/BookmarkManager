"""Dialog for choosing bookmarks from a browser's tree."""
from typing import List

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QLabel, QStyle, QTreeWidget,
                               QTreeWidgetItem, QVBoxLayout)

from bookmarks_manager.models.bookmark import Bookmark, BookmarkFolder
from lib.translations import _


class BookmarkPickerDialog(QDialog):
    """The folder tree with a check box per item. Checking a folder checks
    everything inside it; `selected_bookmarks()` returns the checked
    bookmarks in tree order."""

    def __init__(self, parent, root: BookmarkFolder, title: str):
        super().__init__(parent)
        self.setWindowTitle(title)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(_("Check the bookmarks or folders to send:")))

        self.tree = QTreeWidget()
        self.tree.setHeaderLabel(_("Bookmarks"))
        self._folder_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_DirIcon)
        self._bookmark_icon = self.style().standardIcon(QStyle.StandardPixmap.SP_FileIcon)
        self._add_children(root, self.tree.invisibleRootItem())
        layout.addWidget(self.tree)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.resize(500, 600)

    def _add_children(self, folder: BookmarkFolder, parent_item: QTreeWidgetItem):
        for child in folder.children:
            item = QTreeWidgetItem(parent_item)
            item.setText(0, child.title)
            item.setData(0, Qt.UserRole, child)
            item.setCheckState(0, Qt.CheckState.Unchecked)
            if isinstance(child, BookmarkFolder):
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable
                              | Qt.ItemFlag.ItemIsAutoTristate)
                item.setIcon(0, self._folder_icon)
                self._add_children(child, item)
            else:
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setIcon(0, self._bookmark_icon)

    def items(self):
        """Every item, depth first."""
        stack = [self.tree.topLevelItem(i) for i in reversed(range(self.tree.topLevelItemCount()))]
        while stack:
            item = stack.pop()
            yield item
            stack.extend(item.child(i) for i in reversed(range(item.childCount())))

    def selected_bookmarks(self) -> List[Bookmark]:
        return [item.data(0, Qt.UserRole) for item in self.items()
                if isinstance(item.data(0, Qt.UserRole), Bookmark)
                and item.checkState(0) == Qt.CheckState.Checked]
