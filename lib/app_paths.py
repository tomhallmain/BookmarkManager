"""Per-user locations of the app's own data (logs, backups)."""
import os
from pathlib import Path

from appdirs import user_data_dir

APP_NAME = "BookmarkManager"


def app_data_dir() -> Path:
    """The app's data root, resolved at call time.

    BOOKMARKMANAGER_APP_DATA_DIR overrides it; the test suite sets it so tests
    never touch the real directory.
    """
    override = os.environ.get("BOOKMARKMANAGER_APP_DATA_DIR")
    return Path(override) if override else Path(user_data_dir(APP_NAME))
