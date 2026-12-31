"""What a browser's top-level folders are for, and matching folders by name.

Browsers name the same top-level folder differently ("Bookmarks Bar",
"BookmarksBar", "Bookmarks Toolbar"); the role is what they share."""
from enum import Enum
from typing import Optional

from .bookmark import BookmarkFolder


class FolderRole(Enum):
    BAR = "bar"
    OTHER = "other"
    MOBILE = "mobile"
    MENU = "menu"


# By folder_key(). The first role is the folder's own; any further ones it
# takes on because its browser has no separate folder for them.
_ROLES = {
    "bookmarks bar": (FolderRole.BAR,),        # Chromium
    "bookmarksbar": (FolderRole.BAR,),         # Safari
    "bookmarks toolbar": (FolderRole.BAR,),    # Firefox
    "favorites bar": (FolderRole.BAR,),        # Edge
    "other bookmarks": (FolderRole.OTHER,),    # Chromium, Firefox
    "bookmarksmenu": (FolderRole.OTHER, FolderRole.MENU),  # Safari
    "mobile bookmarks": (FolderRole.MOBILE,),  # Chromium, Firefox
    "bookmarks menu": (FolderRole.MENU,),      # Firefox
}


def folder_key(title: str) -> str:
    """`title` for comparison: case and extra spaces do not matter."""
    return " ".join(title.split()).casefold()


def folder_role(title: str) -> Optional[FolderRole]:
    """The role of a top-level folder; None for the user's own folders."""
    roles = _ROLES.get(folder_key(title))
    return roles[0] if roles else None


def find_role_folder(root: BookmarkFolder, role: FolderRole) -> Optional[BookmarkFolder]:
    """The top-level folder of `root` that serves as `role`."""
    return next((c for c in root.children if isinstance(c, BookmarkFolder)
                 and role in _ROLES.get(folder_key(c.title), ())), None)


def find_folder(parent: BookmarkFolder, title: str) -> Optional[BookmarkFolder]:
    """The folder directly in `parent` whose name matches `title`."""
    key = folder_key(title)
    return next((c for c in parent.children if isinstance(c, BookmarkFolder)
                 and folder_key(c.title) == key), None)
