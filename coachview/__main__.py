import os
import sys

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QApplication

from .core.settings import AppSettings
from .ui.main_window import MainWindow


def choose_platform(environ=os.environ, settings=None) -> str | None:
    """On a Wayland desktop, run through XWayland (X11) by default: it lets the app move and
    re-dock floating panels and remember window positions, which Wayland does not allow.
    Falls back to native Wayland if X11 is unavailable. Returns the value set, if any."""
    if environ.get("QT_QPA_PLATFORM") or not sys.platform.startswith("linux"):
        return None  # the user chose explicitly
    on_wayland = environ.get("XDG_SESSION_TYPE") == "wayland" or bool(environ.get("WAYLAND_DISPLAY"))
    if not on_wayland or not environ.get("DISPLAY"):
        return None  # not Wayland, or no XWayland server
    settings = settings if settings is not None else AppSettings(QSettings("CoachView", "CoachView"))
    if not settings.get("prefer_x11"):
        return None
    environ["QT_QPA_PLATFORM"] = "xcb;wayland"
    return environ["QT_QPA_PLATFORM"]


def main() -> int:
    choose_platform()
    app = QApplication(sys.argv)
    app.setApplicationName("CoachView")
    window = MainWindow()
    window.show()
    if len(sys.argv) > 1:
        window.open_file(sys.argv[1])
    else:
        window.restore_session()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
