#!/usr/bin/env python3

import sys

from PySide6.QtWidgets import QApplication

from ui.main_window import MainWindow
from utils import logger as logging_setup
from utils.translations import _


def main():
    logging_setup.logger.info(
        _("Application started - log file: {0}").format(logging_setup.log_file))
    app = QApplication(sys.argv)
    window = MainWindow()
    window.show()
    sys.exit(app.exec())

if __name__ == "__main__":
    main() 