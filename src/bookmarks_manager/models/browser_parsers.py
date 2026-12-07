import json
import plistlib
import sqlite3
import glob
import shutil
import tempfile
import time
import uuid
from pathlib import Path
from typing import Dict, Any, Union, List
from .bookmark import Bookmark, BookmarkFolder, BookmarkType
from datetime import datetime

from lib.translations import _

class BrowserParser:
    """Base class for browser-specific bookmark parsers"""
    # False for formats the app can read but must not write back.
    can_save = True

    def __init__(self):
        self.root_folder = None

    def parse(self, file_path: Union[str, Path]) -> BookmarkFolder:
        """Parse bookmarks from the given file path"""
        raise NotImplementedError

    def save(self, file_path: Union[str, Path]) -> None:
        """Save bookmarks to the given file path"""
        raise NotImplementedError

class SafariParser(BrowserParser):
    """Parser for Safari bookmarks (plist format).

    Each parsed item keeps its plist dict in `source`; `save` updates those
    dicts and keeps the file's format (Safari's own is binary). Node types
    other than List/Leaf (e.g. WebBookmarkTypeProxy) are not shown but are
    written back where they were.
    """
    LIST = 'WebBookmarkTypeList'
    LEAF = 'WebBookmarkTypeLeaf'

    def __init__(self):
        super().__init__()
        self._format = plistlib.FMT_XML

    def parse(self, file_path: Union[str, Path]) -> BookmarkFolder:
        data = Path(file_path).read_bytes()
        self._format = plistlib.FMT_BINARY if data.startswith(b'bplist00') else plistlib.FMT_XML
        self.root_folder = self._parse_folder(plistlib.loads(data))
        return self.root_folder

    def _parse_folder(self, data: Dict[str, Any]) -> BookmarkFolder:
        folder = BookmarkFolder(title=data.get('Title', 'Untitled'), source=data,
                                **_native_id(_safari_id(data)))

        for child in data.get('Children', []):
            if child.get('WebBookmarkType') == self.LIST:
                folder.add_child(self._parse_folder(child))
            elif child.get('WebBookmarkType') == self.LEAF:
                uri_dict = child.get('URIDictionary', {})
                folder.add_child(Bookmark(
                    title=uri_dict.get('title', 'Untitled'),
                    url=child.get('URLString', ''),
                    description=child.get('ReadingList', {}).get('PreviewText'),
                    source=child,
                    **_native_id(_safari_id(child)),
                ))

        return folder

    def save(self, file_path: Union[str, Path]) -> None:
        if not self.root_folder:
            raise ValueError(_("No bookmarks to save"))

        data = plistlib.dumps(self._folder_to_plist(self.root_folder), fmt=self._format)
        with open(file_path, 'wb') as f:
            f.write(data)

    def _folder_to_plist(self, folder: BookmarkFolder) -> Dict[str, Any]:
        node = dict(folder.source) if folder.source else {
            'WebBookmarkType': self.LIST,
            'WebBookmarkUUID': _safari_uuid(folder.id),
        }
        # A missing Title parses as 'Untitled'; don't add the key unless renamed.
        if node.get('Title', 'Untitled') != folder.title:
            node['Title'] = folder.title

        children = []
        for child in folder.children:
            if isinstance(child, BookmarkFolder):
                children.append(self._folder_to_plist(child))
            else:
                children.append(self._bookmark_to_plist(child))
        node['Children'] = _keep_unknown_nodes(
            children, folder.source.get('Children', []) if folder.source else [],
            lambda n: n.get('WebBookmarkType') in (self.LIST, self.LEAF))
        folder.source = node
        return node

    def _bookmark_to_plist(self, bookmark: Bookmark) -> Dict[str, Any]:
        node = dict(bookmark.source) if bookmark.source else {
            'WebBookmarkType': self.LEAF,
            'WebBookmarkUUID': _safari_uuid(bookmark.id),
        }
        node['URLString'] = bookmark.url
        node['URIDictionary'] = {**node.get('URIDictionary', {}), 'title': bookmark.title}

        reading_list = dict(node.get('ReadingList', {}))
        if bookmark.description:
            reading_list['PreviewText'] = bookmark.description
        else:
            reading_list.pop('PreviewText', None)
        if reading_list:
            node['ReadingList'] = reading_list
        else:
            node.pop('ReadingList', None)

        bookmark.source = node
        return node


def _native_id(value) -> Dict[str, str]:
    """`id=` keyword for an item, from the browser's own identifier.

    Ids then stay the same across reloads, so a tree built before a reload
    still finds its items. Without an identifier the item keeps its default
    (a new uuid4).
    """
    return {'id': str(value)} if value else {}


