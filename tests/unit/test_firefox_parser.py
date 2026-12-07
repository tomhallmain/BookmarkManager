import sqlite3

import pytest

from tests.fixtures.browser_data import find_by_title, walk
from bookmarks_manager.models.bookmark import Bookmark, BookmarkFolder, BrowserType
from bookmarks_manager.models.browser_bookmarks import BrowserBookmarks
from bookmarks_manager.models.browser_parsers import FirefoxParser


def test_parse_reads_given_file_and_leaves_it_untouched(firefox_file):
    before = firefox_file.read_bytes()

    FirefoxParser().parse(firefox_file)

    assert firefox_file.read_bytes() == before
    assert sorted(p.name for p in firefox_file.parent.iterdir()) == ["places.sqlite"]


def test_bookmark_paths_point_at_profile_database(linux_paths, firefox_file):
    assert linux_paths.get_bookmark_paths(BrowserType.FIREFOX) == [firefox_file]


def test_parse_builds_folder_tree(firefox_file):
    root = FirefoxParser().parse(firefox_file)

    assert [c.title for c in root.children] == ["Bookmarks Menu", "Bookmarks Toolbar"]
    toolbar = find_by_title(root, "Bookmarks Toolbar")
    assert [(type(c), c.title) for c in toolbar.children] == [
        (Bookmark, "Mozilla"), (BookmarkFolder, "Archive"),
    ]
    assert toolbar.children[0].url == "https://www.mozilla.org/"


def test_parse_attaches_children_of_moved_folders(firefox_file):
    root = FirefoxParser().parse(firefox_file)

    projects = find_by_title(root, "Projects")
    assert [(c.title, c.url) for c in projects.children] == [
        ("Docs", "https://docs.python.org/3/"),
    ]


def test_parse_skips_tags(firefox_file):
    root = FirefoxParser().parse(firefox_file)

    titles = [item.title for item in walk(root)]
    assert "tags" not in titles and "python" not in titles
    assert sum(isinstance(i, Bookmark) for i in walk(root)) == 2


def test_parse_reads_unflushed_wal(firefox_file):
    """Firefox keeps recent writes in places.sqlite-wal; they must be read."""
    conn = sqlite3.connect(str(firefox_file))
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA wal_autocheckpoint=0")
        conn.execute("INSERT INTO moz_places (id, url) VALUES (3, 'https://wal.example/')")
        conn.execute("INSERT INTO moz_bookmarks (id, type, fk, parent, position, title, guid)"
                     " VALUES (30, 1, 3, 2, 0, 'From WAL', 'guid-wal')")
        conn.commit()
        assert (firefox_file.parent / "places.sqlite-wal").stat().st_size > 0

        root = FirefoxParser().parse(firefox_file)
    finally:
        conn.close()

    assert find_by_title(root, "From WAL") is not None


def test_bookmarks_load_through_browser_bookmarks(linux_paths, firefox_file):
    bb = BrowserBookmarks(BrowserType.FIREFOX, linux_paths)

    assert bb.load_browser_bookmarks()

    assert sorted(b.title for b in bb.get_all_bookmarks()) == ["Docs", "Mozilla"]
    assert all(b.browser == BrowserType.FIREFOX for b in bb.get_all_bookmarks())


def test_save_refuses_and_leaves_database_untouched(firefox_file):
    before = firefox_file.read_bytes()
    parser = FirefoxParser()
    parser.root_folder = BookmarkFolder(title="Firefox Bookmarks")

    with pytest.raises(Exception):
        parser.save(firefox_file)

    assert firefox_file.read_bytes() == before
    assert sorted(p.name for p in firefox_file.parent.iterdir()) == ["places.sqlite"]


def test_ids_are_firefox_guids(firefox_file):
    root = FirefoxParser().parse(firefox_file)

    assert find_by_title(root, "Mozilla").id == "guid-mozilla"
    assert find_by_title(root, "Bookmarks Toolbar").id == "toolbar_____"
