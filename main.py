"""Desktop entry point for Field Label."""

import os
import sys
import traceback
from pathlib import Path

os.environ.setdefault("GDAL_PAM_ENABLED", "NO")
from PyQt6.QtCore import QEventLoop
from PyQt6.QtGui import QFont
from PyQt6.QtWidgets import QApplication, QDialog, QMessageBox

from labeler.catalog import Catalog
from labeler.setup import Setup
from labeler.ui import STYLE, logo
from labeler.window import Editor


def error_dialog(kind, exc, tb):
    details = "".join(traceback.format_exception(kind, exc, tb))
    dlg = QMessageBox(QMessageBox.Icon.Warning, "影像标注台", str(exc))
    dlg.setDetailedText(details)
    dlg.exec()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Field Label")
    app.setQuitOnLastWindowClosed(False)
    app.setStyle("Fusion")
    app.setFont(QFont("Microsoft YaHei UI", 10))
    app.setStyleSheet(STYLE)
    app.setWindowIcon(logo())
    sys.excepthook = error_dialog
    arg = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    while True:
        try:
            if arg:
                path, arg = arg, None
                cat = Catalog(path)
            else:
                chooser = Setup()
                if chooser.exec() != QDialog.DialogCode.Accepted:
                    return 0
                cat = chooser.catalog
                chooser.deleteLater()
            editor = Editor(cat)
        except Exception as e:
            QMessageBox.warning(None, "打开失败", str(e))
            continue
        loop = QEventLoop()
        editor.finished.connect(loop.quit)
        editor.showMaximized()
        loop.exec()
        editor.finished.disconnect(loop.quit)
        switch = editor.switch
        editor.deleteLater()
        if not switch:
            return 0


if __name__ == "__main__":
    raise SystemExit(main())
