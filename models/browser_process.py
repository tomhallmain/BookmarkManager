"""Detect whether a browser is running, from the OS process list.

A running browser keeps its bookmarks in memory and may write them back over
a file the app has just saved, so saves warn first. Matching is by
executable name, which can miss renamed or sandboxed builds (Flatpak, Snap);
a browser that is not detected gets no warning.
"""
import os
import subprocess
from typing import Optional, Set

from .bookmark import BrowserType
from utils.logger import logger

# Executable names, lower case, without ".exe". Linux truncates process
# names to 15 characters ("chromium-browse").
PROCESS_NAMES = {
    BrowserType.SAFARI: {"safari"},
    BrowserType.CHROME: {"chrome", "google chrome"},
    BrowserType.FIREFOX: {"firefox", "firefox-bin", "firefox-esr"},
    BrowserType.EDGE: {"msedge", "microsoft edge"},
    BrowserType.BRAVE: {"brave", "brave browser"},
    BrowserType.OPERA: {"opera"},
    BrowserType.VIVALDI: {"vivaldi", "vivaldi-bin"},
    BrowserType.DUCKDUCKGO: {"duckduckgo"},
    # Yandex's Windows executable is browser.exe.
    BrowserType.YANDEX: {"browser", "yandex", "yandex browser"},
}


def running_process_names() -> Optional[Set[str]]:
    """Names of running processes, normalized like PROCESS_NAMES; None if the
    process list cannot be read."""
    if os.name == "nt":
        command = ["tasklist", "/FO", "CSV", "/NH"]
    else:
        command = ["ps", "-A", "-o", "comm="]
    try:
        output = subprocess.run(command, capture_output=True, text=True,
                                timeout=5, check=True).stdout
    except (OSError, subprocess.SubprocessError) as e:
        logger.debug(f"Cannot read the process list: {e}")
        return None

    names = set()
    for line in output.splitlines():
        if os.name == "nt":
            # "chrome.exe","1234",... -> chrome.exe
            name = line.split(",", 1)[0].strip().strip('"')
        else:
            # macOS gives the executable's full path.
            name = line.strip().rsplit("/", 1)[-1]
        name = name.lower()
        if name.endswith(".exe"):
            name = name[:-4]
        if name:
            names.add(name)
    return names


def is_browser_running(browser: BrowserType) -> bool:
    """Whether `browser` appears in the process list. False when the list
    cannot be read."""
    names = running_process_names()
    return bool(names and names & PROCESS_NAMES.get(browser, set()))
