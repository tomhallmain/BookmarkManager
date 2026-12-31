"""BookmarkTab against isolated browser files (no MainWindow)."""
import json
import plistlib

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import (QAbstractItemView, QFileDialog, QInputDialog, QLineEdit,
                               QMessageBox)

from bookmarks_manager.models import bookmark_html
from bookmarks_manager.models.bookmark import BrowserType
from bookmarks_manager.models.bookmark_manager import BookmarkManager
from bookmarks_manager.models.browser_bookmarks import BrowserBookmarks
from tests.fixtures.browser_data import find_by_title
from tests.ui.conftest import accept_dialogs, record_status, tree_items
from bookmarks_manager.ui.bookmark_picker_dialog import BookmarkPickerDialog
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

def menu_texts(tab, item, selected=None):
    menu = tab.build_context_menu(item.id, selected)
    return None if menu is None else [a.text() for a in menu.actions() if not a.isSeparator()]


def test_root_folder_menu_has_no_delete(chrome_tab):
    bar = find_by_title(model_root(chrome_tab), "Bookmarks Bar")
    dev = find_by_title(model_root(chrome_tab), "Dev")

    assert _("Delete") not in menu_texts(chrome_tab, bar)
    assert _("Delete") in menu_texts(chrome_tab, dev)


def test_bookmark_menu_offers_open_edit_delete(chrome_tab):
    example = find_by_title(model_root(chrome_tab), "Example")

    assert menu_texts(chrome_tab, example) == [
        _("Open in Browser"), _("Edit"), _("Delete"), _("Move to Folder...")]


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


# --- Filtering and moving ------------------------------------------------------------

def visible_titles(tab):
    return [i.text(0) for i in tree_items(tab.tree) if not i.isHidden()]


def selectable(item):
    return bool(item.flags() & Qt.ItemFlag.ItemIsSelectable)


def test_filter_shows_matches_and_their_folders(chrome_tab):
    chrome_tab.filter_input.setText("PYTHON")

    assert visible_titles(chrome_tab) == ["Bookmarks Bar", "Dev", "Python Docs"]
    assert selectable(tree_item(chrome_tab, "Python Docs"))
    assert not selectable(tree_item(chrome_tab, "Dev"))
    assert tree_item(chrome_tab, "Dev").isExpanded()
    assert chrome_tab.match_label.text() == _("{0} matches").format(1)


def test_clearing_the_filter_shows_everything(chrome_tab):
    chrome_tab.filter_input.setText("python")
    chrome_tab.filter_input.clear()

    assert len(visible_titles(chrome_tab)) == len(list(tree_items(chrome_tab.tree)))
    assert all(selectable(i) for i in tree_items(chrome_tab.tree))
    assert chrome_tab.match_label.text() == ""


def test_select_all_selects_only_matches(chrome_tab):
    chrome_tab.filter_input.setText("p")  # Example, Python Docs

    chrome_tab.tree.selectAll()
    by_qt = chrome_tab.selected_ids()
    chrome_tab.tree.clearSelection()
    chrome_tab.select_all_matches()

    expected = [find_by_title(model_root(chrome_tab), t).id for t in ("Example", "Python Docs")]
    assert by_qt == expected
    assert chrome_tab.selected_ids() == expected


def test_selection_menu_offers_move(chrome_tab):
    chrome_tab.filter_input.setText("p")
    root = model_root(chrome_tab)
    example, docs = find_by_title(root, "Example"), find_by_title(root, "Python Docs")

    assert menu_texts(chrome_tab, example, [example.id, docs.id]) == [
        _("Move {0} Items to Folder...").format(2), _("Select All Matches")]


def test_read_only_browser_offers_no_move(qtbot, linux_paths, firefox_file):
    from bookmarks_manager.models.bookmark_manager import BookmarkManager
    tab = BookmarkTab(BookmarkManager(path_manager=linux_paths))
    qtbot.addWidget(tab)
    first, second = tab.bookmark_manager.get_current_browser_instance().get_all_bookmarks()[:2]

    assert menu_texts(tab, first, [first.id, second.id]) is None


