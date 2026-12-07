import pytest

from models.bookmark import Bookmark, BookmarkFolder, BookmarkType, BrowserType
from utils.utils import normalize_url


def test_bookmark_computes_normalized_url():
    bm = Bookmark(title="Ex", url="HTTPS://WWW.Example.com/Path/?q=1#frag")
    assert bm.normalized_url == normalize_url(bm.url)
    assert bm.type == BookmarkType.BOOKMARK


def test_add_child_sets_parent_and_inherits_browser_and_host():
    folder = BookmarkFolder(title="Root", browser=BrowserType.CHROME, host="box")
    bm = Bookmark(title="A", url="https://a.example/")
    folder.add_child(bm)

    assert folder.children == [bm]
    assert bm.parent_id == folder.id
    assert bm.browser == BrowserType.CHROME
    assert bm.host == "box"


def test_find_child_searches_nested_folders():
    root = BookmarkFolder(title="Root")
    sub = BookmarkFolder(title="Sub")
    deep = Bookmark(title="Deep", url="https://deep.example/")
    root.add_child(sub)
    sub.add_child(deep)

    assert root.find_child(sub.id) is sub
    assert root.find_child(deep.id) is deep
    assert root.find_child("no-such-id") is None


def test_remove_child_only_affects_direct_children():
    root = BookmarkFolder(title="Root")
    sub = BookmarkFolder(title="Sub")
    deep = Bookmark(title="Deep", url="https://deep.example/")
    root.add_child(sub)
    sub.add_child(deep)

    root.remove_child(deep.id)
    assert sub.children == [deep]

    root.remove_child(sub.id)
    assert root.children == []


def test_set_browser_and_host_propagate_recursively():
    root = BookmarkFolder(title="Root")
    sub = BookmarkFolder(title="Sub")
    bm = Bookmark(title="A", url="https://a.example/")
    root.add_child(sub)
    sub.add_child(bm)

    root.set_browser(BrowserType.SAFARI)
    root.set_host("other-host")

    assert {c.browser for c in (root, sub, bm)} == {BrowserType.SAFARI}
    assert {c.host for c in (root, sub, bm)} == {"other-host"}


def test_bookmark_dict_round_trip():
    bm = Bookmark(title="A", url="https://a.example/", description="desc")
    copy = Bookmark.from_dict(bm.to_dict())

    assert (copy.id, copy.title, copy.url, copy.description) == \
        (bm.id, bm.title, bm.url, bm.description)
    assert copy.created_at == bm.created_at
    assert copy.modified_at == bm.modified_at


def test_folder_dict_round_trip_with_subfolders():
    root = BookmarkFolder(title="Root", browser=BrowserType.CHROME, host="box")
    root.add_child(BookmarkFolder(title="Sub"))

    copy = BookmarkFolder.from_dict(root.to_dict())

    assert copy.id == root.id
    assert copy.browser == BrowserType.CHROME
    assert [c.title for c in copy.children] == ["Sub"]
    assert copy.children[0].parent_id == copy.id


@pytest.mark.xfail(
    reason="Bookmark.to_dict has no 'type' key, so BookmarkFolder.from_dict "
           "raises KeyError on any folder containing bookmarks",
)
def test_folder_dict_round_trip_with_bookmarks():
    root = BookmarkFolder(title="Root")
    root.add_child(Bookmark(title="A", url="https://a.example/"))

    copy = BookmarkFolder.from_dict(root.to_dict())

    assert [(c.title, c.url) for c in copy.children] == [("A", "https://a.example/")]
