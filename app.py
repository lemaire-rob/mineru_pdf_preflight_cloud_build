from __future__ import annotations

import sys
from pathlib import Path

# Make local src package importable when running from source or PyInstaller.
BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from PySide6.QtWidgets import QApplication

from src.gui import MainWindow


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("MinerU PDF Preflight")
    window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
