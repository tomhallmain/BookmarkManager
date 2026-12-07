"""BookmarkTab against isolated browser files (no MainWindow)."""
import plistlib

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QInputDialog, QLineEdit, QMessageBox

from bookmarks_manager.models.bookmark import BrowserType
from bookmarks_manager.models.bookmark_manager import BookmarkManager
from bookmarks_manager.models.browser_bookmarks import BrowserBookmarks
from tests.fixtures.browser_data import find_by_title
from tests.ui.conftest import accept_dialogs, record_status, tree_items
from bookmarks_manager.ui.bookmark_tab import BookmarkTab
from bookmarks_manager.ui.cross_browser_tab import CrossBrowserTab
from lib.translations import _


@pytest.fixture
def chrome_tab(qtbot, chrome_manager):
    tab = BookmarkTab(chrome_manager)
    qtbot.addWidget(tab)
    return tab


@pytest.fixture
def safari_tab(qtbot, safari_manager):
    tab = BookmarkTab(safari_manager)
    qtbot.addWidget(tab)
    return tab


def model_root(tab):
    return tab.bookmark_manager.get_current_browser_instance().root_folder


def tree_item(tab, title):
    return next(i for i in tree_items(tab.tree) if i.text(0) == title)


def load_message(browser_name):
    return _("Loaded bookmarks from {0}").format(browser_name)


# --- Display -----------------------------------------------------------------

def test_tree_shows_loaded_bookmarks(chrome_tab):
    titles = {item.text(0) for item in tree_items(chrome_tab.tree)}
    assert {"Bookmarks Bar", "Example", "Dev", "Python Docs"} <= titles


def test_tree_ids_resolve_in_model(chrome_tab):
    ids = [item.data(0, Qt.UserRole) for item in tree_items(chrome_tab.tree)]
    assert ids
    assert all(model_root(chrome_tab).find_child(i) is not None for i in ids)


def test_tree_ids_resolve_after_cross_browser_tab_loads(qtbot, chrome_tab, chrome_manager):
    cross = CrossBrowserTab(chrome_manager)
    qtbot.addWidget(cross)

    ids = [item.data(0, Qt.UserRole) for item in tree_items(chrome_tab.tree)]
    assert ids
    assert all(model_root(chrome_tab).find_child(i) is not None for i in ids)


def test_tree_items_have_icons(chrome_tab):
    for item in tree_items(chrome_tab.tree):
        assert not item.icon(0).pixmap(16, 16).isNull(), item.text(0)


def test_switching_browser_repopulates_tree(qtbot, mixed_manager):
    tab = BookmarkTab(mixed_manager)
    qtbot.addWidget(tab)
    titles = lambda: {item.text(0) for item in tree_items(tab.tree)}
    assert "Apple" in titles()  # Safari is listed first

    tab.browser_combo.setCurrentIndex(tab.browser_combo.findText("Chrome"))

    assert {"Example", "Python Docs"} <= titles()
    assert "Apple" not in titles()


# --- Delete ------------------------------------------------------------------

def test_delete_saves_and_reports_success(safari_tab, safari_file):
    messages = record_status(safari_tab)
    apple = find_by_title(model_root(safari_tab), "Apple")

    safari_tab.delete_bookmark(apple.id)

    assert "Apple" not in {item.text(0) for item in tree_items(safari_tab.tree)}
    with open(safari_file, "rb") as f:
        bar = plistlib.load(f)["Children"][0]
    assert bar["Children"] == []
    assert (_("Item deleted successfully"), False) in messages


def test_failed_save_is_reported_as_error(chrome_tab, monkeypatch):
    monkeypatch.setattr(BrowserBookmarks, "save_bookmarks", lambda self: False)
    messages = record_status(chrome_tab)
    example = find_by_title(model_root(chrome_tab), "Example")

    chrome_tab.delete_bookmark(example.id)

    assert any(is_error for _msg, is_error in messages)
    assert _("Item deleted successfully") not in [msg for msg, _err in messages]


