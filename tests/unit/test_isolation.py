"""Guards for the isolation set up in conftest.py."""
import logging
import os
from pathlib import Path

from tests.conftest import _bootstrap_tmp
from bookmarks_manager.models.bookmark import BrowserType
from bookmarks_manager.models.path_manager import PathManager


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


def test_log_file_path_is_published_for_the_startup_message():
    """main.py logs the startup message with lib.logger.log_file."""
    from lib import logger as logging_setup

    assert logging_setup.log_file.name == "bookmark_manager.log"
    assert _inside(str(logging_setup.log_file), _bootstrap_tmp)


def test_app_info_cache_is_per_test(tmp_path):
    import bookmarks_manager.persistence.app_info_cache as module
    import bookmarks_manager.ui.bookmark_tab

    assert _inside(module.app_info_cache.cache_path, tmp_path)
    assert bookmarks_manager.ui.bookmark_tab.app_info_cache is module.app_info_cache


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


def test_real_file_guard_watches_real_paths_only():
    from tests.conftest import _real_user_files
    for path in _real_user_files():
        assert not _inside(path, _bootstrap_tmp)


def test_zeroconf_is_replaced_everywhere():
    import zeroconf
    from bookmarks_manager.models.network import network_handler, service_browser
    from tests.conftest import FakeZeroconf

    assert zeroconf.Zeroconf is FakeZeroconf
    assert network_handler.Zeroconf is FakeZeroconf
    assert service_browser.Zeroconf is FakeZeroconf


def test_network_handler_registers_only_with_fake(isolated_network):
    from bookmarks_manager.models.network.network_handler import NetworkHandler

    handler = NetworkHandler()

    assert handler.zeroconf in isolated_network
    assert handler.zeroconf.registered == [handler.service_info]


def test_websocket_server_and_client_are_blocked():
    import pytest
    import websockets

    with pytest.raises(RuntimeError):
        websockets.serve(None, "127.0.0.1", 0)
    with pytest.raises(RuntimeError):
        websockets.connect("ws://127.0.0.1:1")


def test_webbrowser_open_is_recorded(opened_urls):
    import webbrowser

    webbrowser.open("https://example.com/")
    assert opened_urls == ["https://example.com/"]
