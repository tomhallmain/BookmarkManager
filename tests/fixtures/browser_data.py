"""Sample browser bookmark files and tree helpers.

Imported by tests/conftest.py after its bootstrap; the browser file fixtures
write into the per-test home from `fake_home`.
"""
import json
import plistlib
import sqlite3
from pathlib import Path

import pytest

from bookmarks_manager.models.bookmark import BookmarkFolder
from bookmarks_manager.models.path_manager import PathManager


# --- Sample browser data -----------------------------------------------------

def chrome_bookmarks_data():
    """Chromium `Bookmarks` JSON, including fields the app does not model."""
    return {
        "checksum": "00000000000000000000000000000000",
        "version": 1,
        "roots": {
            "bookmark_bar": {
                "id": "1", "guid": "guid-bar", "name": "Bookmarks bar",
                "type": "folder", "date_added": "13300000000000000",
                "children": [
                    {"id": "5", "guid": "guid-example", "name": "Example",
                     "type": "url", "url": "https://www.example.com/",
                     "date_added": "13300000000000001"},
                    {"id": "6", "guid": "guid-dev", "name": "Dev",
                     "type": "folder", "date_added": "13300000000000002",
                     "children": [
                         {"id": "7", "guid": "guid-docs", "name": "Python Docs",
                          "type": "url", "url": "https://docs.python.org/3/",
                          "date_added": "13300000000000003"},
                     ]},
                ],
            },
            "other": {"id": "2", "guid": "guid-other", "name": "Other bookmarks",
                      "type": "folder", "children": []},
            "synced": {"id": "3", "guid": "guid-synced", "name": "Mobile bookmarks",
                       "type": "folder", "children": []},
        },
    }


def safari_bookmarks_data():
    """Safari `Bookmarks.plist` contents, including keys the app does not model."""
    return {
        "WebBookmarkFileVersion": 1,
        "WebBookmarkType": "WebBookmarkTypeList",
        "WebBookmarkUUID": "uuid-root",
        "Title": "",
        "Children": [
            {"WebBookmarkType": "WebBookmarkTypeList", "WebBookmarkUUID": "uuid-bar",
             "Title": "BookmarksBar",
             "Children": [
                 {"WebBookmarkType": "WebBookmarkTypeLeaf",
                  "WebBookmarkUUID": "uuid-apple",
                  "URLString": "https://www.apple.com/",
                  "URIDictionary": {"title": "Apple"}},
             ]},
            {"WebBookmarkType": "WebBookmarkTypeList", "WebBookmarkUUID": "uuid-menu",
             "Title": "BookmarksMenu", "Children": []},
        ],
    }


FIREFOX_SCHEMA = """
CREATE TABLE moz_places (id INTEGER PRIMARY KEY, url LONGVARCHAR UNIQUE);
CREATE TABLE moz_bookmarks (
    id INTEGER PRIMARY KEY, type INTEGER, fk INTEGER DEFAULT NULL,
    parent INTEGER, position INTEGER, title LONGVARCHAR,
    lastModified INTEGER DEFAULT 0, guid TEXT UNIQUE
);
"""


def write_firefox_places(db_path: Path) -> None:
    """Minimal `places.sqlite` with Firefox's type codes (1 = bookmark,
    2 = folder, 3 = separator) and root guids:

    root > menu, toolbar > [Mozilla, separator, Archive > Projects > Docs],
           tags > python > (tag entry)

    "Projects" (id 20) sits in "Archive" (id 40), so rows ordered by parent
    list Docs before the row that creates Projects, as after moving a folder.
    "Docs" has a NULL lastModified.
    """
    ts = 1_700_000_000_000_000  # microseconds, as Firefox stores them
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(FIREFOX_SCHEMA)
        conn.executemany("INSERT INTO moz_places (id, url) VALUES (?, ?)", [
            (1, "https://www.mozilla.org/"),
            (2, "https://docs.python.org/3/"),
        ])
        conn.executemany(
            "INSERT INTO moz_bookmarks (id, type, fk, parent, position, title, lastModified, guid)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (1, 2, None, 0, 0, "", ts, "root________"),
                (2, 2, None, 1, 0, "menu", ts, "menu________"),
                (3, 2, None, 1, 1, "toolbar", ts, "toolbar_____"),
                (4, 2, None, 1, 2, "tags", ts, "tags________"),
                (10, 1, 1, 3, 0, "Mozilla", ts, "guid-mozilla"),
                (11, 3, None, 3, 1, None, ts, "guid-separator"),
                (40, 2, None, 3, 2, "Archive", ts, "guid-archive"),
                (20, 2, None, 40, 0, "Projects", ts, "guid-projects"),
                (12, 1, 2, 20, 0, "Docs", None, "guid-docs"),
                (13, 2, None, 4, 0, "python", ts, "guid-tag-python"),
                (14, 1, 2, 13, 0, None, ts, "guid-tag-entry"),
            ],
        )
        conn.commit()
    finally:
        conn.close()


# --- Tree helpers ------------------------------------------------------------

def walk(folder: BookmarkFolder):
    """Yield every descendant of `folder`, depth first."""
    for child in folder.children:
        yield child
        if isinstance(child, BookmarkFolder):
            yield from walk(child)


def find_by_title(folder: BookmarkFolder, title: str):
    return next((c for c in walk(folder) if c.title == title), None)


# --- Fixtures ----------------------------------------------------------------

@pytest.fixture
def linux_paths(fake_home) -> PathManager:
    return PathManager(home=fake_home, system="linux")


@pytest.fixture
def darwin_paths(fake_home) -> PathManager:
    return PathManager(home=fake_home, system="darwin")


@pytest.fixture
def chrome_file(fake_home) -> Path:
    """Chrome bookmarks at the location `PathManager` expects on Linux."""
    path = fake_home / ".config" / "google-chrome" / "Default" / "Bookmarks"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(chrome_bookmarks_data()), encoding="utf-8")
    return path


@pytest.fixture
def edge_file(fake_home) -> Path:
    """Edge bookmarks (same format as Chrome) at the Linux location."""
    path = fake_home / ".config" / "microsoft-edge" / "Default" / "Bookmarks"
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(chrome_bookmarks_data()), encoding="utf-8")
    return path


@pytest.fixture
def safari_file(fake_home) -> Path:
    """Safari bookmarks at the location `PathManager` expects on macOS."""
    path = fake_home / "Library" / "Safari" / "Bookmarks.plist"
    path.parent.mkdir(parents=True)
    with open(path, "wb") as f:
        plistlib.dump(safari_bookmarks_data(), f)
    return path


@pytest.fixture
def firefox_file(fake_home) -> Path:
    """Firefox places.sqlite in a profile at the Linux location."""
    path = fake_home / ".mozilla" / "firefox" / "abcd1234.default-release" / "places.sqlite"
    write_firefox_places(path)
    return path


@pytest.fixture
def darwin_chrome_file(fake_home) -> Path:
    """Chrome bookmarks at the location `PathManager` expects on macOS, for
    tests that need Safari and a Chromium browser side by side."""
    path = (fake_home / "Library" / "Application Support" / "Google" / "Chrome"
            / "Default" / "Bookmarks")
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps(chrome_bookmarks_data()), encoding="utf-8")
    return path
