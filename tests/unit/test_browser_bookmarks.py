import json
import os
import plistlib
from pathlib import Path

import pytest

from tests.fixtures.browser_data import (
    chrome_bookmarks_data, find_by_title, safari_bookmarks_data, walk,
)
from models.bookmark import BookmarkFolder, BrowserType
from models.browser_bookmarks import BrowserBookmarks
from utils.utils import normalize_url


@pytest.fixture
def chrome(linux_paths, chrome_file) -> BrowserBookmarks:
    bb = BrowserBookmarks(BrowserType.CHROME, linux_paths)
    assert bb.load_browser_bookmarks()
    return bb


@pytest.fixture
def safari(darwin_paths, safari_file) -> BrowserBookmarks:
    bb = BrowserBookmarks(BrowserType.SAFARI, darwin_paths)
    assert bb.load_browser_bookmarks()
    return bb


# --- Loading -----------------------------------------------------------------

def test_chrome_load_builds_tree_with_special_folders(chrome):
    assert [c.title for c in chrome.root_folder.children] == \
        ["Bookmarks Bar", "Other Bookmarks", "Mobile Bookmarks"]
    assert sorted(b.title for b in chrome.get_all_bookmarks()) == ["Example", "Python Docs"]
    assert all(c.browser == BrowserType.CHROME for c in walk(chrome.root_folder))


def test_load_fails_cleanly_without_bookmark_file(linux_paths):
    bb = BrowserBookmarks(BrowserType.CHROME, linux_paths)
    assert not bb.load_browser_bookmarks()
    assert not bb.has_valid_bookmark_path()
    assert bb.root_folder is None


def test_has_valid_bookmark_path_and_has_bookmarks(linux_paths, chrome_file):
    bb = BrowserBookmarks(BrowserType.CHROME, linux_paths)
    assert bb.has_valid_bookmark_path()
    assert bb.has_bookmarks()


@pytest.mark.xfail(
    reason="EdgeParser parses only the bookmark_bar root, then the Chromium "
           "wrapper in load_browser_bookmarks discards everything not named "
           "like a Chrome special folder",
)
def test_edge_load_shows_all_bookmarks(linux_paths, edge_file):
    bb = BrowserBookmarks(BrowserType.EDGE, linux_paths)
    assert bb.load_browser_bookmarks()
    assert sorted(b.title for b in bb.get_all_bookmarks()) == ["Example", "Python Docs"]


# --- Editing -----------------------------------------------------------------

def test_add_bookmark_into_folder_sets_modified(chrome):
    bar = find_by_title(chrome.root_folder, "Bookmarks Bar")
    assert not chrome.is_modified

    new = chrome.add_bookmark("New", "https://new.example/", parent_id=bar.id)

    assert new in bar.children
    assert new.parent_id == bar.id
    assert new.browser == BrowserType.CHROME
    assert chrome.is_modified


def test_add_bookmark_with_unknown_parent_goes_to_root(chrome):
    new = chrome.add_bookmark("New", "https://new.example/", parent_id="missing")
    assert new in chrome.root_folder.children


def test_add_folder_sets_modified(chrome):
    dev = find_by_title(chrome.root_folder, "Dev")
    folder = chrome.add_folder("Sub", parent_id=dev.id)

    assert isinstance(folder, BookmarkFolder)
    assert folder in dev.children
    assert chrome.is_modified


def test_delete_nested_item(chrome):
    docs = find_by_title(chrome.root_folder, "Python Docs")
    assert chrome.delete_item(docs.id)
    assert find_by_title(chrome.root_folder, "Python Docs") is None
    assert chrome.is_modified


def test_delete_unknown_item_returns_false(chrome):
    assert not chrome.delete_item("missing")
    assert not chrome.is_modified


def test_edit_bookmark_changes_title_and_url(chrome):
    example = find_by_title(chrome.root_folder, "Example")
    assert chrome.edit_bookmark(example, "Renamed", "https://renamed.example/")
    assert (example.title, example.url) == ("Renamed", "https://renamed.example/")
    assert chrome.is_modified


