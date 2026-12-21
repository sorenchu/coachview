"""Side panel of the analysis window with two exclusive modes, as in the web client:
"Estadísticas" (dashboard and event list) and "Dibujo" (tools, style and drawing list)."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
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
QPushButton#pageButton { border: 0; border-radius: 7px; padding: 7px 6px; font-weight: bold; }
QPushButton#pageButton:!checked { background: transparent; color: palette(placeholder-text); }
QPushButton#pageButton:checked { background: palette(button); color: palette(button-text); }
"""


class Segmented(QFrame):
    """Row of exclusive buttons (the look of the web client's switches)."""

    changed = Signal(int)

    def __init__(self, labels, object_name="pageButton", parent=None):
        super().__init__(parent)
        self.setObjectName("modeSwitch")
        self.setStyleSheet(_SWITCH_STYLE)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(3, 3, 3, 3)
        layout.setSpacing(3)
        self.group = QButtonGroup(self)
        self.buttons = []
        for index, text in enumerate(labels):
            button = QPushButton(text)
            button.setObjectName(object_name)
            button.setCheckable(True)
            button.setFocusPolicy(Qt.NoFocus)
            button.setCursor(Qt.PointingHandCursor)
            self.group.addButton(button, index)
            layout.addWidget(button, 1)
            self.buttons.append(button)
            button.clicked.connect(lambda _=False, i=index: self.changed.emit(i))
        self.buttons[0].setChecked(True)

    def set_current(self, index):
        self.buttons[index].setChecked(True)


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
    editingFinished = Signal()   # "Terminar" on the bar of the event being edited

    def __init__(self, dashboard, events, tools, style, actions, drawings, parent=None):
        super().__init__(parent)
        self.switch = ModeSwitch()
        self.switch.modeChanged.connect(self.modeChanged)

        # Estadísticas: the dashboard or the event list, chosen with a second switch.
        self.stats_switch = Segmented(["Tablero", "Eventos"])
        self.stats_pages = QStackedWidget()
        self.stats_pages.addWidget(dashboard)
        self.stats_pages.addWidget(events)
        self.stats_switch.changed.connect(self.stats_pages.setCurrentIndex)
        self.stats_page = QWidget()
        stats = QVBoxLayout(self.stats_page)
        stats.setContentsMargins(0, 0, 0, 0)
        stats.setSpacing(6)
        stats.addWidget(self.stats_switch)
        # Shown while an event is being edited (its descriptors appear on the dashboard).
        self.editing_bar = QFrame()
        self.editing_bar.setStyleSheet("QFrame { background: rgba(10,132,255,0.15); border-radius: 6px; }"
                                       "QLabel { background: transparent; }")
        bar = QHBoxLayout(self.editing_bar)
        bar.setContentsMargins(8, 4, 4, 4)
        self.editing_label = QLabel()
        self.editing_label.setWordWrap(True)
        done = QPushButton("Terminar (Esc)")
        done.setFocusPolicy(Qt.NoFocus)
        done.setToolTip("Dejar de editar: el tablero vuelve a mostrar solo los eventos")
        done.clicked.connect(self.editingFinished)
        bar.addWidget(self.editing_label, 1)
        bar.addWidget(done)
        self.editing_bar.hide()
        stats.addWidget(self.editing_bar)
        stats.addWidget(self.stats_pages, 1)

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
        self.stack.addWidget(self.stats_page)
        self.stack.addWidget(self.draw_page)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 6, 6, 0)
        layout.setSpacing(6)
        layout.addWidget(self.switch)
        layout.addWidget(self.stack, 1)

    def set_mode(self, mode):
        self.switch.set_mode(mode)
        self.stack.setCurrentWidget(self.draw_page if mode == DRAW else self.stats_page)

    def set_dashboard_name(self, text):
        self.stats_switch.buttons[0].setToolTip(text)

    def set_editing(self, text):
        """`text` describes the event being edited; None hides the bar."""
        self.editing_bar.setVisible(bool(text))
        if text:
            self.editing_label.setText(text)

    def set_event_count(self, count):
        self.stats_switch.buttons[1].setText(f"Eventos ({count})")

    def show_events(self):
        self.stats_switch.set_current(1)
        self.stats_pages.setCurrentIndex(1)
