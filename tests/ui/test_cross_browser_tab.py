"""CrossBrowserTab against isolated browser files (no MainWindow)."""
import plistlib

import pytest

from models.bookmark import BrowserType
from tests.fixtures.browser_data import find_by_title
from tests.ui.conftest import tree_items
from ui.cross_browser_tab import CrossBrowserTab


@pytest.fixture
def safari_cross_tab(qtbot, safari_manager):
    tab = CrossBrowserTab(safari_manager)
    qtbot.addWidget(tab)
    return tab


@pytest.mark.xfail(
    reason="save_all_changes saves every loaded browser whether changed or "
           "not; for Safari that rewrites the file and drops unmodelled keys",
)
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
