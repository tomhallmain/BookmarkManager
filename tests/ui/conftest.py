"""
UI-test conftest: QApplication, modal-dialog guard and widget teardown.

PySide6 is imported inside the fixtures, so collecting the rest of the suite
never needs it. The root conftest sets QT_QPA_PLATFORM=offscreen.

Not yet covered: MainWindow starts NetworkHandler (websocket server plus a
zeroconf announcement on the real LAN) on a thread, and NetworkTab starts a
zeroconf ServiceBrowser thread. A fixture that builds either must stub those
starts first.
"""
import sys

import pytest


@pytest.fixture(scope="session")
def qapp():
    """Session-scoped QApplication for all UI tests."""
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication(sys.argv[:1])
    yield app


@pytest.fixture(autouse=True)
def ui_block_modal_dialogs(monkeypatch):
    """Answer QMessageBox / QInputDialog calls without showing them.

    Widgets call these static methods directly; offscreen, nothing can dismiss
    them and the run hangs. BookmarkTab hits this on construction in an empty
    test home ("No browser bookmark paths were found"). Tests of a dialog
    override the method on the same class.
    """
    from PySide6.QtWidgets import QInputDialog, QMessageBox
    ok, yes = QMessageBox.StandardButton.Ok, QMessageBox.StandardButton.Yes
    for name in ("critical", "warning", "information"):
        monkeypatch.setattr(QMessageBox, name, lambda *a, **kw: ok)
    monkeypatch.setattr(QMessageBox, "question", lambda *a, **kw: yes)
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **kw: ("", False))


def close_widget(widget) -> None:
    """Tear down a widget a test built.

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
