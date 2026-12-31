"""Reading and writing HTML bookmark files.

The browser samples are hand-written after each browser's export layout, not
captured from the browsers.
"""
import pytest

from bookmarks_manager.models.bookmark import Bookmark, BookmarkFolder
from bookmarks_manager.models.bookmark_html import from_html, read_file, to_html, write_file
from bookmarks_manager.models.folder_roles import (FolderRole, find_folder, find_role_folder,
                                                   folder_role)

CHROME_FILE = """<!DOCTYPE NETSCAPE-Bookmark-file-1>
<META HTTP-EQUIV="Content-Type" CONTENT="text/html; charset=UTF-8">
<TITLE>Bookmarks</TITLE>
<H1>Bookmarks</H1>
<DL><p>
    <DT><H3 ADD_DATE="1" LAST_MODIFIED="2" PERSONAL_TOOLBAR_FOLDER="true">Lesezeichenleiste</H3>
    <DL><p>
        <DT><A HREF="https://a.example/?x=1&amp;y=2" ADD_DATE="1" ICON="data:image/png;base64,AA">A</A>
    </DL><p>
    <DT><H3 ADD_DATE="1" LAST_MODIFIED="2">Favorites</H3>
    <DL><p>
    </DL><p>
    <DT><A HREF="https://b.example/">B</A>
</DL><p>
"""

FIREFOX_FILE = """<!DOCTYPE NETSCAPE-Bookmark-file-1>
<TITLE>Bookmarks</TITLE>
<H1>Bookmarks Menu</H1>

<DL><p>
    <DT><A HREF="https://menu.example/">In menu</A>
    <HR>    <DT><H3 PERSONAL_TOOLBAR_FOLDER="true">Bookmarks Toolbar</H3>
    <DD>A description
    <DL><p>
        <DT><A HREF="https://a.example/">A</A>
        <DD>Another one
    </DL><p>
    <DT><H3 UNFILED_BOOKMARKS_FOLDER="true">Weitere Lesezeichen</H3>
    <DL><p>
        <DT><A HREF="https://b.example/">B</A>
    </DL><p>
</DL>
"""

SAFARI_FILE = """<!DOCTYPE NETSCAPE-Bookmark-file-1>
\t<HTML>
\t<Title>Bookmarks</Title>
\t<H1>Bookmarks</H1>
\t<DT><H3 FOLDED>Favorites</H3>
\t<DL><p>
\t\t<DT><A HREF="https://a.example/">A</A>
\t</DL><p>
\t<DT><H3 FOLDED>Bookmarks Menu</H3>
\t<DL><p>
\t</DL><p>
\t</HTML>
"""


def folder(title, *children):
    result = BookmarkFolder(title=title)
    for child in children:
        result.add_child(child)
    return result


def link(title, url=None):
    return Bookmark(title=title, url=url or f"https://{title.lower()}.example/")


def outline(parent):
    """Nested (title, url or contents) pairs."""
    return [(c.title, outline(c) if isinstance(c, BookmarkFolder) else c.url)
            for c in parent.children]


def test_written_file_reads_back_as_the_same_tree(tmp_path):
    root = folder("Bookmarks",
                  folder("Bookmarks Bar",
                         link("A & <B> \"C\"", "https://a.example/?x=1&y=\"2\""),
                         folder("Küche 🍳", folder("Empty"), link("Deep"))),
                  folder("Recipes", link("R")))
    path = tmp_path / "bookmarks.html"

    write_file(path, root)

    assert outline(read_file(path)) == outline(root)


def test_other_bookmarks_are_written_at_the_top_level():
    root = folder("Bookmarks", folder("Other Bookmarks", link("A"), folder("Dev")))

    assert outline(from_html(to_html(root))) == [("A", "https://a.example/"), ("Dev", [])]


def test_other_bookmarks_stay_a_folder_when_a_name_inside_would_be_ambiguous():
    root = folder("Bookmarks", folder("Other Bookmarks", folder("Bookmarks Bar", link("Old"))))

    assert outline(from_html(to_html(root))) == outline(root)


def test_empty_folders_every_browser_has_are_left_out():
    root = folder("Bookmarks", folder("Bookmarks Bar"), folder("Mobile Bookmarks"), folder("Mine"))

    assert outline(from_html(to_html(root))) == [("Mine", [])]


def test_only_the_top_level_bar_is_marked():
    root = folder("Bookmarks", folder("BookmarksBar", folder("Bookmarks Bar")))

    assert to_html(root).count("PERSONAL_TOOLBAR_FOLDER") == 1


def test_each_entry_takes_one_line():
    root = folder("Bookmarks", link("Two\nlines", "https://a.example/"), folder("F\r\nG"))

    lines = to_html(root).splitlines()

    assert any("Two lines</A>" in line for line in lines)
    assert any("F G</H3>" in line for line in lines)


def test_reads_chrome_file():
    assert outline(from_html(CHROME_FILE)) == [
        ("Bookmarks Bar", [("A", "https://a.example/?x=1&y=2")]),
        ("Favorites", []),
        ("B", "https://b.example/"),
    ]


def test_reads_firefox_file():
    assert outline(from_html(FIREFOX_FILE)) == [
        ("In menu", "https://menu.example/"),
        ("Bookmarks Bar", [("A", "https://a.example/")]),
        ("Other Bookmarks", [("B", "https://b.example/")]),
    ]


def test_reads_safari_file():
    assert outline(from_html(SAFARI_FILE)) == [
        ("Bookmarks Bar", [("A", "https://a.example/")]),
        ("Bookmarks Menu", []),
    ]


def test_damaged_file_keeps_what_is_readable():
    text = ('<DL><DT><H3>Dev</H3><DL><DT><A HREF="https://a.example/">A'
            '<DT><A>No address</A><DT><A HREF="https://b.example/"></A></DL></DL></DL>'
            '<DT><A HREF="https://c.example/">C')

    assert outline(from_html(text)) == [
        ("Dev", [("A", "https://a.example/"), ("https://b.example/", "https://b.example/")]),
        ("C", "https://c.example/"),
    ]


@pytest.mark.parametrize("content", [b"", b"plain text", b"\x00\xff\xfe\x80"])
def test_file_without_bookmarks_is_empty(tmp_path, content):
    path = tmp_path / "other.html"
    path.write_bytes(content)

    assert read_file(path).children == []


# --- Folder roles --------------------------------------------------------------

@pytest.mark.parametrize("title, role", [
    ("Bookmarks Bar", FolderRole.BAR),
    ("bookmarks  bar", FolderRole.BAR),
    ("BookmarksBar", FolderRole.BAR),
    ("Bookmarks Toolbar", FolderRole.BAR),
    ("Other Bookmarks", FolderRole.OTHER),
    ("BookmarksMenu", FolderRole.OTHER),
    ("Bookmarks Menu", FolderRole.MENU),
    ("Mobile Bookmarks", FolderRole.MOBILE),
    ("Dev", None),
])
def test_folder_role(title, role):
    assert folder_role(title) is role


def test_safari_menu_serves_as_other_and_menu():
    root = folder("", folder("BookmarksBar"), folder("BookmarksMenu"))

    assert find_role_folder(root, FolderRole.OTHER) is root.children[1]
    assert find_role_folder(root, FolderRole.MENU) is root.children[1]
    assert find_role_folder(root, FolderRole.MOBILE) is None


def test_find_folder_ignores_case_and_extra_spaces():
    root = folder("", link("Web Dev"), folder("Web  dev"))

    assert find_folder(root, " web Dev ") is root.children[1]
    assert find_folder(root, "Web") is None