def test_delete_asks_for_confirmation(safari_tab, safari_file, monkeypatch):
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a, **kw: QMessageBox.StandardButton.No)
    before = safari_file.read_bytes()
    apple = find_by_title(model_root(safari_tab), "Apple")

    safari_tab.delete_bookmark(apple.id)

    assert find_by_title(model_root(safari_tab), "Apple") is not None
    assert safari_file.read_bytes() == before


def test_action_keeps_expanded_folders(safari_tab):
    tree_item(safari_tab, "BookmarksBar").setExpanded(True)
    apple = find_by_title(model_root(safari_tab), "Apple")

    safari_tab.delete_bookmark(apple.id)

    assert tree_item(safari_tab, "BookmarksBar").isExpanded()


# --- Add / edit --------------------------------------------------------------

def saved_bar_children(safari_file):
    with open(safari_file, "rb") as f:
        bar = plistlib.load(f)["Children"][0]
    return [(c["URIDictionary"]["title"], c["URLString"]) for c in bar["Children"]]


def test_add_bookmark_through_dialog_saves(safari_tab, safari_file, monkeypatch):
    def fill(dialog):
        title_edit, url_edit = dialog.findChildren(QLineEdit)
        title_edit.setText("Added")
        url_edit.setText("https://added.example/")

    accept_dialogs(monkeypatch, before_accept=fill)
    bar = find_by_title(model_root(safari_tab), "BookmarksBar")

    safari_tab.add_bookmark(bar.id)

    assert ("Added", "https://added.example/") in saved_bar_children(safari_file)
    assert "Added" in {item.text(0) for item in tree_items(safari_tab.tree)}


def test_edit_through_dialog_saves(safari_tab, safari_file, monkeypatch):
    def rename(dialog):
        title_edit = next(e for e in dialog.findChildren(QLineEdit) if e.text() == "Apple")
        title_edit.setText("Apple Inc")

    accept_dialogs(monkeypatch, before_accept=rename)

    safari_tab.edit_bookmark(find_by_title(model_root(safari_tab), "Apple"))

    assert saved_bar_children(safari_file) == [("Apple Inc", "https://www.apple.com/")]
    assert "Apple Inc" in {item.text(0) for item in tree_items(safari_tab.tree)}


def test_edit_goes_through_model(safari_tab, monkeypatch):
    calls = []
    original = BrowserBookmarks.edit_bookmark

    def spy(self, *args, **kwargs):
        calls.append(args)
        return original(self, *args, **kwargs)

    monkeypatch.setattr(BrowserBookmarks, "edit_bookmark", spy)
    accept_dialogs(monkeypatch)

    safari_tab.edit_bookmark(find_by_title(model_root(safari_tab), "Apple"))

    assert calls


def test_edit_rejects_empty_fields(safari_tab, monkeypatch):
    def clear_fields(dialog):
        for line_edit in dialog.findChildren(QLineEdit):
            line_edit.setText("")

    accept_dialogs(monkeypatch, before_accept=clear_fields)

    safari_tab.edit_bookmark(find_by_title(model_root(safari_tab), "Apple"))

    apple = find_by_title(model_root(safari_tab), "Apple")
    assert apple is not None
    assert apple.url == "https://www.apple.com/"


# --- Add folder --------------------------------------------------------------

def test_add_folder_reports_result(safari_tab, monkeypatch):
    monkeypatch.setattr(QInputDialog, "getText", lambda *a, **kw: ("New Folder", True))
    messages = record_status(safari_tab)
    menu = find_by_title(model_root(safari_tab), "BookmarksMenu")

    safari_tab.add_folder(menu.id)

    assert find_by_title(model_root(safari_tab), "New Folder") is not None
    own = [msg for msg, is_error in messages
           if not is_error and msg != load_message("Safari")]
    assert own


# --- Saving while the browser is running ---------------------------------------

