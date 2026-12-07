import json
import os
import plistlib
from pathlib import Path

import pytest

from tests.fixtures.browser_data import (
    chrome_bookmarks_data, find_by_title, safari_bookmarks_data, walk,
)
from bookmarks_manager.models.bookmark import BookmarkFolder, BrowserType
from bookmarks_manager.models.browser_bookmarks import BrowserBookmarks
from bookmarks_manager.utils.utils import normalize_url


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


def test_has_valid_bookmark_path_does_not_parse(linux_paths, chrome_file):
    bb = BrowserBookmarks(BrowserType.CHROME, linux_paths)
    assert bb.has_valid_bookmark_path()
    assert bb.root_folder is None
    assert bb.load_browser_bookmarks()
    assert bb.has_bookmarks()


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


def test_safari_save_preserves_unmodelled_keys(safari, safari_file):
    assert safari.save_bookmarks()
    with open(safari_file, "rb") as f:
        data = plistlib.load(f)
    assert data.get("WebBookmarkFileVersion") == 1
    assert data.get("WebBookmarkUUID") == "uuid-root"
    leaf = data["Children"][0]["Children"][0]
    assert leaf.get("WebBookmarkUUID") == "uuid-apple"


def test_chrome_edit_save_reload(chrome, chrome_file):
    bar = find_by_title(chrome.root_folder, "Bookmarks Bar")
    chrome.add_bookmark("Added", "https://added.example/", parent_id=bar.id)

    assert chrome.save_bookmarks()

    data = json.loads(chrome_file.read_text(encoding="utf-8"))
    names = [c["name"] for c in data["roots"]["bookmark_bar"]["children"]]
    assert names == ["Example", "Dev", "Added"]


def test_chrome_save_preserves_unmodelled_fields(chrome, chrome_file):
    assert chrome.save_bookmarks()
    data = json.loads(chrome_file.read_text(encoding="utf-8"))
    example = data["roots"]["bookmark_bar"]["children"][0]
    assert example["guid"] == "guid-example"
    assert example["date_added"] == "13300000000000001"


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


def test_safari_save_keeps_binary_format(darwin_paths, safari_file):
    _write_plist(safari_file, safari_bookmarks_data(), fmt=plistlib.FMT_BINARY)
    bb = BrowserBookmarks(BrowserType.SAFARI, darwin_paths)
    assert bb.load_browser_bookmarks()

    assert bb.save_bookmarks()

    assert safari_file.read_bytes().startswith(b"bplist00")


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


# --- Save safety (Firefox refusal, backups, atomic write) ---------------------

def test_can_save_per_browser(linux_paths):
    assert BrowserBookmarks(BrowserType.CHROME, linux_paths).can_save
    assert BrowserBookmarks(BrowserType.SAFARI, linux_paths).can_save
    assert not BrowserBookmarks(BrowserType.FIREFOX, linux_paths).can_save


def test_firefox_save_is_refused_before_touching_anything(linux_paths, firefox_file):
    before = firefox_file.read_bytes()
    bb = BrowserBookmarks(BrowserType.FIREFOX, linux_paths)
    assert bb.load_browser_bookmarks()
    bb.is_modified = True

    assert not bb.save_bookmarks()

    assert firefox_file.read_bytes() == before
    assert sorted(p.name for p in firefox_file.parent.iterdir()) == ["places.sqlite"]
    assert not (_app_data_dir() / "backups").exists()


def test_backup_happens_once_per_session(safari, safari_file):
    original = safari_file.read_bytes()
    assert safari.save_bookmarks()
    assert safari.save_bookmarks()

    backups = list((_app_data_dir() / "backups" / "Safari").iterdir())
    assert [b.read_bytes() for b in backups] == [original]


def test_old_backups_are_pruned(safari):
    from bookmarks_manager.models.browser_bookmarks import MAX_BACKUPS_PER_BROWSER
    backup_dir = _app_data_dir() / "backups" / "Safari"
    backup_dir.mkdir(parents=True)
    old = [backup_dir / f"20000101-0000{i:02d}_Bookmarks.plist"
           for i in range(MAX_BACKUPS_PER_BROWSER + 2)]
    for path in old:
        path.write_bytes(b"old")

    assert safari.save_bookmarks()

    remaining = sorted(p.name for p in backup_dir.iterdir())
    assert len(remaining) == MAX_BACKUPS_PER_BROWSER
    assert old[0].name not in remaining
    assert not remaining[-1].startswith("2000")  # the new backup is kept


