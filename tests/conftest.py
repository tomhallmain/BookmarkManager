"""
Root conftest for the BookmarkManager test suite.

IMPORTANT: The env vars below must be set at module load time, before any app
module is imported: importing any of them runs `lib.logger.setup_logging()`,
which rotates and deletes log files in the app data dir, and `PathManager()`
resolves the home directory at construction. Each test then gets its own home
and app data dir via the isolated_singletons fixture.
"""

import atexit
import logging
import os
import shutil
import sys
import tempfile
from pathlib import Path

import pytest

# Project root (lib/, tests/) and src/ (the bookmarks_manager package) on
# sys.path; pytest.ini's `pythonpath` covers this too.
_project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
for _path in (_project_root, os.path.join(_project_root, "src")):
    if _path not in sys.path:
        sys.path.insert(0, _path)

# Prevent Qt from trying to open a display during headless test runs.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# The real locations, resolved before the redirect below, for the end-of-run
# check that the user's real files were left alone.
from appdirs import user_data_dir as _user_data_dir  # noqa: E402

_real_home = os.path.expanduser("~")
_real_app_data_dir = (os.environ.get("BOOKMARKMANAGER_APP_DATA_DIR")
                      or _user_data_dir("BookmarkManager"))
_real_log_dir = os.path.join(_real_app_data_dir, "logs")

# ---------------------------------------------------------------------------
# Module-level bootstrap: point env vars at a throwaway dir before first import
# ---------------------------------------------------------------------------
_bootstrap_tmp = tempfile.mkdtemp(prefix="bookmarkmanager_tests_")
_bootstrap_home = os.path.join(_bootstrap_tmp, "home")
os.makedirs(_bootstrap_home, exist_ok=True)


def _home_env(home: str) -> dict:
    """Every variable the app or its libraries may resolve user dirs from.
    Assigned, not setdefault: a value inherited from the shell is the real one."""
    return {
        "HOME": home,
        "USERPROFILE": home,
        "APPDATA": os.path.join(home, "AppData", "Roaming"),
        "LOCALAPPDATA": os.path.join(home, "AppData", "Local"),
        "XDG_DATA_HOME": os.path.join(home, ".local", "share"),
        "XDG_CONFIG_HOME": os.path.join(home, ".config"),
    }


os.environ.update(_home_env(_bootstrap_home))
# Replaces appdirs' user_data_dir("BookmarkManager"), which on Windows ignores
# the variables above. Session-wide: the log file handler opened at import
# keeps the path it was created with.
os.environ["BOOKMARKMANAGER_APP_DATA_DIR"] = os.path.join(_bootstrap_tmp, "app_data")

# atexit runs last-registered first: logging.shutdown closes the log file
# before the rmtree, which would otherwise fail on the open file on Windows.
atexit.register(shutil.rmtree, _bootstrap_tmp, True)
atexit.register(logging.shutdown)

# ---------------------------------------------------------------------------
# Locale: force English so assertions on translated strings are deterministic
# regardless of the host locale. I18N._() dereferences I18N.translate at call
# time, so this covers all later calls.
# ---------------------------------------------------------------------------
from lib.translations import I18N  # noqa: E402

I18N.install_locale("en", verbose=False)

# Importing a fixture into conftest.py makes it available to every test; this
# also has to stay below the bootstrap, since it imports project modules.
from tests.fixtures.browser_data import (  # noqa: E402,F401
    chrome_file, darwin_chrome_file, darwin_paths, edge_file, firefox_file,
    linux_paths, safari_file,
)
from bookmarks_manager.models.path_manager import PathManager  # noqa: E402
import bookmarks_manager.persistence.app_info_cache as app_info_cache_module  # noqa: E402


# ---------------------------------------------------------------------------
# Real user files: snapshot now, compare at session end
#
# Only stat() is used, so the files are never opened. Covers each browser's
# bookmark file under the real home, the real log dir (which setup_logging()
# would rotate) and the real UI state cache with its backups. A change fails the run; a browser or the app
# in use during the run can also cause one, so rerun before investigating.
# ---------------------------------------------------------------------------

def _real_user_files() -> list:
    pm = PathManager(home=Path(_real_home))
    paths = []
    for browser, supported in pm.get_supported_browsers().items():
        if supported:
            try:
                paths.extend(pm.get_bookmark_paths(browser))
            except Exception:
                pass  # e.g. no Firefox profile
    if os.path.isdir(_real_log_dir):
        paths.extend(Path(_real_log_dir).iterdir())
    cache = os.path.join(_real_app_data_dir, app_info_cache_module.CACHE_FILENAME)
    paths.append(cache)
    paths.extend(f"{cache}.bak" + ("" if i == 1 else str(i))
                 for i in range(1, app_info_cache_module.AppInfoCache.NUM_BACKUPS + 1))
    return [str(p) for p in paths]


def _snapshot() -> dict:
    snap = {}
    for path in _real_user_files():
        try:
            st = os.stat(path)
            snap[path] = (st.st_size, st.st_mtime_ns)
        except OSError:
            snap[path] = None
    return snap


