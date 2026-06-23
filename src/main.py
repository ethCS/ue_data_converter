"""
UE Data Converter — Entry Point
================================
Geospatial data pipeline for Unreal Engine.
"""

import sys
import os

# Add src directory to path so imports work both from source and when packaged
_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from PySide6.QtWidgets import QApplication
from PySide6.QtCore import Qt

from ui.main_window import MainWindow
from ui.theme import stylesheet

# Auto-register all built-in converters (import order = UI display order)
import converters.fire_mtbs    # noqa: F401
import converters.wind_csv     # noqa: F401
import converters.smoke_csv    # noqa: F401
import converters.weather      # noqa: F401
import converters.generic_tabular  # noqa: F401


def main() -> None:
    # Enable High DPI scaling
    QApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )

    app = QApplication(sys.argv)
    app.setApplicationName("UE Data Converter")
    app.setApplicationVersion("1.0.4")
    app.setOrganizationName("UE Data Tools")
    app.setStyleSheet(stylesheet())

    window = MainWindow()
    window.show()

    sys.exit(app.exec())


if __name__ == "__main__":
    main()
