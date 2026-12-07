from datetime import datetime
from typing import List, Optional, Union, Dict
from pathlib import Path
import os
import shutil

from .bookmark import Bookmark, BookmarkFolder, BrowserType
from .browser_parsers import SafariParser, ChromeParser, FirefoxParser
from .path_manager import PathManager
from bookmarks_manager.utils.utils import url_similarity, logger
from lib.app_paths import app_data_dir
from lib.translations import _

# Older backups beyond this many per browser are deleted.
MAX_BACKUPS_PER_BROWSER = 10


class BrowserBookmarks:
    """Manages bookmarks for a single browser instance"""
    
    def __init__(self, browser: BrowserType, path_manager: PathManager):
        self.browser_type = browser
        self.root_folder = None
        self.path_manager = path_manager
        self.is_modified = False
        self._backed_up = False  # once per session, see save_bookmarks
        # Set once the user chose to save although the browser was running,
        # so they are not asked again this session.
        self.save_while_running_confirmed = False
        
        # Initialize the appropriate parser based on browser type
        if browser == BrowserType.SAFARI:
            self.parser = SafariParser()
        elif browser == BrowserType.FIREFOX:
            self.parser = FirefoxParser()
        else:  # All Chromium-based browsers, Edge included, use Chrome's format
            self.parser = ChromeParser()

    def has_valid_bookmark_path(self) -> bool:
        """Check if the current browser has a valid bookmark path that exists and is accessible"""
        try:
            logger.debug("Checking bookmark path", browser=self.browser_type.value)
            bookmark_paths = self.path_manager.get_bookmark_paths(self.browser_type)
            if not bookmark_paths:
                logger.warning(_("No bookmark paths found"), browser=self.browser_type.value)
                return False
            
            # Check if the main bookmark file exists and is accessible
            main_path = Path(bookmark_paths[0])
            if not main_path.exists():
                logger.warning(_("No bookmark file found at \"{0}\"").format(main_path), browser=self.browser_type.value)
                return False
            
            if not main_path.is_file():
                logger.warning(_("Bookmark path at \"{0}\" is not a file").format(main_path), browser=self.browser_type.value)
                return False
            
            # Check if we have read access
            if not os.access(main_path, os.R_OK):
                logger.warning(_("No read access to bookmark file at \"{0}\"").format(main_path), browser=self.browser_type.value)
                return False
            
            # Parsing is left to load_browser_bookmarks, so startup reads
            # each file once.
            logger.debug("Successfully validated bookmark path", browser=self.browser_type.value)
            return True
        except Exception as e:
            logger.error(_("Error checking bookmark path: {0}").format(e), browser=self.browser_type.value)
            return False

    def has_bookmarks(self) -> bool:
        """Check if the current browser has any bookmarks"""
        if not self.root_folder:
            logger.warning(_("No root folder found when checking for bookmarks"), browser=self.browser_type.value)
            return False
        
        def count_bookmarks(folder: BookmarkFolder) -> int:
            count = 0
            for child in folder.children:
                if isinstance(child, Bookmark):
                    count += 1
                elif isinstance(child, BookmarkFolder):
                    count += count_bookmarks(child)
            return count
        
        bookmark_count = count_bookmarks(self.root_folder)
        logger.debug(f"Found {bookmark_count} bookmarks", browser=self.browser_type.value)
        return bookmark_count > 0

    def refresh_bookmarks(self) -> bool:
        """Reload bookmarks from disk for the current browser"""
        logger.debug("Refreshing bookmarks", browser=self.browser_type.value)
        success = self.load_browser_bookmarks()
        if success:
            logger.debug("Successfully refreshed bookmarks", browser=self.browser_type.value)
        else:
            logger.error(_("Failed to refresh bookmarks"), browser=self.browser_type.value)
        return success

    def get_supported_browsers(self) -> Dict[BrowserType, bool]:
        """Get a dictionary of supported browsers for the current platform"""
        return self.path_manager.get_supported_browsers()

    def load_browser_bookmarks(self) -> bool:
        """Load bookmarks from the current browser"""
        try:
            bookmark_paths = self.path_manager.get_bookmark_paths(self.browser_type)
            if not bookmark_paths:
                return False
                
            # Parse the main bookmarks file
            self.root_folder = self.parser.parse(bookmark_paths[0])
            
            # Set the browser type for the entire bookmark tree
            self.root_folder.set_browser(self.browser_type)
            self.is_modified = False
            return True
        except Exception as e:
            logger.error(_("Error loading bookmarks: {0}").format(e), browser=self.browser_type.value)
            return False

    @property
    def can_save(self) -> bool:
        """Whether this browser's bookmarks may be written back at all."""
        return self.parser.can_save

    def save_bookmarks(self) -> bool:
        """Save current bookmarks back to the browser's file.

        The first save of a session backs the file up (see `_back_up`). The
        new content is written to a temp file next to the original and moved
        over it, so a failed write leaves the original intact.
        """
        if not self.parser or not self.root_folder:
            return False
        if not self.can_save:
            logger.warning(_("Saving is not supported for this browser"), browser=self.browser_type.value)
            return False

        temp_path = None
        try:
            bookmark_paths = self.path_manager.get_bookmark_paths(self.browser_type)
            if not bookmark_paths:
                return False
            path = Path(bookmark_paths[0])

            if path.exists() and not self._backed_up:
                self._back_up(path)
                self._backed_up = True

            temp_path = path.with_name(f".{path.name}.bookmarkmanager-tmp")
            self.parser.save(temp_path)
            if path.exists():
                # The temp file got default permissions; keep the original's.
                shutil.copymode(path, temp_path)
            os.replace(temp_path, path)
            temp_path = None

            self.is_modified = False
            logger.info(_("Saved bookmarks to {0}").format(path), browser=self.browser_type.value)
            return True
        except Exception as e:
            logger.error(_("Error saving bookmarks: {0}").format(e), browser=self.browser_type.value)
            return False
        finally:
            if temp_path is not None and temp_path.exists():
                temp_path.unlink()

    def _back_up(self, path: Path) -> None:
        """Copy `path` to <app data>/backups/<browser>/<timestamp>_<name>,
        keeping the newest MAX_BACKUPS_PER_BROWSER. Raises on failure, so
        nothing is written without a backup."""
        backup_dir = app_data_dir() / "backups" / self.browser_type.value
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = backup_dir / f"{stamp}_{path.name}"
        shutil.copy2(path, target)
        logger.info(_("Backed up bookmarks to {0}").format(target), browser=self.browser_type.value)

        # The timestamp prefix makes name order chronological.
        backups = sorted(p for p in backup_dir.iterdir() if p.is_file())
        for old in backups[:-MAX_BACKUPS_PER_BROWSER]:
            old.unlink()

    def add_bookmark(self, title: str, url: str, parent_id: Optional[str] = None) -> Optional[Bookmark]:
        """Add a new bookmark to the specified folder"""
        if not self.root_folder:
            return None
        
        bookmark = Bookmark(title=title, url=url)
        target_folder = self.root_folder
        
        if parent_id:
            found = self.root_folder.find_child(parent_id)
            if found and isinstance(found, BookmarkFolder):
                target_folder = found
        
        target_folder.add_child(bookmark)
        self.is_modified = True  # Set modified flag
        return bookmark

    def add_folder(self, title: str, parent_id: Optional[str] = None) -> Optional[BookmarkFolder]:
        """Add a new folder to the specified parent folder"""
        if not self.root_folder:
            return None
        
        folder = BookmarkFolder(title=title)
        target_folder = self.root_folder
        
        if parent_id:
            found = self.root_folder.find_child(parent_id)
            if found and isinstance(found, BookmarkFolder):
                target_folder = found
        
        target_folder.add_child(folder)
        self.is_modified = True  # Set modified flag
        return folder

    def is_root_folder(self, item) -> bool:
        """Whether `item` is one of the browser's top-level folders (Bookmarks
        Bar, BookmarksMenu, ...). These are part of the file's structure and
        cannot be deleted."""
        return (self.root_folder is not None and isinstance(item, BookmarkFolder)
                and any(item is child for child in self.root_folder.children))

    def import_parent_id(self) -> Optional[str]:
        """Where imported bookmarks go: the tree root for Chromium (saved
        under "Other Bookmarks"), Safari's BookmarksMenu if present."""
        if self.root_folder is None:
            return None
        if self.browser_type == BrowserType.SAFARI:
            for child in self.root_folder.children:
                if isinstance(child, BookmarkFolder) and child.title == "BookmarksMenu":
                    return child.id
        return None

    def is_reading_list(self, folder) -> bool:
        """Whether `folder` is Safari's Reading List. Its items carry reading
        list data the app does not manage, so nothing is moved in or out."""
        return (self.browser_type == BrowserType.SAFARI and isinstance(folder, BookmarkFolder)
                and isinstance(folder.source, dict)
                and folder.source.get('Title') == "com.apple.ReadingList")

    def _parents(self) -> Dict[int, BookmarkFolder]:
        """Each item's parent folder, keyed by id() of the item."""
        parents, stack = {}, [self.root_folder]
        while stack:
            folder = stack.pop()
            for child in folder.children:
                parents[id(child)] = folder
                if isinstance(child, BookmarkFolder):
                    stack.append(child)
        return parents

    def move_items(self, item_ids: List[str], target_folder_id: str) -> int:
        """Move the items to the end of the target folder, in the given
        order. Returns how many were moved.

        Skipped: unknown ids, top-level folders, items already directly in
        the target, items inside another moved folder (they move with it),
        a folder into itself or below itself, and anything in or into
        Safari's Reading List."""
        if not self.root_folder:
            return 0
        target = self.root_folder.find_child(target_folder_id)
        if not isinstance(target, BookmarkFolder) or self.is_reading_list(target):
            return 0
        parents = self._parents()

        def ancestors(item):
            parent = parents.get(id(item))
            while parent is not None:
                yield parent
                parent = parents.get(id(parent))

        items = [self.root_folder.find_child(i) for i in dict.fromkeys(item_ids)]
        items = [i for i in items if i is not None]
        chosen = {id(i) for i in items}
        target_line = [target] + list(ancestors(target))

        moved = 0
        for item in items:
            item_ancestors = list(ancestors(item))
            if (self.is_root_folder(item)
                    or parents.get(id(item)) is target
                    or any(id(a) in chosen for a in item_ancestors)
                    or any(item is t for t in target_line)
                    or any(self.is_reading_list(a) for a in item_ancestors)):
                continue
            parent = parents[id(item)]
            parent.children = [c for c in parent.children if c is not item]
            parent.modified_at = datetime.now()
            target.add_child(item)
            moved += 1
        if moved:
            self.is_modified = True
        return moved

    def delete_item(self, item_id: str) -> bool:
        """Delete a bookmark or folder by its ID. Root folders are refused."""
        if not self.root_folder:
            return False
        if self.is_root_folder(self.root_folder.find_child(item_id)):
            logger.warning(_("Top-level folders cannot be deleted"), browser=self.browser_type.value)
            return False
        
        # Find the parent folder
        def find_parent(folder: BookmarkFolder, target_id: str) -> Optional[BookmarkFolder]:
            for child in folder.children:
                if child.id == target_id:
                    return folder
                if isinstance(child, BookmarkFolder):
                    found = find_parent(child, target_id)
                    if found:
                        return found
            return None
        
        parent = find_parent(self.root_folder, item_id)
        if parent:
            parent.remove_child(item_id)
            self.is_modified = True  # Set modified flag
            return True
        return False

    def edit_bookmark(self, bookmark: Bookmark, title: str, url: str) -> bool:
        """Edit a bookmark's title and URL"""
        if not bookmark:
            return False
        
        bookmark.title = title
        bookmark.url = url
        bookmark.modified_at = datetime.now()
        self.is_modified = True  # Set modified flag
        return True

    def search_bookmarks(self, query: str) -> List[Bookmark]:
        """Search for bookmarks matching the query"""
        if not self.root_folder:
            return []
        
        results = []
        query = query.lower()
        
        def search_folder(folder: BookmarkFolder):
            for child in folder.children:
                if isinstance(child, Bookmark):
                    if (query in child.title.lower() or 
                        query in child.url.lower() or 
                        (child.description and query in child.description.lower())):
                        results.append(child)
                else:
                    search_folder(child)
        
        search_folder(self.root_folder)
        return results

    def get_all_bookmarks(self) -> List[Bookmark]:
        """Get every bookmark in the tree, flattened (folders excluded)"""
        if not self.root_folder:
            return []
        
        results = []
        
        def collect(folder: BookmarkFolder):
            for child in folder.children:
                if isinstance(child, Bookmark):
                    results.append(child)
                else:
                    collect(child)
        
        collect(self.root_folder)
        return results

    def get_folder_contents(self, folder_id: Optional[str] = None) -> List[Union[Bookmark, BookmarkFolder]]:
        """Get the contents of a specific folder or the root folder"""
        if not self.root_folder:
            return []
        
        if folder_id:
            found = self.root_folder.find_child(folder_id)
            if found and isinstance(found, BookmarkFolder):
                return found.children
            return []
        
        return self.root_folder.children 