_real_files_before = _snapshot()


def pytest_sessionfinish(session, exitstatus):
    after = _snapshot()
    changed = sorted(p for p in set(_real_files_before) | set(after)
                     if _real_files_before.get(p) != after.get(p))
    if not changed:
        return
    lines = ["Real user files changed during the test run:"] + [f"  {p}" for p in changed]
    reporter = session.config.pluginmanager.get_plugin("terminalreporter")
    for line in lines:
        if reporter is not None:
            reporter.write_line(line, red=True)
        else:
            print(line, file=sys.stderr)
    session.exitstatus = pytest.ExitCode.TESTS_FAILED


# ---------------------------------------------------------------------------
# Singleton patch helpers
# ---------------------------------------------------------------------------

def repoint_singleton_bindings(monkeypatch, attr_name, old_obj, new_obj) -> None:
    """Repoint every imported module's module-level binding of *old_obj* to
    *new_obj* (undone automatically by monkeypatch at test teardown).

    A module doing `from x import singleton` holds its own reference, so
    patching only the source module leaves that binding stale. The identity
    check touches only bindings to the exact old object; modules imported
    later reach the new object through the patched source module. It cannot
    reach a reference copied onto an instance attribute, or a module first
    imported during a test.

    Used by isolated_singletons for `app_info_cache`; it also swaps
    classes, see isolated_network.
    """
    for module in list(sys.modules.values()):
        try:
            if getattr(module, attr_name, None) is old_obj:
                monkeypatch.setattr(module, attr_name, new_obj)
        except Exception:
            continue


@pytest.fixture(autouse=True)
def isolated_singletons(tmp_path, monkeypatch):
    """Give each test its own empty home and app data dir, so anything that
    resolves user paths at call time (e.g. a default `PathManager()`) lands in
    the test's tmp_path, and its own empty `app_info_cache` stored there."""
    home = tmp_path / "home"
    home.mkdir()
    for name, value in _home_env(str(home)).items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("BOOKMARKMANAGER_APP_DATA_DIR", str(tmp_path / "app_data"))
    repoint_singleton_bindings(monkeypatch, "app_info_cache",
                               app_info_cache_module.app_info_cache,
                               app_info_cache_module.AppInfoCache())
    yield home


# ---------------------------------------------------------------------------
# Network and external programs: never reached from a test
# ---------------------------------------------------------------------------

class FakeZeroconf:
    """Stand-in for zeroconf.Zeroconf. The real one joins multicast on the LAN
    as soon as it is constructed, and NetworkHandler.__init__ registers the app
    as a service with it."""

    instances: list = []

    def __init__(self, *args, **kwargs):
        self.registered = []
        self.listeners = []
        self.closed = False
        FakeZeroconf.instances.append(self)

    def register_service(self, info, *args, **kwargs):
        self.registered.append(info)

    def unregister_service(self, info, *args, **kwargs):
        if info in self.registered:
            self.registered.remove(info)

    def add_service_listener(self, type_, listener):
        self.listeners.append((type_, listener))

    def remove_service_listener(self, listener):
        self.listeners = [(t, lis) for t, lis in self.listeners if lis is not listener]

    def close(self):
        self.closed = True


def _network_blocked(*args, **kwargs):
    raise RuntimeError("Network access is disabled in tests")


@pytest.fixture(autouse=True)
def isolated_network(monkeypatch):
    """Swap Zeroconf for FakeZeroconf in every module that bound it (the
    zeroconf package included, so later imports get the fake too), and make
    websockets.serve/connect raise, so no test opens a port or connects out.
    A test that needs a real socket patches these back explicitly."""
    FakeZeroconf.instances = []
    try:
        import websockets
        import zeroconf
    except ImportError:
        yield FakeZeroconf.instances
        return
    repoint_singleton_bindings(monkeypatch, "Zeroconf", zeroconf.Zeroconf, FakeZeroconf)
    monkeypatch.setattr(websockets, "serve", _network_blocked)
    monkeypatch.setattr(websockets, "connect", _network_blocked)
    yield FakeZeroconf.instances


@pytest.fixture(autouse=True)
def opened_urls(monkeypatch):
    """Record webbrowser.open* calls instead of launching the user's browser."""
    import webbrowser
    urls = []

    def _record(url, *args, **kwargs):
        urls.append(url)
        return True

    for name in ("open", "open_new", "open_new_tab"):
        monkeypatch.setattr(webbrowser, name, _record)
    return urls


@pytest.fixture
def fake_home(isolated_singletons):
    """The test's home dir; also what Path.home() returns during the test."""
    return isolated_singletons


@pytest.fixture(autouse=True)
def running_processes(monkeypatch):
    """Replace the OS process list with a set the test controls (empty by
    default), so a browser the user has open never changes a test's outcome.
    Add names such as "chrome" to simulate a running browser."""
    from bookmarks_manager.models import browser_process
    names = set()
    monkeypatch.setattr(browser_process, "running_process_names", lambda: set(names))
    return names