def test_successful_save_leaves_no_temp_file(safari, safari_file):
    assert safari.save_bookmarks()
    assert sorted(p.name for p in safari_file.parent.iterdir()) == ["Bookmarks.plist"]


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_save_keeps_file_permissions(safari, safari_file):
    safari_file.chmod(0o600)

    assert safari.save_bookmarks()

    assert safari_file.stat().st_mode & 0o777 == 0o600


# --- Round trips (Chromium and Safari writers) --------------------------------

def test_chrome_save_drops_stale_checksum(chrome, chrome_file):
    assert "checksum" in json.loads(chrome_file.read_text(encoding="utf-8"))

    assert chrome.save_bookmarks()

    assert "checksum" not in json.loads(chrome_file.read_text(encoding="utf-8"))


def test_chrome_new_items_get_fresh_ids_and_guids(chrome, chrome_file):
    bar = find_by_title(chrome.root_folder, "Bookmarks Bar")
    chrome.add_folder("New Folder", parent_id=bar.id)
    chrome.add_bookmark("Added", "https://added.example/", parent_id=bar.id)

    assert chrome.save_bookmarks()

    data = json.loads(chrome_file.read_text(encoding="utf-8"))
    nodes = list(walk_chrome(data["roots"]))
    ids = [n["id"] for n in nodes]
    assert len(ids) == len(set(ids))
    added = {n["name"]: n for n in nodes}
    assert added["New Folder"]["type"] == "folder"
    assert added["Added"]["type"] == "url"
    assert added["Added"]["guid"] != added["New Folder"]["guid"]


def test_chrome_root_names_and_unloaded_fields_survive(chrome, chrome_file):
    before = json.loads(chrome_file.read_text(encoding="utf-8"))

    assert chrome.save_bookmarks()

    after = json.loads(chrome_file.read_text(encoding="utf-8"))
    for key in ("bookmark_bar", "other", "synced"):
        assert {k: v for k, v in after["roots"][key].items() if k != "children"} == \
               {k: v for k, v in before["roots"][key].items() if k != "children"}
    assert after["version"] == before["version"]


def test_chrome_bookmark_at_top_level_goes_to_other(chrome, chrome_file):
    chrome.add_bookmark("Loose", "https://loose.example/")

    assert chrome.save_bookmarks()

    data = json.loads(chrome_file.read_text(encoding="utf-8"))
    assert [c["name"] for c in data["roots"]["other"]["children"]][-1] == "Loose"


def test_chrome_save_twice_is_stable(chrome, chrome_file):
    bar = find_by_title(chrome.root_folder, "Bookmarks Bar")
    chrome.add_bookmark("Added", "https://added.example/", parent_id=bar.id)
    assert chrome.save_bookmarks()
    first = chrome_file.read_text(encoding="utf-8")

    chrome.is_modified = True
    assert chrome.save_bookmarks()

    assert chrome_file.read_text(encoding="utf-8") == first


def test_edge_edit_save_reload(linux_paths, edge_file):
    bb = BrowserBookmarks(BrowserType.EDGE, linux_paths)
    assert bb.load_browser_bookmarks()
    example = find_by_title(bb.root_folder, "Example")
    bb.edit_bookmark(example, "Example Renamed", example.url)

    assert bb.save_bookmarks()
    assert bb.refresh_bookmarks()

    assert find_by_title(bb.root_folder, "Example Renamed") is not None
    assert find_by_title(bb.root_folder, "Python Docs") is not None