def _safari_id(node: Dict[str, Any]):
    """A Safari node's UUID in lower case, the form uuid4 ids take, so an
    item created in the app keeps its id once saved and reloaded."""
    value = node.get('WebBookmarkUUID')
    return value.lower() if isinstance(value, str) else None


def _safari_uuid(item_id: str) -> str:
    """The item's id as a Safari UUID, if it is one; a new UUID otherwise."""
    try:
        return str(uuid.UUID(item_id)).upper()
    except (ValueError, TypeError):
        return str(uuid.uuid4()).upper()


def _keep_unknown_nodes(children: List[Dict], original: List[Dict], is_known) -> List[Dict]:
    """Merge nodes the app does not model back into `children`.

    Each unknown node in `original` goes back after the same number of known
    nodes that preceded it there (clamped to the end), so its position
    survives edits to the known ones.
    """
    after = {}
    known_seen = 0
    for node in original:
        if is_known(node):
            known_seen += 1
        else:
            after.setdefault(known_seen, []).append(node)

    merged = []
    for i, child in enumerate(children):
        merged.extend(after.pop(i, []))
        merged.append(child)
    for i in sorted(after):
        merged.extend(after[i])
    return merged


class ChromeParser(BrowserParser):
    """Parser for Chromium-family bookmarks (Chrome, Edge, Brave, ...; JSON).

    The tree's root holds one folder per known root of the file
    (`ROOT_TITLES`), each remembered by its key rather than its display
    title. Each item keeps its JSON dict in `source`; `save` starts from the
    parsed document, so unknown roots, top-level keys and per-node fields
    (guid, date_added, meta_info, ...) survive. The stored checksum is
    dropped, since it no longer matches the edited content.
    """
    ROOT_TITLES = {
        'bookmark_bar': "Bookmarks Bar",
        'other': "Other Bookmarks",
        'synced': "Mobile Bookmarks",
    }

    def __init__(self):
        super().__init__()
        self._document: Dict[str, Any] = {}
        self._root_folders: Dict[str, BookmarkFolder] = {}
        self._next_id = 1

    def parse(self, file_path: Union[str, Path]) -> BookmarkFolder:
        with open(file_path, 'r', encoding='utf-8') as f:
            self._document = json.load(f)

        self.root_folder = BookmarkFolder(title="Bookmarks")
        self._root_folders = {}
        for key, root in self._document['roots'].items():
            if key in self.ROOT_TITLES:
                folder = self._parse_folder(root)
                folder.title = self.ROOT_TITLES[key]
                self._root_folders[key] = folder
                self.root_folder.add_child(folder)

        self._next_id = max(_chrome_ids(self._document['roots']), default=0) + 1
        return self.root_folder

    def _parse_folder(self, data: Dict[str, Any]) -> BookmarkFolder:
        folder = BookmarkFolder(title=data.get('name', 'Untitled'), source=data,
                                **_native_id(_chrome_identity(data)))

        for child in data.get('children', []):
            if child.get('type') == 'folder':
                folder.add_child(self._parse_folder(child))
            else:
                folder.add_child(Bookmark(
                    title=child.get('name', 'Untitled'),
                    url=child.get('url', ''),
                    source=child,
                    **_native_id(_chrome_identity(child)),
                ))

        return folder

    def save(self, file_path: Union[str, Path]) -> None:
        if not self.root_folder:
            raise ValueError(_("No bookmarks to save"))

        document = {k: v for k, v in self._document.items() if k != 'checksum'}
        roots = dict(self._document['roots'])

        # Items placed directly under the tree's root have no root of their
        # own in this format; they go to "other", as Chromium does for
        # bookmarks without a folder.
        # Identity, not ==: dataclass equality compares field by field.
        root_ids = {id(f) for f in self._root_folders.values()}
        shown_ids = {id(c) for c in self.root_folder.children}
        loose = [c for c in self.root_folder.children if id(c) not in root_ids]

        for key, folder in self._root_folders.items():
            if id(folder) not in shown_ids:
                # Root folder removed from the tree: keep the file's root
                # unchanged rather than emptying it.
                continue
            node = dict(roots[key])
            items = folder.children + (loose if key == 'other' else [])
            node['children'] = [self._to_json(child) for child in items]
            roots[key] = node

        document['roots'] = roots
        with open(file_path, 'w', encoding='utf-8') as f:
            json.dump(document, f, indent=3, ensure_ascii=False)
        self._document = document

    def _to_json(self, item: Union[Bookmark, BookmarkFolder]) -> Dict[str, Any]:
        node = dict(item.source) if item.source else self._new_node(item.id)
        node['name'] = item.title
        if isinstance(item, BookmarkFolder):
            node['type'] = 'folder'
            node['children'] = [self._to_json(child) for child in item.children]
        else:
            node['type'] = 'url'
            node['url'] = item.url
        item.source = node
        return node

    def _new_node(self, item_id: str) -> Dict[str, Any]:
        try:
            guid = str(uuid.UUID(item_id))
        except (ValueError, TypeError):
            guid = str(uuid.uuid4())
        node = {
            'id': str(self._next_id),
            'guid': guid,
            'date_added': _chrome_timestamp(),
        }
        self._next_id += 1
        return node


