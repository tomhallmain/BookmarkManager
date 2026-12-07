#!/usr/bin/env python3

import os
import sys

# The application package is src/bookmarks_manager; lib/ sits next to this file.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "src"))

from PySide6.QtWidgets import QApplication

from bookmarks_manager.ui.main_window import MainWindow
from lib import logger as logging_setup
from lib.translations import _


def main():
    logging_setup.logger.info(
        _("Application started - log file: {0}").format(logging_setup.log_file))
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())

if __name__ == "__main__":
    main() 