def choose_folder(title, new_folder=""):
    def fill(dialog):
        item = next(i for i in dialog.items() if i.text(0) == title)
        dialog.tree.setCurrentItem(item)
        dialog.new_folder_input.setText(new_folder)
    return fill


def saved_chrome(chrome_file):
    return json.loads(chrome_file.read_text(encoding="utf-8"))["roots"]


def test_move_selected_matches_saves(chrome_tab, chrome_file, monkeypatch):
    messages = record_status(chrome_tab)
    chrome_tab.filter_input.setText("p")
    chrome_tab.select_all_matches()
    accept_dialogs(monkeypatch, before_accept=choose_folder("Other Bookmarks"))

    chrome_tab.move_items(chrome_tab.selected_ids())

    roots = saved_chrome(chrome_file)
    assert [n["name"] for n in roots["other"]["children"]] == ["Example", "Python Docs"]
    assert messages[-1] == (_("Moved {0} items to \"{1}\"").format(2, "Other Bookmarks"), False)
    # The filter still applies to the redrawn tree.
    assert visible_titles(chrome_tab) == ["Other Bookmarks", "Example", "Python Docs"]


def test_move_into_new_folder(chrome_tab, chrome_file, monkeypatch):
    example = find_by_title(model_root(chrome_tab), "Example")
    accept_dialogs(monkeypatch, before_accept=choose_folder("Other Bookmarks", " Grouped "))

    chrome_tab.move_items([example.id])

    other = saved_chrome(chrome_file)["other"]["children"]
    assert [(n["name"], [c["name"] for c in n["children"]]) for n in other] == \
        [("Grouped", ["Example"])]


def test_cancelled_move_changes_nothing(chrome_tab, chrome_file):
    before = chrome_file.read_bytes()
    example = find_by_title(model_root(chrome_tab), "Example")

    chrome_tab.move_items([example.id])  # the modal guard rejects the dialog

    assert chrome_file.read_bytes() == before
    assert not chrome_tab.bookmark_manager.is_modified


def test_last_destination_is_preselected(chrome_tab, monkeypatch):
    root = model_root(chrome_tab)
    other = find_by_title(root, "Other Bookmarks")
    accept_dialogs(monkeypatch, before_accept=choose_folder("Other Bookmarks"))
    chrome_tab.move_items([find_by_title(root, "Example").id])
    preselected = []
    accept_dialogs(monkeypatch, before_accept=lambda dialog: preselected.append(dialog.target_id()))

    chrome_tab.move_items([find_by_title(root, "Python Docs").id])

    assert preselected == [other.id]


def test_folder_cannot_be_chosen_as_its_own_destination(chrome_tab, monkeypatch):
    dev = find_by_title(model_root(chrome_tab), "Dev")
    # A subfolder of Dev, which must be disabled too.
    chrome_tab.bookmark_manager.get_current_browser_instance().add_folder("Inner", dev.id)
    disabled = {}

    def inspect(dialog):
        disabled.update({i.text(0): i.isDisabled() for i in dialog.items()})

    accept_dialogs(monkeypatch, before_accept=inspect)
    chrome_tab.move_items([dev.id])

    assert disabled == {"Bookmarks Bar": False, "Dev": True, "Inner": True,
                        "Other Bookmarks": False, "Mobile Bookmarks": False}


# --- Scroll position after a move ------------------------------------------------------

