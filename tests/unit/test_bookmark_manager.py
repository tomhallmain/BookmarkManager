import pytest

from tests.fixtures.browser_data import find_by_title
from bookmarks_manager.models.bookmark import BrowserType
from bookmarks_manager.models.bookmark_manager import BookmarkManager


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


def test_ensure_loaded_loads_each_browser_once(manager, monkeypatch):
    from bookmarks_manager.models.browser_bookmarks import BrowserBookmarks
    calls = []
    original = BrowserBookmarks.load_browser_bookmarks
    monkeypatch.setattr(BrowserBookmarks, "load_browser_bookmarks",
                        lambda self: calls.append(self.browser_type) or original(self))

    manager.ensure_loaded()
    manager.ensure_loaded()

    assert calls == [BrowserType.CHROME]


def test_find_similar_bookmarks_normalizes_the_query(manager):
    manager.load_all_browsers()

    found = manager.find_similar_bookmarks("http://example.com", threshold=1.0)

    assert [b.title for b in found] == ["Example"]


# --- Importing received bookmarks -------------------------------------------------

def test_import_skips_duplicates_bad_schemes_and_malformed(manager):
    manager.load_all_browsers()
    received = [
        {"title": "New", "url": "https://new.example/"},
        {"title": "Dup", "url": "http://example.com"},     # Example is there already
        {"title": "Twice", "url": "https://new.example"},  # same as "New"
        {"title": "Script", "url": "javascript:alert(1)"},
        {"title": "File", "url": "file:///etc/passwd"},
        {"url": "https://no-title.example/"},              # malformed
        "not a dict",
    ]

    added = manager.import_bookmarks(BrowserType.CHROME, received, "From peer")

    instance = manager.get_browser_instance(BrowserType.CHROME)
    folder = find_by_title(instance.root_folder, "From peer")
    assert added == 1
    assert [(b.title, b.url) for b in folder.children] == [("New", "https://new.example/")]
    assert instance.is_modified


def test_import_flattens_received_folders(manager):
    from bookmarks_manager.models.bookmark import Bookmark, BookmarkFolder
    manager.load_all_browsers()
    outer = BookmarkFolder(title="Outer")
    inner = BookmarkFolder(title="Inner")
    outer.add_child(inner)
    inner.add_child(Bookmark(title="Deep", url="https://deep.example/"))

    added = manager.import_bookmarks(BrowserType.CHROME, [outer.to_dict()], "From peer")

    folder = find_by_title(manager.get_browser_instance(BrowserType.CHROME).root_folder, "From peer")
    assert added == 1
    assert [b.title for b in folder.children] == ["Deep"]


def test_import_of_nothing_new_creates_no_folder(manager):
    manager.load_all_browsers()

    added = manager.import_bookmarks(
        BrowserType.CHROME, [{"title": "Dup", "url": "https://www.example.com/"}], "From peer")

    assert added == 0
    assert find_by_title(manager.get_browser_instance(BrowserType.CHROME).root_folder, "From peer") is None
    assert not manager.is_modified


def test_safari_import_goes_into_bookmarks_menu(darwin_paths, safari_file):
    manager = BookmarkManager(path_manager=darwin_paths)
    manager.load_all_browsers()

    manager.import_bookmarks(BrowserType.SAFARI, [{"title": "New", "url": "https://new.example/"}],
                             "From peer")

    root = manager.get_browser_instance(BrowserType.SAFARI).root_folder
    menu = find_by_title(root, "BookmarksMenu")
    assert [c.title for c in menu.children] == ["From peer"]
