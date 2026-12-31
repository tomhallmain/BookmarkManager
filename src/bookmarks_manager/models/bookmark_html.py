"""The HTML bookmark file that browsers import and export (the Netscape
bookmark format), read into and written from a BookmarkFolder tree.

The items at the top level of a file are those of "Other Bookmarks", except
for the folders with a role of their own (see folder_roles)."""
import html
import re
from html.parser import HTMLParser
from pathlib import Path
from typing import List, Union

from .bookmark import Bookmark, BookmarkFolder
from .folder_roles import FolderRole, folder_key, folder_role

_HEADER = """<!DOCTYPE NETSCAPE-Bookmark-file-1>
<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">
<TITLE>Bookmarks</TITLE>
<H1>Bookmarks</H1>
"""

# Attributes that mark a top-level folder whatever its (localized) name.
_ROLE_ATTRIBUTES = {
    FolderRole.BAR: "PERSONAL_TOOLBAR_FOLDER",
    FolderRole.OTHER: "UNFILED_BOOKMARKS_FOLDER",
}
_ROLE_TITLES = {
    FolderRole.BAR: "Bookmarks Bar",
    FolderRole.OTHER: "Other Bookmarks",
}


def write_file(path: Union[str, Path], root: BookmarkFolder) -> None:
    """Write the contents of `root`. Raises OSError."""
    # "replace" covers lone surrogates, which a browser's file can contain.
    with open(path, "w", encoding="utf-8", errors="replace", newline="\n") as f:
        f.write(to_html(root))


def read_file(path: Union[str, Path]) -> BookmarkFolder:
    """The file's contents as a tree, empty if it holds no bookmarks or
    folders. Raises OSError."""
    return from_html(Path(path).read_bytes().decode("utf-8-sig", errors="replace"))


def top_level_items(root: BookmarkFolder) -> List[Union[Bookmark, BookmarkFolder]]:
    """What a file for `root` holds at its top level.

    The contents of "Other Bookmarks" stand there directly, as in a file
    exported by Chromium; a folder would be imported as a second "Other
    Bookmarks" inside the browser's own. Empty folders with a role are left
    out, since every browser has its own.
    """
    items = []
    for child in root.children:
        role = folder_role(child.title) if isinstance(child, BookmarkFolder) else None
        if role is not None and not child.children:
            continue
        # A folder inside it named like a browser's own would be mistaken
        # for that one at the top level.
        if role is FolderRole.OTHER and not any(
                isinstance(c, BookmarkFolder) and folder_role(c.title) for c in child.children):
            items.extend(child.children)
        else:
            items.append(child)
    return items


def to_html(root: BookmarkFolder) -> str:
    lines = []

    # One entry per line: Chromium's importer reads the file line by line.
    def write_items(items, depth):
        indent = "    " * depth
        lines.append(f"{indent}<DL><p>")
        for item in items:
            title = _escape(item.title)
            if isinstance(item, BookmarkFolder):
                role = folder_role(item.title) if depth == 0 else None
                attribute = _ROLE_ATTRIBUTES.get(role)
                mark = f' {attribute}="true"' if attribute else ""
                lines.append(f"{indent}    <DT><H3{mark}>{title}</H3>")
                write_items(item.children, depth + 1)
            else:
                lines.append(f'{indent}    <DT><A HREF="{_escape(item.url)}">{title}</A>')
        lines.append(f"{indent}</DL><p>")

    write_items(top_level_items(root), 0)
    return _HEADER + "\n".join(lines) + "\n"


def from_html(text: str) -> BookmarkFolder:
    reader = _Reader()
    reader.feed(text)
    reader.close()
    reader.finish_entry()
    return reader.root


def _escape(text: str) -> str:
    return html.escape(re.sub(r"[\r\n]+", " ", text), quote=True)


class _Reader(HTMLParser):
    """Builds the tree from <H3> (folder), <A> (bookmark) and <DL> (the
    contents of the folder before it). Everything else is ignored, and
    missing end tags are tolerated."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = BookmarkFolder(title="Bookmarks")
        self._open = [self.root]  # one per open <DL>, after the root
        self._folder = None  # the last folder read, until its <DL>
        self._entry = None  # tag of the entry being read: "h3" or "a"
        self._attributes = {}
        self._text = []

    def handle_starttag(self, tag, attrs):
        if tag in ("h3", "a", "dt", "dl", "dd"):
            self.finish_entry()
        if tag in ("h3", "a"):
            self._entry = tag
            self._attributes = dict(attrs)
            self._folder = None
        elif tag == "dl":
            self._open.append(self._folder or self._open[-1])
            self._folder = None

    def handle_endtag(self, tag):
        if tag in ("h3", "a", "dl"):
            self.finish_entry()
        if tag == "dl":
            self._folder = None
            if len(self._open) > 1:
                self._open.pop()

    def handle_data(self, data):
        if self._entry:
            self._text.append(data)

    def finish_entry(self):
        entry, self._entry = self._entry, None
        title = "".join(self._text).strip()
        self._text = []
        parent = self._open[-1]
        if entry == "h3":
            if parent is self.root:
                title = self._top_level_title(title)
            self._folder = BookmarkFolder(title=title or "Untitled")
            parent.add_child(self._folder)
        elif entry == "a":
            url = (self._attributes.get("href") or "").strip()
            if url:
                parent.add_child(Bookmark(title=title or url, url=url))

    def _top_level_title(self, title: str) -> str:
        for role, attribute in _ROLE_ATTRIBUTES.items():
            if (self._attributes.get(attribute.lower()) or "").lower() == "true":
                return _ROLE_TITLES[role]
        # Safari exports its bar as "Favorites", without a marker. FOLDED
        # tells it from a folder of that name in another browser's file.
        if folder_key(title) == "favorites" and "folded" in self._attributes:
            return _ROLE_TITLES[FolderRole.BAR]
        return title
