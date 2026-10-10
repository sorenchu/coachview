"""Separate window for the video (e.g. on a second monitor)."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget


class VideoWindow(QWidget):
    """Top-level window that hosts the video panel while it is detached."""

    closed = Signal()

    def __init__(self, title="CoachView — vídeo"):
        super().__init__(None, Qt.Window)
        self.setWindowTitle(title)
        self.setAttribute(Qt.WA_DeleteOnClose, False)
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self.panel = None
        self._closing_programmatically = False

    def set_panel(self, panel):
        self.panel = panel
        self._layout.addWidget(panel)
        panel.show()

    def take_panel(self):
        panel, self.panel = self.panel, None
        if panel is not None:
            self._layout.removeWidget(panel)
        return panel

    def toggle_fullscreen(self):
        self.showNormal() if self.isFullScreen() else self.showFullScreen()

    def close_quietly(self):
        """Close without asking the main window to take the video back (it already did)."""
        self._closing_programmatically = True
        self.close()
        self._closing_programmatically = False

    def closeEvent(self, event):
        if not self._closing_programmatically:
            self.closed.emit()  # closing the window puts the video back in the main window
        event.accept()