def test_safari_proxy_node_keeps_its_position_after_edits(darwin_paths, safari_file):
    data = safari_bookmarks_data()
    proxy = {"WebBookmarkType": "WebBookmarkTypeProxy", "Title": "History",
             "WebBookmarkIdentifier": "History", "WebBookmarkUUID": "uuid-history"}
    data["Children"].insert(1, proxy)  # between BookmarksBar and BookmarksMenu
    _write_plist(safari_file, data)
    bb = BrowserBookmarks(BrowserType.SAFARI, darwin_paths)
    assert bb.load_browser_bookmarks()
    bar = find_by_title(bb.root_folder, "BookmarksBar")
    bb.add_bookmark("Added", "https://added.example/", parent_id=bar.id)

    assert bb.save_bookmarks()

    with open(safari_file, "rb") as f:
        saved = plistlib.load(f)
    assert [c.get("Title") for c in saved["Children"]] == ["BookmarksBar", "History", "BookmarksMenu"]


def test_safari_new_items_get_uuids(safari, safari_file):
    bar = find_by_title(safari.root_folder, "BookmarksBar")
    safari.add_folder("New Folder", parent_id=bar.id)
    safari.add_bookmark("Added", "https://added.example/", parent_id=bar.id)

    assert safari.save_bookmarks()

    with open(safari_file, "rb") as f:
        bar_node = plistlib.load(f)["Children"][0]
    new = bar_node["Children"][1:]
    assert [n["WebBookmarkType"] for n in new] == ["WebBookmarkTypeList", "WebBookmarkTypeLeaf"]
    uuids = [n["WebBookmarkUUID"] for n in new]
    assert all(uuids) and len(set(uuids)) == 2


def walk_chrome(roots):
    stack = list(roots.values())
    while stack:
        node = stack.pop()
        yield node
        stack.extend(node.get("children", []))


# --- Stable ids and root folders -------------------------------------------------

def ids_by_title(root):
    return {item.title: item.id for item in walk(root)}


@pytest.mark.parametrize("fixture_name", ["chrome", "safari"])
def test_ids_are_stable_across_reloads(request, fixture_name):
    bb = request.getfixturevalue(fixture_name)
    before = ids_by_title(bb.root_folder)

    assert bb.refresh_bookmarks()

    assert ids_by_title(bb.root_folder) == before


def test_ids_come_from_the_browser_file(chrome, safari):
    assert find_by_title(chrome.root_folder, "Example").id == "guid-example"
    assert find_by_title(safari.root_folder, "Apple").id == "uuid-apple"


@pytest.mark.parametrize("fixture_name", ["chrome", "safari"])
def test_new_item_keeps_its_id_after_save_and_reload(request, fixture_name):
    bb = request.getfixturevalue(fixture_name)
    top = bb.root_folder.children[0]
    folder = bb.add_folder("New Folder", parent_id=top.id)
    bookmark = bb.add_bookmark("Added", "https://added.example/", parent_id=folder.id)

    assert bb.save_bookmarks()
    assert bb.refresh_bookmarks()

    assert find_by_title(bb.root_folder, "New Folder").id == folder.id
    assert find_by_title(bb.root_folder, "Added").id == bookmark.id


def test_root_folders_cannot_be_deleted(chrome):
    bar = find_by_title(chrome.root_folder, "Bookmarks Bar")
    dev = find_by_title(chrome.root_folder, "Dev")

    assert chrome.is_root_folder(bar)
    assert not chrome.is_root_folder(dev)
    assert not chrome.delete_item(bar.id)
    assert find_by_title(chrome.root_folder, "Bookmarks Bar") is bar
    assert not chrome.is_modified


def test_edit_bookmark_updates_modified_at(chrome):
    from datetime import datetime
    example = find_by_title(chrome.root_folder, "Example")
    example.modified_at = datetime(2000, 1, 1)

    chrome.edit_bookmark(example, "Example", "https://renamed.example/")

    assert example.modified_at > datetime(2000, 1, 1)


# --- Moving -------------------------------------------------------------------------

def titles(folder):
    return [c.title for c in folder.children]


def test_move_bookmarks_into_folder(chrome):
    root = chrome.root_folder
    other = find_by_title(root, "Other Bookmarks")
    ids = [find_by_title(root, t).id for t in ("Python Docs", "Example")]

    assert chrome.move_items(ids, other.id) == 2

    assert titles(other) == ["Python Docs", "Example"]
    assert titles(find_by_title(root, "Bookmarks Bar")) == ["Dev"]
    assert titles(find_by_title(root, "Dev")) == []
    assert all(c.parent_id == other.id for c in other.children)
    assert chrome.is_modified


