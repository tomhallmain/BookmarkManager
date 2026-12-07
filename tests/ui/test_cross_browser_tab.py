"""CrossBrowserTab against isolated browser files (no MainWindow)."""
import plistlib

import pytest

from bookmarks_manager.models.bookmark import BrowserType
from tests.fixtures.browser_data import find_by_title
from tests.ui.conftest import tree_items
from bookmarks_manager.ui.cross_browser_tab import CrossBrowserTab
from lib.translations import _


@pytest.fixture
def safari_cross_tab(qtbot, safari_manager):
    tab = CrossBrowserTab(safari_manager)
    qtbot.addWidget(tab)
    return tab


def test_save_without_changes_leaves_files_untouched(safari_cross_tab, safari_file):
    before = safari_file.read_bytes()

    safari_cross_tab.save_all_changes()

    assert safari_file.read_bytes() == before


def test_save_after_edit_writes_the_edit(safari_cross_tab, safari_manager, safari_file):
    instance = safari_manager.get_browser_instance(BrowserType.SAFARI)
    apple = find_by_title(instance.root_folder, "Apple")
    instance.edit_bookmark(apple, "Apple Inc", apple.url)

    safari_cross_tab.save_all_changes()

    with open(safari_file, "rb") as f:
        bar = plistlib.load(f)["Children"][0]
    assert [c["URIDictionary"]["title"] for c in bar["Children"]] == ["Apple Inc"]


def test_search_covers_all_browsers(qtbot, mixed_manager):
    tab = CrossBrowserTab(mixed_manager)
    qtbot.addWidget(tab)

    tab.search_input.setText("https")
    tab.search_bookmarks()

    rows = {(item.text(0), item.text(2)) for item in tree_items(tab.search_results)}
    assert rows == {("Apple", "Safari"), ("Example", "Chrome"), ("Python Docs", "Chrome")}


def record_message_boxes(monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    shown = []
    for kind in ("information", "warning", "critical"):
        monkeypatch.setattr(
            QMessageBox, kind,
            lambda parent, title, text, *a, _kind=kind, **kw: shown.append((_kind, text)))
    return shown


def test_save_without_changes_says_so(safari_cross_tab, monkeypatch):
    shown = record_message_boxes(monkeypatch)

    safari_cross_tab.save_all_changes()

    assert shown == [("information", _("There are no unsaved changes"))]


def test_failed_save_names_the_browser(safari_cross_tab, safari_manager, monkeypatch):
    from bookmarks_manager.models.browser_bookmarks import BrowserBookmarks
    instance = safari_manager.get_browser_instance(BrowserType.SAFARI)
    apple = find_by_title(instance.root_folder, "Apple")
    instance.edit_bookmark(apple, "Apple Inc", apple.url)
    monkeypatch.setattr(BrowserBookmarks, "save_bookmarks", lambda self: False)
    shown = record_message_boxes(monkeypatch)

    safari_cross_tab.save_all_changes()

    assert shown == [("warning", _("Failed to save changes to: {0}").format("Safari"))]


# --- Saving while the browser is running ---------------------------------------

def answer_question(monkeypatch, answer):
    from PySide6.QtWidgets import QMessageBox
    asked = []

    def question(parent, title, text, *a, **kw):
        asked.append(title)
        return answer
    monkeypatch.setattr(QMessageBox, "question", question)
    return asked


def edit_apple(manager):
    instance = manager.get_browser_instance(BrowserType.SAFARI)
    apple = find_by_title(instance.root_folder, "Apple")
    instance.edit_bookmark(apple, "Apple Inc", apple.url)
    return instance


def test_running_browser_declined_is_not_saved(safari_cross_tab, safari_manager,
                                               safari_file, running_processes, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    running_processes.add("safari")
    asked = answer_question(monkeypatch, QMessageBox.StandardButton.No)
    instance = edit_apple(safari_manager)
    before = safari_file.read_bytes()
    shown = record_message_boxes(monkeypatch)

    safari_cross_tab.save_all_changes()

    assert asked == [_("{0} is running").format("Safari")]
    assert safari_file.read_bytes() == before
    assert instance.is_modified
    assert shown == [("warning", _("Not saved because the browser is running: {0}").format("Safari"))]


def test_running_browser_confirmed_is_saved_and_not_asked_again(
        safari_cross_tab, safari_manager, safari_file, running_processes, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    running_processes.add("safari")
    asked = answer_question(monkeypatch, QMessageBox.StandardButton.Yes)
    instance = edit_apple(safari_manager)

    safari_cross_tab.save_all_changes()
    apple = find_by_title(instance.root_folder, "Apple Inc")
    instance.edit_bookmark(apple, "Apple", apple.url)
    safari_cross_tab.save_all_changes()

    assert len(asked) == 1
    assert not instance.is_modified
    with open(safari_file, "rb") as f:
        bar = plistlib.load(f)["Children"][0]
    assert [c["URIDictionary"]["title"] for c in bar["Children"]] == ["Apple"]


def test_browser_not_running_is_saved_without_asking(safari_cross_tab, safari_manager,
                                                     monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    asked = answer_question(monkeypatch, QMessageBox.StandardButton.No)
    instance = edit_apple(safari_manager)

    safari_cross_tab.save_all_changes()

    assert asked == []
    assert not instance.is_modified


# --- Remembered settings --------------------------------------------------------

def test_threshold_and_tab_are_restored(qtbot, safari_cross_tab, safari_manager):
    safari_cross_tab.threshold_spin.setValue(0.5)
    safari_cross_tab.tabs.setCurrentIndex(1)

    restarted = CrossBrowserTab(safari_manager)
    qtbot.addWidget(restarted)

    assert restarted.threshold_spin.value() == pytest.approx(0.5)
    assert restarted.tabs.currentIndex() == 1


@pytest.mark.parametrize("stored", ["0.5", 5.0, True, None])
def test_invalid_cached_threshold_uses_default(qtbot, safari_manager, stored):
    from bookmarks_manager.persistence.app_info_cache import app_info_cache
    app_info_cache.set("similarity_threshold", stored)
    app_info_cache.set("cross_browser_tab_index", 7)

    tab = CrossBrowserTab(safari_manager)
    qtbot.addWidget(tab)

    assert tab.threshold_spin.value() == pytest.approx(0.8)
    assert tab.tabs.currentIndex() == 0
