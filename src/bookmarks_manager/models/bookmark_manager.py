from typing import List, Dict, Optional
from urllib.parse import urlparse

from bookmarks_manager.models.bookmark import Bookmark, BookmarkFolder, BookmarkType
from bookmarks_manager.models.browser_bookmarks import BrowserBookmarks
from bookmarks_manager.models.bookmark import BrowserType
from bookmarks_manager.models.path_manager import PathManager
from bookmarks_manager.utils.utils import url_similarity, logger
from lib.translations import _

class BookmarkManager:
    """Manages bookmarks across multiple browsers"""
    
    def __init__(self, path_manager: Optional[PathManager] = None):
        self._browser_instances: Dict[BrowserType, BrowserBookmarks] = {}
        self._path_manager = path_manager or PathManager()
        self._available_browsers: Optional[List[BrowserType]] = None  # Cache for available browsers
        self._current_browser: Optional[BrowserType] = None  # Currently selected browser
    
    @property
    def is_modified(self) -> bool:
        """Whether any browser has unsaved changes."""
        return any(i.is_modified for i in self._browser_instances.values())

    def modified_instances(self) -> List[BrowserBookmarks]:
        """The browsers with unsaved changes."""
        return [i for i in self._browser_instances.values() if i.is_modified]

    @property
    def current_browser(self) -> Optional[BrowserType]:
        """Get the currently selected browser"""
        return self._current_browser
    
    @current_browser.setter
    def current_browser(self, browser: BrowserType):
        """Set the currently selected browser"""
        if browser not in self._browser_instances:
            self._browser_instances[browser] = BrowserBookmarks(browser, self._path_manager)
        self._current_browser = browser
    
    def get_current_browser_instance(self) -> Optional[BrowserBookmarks]:
        """Get the BrowserBookmarks instance for the current browser"""
        if not self._current_browser:
            return None
        return self._browser_instances.get(self._current_browser)
    
    def load_supported_browsers(self) -> List[BrowserType]:
        """Load supported browsers, only returning those with valid paths.
        Results are cached to avoid rechecking paths."""
        if self._available_browsers is not None:
            return self._available_browsers
            
        logger.info("Loading supported browsers")
        supported_browsers = self._path_manager.get_supported_browsers()
        available_browsers = []
        
        for browser, is_supported in supported_browsers.items():
            if is_supported:
                # Get or create BrowserBookmarks instance for this browser
                if browser not in self._browser_instances:
                    self._browser_instances[browser] = BrowserBookmarks(browser, self._path_manager)
                
                # Check if it has valid bookmarks
                browser_instance = self._browser_instances[browser]
                if browser_instance.has_valid_bookmark_path():
                    available_browsers.append(browser)
        
        if not available_browsers:
            logger.error(_("No available browsers found"))
            self._available_browsers = []
            return []
        
        self._available_browsers = available_browsers
        return available_browsers
    
    def load_all_browsers(self) -> Dict[BrowserType, bool]:
        """Load bookmarks from all supported browsers"""
        results = {}
        available_browsers = self.load_supported_browsers()  # Use cached results
        
        for browser in available_browsers:
            # Get existing instance or create new one if needed
            if browser not in self._browser_instances:
                self._browser_instances[browser] = BrowserBookmarks(browser, self._path_manager)
            
            instance = self._browser_instances[browser]
            success = instance.load_browser_bookmarks()
            results[browser] = success
        
        return results
    
    def ensure_loaded(self) -> Dict[BrowserType, bool]:
        """Load each available browser that has not been loaded yet. Tabs call
        this, so whichever is built first loads and the others reuse it."""
        results = {}
        for browser in self.load_supported_browsers():
            instance = self._browser_instances[browser]
            if instance.root_folder is None:
                results[browser] = instance.load_browser_bookmarks()
        return results

    def import_bookmarks(self, browser: BrowserType, bookmark_dicts: List[Dict],
                         folder_title: str) -> int:
        """Add received bookmarks (dicts from `to_dict()`, possibly folders)
        to `browser` in a new folder named `folder_title`.

        The dicts come from another machine and are checked: entries that do
        not parse, URLs other than http(s), and URLs already in the browser
        (by normalized URL) are skipped. Returns the number added; the
        folder is created only if that is not zero. Does not save.
        """
        instance = self._browser_instances.get(browser)
        if instance is None or instance.root_folder is None:
            return 0

        known = {b.normalized_url for b in instance.get_all_bookmarks()}
        new = []
        for data in bookmark_dicts:
            for bookmark in _received_bookmarks(data):
                if bookmark.normalized_url not in known:
                    known.add(bookmark.normalized_url)
                    new.append(bookmark)
        if not new:
            return 0

        folder = instance.add_folder(folder_title, instance.import_parent_id())
        for bookmark in new:
            instance.add_bookmark(bookmark.title, bookmark.url, folder.id)
        return len(new)

    def get_browser_instance(self, browser: BrowserType) -> Optional[BrowserBookmarks]:
        """Get the BrowserBookmarks instance for a specific browser"""
        return self._browser_instances.get(browser)
    
    def search_all_bookmarks(self, query: str) -> List[Bookmark]:
        """Search for bookmarks across all loaded browsers"""
        results = []
        for instance in self._browser_instances.values():
            results.extend(instance.search_bookmarks(query))
        return results
    
    def find_similar_bookmarks(self, url: str, threshold: float = 0.8) -> List[Bookmark]:
        """Find bookmarks with similar URLs across all browsers"""
        results = []
        for instance in self._browser_instances.values():
            if not instance.root_folder:
                continue
            
            def search_folder(folder: BookmarkFolder):
                for child in folder.children:
                    if isinstance(child, Bookmark):
                        similarity = url_similarity(url, child)
                        if similarity >= threshold:
                            results.append((similarity, child))
                    else:
                        search_folder(child)
            
            search_folder(instance.root_folder)
        
        # Sort results by similarity score in descending order
        results.sort(key=lambda x: x[0], reverse=True)
        return [bookmark for _, bookmark in results]
    
    def save_all_bookmarks(self, skip: Optional[List[BrowserType]] = None) -> Dict[BrowserType, bool]:
        """Save every browser with unsaved changes, except those in `skip`.
        The result maps each browser a save was attempted for to its success;
        the others are left out and their files are not touched."""
        results = {}
        for instance in self.modified_instances():
            if instance.browser_type not in (skip or []):
                results[instance.browser_type] = instance.save_bookmarks()
        return results


def _received_bookmarks(data) -> List[Bookmark]:
    """The usable bookmarks in one received dict, flattening folders."""
    try:
        if isinstance(data, dict) and data.get('type') == BookmarkType.FOLDER.value:
            stack, found = [BookmarkFolder.from_dict(data)], []
            while stack:
                for child in stack.pop().children:
                    (stack if isinstance(child, BookmarkFolder) else found).append(child)
        else:
            found = [Bookmark.from_dict(data)]
    except (KeyError, TypeError, ValueError, AttributeError):
        return []
    return [b for b in found
            if isinstance(b.title, str) and isinstance(b.url, str)
            and urlparse(b.url).scheme.lower() in ("http", "https")]