def test_move_skips_what_cannot_move(chrome):
    root = chrome.root_folder
    bar, dev = find_by_title(root, "Bookmarks Bar"), find_by_title(root, "Dev")
    example = find_by_title(root, "Example")

    assert chrome.move_items([example.id], bar.id) == 0          # already there
    assert chrome.move_items([bar.id], dev.id) == 0              # top-level folder
    assert chrome.move_items([dev.id], dev.id) == 0              # into itself
    assert chrome.move_items(["no-such-id"], dev.id) == 0
    assert chrome.move_items([example.id], example.id) == 0      # target not a folder
    assert not chrome.is_modified


def test_folder_cannot_move_below_itself(chrome):
    root = chrome.root_folder
    dev = find_by_title(root, "Dev")
    inner = chrome.add_folder("Inner", dev.id)
    chrome.is_modified = False

    assert chrome.move_items([dev.id], inner.id) == 0
    assert not chrome.is_modified


def test_items_inside_a_moved_folder_move_with_it(chrome):
    root = chrome.root_folder
    other = find_by_title(root, "Other Bookmarks")
    dev, docs = find_by_title(root, "Dev"), find_by_title(root, "Python Docs")

    assert chrome.move_items([docs.id, dev.id], other.id) == 1

    assert titles(other) == ["Dev"]
    assert titles(find_by_title(root, "Dev")) == ["Python Docs"]


def test_chrome_move_save_reload_keeps_identity(chrome, chrome_file, linux_paths):
    root = chrome.root_folder
    chrome.move_items([find_by_title(root, "Python Docs").id],
                      find_by_title(root, "Other Bookmarks").id)

    assert chrome.save_bookmarks()

    data = json.loads(chrome_file.read_text(encoding="utf-8"))
    other = data["roots"]["other"]["children"]
    assert [(n["name"], n["guid"], n["id"]) for n in other] == [("Python Docs", "guid-docs", "7")]
    dev = data["roots"]["bookmark_bar"]["children"][1]
    assert dev["children"] == []
    reloaded = BrowserBookmarks(BrowserType.CHROME, linux_paths)
    assert reloaded.load_browser_bookmarks()
    assert titles(find_by_title(reloaded.root_folder, "Other Bookmarks")) == ["Python Docs"]


def test_safari_move_save_reload(safari, safari_file):
    root = safari.root_folder
    safari.move_items([find_by_title(root, "Apple").id], find_by_title(root, "BookmarksMenu").id)

    assert safari.save_bookmarks()

    with open(safari_file, "rb") as f:
        data = plistlib.load(f)
    bar, menu = data["Children"]
    assert bar["Children"] == []
    assert [(c["URIDictionary"]["title"], c["WebBookmarkUUID"]) for c in menu["Children"]] == \
        [("Apple", "uuid-apple")]


def test_safari_reading_list_takes_no_moves(darwin_paths, safari_file):
    data = safari_bookmarks_data()
    data["Children"].append({
        "WebBookmarkType": "WebBookmarkTypeList", "WebBookmarkUUID": "uuid-rl",
        "Title": "com.apple.ReadingList",
        "Children": [{"WebBookmarkType": "WebBookmarkTypeLeaf", "WebBookmarkUUID": "uuid-later",
                      "URLString": "https://later.example/",
                      "URIDictionary": {"title": "Later"},
                      "ReadingList": {"PreviewText": "..."}}]})
    _write_plist(safari_file, data)
    safari = BrowserBookmarks(BrowserType.SAFARI, darwin_paths)
    assert safari.load_browser_bookmarks()
    root = safari.root_folder
    reading_list = find_by_title(root, "com.apple.ReadingList")
    menu = find_by_title(root, "BookmarksMenu")

    assert safari.is_reading_list(reading_list)
    assert safari.move_items([find_by_title(root, "Apple").id], reading_list.id) == 0
    assert safari.move_items([find_by_title(root, "Later").id], menu.id) == 0