@pytest.mark.xfail(
    reason="edit_bookmark assigns url but leaves normalized_url stale, so "
           "similarity search keeps matching the old URL",
)
def test_edit_bookmark_updates_normalized_url(chrome):
    example = find_by_title(chrome.root_folder, "Example")
    chrome.edit_bookmark(example, "Example", "https://renamed.example/x")
    assert example.normalized_url == normalize_url("https://renamed.example/x")


def test_operations_without_loaded_tree_are_noops(linux_paths):
    bb = BrowserBookmarks(BrowserType.CHROME, linux_paths)
    assert bb.add_bookmark("A", "https://a.example/") is None
    assert bb.add_folder("F") is None
    assert not bb.delete_item("x")
    assert not bb.save_bookmarks()
    assert bb.get_all_bookmarks() == []
    assert bb.search_bookmarks("a") == []


# --- Querying ----------------------------------------------------------------

def test_search_matches_title_and_url_case_insensitively(chrome):
    assert [b.title for b in chrome.search_bookmarks("PYTHON")] == ["Python Docs"]
    assert [b.title for b in chrome.search_bookmarks("example.com")] == ["Example"]
    assert chrome.search_bookmarks("nothing-matches") == []


def test_get_folder_contents(chrome):
    dev = find_by_title(chrome.root_folder, "Dev")
    assert [c.title for c in chrome.get_folder_contents(dev.id)] == ["Python Docs"]
    assert chrome.get_folder_contents() == chrome.root_folder.children
    assert chrome.get_folder_contents("missing") == []


# --- Saving ------------------------------------------------------------------

def test_safari_edit_save_reload(safari, safari_file):
    bar = find_by_title(safari.root_folder, "BookmarksBar")
    safari.add_bookmark("Added", "https://added.example/", parent_id=bar.id)
    apple = find_by_title(safari.root_folder, "Apple")
    safari.edit_bookmark(apple, "Apple Inc", apple.url)

    assert safari.save_bookmarks()
    assert safari.refresh_bookmarks()

    bar = find_by_title(safari.root_folder, "BookmarksBar")
    assert [(c.title, c.url) for c in bar.children] == [
        ("Apple Inc", "https://www.apple.com/"),
        ("Added", "https://added.example/"),
    ]


@pytest.mark.xfail(
    reason="SafariParser.save rebuilds the plist from title/URL/children only "
           "and drops every other key (UUIDs, file version, ...)",
)
def test_safari_save_preserves_unmodelled_keys(safari, safari_file):
    assert safari.save_bookmarks()
    with open(safari_file, "rb") as f:
        data = plistlib.load(f)
    assert data.get("WebBookmarkFileVersion") == 1
    assert data.get("WebBookmarkUUID") == "uuid-root"
    leaf = data["Children"][0]["Children"][0]
    assert leaf.get("WebBookmarkUUID") == "uuid-apple"


@pytest.mark.xfail(
    reason="ChromeParser.save looks up the special folders with find_child, "
           "which matches by id, not title; it gets None and raises, so "
           "Chromium saves always fail",
)
def test_chrome_edit_save_reload(chrome, chrome_file):
    bar = find_by_title(chrome.root_folder, "Bookmarks Bar")
    chrome.add_bookmark("Added", "https://added.example/", parent_id=bar.id)

    assert chrome.save_bookmarks()

    data = json.loads(chrome_file.read_text(encoding="utf-8"))
    names = [c["name"] for c in data["roots"]["bookmark_bar"]["children"]]
    assert names == ["Example", "Dev", "Added"]


@pytest.mark.xfail(
    reason="Chromium saves fail (see test_chrome_edit_save_reload); the "
           "writer also does not carry over guid/date_added/checksum",
)
def test_chrome_save_preserves_unmodelled_fields(chrome, chrome_file):
    assert chrome.save_bookmarks()
    data = json.loads(chrome_file.read_text(encoding="utf-8"))
    example = data["roots"]["bookmark_bar"]["children"][0]
    assert example["guid"] == "guid-example"
    assert example["date_added"] == "13300000000000001"


