"""
UI-test conftest: QApplication, modal-dialog guard, widget teardown and
shared helpers.

PySide6 is imported inside the fixtures and helpers, so collecting the rest
of the suite never needs it. The root conftest sets QT_QPA_PLATFORM=offscreen
and replaces Zeroconf and websockets, so MainWindow and NetworkTab can be
built without touching the network.
"""
import sys

import pytest

from bookmarks_manager.models.bookmark_manager import BookmarkManager


@pytest.fixture(scope="session")
def qapp():
    """Session-scoped QApplication for all UI tests."""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv[:1])
    yield app


@pytest.fixture(autouse=True)
def ui_block_modal_dialogs(monkeypatch):
    """Answer dialogs without showing them.

    Offscreen, nothing can dismiss a modal dialog and the run hangs. Static
    QMessageBox / QInputDialog / QFileDialog calls get a default answer (BookmarkTab hits
    QMessageBox.critical on construction in an empty test home), and
    QDialog.exec rejects. Tests that need another answer override the method
    on the same class.
    """
    from PySide6.QtWidgets import QDialog, QFileDialog, QInputDialog, QMessageBox
    ok, yes = QMessageBox.StandardButton.Ok, QMessageBox.StandardButton.Yes
    for name in ("critical", "warning", "information"):
        monkeypatch.setattr(QMessageBox, name, lambda *a, **kw: ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **kw: yes)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **kw: ("", False))
    for name in ("getOpenFileName", "getSaveFileName"):
        monkeypatch.setattr(QFileDialog, name, lambda *a, **kw: ("", ""))
    rejected = QDialog.DialogCode.Rejected
    monkeypatch.setattr(QDialog, "exec", lambda self: rejected)
    monkeypatch.setattr(QDialog, "exec_", lambda self: rejected, raising=False)


def accept_dialogs(monkeypatch, before_accept=None) -> None:
    """Make QDialog.exec accept; `before_accept(dialog)` can fill its fields."""
    from PySide6.QtWidgets import QDialog

    def _exec(self):
        if before_accept is not None:
            before_accept(self)
        return QDialog.DialogCode.Accepted

    monkeypatch.setattr(QDialog, "exec", _exec)
    monkeypatch.setattr(QDialog, "exec_", _exec, raising=False)


def close_widget(widget) -> None:
    """Tear down a widget a test built without qtbot.addWidget.

    Closing does not delete it; undeleted, every widget built in the run stays
    alive with its signal connections. Outside a running event loop,
    processEvents does not handle deferred deletes, hence sendPostedEvents.
    """
    from PySide6.QtCore import QEvent
    from PySide6.QtWidgets import QApplication
    widget.close()
    widget.deleteLater()
    QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    QApplication.processEvents()


def tree_items(tree):
    """Every QTreeWidgetItem in `tree`, depth first."""
    def visit(item):
        yield item
        for i in range(item.childCount()):
            yield from visit(item.child(i))
    for i in range(tree.topLevelItemCount()):
        yield from visit(tree.topLevelItem(i))


def record_status(widget, signal_name: str = "status_message") -> list:
    """Collect (message, is_error) pairs emitted by `widget`'s status signal."""
    messages = []
    getattr(widget, signal_name).connect(
        lambda msg, is_error: messages.append((msg, is_error)))
    return messages


@pytest.fixture
def chrome_manager(linux_paths, chrome_file) -> BookmarkManager:
    return BookmarkManager(path_manager=linux_paths)


@pytest.fixture
def safari_manager(darwin_paths, safari_file) -> BookmarkManager:
    return BookmarkManager(path_manager=darwin_paths)


@pytest.fixture
def mixed_manager(darwin_paths, safari_file, darwin_chrome_file) -> BookmarkManager:
    """Safari and Chrome available side by side (macOS layout)."""
    return BookmarkManager(path_manager=darwin_paths)