def test_declined_save_keeps_change_in_memory(safari_tab, safari_file, running_processes,
                                              monkeypatch):
    running_processes.add("safari")
    # Confirm the deletion, decline saving to the running browser.
    monkeypatch.setattr(
        QMessageBox, "question",
        lambda parent, title, *a, **kw: QMessageBox.StandardButton.Yes
        if title == _("Delete") else QMessageBox.StandardButton.No)
    messages = record_status(safari_tab)
    before = safari_file.read_bytes()
    apple = find_by_title(model_root(safari_tab), "Apple")

    safari_tab.delete_bookmark(apple.id)

    assert safari_file.read_bytes() == before
    assert find_by_title(model_root(safari_tab), "Apple") is None
    assert "Apple" not in {item.text(0) for item in tree_items(safari_tab.tree)}
    assert safari_tab.bookmark_manager.get_current_browser_instance().is_modified
    assert messages and messages[-1][1]  # reported as an error


def test_declined_edit_is_marked_modified(safari_tab, safari_file, running_processes,
                                          monkeypatch):
    running_processes.add("safari")
    monkeypatch.setattr(QMessageBox, "question",
                        lambda *a, **kw: QMessageBox.StandardButton.No)

    def rename(dialog):
        title_edit = next(e for e in dialog.findChildren(QLineEdit) if e.text() == "Apple")
        title_edit.setText("Apple Inc")

    accept_dialogs(monkeypatch, before_accept=rename)

    safari_tab.edit_bookmark(find_by_title(model_root(safari_tab), "Apple"))

    assert saved_bar_children(safari_file) == [("Apple", "https://www.apple.com/")]
    assert safari_tab.bookmark_manager.is_modified


# --- Context menu ----------------------------------------------------------------

def menu_texts(tab, item):
    menu = tab.build_context_menu(item.id)
    return None if menu is None else [a.text() for a in menu.actions()]


def test_root_folder_menu_has_no_delete(chrome_tab):
    bar = find_by_title(model_root(chrome_tab), "Bookmarks Bar")
    dev = find_by_title(model_root(chrome_tab), "Dev")

    assert _("Delete") not in menu_texts(chrome_tab, bar)
    assert _("Delete") in menu_texts(chrome_tab, dev)


def test_bookmark_menu_offers_open_edit_delete(chrome_tab):
    example = find_by_title(model_root(chrome_tab), "Example")

    assert menu_texts(chrome_tab, example) == [_("Open in Browser"), _("Edit"), _("Delete")]


def test_read_only_browser_menu_only_opens(qtbot, linux_paths, firefox_file):
    from bookmarks_manager.models.bookmark_manager import BookmarkManager
    tab = BookmarkTab(BookmarkManager(path_manager=linux_paths))
    qtbot.addWidget(tab)
    root = model_root(tab)

    assert menu_texts(tab, find_by_title(root, "Mozilla")) == [_("Open in Browser")]
    assert menu_texts(tab, find_by_title(root, "Bookmarks Toolbar")) is None


def test_menu_for_unknown_id_is_none(chrome_tab):
    assert chrome_tab.build_context_menu("no-such-id") is None


def test_root_folder_delete_is_refused(chrome_tab, chrome_file):
    before = chrome_file.read_bytes()
    bar = find_by_title(model_root(chrome_tab), "Bookmarks Bar")

    chrome_tab.delete_bookmark(bar.id)

    assert find_by_title(model_root(chrome_tab), "Bookmarks Bar") is not None
    assert chrome_file.read_bytes() == before


def test_folder_delete_question_counts_contents(chrome_tab, monkeypatch):
    asked = []
    monkeypatch.setattr(QMessageBox, "question",
                        lambda parent, title, text, *a, **kw:
                        asked.append(text) or QMessageBox.StandardButton.No)
    dev = find_by_title(model_root(chrome_tab), "Dev")

    chrome_tab.delete_bookmark(dev.id)

    assert asked == [_("Delete the folder \"{0}\" and the {1} items in it?").format("Dev", 1)]
    assert find_by_title(model_root(chrome_tab), "Dev") is not None