@pytest.mark.xfail(
    reason="ChromeParser reads only bookmark_bar/other/synced and its writer "
           "rebuilds 'roots' from those three, so any other root is dropped",
)
def test_chrome_save_keeps_unknown_roots(linux_paths, chrome_file):
    data = chrome_bookmarks_data()
    extra = {"id": "9", "guid": "guid-extra", "name": "Extra", "type": "folder",
             "children": [{"id": "10", "name": "Kept", "type": "url",
                           "url": "https://kept.example/"}]}
    data["roots"]["extra_root"] = extra
    chrome_file.write_text(json.dumps(data), encoding="utf-8")
    bb = BrowserBookmarks(BrowserType.CHROME, linux_paths)
    assert bb.load_browser_bookmarks()
    bar = find_by_title(bb.root_folder, "Bookmarks Bar")
    bb.add_bookmark("Added", "https://added.example/", parent_id=bar.id)

    assert bb.save_bookmarks()

    saved = json.loads(chrome_file.read_text(encoding="utf-8"))
    assert saved["roots"]["extra_root"] == extra


def _app_data_dir() -> Path:
    return Path(os.environ["BOOKMARKMANAGER_APP_DATA_DIR"])


@pytest.mark.xfail(
    reason="Saving overwrites the browser file in place without a backup",
)
def test_save_backs_up_original_into_app_data(safari, safari_file, tmp_path):
    original = safari_file.read_bytes()
    apple = find_by_title(safari.root_folder, "Apple")
    safari.edit_bookmark(apple, "Apple Inc", apple.url)

    assert safari.save_bookmarks()

    backup_dir = _app_data_dir() / "backups" / "Safari"
    backups = list(backup_dir.iterdir()) if backup_dir.is_dir() else []
    assert [b.read_bytes() for b in backups] == [original]
    # The backup must land in this test's app data dir, never the real one.
    assert tmp_path.resolve() in backup_dir.resolve().parents


@pytest.mark.xfail(
    reason="SafariParser.save opens the file with 'wb' before serializing, so "
           "a failing write leaves it truncated",
)
def test_failed_write_leaves_original_file_intact(safari, safari_file, monkeypatch):
    original = safari_file.read_bytes()

    def boom(*args, **kwargs):
        raise OSError("simulated write failure")

    monkeypatch.setattr(plistlib, "dump", boom)
    monkeypatch.setattr(plistlib, "dumps", boom)

    assert not safari.save_bookmarks()
    assert safari_file.read_bytes() == original


def _write_plist(path, data, fmt=plistlib.FMT_XML):
    with open(path, "wb") as f:
        plistlib.dump(data, f, fmt=fmt)


@pytest.mark.xfail(
    reason="SafariParser.save always writes XML; Safari's own file is a "
           "binary plist",
)
def test_safari_save_keeps_binary_format(darwin_paths, safari_file):
    _write_plist(safari_file, safari_bookmarks_data(), fmt=plistlib.FMT_BINARY)
    bb = BrowserBookmarks(BrowserType.SAFARI, darwin_paths)
    assert bb.load_browser_bookmarks()

    assert bb.save_bookmarks()

    assert safari_file.read_bytes().startswith(b"bplist00")


@pytest.mark.xfail(
    reason="SafariParser only reads WebBookmarkTypeList/Leaf nodes, so other "
           "node types (e.g. WebBookmarkTypeProxy) are dropped on save",
)
def test_safari_save_keeps_proxy_nodes(darwin_paths, safari_file):
    data = safari_bookmarks_data()
    proxy = {"WebBookmarkType": "WebBookmarkTypeProxy", "Title": "History",
             "WebBookmarkIdentifier": "History", "WebBookmarkUUID": "uuid-history"}
    data["Children"].insert(0, proxy)
    _write_plist(safari_file, data)
    bb = BrowserBookmarks(BrowserType.SAFARI, darwin_paths)
    assert bb.load_browser_bookmarks()

    assert bb.save_bookmarks()

    with open(safari_file, "rb") as f:
        saved = plistlib.load(f)
    assert proxy in saved["Children"]
