"""
Root conftest for the BookmarkManager test suite.

IMPORTANT: The env vars below must be set at module load time, before any app
module is imported: importing any of them runs `utils.logger.setup_logging()`,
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

import pytest

# Project root on sys.path (pytest.ini's `pythonpath` covers this too).
_project_root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if _project_root not in sys.path:
    sys.path.insert(0, _project_root)

# Prevent Qt from trying to open a display during headless test runs.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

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
from utils.translations import I18N  # noqa: E402

I18N.install_locale("en", verbose=False)

# Importing a fixture into conftest.py makes it available to every test; this
# also has to stay below the bootstrap, since it imports project modules.
from tests.fixtures.browser_data import (  # noqa: E402,F401
    chrome_file, darwin_paths, edge_file, firefox_file, linux_paths, safari_file,
)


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

    The app has no module-level singleton holding user state yet (`logger`
    holds none); call this from isolated_singletons once one exists.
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
    the test's tmp_path."""
    home = tmp_path / "home"
    home.mkdir()
    for name, value in _home_env(str(home)).items():
        monkeypatch.setenv(name, value)
    monkeypatch.setenv("BOOKMARKMANAGER_APP_DATA_DIR", str(tmp_path / "app_data"))
    yield home


@pytest.fixture
def fake_home(isolated_singletons):
    """The test's home dir; also what Path.home() returns during the test."""
    return isolated_singletons
