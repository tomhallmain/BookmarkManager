"""Dialog for adding and editing a bookmark."""
from typing import Optional

from PySide6.QtWidgets import (QDialog, QDialogButtonBox, QFormLayout, QLineEdit,
                               QMessageBox)

from bookmarks_manager.models.bookmark import Bookmark
from lib.translations import _


class BookmarkDialog(QDialog):
    """Title and URL, both required. OK keeps the dialog open while a field
    is empty; callers check `is_valid()` as well."""

    def __init__(self, parent=None, bookmark: Optional[Bookmark] = None):
        super().__init__(parent)
        self.setWindowTitle(_("Edit Bookmark") if bookmark else _("Add Bookmark"))
        layout = QFormLayout(self)

        self.title_input = QLineEdit(bookmark.title if bookmark else "")
        self.url_input = QLineEdit(bookmark.url if bookmark else "")
        layout.addRow(_("Title:"), self.title_input)
        layout.addRow(_("URL:"), self.url_input)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok
                                   | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addRow(buttons)

    def title(self) -> str:
        return self.title_input.text().strip()

    def url(self) -> str:
        return self.url_input.text().strip()

    def is_valid(self) -> bool:
        return bool(self.title() and self.url())

    def accept(self):
        if not self.is_valid():
            QMessageBox.warning(self, _("Error"), _("Title and URL are required"))
            return
        super().accept()