# --- Save failures and tree state -------------------------------------------------

def test_failed_save_keeps_change_and_tree(chrome_tab, monkeypatch):
    monkeypatch.setattr(BrowserBookmarks, "save_bookmarks", lambda self: False)
    example = find_by_title(model_root(chrome_tab), "Example")

    chrome_tab.delete_bookmark(example.id)

    assert find_by_title(model_root(chrome_tab), "Example") is None
    assert "Example" not in {item.text(0) for item in tree_items(chrome_tab.tree)}
    assert chrome_tab.bookmark_manager.is_modified


def test_action_keeps_selection(safari_tab):
    menu_item = tree_item(safari_tab, "BookmarksMenu")
    safari_tab.tree.setCurrentItem(menu_item)
    apple = find_by_title(model_root(safari_tab), "Apple")

    safari_tab.delete_bookmark(apple.id)

    assert safari_tab.tree.currentItem().text(0) == "BookmarksMenu"


def test_switching_browser_does_not_reread_files(qtbot, mixed_manager, monkeypatch):
    tab = BookmarkTab(mixed_manager)
    qtbot.addWidget(tab)
    calls = []
    monkeypatch.setattr(BrowserBookmarks, "load_browser_bookmarks",
                        lambda self: calls.append(self.browser_type) or True)

    tab.browser_combo.setCurrentIndex(tab.browser_combo.findText("Chrome"))
    tab.browser_combo.setCurrentIndex(tab.browser_combo.findText("Safari"))

    assert calls == []


def test_tree_follows_cross_browser_reload(qtbot, chrome_tab, chrome_manager, chrome_file):
    import json
    cross = CrossBrowserTab(chrome_manager)
    qtbot.addWidget(cross)
    cross.bookmarks_reloaded.connect(chrome_tab.show_current_browser)
    data = json.loads(chrome_file.read_text(encoding="utf-8"))
    data["roots"]["bookmark_bar"]["children"][0]["name"] = "Changed on disk"
    chrome_file.write_text(json.dumps(data), encoding="utf-8")

    cross.load_all_browsers()

    assert "Changed on disk" in {item.text(0) for item in tree_items(chrome_tab.tree)}
    ids = [item.data(0, Qt.UserRole) for item in tree_items(chrome_tab.tree)]
    assert all(model_root(chrome_tab).find_child(i) is not None for i in ids)


# --- Dialog -------------------------------------------------------------------------

def test_dialog_stays_open_while_fields_are_empty(qtbot):
    from bookmarks_manager.ui.bookmark_dialog import BookmarkDialog
    dialog = BookmarkDialog()
    qtbot.addWidget(dialog)
    accepted = []
    dialog.accepted.connect(lambda: accepted.append(True))
    dialog.title_input.setText("Only a title")

    dialog.accept()

    assert accepted == []
    dialog.url_input.setText("https://example.com/")
    dialog.accept()
    assert accepted == [True]


# --- Remembered selection -----------------------------------------------------

def test_selected_browser_is_restored(qtbot, mixed_manager, darwin_paths):
    tab = BookmarkTab(mixed_manager)
    qtbot.addWidget(tab)
    tab.browser_combo.setCurrentIndex(tab.browser_combo.findText("Chrome"))

    restarted = BookmarkTab(BookmarkManager(path_manager=darwin_paths))
    qtbot.addWidget(restarted)

    assert restarted.browser_combo.currentText() == "Chrome"
    assert restarted.bookmark_manager.current_browser == BrowserType.CHROME


def test_unavailable_remembered_browser_falls_back(qtbot, mixed_manager):
    from bookmarks_manager.persistence.app_info_cache import app_info_cache
    app_info_cache.set("bookmark_tab_browser", "Firefox")

    tab = BookmarkTab(mixed_manager)
    qtbot.addWidget(tab)

    assert tab.browser_combo.currentText() == "Safari"
