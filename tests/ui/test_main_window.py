"""MainWindow with Zeroconf and websockets replaced by the root conftest.

MainWindow builds its own BookmarkManager with a default PathManager, so the
browser file goes where PathManager expects it on the host OS, inside the
per-test home.
"""
import json

import pytest

from models.bookmark import BrowserType
from models.browser_bookmarks import BrowserBookmarks
from models.path_manager import PathManager
from tests.fixtures.browser_data import chrome_bookmarks_data
from tests.ui.conftest import tree_items
from ui.main_window import MainWindow


@pytest.fixture
def host_chrome_file(fake_home):
    path = PathManager().get_bookmark_paths(BrowserType.CHROME)[0]
    assert fake_home.resolve() in path.resolve().parents
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(chrome_bookmarks_data()), encoding="utf-8")
    return path


@pytest.fixture
def load_calls(monkeypatch):
    calls = []
    original = BrowserBookmarks.load_browser_bookmarks

    def counting(self):
        calls.append(self.browser_type)
        return original(self)

    monkeypatch.setattr(BrowserBookmarks, "load_browser_bookmarks", counting)
    return calls


def test_startup_shows_bookmarks_in_every_tab(qtbot, host_chrome_file):
    win = MainWindow()
    qtbot.addWidget(win)
    qtbot.wait(300)

    titles = {item.text(0) for item in tree_items(win.bookmark_tab.tree)}
    assert {"Example", "Python Docs"} <= titles
    win.cross_browser_tab.search_input.setText("python")
    win.cross_browser_tab.search_bookmarks()
    assert [i.text(0) for i in tree_items(win.cross_browser_tab.search_results)] == ["Python Docs"]


@pytest.mark.xfail(
    reason="Startup parses each browser several times: has_valid_bookmark_path, "
           "BookmarkTab, CrossBrowserTab.__init__ and MainWindow's "
           "QTimer.singleShot each load",
)
def test_startup_loads_each_browser_once(qtbot, host_chrome_file, load_calls):
    win = MainWindow()
    qtbot.addWidget(win)
    qtbot.wait(300)  # past MainWindow's 100 ms QTimer.singleShot load

    assert load_calls == [BrowserType.CHROME]


@pytest.mark.xfail(
    reason="MainWindow.closeEvent does not stop NetworkTab's ServiceBrowser; "
           "NetworkTab.closeEvent never fires for a tab page",
)
def test_close_stops_service_browser(qtbot, host_chrome_file):
    win = MainWindow()
    qtbot.addWidget(win)
    browser = win.network_tab.service_browser
    qtbot.waitUntil(lambda: browser._is_running, timeout=2000)

    win.close()

    assert not browser._is_running


def test_close_with_running_browser_declined_keeps_window_open(
        qtbot, host_chrome_file, running_processes, monkeypatch):
    from PySide6.QtGui import QCloseEvent
    from PySide6.QtWidgets import QMessageBox
    from tests.fixtures.browser_data import find_by_title
    win = MainWindow()
    qtbot.addWidget(win)
    qtbot.wait(300)
    instance = win.bookmark_manager.get_browser_instance(BrowserType.CHROME)
    example = find_by_title(instance.root_folder, "Example")
    instance.edit_bookmark(example, "Renamed", example.url)
    before = host_chrome_file.read_bytes()
    running_processes.update({"chrome", "google chrome"})
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a, **kw: QMessageBox.StandardButton.No)

    event = QCloseEvent()
    win.closeEvent(event)

    assert not event.isAccepted()
    assert host_chrome_file.read_bytes() == before
    # Let qtbot's teardown close the window without asking again.
    instance.is_modified = False
