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


# --- Importing a tree -------------------------------------------------------------

def tree_of(*children):
    return folder_of("Bookmarks", *children)


def folder_of(title, *children):
    from bookmarks_manager.models.bookmark import BookmarkFolder
    folder = BookmarkFolder(title=title)
    for child in children:
        folder.add_child(child)
    return folder


def link(title, url):
    from bookmarks_manager.models.bookmark import Bookmark
    return Bookmark(title=title, url=url)


def chrome_folder(manager, title):
    return find_by_title(manager.get_browser_instance(BrowserType.CHROME).root_folder, title)


def titles(folder):
    return [c.title for c in folder.children]


def test_import_tree_uses_existing_folders_and_creates_missing_ones(manager):
    manager.load_all_browsers()
    tree = tree_of(
        folder_of("BookmarksBar",
                  folder_of("dev ", link("New", "https://new.example/"), folder_of("Rust"))),
        folder_of("Recipes"),
        link("Loose", "https://loose.example/"))

    result = manager.import_tree(BrowserType.CHROME, tree)

    assert (result.folders, result.bookmarks, result.skipped) == (2, 2, 0)
    assert titles(chrome_folder(manager, "Bookmarks Bar")) == ["Example", "Dev"]
    assert titles(chrome_folder(manager, "Dev")) == ["Python Docs", "New", "Rust"]
    assert titles(chrome_folder(manager, "Other Bookmarks")) == ["Recipes", "Loose"]
    assert chrome_folder(manager, "Rust").browser == BrowserType.CHROME
    assert manager.is_modified


def test_import_tree_twice_adds_nothing(manager):
    manager.load_all_browsers()
    tree = tree_of(folder_of("Dev", folder_of("Rust", link("New", "https://new.example/"))))
    manager.import_tree(BrowserType.CHROME, tree)
    instance = manager.get_browser_instance(BrowserType.CHROME)
    instance.is_modified = False

    result = manager.import_tree(BrowserType.CHROME, tree)

    assert not result.changed
    assert result.skipped == 1
    assert not instance.is_modified


def test_import_tree_skips_known_and_unsupported_addresses(manager):
    manager.load_all_browsers()
    tree = tree_of(link("Dup", "http://example.com"),
                   link("Script", "javascript:alert(1)"),
                   link("One", "https://video.example/watch?v=1"),
                   link("Two", "https://video.example/watch?v=2"),
                   link("Again", "https://video.example/watch?v=2"))

    result = manager.import_tree(BrowserType.CHROME, tree)

    assert (result.bookmarks, result.skipped) == (2, 3)
    assert titles(chrome_folder(manager, "Other Bookmarks")) == ["One", "Two"]


def test_import_tree_into_a_new_folder(manager):
    manager.load_all_browsers()
    tree = tree_of(folder_of("Bookmarks Bar", folder_of("Dev")))

    result = manager.import_tree(BrowserType.CHROME, tree, new_folder_title="From laptop")

    new = chrome_folder(manager, "From laptop")
    assert result.folders == 3
    assert titles(new) == ["Bookmarks Bar"]
    assert titles(new.children[0]) == ["Dev"]
    assert titles(chrome_folder(manager, "Other Bookmarks")) == ["From laptop"]


def test_import_tree_creates_no_new_folder_for_nothing(manager):
    manager.load_all_browsers()

    result = manager.import_tree(
        BrowserType.CHROME, tree_of(link("Dup", "https://example.com/")), "From laptop")

    assert not result.changed
    assert chrome_folder(manager, "From laptop") is None
    assert not manager.is_modified


def test_import_tree_into_safari_matches_roles_and_saves(darwin_paths, safari_file):
    manager = BookmarkManager(path_manager=darwin_paths)
    manager.load_all_browsers()
    instance = manager.get_browser_instance(BrowserType.SAFARI)
    tree = tree_of(folder_of("Bookmarks Bar", folder_of("Dev")),
                   folder_of("Bookmarks Menu", folder_of("Archive")),
                   folder_of("Mobile Bookmarks"),
                   folder_of("Recipes"))

    manager.import_tree(BrowserType.SAFARI, tree)
    assert instance.save_bookmarks() and instance.load_browser_bookmarks()

    root = instance.root_folder
    assert titles(root) == ["BookmarksBar", "BookmarksMenu"]
    assert titles(find_by_title(root, "BookmarksBar")) == ["Apple", "Dev"]
    assert titles(find_by_title(root, "BookmarksMenu")) == ["Archive", "Recipes"]


def test_import_tree_uses_safari_folders_beside_its_own(darwin_paths, safari_file):
    manager = BookmarkManager(path_manager=darwin_paths)
    manager.load_all_browsers()
    instance = manager.get_browser_instance(BrowserType.SAFARI)
    recipes = instance.add_folder("Recipes")

    result = manager.import_tree(BrowserType.SAFARI, tree_of(folder_of("Recipes", folder_of("Soup"))))

    assert result.folders == 1
    assert titles(recipes) == ["Soup"]


def test_import_tree_without_a_loaded_browser_does_nothing(manager):
    assert not manager.import_tree(BrowserType.CHROME, tree_of(folder_of("Dev"))).changed