@pytest.fixture
def long_tab(chrome_tab):
    """Chrome tab scrolled so that "Item 30" of 80 is the top row, with an
    expanded folder ("Dev") above it."""
    browser = chrome_tab.bookmark_manager.get_current_browser_instance()
    bar = find_by_title(browser.root_folder, "Bookmarks Bar")
    for n in range(80):
        browser.add_bookmark(f"Item {n}", f"https://example.com/{n}", bar.id)
    chrome_tab.show_current_browser()
    chrome_tab.resize(500, 500)
    chrome_tab.show()
    tree_item(chrome_tab, "Bookmarks Bar").setExpanded(True)
    tree_item(chrome_tab, "Dev").setExpanded(True)
    scroll_to_top_row(chrome_tab, "Item 30")
    assert top_row(chrome_tab) == "Item 30"
    return chrome_tab


def scroll_to_top_row(tab, title):
    tab.tree.scrollToItem(tree_item(tab, title), QAbstractItemView.ScrollHint.PositionAtTop)


def top_row(tab):
    return tab.tree.itemAt(QPoint(0, 0)).text(0)


def move_to_other(tab, monkeypatch, title):
    tab.tree.setCurrentItem(tree_item(tab, title))
    scroll_to_top_row(tab, "Item 30")
    accept_dialogs(monkeypatch, before_accept=choose_folder("Other Bookmarks"))
    tab.move_items(tab.selected_ids())
    assert tree_item(tab, title).parent().text(0) == "Other Bookmarks"


def test_move_keeps_scroll_position(long_tab, monkeypatch):
    move_to_other(long_tab, monkeypatch, "Item 33")

    assert top_row(long_tab) == "Item 30"
    assert not tree_item(long_tab, "Other Bookmarks").isExpanded()
    # The row that took the moved item's place is current but not selected.
    assert long_tab.tree.currentItem().text(0) == "Item 34"
    assert long_tab.selected_ids() == []


def test_moving_the_top_row_keeps_its_neighbours_in_view(long_tab, monkeypatch):
    move_to_other(long_tab, monkeypatch, "Item 30")

    assert top_row(long_tab) == "Item 31"


def test_redraw_keeps_scroll_position_and_selection(long_tab):
    long_tab.tree.setCurrentItem(tree_item(long_tab, "Item 33"))
    scroll_to_top_row(long_tab, "Item 30")

    long_tab.show_current_browser()

    assert top_row(long_tab) == "Item 30"
    assert [i.text(0) for i in long_tab.tree.selectedItems()] == ["Item 33"]


# --- Export and import -------------------------------------------------------

def check(dialog, title, checked=True):
    item = next(i for i in dialog.items() if i.text(0) == title)
    item.setCheckState(0, Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)


def choose_folders_only(dialog):
    dialog.content_combo.setCurrentIndex(dialog.content_combo.findData(True))


def export_to(tab, monkeypatch, path, choose):
    accept_dialogs(monkeypatch, choose)
    monkeypatch.setattr(tab, "_ask_export_path", lambda suggested_name: str(path))
    tab.export_bookmarks()


def import_from(tab, monkeypatch, path, choose=None):
    accept_dialogs(monkeypatch, choose)
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **kw: (str(path), ""))
    tab.import_bookmarks()


def write_folder_file(path):
    path.write_text('<DL><p>\n<DT><H3 PERSONAL_TOOLBAR_FOLDER="true">Bar</H3>\n<DL><p>\n'
                    '<DT><H3>Rust</H3>\n<DL><p>\n<DT><A HREF="https://rust.example/">Book</A>\n'
                    '</DL><p>\n</DL><p>\n</DL><p>\n', encoding="utf-8")


def test_export_writes_the_checked_items_and_their_folders(chrome_tab, monkeypatch, tmp_path):
    path = tmp_path / "out.html"

    export_to(chrome_tab, monkeypatch, path, lambda d: check(d, "Python Docs"))

    bar = bookmark_html.read_file(path).children[0]
    assert bar.title == "Bookmarks Bar"
    assert [c.title for c in bar.children] == ["Dev"]
    assert [c.title for c in bar.children[0].children] == ["Python Docs"]


