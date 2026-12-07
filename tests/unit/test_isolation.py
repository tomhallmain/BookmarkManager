"""Guards for the isolation set up in conftest.py."""
import logging
import os
from pathlib import Path

from tests.conftest import _bootstrap_tmp
from models.bookmark import BrowserType
from models.path_manager import PathManager


def _inside(path, root) -> bool:
    try:
        Path(path).resolve().relative_to(Path(root).resolve())
        return True
    except ValueError:
        return False


def test_home_is_per_test(tmp_path, fake_home):
    assert _inside(fake_home, tmp_path)
    assert Path.home().resolve() == fake_home.resolve()
    assert Path(os.path.expanduser("~")).resolve() == fake_home.resolve()


def test_app_data_dir_is_per_test(tmp_path):
    assert _inside(os.environ["BOOKMARKMANAGER_APP_DATA_DIR"], tmp_path)


def test_log_file_is_in_bootstrap_dir():
    # pytest attaches its own FileHandler (to os.devnull); check only the app's.
    app_handlers = [h for h in logging.getLogger().handlers
                    if isinstance(h, logging.FileHandler)
                    and Path(h.baseFilename).name == "bookmark_manager.log"]
    assert app_handlers, "expected the app's log file handler to be installed"
    for handler in app_handlers:
        assert _inside(handler.baseFilename, _bootstrap_tmp)


def test_default_path_manager_resolves_into_test_home(fake_home):
    pm = PathManager()
    assert pm.home.resolve() == fake_home.resolve()
    for browser, supported in pm.get_supported_browsers().items():
        if supported and browser != BrowserType.FIREFOX:
            for path in pm.get_bookmark_paths(browser):
                assert _inside(path, fake_home)


def test_injected_home_is_used(fake_home):
    pm = PathManager(home=fake_home, system="linux")
    assert pm.get_bookmark_paths(BrowserType.CHROME) == [
        fake_home / ".config" / "google-chrome" / "Default" / "Bookmarks"
    ]