def _chrome_identity(node: Dict[str, Any]):
    """A Chromium node's stable identifier: its guid, else its numeric id
    prefixed so it cannot collide with a guid."""
    if node.get('guid'):
        return node['guid']
    return f"chromium-id-{node['id']}" if node.get('id') else None


def _chrome_ids(roots: Dict[str, Any]):
    """Every numeric `id` in the given roots, recursively."""
    stack = list(roots.values())
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if str(node.get('id', '')).isdigit():
                yield int(node['id'])
            stack.extend(node.get('children', []))


def _firefox_time(value) -> datetime:
    """Firefox stores times as microseconds since 1970; the column can be NULL."""
    return datetime.fromtimestamp(value / 1_000_000) if value else datetime.now()


def _chrome_timestamp() -> str:
    """Now, as Chromium stores times: microseconds since 1601-01-01 UTC."""
    epoch_offset = 11644473600  # seconds from 1601-01-01 to 1970-01-01
    return str(int((time.time() + epoch_offset) * 1_000_000))


class FirefoxParser(BrowserParser):
    """Parser for Firefox bookmarks (`places.sqlite`), read-only.

    The children of the places root (menu, toolbar, unfiled, mobile) form the
    top level. The `tags` root is skipped: its subfolders are tag names, not
    bookmark folders. Separators are skipped.
    """
    can_save = False

    BOOKMARK, FOLDER, SEPARATOR = 1, 2, 3
    TAGS_GUID = 'tags________'
    ROOT_TITLES = {
        'menu________': "Bookmarks Menu",
        'toolbar_____': "Bookmarks Toolbar",
        'unfiled_____': "Other Bookmarks",
        'mobile______': "Mobile Bookmarks",
    }

    def parse(self, file_path: Union[str, Path]) -> BookmarkFolder:
        db_path = Path(file_path)

        # Read a copy: Firefox may hold the database locked while it runs.
        # Recent writes can still sit in places.sqlite-wal, so that is copied
        # too; SQLite applies it when the copy is opened.
        with tempfile.TemporaryDirectory(prefix="bookmarkmanager_places_") as tmp:
            copy = Path(tmp) / db_path.name
            shutil.copy2(db_path, copy)
            wal = db_path.with_name(db_path.name + '-wal')
            if wal.exists():
                shutil.copy2(wal, copy.with_name(copy.name + '-wal'))

            conn = sqlite3.connect(str(copy))
            try:
                rows = conn.execute("""
                    SELECT b.id, b.parent, b.type, b.title, b.guid,
                           p.url, b.lastModified
                    FROM moz_bookmarks b
                    LEFT JOIN moz_places p ON b.fk = p.id
                    ORDER BY b.parent, b.position
                """).fetchall()
            finally:
                conn.close()

        self.root_folder = BookmarkFolder(title="Firefox Bookmarks")
        places_root = next((r[0] for r in rows if r[1] == 0), None)

        # Create every item first and attach them afterwards: a folder's id
        # says nothing about where its parent sorts.
        items = {}
        for item_id, parent_id, item_type, title, guid, url, last_modified in rows:
            if item_id == places_root or guid == self.TAGS_GUID:
                continue
            modified = _firefox_time(last_modified)
            if item_type == self.FOLDER:
                if parent_id == places_root:
                    title = self.ROOT_TITLES.get(guid, title)
                items[item_id] = BookmarkFolder(title=title or "Untitled", modified_at=modified,
                                                **_native_id(guid))
            elif item_type == self.BOOKMARK:
                items[item_id] = Bookmark(title=title or url or "Untitled", url=url or "",
                                          modified_at=modified, **_native_id(guid))

        for item_id, parent_id, *_rest in rows:
            if item_id not in items:
                continue
            if parent_id == places_root:
                self.root_folder.add_child(items[item_id])
            elif isinstance(items.get(parent_id), BookmarkFolder):
                items[parent_id].add_child(items[item_id])
            # Otherwise the parent was skipped (tags) or is missing.

        return self.root_folder

    def save(self, file_path: Union[str, Path]) -> None:
        """Refuse: writing places.sqlite safely needs Firefox's own semantics
        (guids, root folders, the database being open while Firefox runs),
        which this parser does not implement."""
        raise NotImplementedError(_("Saving Firefox bookmarks is not supported"))
