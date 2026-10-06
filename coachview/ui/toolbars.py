from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QAction, QActionGroup, QColor, QIcon, QKeySequence, QPixmap
from PySide6.QtWidgets import QColorDialog, QLabel, QSpinBox, QToolBar, QToolButton

from ..core.annotations import Style

# (tool id, label, tooltip, shortcut); None separates groups
TOOLS = [
    ("select", "↖  Seleccionar", "Seleccionar, mover, escalar, rotar y eliminar", "V"),
    None,
    ("pen", "✎  Lápiz", "Lápiz a mano alzada", "P"),
    ("line", "╱  Línea", "Línea recta (Mayús: ángulos de 15°)", "L"),
    ("arrow", "➝  Flecha", "Flecha recta (Mayús: ángulos de 15°)", "A"),
    ("curve", "◠  Curva", "Línea curva: arrastra los extremos, mueve para curvar y haz clic", "C"),
    ("curve_arrow", "↷  Flecha curva", "Flecha curva: arrastra los extremos, mueve para curvar y haz clic", "Q"),
    ("rect", "▭  Rectángulo", "Rectángulo (Mayús: cuadrado)", "R"),
    ("ellipse", "◯  Elipse", "Elipse (Mayús: círculo)", "E"),
    ("polygon", "⬠  Polígono", "Polígono: clic por vértice; doble clic, Intro o clic derecho para cerrar", "G"),
    None,
    ("spotlight", "◉  Foco", "Foco circular: oscurece todo menos el círculo", "F"),
    ("spotlight_polygon", "⬢  Foco libre", "Foco poligonal: oscurece todo menos el polígono", "H"),
    ("text", "T  Texto", "Etiqueta de texto (doble clic para editar)", "T"),
    None,
    ("calibrate", "⇹  Calibrar", "Calibrar escala: traza una línea sobre una distancia conocida e indica los metros", "K"),
    ("distance", "↔  Distancia", "Medir distancia (Mayús: ángulos de 15°)", "D"),
    ("angle", "∠  Ángulo", "Medir ángulo: clic en un extremo, en el vértice y en el otro extremo", "N"),
    ("area", "▨  Área", "Área / cobertura: polígono sombreado con su superficie", "M"),
]

def reserved_keys() -> set[str]:
    """Keys the application already uses; dashboard hotkeys must avoid them."""
    keys = {f"Shift+{t[3]}" for t in TOOLS if t}
    keys |= {"Space", "Left", "Right", "Shift+Left", "Shift+Right", "Del", "Backspace", "Esc", "Return",
             "Enter", "Tab"}
    return keys


SWATCHES = ["#ff3b30", "#ffcc00", "#34c759", "#0a84ff", "#ffffff", "#000000"]


def color_icon(color: QColor, size=18) -> QIcon:
    pixmap = QPixmap(size, size)
    pixmap.fill(color)
    return QIcon(pixmap)


class ToolsToolBar(QToolBar):
    toolChanged = Signal(str)

    def __init__(self, parent=None):
        super().__init__("Herramientas", parent)
        self.setToolButtonStyle(Qt.ToolButtonTextOnly)
        self.group = QActionGroup(self)
        self.group.setExclusive(True)
        self.actions_by_tool = {}
        for entry in TOOLS:
            if entry is None:
                self.addSeparator()
                continue
            tool, label, tip, key = entry
            action = QAction(label, self)
            action.setCheckable(True)
            action.setShortcut(QKeySequence(f"Shift+{key}"))
            action.setToolTip(f"{tip} (Mayús+{key})")
            action.setData(tool)
            self.group.addAction(action)
            self.addAction(action)
            self.actions_by_tool[tool] = action
        self.group.triggered.connect(lambda a: self.toolChanged.emit(a.data()))
        for button in self.findChildren(QToolButton):
            button.setFocusPolicy(Qt.NoFocus)

    def set_tool(self, tool: str):
        self.actions_by_tool[tool].setChecked(True)


class StyleToolBar(QToolBar):
    styleFieldChanged = Signal(str, object)

    def __init__(self, style: Style, parent=None):
        super().__init__("Estilo", parent)
        self.setIconSize(QSize(18, 18))

        self.addWidget(QLabel(" Color: "))
        self.current_color = QToolButton()
        self.current_color.setToolTip("Elegir otro color…")
        self.current_color.setIconSize(QSize(26, 18))
        self.current_color.clicked.connect(self._pick_color)
        self.addWidget(self.current_color)
        for hex_color in SWATCHES:
            action = self.addAction(color_icon(QColor(hex_color)), "")
            action.setToolTip(hex_color)
            action.triggered.connect(lambda _=False, c=hex_color: self._emit("color", QColor(c)))
        self.addSeparator()

        self.addWidget(QLabel(" Grosor: "))
        self.width_spin = QSpinBox()
        self.width_spin.setRange(1, 40)
        self.width_spin.valueChanged.connect(lambda v: self._emit("width", float(v)))
        self.addWidget(self.width_spin)

        self.dashed_action = self.addAction("┄ Discontinua")
        self.dashed_action.setCheckable(True)
        self.dashed_action.toggled.connect(lambda v: self._emit("dashed", v))

        self.filled_action = self.addAction("■ Relleno")
        self.filled_action.setCheckable(True)
        self.filled_action.setToolTip("Relleno semitransparente para formas cerradas")
        self.filled_action.toggled.connect(lambda v: self._emit("filled", v))
        self.addSeparator()

        self.addWidget(QLabel(" Texto: "))
        self.font_spin = QSpinBox()
        self.font_spin.setRange(8, 160)
        self.font_spin.setSuffix(" px")
        self.font_spin.valueChanged.connect(lambda v: self._emit("font_size", v))
        self.addWidget(self.font_spin)
        self.addSeparator()

        for button in self.findChildren(QToolButton):
            button.setFocusPolicy(Qt.NoFocus)

        self._updating = False
        self.show_style(style)

    def show_style(self, style: Style):
        """Reflect `style` in the controls without emitting changes."""
        self._updating = True
        try:
            self._color = QColor(style.color)
            self.current_color.setIcon(color_icon(self._color, 26))
            self.width_spin.setValue(round(style.width))
            self.dashed_action.setChecked(style.dashed)
            self.filled_action.setChecked(style.filled)
            self.font_spin.setValue(style.font_size)
        finally:
            self._updating = False

    def _pick_color(self):
        color = QColorDialog.getColor(self._color, self, "Color de dibujo")
        if color.isValid():
            self._emit("color", color)

    def _emit(self, name, value):
        if self._updating:
            return
        if name == "color":
            self._color = QColor(value)
            self.current_color.setIcon(color_icon(self._color, 26))
        self.styleFieldChanged.emit(name, value)
