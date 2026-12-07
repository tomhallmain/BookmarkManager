"""Ask before saving to a browser that is running."""
from PySide6.QtWidgets import QMessageBox

from bookmarks_manager.models import browser_process
from bookmarks_manager.models.browser_bookmarks import BrowserBookmarks
from lib.logger import logger
from lib.translations import _


def confirm_save_while_running(parent, instance: BrowserBookmarks, closing: bool = False) -> bool:
    """True if saving `instance` may go ahead.

    When the browser is running, asks first; a Yes is remembered on the
    instance for the rest of the session. With `closing`, No means the
    window stays open, so the changes are not lost.
    """
    if instance.save_while_running_confirmed:
        return True
    if not browser_process.is_browser_running(instance.browser_type):
        return True

    name = instance.browser_type.value
    if closing:
        text = _("{0} appears to be running and may overwrite the changes saved "
                 "now with its own copy of the bookmarks.\n\n"
                 "Save anyway? Choose No to keep the window open and close {0} first.").format(name)
    else:
        text = _("{0} appears to be running and may overwrite the changes saved "
                 "now with its own copy of the bookmarks.\n\n"
                 "Save anyway? Choose No to keep the change unsaved until {0} "
                 "is closed.").format(name)
    answer = QMessageBox.question(
        parent, _("{0} is running").format(name), text,
        QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        QMessageBox.StandardButton.No)
    if answer == QMessageBox.StandardButton.Yes:
        instance.save_while_running_confirmed = True
        logger.warning(_("Saving while the browser is running"), browser=name)
        return True
    return False
