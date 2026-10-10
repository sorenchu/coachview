"""Title bar for dock panels that can also be moved while floating on Wayland.

Qt moves a floating dock by repositioning its own window while you drag the title
bar, which Wayland compositors (e.g. GNOME) do not allow. On Wayland this title bar
asks the compositor to move the window instead (QWindow.startSystemMove).
"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QHBoxLayout, QStyle, QToolButton, QWidget

from .widgets import ElidedLabel


def on_wayland() -> bool:
    return QGuiApplication.platformName().startswith("wayland")


class DockTitleBar(QWidget):
    def __init__(self, dock):
        super().__init__(dock)
        self.dock = dock
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 2, 2, 2)
        layout.setSpacing(2)
        self.title = ElidedLabel(dock.windowTitle())
        self.title.setStyleSheet("font-weight: bold;")
        self.float_button = QToolButton()
        self.float_button.setAutoRaise(True)
        self.float_button.clicked.connect(lambda: dock.setFloating(not dock.isFloating()))
        close = QToolButton()
        close.setAutoRaise(True)
        close.setIcon(self.style().standardIcon(QStyle.SP_TitleBarCloseButton))
        close.setToolTip("Cerrar el panel (vuelve a abrirse desde el menú Ver)")
        close.clicked.connect(dock.close)
        for button in (self.float_button, close):
            button.setFocusPolicy(Qt.NoFocus)
        layout.addWidget(self.title, 1)
        layout.addWidget(self.float_button)
        layout.addWidget(close)
        dock.windowTitleChanged.connect(self.title.setText)
        dock.topLevelChanged.connect(lambda _floating: self._update())
        self._update()

    def _update(self):
        floating = self.dock.isFloating()
        icon = QStyle.SP_TitleBarNormalButton if floating else QStyle.SP_TitleBarMaxButton
        self.float_button.setIcon(self.style().standardIcon(icon))
        self.float_button.setToolTip("Volver a acoplar en la ventana principal" if floating
                                     else "Sacar el panel a una ventana flotante (p. ej. a otro monitor)")
        self.setCursor(Qt.SizeAllCursor if floating else Qt.ArrowCursor)

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and self.dock.isFloating() and on_wayland():
            handle = self.dock.windowHandle()
            if handle is not None and handle.startSystemMove():
                event.accept()
                return
        event.ignore()  # QDockWidget handles it: drag to undock/move, double-click to (un)dock

    def mouseMoveEvent(self, event):
        event.ignore()

    def mouseReleaseEvent(self, event):
        event.ignore()

    def mouseDoubleClickEvent(self, event):
        event.ignore()
