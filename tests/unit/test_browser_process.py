"""Process-list parsing and browser matching (subprocess is faked)."""
import subprocess
from types import SimpleNamespace

from bookmarks_manager.models import browser_process
from bookmarks_manager.models.bookmark import BrowserType
# The autouse `running_processes` fixture replaces this function; keep the
# real one to test it.
from bookmarks_manager.models.browser_process import running_process_names as real_running_process_names


def fake_run(monkeypatch, stdout=None, error=None):
    def run(command, **kwargs):
        if error:
            raise error
        return SimpleNamespace(stdout=stdout)
    monkeypatch.setattr(browser_process.subprocess, "run", run)


def test_posix_names_are_basenames(monkeypatch):
    monkeypatch.setattr(browser_process, "os", SimpleNamespace(name="posix"))
    fake_run(monkeypatch, "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome\n"
                          "/usr/lib/firefox/firefox\nbash\n")

    assert real_running_process_names() == {"google chrome", "firefox", "bash"}


def test_windows_tasklist_csv(monkeypatch):
    monkeypatch.setattr(browser_process, "os", SimpleNamespace(name="nt"))
    fake_run(monkeypatch, '"chrome.exe","1234","Console","1","100,000 K"\n'
                          '"msedge.exe","42","Console","1","10 K"\n')

    assert real_running_process_names() == {"chrome", "msedge"}


def test_unreadable_process_list_gives_none(monkeypatch):
    fake_run(monkeypatch, error=subprocess.TimeoutExpired("ps", 5))

    assert real_running_process_names() is None


def test_is_browser_running_matches_by_browser(running_processes):
    assert not browser_process.is_browser_running(BrowserType.CHROME)

    running_processes.add("google chrome")

    assert browser_process.is_browser_running(BrowserType.CHROME)
    assert not browser_process.is_browser_running(BrowserType.EDGE)


def test_unknown_process_list_counts_as_not_running(monkeypatch):
    monkeypatch.setattr(browser_process, "running_process_names", lambda: None)

    assert not browser_process.is_browser_running(BrowserType.CHROME)