def test_export_of_folders_only_contains_no_addresses(chrome_tab, monkeypatch, tmp_path):
    path = tmp_path / "out.html"

    export_to(chrome_tab, monkeypatch, path, choose_folders_only)

    text = path.read_text(encoding="utf-8")
    assert "Dev" in text
    assert "HREF" not in text


def test_export_without_a_selection_writes_nothing(chrome_tab, monkeypatch, tmp_path):
    path = tmp_path / "out.html"

    export_to(chrome_tab, monkeypatch, path, lambda d: None)

    assert not path.exists()


def test_failed_export_is_reported(chrome_tab, monkeypatch, tmp_path):
    messages = record_status(chrome_tab)

    export_to(chrome_tab, monkeypatch, tmp_path / "missing" / "out.html", choose_folders_only)

    assert (_("Failed to export bookmarks"), True) in messages


def test_import_merges_shows_and_saves(chrome_tab, chrome_file, monkeypatch, tmp_path):
    path = tmp_path / "in.html"
    write_folder_file(path)

    import_from(chrome_tab, monkeypatch, path)

    assert tree_item(chrome_tab, "Book").parent().text(0) == "Rust"
    bar = json.loads(chrome_file.read_text(encoding="utf-8"))["roots"]["bookmark_bar"]
    assert [c["name"] for c in bar["children"]] == ["Example", "Dev", "Rust"]


def test_import_of_folders_only(chrome_tab, monkeypatch, tmp_path):
    path = tmp_path / "in.html"
    write_folder_file(path)

    import_from(chrome_tab, monkeypatch, path, choose_folders_only)

    assert find_by_title(model_root(chrome_tab), "Rust").children == []


def test_import_into_one_new_folder_named_after_the_file(chrome_tab, monkeypatch, tmp_path):
    path = tmp_path / "laptop.html"
    write_folder_file(path)

    import_from(chrome_tab, monkeypatch, path,
                lambda d: d.target_combo.setCurrentIndex(d.target_combo.findData(True)))

    folder = find_by_title(model_root(chrome_tab), "laptop")
    assert find_by_title(folder, "Book") is not None


def test_import_of_a_file_without_bookmarks_changes_nothing(
        chrome_tab, chrome_file, monkeypatch, tmp_path):
    path = tmp_path / "in.html"
    path.write_text("nothing here", encoding="utf-8")
    before = chrome_file.read_bytes()

    import_from(chrome_tab, monkeypatch, path)

    assert chrome_file.read_bytes() == before


def test_firefox_can_be_exported_but_not_imported_into(qtbot, linux_paths, firefox_file):
    tab = BookmarkTab(BookmarkManager(path_manager=linux_paths))
    qtbot.addWidget(tab)

    assert tab.export_button.isEnabled()
    assert not tab.import_button.isEnabled()
    assert tab.import_button.toolTip()


def test_folders_only_checks_folders_for_themselves(qtbot, chrome_tab):
    dialog = BookmarkPickerDialog(None, model_root(chrome_tab), "Pick", offer_folders_only=True)
    qtbot.addWidget(dialog)
    choose_folders_only(dialog)
    states = lambda: {i.text(0): i.checkState(0) == Qt.CheckState.Checked for i in dialog.items()}
    assert all(states().values())
    assert "Example" not in states()

    check(dialog, "Dev", False)
    assert states()["Bookmarks Bar"]

    check(dialog, "Bookmarks Bar", False)
    check(dialog, "Dev")
    assert states()["Bookmarks Bar"]

    check(dialog, "Bookmarks Bar", False)
    assert not states()["Dev"]


def test_picker_leaves_out_excluded_folders(qtbot, chrome_tab):
    dialog = BookmarkPickerDialog(None, model_root(chrome_tab), "Pick",
                                  exclude=lambda folder: folder.title == "Dev")
    qtbot.addWidget(dialog)

    assert not {"Dev", "Python Docs"} & {i.text(0) for i in dialog.items()}
