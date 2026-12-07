import pytest

from tests.fixtures.browser_data import find_by_title
from models.bookmark import Bookmark, BookmarkFolder, BrowserType
from models.browser_parsers import FirefoxParser


def test_parse_reads_given_file_and_leaves_it_untouched(firefox_file):
    before = firefox_file.read_bytes()

    try:
        FirefoxParser().parse(firefox_file)
    except Exception:
        pass  # Parsing itself is covered by the xfail test below.

    assert firefox_file.read_bytes() == before
    assert sorted(p.name for p in firefox_file.parent.iterdir()) == ["places.sqlite"]


def test_bookmark_paths_point_at_profile_database(linux_paths, firefox_file):
    assert linux_paths.get_bookmark_paths(BrowserType.FIREFOX) == [firefox_file]


@pytest.mark.xfail(
    reason="FirefoxParser treats moz_bookmarks.type 1 as folder; Firefox uses "
           "1 = bookmark, 2 = folder, 3 = separator, so parsing a real "
           "database fails",
)
def test_parse_builds_folder_tree(firefox_file):
    root = FirefoxParser().parse(firefox_file)

    toolbar = find_by_title(root, "toolbar")
    assert isinstance(toolbar, BookmarkFolder)
    assert [(type(c), c.title, c.url) for c in toolbar.children] == [
        (Bookmark, "Mozilla", "https://www.mozilla.org/"),
    ]


@pytest.mark.xfail(
    reason="FirefoxParser.save deletes every moz_bookmarks row with parent > 0 "
           "(Firefox's own roots included) and replaces places.sqlite; it "
           "should refuse to save until rewritten",
)
def test_save_refuses_and_leaves_database_untouched(firefox_file):
    before = firefox_file.read_bytes()
    parser = FirefoxParser()
    parser.root_folder = BookmarkFolder(title="Firefox Bookmarks")

    with pytest.raises(Exception):
        parser.save(firefox_file)

    assert firefox_file.read_bytes() == before
    assert sorted(p.name for p in firefox_file.parent.iterdir()) == ["places.sqlite"]
