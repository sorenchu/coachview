"""Side panel of the analysis window with two exclusive modes, as in the web client:
"Estadísticas" (dashboard and event list) and "Dibujo" (tools, style and drawing list)."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from .toolbars import section_label

STATS = "stats"
DRAW = "draw"

_SWITCH_STYLE = """
QFrame#modeSwitch { border: 1px solid palette(mid); border-radius: 10px; }
QPushButton#modeButton { border: 0; border-radius: 7px; padding: 10px 6px; font-weight: bold; font-size: 15px; }
QPushButton#modeButton:!checked { background: transparent; }
QPushButton#modeButton[mode="stats"]:checked { background: #ffcc00; color: #000; }
QPushButton#modeButton[mode="draw"]:checked { background: #0a84ff; color: #fff; }
"""


class ModeSwitch(QFrame):
    """Segmented control: Estadísticas | Dibujo."""

    modeChanged = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("modeSwitch")
        self.setStyleSheet(_SWITCH_STYLE)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(3)
        self.group = QButtonGroup(self)
        self.group.setExclusive(True)
        self.buttons = {}
        for mode, text in ((STATS, "📊  Estadísticas"), (DRAW, "✏️  Dibujo")):
            button = QPushButton(text)
            button.setObjectName("modeButton")
            button.setProperty("mode", mode)
            button.setCheckable(True)
            button.setFocusPolicy(Qt.NoFocus)
            button.setCursor(Qt.PointingHandCursor)
            self.group.addButton(button)
            layout.addWidget(button, 1)
            self.buttons[mode] = button
            button.clicked.connect(lambda _=False, m=mode: self.modeChanged.emit(m))
        self.buttons[STATS].setChecked(True)

    def set_mode(self, mode):
        self.buttons[mode].setChecked(True)

    def set_shortcut_hint(self, key_text):
        for mode, button in self.buttons.items():
            other = "dibujo" if mode == STATS else "estadísticas"
            button.setToolTip(f"Cambiar a {other} también con {key_text}" if key_text else "")


class WorkPanel(QWidget):
    """Mode switch on top and, below, the page of the current mode."""

    modeChanged = Signal(str)

    def __init__(self, dashboard, events, tools, style, actions, drawings, parent=None):
        super().__init__(parent)
        self.switch = ModeSwitch()
        self.switch.modeChanged.connect(self.modeChanged)

        # Estadísticas: the dashboard and the event list, as tabs.
        self.stats_tabs = QTabWidget()
        self.stats_tabs.setDocumentMode(True)
        self.stats_tabs.addTab(dashboard, "Tablero")
        self.stats_tabs.addTab(events, "Eventos")

        # Dibujo: tools, style and drawing actions (scrollable if the panel is short), then the drawings.
        controls = QWidget()
        column = QVBoxLayout(controls)
        column.setContentsMargins(8, 0, 8, 4)
        column.setSpacing(6)
        column.addWidget(section_label("Herramienta"))
        column.addWidget(tools)
        column.addWidget(section_label("Estilo"))
        column.addWidget(style)
        column.addWidget(section_label("Edición"))
        for action in actions:  # one per row: the panel can be narrow
            button = QToolButton()
            button.setDefaultAction(action)
            button.setFocusPolicy(Qt.NoFocus)
            button.setToolButtonStyle(Qt.ToolButtonTextOnly)
            button.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            column.addWidget(button)
        scroll = QScrollArea()
        scroll.setWidget(controls)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.draw_page = QWidget()
        draw = QVBoxLayout(self.draw_page)
        draw.setContentsMargins(0, 0, 0, 0)
        draw.setSpacing(4)
        draw.addWidget(scroll, 3)
        drawings_label = section_label("Todos los dibujos")
        drawings_label.setContentsMargins(8, 0, 8, 0)
        draw.addWidget(drawings_label)
        draw.addWidget(drawings, 1)

        self.stack = QStackedWidget()
        self.stack.addWidget(self.stats_tabs)
        self.stack.addWidget(self.draw_page)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 0)
        layout.setSpacing(6)
        layout.addWidget(self.switch)
        layout.addWidget(self.stack, 1)

    def set_mode(self, mode):
        self.switch.set_mode(mode)
        self.stack.setCurrentWidget(self.draw_page if mode == DRAW else self.stats_tabs)

    def set_dashboard_name(self, text):
        self.stats_tabs.setTabToolTip(0, text)

    def show_events(self):
        self.stats_tabs.setCurrentIndex(1)
