import pytest

from tests.fixtures.browser_data import find_by_title
from models.bookmark import BrowserType
from models.bookmark_manager import BookmarkManager


@pytest.fixture
def manager(linux_paths, chrome_file) -> BookmarkManager:
    return BookmarkManager(path_manager=linux_paths)


def test_only_browsers_with_bookmark_files_are_available(manager):
    assert manager.load_supported_browsers() == [BrowserType.CHROME]


def test_no_available_browsers_in_empty_home(linux_paths):
    assert BookmarkManager(path_manager=linux_paths).load_supported_browsers() == []


def test_current_browser_instance(manager):
    assert manager.get_current_browser_instance() is None
    manager.current_browser = BrowserType.CHROME
    assert manager.get_current_browser_instance().browser_type == BrowserType.CHROME


def test_search_all_bookmarks(manager):
    manager.load_all_browsers()
    assert [b.title for b in manager.search_all_bookmarks("docs")] == ["Python Docs"]


def test_edit_marks_manager_modified(manager):
    manager.load_all_browsers()
    manager.current_browser = BrowserType.CHROME
    instance = manager.get_current_browser_instance()
    bar = find_by_title(instance.root_folder, "Bookmarks Bar")

    instance.add_bookmark("New", "https://new.example/", parent_id=bar.id)

    assert manager.is_modified


def test_successful_save_clears_modified(darwin_paths, safari_file):
    manager = BookmarkManager(path_manager=darwin_paths)
    manager.load_all_browsers()
    instance = manager.get_browser_instance(BrowserType.SAFARI)
    apple = find_by_title(instance.root_folder, "Apple")
    instance.edit_bookmark(apple, "Apple Inc", apple.url)

    assert manager.save_all_bookmarks()[BrowserType.SAFARI]

    assert not instance.is_modified
    assert not manager.is_modified


def test_save_all_skips_listed_browsers(manager, chrome_file):
    manager.load_all_browsers()
    instance = manager.get_browser_instance(BrowserType.CHROME)
    bar = find_by_title(instance.root_folder, "Bookmarks Bar")
    instance.add_bookmark("New", "https://new.example/", parent_id=bar.id)
    before = chrome_file.read_bytes()

    assert manager.save_all_bookmarks(skip=[BrowserType.CHROME]) == {}

    assert chrome_file.read_bytes() == before
    assert manager.is_modified
