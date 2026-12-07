"""Dialog for choosing the folder to move bookmarks to."""
from typing import Iterable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit,
                               QStyle, QTreeWidget, QTreeWidgetItem, QVBoxLayout)

from bookmarks_manager.models.bookmark import BookmarkFolder
from lib.translations import _


class FolderPickerDialog(QDialog):
    """The browser's folders as a tree. Folders in `disabled_ids` (and the
    folders below them) are shown but cannot be chosen. With a name in the
    "New folder" field, the caller creates that folder inside the chosen one
    and uses it as the destination."""

    def __init__(self, parent, root: BookmarkFolder, title: str,
                 disabled_ids: Iterable[str] = (), selected_id: Optional[str] = None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self._disabled_ids = set(disabled_ids)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel(_("Choose the destination folder:")))

        self.tree = QTreeWidget()
        self.tree.setHeaderLabel(_("Folders"))
        self._icon = self.style().standardIcon(QStyle.StandardPixmap.SP_DirIcon)
        self._add_folders(root, self.tree.invisibleRootItem(), enabled=True)
        self.tree.itemSelectionChanged.connect(self._update_ok)
        layout.addWidget(self.tree)

        form = QFormLayout()
        self.new_folder_input = QLineEdit()
        self.new_folder_input.setPlaceholderText(_("Optional: created inside the chosen folder"))
        form.addRow(_("New folder:"), self.new_folder_input)
        layout.addLayout(form)

        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                        | QDialogButtonBox.StandardButton.Cancel)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)
        self.resize(450, 550)

        item = self.find_item(selected_id) if selected_id else None
        if item is not None and not item.isDisabled():
            self.tree.setCurrentItem(item)
            self.tree.scrollToItem(item)
        self._update_ok()

    def _add_folders(self, folder: BookmarkFolder, parent_item, enabled: bool):
        for child in folder.children:
            if not isinstance(child, BookmarkFolder):
                continue
            item = QTreeWidgetItem(parent_item)
            item.setText(0, child.title)
            item.setIcon(0, self._icon)
            item.setData(0, Qt.UserRole, child.id)
            child_enabled = enabled and child.id not in self._disabled_ids
            item.setDisabled(not child_enabled)
            self._add_folders(child, item, child_enabled)

    def items(self):
        """Every folder item, depth first."""
        stack = [self.tree.topLevelItem(i) for i in reversed(range(self.tree.topLevelItemCount()))]
        while stack:
            item = stack.pop()
            yield item
            stack.extend(item.child(i) for i in reversed(range(item.childCount())))

    def find_item(self, folder_id: str) -> Optional[QTreeWidgetItem]:
        return next((i for i in self.items() if i.data(0, Qt.UserRole) == folder_id), None)

    def _update_ok(self):
        self.buttons.button(QDialogButtonBox.StandardButton.Ok).setEnabled(
            self.target_id() is not None)

    def target_id(self) -> Optional[str]:
        """The chosen folder's id, or None."""
        item = self.tree.currentItem()
        if item is None or item.isDisabled() or not item.isSelected():
            return None
        return item.data(0, Qt.UserRole)

    def new_folder_title(self) -> str:
        return self.new_folder_input.text().strip()
