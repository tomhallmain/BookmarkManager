"""Persistent UI state (window geometry, selections, last inputs) between
sessions, stored as JSON in the app data dir."""
import json
import os
import shutil
import tempfile
import threading

from utils.app_paths import app_data_dir
from utils.logger import logger
from utils.translations import _

CACHE_FILENAME = "app_info_cache.json"


class AppInfoCache:
    INFO_KEY = "info"
    NUM_BACKUPS = 4  # Number of backup files to maintain

    def __init__(self):
        self._lock = threading.RLock()
        self._cache = {AppInfoCache.INFO_KEY: {}}
        # Set by every mutator, cleared by a successful store, so the periodic
        # store can skip writing when nothing has moved.
        self._has_changes = False
        # Set by wipe_instance: a store after it would overwrite good data
        # with nothing.
        self._wiped = False
        self._cache_loc = str(app_data_dir() / CACHE_FILENAME)
        self.load()

    @property
    def cache_path(self) -> str:
        return self._cache_loc

    def wipe_instance(self):
        with self._lock:
            self._cache = {AppInfoCache.INFO_KEY: {}}
            self._wiped = True

    @property
    def has_changes(self) -> bool:
        """True if there are pending writes that have not yet been stored."""
        with self._lock:
            return self._has_changes

    def _write_atomically(self, cache_data: bytes, destination: str) -> None:
        """Write via a temp file in the destination's directory and one
        rename, so a crash leaves either the old or the new complete file."""
        destination_dir = os.path.dirname(destination) or "."
        os.makedirs(destination_dir, exist_ok=True)
        fd, temp_path = tempfile.mkstemp(
            prefix=".app_info_cache_", suffix=".tmp", dir=destination_dir
        )
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(cache_data)
            os.replace(temp_path, destination)
        except Exception:
            try:
                if os.path.exists(temp_path):
                    os.remove(temp_path)
            except Exception:
                pass
            raise

    def store(self, only_if_changed: bool = False):
        """Persist the cache. Returns True on success, None if skipped
        (wiped, or nothing changed with *only_if_changed*), False on a failed
        write, which is logged."""
        with self._lock:
            if self._wiped:
                logger.warning(_("Refusing to store a wiped cache over the saved one"))
                return None
            if only_if_changed and not self._has_changes:
                logger.debug("No cache changes since last store; skipping")
                return None
            try:
                cache_data = json.dumps(self._cache, ensure_ascii=False, indent=2).encode("utf-8")
                self._write_atomically(cache_data, self._cache_loc)
            except Exception as e:
                logger.error(_("Error storing application cache: {0}").format(e))
                return False
            self._has_changes = False
            return True

    def _try_load_cache_from_file(self, path):
        """Load the cache from *path*. Raises on failure."""
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or not isinstance(data.get(AppInfoCache.INFO_KEY, {}), dict):
            raise ValueError(_("Unexpected cache structure"))
        data.setdefault(AppInfoCache.INFO_KEY, {})
        return data

    def load(self):
        with self._lock:
            cache_paths = [self._cache_loc] + self._get_backup_paths()
            if not any(os.path.exists(path) for path in cache_paths):
                logger.info(_("No cache file found at {0}, creating new cache").format(self._cache_loc))
                return
            for path in cache_paths:
                if not os.path.exists(path):
                    continue
                try:
                    self._cache = self._try_load_cache_from_file(path)
                except Exception as e:
                    logger.error(_("Failed to load cache from {0}: {1}").format(path, e))
                    continue
                # Only shift backups when the main file loaded: a broken
                # main file must not push the good backups out.
                if path == self._cache_loc:
                    try:
                        rotated_count = self._rotate_backups()
                    except OSError as e:
                        logger.warning(_("Failed to rotate cache backups: {0}").format(e))
                        rotated_count = 0
                    logger.debug(f"Loaded cache from {path}, rotated {rotated_count} backups")
                else:
                    logger.warning(_("Loaded cache from backup: {0}").format(path))
                return
            logger.error(_("Failed to load cache from all locations: {0}").format(cache_paths))

    def set(self, key, value):
        with self._lock:
            info = self._cache.setdefault(AppInfoCache.INFO_KEY, {})
            if key not in info or info[key] != value:
                info[key] = value
                self._has_changes = True

    def get(self, key, default_val=None):
        with self._lock:
            info = self._cache.get(AppInfoCache.INFO_KEY, {})
            return info.get(key, default_val)

    def remove(self, key) -> bool:
        """Drop *key* entirely. Returns whether it was there to drop. A
        stored None would read back as present, where `get`'s default
        answers only for an absent key."""
        with self._lock:
            info = self._cache.get(AppInfoCache.INFO_KEY)
            if not info or key not in info:
                return False
            del info[key]
            self._has_changes = True
            return True

    def _get_backup_paths(self):
        """Backup file paths, newest first."""
        return [f"{self._cache_loc}.bak" + ("" if i == 1 else str(i))
                for i in range(1, self.NUM_BACKUPS + 1)]

    def _rotate_backups(self):
        """Shift each backup one place back (the oldest is dropped) and copy
        the main file to the first place. Returns how many were shifted."""
        backup_paths = self._get_backup_paths()
        rotated_count = 0
        if os.path.exists(backup_paths[-1]):
            os.remove(backup_paths[-1])
        for i in range(len(backup_paths) - 1, 0, -1):
            if os.path.exists(backup_paths[i - 1]):
                shutil.copy2(backup_paths[i - 1], backup_paths[i])
                rotated_count += 1
        shutil.copy2(self._cache_loc, backup_paths[0])
        return rotated_count


app_info_cache = AppInfoCache()
